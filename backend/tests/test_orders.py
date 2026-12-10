import pytest

from app.domain.orders import (
    OrderLineProgress,
    calculate_order_pick_progress,
)


def test_partial_pick_reports_remaining_quantity() -> None:
    result = calculate_order_pick_progress(
        [
            OrderLineProgress(
                line_no=1,
                sku_id="SKU-01",
                ordered_quantity=100,
                picked_quantity=60,
            )
        ]
    )

    assert not result.fully_picked
    assert result.total_ordered == 100
    assert result.total_picked == 60
    assert result.lines[0].remaining_quantity == 40


def test_order_is_fully_picked_only_when_all_lines_are_complete() -> None:
    result = calculate_order_pick_progress(
        [
            OrderLineProgress(1, "SKU-01", 10, 10),
            OrderLineProgress(2, "SKU-02", 5, 5),
        ]
    )

    assert result.fully_picked
    assert result.total_ordered == 15
    assert result.total_picked == 15


def test_one_incomplete_line_keeps_order_incomplete() -> None:
    result = calculate_order_pick_progress(
        [
            OrderLineProgress(1, "SKU-01", 10, 10),
            OrderLineProgress(2, "SKU-02", 5, 4),
        ]
    )

    assert not result.fully_picked
    assert result.lines[1].remaining_quantity == 1


def test_result_lines_are_sorted_by_line_number() -> None:
    result = calculate_order_pick_progress(
        [
            OrderLineProgress(2, "SKU-02", 5, 0),
            OrderLineProgress(1, "SKU-01", 10, 0),
        ]
    )

    assert [line.line_no for line in result.lines] == [1, 2]


def test_overpicked_line_is_rejected() -> None:
    with pytest.raises(ValueError, match="cannot exceed"):
        calculate_order_pick_progress(
            [OrderLineProgress(1, "SKU-01", 10, 11)]
        )


def test_duplicate_line_number_is_rejected() -> None:
    with pytest.raises(ValueError, match="Duplicate"):
        calculate_order_pick_progress(
            [
                OrderLineProgress(1, "SKU-01", 10, 2),
                OrderLineProgress(1, "SKU-02", 5, 1),
            ]
        )


def test_order_without_lines_is_rejected() -> None:
    with pytest.raises(ValueError, match="at least one line"):
        calculate_order_pick_progress([])