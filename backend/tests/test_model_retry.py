from app.domain.model_retry import (
    ModelFailure,
    RetryDecision,
    decide_model_retry,
)


def test_transient_failure_retries_within_budget() -> None:
    decision = decide_model_retry(
        failure=ModelFailure.TRANSIENT,
        attempts_on_provider=1,
        max_attempts_per_provider=2,
        fallback_available=True,
    )

    assert decision == RetryDecision.RETRY_SAME_PROVIDER


def test_exhausted_primary_can_use_fallback() -> None:
    decision = decide_model_retry(
        failure=ModelFailure.RATE_LIMITED,
        attempts_on_provider=2,
        max_attempts_per_provider=2,
        fallback_available=True,
    )

    assert decision == RetryDecision.TRY_FALLBACK


def test_invalid_request_does_not_trigger_fallback() -> None:
    decision = decide_model_retry(
        failure=ModelFailure.INVALID_REQUEST,
        attempts_on_provider=1,
        max_attempts_per_provider=2,
        fallback_available=True,
    )

    assert decision == RetryDecision.STOP


def test_no_fallback_means_stop_after_budget() -> None:
    decision = decide_model_retry(
        failure=ModelFailure.TRANSIENT,
        attempts_on_provider=2,
        max_attempts_per_provider=2,
        fallback_available=False,
    )

    assert decision == RetryDecision.STOP