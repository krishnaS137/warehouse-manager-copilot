from enum import Enum


class TaskStatus(str, Enum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class InvalidTaskTransition(ValueError):
    pass


def validate_task_transition(
    *,
    current: TaskStatus,
    requested: TaskStatus,
) -> None:
    """
    Validate the common task progression.

    A valid transition is not authorization. The protected action
    service must still check approval, task-specific rules, current
    business facts and transactional side effects.

    Cancellation is deliberately not generalized here because
    supported cancellation rules depend on the task type.
    """
    allowed = {
        TaskStatus.OPEN: {TaskStatus.IN_PROGRESS},
        TaskStatus.IN_PROGRESS: {TaskStatus.COMPLETED},
        TaskStatus.COMPLETED: set(),
        TaskStatus.CANCELLED: set(),
    }

    if requested not in allowed[current]:
        raise InvalidTaskTransition(
            f"Cannot transition task from {current.value} "
            f"to {requested.value}."
        )