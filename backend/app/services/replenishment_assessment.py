import sqlite3
from typing import Any

from app.core.clock import RequestClock
from app.domain.replenishment_aggregation import (
    assess_replenishment_lines,
)
from app.domain.replenishment_inputs import (
    ReplenishmentAssessmentInput,
)
from app.domain.replenishment_issue_text import describe_issue
from app.repositories.replenishment_lines import (
    read_replenishment_lines,
)
from app.services.staff_scheduling import assess_named_staff


REPLENISHMENT_SKILL = "REPLENISHMENT"


def assess_replenishment_request(
    connection: sqlite3.Connection,
    *,
    request: ReplenishmentAssessmentInput,
    clock: RequestClock,
) -> dict[str, Any]:
    """
    Assess the currently implemented parts of an ACT-16 request.

    The caller must provide a connection in a read transaction so that
    the data is read from a consistent SQLite snapshot.
    """
    if not connection.in_transaction:
        raise RuntimeError(
            "Replenishment assessment requires a read transaction."
        )

    staff = assess_named_staff(
        connection,
        staff_id=request.staff_id,
        required_skill=REPLENISHMENT_SKILL,
        due_at_utc=request.due_at,
    )

    facts = read_replenishment_lines(
        connection,
        request=request,
    )

    lines = assess_replenishment_lines(
        request=request,
        facts=facts,
        business_date=clock.business_date,
    )

    issue_codes = list(staff.eligibility.issues)
    issue_codes.extend(lines["global_issues"])

    if request.due_at <= clock.as_of_utc:
        issue_codes.append("DUE_TIME_NOT_FUTURE")

    for line in lines["lines"]:
        issue_codes.extend(line["check"]["issues"])

    # Preserve first occurrence order while removing duplicate codes.
    issue_codes = list(dict.fromkeys(issue_codes))

    return {
        "status": "partial_assessment",
        "action_code": "ACT-16",
        "as_of": clock.as_of_utc.isoformat(),
        "business_date": clock.business_date.isoformat(),
        "staff": {
            "staff_id": staff.staff_id,
            "full_name": staff.full_name,
            "eligible_for_checked_rules": staff.eligibility.eligible,
        },
        "assessment": lines,
        "issues": [
            {
                "code": code,
                "message": describe_issue(code),
            }
            for code in issue_codes
        ],
        "limitations": [
            "This does not create a preview, task or commitment.",
            "Automatic batch rotation is not applied.",
            "Workload warning is not calculated.",
            "Facts must be revalidated during preparation and approval.",
        ],
    }