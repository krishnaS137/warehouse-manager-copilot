from datetime import datetime, timezone

from app.core.clock import RequestClock
from app.tools.contracts import InsightToolRequest
from app.tools.runner import run_insight_tool


def test_daily_plan_tool_runs(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    result = run_insight_tool(
        database_path,
        request=InsightToolRequest(
            capability="INS-02",
            arguments={"business_date": "2026-03-10"},
        ),
        clock=RequestClock.capture(
            datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
        ),
    )

    assert result["capability"] == "INS-02"
    assert result["metrics"]["receipts"]["actual"] == 20