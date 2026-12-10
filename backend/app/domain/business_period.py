from dataclasses import dataclass
from datetime import (
    date,
    datetime,
    time,
    timedelta,
    timezone,
)

from app.core.clock import BUSINESS_TIMEZONE


@dataclass(frozen=True)
class BusinessPeriod:
    """
    Inclusive local calendar dates represented by half-open UTC bounds.

    The beginning is included and the end is excluded. A captured
    request instant separately prevents future events from being used.
    """

    start_date: date
    end_date: date
    start_utc: datetime
    end_exclusive_utc: datetime

    def contains(
        self,
        instant: datetime,
        *,
        as_of_utc: datetime,
    ) -> bool:
        for value in (instant, as_of_utc):
            if (
                value.tzinfo is None
                or value.utcoffset() is None
            ):
                raise ValueError(
                    "Timestamps must be timezone-aware."
                )

        return (
            self.start_utc <= instant < self.end_exclusive_utc
            and instant <= as_of_utc
        )


def business_period(
    start_date: date,
    end_date: date,
) -> BusinessPeriod:
    """
    Convert inclusive Kolkata business dates to UTC bounds.
    """
    if start_date > end_date:
        raise ValueError(
            "The start date must not be after the end date."
        )

    if end_date == date.max:
        raise ValueError(
            "The end date cannot be the maximum date."
        )

    start = datetime.combine(
        start_date,
        time.min,
        tzinfo=BUSINESS_TIMEZONE,
    )

    end = datetime.combine(
        end_date + timedelta(days=1),
        time.min,
        tzinfo=BUSINESS_TIMEZONE,
    )

    return BusinessPeriod(
        start_date=start_date,
        end_date=end_date,
        start_utc=start.astimezone(timezone.utc),
        end_exclusive_utc=end.astimezone(timezone.utc),
    )


def trailing_business_dates(
    end_date: date,
    days: int,
) -> BusinessPeriod:
    """
    Return `days` inclusive business dates ending on end_date.
    """
    if (
        isinstance(days, bool)
        or not isinstance(days, int)
        or days < 1
    ):
        raise ValueError(
            "Days must be a positive integer."
        )

    try:
        start = end_date - timedelta(days=days - 1)
    except OverflowError as exc:
        raise ValueError(
            "The period is outside the supported date range."
        ) from exc

    return business_period(start, end_date)