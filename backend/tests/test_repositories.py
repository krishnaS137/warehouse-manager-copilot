from contextlib import closing
from datetime import date

import pytest

from app.db.connection import connect_database, write_transaction
from app.db.schema import initialize_database
from app.repositories.inventory import (
    find_ledger_differences,
    get_inventory_snapshot,
)
from app.repositories.orders import get_order_pick_progress
from app.services.inventory import record_inventory_movement
from app.utils.errors import RecordNotFoundError


@pytest.fixture
def repository_database(tmp_path):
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
            ("SKU-01", "Perishable product", 1),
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
            INSERT INTO batches (
                batch_id,
                sku_id,
                received_on,
                expires_on,
                quality_state
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                "BATCH-01",
                "SKU-01",
                "2026-03-01",
                "2026-03-10",
                "PASS",
            ),
        )

        record_inventory_movement(
            connection,
            movement_id="MOV-01",
            bin_id="BIN-01",
            batch_id="BATCH-01",
            sku_id="SKU-01",
            quantity_delta=100,
            movement_type="OPENING",
            occurred_at="2026-03-01T00:00:00Z",
            reference_type="SEED",
            reference_id="OPENING-01",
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
            ("ORDER-01", 1, "SKU-01", 80),
        )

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
                recorded_at_utc,
                status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "PICK-01",
                "ORDER-01",
                1,
                "SKU-01",
                "BATCH-01",
                "BIN-01",
                30,
                "TASK-01",
                "2026-03-05T00:00:00Z",
                "ACTIVE",
            ),
        )

    return database_path


def test_snapshot_reads_balance_and_active_picks(
    repository_database,
) -> None:
    with closing(connect_database(repository_database)) as connection:
        snapshot = get_inventory_snapshot(
            connection,
            bin_id="BIN-01",
            batch_id="BATCH-01",
            business_date=date(2026, 3, 10),
        )

    assert snapshot.physical_quantity == 100
    assert snapshot.active_picked_quantity == 30
    assert snapshot.eligibility.eligible


def test_snapshot_uses_supplied_business_date(
    repository_database,
) -> None:
    with closing(connect_database(repository_database)) as connection:
        snapshot = get_inventory_snapshot(
            connection,
            bin_id="BIN-01",
            batch_id="BATCH-01",
            business_date=date(2026, 3, 11),
        )

    assert not snapshot.eligibility.eligible
    assert "EXPIRED" in snapshot.eligibility.reasons


def test_missing_balance_returns_custom_error(
    repository_database,
) -> None:
    with closing(connect_database(repository_database)) as connection:
        with pytest.raises(RecordNotFoundError):
            get_inventory_snapshot(
                connection,
                bin_id="MISSING",
                batch_id="BATCH-01",
                business_date=date(2026, 3, 10),
            )


def test_order_progress_uses_recorded_commitments(
    repository_database,
) -> None:
    with closing(connect_database(repository_database)) as connection:
        progress = get_order_pick_progress(
            connection,
            order_id="ORDER-01",
        )

    assert not progress.fully_picked
    assert progress.total_ordered == 80
    assert progress.total_picked == 30
    assert progress.lines[0].remaining_quantity == 50


def test_missing_order_returns_custom_error(
    repository_database,
) -> None:
    with closing(connect_database(repository_database)) as connection:
        with pytest.raises(RecordNotFoundError):
            get_order_pick_progress(
                connection,
                order_id="MISSING",
            )


def test_matching_balance_and_ledger_have_no_difference(
    repository_database,
) -> None:
    with closing(connect_database(repository_database)) as connection:
        differences = find_ledger_differences(connection)

    assert differences == []


def test_reconciliation_reports_balance_mismatch(
    repository_database,
) -> None:
    # Deliberately bypass the inventory primitive to simulate bad data.
    with write_transaction(repository_database) as connection:
        connection.execute(
            """
            UPDATE stock_balances
            SET quantity = 105
            WHERE bin_id = ? AND batch_id = ?
            """,
            ("BIN-01", "BATCH-01"),
        )

    with closing(connect_database(repository_database)) as connection:
        differences = find_ledger_differences(connection)

    assert len(differences) == 1
    assert differences[0].balance_quantity == 105
    assert differences[0].ledger_quantity == 100
    assert differences[0].difference == 5