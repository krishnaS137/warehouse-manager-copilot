from contextlib import closing
from datetime import datetime, timezone

from app.core.clock import RequestClock
from app.db.connection import connect_database, write_transaction
from app.services.cycle_counts import build_count_discrepancy_insight


def test_count_insight_filters_by_zone(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    with write_transaction(database_path) as connection:
        connection.executemany(
            """
            INSERT INTO zones (zone_id, warehouse_id, name)
            VALUES (?, ?, ?)
            """,
            [
                ("ZONE-01", "WH-01", "Zone 1"),
                ("ZONE-02", "WH-01", "Zone 2"),
            ],
        )

        connection.execute(
            "UPDATE bins SET zone_id = ? WHERE bin_id = ?",
            ("ZONE-01", "BIN-01"),
        )

    clock = RequestClock.capture(
        datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
    )

    with closing(connect_database(database_path)) as connection:
        matching = build_count_discrepancy_insight(
            connection,
            clock=clock,
            zone_id="ZONE-01",
        )

        other = build_count_discrepancy_insight(
            connection,
            clock=clock,
            zone_id="ZONE-02",
        )

    assert matching["scope"]["zone_id"] == "ZONE-01"
    assert matching["items"][0]["count_id"] == "COUNT-01"
    assert other["items"] == []