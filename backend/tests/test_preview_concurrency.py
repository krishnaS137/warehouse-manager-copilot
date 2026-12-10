from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from app.db.connection import write_transaction
from app.db.schema import initialize_database
from app.repositories.conversations import create_conversation
from app.services.preview_service import create_pending_preview
from app.utils.errors import ConflictError


def test_concurrent_preview_creation_allows_only_one(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        create_conversation(
            connection,
            conversation_id="CONV-01",
            created_at_utc="2026-03-01T00:00:00Z",
        )

    barrier = Barrier(2)

    def attempt(number: int) -> str:
        barrier.wait()

        try:
            create_pending_preview(
                database_path,
                preview_id=f"PREVIEW-{number}",
                conversation_id="CONV-01",
                action_code="ACT-21",
                payload={"order_id": f"ORDER-{number}"},
                created_at_utc="2026-03-01T00:01:00Z",
                audit_event_id=f"AUDIT-{number}",
            )
            return "created"
        except ConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, [1, 2]))

    assert sorted(results) == ["conflict", "created"]