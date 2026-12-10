import json
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from app.db.connection import write_transaction
from app.domain.order_priority import (
    PriorityPreviewPayload,
    build_priority_payload,
)
from app.domain.preview_content import (
    canonical_preview_json,
    preview_fingerprint,
)
from app.repositories.conversations import require_conversation
from app.repositories.order_priority import find_order_priority_context
from app.repositories.previews import get_pending_preview, get_preview
from app.utils.errors import (
    ConflictError,
    InvalidInputError,
    RecordNotFoundError,
)


ACTION_CODE = "ACT-22"


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex}"


def prepare_priority_change(
    database_path: str | Path,
    *,
    conversation_id: str,
    order_id: str,
    new_priority: str,
    reason: str,
    created_at_utc: str,
) -> dict:
    """
    Prepare and persist an ACT-22 preview.

    This does not change the order, priority history or outbox.
    """
    with write_transaction(database_path) as connection:
        require_conversation(
            connection,
            conversation_id=conversation_id,
        )

        pending = get_pending_preview(
            connection,
            conversation_id=conversation_id,
        )

        if pending is not None:
            raise ConflictError(
                "This conversation already has a pending preview.",
                details={"preview_id": pending.preview_id},
            )

        context = find_order_priority_context(
            connection,
            order_id=order_id,
        )

        if context is None:
            raise RecordNotFoundError("The requested order was not found.")

        try:
            payload_model = build_priority_payload(
                context=context,
                new_priority=new_priority,
                reason=reason,
            )
        except (ValueError, ValidationError) as exc:
            raise InvalidInputError(str(exc)) from exc

        payload = payload_model.model_dump(mode="json")
        payload_json = canonical_preview_json(payload)
        payload_hash = preview_fingerprint(payload)

        preview_id = _new_id("PREVIEW")

        connection.execute(
            """
            INSERT INTO previews (
                preview_id,
                conversation_id,
                action_code,
                payload_json,
                payload_hash,
                status,
                created_at_utc
            )
            VALUES (?, ?, ?, ?, ?, 'PENDING', ?)
            """,
            (
                preview_id,
                conversation_id,
                ACTION_CODE,
                payload_json,
                payload_hash,
                created_at_utc,
            ),
        )

        connection.execute(
            """
            INSERT INTO preview_audit_events (
                event_id,
                preview_id,
                event_type,
                occurred_at_utc
            )
            VALUES (?, ?, 'PREVIEW_CREATED', ?)
            """,
            (_new_id("AUDIT"), preview_id, created_at_utc),
        )

        return {
            "status": "ready",
            "preview_id": preview_id,
            "payload_hash": payload_hash,
            "payload": payload,
        }


def approve_priority_change(
    database_path: str | Path,
    *,
    conversation_id: str,
    preview_id: str,
    expected_payload_hash: str,
    approved_at_utc: str,
) -> dict:
    """
    Approve an ACT-22 preview through the protected transaction.

    Repeated approval of an already committed preview returns the
    stored result. This function does not require a model call.
    """
    with write_transaction(database_path) as connection:
        preview = get_preview(
            connection,
            conversation_id=conversation_id,
            preview_id=preview_id,
        )

        if preview.action_code != ACTION_CODE:
            raise ConflictError("This is not an ACT-22 preview.")

        if preview.payload_hash != expected_payload_hash:
            raise ConflictError(
                "The preview does not match the displayed version."
            )

        if preview.status == "COMMITTED":
            row = connection.execute(
                """
                SELECT result_json
                FROM action_results
                WHERE preview_id = ?
                  AND action_code = ?
                """,
                (preview_id, ACTION_CODE),
            ).fetchone()

            if row is None:
                raise RuntimeError(
                    "Committed preview has no stored action result."
                )

            return json.loads(row["result_json"])

        if preview.status != "PENDING":
            raise ConflictError("This preview is no longer pending.")

        try:
            payload = PriorityPreviewPayload.model_validate(
                preview.payload
            )
        except ValidationError as exc:
            raise ConflictError(
                "The stored preview is invalid and cannot be approved."
            ) from exc

        context = find_order_priority_context(
            connection,
            order_id=payload.order_id,
        )

        # Rebuild what the preview would look like using current facts.
        # If any relevant fact changed, refuse this old preview.
        current_payload = None

        if context is not None:
            try:
                current_payload = build_priority_payload(
                    context=context,
                    new_priority=payload.new_priority,
                    reason=payload.reason,
                ).model_dump(mode="json")
            except (ValueError, ValidationError):
                current_payload = None

        if current_payload != preview.payload:
            connection.execute(
                """
                UPDATE previews
                SET status = 'STALE'
                WHERE preview_id = ?
                  AND status = 'PENDING'
                """,
                (preview_id,),
            )

            connection.execute(
                """
                INSERT INTO action_execution_audit (
                    event_id,
                    preview_id,
                    event_type,
                    occurred_at_utc
                )
                VALUES (?, ?, 'STALE', ?)
                """,
                (_new_id("AUDIT"), preview_id, approved_at_utc),
            )

            return {
                "status": "stale",
                "preview_id": preview_id,
                "message": (
                    "Relevant order or picking-task facts changed. "
                    "Create a fresh preview."
                ),
            }

        change_id = _new_id("PRIORITY")

        # BEGIN IMMEDIATE in write_transaction serializes competing
        # SQLite writers while these checks and writes occur.
        connection.execute(
            """
            UPDATE orders
            SET priority = ?
            WHERE order_id = ?
            """,
            (payload.new_priority, payload.order_id),
        )

        connection.execute(
            """
            INSERT INTO order_priority_history (
                change_id,
                order_id,
                old_priority,
                new_priority,
                reason,
                preview_id,
                changed_at_utc
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                change_id,
                payload.order_id,
                payload.old_priority,
                payload.new_priority,
                payload.reason,
                preview_id,
                approved_at_utc,
            ),
        )

        notification_id = None

        if payload.notification is not None:
            notification_id = _new_id("MESSAGE")

            connection.execute(
                """
                INSERT INTO mock_outbox (
                    message_id,
                    recipient,
                    subject,
                    body,
                    delivery_status,
                    created_at_utc
                )
                VALUES (?, ?, ?, ?, 'MOCK_ONLY', ?)
                """,
                (
                    notification_id,
                    payload.notification.recipient,
                    payload.notification.subject,
                    payload.notification.body,
                    approved_at_utc,
                ),
            )

        result = {
            "status": "committed",
            "preview_id": preview_id,
            "action_code": ACTION_CODE,
            "order_id": payload.order_id,
            "old_priority": payload.old_priority,
            "new_priority": payload.new_priority,
            "change_id": change_id,
            "notification_id": notification_id,
        }

        connection.execute(
            """
            INSERT INTO action_results (
                preview_id,
                action_code,
                result_json,
                committed_at_utc
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                preview_id,
                ACTION_CODE,
                json.dumps(result, sort_keys=True),
                approved_at_utc,
            ),
        )

        connection.execute(
            """
            INSERT INTO action_execution_audit (
                event_id,
                preview_id,
                event_type,
                occurred_at_utc
            )
            VALUES (?, ?, 'COMMITTED', ?)
            """,
            (_new_id("AUDIT"), preview_id, approved_at_utc),
        )

        connection.execute(
            """
            UPDATE previews
            SET status = 'COMMITTED'
            WHERE preview_id = ?
              AND status = 'PENDING'
            """,
            (preview_id,),
        )

        return result