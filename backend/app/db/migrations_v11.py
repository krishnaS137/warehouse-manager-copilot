import sqlite3


def migrate_to_version_11(connection: sqlite3.Connection) -> None:
    """
    Add warehouse zones and optional bin-to-zone assignments.

    Existing bins remain unassigned until their real fictional seed
    data is supplied. The migration does not invent zone membership.
    """
    connection.execute(
        """
        CREATE TABLE zones (
            zone_id TEXT PRIMARY KEY,
            warehouse_id TEXT NOT NULL,
            name TEXT NOT NULL,

            FOREIGN KEY (warehouse_id)
                REFERENCES warehouses(warehouse_id)
        )
        """
    )

    connection.execute(
        """
        ALTER TABLE bins
        ADD COLUMN zone_id TEXT REFERENCES zones(zone_id)
        """
    )

    connection.execute(
        """
        CREATE INDEX idx_bins_warehouse_zone
        ON bins (warehouse_id, zone_id, bin_id)
        """
    )

    connection.execute(
        """
        CREATE TRIGGER bin_zone_warehouse_check_insert
        BEFORE INSERT ON bins
        WHEN NEW.zone_id IS NOT NULL
         AND NOT EXISTS (
             SELECT 1
             FROM zones
             WHERE zone_id = NEW.zone_id
               AND warehouse_id = NEW.warehouse_id
         )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Bin and zone must belong to the same warehouse'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER bin_zone_warehouse_check_update
        BEFORE UPDATE OF zone_id, warehouse_id ON bins
        WHEN NEW.zone_id IS NOT NULL
         AND NOT EXISTS (
             SELECT 1
             FROM zones
             WHERE zone_id = NEW.zone_id
               AND warehouse_id = NEW.warehouse_id
         )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Bin and zone must belong to the same warehouse'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER zone_warehouse_change_check
        BEFORE UPDATE OF warehouse_id ON zones
        WHEN EXISTS (
            SELECT 1
            FROM bins
            WHERE zone_id = OLD.zone_id
              AND warehouse_id != NEW.warehouse_id
        )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Zone warehouse change conflicts with assigned bins'
            );
        END
        """
    )