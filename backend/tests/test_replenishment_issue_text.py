from app.domain.replenishment_issue_text import describe_issue


def test_unmapped_issue_code_remains_visible() -> None:
    result = describe_issue("SOME_UNKNOWN_CODE")

    assert "SOME_UNKNOWN_CODE" in result