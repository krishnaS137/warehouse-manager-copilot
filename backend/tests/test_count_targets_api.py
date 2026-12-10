from contextlib import closing

from app.db.connection import connect_database


def test_target_resolution_does_not_create_tasks(
    daily_insight_environment,
) -> None:
    client, database_path = daily_insight_environment

    response = client.post(
        "/api/count-targets/resolve",
        json={"scope_kind": "ALL_SKUS"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["status"] == "targets_resolved"

    with closing(connect_database(database_path)) as connection:
        task_count = connection.execute(
            "SELECT COUNT(*) AS total FROM tasks"
        ).fetchone()["total"]

    assert task_count == 0