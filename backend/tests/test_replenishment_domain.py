from dataclasses import replace
from datetime import date

from app.domain.replenishment_checks import (
    ReplenishmentFacts,
    check_replenishment_line,
)


def valid_facts() -> ReplenishmentFacts:
    return ReplenishmentFacts(
        sku_id="SKU-01",
        batch_id="BATCH-01",
        is_perishable=True,
        received_on=date(2026, 3, 1),
        expires_on=date(2026, 3, 20),
        quality_state="PASS",
        source_bin_id="RESERVE-01",
        source_warehouse_id="WH-01",
        source_category="RESERVE",
        source_physical_units=50,
        source_picked_units=10,
        source_movement_committed_units=5,
        destination_bin_id="PICK-01",
        destination_warehouse_id="WH-01",
        destination_category="PICK",
        destination_assigned_sku_id="SKU-01",
        destination_capacity_units=40,
        destination_occupied_units=10,
        destination_incoming_committed_units=5,
        active_replenishment_task_id=None,
    )


def test_source_and_destination_commitments_are_counted() -> None:
    result = check_replenishment_line(
        facts=valid_facts(),
        requested_units=20,
        business_date=date(2026, 3, 10),
    )

    assert result.source_free_units == 35
    assert result.destination_remaining_units == 25
    assert result.issues == ()


def test_existing_replenishment_is_reported_not_completed() -> None:
    facts = replace(
        valid_facts(),
        active_replenishment_task_id="TASK-EXISTING",
    )

    result = check_replenishment_line(
        facts=facts,
        requested_units=10,
        business_date=date(2026, 3, 10),
    )

    assert "OPEN_REPLENISHMENT_EXISTS" in result.issues
    assert result.existing_task_id == "TASK-EXISTING"


def test_failed_qc_and_unknown_capacity_are_blocking_issues() -> None:
    facts = replace(
        valid_facts(),
        quality_state="FAIL",
        destination_capacity_units=None,
    )

    result = check_replenishment_line(
        facts=facts,
        requested_units=10,
        business_date=date(2026, 3, 10),
    )

    assert "BATCH_QC_FAILED" in result.issues
    assert "DESTINATION_CAPACITY_UNKNOWN" in result.issues


def test_expiry_date_itself_remains_valid() -> None:
    facts = replace(
        valid_facts(),
        expires_on=date(2026, 3, 10),
    )

    result = check_replenishment_line(
        facts=facts,
        requested_units=10,
        business_date=date(2026, 3, 10),
    )

    assert "BATCH_EXPIRED" not in result.issues