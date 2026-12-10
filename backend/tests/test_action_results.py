from contextlib import closing

from app.db.connection import connect_database
from app.repositories.action_results import get_action_result


def test_missing_action_result_returns_none(
    priority_environment,
) -> None:
    _, database_path, _ = priority_environment

    with closing(connect_database(database_path)) as connection:
        result = get_action_result(
            connection,
            preview_id="MISSING",
        )

    assert result is None