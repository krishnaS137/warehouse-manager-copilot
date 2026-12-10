import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.core.clock import RequestClock
from app.db.connection import connect_database
from app.tools.contracts import InsightToolRequest
from app.tools.registry import get_insight_tool
from app.utils.errors import InvalidInputError, ServiceUnavailableError


def run_insight_tool(
    database_path: str | Path,
    *,
    request: InsightToolRequest,
    clock: RequestClock | None = None,
) -> dict[str, Any]:
    """
    Validate and run one registered read-only insight tool.

    A single request clock and SQLite read transaction are used for
    the tool invocation.
    """
    path = Path(database_path)

    if not path.is_file():
        raise ServiceUnavailableError(
            "The warehouse database is not available."
        )

    definition = get_insight_tool(request.capability)

    try:
        arguments = definition.input_model.model_validate(
            request.arguments
        )
    except ValidationError as exc:
        raise InvalidInputError(
            "The insight tool arguments are invalid."
        ) from exc

    request_clock = clock or RequestClock.capture()

    with closing(connect_database(path)) as connection:
        # Additional safeguard: this connection cannot perform writes.
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")

        try:
            result = definition.handler(
                connection,
                request_clock,
                arguments,
            )
        finally:
            if connection.in_transaction:
                connection.rollback()

    if not isinstance(result, dict):
        raise TypeError("Insight tool must return an object.")

    return result