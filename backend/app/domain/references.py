from dataclasses import dataclass


@dataclass(frozen=True)
class DisplayedItem:
    entity_type: str
    entity_id: str


@dataclass(frozen=True)
class DisplayedList:
    result_id: str
    items: tuple[DisplayedItem, ...]


class ReferenceResolutionError(ValueError):
    pass


def resolve_displayed_position(
    displayed_list: DisplayedList,
    position: int,
) -> DisplayedItem:
    """
    Resolve a one-based position from the exact stored display order.

    This identifies a record. The caller must still re-read current
    business data before acting on it.
    """
    if (
        isinstance(position, bool)
        or not isinstance(position, int)
        or position < 1
    ):
        raise ReferenceResolutionError(
            "Position must be a positive integer."
        )

    if position > len(displayed_list.items):
        raise ReferenceResolutionError(
            "The requested position is not in the displayed list."
        )

    return displayed_list.items[position - 1]