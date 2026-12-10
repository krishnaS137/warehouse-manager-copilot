import sqlite3
from dataclasses import dataclass

from app.domain.roster_eligibility import RosterEntry
from app.domain.utc_times import parse_aware_datetime
from app.utils.errors import RecordNotFoundError


@dataclass(frozen=True)
class StaffScheduleFacts:
    staff_id: str
    full_name: str
    active: bool
    skills: frozenset[str]
    roster: tuple[RosterEntry, ...]


def read_staff_schedule(
    connection: sqlite3.Connection,
    *,
    staff_id: str,
) -> StaffScheduleFacts:
    staff = connection.execute(
        """
        SELECT staff_id, full_name, active
        FROM staff
        WHERE staff_id = ?
        """,
        (staff_id,),
    ).fetchone()

    if staff is None:
        raise RecordNotFoundError(
            "The requested staff member was not found."
        )

    skills = connection.execute(
        """
        SELECT skill_code
        FROM staff_skills
        WHERE staff_id = ?
        ORDER BY skill_code
        """,
        (staff_id,),
    ).fetchall()

    roster_rows = connection.execute(
        """
        SELECT start_at_utc, end_at_utc, on_leave
        FROM staff_roster
        WHERE staff_id = ?
        ORDER BY start_at_utc, roster_id
        """,
        (staff_id,),
    ).fetchall()

    return StaffScheduleFacts(
        staff_id=staff["staff_id"],
        full_name=staff["full_name"],
        active=bool(staff["active"]),
        skills=frozenset(row["skill_code"] for row in skills),
        roster=tuple(
            RosterEntry(
                start_at_utc=parse_aware_datetime(
                    row["start_at_utc"]
                ),
                end_at_utc=parse_aware_datetime(
                    row["end_at_utc"]
                ),
                on_leave=bool(row["on_leave"]),
            )
            for row in roster_rows
        ),
    )