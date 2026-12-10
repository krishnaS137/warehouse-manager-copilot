def test_empty_message_is_rejected_by_request_validation(
    api_environment,
) -> None:
    client, _ = api_environment

    response = client.post(
        "/api/conversations/ANY/messages",
        json={"message": ""},
    )

    assert response.status_code == 422


def test_reject_requires_a_valid_hash_shape(api_environment) -> None:
    client, _ = api_environment

    response = client.post(
        "/api/conversations/ANY/previews/ANY/reject",
        json={"expected_payload_hash": "not-a-valid-hash"},
    )

    assert response.status_code == 422