from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class RosterEntry:
    start_at_utc: datetime
    end_at_utc: datetime
    on_leave: bool


@dataclass(frozen=True)
class StaffEligibility:
    eligible: bool
    issues: tuple[str, ...]


def assess_staff_eligibility(
    *,
    active: bool,
    skills: frozenset[str],
    required_skill: str,
    due_at_utc: datetime,
    roster: tuple[RosterEntry, ...],
) -> StaffEligibility:
    """
    Check basic eligibility for the supplied due time.

    This does not calculate workload or predict exact free time.
    """
    if due_at_utc.tzinfo is None or due_at_utc.utcoffset() is None:
        raise ValueError("Due time must be timezone-aware.")

    issues: list[str] = []

    if not active:
        issues.append("STAFF_INACTIVE")

    if required_skill not in skills:
        issues.append("STAFF_SKILL_MISSING")

    matching: list[RosterEntry] = []

    for entry in roster:
        if (
            entry.start_at_utc.tzinfo is None
            or entry.start_at_utc.utcoffset() is None
            or entry.end_at_utc.tzinfo is None
            or entry.end_at_utc.utcoffset() is None
        ):
            raise ValueError("Roster times must be timezone-aware.")

        if entry.start_at_utc >= entry.end_at_utc:
            raise ValueError("Roster start must be before end.")

        if entry.start_at_utc <= due_at_utc < entry.end_at_utc:
            matching.append(entry)

    if not matching:
        issues.append("STAFF_NOT_ROSTERED")
    elif len(matching) > 1:
        # Conflicting roster records need investigation; don't guess.
        issues.append("STAFF_ROSTER_AMBIGUOUS")
    elif matching[0].on_leave:
        issues.append("STAFF_ON_LEAVE")

    return StaffEligibility(
        eligible=not issues,
        issues=tuple(issues),
    )