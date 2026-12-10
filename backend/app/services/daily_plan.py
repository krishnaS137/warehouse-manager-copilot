import sqlite3
from dataclasses import asdict
from datetime import date, timedelta
from typing import Any

from app.core.clock import RequestClock
from app.domain.insight_status import insight_status
from app.domain.plan_comparison import compare_plan_to_actual
from app.domain.utc_times import parse_aware_datetime
from app.domain.warehouse_day import business_date_for_timestamp
from app.repositories.daily_metrics import (
    read_daily_coverage,
    read_daily_plan,
    read_receipt_and_dispatch_movements,
)


def build_daily_plan_insight(
    connection: sqlite3.Connection,
    *,
    clock: RequestClock,
    business_date: date | None = None,
) -> dict[str, Any]:
    """
    Compare planned and actual receipt/dispatch units.

    Defaults to yesterday in the Kolkata business calendar.
    """
    target_date = business_date or (
        clock.business_date - timedelta(days=1)
    )

    plan = read_daily_plan(
        connection,
        business_date=target_date,
    )

    coverage = read_daily_coverage(
        connection,
        business_date=target_date,
    )

    movements = read_receipt_and_dispatch_movements(connection)

    receipt_units = 0
    dispatch_units = 0

    receipt_data_invalid = False
    dispatch_data_invalid = False

    source_refs: list[str] = []

    for movement in movements:
        movement_type = movement["movement_type"]

        try:
            instant = parse_aware_datetime(movement["occurred_at"])
            movement_date = business_date_for_timestamp(
                movement["occurred_at"]
            )
        except ValueError:
            # We cannot determine which date a malformed timestamp
            # belongs to, so do not claim complete actuals for its type.
            if movement_type == "RECEIPT":
                receipt_data_invalid = True
            else:
                dispatch_data_invalid = True
            continue

        if instant > clock.as_of_utc or movement_date != target_date:
            continue

        quantity = movement["quantity_delta"]

        if movement_type == "RECEIPT":
            if quantity <= 0:
                receipt_data_invalid = True
                continue
            receipt_units += quantity
        else:
            if quantity >= 0:
                dispatch_data_invalid = True
                continue
            dispatch_units += -quantity

        source_refs.append(movement["movement_id"])

    receipts_complete = (
        coverage is not None
        and bool(coverage["receipts_complete"])
        and not receipt_data_invalid
    )

    dispatches_complete = (
        coverage is not None
        and bool(coverage["dispatches_complete"])
        and not dispatch_data_invalid
    )

    planned_receipts = (
        plan["planned_receipt_units"] if plan else None
    )
    planned_dispatches = (
        plan["planned_dispatch_units"] if plan else None
    )

    actual_receipts = receipt_units if receipts_complete else None
    actual_dispatches = dispatch_units if dispatches_complete else None

    receipts = compare_plan_to_actual(
        planned=planned_receipts,
        actual=actual_receipts,
    )
    dispatches = compare_plan_to_actual(
        planned=planned_dispatches,
        actual=actual_dispatches,
    )

    missing: list[str] = []

    if planned_receipts is None:
        missing.append("RECEIPT_PLAN_UNKNOWN")

    if planned_dispatches is None:
        missing.append("DISPATCH_PLAN_UNKNOWN")

    if not receipts_complete:
        missing.append("RECEIPT_ACTUALS_UNVERIFIED")

    if not dispatches_complete:
        missing.append("DISPATCH_ACTUALS_UNVERIFIED")

    metrics = {
        "receipts": asdict(receipts),
        "dispatches": asdict(dispatches),
    }

    return {
        "status": insight_status(
            item_count=1,
            has_missing_data=bool(missing),
        ),
        "capability": "INS-02",
        "as_of": clock.as_of_utc.isoformat(),
        "business_date": target_date.isoformat(),
        "warehouse_id": "WH-01",
        "items": [],
        "metrics": metrics,
        "missing": missing,
        "rule_description": (
            "Variance is actual minus plan. Actuals are reported only "
            "when the corresponding daily history is marked complete."
        ),
        "source_refs": source_refs,
        "suggestions": [],
    }