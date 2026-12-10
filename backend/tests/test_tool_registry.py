import pytest

from app.tools.registry import get_insight_tool
from app.utils.errors import InvalidInputError


def test_stock_age_tool_is_registered() -> None:
    definition = get_insight_tool("INS-06")

    assert definition.handler.__name__ == "stock_age_tool"


def test_unknown_tool_is_refused() -> None:
    with pytest.raises(InvalidInputError):
        get_insight_tool("INS-UNKNOWN")