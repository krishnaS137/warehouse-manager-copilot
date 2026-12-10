import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from app.db.connection import connect_database
from app.repositories.action_results import get_action_result
from app.repositories.previews import get_preview
from app.services.action_registry import get_approval_handler
from app.utils.errors import ConflictError, ServiceUnavailableError


READBACK_ATTEMPTS = 3


def _read_preview_action_code(
    database_path: str | Path,
    *,
    conversation_id: str,
    preview_id: str,
    expected_payload_hash: str,
    expected_action_code: str | None,
) -> str:
    """
    Read and verify the stored preview before selecting a handler.

    The handler must still repeat its own validation inside its
    protected transaction.
    """
    try:
        with closing(connect_database(database_path)) as connection:
            preview = get_preview(
                connection,
                conversation_id=conversation_id,
                preview_id=preview_id,
            )

        if preview.payload_hash != expected_payload_hash:
            raise ConflictError(
                "The preview does not match the displayed version."
            )

        if (
            expected_action_code is not None
            and preview.action_code != expected_action_code
        ):
            raise ConflictError(
                "This approval endpoint does not support this action."
            )

        return preview.action_code

    except sqlite3.Error as exc:
        raise ServiceUnavailableError(
            "The preview could not be read. No action was started."
        ) from exc


def _read_back_result(
    database_path: str | Path,
    *,
    preview_id: str,
) -> dict[str, Any] | None:
    """
    Retry result reads only. Never repeat a business write here.
    """
    for _ in range(READBACK_ATTEMPTS):
        try:
            with closing(connect_database(database_path)) as connection:
                result = get_action_result(
                    connection,
                    preview_id=preview_id,
                )

            if result is not None:
                return result

        except sqlite3.Error:
            continue

    return None


def _unknown_outcome(preview_id: str) -> dict[str, Any]:
    return {
        "status": "outcome_unknown",
        "preview_id": preview_id,
        "message": (
            "The action result could not be confirmed. "
            "Check the saved preview result before retrying."
        ),
    }


def approve_action(
    database_path: str | Path,
    *,
    conversation_id: str,
    preview_id: str,
    expected_payload_hash: str,
    approved_at_utc: str,
    expected_action_code: str | None = None,
) -> dict[str, Any]:
    """
    Dispatch an explicit manager approval to an allowlisted handler.

    Each handler must independently:

    - verify the exact saved preview inside its transaction;
    - revalidate current business facts;
    - commit business data, result and audit atomically;
    - return the stored result for repeated approval.

    A database error during a handler may represent an uncertain
    outcome. The dispatcher reads the stored result but does not
    repeat the business write.
    """
    action_code = _read_preview_action_code(
        database_path,
        conversation_id=conversation_id,
        preview_id=preview_id,
        expected_payload_hash=expected_payload_hash,
        expected_action_code=expected_action_code,
    )

    handler = get_approval_handler(action_code)

    try:
        outcome = handler(
            database_path,
            conversation_id=conversation_id,
            preview_id=preview_id,
            expected_payload_hash=expected_payload_hash,
            approved_at_utc=approved_at_utc,
        )
    except sqlite3.Error:
        recovered = _read_back_result(
            database_path,
            preview_id=preview_id,
        )

        if recovered is not None:
            return recovered

        return _unknown_outcome(preview_id)

    if outcome.get("status") != "committed":
        # For example, the handler may have marked the preview stale.
        return outcome

    saved_result = _read_back_result(
        database_path,
        preview_id=preview_id,
    )

    if saved_result is None:
        return _unknown_outcome(preview_id)

    return saved_result