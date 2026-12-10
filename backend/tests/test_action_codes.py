from app.domain.action_codes import ActionCode


def test_priority_change_has_expected_action_code() -> None:
    assert ActionCode.CHANGE_ORDER_PRIORITY.value == "ACT-22"