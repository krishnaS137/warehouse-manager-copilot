import pytest

from app.domain.references import (
    DisplayedItem,
    DisplayedList,
    ReferenceResolutionError,
    resolve_displayed_position,
)


def test_first_refers_to_first_displayed_item() -> None:
    result = DisplayedList(
        result_id="RESULT-01",
        items=(
            DisplayedItem("order", "ORDER-B"),
            DisplayedItem("order", "ORDER-A"),
        ),
    )

    resolved = resolve_displayed_position(result, 1)

    assert resolved.entity_id == "ORDER-B"


def test_out_of_range_position_is_rejected() -> None:
    result = DisplayedList(
        result_id="RESULT-01",
        items=(DisplayedItem("order", "ORDER-A"),),
    )

    with pytest.raises(ReferenceResolutionError):
        resolve_displayed_position(result, 2)


def test_boolean_is_not_a_valid_position() -> None:
    result = DisplayedList(
        result_id="RESULT-01",
        items=(DisplayedItem("order", "ORDER-A"),),
    )

    with pytest.raises(ReferenceResolutionError):
        resolve_displayed_position(result, True)