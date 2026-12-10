import sqlite3
from pathlib import Path

from app.core.clock import RequestClock
from app.db.connection import write_transaction
from app.domain.demo_data import build_demo_batches
from app.services.inventory import record_inventory_movement


class DemoSeedError(RuntimeError):
    pass


def _database_has_rows(connection: sqlite3.Connection) -> bool:
    """
    Check all application tables for existing rows.

    SQLite's internal sequence table is ignored.
    """
    tables = connection.execute(
        """
        SELECT name
        FROM sqlite_master
        WHERE type = 'table'
          AND name NOT LIKE 'sqlite_%'
        """
    ).fetchall()

    for row in tables:
        # Table names come from SQLite's own schema, not user input.
        # Escape quotes before using an identifier in SQL.
        table_name = row["name"].replace('"', '""')

        existing = connection.execute(
            f'SELECT 1 FROM "{table_name}" LIMIT 1'
        ).fetchone()

        if existing is not None:
            return True

    return False


def seed_demo_data(
    database_path: str | Path,
    *,
    clock: RequestClock,
) -> int:
    """
    Seed a small fictional inventory fixture into an empty database.

    Returns the number of batches created.

    This function does not initialize the schema and does not delete,
    reset or overwrite existing data.
    """
    batches = build_demo_batches(clock.business_date)

    with write_transaction(database_path) as connection:
        if _database_has_rows(connection):
            raise DemoSeedError(
                "Demo seed requires an empty database. "
                "No data was changed."
            )

        connection.execute(
            """
            INSERT INTO warehouses (warehouse_id, name)
            VALUES (?, ?)
            """,
            ("WH-01", "Fictional managed warehouse"),
        )

        connection.execute(
            """
            INSERT INTO skus (sku_id, name, is_perishable)
            VALUES (?, ?, ?)
            """,
            ("DEMO-SKU-01", "Fictional perishable item", 1),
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
            (
                "DEMO-BIN-01",
                "WH-01",
                "Fictional bin",
                "DEMO-SKU-01",
            ),
        )

        for batch in batches:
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
                    batch.batch_id,
                    "DEMO-SKU-01",
                    batch.received_on.isoformat(),
                    (
                        batch.expires_on.isoformat()
                        if batch.expires_on
                        else None
                    ),
                    "PASS",
                ),
            )

            record_inventory_movement(
                connection,
                movement_id=f"OPEN-{batch.batch_id}",
                bin_id="DEMO-BIN-01",
                batch_id=batch.batch_id,
                sku_id="DEMO-SKU-01",
                quantity_delta=batch.quantity,
                movement_type="OPENING",
                occurred_at=clock.as_of_utc.isoformat(),
                reference_type="DEMO_SEED",
                reference_id="DEMO-OPENING",
            )

    return len(batches)