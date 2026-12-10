import os
from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderSettings:
    gemini_api_key: str | None
    gemini_model: str | None
    groq_api_key: str | None
    groq_model: str | None

    model_timeout_seconds: float = 30.0
    request_budget_seconds: float = 90.0
    max_attempts_per_provider: int = 2


def _optional_env(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None


def load_provider_settings() -> ProviderSettings:
    """
    Load provider configuration from the process environment.

    Model IDs are deliberately not guessed here. They must be set to
    models available to your accounts and verified for the free tier.
    """
    return ProviderSettings(
        gemini_api_key=_optional_env("GEMINI_API_KEY"),
        gemini_model=_optional_env("GEMINI_MODEL"),
        groq_api_key=_optional_env("GROQ_API_KEY"),
        groq_model=_optional_env("GROQ_MODEL"),
    )