import sqlite3

import pytest

from app.db.connection import write_transaction
from app.db.schema import initialize_database


def create_order(connection) -> None:
    connection.execute(
        """
        INSERT INTO orders (order_id, status, priority)
        VALUES (?, ?, ?)
        """,
        ("ORDER-01", "PICKING", "HIGH"),
    )


def insert_pick_task(connection, task_id: str, status: str) -> None:
    connection.execute(
        """
        INSERT INTO tasks (
            task_id,
            task_type,
            status,
            order_id,
            created_at_utc
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            task_id,
            "PICK",
            status,
            "ORDER-01",
            "2026-03-01T00:00:00Z",
        ),
    )


def test_two_active_picking_tasks_for_same_order_are_blocked(
    tmp_path,
) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        create_order(connection)
        insert_pick_task(connection, "TASK-01", "OPEN")

    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(database_path) as connection:
            insert_pick_task(
                connection,
                "TASK-02",
                "IN_PROGRESS",
            )


def test_new_pick_task_is_allowed_after_previous_task_completes(
    tmp_path,
) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        create_order(connection)
        insert_pick_task(connection, "TASK-01", "COMPLETED")
        insert_pick_task(connection, "TASK-02", "OPEN")


def test_pick_task_requires_an_order(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(database_path) as connection:
            connection.execute(
                """
                INSERT INTO tasks (
                    task_id,
                    task_type,
                    status,
                    created_at_utc
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    "TASK-01",
                    "PICK",
                    "OPEN",
                    "2026-03-01T00:00:00Z",
                ),
            )