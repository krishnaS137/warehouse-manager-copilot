import sqlite3
from contextlib import closing

import pytest

from app.db.connection import connect_database, write_transaction
from app.db.schema import initialize_database
from app.repositories.conversations import create_conversation
from app.repositories.previews import get_pending_preview, get_preview
from app.services.preview_edit import supersede_preview
from app.services.preview_service import create_pending_preview
from app.utils.errors import ConflictError


@pytest.fixture
def editable_preview(tmp_path):
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        create_conversation(
            connection,
            conversation_id="CONV-01",
            created_at_utc="2026-03-01T00:00:00Z",
        )

    old_preview = create_pending_preview(
        database_path,
        preview_id="PREVIEW-OLD",
        conversation_id="CONV-01",
        action_code="ACT-21",
        payload={"order_id": "ORDER-01", "picker": "Ravi"},
        created_at_utc="2026-03-01T00:01:00Z",
        audit_event_id="AUDIT-OLD",
    )

    return database_path, old_preview


def test_edit_supersedes_old_preview_and_creates_new_one(
    editable_preview,
) -> None:
    database_path, old_preview = editable_preview

    new_preview = supersede_preview(
        database_path,
        conversation_id="CONV-01",
        old_preview_id=old_preview.preview_id,
        expected_old_hash=old_preview.payload_hash,
        new_preview_id="PREVIEW-NEW",
        new_action_code="ACT-21",
        new_payload={"order_id": "ORDER-01", "picker": "Asha"},
        edited_at_utc="2026-03-01T00:02:00Z",
        new_audit_event_id="AUDIT-NEW",
    )

    with closing(connect_database(database_path)) as connection:
        old_stored = get_preview(
            connection,
            conversation_id="CONV-01",
            preview_id="PREVIEW-OLD",
        )

        pending = get_pending_preview(
            connection,
            conversation_id="CONV-01",
        )

        link = connection.execute(
            """
            SELECT new_preview_id
            FROM preview_supersessions
            WHERE old_preview_id = ?
            """,
            ("PREVIEW-OLD",),
        ).fetchone()

    assert old_stored.status == "SUPERSEDED"
    assert new_preview.status == "PENDING"
    assert new_preview.payload["picker"] == "Asha"
    assert pending is not None
    assert pending.preview_id == "PREVIEW-NEW"
    assert link["new_preview_id"] == "PREVIEW-NEW"


def test_wrong_old_hash_does_not_supersede(editable_preview) -> None:
    database_path, old_preview = editable_preview

    with pytest.raises(ConflictError, match="does not match"):
        supersede_preview(
            database_path,
            conversation_id="CONV-01",
            old_preview_id=old_preview.preview_id,
            expected_old_hash="wrong-hash",
            new_preview_id="PREVIEW-NEW",
            new_action_code="ACT-21",
            new_payload={"order_id": "ORDER-01"},
            edited_at_utc="2026-03-01T00:02:00Z",
            new_audit_event_id="AUDIT-NEW",
        )

    with closing(connect_database(database_path)) as connection:
        pending = get_pending_preview(
            connection,
            conversation_id="CONV-01",
        )

    assert pending is not None
    assert pending.preview_id == "PREVIEW-OLD"


def test_failed_replacement_rolls_back_old_status(
    editable_preview,
) -> None:
    database_path, old_preview = editable_preview

    # The old audit ID already exists, so insertion of the replacement
    # audit event will fail.
    with pytest.raises(sqlite3.IntegrityError):
        supersede_preview(
            database_path,
            conversation_id="CONV-01",
            old_preview_id=old_preview.preview_id,
            expected_old_hash=old_preview.payload_hash,
            new_preview_id="PREVIEW-NEW",
            new_action_code="ACT-21",
            new_payload={"order_id": "ORDER-01"},
            edited_at_utc="2026-03-01T00:02:00Z",
            new_audit_event_id="AUDIT-OLD",
        )

    with closing(connect_database(database_path)) as connection:
        pending = get_pending_preview(
            connection,
            conversation_id="CONV-01",
        )

        link_count = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM preview_supersessions
            """
        ).fetchone()["total"]

    assert pending is not None
    assert pending.preview_id == "PREVIEW-OLD"
    assert link_count == 0