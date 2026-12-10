import pytest

from app.db.connection import write_transaction
from app.db.schema import initialize_database
from app.services.tasks import read_task
from app.utils.errors import RecordNotFoundError


def test_service_returns_task_data(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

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
                "CYCLE_COUNT",
                "OPEN",
                "2026-03-01T00:00:00Z",
            ),
        )

    result = read_task(database_path, task_id="TASK-01")

    assert result["task_id"] == "TASK-01"
    assert result["status"] == "OPEN"
    assert result["assigned_staff_id"] is None


def test_service_reports_missing_task(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with pytest.raises(RecordNotFoundError):
        read_task(database_path, task_id="MISSING")