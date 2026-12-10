import sqlite3
from typing import Any

from app.core.clock import RequestClock
from app.services.stock_age import build_stock_age_insight
from app.tools.contracts import StockAgeArguments


def stock_age_tool(
    connection: sqlite3.Connection,
    clock: RequestClock,
    arguments: StockAgeArguments,
) -> dict[str, Any]:
    """
    Run the implemented age/expiry portion of INS-06.

    This tool is read-only. Slow-movement analysis is not yet included.
    """
    return build_stock_age_insight(
        connection,
        clock=clock,
        sku_id=arguments.sku_id,
        bin_id=arguments.bin_id,
    )