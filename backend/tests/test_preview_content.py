import pytest

from app.domain.preview_content import (
    canonical_preview_json,
    preview_fingerprint,
)


def test_key_order_does_not_change_fingerprint() -> None:
    first = {"task": "PICK", "quantity": 10}
    second = {"quantity": 10, "task": "PICK"}

    assert preview_fingerprint(first) == preview_fingerprint(second)


def test_changed_quantity_changes_fingerprint() -> None:
    first = {"task": "PICK", "quantity": 10}
    second = {"task": "PICK", "quantity": 11}

    assert preview_fingerprint(first) != preview_fingerprint(second)


def test_invalid_json_value_is_rejected() -> None:
    with pytest.raises(ValueError, match="valid JSON"):
        canonical_preview_json({"quantity": float("nan")})