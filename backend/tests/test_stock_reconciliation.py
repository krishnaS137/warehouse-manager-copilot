from contextlib import closing

from app.db.connection import connect_database, write_transaction
from app.db.schema import initialize_database
from app.services.stock_reconciliation import reconcile_stock


def test_empty_initialized_database_reconciles(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with closing(connect_database(database_path)) as connection:
        result = reconcile_stock(connection)

    assert result.consistent
    assert result.differences == ()


def test_balance_without_ledger_is_reported(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        connection.execute(
            "INSERT INTO warehouses VALUES (?, ?)",
            ("WH-01", "Main warehouse"),
        )

        connection.execute(
            "INSERT INTO skus VALUES (?, ?, ?)",
            ("SKU-01", "Example", 0),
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

        # Deliberately bypass the movement service to simulate bad data.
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
            ("BIN-01", "BATCH-01", "SKU-01", 5),
        )

    with closing(connect_database(database_path)) as connection:
        result = reconcile_stock(connection)

    assert not result.consistent
    assert result.differences[0].difference == 5