from dataclasses import dataclass


@dataclass(frozen=True)
class StaffCandidate:
    staff_id: str
    full_name: str
    skills: frozenset[str]
    rostered_for_shift: bool
    on_leave: bool
    committed_minutes: int
    shift_capacity_minutes: int


@dataclass(frozen=True)
class RankedStaff:
    staff_id: str
    full_name: str
    committed_minutes: int
    workload_warning: bool


def rank_eligible_staff(
    *,
    candidates: list[StaffCandidate],
    required_skill: str,
    estimated_task_minutes: int,
) -> list[RankedStaff]:
    """
    Rank eligible staff by committed workload, then stable staff ID.

    A workload above shift capacity is reported as a warning, not an
    automatic block. This function does not silently replace an
    explicitly named person.
    """
    if not required_skill.strip():
        raise ValueError("Required skill cannot be empty.")

    if (
        isinstance(estimated_task_minutes, bool)
        or not isinstance(estimated_task_minutes, int)
        or estimated_task_minutes < 0
    ):
        raise ValueError(
            "Estimated task minutes must be a nonnegative integer."
        )

    seen_ids: set[str] = set()
    eligible: list[StaffCandidate] = []

    for candidate in candidates:
        if not candidate.staff_id.strip():
            raise ValueError("Staff ID cannot be empty.")

        if candidate.staff_id in seen_ids:
            raise ValueError("Duplicate staff ID.")

        seen_ids.add(candidate.staff_id)

        for name, value in {
            "committed_minutes": candidate.committed_minutes,
            "shift_capacity_minutes": candidate.shift_capacity_minutes,
        }.items():
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or value < 0
            ):
                raise ValueError(
                    f"{name} must be a nonnegative integer."
                )

        if (
            required_skill in candidate.skills
            and candidate.rostered_for_shift
            and not candidate.on_leave
        ):
            eligible.append(candidate)

    eligible.sort(
        key=lambda candidate: (
            candidate.committed_minutes,
            candidate.staff_id,
        )
    )

    return [
        RankedStaff(
            staff_id=candidate.staff_id,
            full_name=candidate.full_name,
            committed_minutes=candidate.committed_minutes,
            workload_warning=(
                candidate.committed_minutes + estimated_task_minutes
                > candidate.shift_capacity_minutes
            ),
        )
        for candidate in eligible
    ]