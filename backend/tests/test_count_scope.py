from contextlib import closing
from datetime import date, datetime, timezone

import pytest

from app.core.clock import RequestClock
from app.db.connection import connect_database, write_transaction
from app.services.cycle_counts import build_count_discrepancy_insight
from app.utils.errors import InvalidInputError
from app.utils.errors import RecordNotFoundError

def test_count_insight_uses_requested_sku_and_bin(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    clock = RequestClock.capture(
        datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
    )

    with closing(connect_database(database_path)) as connection:
        result = build_count_discrepancy_insight(
            connection,
            clock=clock,
            sku_id="SKU-01",
            bin_id="BIN-01",
        )

    assert result["scope"]["sku_id"] == "SKU-01"
    assert result["scope"]["bin_id"] == "BIN-01"
    assert result["items"][0]["count_id"] == "COUNT-01"


def test_nonmatching_sku_does_not_return_warehouse_counts(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    clock = RequestClock.capture(
        datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
    )

    with closing(connect_database(database_path)) as connection:
        result = build_count_discrepancy_insight(
            connection,
            clock=clock,
            sku_id="ANOTHER-SKU",
        )

    assert result["items"] == []


def test_default_period_is_fourteen_business_dates(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    clock = RequestClock.capture(
        datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
    )

    with closing(connect_database(database_path)) as connection:
        result = build_count_discrepancy_insight(
            connection,
            clock=clock,
        )

    assert result["period"] == {
        "start_date": "2026-02-26",
        "end_date": "2026-03-11",
    }


def test_requested_period_excludes_other_dates(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    clock = RequestClock.capture(
        datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
    )

    with closing(connect_database(database_path)) as connection:
        result = build_count_discrepancy_insight(
            connection,
            clock=clock,
            start_date=date(2026, 3, 11),
            end_date=date(2026, 3, 11),
        )

    assert result["items"] == []


def test_later_matching_count_suppresses_older_discrepancy(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    with write_transaction(database_path) as connection:
        connection.execute(
            """
            INSERT INTO cycle_counts (
                count_id,
                sku_id,
                bin_id,
                status,
                expected_quantity,
                counted_quantity,
                completed_at_utc
            )
            VALUES (?, ?, ?, 'COMPLETED', ?, ?, ?)
            """,
            (
                "COUNT-02",
                "SKU-01",
                "BIN-01",
                15,
                15,
                "2026-03-10T10:00:00Z",
            ),
        )

    clock = RequestClock.capture(
        datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
    )

    with closing(connect_database(database_path)) as connection:
        result = build_count_discrepancy_insight(
            connection,
            clock=clock,
        )

    assert result["items"] == []


def test_unknown_zone_is_not_silently_ignored(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    clock = RequestClock.capture(
        datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
    )

    with closing(connect_database(database_path)) as connection:
        with pytest.raises(
            RecordNotFoundError,
            match="zone was not found",
        ):
            build_count_discrepancy_insight(
                connection,
                clock=clock,
                zone_id="ZONE-UNKNOWN",
            )