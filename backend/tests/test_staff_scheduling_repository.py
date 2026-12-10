from contextlib import closing

from app.db.connection import connect_database, write_transaction
from app.repositories.staff_scheduling import read_staff_schedule


def test_staff_repository_reads_skill_and_roster(
    replenishment_environment,
) -> None:
    database_path = replenishment_environment

    with write_transaction(database_path) as connection:
        connection.execute(
            "INSERT INTO staff (staff_id, full_name) VALUES (?, ?)",
            ("STAFF-01", "Fictional Worker"),
        )
        connection.execute(
            "INSERT INTO staff_skills VALUES (?, ?)",
            ("STAFF-01", "REPLENISHMENT"),
        )
        connection.execute(
            """
            INSERT INTO staff_roster (
                roster_id, staff_id, business_date, shift_name,
                start_at_utc, end_at_utc, on_leave
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "ROSTER-01",
                "STAFF-01",
                "2026-03-10",
                "DAY",
                "2026-03-10T08:00:00Z",
                "2026-03-10T16:00:00Z",
                0,
            ),
        )

    with closing(connect_database(database_path)) as connection:
        facts = read_staff_schedule(
            connection,
            staff_id="STAFF-01",
        )

    assert facts.full_name == "Fictional Worker"
    assert "REPLENISHMENT" in facts.skills
    assert len(facts.roster) == 1