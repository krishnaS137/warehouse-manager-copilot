from contextlib import closing
from pathlib import Path
from typing import Any, Callable

from app.core.clock import RequestClock
from app.db.connection import connect_database
from app.services.stock_age import build_stock_age_insight


def create_stock_age_reader(
    database_path: str | Path,
) -> Callable[[str | None, str | None], dict[str, Any]]:
    """
    Create a read-only function suitable for the coordinator graph.

    Each call captures one request clock and opens its own connection.
    """

    def read_stock_age(
        sku_id: str | None,
        bin_id: str | None,
    ) -> dict[str, Any]:
        clock = RequestClock.capture()

        with closing(connect_database(database_path)) as connection:
            return build_stock_age_insight(
                connection,
                clock=clock,
                sku_id=sku_id,
                bin_id=bin_id,
            )

    return read_stock_age