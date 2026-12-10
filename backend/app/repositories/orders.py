import sqlite3

from app.domain.orders import (
    OrderLineProgress,
    OrderPickProgress,
    calculate_order_pick_progress,
)
from app.utils.errors import RecordNotFoundError


def get_order_pick_progress(
    connection: sqlite3.Connection,
    *,
    order_id: str,
) -> OrderPickProgress:
    """
    Read order lines and their recorded picked quantities.

    ACTIVE and DISPATCHED commitments both represent quantities that
    were picked for the order. This function does not authorize packing
    or handover.
    """
    order = connection.execute(
        """
        SELECT order_id
        FROM orders
        WHERE order_id = ?
        """,
        (order_id,),
    ).fetchone()

    if order is None:
        raise RecordNotFoundError(
            "The requested order was not found.",
            details={"order_id": order_id},
        )

    rows = connection.execute(
        """
        SELECT
            ol.line_no,
            ol.sku_id,
            ol.ordered_quantity,
            COALESCE(SUM(pc.quantity), 0) AS picked_quantity
        FROM order_lines AS ol
        LEFT JOIN pick_commitments AS pc
            ON pc.order_id = ol.order_id
           AND pc.line_no = ol.line_no
        WHERE ol.order_id = ?
        GROUP BY
            ol.order_id,
            ol.line_no,
            ol.sku_id,
            ol.ordered_quantity
        ORDER BY ol.line_no
        """,
        (order_id,),
    ).fetchall()

    lines = [
        OrderLineProgress(
            line_no=row["line_no"],
            sku_id=row["sku_id"],
            ordered_quantity=row["ordered_quantity"],
            picked_quantity=row["picked_quantity"],
        )
        for row in rows
    ]

    return calculate_order_pick_progress(lines)