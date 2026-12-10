from contextlib import closing

from app.db.connection import connect_database, write_transaction
from app.domain.count_scope import CountScopeRequest
from app.services.count_targets import resolve_count_targets


def add_zone(database_path) -> None:
    with write_transaction(database_path) as connection:
        connection.execute(
            """
            INSERT INTO zones (zone_id, warehouse_id, name)
            VALUES (?, ?, ?)
            """,
            ("ZONE-01", "WH-01", "Zone 1"),
        )

        connection.execute(
            """
            UPDATE bins
            SET zone_id = ?
            WHERE bin_id = ?
            """,
            ("ZONE-01", "BIN-01"),
        )


def test_zone_scope_resolves_its_bins(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment
    add_zone(database_path)

    with closing(connect_database(database_path)) as connection:
        result = resolve_count_targets(
            connection,
            request=CountScopeRequest(
                scope_kind="ZONE",
                target_id="ZONE-01",
            ),
        )

    assert result["groups"][0]["target_type"] == "ZONE"
    assert result["groups"][0]["bin_ids"] == ["BIN-01"]


def test_all_skus_expands_to_sku_groups(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    with closing(connect_database(database_path)) as connection:
        result = resolve_count_targets(
            connection,
            request=CountScopeRequest(
                scope_kind="ALL_SKUS",
            ),
        )

    assert result["groups"][0]["target_id"] == "SKU-01"
    assert result["groups"][0]["bin_ids"] == ["BIN-01"]


def test_all_zones_reports_unzoned_bins(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    with closing(connect_database(database_path)) as connection:
        result = resolve_count_targets(
            connection,
            request=CountScopeRequest(
                scope_kind="ALL_ZONES",
            ),
        )

    assert result["unzoned_bin_ids"] == ["BIN-01"]