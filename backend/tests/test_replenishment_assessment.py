from contextlib import closing
from datetime import datetime, timezone

import pytest

from app.core.clock import RequestClock
from app.db.connection import connect_database
from app.domain.replenishment_inputs import (
    ReplenishmentAssessmentInput,
)
from app.services.replenishment_assessment import (
    assess_replenishment_request,
)


def test_assessment_requires_read_transaction(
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

    clock = RequestClock.capture(
        datetime(2026, 3, 10, 6, tzinfo=timezone.utc)
    )

    with closing(
        connect_database(replenishment_environment)
    ) as connection:
        with pytest.raises(RuntimeError, match="read transaction"):
            assess_replenishment_request(
                connection,
                request=request,
                clock=clock,
            )