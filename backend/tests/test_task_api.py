from app.db.connection import write_transaction


def test_task_api_returns_task(api_environment) -> None:
    client, database_path = api_environment

    with write_transaction(database_path) as connection:
        connection.execute(
            """
            INSERT INTO tasks (
                task_id,
                task_type,
                status,
                created_at_utc
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                "TASK-01",
                "CYCLE_COUNT",
                "OPEN",
                "2026-03-01T00:00:00Z",
            ),
        )

    response = client.get("/api/tasks/TASK-01")

    assert response.status_code == 200
    assert response.json()["success"] is True
    assert response.json()["data"]["task_id"] == "TASK-01"


def test_task_api_returns_structured_not_found(
    api_environment,
) -> None:
    client, _ = api_environment

    response = client.get("/api/tasks/MISSING")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"