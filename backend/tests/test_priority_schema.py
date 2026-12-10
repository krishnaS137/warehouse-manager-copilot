import sqlite3

import pytest

from app.db.connection import write_transaction
from app.db.schema import initialize_database


def test_action_audit_rejects_unknown_event_type(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(database_path) as connection:
            connection.execute(
                """
                INSERT INTO action_execution_audit (
                    event_id,
                    preview_id,
                    event_type,
                    occurred_at_utc
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    "EVENT-01",
                    "MISSING-PREVIEW",
                    "UNKNOWN",
                    "2026-03-01T00:00:00Z",
                ),
            )