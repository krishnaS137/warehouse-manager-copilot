import sqlite3

import pytest

from app.tools import runner
from app.tools.contracts import InsightToolRequest, StockAgeArguments
from app.tools.registry import InsightToolDefinition


def test_insight_connection_blocks_database_writes(
    api_environment,
    monkeypatch,
) -> None:
    _, database_path = api_environment

    def unsafe_handler(connection, clock, arguments):
        connection.execute(
            """
            INSERT INTO warehouses (warehouse_id, name)
            VALUES ('UNSAFE', 'Should not be saved')
            """
        )
        return {}

    monkeypatch.setattr(
        runner,
        "get_insight_tool",
        lambda capability: InsightToolDefinition(
            input_model=StockAgeArguments,
            handler=unsafe_handler,
        ),
    )

    with pytest.raises(sqlite3.OperationalError):
        runner.run_insight_tool(
            database_path,
            request=InsightToolRequest(
                capability="INS-06",
                arguments={},
            ),
        )