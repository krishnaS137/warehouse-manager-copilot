from datetime import date

from app.domain.replenishment_aggregation import (
    assess_replenishment_lines,
)
from app.domain.replenishment_checks import ReplenishmentFacts
from app.domain.replenishment_inputs import (
    ReplenishmentAssessmentInput,
)


def test_combined_lines_are_checked_against_capacity() -> None:
    request = ReplenishmentAssessmentInput.model_validate(
        {
            "sku_id": "SKU-01",
            "destination_bin_id": "PICK-01",
            "staff_id": "STAFF-01",
            "due_at": "2026-03-10T10:00:00Z",
            "lines": [
                {
                    "source_bin_id": "RESERVE-01",
                    "batch_id": "BATCH-01",
                    "quantity": 20,
                },
                {
                    "source_bin_id": "RESERVE-02",
                    "batch_id": "BATCH-02",
                    "quantity": 20,
                },
            ],
        }
    )

    def facts(source, batch):
        return ReplenishmentFacts(
            sku_id="SKU-01",
            batch_id=batch,
            is_perishable=False,
            received_on=date(2026, 3, 1),
            expires_on=None,
            quality_state="PASS",
            source_bin_id=source,
            source_warehouse_id="WH-01",
            source_category="RESERVE",
            source_physical_units=50,
            source_picked_units=0,
            source_movement_committed_units=0,
            destination_bin_id="PICK-01",
            destination_warehouse_id="WH-01",
            destination_category="PICK",
            destination_assigned_sku_id="SKU-01",
            destination_capacity_units=40,
            destination_occupied_units=10,
            destination_incoming_committed_units=0,
            active_replenishment_task_id=None,
        )

    result = assess_replenishment_lines(
        request=request,
        facts=[
            facts("RESERVE-01", "BATCH-01"),
            facts("RESERVE-02", "BATCH-02"),
        ],
        business_date=date(2026, 3, 10),
    )

    assert result["total_requested"] == 40
    assert (
        "COMBINED_DESTINATION_CAPACITY_EXCEEDED"
        in result["global_issues"]
    )