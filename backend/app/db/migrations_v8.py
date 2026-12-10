import sqlite3


def migrate_to_version_8(connection: sqlite3.Connection) -> None:
    """
    Add durable action results and execution audit events.

    The caller owns the transaction.
    """
    connection.execute(
        """
        CREATE TABLE action_results (
            preview_id TEXT PRIMARY KEY,
            action_code TEXT NOT NULL,
            result_json TEXT NOT NULL,
            committed_at_utc TEXT NOT NULL,

            FOREIGN KEY (preview_id)
                REFERENCES previews(preview_id)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE action_execution_audit (
            event_id TEXT PRIMARY KEY,
            preview_id TEXT NOT NULL,

            event_type TEXT NOT NULL
                CHECK (event_type IN ('COMMITTED', 'STALE')),

            occurred_at_utc TEXT NOT NULL,

            FOREIGN KEY (preview_id)
                REFERENCES previews(preview_id)
        )
        """
    )

    for table_name in (
        "action_results",
        "action_execution_audit",
    ):
        connection.execute(
            f"""
            CREATE TRIGGER {table_name}_no_update
            BEFORE UPDATE ON {table_name}
            BEGIN
                SELECT RAISE(
                    ABORT,
                    '{table_name} cannot be updated'
                );
            END
            """
        )

        connection.execute(
            f"""
            CREATE TRIGGER {table_name}_no_delete
            BEFORE DELETE ON {table_name}
            BEGIN
                SELECT RAISE(
                    ABORT,
                    '{table_name} cannot be deleted'
                );
            END
            """
        )