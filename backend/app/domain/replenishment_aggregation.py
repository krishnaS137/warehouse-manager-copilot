from dataclasses import asdict
from datetime import date
from typing import Any, Sequence

from app.domain.replenishment_checks import (
    ReplenishmentFacts,
    check_replenishment_line,
)
from app.domain.replenishment_inputs import (
    ReplenishmentAssessmentInput,
)


def assess_replenishment_lines(
    *,
    request: ReplenishmentAssessmentInput,
    facts: Sequence[ReplenishmentFacts],
    business_date: date,
) -> dict[str, Any]:
    """
    Check selected lines and combined destination capacity.

    The facts must correspond to the request lines in the same order.
    This still does not constitute action approval.
    """
    if len(facts) != len(request.lines):
        raise ValueError("Each request line needs matching facts.")

    line_results: list[dict[str, Any]] = []
    total_requested = 0
    global_issues: list[str] = []

    for line, line_facts in zip(request.lines, facts):
        if (
            line.source_bin_id != line_facts.source_bin_id
            or line.batch_id != line_facts.batch_id
            or request.destination_bin_id
            != line_facts.destination_bin_id
        ):
            raise ValueError("Line facts do not match the request.")

        result = check_replenishment_line(
            facts=line_facts,
            requested_units=line.quantity,
            business_date=business_date,
        )

        issues = list(result.issues)

        if line_facts.sku_id != request.sku_id:
            issues.append("REQUEST_SKU_MISMATCH")

        line_results.append(
            {
                "source_bin_id": line.source_bin_id,
                "batch_id": line.batch_id,
                "quantity": line.quantity,
                "check": {
                    **asdict(result),
                    "issues": issues,
                },
            }
        )

        total_requested += line.quantity

    # Every line uses the same destination. Capacity facts are read
    # within one read transaction by the calling service.
    remaining = facts[0].destination_capacity_units

    if remaining is not None:
        remaining = (
            remaining
            - facts[0].destination_occupied_units
            - facts[0].destination_incoming_committed_units
        )

        if remaining >= 0 and total_requested > remaining:
            global_issues.append(
                "COMBINED_DESTINATION_CAPACITY_EXCEEDED"
            )

    return {
        "total_requested": total_requested,
        "destination_remaining_units": remaining,
        "global_issues": global_issues,
        "lines": line_results,
    }