import pytest

from app.domain.availability import calculate_stock_availability


def test_free_stock_excludes_all_commitments_for_new_work() -> None:
    result = calculate_stock_availability(
        physical_quantity=100,
        picked_committed=20,
        movement_committed=30,
    )

    assert result.free_quantity == 50


def test_existing_task_excludes_its_own_commitment() -> None:
    result = calculate_stock_availability(
        physical_quantity=100,
        picked_committed=20,
        movement_committed=30,
        own_movement_commitment=10,
    )

    assert result.free_quantity == 60


def test_picked_stock_is_protected_even_for_existing_task() -> None:
    result = calculate_stock_availability(
        physical_quantity=50,
        picked_committed=40,
        movement_committed=10,
        own_movement_commitment=10,
    )

    assert result.free_quantity == 10


def test_overcommitted_stock_is_rejected() -> None:
    with pytest.raises(ValueError, match="exceed physical stock"):
        calculate_stock_availability(
            physical_quantity=10,
            picked_committed=7,
            movement_committed=4,
        )


def test_own_commitment_cannot_exceed_total_movement_claims() -> None:
    with pytest.raises(ValueError, match="cannot exceed"):
        calculate_stock_availability(
            physical_quantity=100,
            picked_committed=0,
            movement_committed=5,
            own_movement_commitment=6,
        )


@pytest.mark.parametrize("invalid_quantity", [-1, 1.5, True])
def test_invalid_quantity_is_rejected(invalid_quantity) -> None:
    with pytest.raises(ValueError, match="nonnegative integer"):
        calculate_stock_availability(
            physical_quantity=invalid_quantity,
            picked_committed=0,
            movement_committed=0,
        )