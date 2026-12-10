def test_priority_preview_and_approval_api(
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

    assert prepared.status_code == 200

    preview = prepared.json()["data"]

    approved = client.post(
        (
            f"/api/conversations/{conversation_id}"
            f"/previews/{preview['preview_id']}/approve-priority"
        ),
        json={
            "expected_payload_hash": preview["payload_hash"],
        },
    )

    assert approved.status_code == 200
    assert approved.json()["data"]["status"] == "committed"


def test_same_priority_returns_structured_error(
    priority_environment,
) -> None:
    client, _, conversation_id = priority_environment

    response = client.post(
        (
            f"/api/conversations/{conversation_id}"
            "/orders/ORDER-01/priority-preview"
        ),
        json={
            "new_priority": "NORMAL",
            "reason": "No change",
        },
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_INPUT"