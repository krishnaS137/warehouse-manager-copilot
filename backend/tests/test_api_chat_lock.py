from app.services.preview_service import create_pending_preview


def test_chat_is_blocked_when_preview_is_pending(
    api_environment,
) -> None:
    client, database_path = api_environment

    created = client.post("/api/conversations")
    conversation_id = created.json()["data"]["conversation_id"]

    create_pending_preview(
        database_path,
        preview_id="PREVIEW-TEST",
        conversation_id=conversation_id,
        action_code="ACT-21",
        payload={"order_id": "ORDER-01"},
        created_at_utc="2026-03-01T00:00:00Z",
        audit_event_id="AUDIT-TEST",
    )

    response = client.post(
        f"/api/conversations/{conversation_id}/messages",
        json={"message": "Show me orders"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"


def test_chat_reports_not_implemented_without_pending_preview(
    api_environment,
) -> None:
    client, _ = api_environment

    created = client.post("/api/conversations")
    conversation_id = created.json()["data"]["conversation_id"]

    response = client.post(
        f"/api/conversations/{conversation_id}/messages",
        json={"message": "Show me orders"},
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"