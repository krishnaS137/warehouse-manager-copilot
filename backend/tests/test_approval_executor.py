from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

from app.db.connection import connect_database
from app.services import approval_executor
from app.services.order_priority import prepare_priority_change


def make_preview(database_path, conversation_id):
    return prepare_priority_change(
        database_path,
        conversation_id=conversation_id,
        order_id="ORDER-01",
        new_priority="HIGH",
        reason="Urgent customer requirement",
        created_at_utc="2026-03-01T01:00:00Z",
    )


def approve(database_path, conversation_id, preview):
    return approval_executor.approve_action(
        database_path,
        conversation_id=conversation_id,
        preview_id=preview["preview_id"],
        expected_payload_hash=preview["payload_hash"],
        approved_at_utc="2026-03-01T01:05:00Z",
    )


def test_shared_executor_returns_committed_result(
    priority_environment,
) -> None:
    _, database_path, conversation_id = priority_environment

    preview = make_preview(database_path, conversation_id)
    result = approve(database_path, conversation_id, preview)

    assert result["status"] == "committed"
    assert result["action_code"] == "ACT-22"
    assert result["new_priority"] == "HIGH"


def test_readback_failure_reports_unknown_without_second_write(
    priority_environment,
    monkeypatch,
) -> None:
    _, database_path, conversation_id = priority_environment

    preview = make_preview(database_path, conversation_id)

    original_reader = approval_executor.get_action_result

    # Simulate read-back failure after the protected handler commits.
    monkeypatch.setattr(
        approval_executor,
        "get_action_result",
        lambda connection, *, preview_id: None,
    )

    first = approve(database_path, conversation_id, preview)

    assert first["status"] == "outcome_unknown"

    # Restore the reader and recover by approving the same preview ID.
    # ACT-22 must return the stored result, not repeat the write.
    monkeypatch.setattr(
        approval_executor,
        "get_action_result",
        original_reader,
    )

    recovered = approve(database_path, conversation_id, preview)

    with closing(connect_database(database_path)) as connection:
        history_count = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM order_priority_history
            """
        ).fetchone()["total"]

    assert recovered["status"] == "committed"
    assert history_count == 1


def test_concurrent_approvals_commit_only_once(
    priority_environment,
) -> None:
    _, database_path, conversation_id = priority_environment

    preview = make_preview(database_path, conversation_id)
    barrier = Barrier(2)

    def attempt():
        barrier.wait()
        return approve(database_path, conversation_id, preview)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: attempt(), range(2)))

    with closing(connect_database(database_path)) as connection:
        history_count = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM order_priority_history
            """
        ).fetchone()["total"]

        outbox_count = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM mock_outbox
            """
        ).fetchone()["total"]

    assert results[0] == results[1]
    assert results[0]["status"] == "committed"
    assert history_count == 1
    assert outbox_count == 1