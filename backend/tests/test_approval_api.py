def test_generic_approval_endpoint_approves_priority_preview(
    priority_environment,
) -> None:
    client, _, conversation_id = priority_environment

    prepared = client.post(
        (
            f"/api/conversations/{conversation_id}"
            "/orders/ORDER-01/priority-preview"
        ),
        json={
            "new_priority": "HIGH",
            "reason": "Urgent customer requirement",
        },
    )

    preview = prepared.json()["data"]

    approved = client.post(
        (
            f"/api/conversations/{conversation_id}"
            f"/previews/{preview['preview_id']}/approve"
        ),
        json={
            "expected_payload_hash": preview["payload_hash"],
        },
    )

    assert approved.status_code == 200
    assert approved.json()["data"]["status"] == "committed"


def test_generic_approval_cannot_use_another_conversation(
    priority_environment,
) -> None:
    client, _, conversation_id = priority_environment

    prepared = client.post(
        (
            f"/api/conversations/{conversation_id}"
            "/orders/ORDER-01/priority-preview"
        ),
        json={
            "new_priority": "HIGH",
            "reason": "Urgent customer requirement",
        },
    )

    preview = prepared.json()["data"]

    other = client.post("/api/conversations")
    other_id = other.json()["data"]["conversation_id"]

    response = client.post(
        (
            f"/api/conversations/{other_id}"
            f"/previews/{preview['preview_id']}/approve"
        ),
        json={
            "expected_payload_hash": preview["payload_hash"],
        },
    )

    assert response.status_code == 404