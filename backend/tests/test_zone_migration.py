import sqlite3

import pytest

from app.db.connection import write_transaction
from app.db.schema import initialize_database


def test_bin_cannot_be_assigned_to_another_warehouse_zone(
    tmp_path,
) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        connection.executemany(
            "INSERT INTO warehouses VALUES (?, ?)",
            [
                ("WH-01", "Managed"),
                ("WH-02", "Second"),
            ],
        )

        connection.execute(
            """
            INSERT INTO zones (zone_id, warehouse_id, name)
            VALUES (?, ?, ?)
            """,
            ("ZONE-02", "WH-02", "Other zone"),
        )

    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(database_path) as connection:
            connection.execute(
                """
                INSERT INTO bins (
                    bin_id,
                    warehouse_id,
                    name,
                    zone_id
                )
                VALUES (?, ?, ?, ?)
                """,
                ("BIN-01", "WH-01", "Bin 1", "ZONE-02"),
            )