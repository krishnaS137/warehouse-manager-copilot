from app.domain.write_recovery import (
    RecoveryDecision,
    StoredOutcome,
    decide_write_recovery,
)


def test_committed_write_returns_original_result() -> None:
    assert decide_write_recovery(
        StoredOutcome.COMMITTED
    ) == RecoveryDecision.RETURN_STORED_RESULT


def test_unavailable_lookup_reports_unknown() -> None:
    assert decide_write_recovery(
        StoredOutcome.UNAVAILABLE
    ) == RecoveryDecision.REPORT_OUTCOME_UNKNOWN


def test_not_committed_requires_revalidation() -> None:
    assert decide_write_recovery(
        StoredOutcome.NOT_COMMITTED
    ) == RecoveryDecision.REVALIDATE_BEFORE_EXECUTION