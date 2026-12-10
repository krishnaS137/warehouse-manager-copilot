import sqlite3


def migrate_to_version_12(
    connection: sqlite3.Connection,
) -> None:
    """
    Add explicit zone classification and unit capacity.

    Existing zones remain UNKNOWN with no capacity until real
    fictional warehouse data is supplied.
    """
    connection.execute(
        """
        ALTER TABLE zones
        ADD COLUMN zone_type TEXT NOT NULL DEFAULT 'UNKNOWN'
        CHECK (
            zone_type IN (
                'PICK',
                'RESERVE',
                'QUARANTINE',
                'DAMAGED',
                'RETURNS',
                'HOLD',
                'UNKNOWN'
            )
        )
        """
    )

    connection.execute(
        """
        ALTER TABLE zones
        ADD COLUMN capacity_units INTEGER
        CHECK (
            capacity_units IS NULL
            OR (
                typeof(capacity_units) = 'integer'
                AND capacity_units >= 0
            )
        )
        """
    )