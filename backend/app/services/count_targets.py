import sqlite3
from typing import Any

from app.domain.count_scope import CountScopeRequest
from app.repositories.count_targets import (
    read_sku_ids,
    read_wh01_bins,
    read_wh01_zone_ids,
    sku_exists,
)
from app.repositories.zones import find_wh01_zone
from app.utils.errors import RecordNotFoundError


def _group(
    *,
    target_type: str,
    target_id: str,
    bins,
) -> dict[str, Any]:
    bin_ids = [row["bin_id"] for row in bins]
    issues: list[str] = []

    if not bin_ids:
        issues.append("NO_MATCHING_WH01_BINS")

    # Our current count-record schema requires a SKU. Do not pretend
    # that counting an unassigned/empty bin is already supported.
    if any(row["assigned_sku_id"] is None for row in bins):
        issues.append("UNASSIGNED_BIN_COUNT_NOT_IMPLEMENTED")

    return {
        "target_type": target_type,
        "target_id": target_id,
        "bin_ids": bin_ids,
        "issues": issues,
    }


def resolve_count_targets(
    connection: sqlite3.Connection,
    *,
    request: CountScopeRequest,
) -> dict[str, Any]:
    """
    Resolve target groups for a possible ACT-17 request.

    This is read-only. It does not validate staff, detect overlapping
    count tasks, create a preview or create count work.
    """
    groups: list[dict[str, Any]] = []
    unzoned_bin_ids: list[str] = []

    if request.scope_kind == "SKU":
        if not sku_exists(connection, sku_id=request.target_id):
            raise RecordNotFoundError("The requested SKU was not found.")

        bins = read_wh01_bins(
            connection,
            sku_id=request.target_id,
        )

        groups.append(
            _group(
                target_type="SKU",
                target_id=request.target_id,
                bins=bins,
            )
        )

    elif request.scope_kind == "BIN":
        bins = read_wh01_bins(
            connection,
            bin_id=request.target_id,
        )

        if not bins:
            raise RecordNotFoundError(
                "The requested WH-01 bin was not found."
            )

        groups.append(
            _group(
                target_type="BIN",
                target_id=request.target_id,
                bins=bins,
            )
        )

    elif request.scope_kind == "ZONE":
        zone = find_wh01_zone(
            connection,
            zone_id=request.target_id,
        )

        if zone is None:
            raise RecordNotFoundError(
                "The requested WH-01 zone was not found."
            )

        bins = read_wh01_bins(
            connection,
            zone_id=request.target_id,
        )

        groups.append(
            _group(
                target_type="ZONE",
                target_id=request.target_id,
                bins=bins,
            )
        )

    elif request.scope_kind == "ALL_SKUS":
        bins = read_wh01_bins(connection)

        for sku_id in read_sku_ids(connection):
            matching = [
                row
                for row in bins
                if row["assigned_sku_id"] == sku_id
            ]

            groups.append(
                _group(
                    target_type="SKU",
                    target_id=sku_id,
                    bins=matching,
                )
            )

    elif request.scope_kind == "ALL_BINS":
        for row in read_wh01_bins(connection):
            groups.append(
                _group(
                    target_type="BIN",
                    target_id=row["bin_id"],
                    bins=[row],
                )
            )

    elif request.scope_kind == "ALL_ZONES":
        bins = read_wh01_bins(connection)

        for zone_id in read_wh01_zone_ids(connection):
            matching = [
                row
                for row in bins
                if row["zone_id"] == zone_id
            ]

            groups.append(
                _group(
                    target_type="ZONE",
                    target_id=zone_id,
                    bins=matching,
                )
            )

        unzoned_bin_ids = [
            row["bin_id"]
            for row in bins
            if row["zone_id"] is None
        ]

    return {
        "status": "targets_resolved",
        "warehouse_id": "WH-01",
        "scope_kind": request.scope_kind,
        "target_id": request.target_id,
        "groups": groups,
        "unzoned_bin_ids": unzoned_bin_ids,
        "limitations": [
            "This is not an action preview and creates no tasks.",
            "Staff and overlapping open count work are not checked.",
            "Final task grouping and effects require manager approval.",
        ],
    }