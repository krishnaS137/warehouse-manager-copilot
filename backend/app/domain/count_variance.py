from dataclasses import dataclass


@dataclass(frozen=True)
class CountVariance:
    expected: int
    counted: int
    difference: int
    difference_percent: float | None


def calculate_count_variance(
    *,
    expected: int,
    counted: int,
) -> CountVariance:
    for name, value in {
        "expected": expected,
        "counted": counted,
    }.items():
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or value < 0
        ):
            raise ValueError(
                f"{name} must be a nonnegative integer."
            )

    difference = counted - expected

    return CountVariance(
        expected=expected,
        counted=counted,
        difference=difference,
        difference_percent=(
            difference / expected * 100
            if expected != 0
            else None
        ),
    )