from datetime import date

from app.domain.warehouse_day import business_date_for_timestamp


def test_utc_evening_can_be_next_kolkata_day() -> None:
    assert business_date_for_timestamp(
        "2026-03-10T20:00:00Z"
    ) == date(2026, 3, 11)