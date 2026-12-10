import sqlite3


def read_completed_counts(
    connection: sqlite3.Connection,
    *,
    sku_id: str | None = None,
    bin_id: str | None = None,
    zone_id: str | None = None,
):
    """
    Read completed WH-01 counts matching the supplied SKU/bin filters.

    The SQL structure is application-owned; filter values are passed
    as parameters, never interpolated into the query.
    """
    query = """
        SELECT
            c.count_id,
            c.sku_id,
            c.bin_id,
            c.expected_quantity,
            c.counted_quantity,
            c.completed_at_utc
        FROM cycle_counts AS c
        JOIN bins AS b
            ON b.bin_id = c.bin_id
        WHERE c.status = 'COMPLETED'
          AND b.warehouse_id = 'WH-01'
    """

    parameters: list[str] = []

    if sku_id is not None:
        query += " AND c.sku_id = ?"
        parameters.append(sku_id)

    if bin_id is not None:
        query += " AND c.bin_id = ?"
        parameters.append(bin_id)
    
    if zone_id is not None:
        query += " AND b.zone_id = ?"
        parameters.append(zone_id)

    query += " ORDER BY c.count_id"

    return connection.execute(query, parameters).fetchall()