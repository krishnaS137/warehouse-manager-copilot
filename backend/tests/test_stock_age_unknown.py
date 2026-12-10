from datetime import date

from app.domain.stock_age import StockAgeFacts, assess_stock_age


def test_unknown_expiry_is_not_reported_as_not_expired() -> None:
    result = assess_stock_age(
        StockAgeFacts(
            received_on=date(2026, 3, 1),
            expires_on=None,
            is_perishable=True,
            quality_state="PASS",
        ),
        business_date=date(2026, 3, 10),
    )

    assert result.expired is None
    assert "PERISHABLE_EXPIRY_UNKNOWN" in result.flags


def test_expiry_date_remains_valid_through_that_day() -> None:
    result = assess_stock_age(
        StockAgeFacts(
            received_on=date(2026, 3, 1),
            expires_on=date(2026, 3, 10),
            is_perishable=True,
            quality_state="PASS",
        ),
        business_date=date(2026, 3, 10),
    )

    assert result.expired is False
    assert result.days_until_expiry == 0