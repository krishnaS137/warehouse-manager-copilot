import pytest

from app.domain.transfer_scope import (
    TransferLocation,
    validate_transfer_scope,
)


def test_wh01_bin_to_bin_is_within_scope() -> None:
    validate_transfer_scope(
        source=TransferLocation("WH-01", "BIN-A"),
        destination=TransferLocation("WH-01", "BIN-B"),
        is_perishable=True,
    )


def test_nonperishable_wh02_inbound_is_within_scope() -> None:
    validate_transfer_scope(
        source=TransferLocation("WH-02"),
        destination=TransferLocation("WH-01", "BIN-A"),
        is_perishable=False,
    )


def test_perishable_wh02_inbound_is_blocked() -> None:
    with pytest.raises(ValueError, match="Perishable transfers"):
        validate_transfer_scope(
            source=TransferLocation("WH-02"),
            destination=TransferLocation("WH-01", "BIN-A"),
            is_perishable=True,
        )


def test_wh02_cannot_be_managed_as_bins() -> None:
    with pytest.raises(ValueError, match="aggregate-only"):
        validate_transfer_scope(
            source=TransferLocation("WH-02", "BIN-X"),
            destination=TransferLocation("WH-01", "BIN-A"),
            is_perishable=False,
        )