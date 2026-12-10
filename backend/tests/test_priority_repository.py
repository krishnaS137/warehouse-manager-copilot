from contextlib import closing

from app.db.connection import connect_database
from app.repositories.order_priority import find_order_priority_context


def test_repository_reads_order_and_active_picker(
    priority_environment,
) -> None:
    _, database_path, _ = priority_environment

    with closing(connect_database(database_path)) as connection:
        context = find_order_priority_context(
            connection,
            order_id="ORDER-01",
        )

    assert context is not None
    assert context.priority == "NORMAL"
    assert context.active_picker is not None
    assert context.active_picker.staff_id == "STAFF-01"