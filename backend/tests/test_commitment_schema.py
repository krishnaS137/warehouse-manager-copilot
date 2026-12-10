import sqlite3

import pytest

from app.db.connection import write_transaction


def insert_replenishment_task(
    connection,
    *,
    task_id: str,
    destination_bin_id: str,
    status: str = "OPEN",
) -> None:
    connection.execute(
        """
        INSERT INTO tasks (
            task_id,
            task_type,
            status,
            destination_bin_id,
            created_at_utc
        )
        VALUES (?, 'REPLENISHMENT', ?, ?, ?)
        """,
        (
            task_id,
            status,
            destination_bin_id,
            "2026-03-10T00:00:00Z",
        ),
    )


def test_two_active_replenishments_for_same_bin_are_blocked(
    replenishment_environment,
) -> None:
    database_path = replenishment_environment

    with write_transaction(database_path) as connection:
        insert_replenishment_task(
            connection,
            task_id="TASK-01",
            destination_bin_id="PICK-01",
        )

    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(database_path) as connection:
            insert_replenishment_task(
                connection,
                task_id="TASK-02",
                destination_bin_id="PICK-01",
            )


def test_different_destinations_are_not_blocked(
    replenishment_environment,
) -> None:
    database_path = replenishment_environment

    with write_transaction(database_path) as connection:
        insert_replenishment_task(
            connection,
            task_id="TASK-01",
            destination_bin_id="PICK-01",
        )
        insert_replenishment_task(
            connection,
            task_id="TASK-02",
            destination_bin_id="PICK-02",
        )


def test_replenishment_requires_destination_on_insert(
    replenishment_environment,
) -> None:
    database_path = replenishment_environment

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
                VALUES (?, 'REPLENISHMENT', 'OPEN', ?)
                """,
                ("TASK-01", "2026-03-10T00:00:00Z"),
            )