from dataclasses import dataclass
from datetime import date
from typing import Literal, Sequence


QualityState = Literal["UNASSESSED", "PASS", "FAIL"]


@dataclass(frozen=True)
class Batch:
    """
    Facts needed to assess and order a batch.

    Quantity and bin information are intentionally not included yet.
    """

    batch_id: str
    sku_id: str
    is_perishable: bool
    received_on: date | None
    expires_on: date | None
    quality_state: QualityState


@dataclass(frozen=True)
class BatchEligibility:
    eligible: bool
    reasons: tuple[str, ...]


class BatchRotationError(ValueError):
    """Automatic batch ordering cannot be determined safely."""


def assess_batch(
    batch: Batch,
    business_date: date,
) -> BatchEligibility:
    """
    Assess whether a batch may be used in a normal stock operation.

    Other checks—such as location, quantity, commitments and capacity—
    are the responsibility of the calling service.
    """
    if batch.quality_state not in {"UNASSESSED", "PASS", "FAIL"}:
        raise ValueError("Unknown quality state.")

    reasons: list[str] = []

    if batch.quality_state == "FAIL":
        reasons.append("QC_FAILED")

    if batch.is_perishable and batch.expires_on is None:
        reasons.append("PERISHABLE_EXPIRY_UNKNOWN")

    if not batch.is_perishable and batch.expires_on is not None:
        reasons.append("NONPERISHABLE_EXPIRY_CONFLICT")

    elif (
        batch.is_perishable
        and batch.expires_on is not None
        and batch.expires_on < business_date
    ):
        reasons.append("EXPIRED")

    return BatchEligibility(
        eligible=not reasons,
        reasons=tuple(reasons),
    )


def order_eligible_batches(
    batches: Sequence[Batch],
    business_date: date,
) -> list[Batch]:
    """
    Return eligible batches for one SKU in deterministic rotation order.

    Perishables: earliest expiry, then known receipt date, then batch ID.
    Nonperishables: oldest receipt date, then batch ID.

    An explicit manager-selected batch is handled by a future action
    service; this function only produces an automatic suggestion.
    """
    if not batches:
        return []

    sku_ids = {batch.sku_id for batch in batches}
    perishable_values = {batch.is_perishable for batch in batches}

    if len(sku_ids) != 1 or len(perishable_values) != 1:
        raise BatchRotationError(
            "Batch rotation requires one SKU with consistent attributes."
        )

    batch_ids = [batch.batch_id for batch in batches]

    if len(batch_ids) != len(set(batch_ids)):
        raise BatchRotationError("Duplicate batch IDs are not allowed.")

    eligible = [
        batch
        for batch in batches
        if assess_batch(batch, business_date).eligible
    ]

    if not eligible:
        return []

    is_perishable = eligible[0].is_perishable

    if is_perishable:
        # Unknown expiry batches were excluded by assess_batch().
        # If a receipt date is unknown, place it after known receipt
        # dates only when expiry dates are tied.
        return sorted(
            eligible,
            key=lambda batch: (
                batch.expires_on,
                batch.received_on is None,
                batch.received_on or date.max,
                batch.batch_id,
            ),
        )

    if any(batch.received_on is None for batch in eligible):
        raise BatchRotationError(
            "A nonperishable batch has an unknown receipt date; "
            "automatic rotation cannot be determined."
        )

    return sorted(
        eligible,
        key=lambda batch: (
            batch.received_on,
            batch.batch_id,
        ),
    )