from datetime import date

from app.domain.stock_age import StockAgeFacts, assess_stock_age


def test_expiry_date_itself_is_not_expired() -> None:
    result = assess_stock_age(
        StockAgeFacts(
            received_on=date(2026, 3, 1),
            expires_on=date(2026, 3, 10),
            is_perishable=True,
            quality_state="PASS",
        ),
        business_date=date(2026, 3, 10),
    )

    assert result.age_days == 9
    assert result.days_until_expiry == 0
    assert not result.expired


def test_expiry_is_expired_on_next_day() -> None:
    result = assess_stock_age(
        StockAgeFacts(
            received_on=date(2026, 3, 1),
            expires_on=date(2026, 3, 10),
            is_perishable=True,
            quality_state="PASS",
        ),
        business_date=date(2026, 3, 11),
    )

    assert result.expired
    assert result.days_until_expiry == -1
    assert "EXPIRED" in result.flags


def test_unknown_dates_are_reported() -> None:
    result = assess_stock_age(
        StockAgeFacts(
            received_on=None,
            expires_on=None,
            is_perishable=True,
            quality_state="UNASSESSED",
        ),
        business_date=date(2026, 3, 10),
    )

    assert result.age_days is None
    assert result.days_until_expiry is None
    assert "RECEIPT_DATE_UNKNOWN" in result.flags
    assert "PERISHABLE_EXPIRY_UNKNOWN" in result.flags


def test_future_receipt_is_not_shown_as_negative_age() -> None:
    result = assess_stock_age(
        StockAgeFacts(
            received_on=date(2026, 3, 11),
            expires_on=None,
            is_perishable=False,
            quality_state="PASS",
        ),
        business_date=date(2026, 3, 10),
    )

    assert result.age_days is None
    assert "RECEIPT_DATE_IN_FUTURE" in result.flags