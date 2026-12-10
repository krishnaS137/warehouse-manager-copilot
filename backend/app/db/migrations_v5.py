import sqlite3


def migrate_to_version_5(connection: sqlite3.Connection) -> None:
    """
    Add durable previews and their audit events.

    The caller owns the transaction.
    """
    connection.execute(
        """
        CREATE TABLE previews (
            preview_id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            action_code TEXT NOT NULL,

            payload_json TEXT NOT NULL,
            payload_hash TEXT NOT NULL,

            status TEXT NOT NULL DEFAULT 'PENDING'
                CHECK (
                    status IN (
                        'PENDING',
                        'REJECTED',
                        'SUPERSEDED',
                        'STALE',
                        'COMMITTED'
                    )
                ),

            created_at_utc TEXT NOT NULL,

            FOREIGN KEY (conversation_id)
                REFERENCES conversations(conversation_id)
        )
        """
    )

    # Enforces one PENDING preview per conversation, even if two
    # requests attempt to create one at the same time.
    connection.execute(
        """
        CREATE UNIQUE INDEX idx_one_pending_preview_per_conversation
        ON previews (conversation_id)
        WHERE status = 'PENDING'
        """
    )

    connection.execute(
        """
        CREATE TABLE preview_audit_events (
            event_id TEXT PRIMARY KEY,
            preview_id TEXT NOT NULL,

            event_type TEXT NOT NULL
                CHECK (
                    event_type IN (
                        'PREVIEW_CREATED',
                        'PREVIEW_REJECTED'
                    )
                ),

            occurred_at_utc TEXT NOT NULL,

            FOREIGN KEY (preview_id)
                REFERENCES previews(preview_id)
        )
        """
    )

    connection.execute(
        """
        CREATE TRIGGER previews_content_is_immutable
        BEFORE UPDATE OF
            preview_id,
            conversation_id,
            action_code,
            payload_json,
            payload_hash,
            created_at_utc
        ON previews
        BEGIN
            SELECT RAISE(
                ABORT,
                'Preview content cannot be changed'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER previews_cannot_be_deleted
        BEFORE DELETE ON previews
        BEGIN
            SELECT RAISE(
                ABORT,
                'Previews cannot be deleted'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER preview_audit_cannot_be_updated
        BEFORE UPDATE ON preview_audit_events
        BEGIN
            SELECT RAISE(
                ABORT,
                'Preview audit events cannot be updated'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER preview_audit_cannot_be_deleted
        BEFORE DELETE ON preview_audit_events
        BEGIN
            SELECT RAISE(
                ABORT,
                'Preview audit events cannot be deleted'
            );
        END
        """
    )