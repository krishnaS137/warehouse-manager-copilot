from pathlib import Path
from typing import Any, Callable

from app.tools.contracts import InsightToolRequest
from app.tools.runner import run_insight_tool


def create_stock_age_reader(
    database_path: str | Path,
) -> Callable[[str | None, str | None], dict[str, Any]]:
    """
    Create the stock-age reader used by the current coordinator.

    The shared tool runner supplies the clock and read-only connection.
    """

    def read_stock_age(
        sku_id: str | None,
        bin_id: str | None,
    ) -> dict[str, Any]:
        return run_insight_tool(
            database_path,
            request=InsightToolRequest(
                capability="INS-06",
                arguments={
                    "sku_id": sku_id,
                    "bin_id": bin_id,
                },
            ),
        )

    return read_stock_age