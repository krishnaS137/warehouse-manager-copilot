from datetime import datetime, timezone

from app.domain.roster_eligibility import (
    RosterEntry,
    assess_staff_eligibility,
)


def at(hour: int) -> datetime:
    return datetime(2026, 3, 10, hour, tzinfo=timezone.utc)


def test_qualified_rostered_worker_is_eligible() -> None:
    result = assess_staff_eligibility(
        active=True,
        skills=frozenset({"REPLENISHMENT"}),
        required_skill="REPLENISHMENT",
        due_at_utc=at(10),
        roster=(RosterEntry(at(8), at(16), False),),
    )

    assert result.eligible


def test_worker_on_leave_is_not_eligible() -> None:
    result = assess_staff_eligibility(
        active=True,
        skills=frozenset({"REPLENISHMENT"}),
        required_skill="REPLENISHMENT",
        due_at_utc=at(10),
        roster=(RosterEntry(at(8), at(16), True),),
    )

    assert not result.eligible
    assert "STAFF_ON_LEAVE" in result.issues