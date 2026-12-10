from pathlib import Path
from typing import Any

from app.db.connection import write_transaction
from app.domain.preview_content import (
    canonical_preview_json,
    preview_fingerprint,
)
from app.repositories.previews import StoredPreview, get_preview
from app.utils.errors import ConflictError


def _require_text(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string.")


def supersede_preview(
    database_path: str | Path,
    *,
    conversation_id: str,
    old_preview_id: str,
    expected_old_hash: str,
    new_preview_id: str,
    new_action_code: str,
    new_payload: dict[str, Any],
    edited_at_utc: str,
    new_audit_event_id: str,
) -> StoredPreview:
    """
    Supersede a pending preview and create its replacement atomically.

    IMPORTANT:
    - The replacement payload must already have passed the relevant
      action-specific validation.
    - The future API must call this only for an explicit manager edit.
    - This does not approve or execute either preview.
    """
    for name, value in {
        "conversation_id": conversation_id,
        "old_preview_id": old_preview_id,
        "expected_old_hash": expected_old_hash,
        "new_preview_id": new_preview_id,
        "new_action_code": new_action_code,
        "edited_at_utc": edited_at_utc,
        "new_audit_event_id": new_audit_event_id,
    }.items():
        _require_text(name, value)

    if old_preview_id == new_preview_id:
        raise ValueError("The replacement needs a new preview ID.")

    new_payload_json = canonical_preview_json(new_payload)
    new_payload_hash = preview_fingerprint(new_payload)

    with write_transaction(database_path) as connection:
        old_preview = get_preview(
            connection,
            conversation_id=conversation_id,
            preview_id=old_preview_id,
        )

        if old_preview.payload_hash != expected_old_hash:
            raise ConflictError(
                "The preview does not match the displayed version."
            )

        if old_preview.status != "PENDING":
            raise ConflictError("The preview is no longer pending.")

        cursor = connection.execute(
            """
            UPDATE previews
            SET status = 'SUPERSEDED'
            WHERE conversation_id = ?
              AND preview_id = ?
              AND status = 'PENDING'
              AND payload_hash = ?
            """,
            (
                conversation_id,
                old_preview_id,
                expected_old_hash,
            ),
        )

        if cursor.rowcount != 1:
            raise ConflictError(
                "The preview changed before it could be edited."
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
                new_preview_id,
                conversation_id,
                new_action_code,
                new_payload_json,
                new_payload_hash,
                edited_at_utc,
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
            (
                new_audit_event_id,
                new_preview_id,
                edited_at_utc,
            ),
        )

        connection.execute(
            """
            INSERT INTO preview_supersessions (
                old_preview_id,
                new_preview_id,
                superseded_at_utc
            )
            VALUES (?, ?, ?)
            """,
            (
                old_preview_id,
                new_preview_id,
                edited_at_utc,
            ),
        )

        return get_preview(
            connection,
            conversation_id=conversation_id,
            preview_id=new_preview_id,
        )