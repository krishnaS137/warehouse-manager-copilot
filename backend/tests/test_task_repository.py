from contextlib import closing

from app.db.connection import connect_database, write_transaction
from app.db.schema import initialize_database
from app.repositories.tasks import (
    get_active_pick_task_for_order,
    get_task,
)


def test_repository_reads_task_and_staff_name(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        connection.execute(
            """
            INSERT INTO staff (staff_id, full_name)
            VALUES (?, ?)
            """,
            ("STAFF-01", "Fictional Worker"),
        )

        connection.execute(
            """
            INSERT INTO orders (order_id, status, priority)
            VALUES (?, ?, ?)
            """,
            ("ORDER-01", "PICKING", "NORMAL"),
        )

        connection.execute(
            """
            INSERT INTO tasks (
                task_id,
                task_type,
                status,
                assigned_staff_id,
                order_id,
                created_at_utc
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "TASK-01",
                "PICK",
                "OPEN",
                "STAFF-01",
                "ORDER-01",
                "2026-03-01T00:00:00Z",
            ),
        )

    with closing(connect_database(database_path)) as connection:
        task = get_task(connection, task_id="TASK-01")
        active = get_active_pick_task_for_order(
            connection,
            order_id="ORDER-01",
        )

    assert task.assigned_staff_name == "Fictional Worker"
    assert active is not None
    assert active.task_id == "TASK-01"


def test_no_active_pick_task_returns_none(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with closing(connect_database(database_path)) as connection:
        result = get_active_pick_task_for_order(
            connection,
            order_id="ORDER-UNKNOWN",
        )

    assert result is None