import pytest

from app.services.action_registry import get_approval_handler
from app.services.order_priority import approve_priority_change
from app.utils.errors import ConflictError


def test_registered_action_returns_its_handler() -> None:
    assert get_approval_handler("ACT-22") is approve_priority_change


def test_unknown_action_is_refused() -> None:
    with pytest.raises(ConflictError, match="does not have"):
        get_approval_handler("ACT-UNKNOWN")