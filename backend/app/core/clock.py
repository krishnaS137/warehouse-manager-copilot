from dataclasses import dataclass
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo


BUSINESS_TIMEZONE = ZoneInfo("Asia/Kolkata")


@dataclass(frozen=True)
class RequestClock:
    """
    One captured instant and its corresponding business date.

    Create one instance at the start of a request and pass it to
    time-sensitive business logic.
    """

    as_of_utc: datetime
    business_date: date

    @classmethod
    def capture(cls, now: datetime | None = None) -> "RequestClock":
        """
        Capture the current instant, or use an injected test instant.

        Any supplied datetime must be timezone-aware.
        """
        instant = now if now is not None else datetime.now(timezone.utc)

        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("The request instant must be timezone-aware.")

        as_of_utc = instant.astimezone(timezone.utc)
        business_date = as_of_utc.astimezone(
            BUSINESS_TIMEZONE
        ).date()

        return cls(
            as_of_utc=as_of_utc,
            business_date=business_date,
        )