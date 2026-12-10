from app.domain.capacity import assess_capacity


def test_capacity_subtracts_stock_and_incoming_commitments() -> None:
    result = assess_capacity(
        capacity_units=100,
        occupied_units=40,
        incoming_committed_units=25,
    )

    assert result.remaining_units == 35


def test_unknown_capacity_is_not_invented() -> None:
    result = assess_capacity(
        capacity_units=None,
        occupied_units=40,
        incoming_committed_units=10,
    )

    assert result.remaining_units is None


def test_overcommitted_capacity_remains_visible() -> None:
    result = assess_capacity(
        capacity_units=50,
        occupied_units=40,
        incoming_committed_units=20,
    )

    assert result.remaining_units == -10