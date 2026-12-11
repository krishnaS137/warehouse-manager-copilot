import sqlite3
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Callable

from pydantic import BaseModel
from app.tools.contracts import (
    CountDiscrepancyArguments,
    DailyPlanArguments,
    StockAgeArguments,
)
from app.core.clock import RequestClock
from app.tools.contracts import StockAgeArguments
from app.tools.insight_tools import stock_age_tool
from app.utils.errors import InvalidInputError
from app.tools.count_discrepancies import count_discrepancy_tool
from app.tools.daily_plan import daily_plan_tool
from app.tools.contracts import ZoneCapacityArguments
from app.tools.zone_capacity import zone_capacity_tool
from app.tools.contracts import InboundArguments
from app.tools.inbound import inbound_tool
InsightHandler = Callable[
    [sqlite3.Connection, RequestClock, Any],
    dict[str, Any],
]


@dataclass(frozen=True)
class InsightToolDefinition:
    input_model: type[BaseModel]
    handler: InsightHandler


_INSIGHT_TOOLS = MappingProxyType(
    {
        "INS-01": InsightToolDefinition(
            input_model=InboundArguments,
            handler=inbound_tool,
        ),
        "INS-02": InsightToolDefinition(
            input_model=DailyPlanArguments,
            handler=daily_plan_tool,
        ),
        "INS-05": InsightToolDefinition(
            input_model=ZoneCapacityArguments,
            handler=zone_capacity_tool,
        ),
        "INS-06": InsightToolDefinition(
            input_model=StockAgeArguments,
            handler=stock_age_tool,
        ),
        "INS-07": InsightToolDefinition(
            input_model=CountDiscrepancyArguments,
            handler=count_discrepancy_tool,
        ),
    }
)


def get_insight_tool(capability: str) -> InsightToolDefinition:
    """
    Return an application-registered insight tool.

    The model cannot register tools or supply an arbitrary function.
    """
    tool = _INSIGHT_TOOLS.get(capability)

    if tool is None:
        raise InvalidInputError(
            "The requested insight tool is not implemented."
        )

    return tool