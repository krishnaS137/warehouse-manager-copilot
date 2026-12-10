from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable

from app.domain.action_codes import ActionCode
from app.services.order_priority import approve_priority_change
from app.utils.errors import ConflictError


ApprovalHandler = Callable[..., dict[str, Any]]


# The registry is application-owned. A model or API request cannot
# dynamically register Python functions here.
_HANDLERS = MappingProxyType(
    {
        ActionCode.CHANGE_ORDER_PRIORITY.value: (
            approve_priority_change
        ),
    }
)


def get_approval_handler(action_code: str) -> ApprovalHandler:
    """
    Return an explicitly registered protected handler.

    Unknown or not-yet-implemented actions are refused.
    """
    handler = _HANDLERS.get(action_code)

    if handler is None:
        raise ConflictError(
            "This action does not have an approval handler yet."
        )

    return handler