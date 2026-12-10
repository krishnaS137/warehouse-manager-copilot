from datetime import datetime, timezone


def parse_aware_datetime(value: str) -> datetime:
    """Parse an ISO timestamp and return its UTC equivalent."""
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid ISO timestamp.") from exc

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Timestamp must include a timezone.")

    return parsed.astimezone(timezone.utc)