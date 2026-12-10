import pytest

from app.domain.preview_content import preview_fingerprint
from app.domain.preview_integrity import (
    PreviewIntegrityError,
    verify_preview_integrity,
)


def test_matching_preview_content_passes_integrity_check() -> None:
    payload = {"order_id": "ORDER-01", "quantity": 10}

    verify_preview_integrity(
        payload=payload,
        expected_hash=preview_fingerprint(payload),
    )


def test_changed_preview_content_fails_integrity_check() -> None:
    original = {"order_id": "ORDER-01", "quantity": 10}
    changed = {"order_id": "ORDER-01", "quantity": 11}

    with pytest.raises(PreviewIntegrityError):
        verify_preview_integrity(
            payload=changed,
            expected_hash=preview_fingerprint(original),
        )