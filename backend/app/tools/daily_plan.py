import sqlite3
from typing import Any

from app.core.clock import RequestClock
from app.services.daily_plan import build_daily_plan_insight
from app.tools.contracts import DailyPlanArguments


def daily_plan_tool(
    connection: sqlite3.Connection,
    clock: RequestClock,
    arguments: DailyPlanArguments,
) -> dict[str, Any]:
    return build_daily_plan_insight(
        connection,
        clock=clock,
        business_date=arguments.business_date,
    )