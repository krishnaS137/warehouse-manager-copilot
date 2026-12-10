import json
from dataclasses import dataclass
from typing import Any, Literal


IntentKind = Literal["stock_age", "clarify", "unsupported"]


@dataclass(frozen=True)
class Intent:
    kind: IntentKind
    sku_id: str | None = None
    bin_id: str | None = None


class InvalidIntentError(ValueError):
    pass


def parse_intent(text: str) -> Intent:
    """
    Parse a model-proposed intent.

    The model output is untrusted. Unsupported fields and invalid
    shapes are rejected.
    """
    try:
        value: Any = json.loads(text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise InvalidIntentError("Intent must be valid JSON.") from exc

    if not isinstance(value, dict):
        raise InvalidIntentError("Intent must be an object.")

    allowed_fields = {"kind", "sku_id", "bin_id"}

    if set(value) - allowed_fields:
        raise InvalidIntentError("Intent has unsupported fields.")

    kind = value.get("kind")

    if not isinstance(kind, str):
        raise InvalidIntentError("Intent kind must be a string.")

    if kind not in {"stock_age", "clarify", "unsupported"}:
        raise InvalidIntentError("Unknown intent kind.")

    for field in ("sku_id", "bin_id"):
        field_value = value.get(field)

        if field_value is not None and (
            not isinstance(field_value, str)
            or not field_value.strip()
            or len(field_value) > 100
        ):
            raise InvalidIntentError(f"Invalid {field}.")

    if kind != "stock_age" and (
        value.get("sku_id") is not None
        or value.get("bin_id") is not None
    ):
        raise InvalidIntentError(
            "Filters are only supported for stock_age."
        )

    return Intent(
        kind=kind,
        sku_id=value.get("sku_id"),
        bin_id=value.get("bin_id"),
    )