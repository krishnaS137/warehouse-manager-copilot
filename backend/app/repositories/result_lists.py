import sqlite3
from typing import Sequence

from app.domain.references import DisplayedItem, DisplayedList
from app.repositories.conversations import require_conversation
from app.utils.errors import RecordNotFoundError


def save_result_list(
    connection: sqlite3.Connection,
    *,
    conversation_id: str,
    result_id: str,
    result_type: str,
    created_at_utc: str,
    items: Sequence[DisplayedItem],
) -> None:
    """
    Save a result and its exact ordered items.

    This does not mark the result as displayed. The caller must use a
    write transaction, and display acknowledgement is a separate event.
    """
    if not connection.in_transaction:
        raise RuntimeError("Saving a result requires a transaction.")

    require_conversation(
        connection,
        conversation_id=conversation_id,
    )

    if not result_id.strip():
        raise ValueError("result_id cannot be empty.")

    if not result_type.strip():
        raise ValueError("result_type cannot be empty.")

    if not created_at_utc.strip():
        raise ValueError("created_at_utc cannot be empty.")

    for item in items:
        if not item.entity_type.strip() or not item.entity_id.strip():
            raise ValueError("Displayed items need a type and ID.")

    connection.execute(
        """
        INSERT INTO result_lists (
            result_id,
            conversation_id,
            result_type,
            created_at_utc
        )
        VALUES (?, ?, ?, ?)
        """,
        (
            result_id,
            conversation_id,
            result_type,
            created_at_utc,
        ),
    )

    connection.executemany(
        """
        INSERT INTO result_list_items (
            result_id,
            position,
            entity_type,
            entity_id
        )
        VALUES (?, ?, ?, ?)
        """,
        [
            (
                result_id,
                position,
                item.entity_type,
                item.entity_id,
            )
            for position, item in enumerate(items, start=1)
        ],
    )


def mark_result_displayed(
    connection: sqlite3.Connection,
    *,
    conversation_id: str,
    result_id: str,
    displayed_at_utc: str,
) -> None:
    """
    Record that the UI acknowledged displaying this result.

    A repeated acknowledgement is harmless. The first acknowledgement
    determines its display order.
    """
    if not connection.in_transaction:
        raise RuntimeError(
            "Display acknowledgement requires a transaction."
        )

    if not displayed_at_utc.strip():
        raise ValueError("displayed_at_utc cannot be empty.")

    row = connection.execute(
        """
        SELECT result_id
        FROM result_lists
        WHERE result_id = ?
          AND conversation_id = ?
        """,
        (result_id, conversation_id),
    ).fetchone()

    if row is None:
        raise RecordNotFoundError(
            "The requested result list was not found."
        )

    connection.execute(
        """
        INSERT INTO displayed_result_events (
            result_id,
            displayed_at_utc
        )
        VALUES (?, ?)
        ON CONFLICT(result_id) DO NOTHING
        """,
        (result_id, displayed_at_utc),
    )


def get_displayed_result(
    connection: sqlite3.Connection,
    *,
    conversation_id: str,
    result_type: str,
    result_id: str | None = None,
) -> DisplayedList:
    """
    Retrieve an explicitly identified displayed list, or the latest
    displayed list of the requested type in this conversation.

    The caller must determine which result type is relevant. If the
    user's words do not identify a relevant type clearly, the caller
    must clarify rather than guessing.
    """
    if result_id is None:
        row = connection.execute(
            """
            SELECT rl.result_id
            FROM result_lists AS rl
            JOIN displayed_result_events AS de
                ON de.result_id = rl.result_id
            WHERE rl.conversation_id = ?
              AND rl.result_type = ?
            ORDER BY de.display_sequence DESC
            LIMIT 1
            """,
            (conversation_id, result_type),
        ).fetchone()
    else:
        row = connection.execute(
            """
            SELECT rl.result_id
            FROM result_lists AS rl
            JOIN displayed_result_events AS de
                ON de.result_id = rl.result_id
            WHERE rl.conversation_id = ?
              AND rl.result_type = ?
              AND rl.result_id = ?
            """,
            (conversation_id, result_type, result_id),
        ).fetchone()

    if row is None:
        raise RecordNotFoundError(
            "A matching displayed result list was not found."
        )

    item_rows = connection.execute(
        """
        SELECT entity_type, entity_id
        FROM result_list_items
        WHERE result_id = ?
        ORDER BY position
        """,
        (row["result_id"],),
    ).fetchall()

    return DisplayedList(
        result_id=row["result_id"],
        items=tuple(
            DisplayedItem(
                entity_type=item["entity_type"],
                entity_id=item["entity_id"],
            )
            for item in item_rows
        ),
    )