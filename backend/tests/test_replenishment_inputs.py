import pytest
from pydantic import ValidationError

from app.domain.replenishment_inputs import (
    ReplenishmentAssessmentInput,
)


def base_request():
    return {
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


def test_duplicate_source_batch_lines_are_rejected() -> None:
    data = base_request()
    data["lines"].append(dict(data["lines"][0]))

    with pytest.raises(ValidationError):
        ReplenishmentAssessmentInput.model_validate(data)


def test_boolean_quantity_is_rejected() -> None:
    data = base_request()
    data["lines"][0]["quantity"] = True

    with pytest.raises(ValidationError):
        ReplenishmentAssessmentInput.model_validate(data)