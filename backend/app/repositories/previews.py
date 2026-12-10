import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from app.utils.errors import RecordNotFoundError

from app.domain.preview_integrity import verify_preview_integrity

@dataclass(frozen=True)
class StoredPreview:
    preview_id: str
    conversation_id: str
    action_code: str
    payload: dict[str, Any]
    payload_hash: str
    status: str
    created_at_utc: str


def _to_preview(row: sqlite3.Row) -> StoredPreview:
    payload = json.loads(row["payload_json"])

    verify_preview_integrity(
        payload=payload,
        expected_hash=row["payload_hash"],
    )

    return StoredPreview(
        preview_id=row["preview_id"],
        conversation_id=row["conversation_id"],
        action_code=row["action_code"],
        payload=payload,
        payload_hash=row["payload_hash"],
        status=row["status"],
        created_at_utc=row["created_at_utc"],
    )


def get_preview(
    connection: sqlite3.Connection,
    *,
    conversation_id: str,
    preview_id: str,
) -> StoredPreview:
    """Read a preview only within its conversation."""
    row = connection.execute(
        """
        SELECT
            preview_id,
            conversation_id,
            action_code,
            payload_json,
            payload_hash,
            status,
            created_at_utc
        FROM previews
        WHERE conversation_id = ?
          AND preview_id = ?
        """,
        (conversation_id, preview_id),
    ).fetchone()

    if row is None:
        raise RecordNotFoundError(
            "The requested preview was not found."
        )

    return _to_preview(row)


def get_pending_preview(
    connection: sqlite3.Connection,
    *,
    conversation_id: str,
) -> StoredPreview | None:
    """Return the conversation's pending preview, if one exists."""
    row = connection.execute(
        """
        SELECT
            preview_id,
            conversation_id,
            action_code,
            payload_json,
            payload_hash,
            status,
            created_at_utc
        FROM previews
        WHERE conversation_id = ?
          AND status = 'PENDING'
        """,
        (conversation_id,),
    ).fetchone()

    return _to_preview(row) if row is not None else None