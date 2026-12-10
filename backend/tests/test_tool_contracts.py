import pytest
from pydantic import ValidationError

from app.tools.contracts import InsightToolRequest


def test_tool_request_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        InsightToolRequest.model_validate(
            {
                "capability": "INS-06",
                "arguments": {},
                "execute_sql": "DELETE FROM orders",
            }
        )