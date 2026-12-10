from app.services.preview_service import create_pending_preview


def make_conversation_and_preview(client, database_path):
    response = client.post("/api/conversations")
    conversation_id = response.json()["data"]["conversation_id"]

    preview = create_pending_preview(
        database_path,
        preview_id="PREVIEW-TEST",
        conversation_id=conversation_id,
        action_code="ACT-21",
        payload={"order_id": "ORDER-01"},
        created_at_utc="2026-03-01T00:00:00Z",
        audit_event_id="AUDIT-TEST",
    )

    return conversation_id, preview


def test_pending_preview_can_be_read(api_environment) -> None:
    client, database_path = api_environment
    conversation_id, preview = make_conversation_and_preview(
        client,
        database_path,
    )

    response = client.get(
        f"/api/conversations/{conversation_id}/preview"
    )

    assert response.status_code == 200
    assert response.json()["data"]["preview_id"] == preview.preview_id
    assert response.json()["data"]["payload"] == {
        "order_id": "ORDER-01"
    }


def test_explicit_rejection_clears_pending_preview(
    api_environment,
) -> None:
    client, database_path = api_environment
    conversation_id, preview = make_conversation_and_preview(
        client,
        database_path,
    )

    rejected = client.post(
        (
            f"/api/conversations/{conversation_id}"
            f"/previews/{preview.preview_id}/reject"
        ),
        json={"expected_payload_hash": preview.payload_hash},
    )

    assert rejected.status_code == 200
    assert rejected.json()["data"]["status"] == "REJECTED"

    pending = client.get(
        f"/api/conversations/{conversation_id}/preview"
    )

    assert pending.json()["data"] is None


def test_preview_cannot_be_rejected_from_another_conversation(
    api_environment,
) -> None:
    client, database_path = api_environment
    _, preview = make_conversation_and_preview(client, database_path)

    other = client.post("/api/conversations")
    other_conversation_id = other.json()["data"]["conversation_id"]

    response = client.post(
        (
            f"/api/conversations/{other_conversation_id}"
            f"/previews/{preview.preview_id}/reject"
        ),
        json={"expected_payload_hash": preview.payload_hash},
    )

    assert response.status_code == 404