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