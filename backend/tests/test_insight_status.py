from app.domain.insight_status import insight_status


def test_missing_data_takes_precedence_over_empty() -> None:
    assert insight_status(
        item_count=0,
        has_missing_data=True,
    ) == "missing_data"