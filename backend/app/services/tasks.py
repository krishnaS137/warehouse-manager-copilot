from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.db.connection import connect_database
from app.repositories.tasks import get_task


def read_task(
    database_path: str | Path,
    *,
    task_id: str,
) -> dict[str, Any]:
    """
    Read a task for the API.

    This is read-only and does not change task or order status.
    """
    if not isinstance(task_id, str) or not task_id.strip():
        raise ValueError("Task ID cannot be empty.")

    with closing(connect_database(database_path)) as connection:
        task = get_task(connection, task_id=task_id)

    return asdict(task)