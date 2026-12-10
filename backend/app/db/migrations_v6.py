import sqlite3


def migrate_to_version_6(connection: sqlite3.Connection) -> None:
    """
    Record links between superseded previews and their replacements.

    The caller owns the transaction.
    """
    connection.execute(
        """
        CREATE TABLE preview_supersessions (
            old_preview_id TEXT PRIMARY KEY,
            new_preview_id TEXT NOT NULL UNIQUE,
            superseded_at_utc TEXT NOT NULL,

            CHECK (old_preview_id != new_preview_id),

            FOREIGN KEY (old_preview_id)
                REFERENCES previews(preview_id),

            FOREIGN KEY (new_preview_id)
                REFERENCES previews(preview_id)
        )
        """
    )

    connection.execute(
        """
        CREATE TRIGGER preview_supersessions_no_update
        BEFORE UPDATE ON preview_supersessions
        BEGIN
            SELECT RAISE(
                ABORT,
                'Preview supersessions cannot be updated'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER preview_supersessions_no_delete
        BEFORE DELETE ON preview_supersessions
        BEGIN
            SELECT RAISE(
                ABORT,
                'Preview supersessions cannot be deleted'
            );
        END
        """
    )