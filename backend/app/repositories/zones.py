import sqlite3


def find_wh01_zone(
    connection: sqlite3.Connection,
    *,
    zone_id: str,
):
    return connection.execute(
        """
        SELECT zone_id, warehouse_id, name
        FROM zones
        WHERE zone_id = ?
          AND warehouse_id = 'WH-01'
        """,
        (zone_id,),
    ).fetchone()