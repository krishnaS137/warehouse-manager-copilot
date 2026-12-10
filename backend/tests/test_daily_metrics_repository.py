from contextlib import closing
from datetime import date

from app.db.connection import connect_database
from app.repositories.daily_metrics import (
    read_daily_coverage,
    read_daily_plan,
)


def test_daily_plan_and_coverage_are_read(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    with closing(connect_database(database_path)) as connection:
        plan = read_daily_plan(
            connection,
            business_date=date(2026, 3, 10),
        )
        coverage = read_daily_coverage(
            connection,
            business_date=date(2026, 3, 10),
        )

    assert plan["planned_receipt_units"] == 10
    assert coverage["receipts_complete"] == 1