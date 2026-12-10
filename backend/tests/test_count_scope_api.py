def test_unknown_zone_returns_not_found(
    daily_insight_environment,
) -> None:
    client, _ = daily_insight_environment

    response = client.get(
        "/api/insights/count-discrepancies",
        params={"zone_id": "ZONE-UNKNOWN"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"