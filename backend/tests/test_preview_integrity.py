import sqlite3
from contextlib import closing

import pytest

from app.db.connection import connect_database, write_transaction
from app.db.schema import initialize_database
from app.repositories.conversations import create_conversation
from app.repositories.previews import get_preview
from app.services.preview_service import (
    create_pending_preview,
    reject_preview,
)


@pytest.fixture
def prepared_preview(tmp_path):
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        create_conversation(
            connection,
            conversation_id="CONV-01",
            created_at_utc="2026-03-01T00:00:00Z",
        )

    preview = create_pending_preview(
        database_path,
        preview_id="PREVIEW-01",
        conversation_id="CONV-01",
        action_code="ACT-21",
        payload={"order_id": "ORDER-01"},
        created_at_utc="2026-03-01T00:01:00Z",
        audit_event_id="AUDIT-CREATE-01",
    )

    return database_path, preview


def test_preview_payload_cannot_be_changed_in_place(
    prepared_preview,
) -> None:
    database_path, _ = prepared_preview

    with pytest.raises(
        sqlite3.IntegrityError,
        match="cannot be changed",
    ):
        with write_transaction(database_path) as connection:
            connection.execute(
                """
                UPDATE previews
                SET payload_json = ?
                WHERE preview_id = ?
                """,
                ('{"order_id":"OTHER"}', "PREVIEW-01"),
            )


def test_audit_failure_rolls_back_rejection(
    prepared_preview,
) -> None:
    database_path, preview = prepared_preview

    # Reuse the existing audit ID to force a unique-key failure.
    with pytest.raises(sqlite3.IntegrityError):
        reject_preview(
            database_path,
            conversation_id="CONV-01",
            preview_id=preview.preview_id,
            expected_payload_hash=preview.payload_hash,
            rejected_at_utc="2026-03-01T00:02:00Z",
            audit_event_id="AUDIT-CREATE-01",
        )

    with closing(connect_database(database_path)) as connection:
        stored = get_preview(
            connection,
            conversation_id="CONV-01",
            preview_id="PREVIEW-01",
        )

    assert stored.status == "PENDING"