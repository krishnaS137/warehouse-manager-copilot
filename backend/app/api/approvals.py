from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import get_database_path, utc_now_text
from app.services.approval_executor import approve_action
from app.utils.responses import success_response


router = APIRouter(
    prefix="/api/conversations",
    tags=["approvals"],
)


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_payload_hash: str = Field(
        pattern=r"^[0-9a-f]{64}$"
    )


@router.post("/{conversation_id}/previews/{preview_id}/approve")
def approve_preview_endpoint(
    conversation_id: str,
    preview_id: str,
    request: ApproveRequest,
):
    """
    Approve a saved preview using its registered action handler.

    This local API assumes a trusted manager. It does not provide
    production authentication.
    """
    result = approve_action(
        get_database_path(),
        conversation_id=conversation_id,
        preview_id=preview_id,
        expected_payload_hash=request.expected_payload_hash,
        approved_at_utc=utc_now_text(),
    )

    return success_response(result)