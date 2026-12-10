import sqlite3


def migrate_to_version_9(connection: sqlite3.Connection) -> None:
    """
    Add bin capacity/classification and movement commitments.

    The caller owns the transaction.
    """

    connection.execute(
        """
        ALTER TABLE bins
        ADD COLUMN bin_category TEXT NOT NULL DEFAULT 'UNKNOWN'
            CHECK (
                bin_category IN (
                    'PICK',
                    'RESERVE',
                    'STAGING',
                    'HOLD',
                    'RETURN',
                    'UNKNOWN'
                )
            )
        """
    )

    connection.execute(
        """
        ALTER TABLE bins
        ADD COLUMN capacity_units INTEGER
            CHECK (
                capacity_units IS NULL
                OR (
                    typeof(capacity_units) = 'integer'
                    AND capacity_units >= 0
                )
            )
        """
    )

    connection.execute(
        """
        ALTER TABLE tasks
        ADD COLUMN destination_bin_id TEXT
            REFERENCES bins(bin_id)
        """
    )

    # If older data contains replenishment tasks without destinations,
    # stop rather than inventing destinations during the migration.
    existing = connection.execute(
        """
        SELECT task_id
        FROM tasks
        WHERE task_type = 'REPLENISHMENT'
          AND destination_bin_id IS NULL
        LIMIT 1
        """
    ).fetchone()

    if existing is not None:
        raise RuntimeError(
            "Existing replenishment tasks need destination data "
            "before migration."
        )

    connection.execute(
        """
        CREATE UNIQUE INDEX idx_one_active_replenishment_per_bin
        ON tasks (destination_bin_id)
        WHERE task_type = 'REPLENISHMENT'
          AND status IN ('OPEN', 'IN_PROGRESS')
        """
    )

    connection.execute(
        """
        CREATE TRIGGER replenishment_destination_required_insert
        BEFORE INSERT ON tasks
        WHEN NEW.task_type = 'REPLENISHMENT'
         AND NEW.destination_bin_id IS NULL
        BEGIN
            SELECT RAISE(
                ABORT,
                'Replenishment requires a destination bin'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER replenishment_destination_required_update
        BEFORE UPDATE OF task_type, destination_bin_id ON tasks
        WHEN NEW.task_type = 'REPLENISHMENT'
         AND NEW.destination_bin_id IS NULL
        BEGIN
            SELECT RAISE(
                ABORT,
                'Replenishment requires a destination bin'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TABLE movement_commitments (
            commitment_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,

            sku_id TEXT NOT NULL,
            batch_id TEXT NOT NULL,
            source_bin_id TEXT NOT NULL,
            destination_bin_id TEXT NOT NULL,

            quantity INTEGER NOT NULL
                CHECK (
                    typeof(quantity) = 'integer'
                    AND quantity > 0
                ),

            status TEXT NOT NULL DEFAULT 'ACTIVE'
                CHECK (status IN ('ACTIVE', 'CONSUMED')),

            created_at_utc TEXT NOT NULL,

            CHECK (source_bin_id != destination_bin_id),

            FOREIGN KEY (task_id)
                REFERENCES tasks(task_id),

            FOREIGN KEY (batch_id, sku_id)
                REFERENCES batches(batch_id, sku_id),

            FOREIGN KEY (source_bin_id, sku_id)
                REFERENCES bins(bin_id, assigned_sku_id),

            FOREIGN KEY (destination_bin_id, sku_id)
                REFERENCES bins(bin_id, assigned_sku_id)
        )
        """
    )

    connection.execute(
        """
        CREATE INDEX idx_movement_commitments_source
        ON movement_commitments (
            source_bin_id,
            batch_id,
            status
        )
        """
    )

    connection.execute(
        """
        CREATE INDEX idx_movement_commitments_destination
        ON movement_commitments (
            destination_bin_id,
            status
        )
        """
    )

    connection.execute(
        """
        CREATE TRIGGER movement_commitment_content_immutable
        BEFORE UPDATE OF
            commitment_id,
            task_id,
            sku_id,
            batch_id,
            source_bin_id,
            destination_bin_id,
            quantity,
            created_at_utc
        ON movement_commitments
        BEGIN
            SELECT RAISE(
                ABORT,
                'Movement commitment content cannot be changed'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER movement_commitment_no_delete
        BEFORE DELETE ON movement_commitments
        BEGIN
            SELECT RAISE(
                ABORT,
                'Movement commitments cannot be deleted'
            );
        END
        """
    )