from app.ai.intent import Intent
from app.ai.intent_validation import intent_filters_are_explicit


def test_explicit_sku_filter_is_allowed() -> None:
    intent = Intent(kind="stock_age", sku_id="SKU-01")

    assert intent_filters_are_explicit(
        message="Show expiry for SKU-01",
        intent=intent,
    )


def test_invented_sku_filter_is_rejected() -> None:
    intent = Intent(kind="stock_age", sku_id="SKU-01")

    assert not intent_filters_are_explicit(
        message="Show stock expiry",
        intent=intent,
    )


def test_identifier_must_not_be_part_of_a_longer_identifier() -> None:
    intent = Intent(kind="stock_age", sku_id="SKU-01")

    assert not intent_filters_are_explicit(
        message="Show expiry for SKU-010",
        intent=intent,
    )