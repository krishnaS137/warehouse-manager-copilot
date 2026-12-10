import sqlite3
from dataclasses import asdict
from datetime import date
from typing import Any

from app.domain.replenishment_checks import check_replenishment_line
from app.repositories.replenishment import read_replenishment_facts


def inspect_replenishment_line(
    connection: sqlite3.Connection,
    *,
    source_bin_id: str,
    batch_id: str,
    destination_bin_id: str,
    requested_units: int,
    business_date: date,
) -> dict[str, Any]:
    """
    Perform partial, read-only checks on a proposed line.

    An empty issues list does NOT mean an action is ready or approved:
    staff, due time, multi-line totals, batch rotation and all other
    action-specific checks are still required.
    """
    facts = read_replenishment_facts(
        connection,
        source_bin_id=source_bin_id,
        batch_id=batch_id,
        destination_bin_id=destination_bin_id,
    )

    result = check_replenishment_line(
        facts=facts,
        requested_units=requested_units,
        business_date=business_date,
    )

    return asdict(result)