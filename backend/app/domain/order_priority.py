from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


Priority = Literal["URGENT", "HIGH", "NORMAL", "LOW"]


@dataclass(frozen=True)
class ActivePicker:
    task_id: str
    staff_id: str | None
    staff_name: str | None


@dataclass(frozen=True)
class OrderPriorityContext:
    order_id: str
    status: str
    priority: str
    active_picker: ActivePicker | None


class PickerPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str
    staff_id: str | None
    staff_name: str | None


class NotificationPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recipient: str
    subject: str
    body: str


class PriorityPreviewPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str
    expected_order_status: str
    old_priority: Priority
    new_priority: Priority
    reason: str = Field(min_length=1, max_length=500)

    active_picker: PickerPreview | None
    notification: NotificationPreview | None


def build_priority_payload(
    *,
    context: OrderPriorityContext,
    new_priority: Priority,
    reason: str,
) -> PriorityPreviewPayload:
    """
    Build the exact priority-change preview from current facts.

    This is a pure calculation. It does not save a preview or change
    the order.
    """
    reason = reason.strip()

    if not reason:
        raise ValueError("A reason is required.")

    if len(reason) > 500:
        raise ValueError("Reason is too long.")

    if context.status in {"DISPATCHED", "CANCELLED"}:
        raise ValueError(
            "A dispatched or cancelled order cannot be reprioritized."
        )

    if context.priority == new_priority:
        raise ValueError("The order already has that priority.")

    picker = None
    notification = None

    if context.active_picker is not None:
        picker = PickerPreview(
            task_id=context.active_picker.task_id,
            staff_id=context.active_picker.staff_id,
            staff_name=context.active_picker.staff_name,
        )

        if context.active_picker.staff_id is not None:
            notification = NotificationPreview(
                recipient=context.active_picker.staff_id,
                subject=f"Order {context.order_id} priority changed",
                body=(
                    f"Order {context.order_id} priority changed from "
                    f"{context.priority} to {new_priority}. "
                    f"Reason: {reason}"
                ),
            )

    return PriorityPreviewPayload(
        order_id=context.order_id,
        expected_order_status=context.status,
        old_priority=context.priority,
        new_priority=new_priority,
        reason=reason,
        active_picker=picker,
        notification=notification,
    )