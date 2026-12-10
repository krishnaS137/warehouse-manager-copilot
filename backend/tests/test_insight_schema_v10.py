from contextlib import closing

from app.db.connection import connect_database
from app.db.schema import initialize_database


def test_version_10_creates_insight_tables(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with closing(connect_database(database_path)) as connection:
        rows = connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
            """
        ).fetchall()

    names = {row["name"] for row in rows}

    assert {
        "daily_plans",
        "daily_actual_coverage",
        "cycle_counts",
    }.issubset(names)