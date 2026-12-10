import sqlite3

import pytest

from app.services import approval_executor
from app.services.order_priority import prepare_priority_change
from app.utils.errors import ConflictError


def prepare(path, conversation):
    return prepare_priority_change(
        path,
        conversation_id=conversation,
        order_id="ORDER-01",
        new_priority="HIGH",
        reason="Urgent",
        created_at_utc="2026-03-01T01:00:00Z",
    )


def invoke(path, conversation, preview, **kwargs):
    return approval_executor.approve_action(
        path,
        conversation_id=conversation,
        preview_id=preview["preview_id"],
        expected_payload_hash=preview["payload_hash"],
        approved_at_utc="2026-03-01T01:05:00Z",
        **kwargs,
    )


def test_db_error_after_commit_is_recovered_once(
    priority_environment,
    monkeypatch,
):
    _, path, conversation = priority_environment
    preview = prepare(path, conversation)

    original_lookup = approval_executor.get_approval_handler
    calls = []

    def lookup(code):
        handler = original_lookup(code)

        def fail_after_commit(*args, **kwargs):
            calls.append(1)
            handler(*args, **kwargs)

            raise sqlite3.OperationalError(
                "simulated lost commit response"
            )

        return fail_after_commit

    monkeypatch.setattr(
        approval_executor,
        "get_approval_handler",
        lookup,
    )

    result = invoke(path, conversation, preview)

    assert result["status"] == "committed"
    assert len(calls) == 1


def test_db_error_before_commit_reports_unknown_without_retry(
    priority_environment,
    monkeypatch,
):
    _, path, conversation = priority_environment
    preview = prepare(path, conversation)
    calls = []

    def handler(*args, **kwargs):
        calls.append(1)
        raise sqlite3.OperationalError("simulated failure")

    monkeypatch.setattr(
        approval_executor,
        "get_approval_handler",
        lambda _: handler,
    )

    result = invoke(path, conversation, preview)

    assert result["status"] == "outcome_unknown"
    assert len(calls) == 1


def test_specific_route_refuses_mismatched_action_before_handler(
    priority_environment,
    monkeypatch,
):
    _, path, conversation = priority_environment
    preview = prepare(path, conversation)

    def must_not_call(_):
        raise AssertionError("handler lookup must not happen")

    monkeypatch.setattr(
        approval_executor,
        "get_approval_handler",
        must_not_call,
    )

    with pytest.raises(ConflictError):
        invoke(
            path,
            conversation,
            preview,
            expected_action_code="ACT-17",
        )


def test_wrong_hash_is_rejected_before_handler(
    priority_environment,
    monkeypatch,
):
    _, path, conversation = priority_environment
    preview = prepare(path, conversation)
    preview["payload_hash"] = "0" * 64

    def must_not_call(_):
        raise AssertionError("handler lookup must not happen")

    monkeypatch.setattr(
        approval_executor,
        "get_approval_handler",
        must_not_call,
    )

    with pytest.raises(ConflictError):
        invoke(path, conversation, preview)