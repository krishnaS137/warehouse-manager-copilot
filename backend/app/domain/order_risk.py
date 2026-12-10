from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Mapping, Sequence


class OrderPriority(str, Enum):
    URGENT = "URGENT"
    HIGH = "HIGH"
    NORMAL = "NORMAL"
    LOW = "LOW"


PRIORITY_RANK = {
    OrderPriority.URGENT: 0,
    OrderPriority.HIGH: 1,
    OrderPriority.NORMAL: 2,
    OrderPriority.LOW: 3,
}


@dataclass(frozen=True)
class RiskStock:
    """
    Warehouse-level stock for one SKU.

    eligible_quantity must exclude expired, failed-QC and otherwise
    ineligible stock.

    outgoing_committed is eligible stock already committed to leave
    the managed warehouse. Internal movements are not subtracted here.
    """

    sku_id: str
    eligible_quantity: int
    outgoing_committed: int


@dataclass(frozen=True)
class RiskOrderLine:
    line_no: int
    sku_id: str
    ordered_quantity: int

    # Picked stock that is still eligible and present in eligible stock.
    eligible_picked: int = 0

    # Picked stock that has become ineligible, for example after expiry.
    # It remains committed, but it cannot be counted as safe coverage.
    ineligible_picked: int = 0


@dataclass(frozen=True)
class RiskOrder:
    order_id: str
    priority: OrderPriority
    deadline_utc: datetime | None
    lines: tuple[RiskOrderLine, ...]


@dataclass(frozen=True)
class RiskLineResult:
    line_no: int
    sku_id: str
    ordered_quantity: int
    eligible_picked: int
    ineligible_picked: int
    provisional_unpicked_coverage: int
    uncovered_quantity: int


@dataclass(frozen=True)
class RiskOrderResult:
    order_id: str
    priority: OrderPriority
    deadline_utc: datetime | None
    lines: tuple[RiskLineResult, ...]

    @property
    def has_stock_risk(self) -> bool:
        return any(
            line.uncovered_quantity > 0
            for line in self.lines
        )


def _require_quantity(name: str, value: int) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 0
    ):
        raise ValueError(f"{name} must be a nonnegative integer.")


def _order_sort_key(order: RiskOrder):
    # Unknown deadlines are sorted after known deadlines.
    missing_deadline = order.deadline_utc is None

    deadline = (
        order.deadline_utc.astimezone(timezone.utc)
        if order.deadline_utc is not None
        else datetime.max.replace(tzinfo=timezone.utc)
    )

    return (
        PRIORITY_RANK[order.priority],
        missing_deadline,
        deadline,
        order.order_id,
    )


def assess_order_stock_risk(
    *,
    stocks: Mapping[str, RiskStock],
    orders: Sequence[RiskOrder],
) -> list[RiskOrderResult]:
    """
    Produce a deterministic, read-only stock-coverage assessment.

    This does not reserve stock, create pick tasks or guarantee that
    a future pick can succeed.
    """
    order_ids: set[str] = set()
    picked_by_sku: dict[str, int] = {}

    for sku_id, stock in stocks.items():
        if sku_id != stock.sku_id:
            raise ValueError("Stock mapping key must match SKU ID.")

        _require_quantity(
            "eligible_quantity",
            stock.eligible_quantity,
        )
        _require_quantity(
            "outgoing_committed",
            stock.outgoing_committed,
        )

        if stock.outgoing_committed > stock.eligible_quantity:
            raise ValueError(
                "Outgoing commitments exceed eligible stock."
            )

    for order in orders:
        if not order.order_id.strip():
            raise ValueError("Order ID cannot be empty.")

        if order.order_id in order_ids:
            raise ValueError("Duplicate order ID.")

        order_ids.add(order.order_id)

        if order.priority not in PRIORITY_RANK:
            raise ValueError("Unknown order priority.")

        if order.deadline_utc is not None:
            if (
                order.deadline_utc.tzinfo is None
                or order.deadline_utc.utcoffset() is None
            ):
                raise ValueError(
                    "Order deadline must be timezone-aware."
                )

        if not order.lines:
            raise ValueError("An order must have at least one line.")

        line_numbers: set[int] = set()

        for line in order.lines:
            _require_quantity("line_no", line.line_no)

            if line.line_no == 0:
                raise ValueError("Line number must be positive.")

            if line.line_no in line_numbers:
                raise ValueError("Duplicate line number in order.")

            line_numbers.add(line.line_no)

            _require_quantity(
                "ordered_quantity",
                line.ordered_quantity,
            )
            _require_quantity(
                "eligible_picked",
                line.eligible_picked,
            )
            _require_quantity(
                "ineligible_picked",
                line.ineligible_picked,
            )

            if line.ordered_quantity == 0:
                raise ValueError("Ordered quantity must be positive.")

            if (
                line.eligible_picked + line.ineligible_picked
                > line.ordered_quantity
            ):
                raise ValueError(
                    "Picked quantity exceeds order quantity."
                )

            if line.sku_id not in stocks:
                raise ValueError(
                    f"Missing stock facts for SKU {line.sku_id}."
                )

            picked_by_sku[line.sku_id] = (
                picked_by_sku.get(line.sku_id, 0)
                + line.eligible_picked
            )

    # Protect eligible picked commitments before allocating the
    # remaining pool by priority and deadline.
    remaining_by_sku: dict[str, int] = {}

    for sku_id, stock in stocks.items():
        protected_picks = picked_by_sku.get(sku_id, 0)

        remaining = (
            stock.eligible_quantity
            - stock.outgoing_committed
            - protected_picks
        )

        if remaining < 0:
            raise ValueError(
                f"Commitments exceed eligible stock for {sku_id}."
            )

        remaining_by_sku[sku_id] = remaining

    results: list[RiskOrderResult] = []

    for order in sorted(orders, key=_order_sort_key):
        line_results: list[RiskLineResult] = []

        for line in sorted(order.lines, key=lambda item: item.line_no):
            unpicked_demand = (
                line.ordered_quantity
                - line.eligible_picked
                - line.ineligible_picked
            )

            provisional = min(
                unpicked_demand,
                remaining_by_sku[line.sku_id],
            )

            remaining_by_sku[line.sku_id] -= provisional

            # Ineligible picked units remain a risk. They cannot be
            # silently replaced or treated as safe coverage.
            uncovered = (
                line.ineligible_picked
                + unpicked_demand
                - provisional
            )

            line_results.append(
                RiskLineResult(
                    line_no=line.line_no,
                    sku_id=line.sku_id,
                    ordered_quantity=line.ordered_quantity,
                    eligible_picked=line.eligible_picked,
                    ineligible_picked=line.ineligible_picked,
                    provisional_unpicked_coverage=provisional,
                    uncovered_quantity=uncovered,
                )
            )

        results.append(
            RiskOrderResult(
                order_id=order.order_id,
                priority=order.priority,
                deadline_utc=order.deadline_utc,
                lines=tuple(line_results),
            )
        )

    return results