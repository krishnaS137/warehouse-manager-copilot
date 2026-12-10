from datetime import datetime, timezone

import pytest

from app.core.clock import RequestClock
from app.db.connection import write_transaction
from app.tools.contracts import InsightToolRequest
from app.tools.runner import run_insight_tool
from app.utils.errors import RecordNotFoundError


CLOCK = RequestClock.capture(
    datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
)


def run(path, zone_id=None):
    return run_insight_tool(
        path,
        request=InsightToolRequest(
            capability="INS-05",
            arguments={"zone_id": zone_id},
        ),
        clock=CLOCK,
    )


def setup_zones(path):
    with write_transaction(path) as connection:
        connection.executemany(
            """
            INSERT INTO zones (
                zone_id,
                warehouse_id,
                name,
                zone_type,
                capacity_units
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                ("Z-PICK", "WH-01", "Pick", "PICK", 100),
                (
                    "Z-HOLD",
                    "WH-01",
                    "Hold",
                    "QUARANTINE",
                    100,
                ),
                (
                    "Z-UNKNOWN",
                    "WH-01",
                    "Unknown",
                    "UNKNOWN",
                    None,
                ),
            ],
        )

        connection.execute(
            """
            UPDATE bins
            SET zone_id = 'Z-PICK'
            WHERE bin_id = 'BIN-01'
            """
        )

        # This modifies an isolated test fixture, not the local
        # warehouse database.
        connection.execute(
            """
            UPDATE stock_balances
            SET quantity = 85
            WHERE bin_id = 'BIN-01'
              AND batch_id = 'BATCH-01'
            """
        )


def test_threshold_and_separate_held_and_unknown_zones(
    daily_insight_environment,
):
    _, path = daily_insight_environment
    setup_zones(path)

    result = run(path)
    pick = result["items"][0]

    assert (
        pick["occupied_units"],
        pick["fill_percent"],
        pick["nearly_full"],
    ) == (85, 85, True)

    assert (
        pick["occupied_bins"],
        pick["total_bins"],
        pick["free_units"],
    ) == (1, 1, 15)

    assert result["held_zones"][0]["zone_id"] == "Z-HOLD"
    assert (
        result["unclassified_zones"][0]["zone_id"]
        == "Z-UNKNOWN"
    )
    assert result["status"] == "missing_data"


def test_84_percent_not_flagged_and_scope_is_respected(
    daily_insight_environment,
):
    _, path = daily_insight_environment
    setup_zones(path)

    with write_transaction(path) as connection:
        connection.execute(
            "UPDATE stock_balances SET quantity = 84"
        )

    result = run(path, "Z-PICK")

    assert len(result["items"]) == 1
    assert result["items"][0]["nearly_full"] is False
    assert result["held_zones"] == []


def test_zero_capacity_not_divided(
    daily_insight_environment,
):
    _, path = daily_insight_environment
    setup_zones(path)

    with write_transaction(path) as connection:
        connection.execute(
            """
            UPDATE zones
            SET capacity_units = 0
            WHERE zone_id = 'Z-PICK'
            """
        )

    result = run(path, "Z-PICK")

    assert result["items"][0]["fill_percent"] is None
    assert result["items"][0]["nearly_full"] is None
    assert result["missing"][0]["issue"] == "ZERO_CAPACITY"


def test_other_warehouse_zone_is_not_returned(
    daily_insight_environment,
):
    _, path = daily_insight_environment
    setup_zones(path)

    with write_transaction(path) as connection:
        connection.execute(
            "INSERT INTO warehouses VALUES ('WH-02', 'Other')"
        )

        connection.execute(
            """
            INSERT INTO zones (
                zone_id,
                warehouse_id,
                name
            )
            VALUES ('OTHER', 'WH-02', 'Other')
            """
        )

    with pytest.raises(RecordNotFoundError):
        run(path, "OTHER")


def test_unzoned_bins_disclosed_for_warehouse_scope(
    daily_insight_environment,
):
    _, path = daily_insight_environment

    result = run(path)

    assert result["status"] == "missing_data"
    assert result["missing"] == [
        {
            "issue": "UNZONED_BINS",
            "bin_count": 1,
        }
    ]


def test_api_is_registered(
    daily_insight_environment,
):
    client, path = daily_insight_environment
    setup_zones(path)

    response = client.get(
        "/api/insights/zone-capacity",
        params={"zone_id": "Z-PICK"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["capability"] == "INS-05"


def test_v12_preserves_existing_zones_without_inventing_facts():
    import sqlite3

    from app.db.migrations_v12 import migrate_to_version_12

    connection = sqlite3.connect(":memory:")

    try:
        connection.execute(
            """
            CREATE TABLE zones (
                zone_id TEXT PRIMARY KEY,
                warehouse_id TEXT NOT NULL,
                name TEXT NOT NULL
            )
            """
        )

        connection.execute(
            """
            INSERT INTO zones
            VALUES ('Z1', 'WH-01', 'Existing')
            """
        )

        migrate_to_version_12(connection)

        row = connection.execute(
            """
            SELECT zone_type, capacity_units
            FROM zones
            """
        ).fetchone()

        assert row == ("UNKNOWN", None)

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE zones SET capacity_units = -1"
            )
    finally:
        connection.close()