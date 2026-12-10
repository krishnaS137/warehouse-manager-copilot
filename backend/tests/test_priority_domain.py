import pytest

from app.domain.order_priority import (
    ActivePicker,
    OrderPriorityContext,
    build_priority_payload,
)


def test_payload_contains_exact_mock_notification() -> None:
    context = OrderPriorityContext(
        order_id="ORDER-01",
        status="PICKING",
        priority="NORMAL",
        active_picker=ActivePicker(
            task_id="TASK-01",
            staff_id="STAFF-01",
            staff_name="Fictional Picker",
        ),
    )

    payload = build_priority_payload(
        context=context,
        new_priority="HIGH",
        reason="Urgent customer requirement",
    )

    assert payload.notification is not None
    assert payload.notification.recipient == "STAFF-01"
    assert "NORMAL to HIGH" in payload.notification.body


def test_same_priority_is_rejected() -> None:
    context = OrderPriorityContext(
        order_id="ORDER-01",
        status="OPEN",
        priority="HIGH",
        active_picker=None,
    )

    with pytest.raises(ValueError, match="already has"):
        build_priority_payload(
            context=context,
            new_priority="HIGH",
            reason="No change",
        )