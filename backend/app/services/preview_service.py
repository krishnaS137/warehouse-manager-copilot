from pathlib import Path
from typing import Any

from app.db.connection import write_transaction
from app.domain.preview_content import (
    canonical_preview_json,
    preview_fingerprint,
)
from app.repositories.conversations import require_conversation
from app.repositories.previews import (
    StoredPreview,
    get_pending_preview,
    get_preview,
)
from app.utils.errors import ConflictError


def _require_text(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string.")


def create_pending_preview(
    database_path: str | Path,
    *,
    preview_id: str,
    conversation_id: str,
    action_code: str,
    payload: dict[str, Any],
    created_at_utc: str,
    audit_event_id: str,
) -> StoredPreview:
    """
    Persist a prepared preview and its audit event atomically.

    IMPORTANT: This function does not validate warehouse action rules.
    Only a future trusted preparation service may call it after
    action-specific validation. It must not be exposed directly as a
    model tool or public endpoint.
    """
    for name, value in {
        "preview_id": preview_id,
        "conversation_id": conversation_id,
        "action_code": action_code,
        "created_at_utc": created_at_utc,
        "audit_event_id": audit_event_id,
    }.items():
        _require_text(name, value)

    payload_json = canonical_preview_json(payload)
    payload_hash = preview_fingerprint(payload)

    with write_transaction(database_path) as connection:
        require_conversation(
            connection,
            conversation_id=conversation_id,
        )

        existing = get_pending_preview(
            connection,
            conversation_id=conversation_id,
        )

        if existing is not None:
            raise ConflictError(
                "This conversation already has a pending preview.",
                details={"preview_id": existing.preview_id},
            )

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
                action_code,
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
            (audit_event_id, preview_id, created_at_utc),
        )

        return get_preview(
            connection,
            conversation_id=conversation_id,
            preview_id=preview_id,
        )


def reject_preview(
    database_path: str | Path,
    *,
    conversation_id: str,
    preview_id: str,
    expected_payload_hash: str,
    rejected_at_utc: str,
    audit_event_id: str,
) -> StoredPreview:
    """
    Reject a pending preview and write its audit event atomically.

    Repeating rejection of the same rejected preview returns its
    existing state without writing another audit event.

    A future API must invoke this only for an explicit manager UI
    decision. No model output is an approval or rejection.
    """
    for name, value in {
        "conversation_id": conversation_id,
        "preview_id": preview_id,
        "expected_payload_hash": expected_payload_hash,
        "rejected_at_utc": rejected_at_utc,
        "audit_event_id": audit_event_id,
    }.items():
        _require_text(name, value)

    with write_transaction(database_path) as connection:
        preview = get_preview(
            connection,
            conversation_id=conversation_id,
            preview_id=preview_id,
        )

        if preview.payload_hash != expected_payload_hash:
            raise ConflictError(
                "The preview content does not match the displayed version."
            )

        if preview.status == "REJECTED":
            return preview

        if preview.status != "PENDING":
            raise ConflictError(
                "This preview is no longer pending."
            )

        cursor = connection.execute(
            """
            UPDATE previews
            SET status = 'REJECTED'
            WHERE conversation_id = ?
              AND preview_id = ?
              AND status = 'PENDING'
              AND payload_hash = ?
            """,
            (
                conversation_id,
                preview_id,
                expected_payload_hash,
            ),
        )

        if cursor.rowcount != 1:
            raise ConflictError(
                "The preview changed before rejection."
            )

        connection.execute(
            """
            INSERT INTO preview_audit_events (
                event_id,
                preview_id,
                event_type,
                occurred_at_utc
            )
            VALUES (?, ?, 'PREVIEW_REJECTED', ?)
            """,
            (audit_event_id, preview_id, rejected_at_utc),
        )

        return get_preview(
            connection,
            conversation_id=conversation_id,
            preview_id=preview_id,
        )