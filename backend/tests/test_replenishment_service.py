from contextlib import closing
from datetime import date

from app.db.connection import connect_database
from app.services.replenishment_checks import (
    inspect_replenishment_line,
)


def test_service_reads_and_checks_current_facts(
    replenishment_environment,
) -> None:
    database_path = replenishment_environment

    with closing(connect_database(database_path)) as connection:
        result = inspect_replenishment_line(
            connection,
            source_bin_id="RESERVE-01",
            batch_id="BATCH-01",
            destination_bin_id="PICK-01",
            requested_units=20,
            business_date=date(2026, 3, 10),
        )

    assert result["source_free_units"] == 50
    assert result["destination_remaining_units"] == 30
    assert result["issues"] == ()


def test_service_reports_insufficient_capacity(
    replenishment_environment,
) -> None:
    database_path = replenishment_environment

    with closing(connect_database(database_path)) as connection:
        result = inspect_replenishment_line(
            connection,
            source_bin_id="RESERVE-01",
            batch_id="BATCH-01",
            destination_bin_id="PICK-01",
            requested_units=31,
            business_date=date(2026, 3, 10),
        )

    assert "INSUFFICIENT_DESTINATION_CAPACITY" in result["issues"]