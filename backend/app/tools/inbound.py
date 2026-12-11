import sqlite3
from typing import Any

from app.core.clock import RequestClock
from app.services.inbound import build_inbound_insight
from app.tools.contracts import InboundArguments


def inbound_tool(
    connection: sqlite3.Connection,
    clock: RequestClock,
    arguments: InboundArguments,
) -> dict[str, Any]:
    return build_inbound_insight(
        connection,
        clock=clock,
    )