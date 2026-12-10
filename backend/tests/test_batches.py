from datetime import date

import pytest

from app.domain.batches import (
    Batch,
    BatchRotationError,
    assess_batch,
    order_eligible_batches,
)


TODAY = date(2026, 3, 10)


def make_batch(
    batch_id: str,
    *,
    sku_id: str = "SKU-01",
    perishable: bool = True,
    received_on: date | None = date(2026, 3, 1),
    expires_on: date | None = date(2026, 3, 20),
    quality_state: str = "PASS",
) -> Batch:
    return Batch(
        batch_id=batch_id,
        sku_id=sku_id,
        is_perishable=perishable,
        received_on=received_on,
        expires_on=expires_on,
        quality_state=quality_state,
    )


def test_expiry_date_is_valid_through_that_business_date() -> None:
    batch = make_batch(
        "BATCH-01",
        expires_on=TODAY,
    )

    result = assess_batch(batch, TODAY)

    assert result.eligible
    assert result.reasons == ()


def test_batch_expires_the_next_business_day() -> None:
    batch = make_batch(
        "BATCH-01",
        expires_on=date(2026, 3, 9),
    )

    result = assess_batch(batch, TODAY)

    assert not result.eligible
    assert "EXPIRED" in result.reasons


def test_perishable_with_unknown_expiry_is_blocked() -> None:
    batch = make_batch(
        "BATCH-01",
        expires_on=None,
    )

    result = assess_batch(batch, TODAY)

    assert not result.eligible
    assert "PERISHABLE_EXPIRY_UNKNOWN" in result.reasons


def test_qc_failed_batch_is_blocked() -> None:
    batch = make_batch(
        "BATCH-01",
        quality_state="FAIL",
    )

    result = assess_batch(batch, TODAY)

    assert not result.eligible
    assert "QC_FAILED" in result.reasons


def test_multiple_blocking_reasons_are_reported() -> None:
    batch = make_batch(
        "BATCH-01",
        expires_on=None,
        quality_state="FAIL",
    )

    result = assess_batch(batch, TODAY)

    assert result.reasons == (
        "QC_FAILED",
        "PERISHABLE_EXPIRY_UNKNOWN",
    )


def test_unassessed_batch_is_not_automatically_blocked() -> None:
    batch = make_batch(
        "BATCH-01",
        quality_state="UNASSESSED",
    )

    assert assess_batch(batch, TODAY).eligible


def test_perishables_are_ordered_by_earliest_expiry() -> None:
    batches = [
        make_batch(
            "BATCH-LATE",
            expires_on=date(2026, 3, 25),
        ),
        make_batch(
            "BATCH-EARLY",
            expires_on=date(2026, 3, 12),
        ),
        make_batch(
            "BATCH-EXPIRED",
            expires_on=date(2026, 3, 1),
        ),
    ]

    ordered = order_eligible_batches(batches, TODAY)

    assert [batch.batch_id for batch in ordered] == [
        "BATCH-EARLY",
        "BATCH-LATE",
    ]


def test_perishable_ties_use_receipt_then_batch_id() -> None:
    batches = [
        make_batch(
            "BATCH-B",
            received_on=date(2026, 3, 2),
        ),
        make_batch(
            "BATCH-A",
            received_on=date(2026, 3, 2),
        ),
        make_batch(
            "BATCH-EARLIER",
            received_on=date(2026, 3, 1),
        ),
    ]

    ordered = order_eligible_batches(batches, TODAY)

    assert [batch.batch_id for batch in ordered] == [
        "BATCH-EARLIER",
        "BATCH-A",
        "BATCH-B",
    ]


def test_nonperishables_are_ordered_by_oldest_receipt() -> None:
    batches = [
        make_batch(
            "BATCH-NEW",
            perishable=False,
            received_on=date(2026, 3, 5),
            expires_on=None,
        ),
        make_batch(
            "BATCH-OLD",
            perishable=False,
            received_on=date(2026, 2, 1),
            expires_on=None,
        ),
    ]

    ordered = order_eligible_batches(batches, TODAY)

    assert [batch.batch_id for batch in ordered] == [
        "BATCH-OLD",
        "BATCH-NEW",
    ]


def test_unknown_nonperishable_receipt_blocks_auto_rotation() -> None:
    batches = [
        make_batch(
            "BATCH-01",
            perishable=False,
            received_on=None,
            expires_on=None,
        )
    ]

    with pytest.raises(
        BatchRotationError,
        match="unknown receipt date",
    ):
        order_eligible_batches(batches, TODAY)


def test_mixed_skus_are_rejected() -> None:
    batches = [
        make_batch("BATCH-01", sku_id="SKU-01"),
        make_batch("BATCH-02", sku_id="SKU-02"),
    ]

    with pytest.raises(BatchRotationError, match="one SKU"):
        order_eligible_batches(batches, TODAY)


def test_duplicate_batch_ids_are_rejected() -> None:
    batches = [
        make_batch("BATCH-01"),
        make_batch("BATCH-01"),
    ]

    with pytest.raises(BatchRotationError, match="Duplicate"):
        order_eligible_batches(batches, TODAY)


def test_no_eligible_batches_returns_empty_list() -> None:
    batches = [
        make_batch("BATCH-01", quality_state="FAIL"),
    ]

    assert order_eligible_batches(batches, TODAY) == []