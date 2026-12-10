from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import get_database_path, utc_now_text
from app.services.approval_executor import approve_action
from app.services.order_priority import prepare_priority_change
from app.utils.responses import success_response
from app.domain.action_codes import ActionCode

router = APIRouter(
    prefix="/api/conversations",
    tags=["order priority"],
)


class PreparePriorityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    new_priority: Literal["URGENT", "HIGH", "NORMAL", "LOW"]
    reason: str = Field(min_length=1, max_length=500)


class ApprovePriorityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_payload_hash: str = Field(
        pattern=r"^[0-9a-f]{64}$"
    )


@router.post(
    "/{conversation_id}/orders/{order_id}/priority-preview"
)
def prepare_priority_endpoint(
    conversation_id: str,
    order_id: str,
    request: PreparePriorityRequest,
):
    """Prepare a priority-change preview without changing the order."""
    result = prepare_priority_change(
        get_database_path(),
        conversation_id=conversation_id,
        order_id=order_id,
        new_priority=request.new_priority,
        reason=request.reason,
        created_at_utc=utc_now_text(),
    )

    return success_response(result)


@router.post(
    "/{conversation_id}/previews/{preview_id}/approve-priority"
)
def approve_priority_endpoint(
    conversation_id: str,
    preview_id: str,
    request: ApprovePriorityRequest,
):
    """
    Explicitly approve an ACT-22 preview.

    No AI model call is needed to approve an existing preview.
    """
    result = approve_action(
        get_database_path(),
        conversation_id=conversation_id,
        preview_id=preview_id,
        expected_payload_hash=request.expected_payload_hash,
        approved_at_utc=utc_now_text(),
        expected_action_code=ActionCode.CHANGE_ORDER_PRIORITY.value,
    )

    return success_response(result)