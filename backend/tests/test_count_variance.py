from app.domain.count_variance import calculate_count_variance


def test_count_variance_is_signed() -> None:
    result = calculate_count_variance(expected=15, counted=13)

    assert result.difference == -2


def test_zero_expected_has_no_percentage() -> None:
    result = calculate_count_variance(expected=0, counted=2)

    assert result.difference == 2
    assert result.difference_percent is None