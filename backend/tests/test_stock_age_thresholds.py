from datetime import date, timedelta

import pytest

from app.domain.stock_age import (
    StockAgeFacts,
    assess_stock_age,
)


TODAY = date(2026, 3, 11)


@pytest.mark.parametrize(
    ("age", "ageing"),
    [
        (60, False),
        (61, True),
        (75, True),
    ],
)
def test_ageing_is_more_than_60_days(age, ageing):
    result = assess_stock_age(
        StockAgeFacts(
            received_on=TODAY - timedelta(days=age),
            expires_on=None,
            is_perishable=False,
            quality_state="PASS",
        ),
        business_date=TODAY,
    )

    assert ("AGEING" in result.flags) is ageing


@pytest.mark.parametrize(
    ("days", "near", "expired"),
    [
        (-1, False, True),
        (0, True, False),
        (30, True, False),
        (31, False, False),
    ],
)
def test_near_expiry_and_expiry_boundaries(
    days,
    near,
    expired,
):
    result = assess_stock_age(
        StockAgeFacts(
            received_on=TODAY,
            expires_on=TODAY + timedelta(days=days),
            is_perishable=True,
            quality_state="PASS",
        ),
        business_date=TODAY,
    )

    assert ("NEAR_EXPIRY" in result.flags) is near
    assert ("EXPIRED" in result.flags) is expired


def test_age_and_near_expiry_are_independent():
    result = assess_stock_age(
        StockAgeFacts(
            received_on=TODAY - timedelta(days=75),
            expires_on=TODAY + timedelta(days=12),
            is_perishable=True,
            quality_state="PASS",
        ),
        business_date=TODAY,
    )

    assert {
        "AGEING",
        "NEAR_EXPIRY",
    }.issubset(result.flags)