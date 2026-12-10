import sqlite3


def migrate_to_version_10(connection: sqlite3.Connection) -> None:
    """Add shared data needed by INS-02 and INS-07."""

    connection.execute(
        """
        CREATE TABLE daily_plans (
            business_date TEXT PRIMARY KEY,

            planned_receipt_units INTEGER
                CHECK (
                    planned_receipt_units IS NULL
                    OR (
                        typeof(planned_receipt_units) = 'integer'
                        AND planned_receipt_units >= 0
                    )
                ),

            planned_dispatch_units INTEGER
                CHECK (
                    planned_dispatch_units IS NULL
                    OR (
                        typeof(planned_dispatch_units) = 'integer'
                        AND planned_dispatch_units >= 0
                    )
                )
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE daily_actual_coverage (
            business_date TEXT PRIMARY KEY,

            receipts_complete INTEGER NOT NULL
                CHECK (receipts_complete IN (0, 1)),

            dispatches_complete INTEGER NOT NULL
                CHECK (dispatches_complete IN (0, 1))
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE cycle_counts (
            count_id TEXT PRIMARY KEY,

            sku_id TEXT NOT NULL,
            bin_id TEXT NOT NULL,

            status TEXT NOT NULL
                CHECK (status IN ('PLANNED', 'COMPLETED')),

            expected_quantity INTEGER
                CHECK (
                    expected_quantity IS NULL
                    OR (
                        typeof(expected_quantity) = 'integer'
                        AND expected_quantity >= 0
                    )
                ),

            counted_quantity INTEGER
                CHECK (
                    counted_quantity IS NULL
                    OR (
                        typeof(counted_quantity) = 'integer'
                        AND counted_quantity >= 0
                    )
                ),

            completed_at_utc TEXT,

            CHECK (
                status != 'COMPLETED'
                OR (
                    expected_quantity IS NOT NULL
                    AND counted_quantity IS NOT NULL
                    AND completed_at_utc IS NOT NULL
                )
            ),

            FOREIGN KEY (bin_id, sku_id)
                REFERENCES bins(bin_id, assigned_sku_id)
        )
        """
    )

    connection.execute(
        """
        CREATE INDEX idx_cycle_counts_bin_sku_status
        ON cycle_counts (bin_id, sku_id, status)
        """
    )