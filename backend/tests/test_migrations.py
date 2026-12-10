import sqlite3
from contextlib import closing

import pytest

from app.db.connection import connect_database, write_transaction
from app.db.schema import _create_version_1, initialize_database, SCHEMA_VERSION


def create_version_1_database(database_path) -> None:
    """Create a small version 1 database with one stock balance."""
    with write_transaction(database_path) as connection:
        _create_version_1(connection)
        connection.execute("PRAGMA user_version = 1")

        connection.execute(
            """
            INSERT INTO warehouses (warehouse_id, name)
            VALUES (?, ?)
            """,
            ("WH-01", "Main warehouse"),
        )

        connection.execute(
            """
            INSERT INTO skus (sku_id, name, is_perishable)
            VALUES (?, ?, ?)
            """,
            ("SKU-01", "Product A", 0),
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
            ("BIN-01", "WH-01", "Bin 1", "SKU-01"),
        )

        connection.execute(
            """
            INSERT INTO batches (batch_id, sku_id)
            VALUES (?, ?)
            """,
            ("BATCH-01", "SKU-01"),
        )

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
            ("BIN-01", "BATCH-01", "SKU-01", 10),
        )


def insert_test_movement(connection: sqlite3.Connection) -> None:
    """Insert one fictional opening movement for testing."""
    connection.execute(
        """
        INSERT INTO inventory_movements (
            movement_id,
            bin_id,
            batch_id,
            sku_id,
            quantity_delta,
            movement_type,
            occurred_at,
            reference_type,
            reference_id
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "MOV-01",
            "BIN-01",
            "BATCH-01",
            "SKU-01",
            10,
            "OPENING",
            "2026-01-01T00:00:00Z",
            "SEED",
            "OPENING-01",
        ),
    )


def test_migration_preserves_existing_stock(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"

    create_version_1_database(database_path)
    initialize_database(database_path)

    with closing(connect_database(database_path)) as connection:
        version = connection.execute(
            "PRAGMA user_version"
        ).fetchone()[0]

        stock = connection.execute(
            """
            SELECT quantity
            FROM stock_balances
            WHERE bin_id = ? AND batch_id = ?
            """,
            ("BIN-01", "BATCH-01"),
        ).fetchone()

        ledger = connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
              AND name = 'inventory_movements'
            """
        ).fetchone()

    assert version == SCHEMA_VERSION == 10
    assert stock["quantity"] == 10
    assert ledger is not None


def test_movement_cannot_be_updated(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"

    create_version_1_database(database_path)
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        insert_test_movement(connection)

    with pytest.raises(
        sqlite3.IntegrityError,
        match="cannot be updated",
    ):
        with write_transaction(database_path) as connection:
            connection.execute(
                """
                UPDATE inventory_movements
                SET quantity_delta = 99
                WHERE movement_id = ?
                """,
                ("MOV-01",),
            )


def test_movement_cannot_be_deleted(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"

    create_version_1_database(database_path)
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        insert_test_movement(connection)

    with pytest.raises(
        sqlite3.IntegrityError,
        match="cannot be deleted",
    ):
        with write_transaction(database_path) as connection:
            connection.execute(
                """
                DELETE FROM inventory_movements
                WHERE movement_id = ?
                """,
                ("MOV-01",),
            )


def test_zero_quantity_movement_is_rejected(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"

    create_version_1_database(database_path)
    initialize_database(database_path)

    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(database_path) as connection:
            connection.execute(
                """
                INSERT INTO inventory_movements (
                    movement_id,
                    bin_id,
                    batch_id,
                    sku_id,
                    quantity_delta,
                    movement_type,
                    occurred_at,
                    reference_type,
                    reference_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "MOV-ZERO",
                    "BIN-01",
                    "BATCH-01",
                    "SKU-01",
                    0,
                    "ADJUSTMENT",
                    "2026-01-01T00:00:00Z",
                    "TEST",
                    "TEST-01",
                ),
            )