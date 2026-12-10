def test_zone_filter_returns_clear_error_until_supported(
    daily_insight_environment,
) -> None:
    client, _ = daily_insight_environment

    response = client.get(
        "/api/insights/count-discrepancies",
        params={"zone_id": "ZONE-01"},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_INPUT"
    assert "Zone filtering" in response.json()["error"]["message"]