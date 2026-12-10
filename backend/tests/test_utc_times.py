from datetime import timezone

import pytest

from app.domain.utc_times import parse_aware_datetime


def test_timestamp_is_converted_to_utc() -> None:
    result = parse_aware_datetime("2026-03-10T12:00:00+05:30")

    assert result.tzinfo == timezone.utc
    assert result.hour == 6
    assert result.minute == 30


def test_naive_timestamp_is_rejected() -> None:
    with pytest.raises(ValueError, match="timezone"):
        parse_aware_datetime("2026-03-10T12:00:00")