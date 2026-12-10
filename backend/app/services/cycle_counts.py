import sqlite3
from datetime import date, timedelta
from typing import Any

from app.core.clock import BUSINESS_TIMEZONE, RequestClock
from app.domain.count_variance import calculate_count_variance
from app.domain.insight_status import insight_status
from app.domain.utc_times import parse_aware_datetime
from app.repositories.cycle_counts import read_completed_counts
from app.utils.errors import InvalidInputError
from app.repositories.zones import find_wh01_zone
from app.utils.errors import RecordNotFoundError

def build_count_discrepancy_insight(
    connection: sqlite3.Connection,
    *,
    clock: RequestClock,
    sku_id: str | None = None,
    bin_id: str | None = None,
    zone_id: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    """
    Report latest completed count discrepancies within the selected
    local-date period for each matching SKU/bin.

    Defaults to today and the previous 13 Kolkata business dates.

    Counter details, conflict checks and pending adjustment requests
    are not yet implemented.
    """
    if zone_id is not None:
        zone = find_wh01_zone(
            connection,
            zone_id=zone_id,
        )

        if zone is None:
            raise RecordNotFoundError(
                "The requested WH-01 zone was not found."
            )

    period_end = end_date or clock.business_date
    period_start = start_date or (period_end - timedelta(days=13))

    if period_start > period_end:
        raise InvalidInputError(
            "The start date must not be after the end date."
        )

    rows = read_completed_counts(
        connection,
        sku_id=sku_id,
        bin_id=bin_id,
        zone_id=zone_id
    )

    latest: dict[tuple[str, str], tuple[Any, Any]] = {}

    for row in rows:
        # A malformed completed timestamp must not be silently
        # interpreted as a valid date.
        completed_at = parse_aware_datetime(row["completed_at_utc"])

        if completed_at > clock.as_of_utc:
            continue

        completed_business_date = completed_at.astimezone(
            BUSINESS_TIMEZONE
        ).date()

        if not (
            period_start
            <= completed_business_date
            <= period_end
        ):
            continue

        key = (row["sku_id"], row["bin_id"])
        rank = (completed_at, row["count_id"])

        if key not in latest or rank > latest[key][0]:
            latest[key] = (rank, row)

    items: list[dict[str, Any]] = []

    for key in sorted(latest):
        row = latest[key][1]

        variance = calculate_count_variance(
            expected=row["expected_quantity"],
            counted=row["counted_quantity"],
        )

        if variance.difference == 0:
            continue

        items.append(
            {
                "count_id": row["count_id"],
                "sku_id": row["sku_id"],
                "bin_id": row["bin_id"],
                "expected_quantity": variance.expected,
                "counted_quantity": variance.counted,
                "difference": variance.difference,
                "difference_percent": variance.difference_percent,
                "completed_at_utc": row["completed_at_utc"],
                "recommendation": (
                    "REVIEW_ZERO_EXPECTED"
                    if variance.expected == 0
                    else "CONSIDER_RECOUNT"
                    if abs(variance.difference) * 10 >= variance.expected
                    else "CONSIDER_ADJUSTMENT"
                ),
            }
        )

    missing = [
        "COUNTER_DETAILS_NOT_IMPLEMENTED",
        "PENDING_ADJUSTMENT_STATUS_NOT_IMPLEMENTED",
        "COUNT_HISTORY_COMPLETENESS_NOT_VERIFIED",
    ]

    return {
        "status": insight_status(
            item_count=len(items),
            has_missing_data=bool(missing),
        ),
        "capability": "INS-07",
        "as_of": clock.as_of_utc.isoformat(),
        "warehouse_id": "WH-01",
        "scope": {
            "sku_id": sku_id,
            "bin_id": bin_id,
            "zone_id": zone_id,
        },
        "period": {
            "start_date": period_start.isoformat(),
            "end_date": period_end.isoformat(),
        },
        "items": items,
        "missing": missing,
        "rule_description": (
            "Latest completed count per matching SKU and bin within "
            "the selected Kolkata business-date period; difference "
            "is counted minus expected."
        ),
        "source_refs": [
            item["count_id"] for item in items
        ],
        "suggestions": (
            [
                "No completed counts were found in the selected scope and "
                "period; consider requesting a count. "
                "Count-history completeness is unverified."
            ]
            if not latest
            else []
        ),
        "recommendation_limitations": [
            "Recommendations are informational; no task or adjustment "
            "is created.",
            "Open count work and adjustment requests have not been checked; "
            "check for conflicts before requesting work.",
        ],
    }