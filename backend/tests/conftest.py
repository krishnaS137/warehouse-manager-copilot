import pytest
from fastapi.testclient import TestClient

from app.db.schema import initialize_database
from app.main import app
from app.db.connection import write_transaction
from app.services.inventory import record_inventory_movement

@pytest.fixture
def api_environment(tmp_path, monkeypatch):
    database_path = tmp_path / "api-test.db"
    initialize_database(database_path)

    monkeypatch.setenv(
        "WAREHOUSE_DB_PATH",
        str(database_path),
    )

    with TestClient(app) as client:
        yield client, database_path

@pytest.fixture
def stock_age_environment(api_environment):
    client, database_path = api_environment

    with write_transaction(database_path) as connection:
        connection.executemany(
            """
            INSERT INTO warehouses (warehouse_id, name)
            VALUES (?, ?)
            """,
            [
                ("WH-01", "Managed warehouse"),
                ("WH-02", "Second location"),
            ],
        )

        connection.execute(
            """
            INSERT INTO skus (sku_id, name, is_perishable)
            VALUES (?, ?, ?)
            """,
            ("SKU-01", "Fictional perishable", 1),
        )

        connection.executemany(
            """
            INSERT INTO bins (
                bin_id,
                warehouse_id,
                name,
                assigned_sku_id
            )
            VALUES (?, ?, ?, ?)
            """,
            [
                ("BIN-01", "WH-01", "Main bin", "SKU-01"),
                ("BIN-02", "WH-02", "Test bin", "SKU-01"),
            ],
        )

        connection.executemany(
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
            [
                (
                    "BATCH-KNOWN",
                    "SKU-01",
                    "2026-03-01",
                    "2026-03-10",
                    "PASS",
                ),
                (
                    "BATCH-UNKNOWN",
                    "SKU-01",
                    None,
                    None,
                    "UNASSESSED",
                ),
                (
                    "BATCH-WH02",
                    "SKU-01",
                    "2026-03-01",
                    "2026-03-10",
                    "PASS",
                ),
            ],
        )

        for movement_id, bin_id, batch_id in [
            ("MOV-01", "BIN-01", "BATCH-KNOWN"),
            ("MOV-02", "BIN-01", "BATCH-UNKNOWN"),
            ("MOV-03", "BIN-02", "BATCH-WH02"),
        ]:
            record_inventory_movement(
                connection,
                movement_id=movement_id,
                bin_id=bin_id,
                batch_id=batch_id,
                sku_id="SKU-01",
                quantity_delta=10,
                movement_type="OPENING",
                occurred_at="2026-03-01T00:00:00Z",
                reference_type="TEST",
                reference_id="FIXTURE-01",
            )

    return client, database_path

@pytest.fixture
def priority_environment(api_environment):
    client, database_path = api_environment

    with write_transaction(database_path) as connection:
        connection.execute(
            """
            INSERT INTO orders (order_id, status, priority)
            VALUES (?, ?, ?)
            """,
            ("ORDER-01", "PICKING", "NORMAL"),
        )

        connection.execute(
            """
            INSERT INTO staff (staff_id, full_name)
            VALUES (?, ?)
            """,
            ("STAFF-01", "Fictional Picker"),
        )

        connection.execute(
            """
            INSERT INTO tasks (
                task_id,
                task_type,
                status,
                assigned_staff_id,
                order_id,
                created_at_utc
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "TASK-01",
                "PICK",
                "OPEN",
                "STAFF-01",
                "ORDER-01",
                "2026-03-01T00:00:00Z",
            ),
        )

    created = client.post("/api/conversations")
    conversation_id = created.json()["data"]["conversation_id"]

    return client, database_path, conversation_id

@pytest.fixture
def replenishment_environment(api_environment):
    _, database_path = api_environment

    with write_transaction(database_path) as connection:
        connection.execute(
            """
            INSERT INTO warehouses (warehouse_id, name)
            VALUES (?, ?)
            """,
            ("WH-01", "Managed warehouse"),
        )

        connection.execute(
            """
            INSERT INTO skus (sku_id, name, is_perishable)
            VALUES (?, ?, ?)
            """,
            ("SKU-01", "Fictional item", 1),
        )

        connection.executemany(
            """
            INSERT INTO bins (
                bin_id,
                warehouse_id,
                name,
                assigned_sku_id,
                bin_category,
                capacity_units
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    "RESERVE-01",
                    "WH-01",
                    "Reserve",
                    "SKU-01",
                    "RESERVE",
                    100,
                ),
                (
                    "PICK-01",
                    "WH-01",
                    "Pick",
                    "SKU-01",
                    "PICK",
                    40,
                ),
                (
                    "PICK-02",
                    "WH-01",
                    "Another pick bin",
                    "SKU-01",
                    "PICK",
                    40,
                ),
            ],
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
                "2026-03-20",
                "PASS",
            ),
        )

        for movement_id, bin_id, quantity in [
            ("OPEN-RESERVE", "RESERVE-01", 50),
            ("OPEN-PICK", "PICK-01", 10),
        ]:
            record_inventory_movement(
                connection,
                movement_id=movement_id,
                bin_id=bin_id,
                batch_id="BATCH-01",
                sku_id="SKU-01",
                quantity_delta=quantity,
                movement_type="OPENING",
                occurred_at="2026-03-01T00:00:00Z",
                reference_type="TEST",
                reference_id="OPENING-01",
            )

    return database_path

@pytest.fixture
def daily_insight_environment(api_environment):
    client, database_path = api_environment

    with write_transaction(database_path) as connection:
        connection.execute(
            "INSERT INTO warehouses VALUES (?, ?)",
            ("WH-01", "Managed warehouse"),
        )

        connection.execute(
            "INSERT INTO skus VALUES (?, ?, ?)",
            ("SKU-01", "Fictional item", 0),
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
            INSERT INTO daily_plans (
                business_date,
                planned_receipt_units,
                planned_dispatch_units
            )
            VALUES (?, ?, ?)
            """,
            ("2026-03-10", 10, 10),
        )

        connection.execute(
            """
            INSERT INTO daily_actual_coverage (
                business_date,
                receipts_complete,
                dispatches_complete
            )
            VALUES (?, ?, ?)
            """,
            ("2026-03-10", 1, 1),
        )

        record_inventory_movement(
            connection,
            movement_id="RECEIPT-01",
            bin_id="BIN-01",
            batch_id="BATCH-01",
            sku_id="SKU-01",
            quantity_delta=20,
            movement_type="RECEIPT",
            occurred_at="2026-03-10T04:00:00Z",
            reference_type="TEST",
            reference_id="RECEIPT-REF",
        )

        record_inventory_movement(
            connection,
            movement_id="DISPATCH-01",
            bin_id="BIN-01",
            batch_id="BATCH-01",
            sku_id="SKU-01",
            quantity_delta=-5,
            movement_type="DISPATCH",
            occurred_at="2026-03-10T06:00:00Z",
            reference_type="TEST",
            reference_id="DISPATCH-REF",
        )

        connection.execute(
            """
            INSERT INTO cycle_counts (
                count_id,
                sku_id,
                bin_id,
                status,
                expected_quantity,
                counted_quantity,
                completed_at_utc
            )
            VALUES (?, ?, ?, 'COMPLETED', ?, ?, ?)
            """,
            (
                "COUNT-01",
                "SKU-01",
                "BIN-01",
                15,
                13,
                "2026-03-10T08:00:00Z",
            ),
        )

    return client, database_path