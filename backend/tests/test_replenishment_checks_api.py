def test_assessment_api_rejects_invalid_quantity(
    api_environment,
) -> None:
    client, _ = api_environment

    response = client.post(
        "/api/replenishment/assessment",
        json={
            "sku_id": "SKU-01",
            "destination_bin_id": "PICK-01",
            "staff_id": "STAFF-01",
            "due_at": "2026-03-10T10:00:00Z",
            "lines": [
                {
                    "source_bin_id": "RESERVE-01",
                    "batch_id": "BATCH-01",
                    "quantity": -1,
                }
            ],
        },
    )

    assert response.status_code == 422