from datetime import date, datetime, timezone

import pytest

from app.core.clock import RequestClock


def test_clock_converts_utc_to_kolkata_business_date() -> None:
    instant = datetime(
        2026, 1, 1, 20, 0, tzinfo=timezone.utc
    )

    clock = RequestClock.capture(instant)

    assert clock.as_of_utc == instant
    assert clock.business_date == date(2026, 1, 2)


def test_clock_preserves_an_earlier_kolkata_date() -> None:
    instant = datetime(
        2026, 1, 1, 10, 0, tzinfo=timezone.utc
    )

    clock = RequestClock.capture(instant)

    assert clock.business_date == date(2026, 1, 1)


def test_clock_rejects_naive_datetime() -> None:
    instant = datetime(2026, 1, 1, 10, 0)

    with pytest.raises(ValueError, match="timezone-aware"):
        RequestClock.capture(instant)