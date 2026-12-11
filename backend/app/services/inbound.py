import sqlite3
from typing import Any

from app.core.clock import (
    BUSINESS_TIMEZONE,
    RequestClock,
)
from app.domain.utc_times import parse_aware_datetime
from app.repositories.inbound import (
    read_open_inbound_deliveries,
)


def build_inbound_insight(
    connection: sqlite3.Connection,
    *,
    clock: RequestClock,
) -> dict[str, Any]:
    """
    Classify today's due and all overdue WH-01 deliveries.

    This reads current stored delivery statuses. It does not create
    an appointment, task, message or preview.
    """
    due = []
    overdue = []
    unknown = []
    missing = []

    rows = read_open_inbound_deliveries(connection)

    for row in rows:
        item = {
            "delivery_id": row["delivery_id"],
            "po_id": row["po_id"],
            "supplier_id": row["supplier_id"],
            "supplier_name": row["supplier_name"],
            "expected_at_utc": row["expected_at_utc"],
            "status": row["status"],
            "arrived_at_utc": row["arrived_at_utc"],
            "appointment_id": row["appointment_id"],
            "dock_id": row["dock_id"],
            "appointment_start_at_utc": (
                row["appointment_start_at_utc"]
            ),
            "appointment_end_at_utc": (
                row["appointment_end_at_utc"]
            ),
        }

        if row["supplier_kind"] != "SUPPLIER":
            missing.append(
                {
                    "delivery_id": row["delivery_id"],
                    "issue": "SUPPLIER_KIND_INVALID",
                }
            )

        if row["expected_at_utc"] is None:
            item["reason"] = "EXPECTED_TIME_UNKNOWN"
            unknown.append(item)

            missing.append(
                {
                    "delivery_id": row["delivery_id"],
                    "issue": "EXPECTED_TIME_UNKNOWN",
                }
            )
            continue

        try:
            expected = parse_aware_datetime(
                row["expected_at_utc"]
            )
        except ValueError:
            item["reason"] = "EXPECTED_TIME_INVALID"
            unknown.append(item)

            missing.append(
                {
                    "delivery_id": row["delivery_id"],
                    "issue": "EXPECTED_TIME_INVALID",
                }
            )
            continue

        expected_local = expected.astimezone(
            BUSINESS_TIMEZONE
        )

        item["expected_at_local"] = (
            expected_local.isoformat()
        )

        item["is_due_today"] = (
            expected_local.date() == clock.business_date
        )

        item["is_overdue"] = (
            expected < clock.as_of_utc
        )

        item["hours_late"] = (
            (clock.as_of_utc - expected).total_seconds()
            / 3600
            if item["is_overdue"]
            else 0.0
        )

        if item["is_overdue"]:
            if row["status"] in {"EXPECTED", "SCHEDULED"}:
                item["overdue_class"] = "NOT_ARRIVED"

            elif row["status"] in {"ARRIVED", "UNLOADING"}:
                item["overdue_class"] = "ARRIVED_WAITING"

            elif row["status"] == "PARTIAL":
                item["overdue_class"] = "PARTIAL"

            else:
                item["overdue_class"] = None
        else:
            item["overdue_class"] = None

        if item["is_due_today"]:
            due.append((expected, item))

        if item["is_overdue"]:
            overdue.append((expected, item))

    due_items = [
        item
        for _, item in sorted(
            due,
            key=lambda pair: (
                pair[0],
                pair[1]["delivery_id"],
            ),
        )
    ]

    overdue_items = [
        item
        for _, item in sorted(
            overdue,
            key=lambda pair: (
                pair[0],
                pair[1]["delivery_id"],
            ),
        )
    ]

    return {
        "status": (
            "missing_data"
            if missing
            else "ok"
            if due_items or overdue_items
            else "empty"
        ),
        "capability": "INS-01",
        "as_of": clock.as_of_utc.isoformat(),
        "business_date": clock.business_date.isoformat(),
        "warehouse_id": "WH-01",
        "metrics": {
            "due_today_count": len(due_items),
            "overdue_count": len(overdue_items),
        },
        "items": due_items,
        "overdue": overdue_items,
        "unknown_expected_time": unknown,
        "missing": missing,
        "rule_description": (
            "Open deliveries expected on the Kolkata business "
            "date are due today; those whose expected time has "
            "passed are overdue. Categories can overlap."
        ),
        "source_refs": sorted(
            {
                item["delivery_id"]
                for item in (
                    due_items + overdue_items + unknown
                )
            }
        ),
        "suggestions": [],
        "limitations": [
            "Appointment, unloading and contact recommendations "
            "require action-specific availability and "
            "existing-work checks."
        ],
    }