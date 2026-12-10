import sqlite3
from dataclasses import dataclass

from app.utils.errors import RecordNotFoundError


@dataclass(frozen=True)
class StoredTask:
    task_id: str
    task_type: str
    status: str

    assigned_staff_id: str | None
    assigned_staff_name: str | None

    order_id: str | None
    due_at_utc: str | None
    estimated_minutes: int | None
    created_at_utc: str


def get_task(
    connection: sqlite3.Connection,
    *,
    task_id: str,
) -> StoredTask:
    """Read one task and its assigned staff member, if any."""
    row = connection.execute(
        """
        SELECT
            t.task_id,
            t.task_type,
            t.status,
            t.assigned_staff_id,
            s.full_name AS assigned_staff_name,
            t.order_id,
            t.due_at_utc,
            t.estimated_minutes,
            t.created_at_utc
        FROM tasks AS t
        LEFT JOIN staff AS s
            ON s.staff_id = t.assigned_staff_id
        WHERE t.task_id = ?
        """,
        (task_id,),
    ).fetchone()

    if row is None:
        raise RecordNotFoundError(
            "The requested task was not found."
        )

    return StoredTask(
        task_id=row["task_id"],
        task_type=row["task_type"],
        status=row["status"],
        assigned_staff_id=row["assigned_staff_id"],
        assigned_staff_name=row["assigned_staff_name"],
        order_id=row["order_id"],
        due_at_utc=row["due_at_utc"],
        estimated_minutes=row["estimated_minutes"],
        created_at_utc=row["created_at_utc"],
    )


def get_active_pick_task_for_order(
    connection: sqlite3.Connection,
    *,
    order_id: str,
) -> StoredTask | None:
    """Return the active picking task for an order, if one exists."""
    row = connection.execute(
        """
        SELECT task_id
        FROM tasks
        WHERE order_id = ?
          AND task_type = 'PICK'
          AND status IN ('OPEN', 'IN_PROGRESS')
        """,
        (order_id,),
    ).fetchone()

    if row is None:
        return None

    return get_task(connection, task_id=row["task_id"])