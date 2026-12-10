from contextlib import closing

from app.db.connection import connect_database
from app.repositories.cycle_counts import read_completed_counts


def test_completed_counts_are_read(
    daily_insight_environment,
) -> None:
    _, database_path = daily_insight_environment

    with closing(connect_database(database_path)) as connection:
        rows = read_completed_counts(connection)

    assert len(rows) == 1
    assert rows[0]["count_id"] == "COUNT-01"