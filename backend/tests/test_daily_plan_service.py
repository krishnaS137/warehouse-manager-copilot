from contextlib import closing
from datetime import date, datetime, timezone

from app.core.clock import RequestClock
from app.db.connection import connect_database
from app.services.daily_plan import build_daily_plan_insight


def test_daily_plan_compares_complete_actuals(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    clock = RequestClock.capture(
        datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
    )

    with closing(connect_database(database_path)) as connection:
        result = build_daily_plan_insight(
            connection,
            clock=clock,
            business_date=date(2026, 3, 10),
        )

    assert result["status"] == "ok"
    assert result["metrics"]["receipts"]["actual"] == 20
    assert result["metrics"]["receipts"]["variance"] == 10
    assert result["metrics"]["dispatches"]["actual"] == 5
    assert result["metrics"]["dispatches"]["variance"] == -5


def test_missing_coverage_does_not_become_zero(
    api_environment,
) -> None:
    _, database_path = api_environment

    clock = RequestClock.capture(
        datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
    )

    with closing(connect_database(database_path)) as connection:
        result = build_daily_plan_insight(
            connection,
            clock=clock,
            business_date=date(2026, 3, 10),
        )

    assert result["status"] == "missing_data"
    assert result["metrics"]["receipts"]["actual"] is None