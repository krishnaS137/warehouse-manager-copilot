from contextlib import closing
from datetime import datetime, timezone

from app.core.clock import RequestClock
from app.db.connection import connect_database
from app.services.stock_age import build_stock_age_insight


def test_service_reports_partial_result_and_missing_data(
    stock_age_environment,
) -> None:
    _, database_path = stock_age_environment

    clock = RequestClock.capture(
        datetime(2026, 3, 10, 6, 0, tzinfo=timezone.utc)
    )

    with closing(connect_database(database_path)) as connection:
        result = build_stock_age_insight(
            connection,
            clock=clock,
        )

    assert result["status"] == "missing_data"
    assert result["capability"] == "INS-06"
    assert result["business_date"] == "2026-03-10"
    assert len(result["items"]) == 2

    known = next(
        item
        for item in result["items"]
        if item["batch_id"] == "BATCH-KNOWN"
    )

    assert known["age_days"] == 9
    assert known["days_until_expiry"] == 0
    assert known["expired"] is False


def test_service_reports_empty_result_for_no_matches(
    stock_age_environment,
) -> None:
    _, database_path = stock_age_environment

    clock = RequestClock.capture(
        datetime(2026, 3, 10, 6, 0, tzinfo=timezone.utc)
    )

    with closing(connect_database(database_path)) as connection:
        result = build_stock_age_insight(
            connection,
            clock=clock,
            sku_id="NOT-PRESENT",
        )

    assert result["status"] == "empty"
    assert result["items"] == []