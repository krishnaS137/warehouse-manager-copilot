from contextlib import closing

import pytest

from app.db.connection import connect_database, write_transaction
from app.db.schema import initialize_database
from app.repositories.conversations import create_conversation
from app.repositories.previews import get_pending_preview
from app.services.preview_service import (
    create_pending_preview,
    reject_preview,
)
from app.utils.errors import ConflictError


@pytest.fixture
def preview_database(tmp_path):
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        create_conversation(
            connection,
            conversation_id="CONV-01",
            created_at_utc="2026-03-01T00:00:00Z",
        )

    return database_path


def make_preview(database_path):
    return create_pending_preview(
        database_path,
        preview_id="PREVIEW-01",
        conversation_id="CONV-01",
        action_code="ACT-21",
        payload={"order_id": "ORDER-01"},
        created_at_utc="2026-03-01T00:01:00Z",
        audit_event_id="AUDIT-CREATE-01",
    )


def test_second_pending_preview_is_refused(preview_database) -> None:
    make_preview(preview_database)

    with pytest.raises(ConflictError, match="already has"):
        create_pending_preview(
            preview_database,
            preview_id="PREVIEW-02",
            conversation_id="CONV-01",
            action_code="ACT-22",
            payload={"order_id": "ORDER-02"},
            created_at_utc="2026-03-01T00:02:00Z",
            audit_event_id="AUDIT-CREATE-02",
        )


def test_rejection_is_idempotent_and_clears_pending(
    preview_database,
) -> None:
    preview = make_preview(preview_database)

    first = reject_preview(
        preview_database,
        conversation_id="CONV-01",
        preview_id=preview.preview_id,
        expected_payload_hash=preview.payload_hash,
        rejected_at_utc="2026-03-01T00:03:00Z",
        audit_event_id="AUDIT-REJECT-01",
    )

    second = reject_preview(
        preview_database,
        conversation_id="CONV-01",
        preview_id=preview.preview_id,
        expected_payload_hash=preview.payload_hash,
        rejected_at_utc="2026-03-01T00:04:00Z",
        audit_event_id="AUDIT-REJECT-02",
    )

    assert first.status == "REJECTED"
    assert second.status == "REJECTED"

    with closing(connect_database(preview_database)) as connection:
        pending = get_pending_preview(
            connection,
            conversation_id="CONV-01",
        )

        rejection_count = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM preview_audit_events
            WHERE preview_id = ?
              AND event_type = 'PREVIEW_REJECTED'
            """,
            ("PREVIEW-01",),
        ).fetchone()["total"]

    assert pending is None
    assert rejection_count == 1


def test_wrong_fingerprint_does_not_reject(preview_database) -> None:
    preview = make_preview(preview_database)

    with pytest.raises(ConflictError, match="does not match"):
        reject_preview(
            preview_database,
            conversation_id="CONV-01",
            preview_id=preview.preview_id,
            expected_payload_hash="wrong-hash",
            rejected_at_utc="2026-03-01T00:03:00Z",
            audit_event_id="AUDIT-REJECT-01",
        )

    with closing(connect_database(preview_database)) as connection:
        pending = get_pending_preview(
            connection,
            conversation_id="CONV-01",
        )

    assert pending is not None
    assert pending.status == "PENDING"