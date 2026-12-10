import hmac
from typing import Any

from app.domain.preview_content import preview_fingerprint


class PreviewIntegrityError(ValueError):
    """Stored preview content does not match its fingerprint."""


def verify_preview_integrity(
    *,
    payload: dict[str, Any],
    expected_hash: str,
) -> None:
    """
    Verify that a stored preview payload matches its saved fingerprint.

    This does not verify manager approval or current business data.
    """
    actual_hash = preview_fingerprint(payload)

    if not hmac.compare_digest(actual_hash, expected_hash):
        raise PreviewIntegrityError(
            "Stored preview content does not match its fingerprint."
        )