from contextlib import closing

from fastapi import APIRouter

from app.api.dependencies import (
    get_database_path,
    new_id,
    utc_now_text,
)
from app.api.schemas import RejectPreviewRequest
from app.db.connection import connect_database
from app.repositories.conversations import require_conversation
from app.repositories.previews import get_pending_preview
from app.services.preview_service import reject_preview
from app.utils.responses import success_response


router = APIRouter(
    prefix="/api/conversations",
    tags=["previews"],
)


@router.get("/{conversation_id}/preview")
def get_pending_preview_endpoint(conversation_id: str):
    database_path = get_database_path()

    with closing(connect_database(database_path)) as connection:
        require_conversation(
            connection,
            conversation_id=conversation_id,
        )

        preview = get_pending_preview(
            connection,
            conversation_id=conversation_id,
        )

    if preview is None:
        return success_response(None)

    return success_response(
        {
            "preview_id": preview.preview_id,
            "conversation_id": preview.conversation_id,
            "action_code": preview.action_code,
            "payload": preview.payload,
            "payload_hash": preview.payload_hash,
            "status": preview.status,
            "created_at_utc": preview.created_at_utc,
        }
    )


@router.post("/{conversation_id}/previews/{preview_id}/reject")
def reject_preview_endpoint(
    conversation_id: str,
    preview_id: str,
    request: RejectPreviewRequest,
):
    """
    Reject a preview through an explicit API control.

    The initial application assumes one trusted local manager and
    does not provide authentication.
    """
    preview = reject_preview(
        get_database_path(),
        conversation_id=conversation_id,
        preview_id=preview_id,
        expected_payload_hash=request.expected_payload_hash,
        rejected_at_utc=utc_now_text(),
        audit_event_id=new_id("AUDIT"),
    )

    return success_response(
        {
            "preview_id": preview.preview_id,
            "status": preview.status,
        }
    )