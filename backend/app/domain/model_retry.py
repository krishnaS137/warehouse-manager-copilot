from enum import Enum


class ModelFailure(str, Enum):
    TRANSIENT = "TRANSIENT"
    RATE_LIMITED = "RATE_LIMITED"
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    INVALID_REQUEST = "INVALID_REQUEST"


class RetryDecision(str, Enum):
    RETRY_SAME_PROVIDER = "RETRY_SAME_PROVIDER"
    TRY_FALLBACK = "TRY_FALLBACK"
    STOP = "STOP"


def decide_model_retry(
    *,
    failure: ModelFailure,
    attempts_on_provider: int,
    max_attempts_per_provider: int,
    fallback_available: bool,
) -> RetryDecision:
    """
    Decide what to do after one failed provider attempt.

    The attempt count includes the call that just failed. Overall
    timeout and step budgets must also be enforced by the gateway.
    """
    if (
        isinstance(attempts_on_provider, bool)
        or not isinstance(attempts_on_provider, int)
        or attempts_on_provider < 1
    ):
        raise ValueError("Attempts must be a positive integer.")

    if (
        isinstance(max_attempts_per_provider, bool)
        or not isinstance(max_attempts_per_provider, int)
        or max_attempts_per_provider < 1
    ):
        raise ValueError(
            "Maximum attempts must be a positive integer."
        )

    if attempts_on_provider > max_attempts_per_provider:
        raise ValueError("Attempts exceed the configured maximum.")

    if failure == ModelFailure.INVALID_REQUEST:
        return RetryDecision.STOP

    if failure in {
        ModelFailure.TRANSIENT,
        ModelFailure.RATE_LIMITED,
    }:
        if attempts_on_provider < max_attempts_per_provider:
            return RetryDecision.RETRY_SAME_PROVIDER

    if fallback_available:
        return RetryDecision.TRY_FALLBACK

    return RetryDecision.STOP