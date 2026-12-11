from typing import Any
from datetime import date
from pydantic import BaseModel, ConfigDict, Field


class InsightToolRequest(BaseModel):
    """
    A request for an explicitly registered insight tool.

    Arguments are validated again using that tool's own input model.
    """

    model_config = ConfigDict(extra="forbid")

    capability: str = Field(min_length=1, max_length=30)
    arguments: dict[str, Any] = Field(default_factory=dict)


class StockAgeArguments(BaseModel):
    """Inputs accepted by the currently implemented INS-06 slice."""

    model_config = ConfigDict(extra="forbid")

    sku_id: str | None = Field(default=None, min_length=1)
    bin_id: str | None = Field(default=None, min_length=1)

class DailyPlanArguments(BaseModel):
    """Inputs for INS-02."""

    model_config = ConfigDict(extra="forbid")

    business_date: date | None = None


class CountDiscrepancyArguments(BaseModel):
    """Current INS-07 slice has no filters yet."""

    model_config = ConfigDict(extra="forbid")

class CountDiscrepancyArguments(BaseModel):
    """Inputs for the currently implemented INS-07 slice."""

    model_config = ConfigDict(extra="forbid")

    sku_id: str | None = Field(default=None, min_length=1)
    bin_id: str | None = Field(default=None, min_length=1)
    zone_id: str | None = Field(default=None, min_length=1)

    start_date: date | None = None
    end_date: date | None = None

class ZoneCapacityArguments(BaseModel):
    """Inputs for the INS-05 zone-capacity insight."""

    model_config = ConfigDict(extra="forbid")

    zone_id: str | None = Field(
        default=None,
        min_length=1,
    )
    
class InboundArguments(BaseModel):
    """
    The current inbound snapshot has no additional filters.
    """

    model_config = ConfigDict(extra="forbid")