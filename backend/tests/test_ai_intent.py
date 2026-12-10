import pytest

from app.ai.intent import InvalidIntentError, parse_intent


def test_valid_stock_age_intent_is_parsed() -> None:
    intent = parse_intent(
        '{"kind":"stock_age","sku_id":"SKU-01","bin_id":null}'
    )

    assert intent.kind == "stock_age"
    assert intent.sku_id == "SKU-01"
    assert intent.bin_id is None


def test_extra_model_fields_are_rejected() -> None:
    with pytest.raises(InvalidIntentError):
        parse_intent(
            '{"kind":"stock_age","sql":"DELETE FROM orders"}'
        )


def test_invalid_json_is_rejected() -> None:
    with pytest.raises(InvalidIntentError):
        parse_intent("not json")