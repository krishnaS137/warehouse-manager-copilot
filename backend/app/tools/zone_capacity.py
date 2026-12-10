import sqlite3
from typing import Any

from app.core.clock import RequestClock
from app.services.zone_capacity import (
    build_zone_capacity_insight,
)
from app.tools.contracts import ZoneCapacityArguments


def zone_capacity_tool(
    connection: sqlite3.Connection,
    clock: RequestClock,
    arguments: ZoneCapacityArguments,
) -> dict[str, Any]:
    return build_zone_capacity_insight(
        connection,
        clock=clock,
        zone_id=arguments.zone_id,
    )