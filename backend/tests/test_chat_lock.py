from app.domain.chat_lock import (
    ConversationOperation,
    is_operation_allowed,
)


def test_new_message_is_blocked_when_preview_is_pending() -> None:
    assert not is_operation_allowed(
        has_pending_preview=True,
        operation=ConversationOperation.USER_MESSAGE,
    )


def test_read_only_view_is_allowed_when_preview_is_pending() -> None:
    assert is_operation_allowed(
        has_pending_preview=True,
        operation=ConversationOperation.READ_ONLY_VIEW,
    )


def test_preview_controls_are_not_blocked_by_chat_lock() -> None:
    for operation in (
        ConversationOperation.APPROVE_PREVIEW,
        ConversationOperation.REJECT_PREVIEW,
        ConversationOperation.EDIT_PREVIEW,
    ):
        assert is_operation_allowed(
            has_pending_preview=True,
            operation=operation,
        )


def test_new_message_is_allowed_without_pending_preview() -> None:
    assert is_operation_allowed(
        has_pending_preview=False,
        operation=ConversationOperation.USER_MESSAGE,
    )