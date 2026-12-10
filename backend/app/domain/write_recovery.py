from enum import Enum


class StoredOutcome(str, Enum):
    COMMITTED = "COMMITTED"
    NOT_COMMITTED = "NOT_COMMITTED"
    UNAVAILABLE = "UNAVAILABLE"


class RecoveryDecision(str, Enum):
    RETURN_STORED_RESULT = "RETURN_STORED_RESULT"
    REVALIDATE_BEFORE_EXECUTION = "REVALIDATE_BEFORE_EXECUTION"
    REPORT_OUTCOME_UNKNOWN = "REPORT_OUTCOME_UNKNOWN"


def decide_write_recovery(
    stored_outcome: StoredOutcome,
) -> RecoveryDecision:
    """
    Decide how to proceed after checking a preview's stored outcome.

    NOT_COMMITTED does not grant permission to write. The protected
    executor must still check the preview, approval and current state.
    """
    decisions = {
        StoredOutcome.COMMITTED: RecoveryDecision.RETURN_STORED_RESULT,
        StoredOutcome.NOT_COMMITTED: (
            RecoveryDecision.REVALIDATE_BEFORE_EXECUTION
        ),
        StoredOutcome.UNAVAILABLE: (
            RecoveryDecision.REPORT_OUTCOME_UNKNOWN
        ),
    }

    return decisions[stored_outcome]