def test_stock_age_api_returns_structured_insight(
    stock_age_environment,
) -> None:
    client, _ = stock_age_environment

    response = client.get("/api/insights/stock-age")

    assert response.status_code == 200

    body = response.json()

    assert body["success"] is True
    assert body["data"]["capability"] == "INS-06"
    assert body["data"]["warehouse_id"] == "WH-01"
    assert body["data"]["status"] == "missing_data"
    assert len(body["data"]["items"]) == 2


def test_stock_age_api_filter_can_return_empty_result(
    stock_age_environment,
) -> None:
    client, _ = stock_age_environment

    response = client.get(
        "/api/insights/stock-age",
        params={"sku_id": "NOT-PRESENT"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["status"] == "empty"