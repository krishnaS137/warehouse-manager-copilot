from dataclasses import dataclass


@dataclass(frozen=True)
class CapacityAssessment:
    capacity_units: int | None
    occupied_units: int
    incoming_committed_units: int
    remaining_units: int | None


def assess_capacity(
    *,
    capacity_units: int | None,
    occupied_units: int,
    incoming_committed_units: int,
) -> CapacityAssessment:
    """
    Calculate capacity remaining after physical stock and active
    incoming commitments.

    Unknown capacity stays unknown; it is not treated as zero or
    unlimited.
    """
    values = {
        "occupied_units": occupied_units,
        "incoming_committed_units": incoming_committed_units,
    }

    if capacity_units is not None:
        values["capacity_units"] = capacity_units

    for name, value in values.items():
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or value < 0
        ):
            raise ValueError(
                f"{name} must be a nonnegative integer."
            )

    if capacity_units is None:
        remaining = None
    else:
        remaining = (
            capacity_units
            - occupied_units
            - incoming_committed_units
        )

    return CapacityAssessment(
        capacity_units=capacity_units,
        occupied_units=occupied_units,
        incoming_committed_units=incoming_committed_units,
        remaining_units=remaining,
    )