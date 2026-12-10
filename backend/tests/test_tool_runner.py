from datetime import datetime, timezone

import pytest

from app.core.clock import RequestClock
from app.tools.contracts import InsightToolRequest
from app.tools.runner import run_insight_tool
from app.utils.errors import InvalidInputError


def test_runner_executes_registered_insight(
    stock_age_environment,
) -> None:
    _, database_path = stock_age_environment

    result = run_insight_tool(
        database_path,
        request=InsightToolRequest(
            capability="INS-06",
            arguments={"sku_id": "SKU-01"},
        ),
        clock=RequestClock.capture(
            datetime(2026, 3, 10, 6, tzinfo=timezone.utc)
        ),
    )

    assert result["capability"] == "INS-06"
    assert result["business_date"] == "2026-03-10"
    assert len(result["items"]) == 2


def test_runner_rejects_unapproved_tool_arguments(
    stock_age_environment,
) -> None:
    _, database_path = stock_age_environment

    with pytest.raises(InvalidInputError):
        run_insight_tool(
            database_path,
            request=InsightToolRequest(
                capability="INS-06",
                arguments={"sql": "DELETE FROM orders"},
            ),
        )