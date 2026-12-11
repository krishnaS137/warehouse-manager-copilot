import sqlite3


def read_open_inbound_deliveries(
    connection: sqlite3.Connection,
):
    """
    Read open WH-01 deliveries and any booked appointment.

    Timestamps are parsed by application code so mixed valid UTC
    offsets are not incorrectly compared as SQLite text.
    """
    return connection.execute(
        """
        SELECT
            d.delivery_id,
            d.po_id,
            d.expected_at_utc,
            d.status,
            d.arrived_at_utc,

            p.supplier_id,
            c.name AS supplier_name,
            c.kind AS supplier_kind,
            c.email AS supplier_email,

            a.appointment_id,
            a.dock_id,

            a.start_at_utc
                AS appointment_start_at_utc,

            a.end_at_utc
                AS appointment_end_at_utc

        FROM deliveries AS d

        JOIN purchase_orders AS p
          ON p.po_id = d.po_id

        JOIN contacts AS c
          ON c.contact_id = p.supplier_id

        LEFT JOIN dock_appointments AS a
          ON a.delivery_id = d.delivery_id
         AND a.status = 'BOOKED'

        WHERE d.warehouse_id = 'WH-01'
          AND d.status NOT IN ('RECEIVED', 'CANCELLED')

        ORDER BY d.delivery_id
        """
    ).fetchall()