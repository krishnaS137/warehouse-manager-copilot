import sqlite3


def migrate_to_version_7(connection: sqlite3.Connection) -> None:
    """
    Add staff, roster, tasks, mock outbox and order-priority history.

    The caller owns the transaction.
    """

    connection.execute(
        """
        CREATE TABLE staff (
            staff_id TEXT PRIMARY KEY,
            full_name TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1
                CHECK (active IN (0, 1))
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE staff_skills (
            staff_id TEXT NOT NULL,
            skill_code TEXT NOT NULL,

            PRIMARY KEY (staff_id, skill_code),

            FOREIGN KEY (staff_id)
                REFERENCES staff(staff_id)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE staff_roster (
            roster_id TEXT PRIMARY KEY,
            staff_id TEXT NOT NULL,

            business_date TEXT NOT NULL,
            shift_name TEXT NOT NULL,

            start_at_utc TEXT NOT NULL,
            end_at_utc TEXT NOT NULL,

            on_leave INTEGER NOT NULL DEFAULT 0
                CHECK (on_leave IN (0, 1)),

            FOREIGN KEY (staff_id)
                REFERENCES staff(staff_id)
        )
        """
    )

    connection.execute(
        """
        CREATE INDEX idx_staff_roster_date
        ON staff_roster (business_date, staff_id)
        """
    )

    connection.execute(
        """
        CREATE TABLE tasks (
            task_id TEXT PRIMARY KEY,
            task_type TEXT NOT NULL,

            status TEXT NOT NULL
                CHECK (
                    status IN (
                        'OPEN',
                        'IN_PROGRESS',
                        'COMPLETED',
                        'CANCELLED'
                    )
                ),

            assigned_staff_id TEXT,
            order_id TEXT,

            due_at_utc TEXT,
            estimated_minutes INTEGER
                CHECK (
                    estimated_minutes IS NULL
                    OR (
                        typeof(estimated_minutes) = 'integer'
                        AND estimated_minutes >= 0
                    )
                ),

            created_at_utc TEXT NOT NULL,

            CHECK (
                task_type != 'PICK'
                OR order_id IS NOT NULL
            ),

            FOREIGN KEY (assigned_staff_id)
                REFERENCES staff(staff_id),

            FOREIGN KEY (order_id)
                REFERENCES orders(order_id)
        )
        """
    )

    # Approved direction: at most one active picking task per order.
    # A later task is allowed after a partial pick task is completed.
    connection.execute(
        """
        CREATE UNIQUE INDEX idx_one_active_pick_task_per_order
        ON tasks (order_id)
        WHERE task_type = 'PICK'
          AND status IN ('OPEN', 'IN_PROGRESS')
        """
    )

    connection.execute(
        """
        CREATE INDEX idx_tasks_assigned_staff
        ON tasks (assigned_staff_id, status)
        """
    )

    connection.execute(
        """
        CREATE TABLE task_history (
            history_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,

            event_type TEXT NOT NULL,
            previous_status TEXT,
            new_status TEXT,

            note TEXT,
            occurred_at_utc TEXT NOT NULL,

            FOREIGN KEY (task_id)
                REFERENCES tasks(task_id)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE mock_outbox (
            message_id TEXT PRIMARY KEY,
            recipient TEXT NOT NULL,
            subject TEXT NOT NULL,
            body TEXT NOT NULL,

            delivery_status TEXT NOT NULL DEFAULT 'MOCK_ONLY'
                CHECK (delivery_status = 'MOCK_ONLY'),

            created_at_utc TEXT NOT NULL
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE order_priority_history (
            change_id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL,

            old_priority TEXT NOT NULL,
            new_priority TEXT NOT NULL,
            reason TEXT NOT NULL,

            preview_id TEXT NOT NULL UNIQUE,
            changed_at_utc TEXT NOT NULL,

            FOREIGN KEY (order_id)
                REFERENCES orders(order_id),

            FOREIGN KEY (preview_id)
                REFERENCES previews(preview_id)
        )
        """
    )

    connection.execute(
        """
        CREATE TRIGGER task_history_no_update
        BEFORE UPDATE ON task_history
        BEGIN
            SELECT RAISE(
                ABORT,
                'Task history cannot be updated'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER task_history_no_delete
        BEFORE DELETE ON task_history
        BEGIN
            SELECT RAISE(
                ABORT,
                'Task history cannot be deleted'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER priority_history_no_update
        BEFORE UPDATE ON order_priority_history
        BEGIN
            SELECT RAISE(
                ABORT,
                'Priority history cannot be updated'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER priority_history_no_delete
        BEFORE DELETE ON order_priority_history
        BEGIN
            SELECT RAISE(
                ABORT,
                'Priority history cannot be deleted'
            );
        END
        """
    )