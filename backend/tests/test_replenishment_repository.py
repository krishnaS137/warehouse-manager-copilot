from contextlib import closing

from app.db.connection import connect_database, write_transaction
from app.repositories.replenishment import read_replenishment_facts


def test_repository_reads_active_movement_commitment(
    replenishment_environment,
) -> None:
    database_path = replenishment_environment

    with write_transaction(database_path) as connection:
        connection.execute(
            """
            INSERT INTO tasks (
                task_id,
                task_type,
                status,
                destination_bin_id,
                created_at_utc
            )
            VALUES (?, 'REPLENISHMENT', 'OPEN', ?, ?)
            """,
            (
                "TASK-01",
                "PICK-01",
                "2026-03-10T00:00:00Z",
            ),
        )

        connection.execute(
            """
            INSERT INTO movement_commitments (
                commitment_id,
                task_id,
                sku_id,
                batch_id,
                source_bin_id,
                destination_bin_id,
                quantity,
                status,
                created_at_utc
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?)
            """,
            (
                "COMMIT-01",
                "TASK-01",
                "SKU-01",
                "BATCH-01",
                "RESERVE-01",
                "PICK-01",
                5,
                "2026-03-10T00:00:00Z",
            ),
        )

    with closing(connect_database(database_path)) as connection:
        facts = read_replenishment_facts(
            connection,
            source_bin_id="RESERVE-01",
            batch_id="BATCH-01",
            destination_bin_id="PICK-01",
        )

    assert facts.source_physical_units == 50
    assert facts.source_movement_committed_units == 5
    assert facts.destination_occupied_units == 10
    assert facts.destination_incoming_committed_units == 5
    assert facts.active_replenishment_task_id == "TASK-01"