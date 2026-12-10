from dataclasses import dataclass
from datetime import date

from app.domain.batches import Batch, assess_batch
from app.domain.capacity import assess_capacity


@dataclass(frozen=True)
class ReplenishmentFacts:
    sku_id: str
    batch_id: str
    is_perishable: bool
    received_on: date | None
    expires_on: date | None
    quality_state: str

    source_bin_id: str
    source_warehouse_id: str
    source_category: str
    source_physical_units: int
    source_picked_units: int
    source_movement_committed_units: int

    destination_bin_id: str
    destination_warehouse_id: str
    destination_category: str
    destination_assigned_sku_id: str | None
    destination_capacity_units: int | None
    destination_occupied_units: int
    destination_incoming_committed_units: int

    active_replenishment_task_id: str | None


@dataclass(frozen=True)
class ReplenishmentCheck:
    source_free_units: int | None
    destination_remaining_units: int | None
    issues: tuple[str, ...]
    existing_task_id: str | None


def check_replenishment_line(
    *,
    facts: ReplenishmentFacts,
    requested_units: int,
    business_date: date,
) -> ReplenishmentCheck:
    """
    Check one proposed source/batch/destination line.

    This is only a partial preparation check. It does not validate the
    operator, due time, multi-batch totals or approval, and it does not
    create a task or commitment.
    """
    if (
        isinstance(requested_units, bool)
        or not isinstance(requested_units, int)
        or requested_units <= 0
    ):
        raise ValueError("Requested units must be a positive integer.")

    issues: list[str] = []

    if (
        facts.source_warehouse_id != "WH-01"
        or facts.destination_warehouse_id != "WH-01"
    ):
        issues.append("OUTSIDE_WH01")

    if facts.source_bin_id == facts.destination_bin_id:
        issues.append("SOURCE_EQUALS_DESTINATION")

    if facts.source_category != "RESERVE":
        issues.append("SOURCE_NOT_RESERVE")

    if facts.destination_category != "PICK":
        issues.append("DESTINATION_NOT_PICK")

    if facts.destination_assigned_sku_id != facts.sku_id:
        issues.append("DESTINATION_SKU_MISMATCH")

    if facts.active_replenishment_task_id is not None:
        issues.append("OPEN_REPLENISHMENT_EXISTS")

    batch = Batch(
        batch_id=facts.batch_id,
        sku_id=facts.sku_id,
        is_perishable=facts.is_perishable,
        received_on=facts.received_on,
        expires_on=facts.expires_on,
        quality_state=facts.quality_state,
    )

    eligibility = assess_batch(batch, business_date)

    for reason in eligibility.reasons:
        issues.append(f"BATCH_{reason}")

    source_claims = (
        facts.source_picked_units
        + facts.source_movement_committed_units
    )

    if source_claims > facts.source_physical_units:
        source_free = None
        issues.append("SOURCE_OVERCOMMITTED")
    else:
        source_free = facts.source_physical_units - source_claims

        if requested_units > source_free:
            issues.append("INSUFFICIENT_SOURCE_STOCK")

    capacity = assess_capacity(
        capacity_units=facts.destination_capacity_units,
        occupied_units=facts.destination_occupied_units,
        incoming_committed_units=(
            facts.destination_incoming_committed_units
        ),
    )

    if capacity.remaining_units is None:
        issues.append("DESTINATION_CAPACITY_UNKNOWN")
    elif capacity.remaining_units < 0:
        issues.append("DESTINATION_OVERCOMMITTED")
    elif requested_units > capacity.remaining_units:
        issues.append("INSUFFICIENT_DESTINATION_CAPACITY")

    return ReplenishmentCheck(
        source_free_units=source_free,
        destination_remaining_units=capacity.remaining_units,
        issues=tuple(issues),
        existing_task_id=facts.active_replenishment_task_id,
    )