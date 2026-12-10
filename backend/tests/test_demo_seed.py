from contextlib import closing
from datetime import datetime, timezone

import pytest

from app.core.clock import RequestClock
from app.db.connection import connect_database, write_transaction
from app.db.schema import initialize_database
from app.services.demo_seed import DemoSeedError, seed_demo_data
from app.services.stock_reconciliation import reconcile_stock


def fixed_clock() -> RequestClock:
    return RequestClock.capture(
        datetime(2026, 3, 10, 6, 0, tzinfo=timezone.utc)
    )


def test_seed_creates_balances_and_matching_ledger(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    count = seed_demo_data(database_path, clock=fixed_clock())

    with closing(connect_database(database_path)) as connection:
        balance_count = connection.execute(
            "SELECT COUNT(*) AS total FROM stock_balances"
        ).fetchone()["total"]

        result = reconcile_stock(connection)

    assert count == 3
    assert balance_count == 3
    assert result.consistent


def test_seed_refuses_database_with_existing_data(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        connection.execute(
            """
            INSERT INTO warehouses (warehouse_id, name)
            VALUES (?, ?)
            """,
            ("EXISTING", "Existing warehouse"),
        )

    with pytest.raises(DemoSeedError, match="empty database"):
        seed_demo_data(database_path, clock=fixed_clock())

    with closing(connect_database(database_path)) as connection:
        rows = connection.execute(
            "SELECT warehouse_id FROM warehouses"
        ).fetchall()

    assert [row["warehouse_id"] for row in rows] == ["EXISTING"]


def test_second_seed_attempt_is_refused(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    seed_demo_data(database_path, clock=fixed_clock())

    with pytest.raises(DemoSeedError):
        seed_demo_data(database_path, clock=fixed_clock())