from dataclasses import dataclass


@dataclass(frozen=True)
class PlanComparison:
    planned: int | None
    actual: int | None
    variance: int | None
    variance_percent: float | None
    missing: tuple[str, ...]


def compare_plan_to_actual(
    *,
    planned: int | None,
    actual: int | None,
) -> PlanComparison:
    """Compare nonnegative planned and actual unit quantities."""
    for name, value in {
        "planned": planned,
        "actual": actual,
    }.items():
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, int)
            or value < 0
        ):
            raise ValueError(
                f"{name} must be a nonnegative integer or None."
            )

    missing: list[str] = []

    if planned is None:
        missing.append("planned")

    if actual is None:
        missing.append("actual")

    if missing:
        return PlanComparison(
            planned=planned,
            actual=actual,
            variance=None,
            variance_percent=None,
            missing=tuple(missing),
        )

    variance = actual - planned

    return PlanComparison(
        planned=planned,
        actual=actual,
        variance=variance,
        variance_percent=(
            variance / planned * 100
            if planned != 0
            else None
        ),
        missing=(),
    )