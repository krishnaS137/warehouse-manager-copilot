import hashlib
import json
from typing import Any


def canonical_preview_json(payload: dict[str, Any]) -> str:
    """
    Serialize a preview payload deterministically.

    The payload must be a JSON-compatible object with string keys.
    NaN and infinity are rejected.
    """
    if not isinstance(payload, dict):
        raise ValueError("Preview payload must be an object.")

    try:
        return json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Preview payload must contain valid JSON values."
        ) from exc


def preview_fingerprint(payload: dict[str, Any]) -> str:
    """
    Return a SHA-256 fingerprint of the exact preview payload.

    Use this as a version/content check, not as authentication.
    """
    canonical = canonical_preview_json(payload)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()