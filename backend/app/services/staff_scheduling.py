import sqlite3
from dataclasses import dataclass
from datetime import datetime

from app.domain.roster_eligibility import (
    StaffEligibility,
    assess_staff_eligibility,
)
from app.repositories.staff_scheduling import read_staff_schedule


@dataclass(frozen=True)
class StaffAssessment:
    staff_id: str
    full_name: str
    eligibility: StaffEligibility


def assess_named_staff(
    connection: sqlite3.Connection,
    *,
    staff_id: str,
    required_skill: str,
    due_at_utc: datetime,
) -> StaffAssessment:
    """Assess the explicitly selected staff member."""
    facts = read_staff_schedule(
        connection,
        staff_id=staff_id,
    )

    eligibility = assess_staff_eligibility(
        active=facts.active,
        skills=facts.skills,
        required_skill=required_skill,
        due_at_utc=due_at_utc,
        roster=facts.roster,
    )

    return StaffAssessment(
        staff_id=facts.staff_id,
        full_name=facts.full_name,
        eligibility=eligibility,
    )