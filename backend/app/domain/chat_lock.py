from enum import Enum


class ConversationOperation(str, Enum):
    USER_MESSAGE = "USER_MESSAGE"
    READ_ONLY_VIEW = "READ_ONLY_VIEW"
    APPROVE_PREVIEW = "APPROVE_PREVIEW"
    REJECT_PREVIEW = "REJECT_PREVIEW"
    EDIT_PREVIEW = "EDIT_PREVIEW"


def is_operation_allowed(
    *,
    has_pending_preview: bool,
    operation: ConversationOperation,
) -> bool:
    """
    Apply the pending-preview conversation policy.

    Approval, rejection and editing still need their own validation.
    This function only answers whether the pending-preview lock blocks
    the operation.
    """
    if not has_pending_preview:
        return True

    return operation in {
        ConversationOperation.READ_ONLY_VIEW,
        ConversationOperation.APPROVE_PREVIEW,
        ConversationOperation.REJECT_PREVIEW,
        ConversationOperation.EDIT_PREVIEW,
    }