from app.services.stock_age_reader import create_stock_age_reader


def test_reader_uses_database_and_returns_insight(
    stock_age_environment,
) -> None:
    _, database_path = stock_age_environment

    reader = create_stock_age_reader(database_path)
    result = reader(None, None)

    assert result["capability"] == "INS-06"
    assert result["warehouse_id"] == "WH-01"
    assert len(result["items"]) == 2