from contextlib import closing

from app.db.connection import connect_database
from app.domain.replenishment_inputs import (
    ReplenishmentAssessmentInput,
)
from app.repositories.replenishment_lines import (
    read_replenishment_lines,
)


def test_line_repository_reads_selected_source(
    replenishment_environment,
) -> None:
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
                    "quantity": 10,
                }
            ],
        }
    )

    with closing(
        connect_database(replenishment_environment)
    ) as connection:
        facts = read_replenishment_lines(
            connection,
            request=request,
        )

    assert len(facts) == 1
    assert facts[0].source_physical_units == 50