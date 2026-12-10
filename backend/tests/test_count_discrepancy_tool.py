from datetime import datetime, timezone

from app.core.clock import RequestClock
from app.tools.contracts import InsightToolRequest
from app.tools.runner import run_insight_tool


def test_count_discrepancy_tool_runs(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    result = run_insight_tool(
        database_path,
        request=InsightToolRequest(
            capability="INS-07",
            arguments={},
        ),
        clock=RequestClock.capture(
            datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
        ),
    )

    assert result["capability"] == "INS-07"
    assert result["items"][0]["count_id"] == "COUNT-01"