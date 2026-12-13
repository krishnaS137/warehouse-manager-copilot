from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


def to_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Clock:
    """The only source of 'now'. Real time by default; tests/demo pass a fixed instant."""

    def __init__(self, fixed: datetime | None = None, tz: str = "Asia/Kolkata"):
        if fixed is not None and fixed.tzinfo is None:
            raise ValueError("fixed time must be timezone-aware")
        self._fixed = fixed
        self._tz = ZoneInfo(tz)

    @classmethod
    def from_override(cls, text: str, tz: str = "Asia/Kolkata") -> "Clock":
        """text like '2026-12-12T09:30:00Z' (CLOCK_OVERRIDE); empty = real clock."""
        if not text:
            return cls(tz=tz)
        return cls(datetime.fromisoformat(text.replace("Z", "+00:00")), tz)

    def now(self) -> datetime:
        return self._fixed or datetime.now(timezone.utc)

    def now_iso(self) -> str:
        return to_iso(self.now())

    def business_date(self) -> str:
        return self.now().astimezone(self._tz).date().isoformat()

    def day_bounds(self, date: str) -> tuple[str, str]:
        """UTC start (inclusive) and end (exclusive) of an IST business date."""
        start = datetime.fromisoformat(date).replace(tzinfo=self._tz)
        return to_iso(start), to_iso(start + timedelta(days=1))

    def local_to_iso(self, date: str, hhmm: str) -> str:
        """An IST wall-clock time on a business date -> UTC ISO text."""
        h, m = map(int, hhmm.split(":"))
        return to_iso(datetime.fromisoformat(date).replace(hour=h, minute=m, tzinfo=self._tz))

    def plus(self, **delta) -> str:
        return to_iso(self.now() + timedelta(**delta))

    def local(self, ts: str | None) -> str | None:
        """UTC ISO text -> 'YYYY-MM-DD HH:MM' in the warehouse time zone (for the manager)."""
        if not ts:
            return None
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(self._tz)
        return dt.strftime("%Y-%m-%d %H:%M")