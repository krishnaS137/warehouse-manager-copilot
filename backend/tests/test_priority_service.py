import sqlite3
from contextlib import closing

import pytest

from app.db.connection import connect_database, write_transaction
from app.services.order_priority import (
    approve_priority_change,
    prepare_priority_change,
)


def prepare(database_path, conversation_id):
    return prepare_priority_change(
        database_path,
        conversation_id=conversation_id,
        order_id="ORDER-01",
        new_priority="HIGH",
        reason="Urgent customer requirement",
        created_at_utc="2026-03-01T01:00:00Z",
    )


def approve(database_path, conversation_id, preview):
    return approve_priority_change(
        database_path,
        conversation_id=conversation_id,
        preview_id=preview["preview_id"],
        expected_payload_hash=preview["payload_hash"],
        approved_at_utc="2026-03-01T01:05:00Z",
    )


def test_preview_does_not_change_order(priority_environment) -> None:
    _, database_path, conversation_id = priority_environment

    preview = prepare(database_path, conversation_id)

    with closing(connect_database(database_path)) as connection:
        priority = connection.execute(
            """
            SELECT priority FROM orders WHERE order_id = ?
            """,
            ("ORDER-01",),
        ).fetchone()["priority"]

    assert preview["status"] == "ready"
    assert priority == "NORMAL"


def test_approval_commits_once_and_returns_same_result(
    priority_environment,
) -> None:
    _, database_path, conversation_id = priority_environment

    preview = prepare(database_path, conversation_id)

    first = approve(database_path, conversation_id, preview)
    second = approve(database_path, conversation_id, preview)

    with closing(connect_database(database_path)) as connection:
        priority = connection.execute(
            "SELECT priority FROM orders WHERE order_id = ?",
            ("ORDER-01",),
        ).fetchone()["priority"]

        history_count = connection.execute(
            "SELECT COUNT(*) AS total FROM order_priority_history"
        ).fetchone()["total"]

        outbox_count = connection.execute(
            "SELECT COUNT(*) AS total FROM mock_outbox"
        ).fetchone()["total"]

    assert first == second
    assert first["status"] == "committed"
    assert priority == "HIGH"
    assert history_count == 1
    assert outbox_count == 1


def test_changed_priority_makes_preview_stale(
    priority_environment,
) -> None:
    _, database_path, conversation_id = priority_environment

    preview = prepare(database_path, conversation_id)

    # Simulate a separately committed change by another operation.
    with write_transaction(database_path) as connection:
        connection.execute(
            """
            UPDATE orders
            SET priority = 'URGENT'
            WHERE order_id = ?
            """,
            ("ORDER-01",),
        )

    result = approve(database_path, conversation_id, preview)

    with closing(connect_database(database_path)) as connection:
        priority = connection.execute(
            "SELECT priority FROM orders WHERE order_id = ?",
            ("ORDER-01",),
        ).fetchone()["priority"]

        outbox_count = connection.execute(
            "SELECT COUNT(*) AS total FROM mock_outbox"
        ).fetchone()["total"]

    assert result["status"] == "stale"
    assert priority == "URGENT"
    assert outbox_count == 0


def test_outbox_failure_rolls_back_priority_change(
    priority_environment,
) -> None:
    _, database_path, conversation_id = priority_environment

    preview = prepare(database_path, conversation_id)

    # Test-only trigger simulates an outbox write failure.
    with write_transaction(database_path) as connection:
        connection.execute(
            """
            CREATE TRIGGER test_outbox_failure
            BEFORE INSERT ON mock_outbox
            BEGIN
                SELECT RAISE(ABORT, 'simulated outbox failure');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError):
        approve(database_path, conversation_id, preview)

    with closing(connect_database(database_path)) as connection:
        priority = connection.execute(
            "SELECT priority FROM orders WHERE order_id = ?",
            ("ORDER-01",),
        ).fetchone()["priority"]

        preview_status = connection.execute(
            "SELECT status FROM previews WHERE preview_id = ?",
            (preview["preview_id"],),
        ).fetchone()["status"]

        history_count = connection.execute(
            "SELECT COUNT(*) AS total FROM order_priority_history"
        ).fetchone()["total"]

    assert priority == "NORMAL"
    assert preview_status == "PENDING"
    assert history_count == 0