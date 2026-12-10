import re

from app.ai.intent import Intent


def _contains_exact_identifier(message: str, identifier: str) -> bool:
    """
    Check for an identifier as a distinct token in the manager message.

    Matching is case-sensitive because database IDs are case-sensitive.
    """
    pattern = (
        r"(?<![A-Za-z0-9_-])"
        + re.escape(identifier)
        + r"(?![A-Za-z0-9_-])"
    )

    return re.search(pattern, message) is not None


def intent_filters_are_explicit(
    *,
    message: str,
    intent: Intent,
) -> bool:
    """
    Ensure model-proposed SKU/bin IDs appear explicitly in the message.

    This does not verify that the IDs exist. The data access layer still
    needs to query current records.
    """
    for identifier in (intent.sku_id, intent.bin_id):
        if identifier is not None and not _contains_exact_identifier(
            message,
            identifier,
        ):
            return False

    return True