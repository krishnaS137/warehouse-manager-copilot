import sqlite3
from contextlib import closing

import pytest

from app.db.connection import connect_database, write_transaction
from app.db.schema import initialize_database
from app.services.inventory import record_inventory_movement


@pytest.fixture
def warehouse_database(tmp_path):
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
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

    return database_path


def record(
    connection: sqlite3.Connection,
    movement_id: str,
    quantity_delta: int,
    occurred_at: str = "2026-01-01T00:00:00Z",
) -> None:
    """Short helper for these tests."""
    record_inventory_movement(
        connection,
        movement_id=movement_id,
        bin_id="BIN-01",
        batch_id="BATCH-01",
        sku_id="SKU-01",
        quantity_delta=quantity_delta,
        movement_type="ADJUSTMENT",
        occurred_at=occurred_at,
        reference_type="TEST",
        reference_id="TEST-01",
    )


def read_balance_and_ledger(database_path) -> tuple[int, int]:
    with closing(connect_database(database_path)) as connection:
        balance = connection.execute(
            """
            SELECT quantity
            FROM stock_balances
            WHERE bin_id = ? AND batch_id = ?
            """,
            ("BIN-01", "BATCH-01"),
        ).fetchone()

        ledger = connection.execute(
            """
            SELECT COALESCE(SUM(quantity_delta), 0) AS total
            FROM inventory_movements
            WHERE bin_id = ? AND batch_id = ?
            """,
            ("BIN-01", "BATCH-01"),
        ).fetchone()

    return (balance["quantity"] if balance else 0, ledger["total"])


def test_movement_updates_balance_and_ledger(
    warehouse_database,
) -> None:
    with write_transaction(warehouse_database) as connection:
        record(connection, "MOV-01", 20)
        record(connection, "MOV-02", -7)

    balance, ledger_total = read_balance_and_ledger(
        warehouse_database
    )

    assert balance == 13
    assert ledger_total == 13


def test_insufficient_stock_changes_nothing(
    warehouse_database,
) -> None:
    with write_transaction(warehouse_database) as connection:
        record(connection, "MOV-01", 5)

    with pytest.raises(ValueError, match="Insufficient"):
        with write_transaction(warehouse_database) as connection:
            record(connection, "MOV-02", -6)

    assert read_balance_and_ledger(warehouse_database) == (5, 5)


def test_duplicate_movement_rolls_back_its_balance_change(
    warehouse_database,
) -> None:
    with write_transaction(warehouse_database) as connection:
        record(connection, "MOV-01", 10)

        # Even though the exception is caught inside the outer
        # transaction, the failed operation's savepoint rolls back.
        with pytest.raises(sqlite3.IntegrityError):
            record(connection, "MOV-01", 4)

    assert read_balance_and_ledger(warehouse_database) == (10, 10)


def test_outer_transaction_failure_rolls_back_everything(
    warehouse_database,
) -> None:
    with pytest.raises(RuntimeError, match="Simulated failure"):
        with write_transaction(warehouse_database) as connection:
            record(connection, "MOV-01", 10)
            record(connection, "MOV-02", 5)

            raise RuntimeError("Simulated failure")

    assert read_balance_and_ledger(warehouse_database) == (0, 0)


def test_movement_requires_active_transaction(
    warehouse_database,
) -> None:
    with closing(connect_database(warehouse_database)) as connection:
        with pytest.raises(RuntimeError, match="active transaction"):
            record(connection, "MOV-01", 10)


@pytest.mark.parametrize(
    "quantity",
    [0, True, 1.5],
)
def test_invalid_quantities_are_rejected(
    warehouse_database,
    quantity,
) -> None:
    with pytest.raises(ValueError, match="nonzero integer"):
        with write_transaction(warehouse_database) as connection:
            record(connection, "MOV-01", quantity)

    assert read_balance_and_ledger(warehouse_database) == (0, 0)


def test_timestamp_must_be_utc(warehouse_database) -> None:
    with pytest.raises(ValueError, match="must be in UTC"):
        with write_transaction(warehouse_database) as connection:
            record(
                connection,
                "MOV-01",
                10,
                occurred_at="2026-01-01T05:30:00+05:30",
            )

    assert read_balance_and_ledger(warehouse_database) == (0, 0)