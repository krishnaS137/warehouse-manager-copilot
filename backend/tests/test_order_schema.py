import sqlite3
from contextlib import closing

import pytest

from app.db.connection import connect_database, write_transaction
from app.db.schema import initialize_database


@pytest.fixture
def order_database(tmp_path):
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

        connection.executemany(
            """
            INSERT INTO skus (sku_id, name, is_perishable)
            VALUES (?, ?, ?)
            """,
            [
                ("SKU-01", "Product A", 0),
                ("SKU-02", "Product B", 0),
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
            INSERT INTO orders (order_id, status, priority)
            VALUES (?, ?, ?)
            """,
            ("ORDER-01", "PICKING", "HIGH"),
        )

        connection.execute(
            """
            INSERT INTO order_lines (
                order_id,
                line_no,
                sku_id,
                ordered_quantity
            )
            VALUES (?, ?, ?, ?)
            """,
            ("ORDER-01", 1, "SKU-01", 100),
        )

    return database_path


def insert_commitment(
    connection: sqlite3.Connection,
    commitment_id: str,
    quantity: int,
) -> None:
    connection.execute(
        """
        INSERT INTO pick_commitments (
            commitment_id,
            order_id,
            line_no,
            sku_id,
            batch_id,
            source_bin_id,
            quantity,
            source_pick_task_id,
            recorded_at_utc
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            commitment_id,
            "ORDER-01",
            1,
            "SKU-01",
            "BATCH-01",
            "BIN-01",
            quantity,
            "TASK-01",
            "2026-01-01T00:00:00Z",
        ),
    )


def test_multiple_partial_commitments_can_complete_a_line(
    order_database,
) -> None:
    with write_transaction(order_database) as connection:
        insert_commitment(connection, "PICK-01", 60)
        insert_commitment(connection, "PICK-02", 40)

    with closing(connect_database(order_database)) as connection:
        result = connection.execute(
            """
            SELECT SUM(quantity) AS total
            FROM pick_commitments
            WHERE order_id = ? AND line_no = ?
            """,
            ("ORDER-01", 1),
        ).fetchone()

    assert result["total"] == 100


def test_commitment_cannot_overpick_order_line(
    order_database,
) -> None:
    with write_transaction(order_database) as connection:
        insert_commitment(connection, "PICK-01", 60)

    with pytest.raises(
        sqlite3.IntegrityError,
        match="exceeds order line",
    ):
        with write_transaction(order_database) as connection:
            insert_commitment(connection, "PICK-02", 41)


def test_updating_commitment_cannot_overpick(
    order_database,
) -> None:
    with write_transaction(order_database) as connection:
        insert_commitment(connection, "PICK-01", 60)
        insert_commitment(connection, "PICK-02", 40)

    with pytest.raises(
        sqlite3.IntegrityError,
        match="exceeds order line",
    ):
        with write_transaction(order_database) as connection:
            connection.execute(
                """
                UPDATE pick_commitments
                SET quantity = ?
                WHERE commitment_id = ?
                """,
                (41, "PICK-02"),
            )


def test_order_quantity_cannot_be_reduced_below_picked(
    order_database,
) -> None:
    with write_transaction(order_database) as connection:
        insert_commitment(connection, "PICK-01", 60)

    with pytest.raises(
        sqlite3.IntegrityError,
        match="below picked quantity",
    ):
        with write_transaction(order_database) as connection:
            connection.execute(
                """
                UPDATE order_lines
                SET ordered_quantity = ?
                WHERE order_id = ? AND line_no = ?
                """,
                (59, "ORDER-01", 1),
            )


def test_commitment_must_match_order_line_sku(
    order_database,
) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(order_database) as connection:
            connection.execute(
                """
                INSERT INTO pick_commitments (
                    commitment_id,
                    order_id,
                    line_no,
                    sku_id,
                    batch_id,
                    source_bin_id,
                    quantity,
                    source_pick_task_id,
                    recorded_at_utc
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "PICK-WRONG",
                    "ORDER-01",
                    1,
                    "SKU-02",
                    "BATCH-01",
                    "BIN-01",
                    10,
                    "TASK-01",
                    "2026-01-01T00:00:00Z",
                ),
            )