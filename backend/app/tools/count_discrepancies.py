import sqlite3
from typing import Any

from app.core.clock import RequestClock
from app.services.cycle_counts import build_count_discrepancy_insight
from app.tools.contracts import CountDiscrepancyArguments


def count_discrepancy_tool(
    connection: sqlite3.Connection,
    clock: RequestClock,
    arguments: CountDiscrepancyArguments,
) -> dict[str, Any]:
    return build_count_discrepancy_insight(
        connection,
        clock=clock,
        sku_id=arguments.sku_id,
        bin_id=arguments.bin_id,
        zone_id=arguments.zone_id,
        start_date=arguments.start_date,
        end_date=arguments.end_date,
    )