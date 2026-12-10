from datetime import date

from app.domain.demo_data import build_demo_batches


def test_demo_batches_use_the_supplied_business_date() -> None:
    batches = build_demo_batches(date(2026, 3, 10))

    assert len(batches) == 3
    assert batches[0].expires_on == date(2026, 3, 9)
    assert batches[1].expires_on == date(2026, 3, 10)
    assert batches[2].expires_on is None