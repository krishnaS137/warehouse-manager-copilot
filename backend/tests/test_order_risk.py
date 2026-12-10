from datetime import datetime, timezone

import pytest

from app.domain.order_risk import (
    OrderPriority,
    RiskOrder,
    RiskOrderLine,
    RiskStock,
    assess_order_stock_risk,
)


def order(
    order_id: str,
    quantity: int,
    *,
    priority: OrderPriority = OrderPriority.NORMAL,
    deadline: datetime | None = None,
    picked: int = 0,
    ineligible_picked: int = 0,
) -> RiskOrder:
    return RiskOrder(
        order_id=order_id,
        priority=priority,
        deadline_utc=deadline,
        lines=(
            RiskOrderLine(
                line_no=1,
                sku_id="SKU-01",
                ordered_quantity=quantity,
                eligible_picked=picked,
                ineligible_picked=ineligible_picked,
            ),
        ),
    )


def test_earlier_deadline_receives_provisional_stock_first() -> None:
    stocks = {
        "SKU-01": RiskStock("SKU-01", 100, 0),
    }

    orders = [
        order(
            "ORDER-B",
            60,
            deadline=datetime(2026, 3, 2, tzinfo=timezone.utc),
        ),
        order(
            "ORDER-A",
            60,
            deadline=datetime(2026, 3, 1, tzinfo=timezone.utc),
        ),
    ]

    results = assess_order_stock_risk(stocks=stocks, orders=orders)

    assert results[0].order_id == "ORDER-A"
    assert results[0].lines[0].uncovered_quantity == 0
    assert results[1].lines[0].uncovered_quantity == 20


def test_already_picked_stock_is_protected_for_its_order() -> None:
    stocks = {
        "SKU-01": RiskStock("SKU-01", 100, 0),
    }

    orders = [
        order(
            "ORDER-A",
            60,
            deadline=datetime(2026, 3, 1, tzinfo=timezone.utc),
        ),
        order(
            "ORDER-B",
            60,
            deadline=datetime(2026, 3, 2, tzinfo=timezone.utc),
            picked=40,
        ),
    ]

    results = assess_order_stock_risk(stocks=stocks, orders=orders)

    assert results[0].lines[0].uncovered_quantity == 0
    assert results[1].lines[0].eligible_picked == 40
    assert results[1].lines[0].uncovered_quantity == 20


def test_ineligible_picked_stock_is_reported_as_risk() -> None:
    stocks = {
        "SKU-01": RiskStock("SKU-01", 20, 0),
    }

    orders = [
        order(
            "ORDER-A",
            30,
            ineligible_picked=10,
        )
    ]

    result = assess_order_stock_risk(
        stocks=stocks,
        orders=orders,
    )[0]

    assert result.lines[0].provisional_unpicked_coverage == 20
    assert result.lines[0].uncovered_quantity == 10


def test_priority_precedes_deadline() -> None:
    stocks = {
        "SKU-01": RiskStock("SKU-01", 10, 0),
    }

    orders = [
        order("NORMAL", 10, priority=OrderPriority.NORMAL),
        order("URGENT", 10, priority=OrderPriority.URGENT),
    ]

    results = assess_order_stock_risk(stocks=stocks, orders=orders)

    assert results[0].order_id == "URGENT"
    assert results[0].lines[0].uncovered_quantity == 0
    assert results[1].lines[0].uncovered_quantity == 10


def test_missing_stock_facts_are_not_treated_as_zero() -> None:
    with pytest.raises(ValueError, match="Missing stock facts"):
        assess_order_stock_risk(
            stocks={},
            orders=[order("ORDER-A", 10)],
        )