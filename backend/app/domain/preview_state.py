from enum import Enum


class PreviewState(str, Enum):
    PENDING = "PENDING"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"
    STALE = "STALE"
    COMMITTED = "COMMITTED"


class PreviewEvent(str, Enum):
    REJECT = "REJECT"
    EDIT = "EDIT"
    REVALIDATION_FAILED = "REVALIDATION_FAILED"
    TRANSACTION_COMMITTED = "TRANSACTION_COMMITTED"


class InvalidPreviewTransition(ValueError):
    pass


def next_preview_state(
    current: PreviewState,
    event: PreviewEvent,
) -> PreviewState:
    """
    Return the state after an allowed event.

    TRANSACTION_COMMITTED may only be applied by the protected executor
    as part of its successful database transaction.
    """
    if current != PreviewState.PENDING:
        raise InvalidPreviewTransition(
            f"Cannot apply {event.value} to {current.value}."
        )

    transitions = {
        PreviewEvent.REJECT: PreviewState.REJECTED,
        PreviewEvent.EDIT: PreviewState.SUPERSEDED,
        PreviewEvent.REVALIDATION_FAILED: PreviewState.STALE,
        PreviewEvent.TRANSACTION_COMMITTED: PreviewState.COMMITTED,
    }

    return transitions[event]