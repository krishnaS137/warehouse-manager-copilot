import sqlite3
from typing import Any

from app.core.clock import RequestClock
from app.domain.stock_age import StockAgeFacts, assess_stock_age
from app.repositories.stock_age import get_wh01_stock_age_records


def build_stock_age_insight(
    connection: sqlite3.Connection,
    *,
    clock: RequestClock,
    sku_id: str | None = None,
    bin_id: str | None = None,
) -> dict[str, Any]:
    """
    Build the currently implemented age/expiry portion of INS-06.

    This is read-only and does not create a preview or suggestion.
    """
    records = get_wh01_stock_age_records(
        connection,
        sku_id=sku_id,
        bin_id=bin_id,
    )

    items: list[dict[str, Any]] = []
    missing: list[dict[str, str]] = []

    for record in records:
        assessment = assess_stock_age(
            StockAgeFacts(
                received_on=record.received_on,
                expires_on=record.expires_on,
                is_perishable=record.is_perishable,
                quality_state=record.quality_state,
            ),
            business_date=clock.business_date,
        )

        for flag in assessment.flags:
            if flag in {
                "RECEIPT_DATE_UNKNOWN",
                "RECEIPT_DATE_IN_FUTURE",
                "PERISHABLE_EXPIRY_UNKNOWN",
                "NONPERISHABLE_EXPIRY_CONFLICT",
            }:
                missing.append(
                    {
                        "batch_id": record.batch_id,
                        "bin_id": record.bin_id,
                        "issue": flag,
                    }
                )

        items.append(
            {
                "sku_id": record.sku_id,
                "sku_name": record.sku_name,
                "batch_id": record.batch_id,
                "bin_id": record.bin_id,
                "quantity": record.quantity,
                "is_perishable": record.is_perishable,
                "received_on": (
                    record.received_on.isoformat()
                    if record.received_on
                    else None
                ),
                "expires_on": (
                    record.expires_on.isoformat()
                    if record.expires_on
                    else None
                ),
                "quality_state": record.quality_state,
                "age_days": assessment.age_days,
                "days_until_expiry": assessment.days_until_expiry,
                "expired": assessment.expired,
                "flags": list(assessment.flags),
            }
        )

    if not items:
        status = "empty"
    elif missing:
        status = "missing_data"
    else:
        status = "ok"

    return {
        "status": status,
        "capability": "INS-06",
        "as_of": clock.as_of_utc.isoformat(),
        "business_date": clock.business_date.isoformat(),
        "warehouse_id": "WH-01",
        "items": items,
        "missing": missing,
        "rule_description": (
            "Expiry is valid through its local expiry date; "
            "age uses the Kolkata business date."
        ),
        "source_refs": [
            {
                "sku_id": item["sku_id"],
                "batch_id": item["batch_id"],
                "bin_id": item["bin_id"],
            }
            for item in items
        ],
        "suggestions": [],
        "limitations": [
            "Slow-movement analysis is not implemented.",
            "Bin category is not available in the current schema.",
        ],
    }