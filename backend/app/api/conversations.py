from contextlib import closing

from fastapi import APIRouter

from app.api.dependencies import (
    get_database_path,
    new_id,
    utc_now_text,
)
from app.api.schemas import ChatMessageRequest
from app.db.connection import connect_database, write_transaction
from app.domain.chat_lock import (
    ConversationOperation,
    is_operation_allowed,
)
from app.repositories.conversations import (
    create_conversation,
    require_conversation,
)
from app.repositories.previews import get_pending_preview
from app.utils.errors import ConflictError, ServiceUnavailableError
from app.utils.responses import success_response


router = APIRouter(
    prefix="/api/conversations",
    tags=["conversations"],
)


@router.post("")
def create_conversation_endpoint():
    database_path = get_database_path()
    conversation_id = new_id("CONV")
    created_at_utc = utc_now_text()

    with write_transaction(database_path) as connection:
        create_conversation(
            connection,
            conversation_id=conversation_id,
            created_at_utc=created_at_utc,
        )

    return success_response(
        {
            "conversation_id": conversation_id,
            "created_at_utc": created_at_utc,
        }
    )


@router.get("/{conversation_id}")
def get_conversation_endpoint(conversation_id: str):
    database_path = get_database_path()

    with closing(connect_database(database_path)) as connection:
        require_conversation(
            connection,
            conversation_id=conversation_id,
        )

        pending = get_pending_preview(
            connection,
            conversation_id=conversation_id,
        )

    return success_response(
        {
            "conversation_id": conversation_id,
            "has_pending_preview": pending is not None,
            "pending_preview_id": (
                pending.preview_id if pending else None
            ),
        }
    )


@router.post("/{conversation_id}/messages")
def send_message_endpoint(
    conversation_id: str,
    request: ChatMessageRequest,
):
    """
    Enforce the pending-preview lock.

    The chat pipeline is intentionally not implemented yet. No message
    is persisted and no model call is made by this endpoint.
    """
    database_path = get_database_path()

    with closing(connect_database(database_path)) as connection:
        require_conversation(
            connection,
            conversation_id=conversation_id,
        )

        pending = get_pending_preview(
            connection,
            conversation_id=conversation_id,
        )

    if not is_operation_allowed(
        has_pending_preview=pending is not None,
        operation=ConversationOperation.USER_MESSAGE,
    ):
        raise ConflictError(
            "Resolve the pending preview before sending a new message.",
            details={"preview_id": pending.preview_id},
        )

    raise ServiceUnavailableError(
        "Chat is not implemented yet."
    )