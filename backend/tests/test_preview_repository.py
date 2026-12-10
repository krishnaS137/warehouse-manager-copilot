from contextlib import closing

import pytest

from app.db.connection import connect_database, write_transaction
from app.db.schema import initialize_database
from app.repositories.conversations import create_conversation
from app.repositories.previews import (
    get_pending_preview,
    get_preview,
)
from app.services.preview_service import create_pending_preview
from app.utils.errors import RecordNotFoundError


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
        create_conversation(
            connection,
            conversation_id="CONV-02",
            created_at_utc="2026-03-01T00:00:00Z",
        )

    create_pending_preview(
        database_path,
        preview_id="PREVIEW-01",
        conversation_id="CONV-01",
        action_code="ACT-21",
        payload={"order_id": "ORDER-01"},
        created_at_utc="2026-03-01T00:01:00Z",
        audit_event_id="AUDIT-01",
    )

    return database_path


def test_pending_preview_is_retrievable_after_reopening(
    preview_database,
) -> None:
    with closing(connect_database(preview_database)) as connection:
        preview = get_pending_preview(
            connection,
            conversation_id="CONV-01",
        )

    assert preview is not None
    assert preview.preview_id == "PREVIEW-01"
    assert preview.payload == {"order_id": "ORDER-01"}


def test_preview_is_scoped_to_its_conversation(
    preview_database,
) -> None:
    with closing(connect_database(preview_database)) as connection:
        with pytest.raises(RecordNotFoundError):
            get_preview(
                connection,
                conversation_id="CONV-02",
                preview_id="PREVIEW-01",
            )