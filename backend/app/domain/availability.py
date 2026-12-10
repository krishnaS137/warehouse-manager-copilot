from dataclasses import dataclass


@dataclass(frozen=True)
class StockAvailability:
    physical_quantity: int
    picked_committed: int
    movement_committed: int
    own_movement_commitment: int
    free_quantity: int


def _require_nonnegative_integer(name: str, value: int) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 0
    ):
        raise ValueError(f"{name} must be a nonnegative integer.")


def calculate_stock_availability(
    *,
    physical_quantity: int,
    picked_committed: int,
    movement_committed: int,
    own_movement_commitment: int = 0,
) -> StockAvailability:
    """
    Calculate free physical stock for one batch in one bin.

    movement_committed includes all active movement commitments,
    including the current movement's own commitment, if any.

    When validating completion of that movement, pass its own commitment
    separately so it is not counted against itself.

    This calculation does not assess QC, expiry, location or capacity.
    """
    values = {
        "physical_quantity": physical_quantity,
        "picked_committed": picked_committed,
        "movement_committed": movement_committed,
        "own_movement_commitment": own_movement_commitment,
    }

    for name, value in values.items():
        _require_nonnegative_integer(name, value)

    if own_movement_commitment > movement_committed:
        raise ValueError(
            "Own movement commitment cannot exceed all movement commitments."
        )

    # Even when excluding the current task from its own availability
    # check, the overall stored claims must not exceed physical stock.
    if picked_committed + movement_committed > physical_quantity:
        raise ValueError(
            "Stored commitments exceed physical stock."
        )

    other_movement_commitments = (
        movement_committed - own_movement_commitment
    )

    free_quantity = (
        physical_quantity
        - picked_committed
        - other_movement_commitments
    )

    return StockAvailability(
        physical_quantity=physical_quantity,
        picked_committed=picked_committed,
        movement_committed=movement_committed,
        own_movement_commitment=own_movement_commitment,
        free_quantity=free_quantity,
    )