import sqlite3
from typing import Any

from app.core.clock import RequestClock
from app.repositories.zone_capacity import (
    read_unzoned_bins,
    read_zone_capacity,
)
from app.utils.errors import RecordNotFoundError


def build_zone_capacity_insight(
    connection: sqlite3.Connection,
    *,
    clock: RequestClock,
    zone_id: str | None = None,
) -> dict[str, Any]:
    rows = read_zone_capacity(
        connection,
        zone_id=zone_id,
    )

    if zone_id is not None and not rows:
        raise RecordNotFoundError(
            "The requested WH-01 zone was not found."
        )

    storage: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    unclassified: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []

    for row in rows:
        capacity = row["capacity_units"]
        occupied = row["occupied_units"]
        zone_type = row["zone_type"]

        if capacity is None:
            missing.append(
                {
                    "zone_id": row["zone_id"],
                    "issue": "CAPACITY_UNKNOWN",
                }
            )
        elif capacity == 0:
            missing.append(
                {
                    "zone_id": row["zone_id"],
                    "issue": "ZERO_CAPACITY",
                }
            )

        if zone_type == "UNKNOWN":
            missing.append(
                {
                    "zone_id": row["zone_id"],
                    "issue": "ZONE_TYPE_UNKNOWN",
                }
            )

        item = {
            "zone_id": row["zone_id"],
            "name": row["name"],
            "zone_type": zone_type,
            "occupied_units": occupied,
            "capacity_units": capacity,
            "fill_percent": (
                occupied * 100 / capacity
                if capacity
                else None
            ),
            "free_units": (
                max(capacity - occupied, 0)
                if capacity is not None
                else None
            ),
            "over_capacity_units": (
                max(occupied - capacity, 0)
                if capacity is not None
                else None
            ),
            "occupied_bins": row["occupied_bins"],
            "total_bins": row["total_bins"],
            "nearly_full": (
                occupied * 100 >= capacity * 85
                if capacity
                else None
            ),
        }

        if zone_type in {"PICK", "RESERVE"}:
            storage.append(item)
        elif zone_type in {
            "QUARANTINE",
            "DAMAGED",
            "RETURNS",
            "HOLD",
        }:
            held.append(item)
        else:
            unclassified.append(item)

    unzoned = (
        read_unzoned_bins(connection)
        if zone_id is None
        else 0
    )

    if unzoned:
        missing.append(
            {
                "issue": "UNZONED_BINS",
                "bin_count": unzoned,
            }
        )

    if any(item["nearly_full"] for item in storage):
        storage_summary = "near_full_found"
    elif missing:
        storage_summary = "incomplete"
    elif not storage:
        storage_summary = "no_storage_zones"
    else:
        storage_summary = "none_near_full"

    return {
        "status": (
            "missing_data"
            if missing
            else "ok"
            if rows
            else "empty"
        ),
        "capability": "INS-05",
        "as_of": clock.as_of_utc.isoformat(),
        "warehouse_id": "WH-01",
        "scope": {"zone_id": zone_id},
        "items": storage,
        "held_zones": held,
        "unclassified_zones": unclassified,
        "threshold_percent": 85,
        "storage_summary": storage_summary,
        "missing": missing,
        "source_refs": [
            row["zone_id"]
            for row in rows
        ],
        "suggestions": [],
        "rule_description": (
            "Physical stock counts even when unusable; pick and "
            "reserve zones are flagged at 85 percent."
        ),
        "limitations": [
            "Relocation recommendations require live transfer "
            "eligibility and conflict checks."
        ],
    }