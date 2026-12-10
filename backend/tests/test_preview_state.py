import pytest

from app.domain.preview_state import (
    InvalidPreviewTransition,
    PreviewEvent,
    PreviewState,
    next_preview_state,
)


def test_pending_preview_can_be_rejected() -> None:
    result = next_preview_state(
        PreviewState.PENDING,
        PreviewEvent.REJECT,
    )

    assert result == PreviewState.REJECTED


def test_successful_transaction_marks_preview_committed() -> None:
    result = next_preview_state(
        PreviewState.PENDING,
        PreviewEvent.TRANSACTION_COMMITTED,
    )

    assert result == PreviewState.COMMITTED


def test_committed_preview_cannot_be_committed_again() -> None:
    with pytest.raises(InvalidPreviewTransition):
        next_preview_state(
            PreviewState.COMMITTED,
            PreviewEvent.TRANSACTION_COMMITTED,
        )