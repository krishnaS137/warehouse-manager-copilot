import sqlite3


def sku_exists(
    connection: sqlite3.Connection,
    *,
    sku_id: str,
) -> bool:
    row = connection.execute(
        "SELECT 1 FROM skus WHERE sku_id = ?",
        (sku_id,),
    ).fetchone()

    return row is not None


def read_sku_ids(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        "SELECT sku_id FROM skus ORDER BY sku_id"
    ).fetchall()

    return [row["sku_id"] for row in rows]


def read_wh01_zone_ids(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        """
        SELECT zone_id
        FROM zones
        WHERE warehouse_id = 'WH-01'
        ORDER BY zone_id
        """
    ).fetchall()

    return [row["zone_id"] for row in rows]


def read_wh01_bins(
    connection: sqlite3.Connection,
    *,
    sku_id: str | None = None,
    bin_id: str | None = None,
    zone_id: str | None = None,
):
    """
    Read WH-01 bins matching supplied filters.

    Only fixed application-owned SQL clauses are appended; values are
    always supplied as parameters.
    """
    query = """
        SELECT
            bin_id,
            assigned_sku_id,
            zone_id
        FROM bins
        WHERE warehouse_id = 'WH-01'
    """

    parameters: list[str] = []

    if sku_id is not None:
        query += " AND assigned_sku_id = ?"
        parameters.append(sku_id)

    if bin_id is not None:
        query += " AND bin_id = ?"
        parameters.append(bin_id)

    if zone_id is not None:
        query += " AND zone_id = ?"
        parameters.append(zone_id)

    query += " ORDER BY bin_id"

    return connection.execute(query, parameters).fetchall()