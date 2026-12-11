import sqlite3


def migrate_to_version_13(
    connection: sqlite3.Connection,
) -> None:
    """
    Add related inbound, contact and dock data.

    Existing data is not deleted or overwritten.
    """

    connection.execute(
        """
        CREATE TABLE contacts (
            contact_id TEXT PRIMARY KEY,

            kind TEXT NOT NULL
                CHECK (
                    kind IN (
                        'SUPPLIER',
                        'CARRIER',
                        'OPS_MANAGER'
                    )
                ),

            name TEXT NOT NULL,
            contact_person TEXT,
            email TEXT
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE purchase_orders (
            po_id TEXT PRIMARY KEY,

            supplier_id TEXT NOT NULL
                REFERENCES contacts(contact_id),

            created_date TEXT NOT NULL
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE deliveries (
            delivery_id TEXT PRIMARY KEY,

            warehouse_id TEXT NOT NULL
                REFERENCES warehouses(warehouse_id),

            po_id TEXT NOT NULL
                REFERENCES purchase_orders(po_id),

            expected_at_utc TEXT,

            status TEXT NOT NULL
                CHECK (
                    status IN (
                        'EXPECTED',
                        'SCHEDULED',
                        'ARRIVED',
                        'UNLOADING',
                        'RECEIVED',
                        'PARTIAL',
                        'CANCELLED'
                    )
                ),

            arrived_at_utc TEXT,
            received_at_utc TEXT
        )
        """
    )

    connection.execute(
        """
        CREATE INDEX idx_deliveries_warehouse_status
        ON deliveries (
            warehouse_id,
            status,
            delivery_id
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE delivery_lines (
            delivery_id TEXT NOT NULL
                REFERENCES deliveries(delivery_id),

            line_no INTEGER NOT NULL
                CHECK (
                    typeof(line_no) = 'integer'
                    AND line_no > 0
                ),

            sku_id TEXT NOT NULL
                REFERENCES skus(sku_id),

            expected_quantity INTEGER NOT NULL
                CHECK (
                    typeof(expected_quantity) = 'integer'
                    AND expected_quantity > 0
                ),

            received_quantity INTEGER
                CHECK (
                    received_quantity IS NULL
                    OR (
                        typeof(received_quantity) = 'integer'
                        AND received_quantity >= 0
                    )
                ),

            expiry_date TEXT,

            batch_id TEXT
                REFERENCES batches(batch_id),

            PRIMARY KEY (delivery_id, line_no)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE docks (
            dock_id TEXT PRIMARY KEY,

            warehouse_id TEXT NOT NULL
                REFERENCES warehouses(warehouse_id),

            direction TEXT NOT NULL
                CHECK (
                    direction IN ('INBOUND', 'OUTBOUND')
                ),

            active INTEGER NOT NULL DEFAULT 1
                CHECK (active IN (0, 1))
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE dock_appointments (
            appointment_id TEXT PRIMARY KEY,

            delivery_id TEXT NOT NULL
                REFERENCES deliveries(delivery_id),

            dock_id TEXT NOT NULL
                REFERENCES docks(dock_id),

            start_at_utc TEXT NOT NULL,
            end_at_utc TEXT NOT NULL,

            status TEXT NOT NULL
                CHECK (
                    status IN (
                        'BOOKED',
                        'RESCHEDULED',
                        'CANCELLED',
                        'COMPLETED'
                    )
                ),

            created_at_utc TEXT NOT NULL,

            CHECK (
                julianday(start_at_utc) IS NOT NULL
                AND julianday(end_at_utc) IS NOT NULL
                AND julianday(end_at_utc)
                    > julianday(start_at_utc)
            )
        )
        """
    )

    connection.execute(
        """
        CREATE UNIQUE INDEX
            idx_one_booked_appointment_per_delivery
        ON dock_appointments (delivery_id)
        WHERE status = 'BOOKED'
        """
    )

    # Check both insertion and updates: a reschedule must not bypass
    # warehouse, dock-direction or overlapping-booking checks.
    for operation in ("INSERT", "UPDATE"):
        connection.execute(
            f"""
            CREATE TRIGGER
                dock_appointment_guard_{operation.lower()}

            BEFORE {operation} ON dock_appointments

            WHEN NEW.status = 'BOOKED'
             AND (
                NOT EXISTS (
                    SELECT 1
                    FROM deliveries AS d
                    JOIN docks AS k
                      ON k.dock_id = NEW.dock_id
                    WHERE d.delivery_id = NEW.delivery_id
                      AND d.warehouse_id = k.warehouse_id
                      AND k.direction = 'INBOUND'
                      AND k.active = 1
                )

                OR EXISTS (
                    SELECT 1
                    FROM dock_appointments AS a
                    WHERE a.status = 'BOOKED'
                      AND a.dock_id = NEW.dock_id
                      AND a.appointment_id
                            != NEW.appointment_id
                      AND julianday(a.start_at_utc)
                            < julianday(NEW.end_at_utc)
                      AND julianday(a.end_at_utc)
                            > julianday(NEW.start_at_utc)
                )
             )

            BEGIN
                SELECT RAISE(
                    ABORT,
                    'invalid or conflicting dock appointment'
                );
            END
            """
        )

    connection.execute(
        """
        CREATE TRIGGER booked_dock_guard_update

        BEFORE UPDATE OF
            warehouse_id,
            direction,
            active
        ON docks

        WHEN EXISTS (
            SELECT 1
            FROM dock_appointments AS a
            JOIN deliveries AS d
              ON d.delivery_id = a.delivery_id

            WHERE a.dock_id = OLD.dock_id
              AND a.status = 'BOOKED'
              AND (
                    NEW.warehouse_id != d.warehouse_id
                    OR NEW.direction != 'INBOUND'
                    OR NEW.active != 1
              )
        )

        BEGIN
            SELECT RAISE(
                ABORT,
                'dock change conflicts with booked appointment'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER booked_delivery_guard_update

        BEFORE UPDATE OF warehouse_id ON deliveries

        WHEN EXISTS (
            SELECT 1
            FROM dock_appointments AS a
            JOIN docks AS k
              ON k.dock_id = a.dock_id

            WHERE a.delivery_id = OLD.delivery_id
              AND a.status = 'BOOKED'
              AND k.warehouse_id != NEW.warehouse_id
        )

        BEGIN
            SELECT RAISE(
                ABORT,
                'delivery warehouse conflicts with booked appointment'
            );
        END
        """
    )