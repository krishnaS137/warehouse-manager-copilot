import sqlite3
from datetime import date


def read_daily_plan(
    connection: sqlite3.Connection,
    *,
    business_date: date,
):
    return connection.execute(
        """
        SELECT
            planned_receipt_units,
            planned_dispatch_units
        FROM daily_plans
        WHERE business_date = ?
        """,
        (business_date.isoformat(),),
    ).fetchone()


def read_daily_coverage(
    connection: sqlite3.Connection,
    *,
    business_date: date,
):
    return connection.execute(
        """
        SELECT receipts_complete, dispatches_complete
        FROM daily_actual_coverage
        WHERE business_date = ?
        """,
        (business_date.isoformat(),),
    ).fetchone()


def read_receipt_and_dispatch_movements(
    connection: sqlite3.Connection,
):
    return connection.execute(
        """
        SELECT
            m.movement_id,
            m.movement_type,
            m.quantity_delta,
            m.occurred_at
        FROM inventory_movements AS m
        JOIN bins AS b
            ON b.bin_id = m.bin_id
        WHERE b.warehouse_id = 'WH-01'
          AND m.movement_type IN ('RECEIPT', 'DISPATCH')
        ORDER BY m.movement_id
        """
    ).fetchall()