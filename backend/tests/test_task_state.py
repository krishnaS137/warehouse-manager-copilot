import pytest

from app.domain.task_state import (
    InvalidTaskTransition,
    TaskStatus,
    validate_task_transition,
)


def test_open_task_can_start() -> None:
    validate_task_transition(
        current=TaskStatus.OPEN,
        requested=TaskStatus.IN_PROGRESS,
    )


def test_in_progress_task_can_be_completed() -> None:
    validate_task_transition(
        current=TaskStatus.IN_PROGRESS,
        requested=TaskStatus.COMPLETED,
    )


def test_completed_task_cannot_be_completed_again() -> None:
    with pytest.raises(InvalidTaskTransition):
        validate_task_transition(
            current=TaskStatus.COMPLETED,
            requested=TaskStatus.COMPLETED,
        )


def test_generic_cancellation_is_not_implicitly_allowed() -> None:
    with pytest.raises(InvalidTaskTransition):
        validate_task_transition(
            current=TaskStatus.OPEN,
            requested=TaskStatus.CANCELLED,
        )