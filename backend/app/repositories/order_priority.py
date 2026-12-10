import sqlite3

from app.domain.order_priority import ActivePicker, OrderPriorityContext


def find_order_priority_context(
    connection: sqlite3.Connection,
    *,
    order_id: str,
) -> OrderPriorityContext | None:
    """
    Read current order and active picking-task facts.

    This function does not change any records.
    """
    order = connection.execute(
        """
        SELECT order_id, status, priority
        FROM orders
        WHERE order_id = ?
        """,
        (order_id,),
    ).fetchone()

    if order is None:
        return None

    task = connection.execute(
        """
        SELECT
            t.task_id,
            t.assigned_staff_id,
            s.full_name AS staff_name
        FROM tasks AS t
        LEFT JOIN staff AS s
            ON s.staff_id = t.assigned_staff_id
        WHERE t.order_id = ?
          AND t.task_type = 'PICK'
          AND t.status IN ('OPEN', 'IN_PROGRESS')
        """,
        (order_id,),
    ).fetchone()

    active_picker = None

    if task is not None:
        active_picker = ActivePicker(
            task_id=task["task_id"],
            staff_id=task["assigned_staff_id"],
            staff_name=task["staff_name"],
        )

    return OrderPriorityContext(
        order_id=order["order_id"],
        status=order["status"],
        priority=order["priority"],
        active_picker=active_picker,
    )