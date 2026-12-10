import sqlite3

from app.utils.errors import RecordNotFoundError


def create_conversation(
    connection: sqlite3.Connection,
    *,
    conversation_id: str,
    created_at_utc: str,
) -> None:
    """
    Create a conversation inside the caller's transaction.

    IDs and UTC timestamps will be generated and validated at the
    application boundary in a later step.
    """
    if not conversation_id.strip():
        raise ValueError("conversation_id cannot be empty.")

    if not created_at_utc.strip():
        raise ValueError("created_at_utc cannot be empty.")

    connection.execute(
        """
        INSERT INTO conversations (
            conversation_id,
            created_at_utc
        )
        VALUES (?, ?)
        """,
        (conversation_id, created_at_utc),
    )


def require_conversation(
    connection: sqlite3.Connection,
    *,
    conversation_id: str,
) -> None:
    """Raise a structured error if the conversation does not exist."""
    row = connection.execute(
        """
        SELECT conversation_id
        FROM conversations
        WHERE conversation_id = ?
        """,
        (conversation_id,),
    ).fetchone()

    if row is None:
        raise RecordNotFoundError(
            "The requested conversation was not found."
        )