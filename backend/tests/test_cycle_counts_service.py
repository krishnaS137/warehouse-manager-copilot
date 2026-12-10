from contextlib import closing
from datetime import datetime, timezone

from app.core.clock import RequestClock
from app.db.connection import connect_database
from app.services.cycle_counts import build_count_discrepancy_insight


def test_count_discrepancy_is_reported(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    clock = RequestClock.capture(
        datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
    )

    with closing(connect_database(database_path)) as connection:
        result = build_count_discrepancy_insight(
            connection,
            clock=clock,
        )

    assert result["capability"] == "INS-07"
    assert result["items"][0]["difference"] == -2
    assert "PENDING_ADJUSTMENT_STATUS_NOT_IMPLEMENTED" in result["missing"]