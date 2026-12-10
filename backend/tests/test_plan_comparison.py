from app.domain.plan_comparison import compare_plan_to_actual


def test_plan_comparison_calculates_variance() -> None:
    result = compare_plan_to_actual(planned=100, actual=90)

    assert result.variance == -10
    assert result.variance_percent == -10.0
    assert result.missing == ()


def test_zero_plan_has_no_percentage() -> None:
    result = compare_plan_to_actual(planned=0, actual=10)

    assert result.variance == 10
    assert result.variance_percent is None


def test_missing_plan_is_not_invented() -> None:
    result = compare_plan_to_actual(planned=None, actual=10)

    assert result.variance is None
    assert result.variance_percent is None
    assert result.missing == ("planned",)