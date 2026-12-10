import sqlite3
from contextlib import closing

import pytest

from app.db.connection import connect_database, write_transaction
from app.db.schema import SCHEMA_VERSION, initialize_database


def insert_reference_data(connection: sqlite3.Connection) -> None:
    """Create minimal fictional records for schema tests."""

    connection.execute(
        """
        INSERT INTO warehouses (warehouse_id, name)
        VALUES (?, ?)
        """,
        ("WH-01", "Main warehouse"),
    )

    connection.executemany(
        """
        INSERT INTO skus (sku_id, name, is_perishable)
        VALUES (?, ?, ?)
        """,
        [
            ("SKU-01", "Product A", 0),
            ("SKU-02", "Product B", 1),
        ],
    )

    connection.execute(
        """
        INSERT INTO bins (
            bin_id,
            warehouse_id,
            name,
            assigned_sku_id
        )
        VALUES (?, ?, ?, ?)
        """,
        ("BIN-01", "WH-01", "Pick bin 1", "SKU-01"),
    )

    connection.executemany(
        """
        INSERT INTO batches (
            batch_id,
            sku_id,
            received_on,
            expires_on
        )
        VALUES (?, ?, ?, ?)
        """,
        [
            ("BATCH-01", "SKU-01", "2026-01-01", None),
            ("BATCH-02", "SKU-02", "2026-01-02", "2026-02-01"),
        ],
    )


def test_initialize_creates_schema_and_is_repeatable(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"

    initialize_database(database_path)
    initialize_database(database_path)

    with closing(connect_database(database_path)) as connection:
        version = connection.execute(
            "PRAGMA user_version"
        ).fetchone()[0]

        rows = connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
            """
        ).fetchall()

    table_names = {row["name"] for row in rows}

    assert version == SCHEMA_VERSION
    assert {
        "warehouses",
        "skus",
        "bins",
        "batches",
        "stock_balances",
    }.issubset(table_names)


def test_unknown_schema_version_is_refused(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"

    with write_transaction(database_path) as connection:
        connection.execute("PRAGMA user_version = 999")

    with pytest.raises(RuntimeError, match="Unsupported"):
        initialize_database(database_path)


def test_matching_bin_and_batch_can_hold_stock(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        insert_reference_data(connection)

        connection.execute(
            """
            INSERT INTO stock_balances (
                bin_id,
                batch_id,
                sku_id,
                quantity
            )
            VALUES (?, ?, ?, ?)
            """,
            ("BIN-01", "BATCH-01", "SKU-01", 20),
        )

    with closing(connect_database(database_path)) as connection:
        row = connection.execute(
            "SELECT quantity FROM stock_balances"
        ).fetchone()

    assert row["quantity"] == 20


def test_bin_cannot_hold_a_different_sku(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        insert_reference_data(connection)

    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(database_path) as connection:
            connection.execute(
                """
                INSERT INTO stock_balances (
                    bin_id,
                    batch_id,
                    sku_id,
                    quantity
                )
                VALUES (?, ?, ?, ?)
                """,
                ("BIN-01", "BATCH-02", "SKU-02", 10),
            )


def test_batch_must_match_stock_sku(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        insert_reference_data(connection)

    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(database_path) as connection:
            connection.execute(
                """
                INSERT INTO stock_balances (
                    bin_id,
                    batch_id,
                    sku_id,
                    quantity
                )
                VALUES (?, ?, ?, ?)
                """,
                ("BIN-01", "BATCH-02", "SKU-01", 10),
            )


def test_bin_sku_cannot_change_while_stock_references_it(
    tmp_path,
) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        insert_reference_data(connection)

        connection.execute(
            """
            INSERT INTO stock_balances (
                bin_id,
                batch_id,
                sku_id,
                quantity
            )
            VALUES (?, ?, ?, ?)
            """,
            ("BIN-01", "BATCH-01", "SKU-01", 20),
        )

    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(database_path) as connection:
            connection.execute(
                """
                UPDATE bins
                SET assigned_sku_id = ?
                WHERE bin_id = ?
                """,
                ("SKU-02", "BIN-01"),
            )


def test_negative_stock_quantity_is_rejected(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        insert_reference_data(connection)

    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(database_path) as connection:
            connection.execute(
                """
                INSERT INTO stock_balances (
                    bin_id,
                    batch_id,
                    sku_id,
                    quantity
                )
                VALUES (?, ?, ?, ?)
                """,
                ("BIN-01", "BATCH-01", "SKU-01", -1),
            )