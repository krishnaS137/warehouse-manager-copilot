import json
import sqlite3
from typing import Any


def get_action_result(
    connection: sqlite3.Connection,
    *,
    preview_id: str,
) -> dict[str, Any] | None:
    """
    Read a committed action result by preview ID.

    Returns None if no result exists. This function never retries or
    executes a business write.
    """
    row = connection.execute(
        """
        SELECT result_json
        FROM action_results
        WHERE preview_id = ?
        """,
        (preview_id,),
    ).fetchone()

    if row is None:
        return None

    result = json.loads(row["result_json"])

    if not isinstance(result, dict):
        raise ValueError("Stored action result has an invalid format.")

    return result