import sqlite3


def read_zone_capacity(
    connection: sqlite3.Connection,
    *,
    zone_id: str | None = None,
):
    """
    Read physical stock per WH-01 zone.

    Physical quantities include unusable stock: QC or expiry status
    does not make stock stop occupying space.
    """
    return connection.execute(
        """
        WITH bin_stock AS (
            SELECT
                bin_id,
                SUM(quantity) AS units
            FROM stock_balances
            GROUP BY bin_id
        )
        SELECT
            z.zone_id,
            z.name,
            z.zone_type,
            z.capacity_units,

            COUNT(b.bin_id) AS total_bins,

            COALESCE(
                SUM(
                    CASE
                        WHEN COALESCE(s.units, 0) > 0 THEN 1
                        ELSE 0
                    END
                ),
                0
            ) AS occupied_bins,

            COALESCE(SUM(s.units), 0) AS occupied_units

        FROM zones AS z

        LEFT JOIN bins AS b
            ON b.zone_id = z.zone_id
           AND b.warehouse_id = z.warehouse_id

        LEFT JOIN bin_stock AS s
            ON s.bin_id = b.bin_id

        WHERE z.warehouse_id = 'WH-01'
          AND (? IS NULL OR z.zone_id = ?)

        GROUP BY
            z.zone_id,
            z.name,
            z.zone_type,
            z.capacity_units

        ORDER BY z.zone_id
        """,
        (zone_id, zone_id),
    ).fetchall()


def read_unzoned_bins(
    connection: sqlite3.Connection,
) -> int:
    return connection.execute(
        """
        SELECT COUNT(*)
        FROM bins
        WHERE warehouse_id = 'WH-01'
          AND zone_id IS NULL
        """
    ).fetchone()[0]