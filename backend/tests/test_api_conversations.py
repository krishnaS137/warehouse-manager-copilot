def test_create_and_read_conversation(api_environment) -> None:
    client, _ = api_environment

    created = client.post("/api/conversations")

    assert created.status_code == 200
    assert created.json()["success"] is True

    conversation_id = created.json()["data"]["conversation_id"]

    fetched = client.get(
        f"/api/conversations/{conversation_id}"
    )

    assert fetched.status_code == 200
    assert fetched.json()["data"] == {
        "conversation_id": conversation_id,
        "has_pending_preview": False,
        "pending_preview_id": None,
    }


def test_missing_conversation_returns_structured_error(
    api_environment,
) -> None:
    client, _ = api_environment

    response = client.get("/api/conversations/MISSING")

    assert response.status_code == 404
    assert response.json()["success"] is False
    assert response.json()["error"]["code"] == "NOT_FOUND"