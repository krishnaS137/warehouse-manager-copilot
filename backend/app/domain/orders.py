from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class OrderLineProgress:
    line_no: int
    sku_id: str
    ordered_quantity: int
    picked_quantity: int

    @property
    def remaining_quantity(self) -> int:
        return self.ordered_quantity - self.picked_quantity


@dataclass(frozen=True)
class OrderPickProgress:
    lines: tuple[OrderLineProgress, ...]
    fully_picked: bool
    total_ordered: int
    total_picked: int


def _is_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def calculate_order_pick_progress(
    lines: Sequence[OrderLineProgress],
) -> OrderPickProgress:
    """
    Calculate partial-pick progress for an order.

    This function does not itself change an order's status or approve
    packing or handover.
    """
    if not lines:
        raise ValueError("An order must contain at least one line.")

    seen_line_numbers: set[int] = set()

    for line in lines:
        if not _is_integer(line.line_no) or line.line_no <= 0:
            raise ValueError("Line numbers must be positive integers.")

        if line.line_no in seen_line_numbers:
            raise ValueError("Duplicate order line number.")

        seen_line_numbers.add(line.line_no)

        if not isinstance(line.sku_id, str) or not line.sku_id.strip():
            raise ValueError("Each order line must have a SKU.")

        if (
            not _is_integer(line.ordered_quantity)
            or line.ordered_quantity <= 0
        ):
            raise ValueError(
                "Ordered quantity must be a positive integer."
            )

        if (
            not _is_integer(line.picked_quantity)
            or line.picked_quantity < 0
        ):
            raise ValueError(
                "Picked quantity must be a nonnegative integer."
            )

        if line.picked_quantity > line.ordered_quantity:
            raise ValueError(
                "Picked quantity cannot exceed ordered quantity."
            )

    ordered_lines = tuple(
        sorted(lines, key=lambda line: line.line_no)
    )

    return OrderPickProgress(
        lines=ordered_lines,
        fully_picked=all(
            line.picked_quantity == line.ordered_quantity
            for line in ordered_lines
        ),
        total_ordered=sum(
            line.ordered_quantity for line in ordered_lines
        ),
        total_picked=sum(
            line.picked_quantity for line in ordered_lines
        ),
    )