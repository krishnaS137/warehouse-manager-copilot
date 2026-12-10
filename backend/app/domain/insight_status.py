def insight_status(
    *,
    item_count: int,
    has_missing_data: bool,
) -> str:
    """
    Missing information takes precedence over an empty result.

    An empty dataset is not proof of a complete zero when required
    source coverage is unknown.
    """
    if item_count < 0:
        raise ValueError("Item count cannot be negative.")

    if has_missing_data:
        return "missing_data"

    if item_count == 0:
        return "empty"

    return "ok"