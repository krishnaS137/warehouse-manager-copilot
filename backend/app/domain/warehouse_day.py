from datetime import date

from app.core.clock import BUSINESS_TIMEZONE
from app.domain.utc_times import parse_aware_datetime


def business_date_for_timestamp(timestamp: str) -> date:
    """Return the Asia/Kolkata business date of an aware timestamp."""
    instant = parse_aware_datetime(timestamp)
    return instant.astimezone(BUSINESS_TIMEZONE).date()