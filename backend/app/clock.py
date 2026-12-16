from datetime import datetime, timezone
from zoneinfo import ZoneInfo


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

    @property
    def tz(self) -> ZoneInfo:
        return self._tz

    def local_now(self) -> datetime:
        return self.now().astimezone(self._tz)

    def now_iso(self) -> str:
        return self.now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def business_date(self) -> str:
        return self.now().astimezone(self._tz).date().isoformat()