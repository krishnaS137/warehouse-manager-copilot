from app.domain.staff_selection import (
    StaffCandidate,
    rank_eligible_staff,
)


def candidate(
    staff_id: str,
    *,
    minutes: int = 0,
    rostered: bool = True,
    on_leave: bool = False,
    skills: frozenset[str] = frozenset({"PICKING"}),
    capacity: int = 480,
) -> StaffCandidate:
    return StaffCandidate(
        staff_id=staff_id,
        full_name=f"Worker {staff_id}",
        skills=skills,
        rostered_for_shift=rostered,
        on_leave=on_leave,
        committed_minutes=minutes,
        shift_capacity_minutes=capacity,
    )


def test_ineligible_staff_are_excluded() -> None:
    result = rank_eligible_staff(
        candidates=[
            candidate("A", rostered=False),
            candidate("B", on_leave=True),
            candidate("C", skills=frozenset({"PACKING"})),
            candidate("D"),
        ],
        required_skill="PICKING",
        estimated_task_minutes=30,
    )

    assert [staff.staff_id for staff in result] == ["D"]


def test_lower_workload_then_staff_id_determines_order() -> None:
    result = rank_eligible_staff(
        candidates=[
            candidate("B", minutes=60),
            candidate("A", minutes=60),
            candidate("C", minutes=20),
        ],
        required_skill="PICKING",
        estimated_task_minutes=30,
    )

    assert [staff.staff_id for staff in result] == ["C", "A", "B"]


def test_overload_is_warning_not_block() -> None:
    result = rank_eligible_staff(
        candidates=[candidate("A", minutes=470, capacity=480)],
        required_skill="PICKING",
        estimated_task_minutes=30,
    )

    assert len(result) == 1
    assert result[0].workload_warning


def test_no_eligible_staff_returns_empty_list() -> None:
    result = rank_eligible_staff(
        candidates=[candidate("A", on_leave=True)],
        required_skill="PICKING",
        estimated_task_minutes=30,
    )

    assert result == []