import re
import time
from dataclasses import dataclass

import httpx

from app.ai.config import ProviderSettings


MODEL_NAME_PATTERN = re.compile(r"^[A-Za-z0-9._/-]+$")


class ModelGatewayError(RuntimeError):
    """A safe error that does not expose provider secrets."""


@dataclass(frozen=True)
class ModelResult:
    text: str

    # Diagnostic information for the application. Do not automatically
    # display this to the manager in the normal UI.
    provider: str


@dataclass(frozen=True)
class _Provider:
    name: str
    api_key: str
    model: str


class ModelGateway:
    def __init__(
        self,
        settings: ProviderSettings,
        *,
        client: httpx.Client | None = None,
    ) -> None:
        self.settings = settings
        self.client = client

    def _configured_providers(self) -> list[_Provider]:
        providers: list[_Provider] = []

        if (
            self.settings.gemini_api_key
            and self.settings.gemini_model
        ):
            providers.append(
                _Provider(
                    name="gemini",
                    api_key=self.settings.gemini_api_key,
                    model=self.settings.gemini_model,
                )
            )

        if self.settings.groq_api_key and self.settings.groq_model:
            providers.append(
                _Provider(
                    name="groq",
                    api_key=self.settings.groq_api_key,
                    model=self.settings.groq_model,
                )
            )

        for provider in providers:
            if not MODEL_NAME_PATTERN.fullmatch(provider.model):
                raise ModelGatewayError(
                    "A configured model name is invalid."
                )

        return providers

    def generate(self, prompt: str) -> ModelResult:
        """
        Generate text using Gemini first and Groq as fallback.

        This method never executes tools or performs warehouse writes.
        """
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("Prompt cannot be empty.")

        providers = self._configured_providers()

        if not providers:
            raise ModelGatewayError(
                "No AI provider is configured."
            )

        if (
            self.settings.max_attempts_per_provider < 1
            or self.settings.model_timeout_seconds <= 0
            or self.settings.request_budget_seconds <= 0
        ):
            raise ValueError("Invalid model gateway budget.")

        deadline = (
            time.monotonic()
            + self.settings.request_budget_seconds
        )

        # An injected client is useful for tests. Otherwise, create and
        # close a client for this request.
        if self.client is not None:
            return self._run(providers, prompt, deadline, self.client)

        with httpx.Client() as client:
            return self._run(providers, prompt, deadline, client)

    def _run(
        self,
        providers: list[_Provider],
        prompt: str,
        deadline: float,
        client: httpx.Client,
    ) -> ModelResult:
        for provider in providers:
            for attempt in range(
                1,
                self.settings.max_attempts_per_provider + 1,
            ):
                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    raise ModelGatewayError(
                        "The AI request exceeded its time budget."
                    )

                timeout = min(
                    self.settings.model_timeout_seconds,
                    remaining,
                )

                try:
                    response = self._request(
                        client=client,
                        provider=provider,
                        prompt=prompt,
                        timeout=timeout,
                    )
                except httpx.RequestError:
                    if attempt < self.settings.max_attempts_per_provider:
                        continue
                    break

                if response.status_code == 200:
                    try:
                        text = self._extract_text(provider, response)
                    except (ValueError, KeyError, IndexError, TypeError):
                        # A malformed provider response can trigger
                        # fallback, but never an unbounded retry loop.
                        break

                    return ModelResult(
                        text=text,
                        provider=provider.name,
                    )

                if response.status_code == 400:
                    # Do not hide a bad request by repeatedly trying it.
                    raise ModelGatewayError(
                        "The AI request could not be processed."
                    )

                if response.status_code == 429:
                    # Switch provider rather than immediately retrying
                    # and ignoring a possible Retry-After header.
                    break

                if response.status_code in {401, 403}:
                    # A configured provider may be unavailable because
                    # of credentials or access; try the next provider.
                    break

                if 500 <= response.status_code <= 599:
                    if attempt < self.settings.max_attempts_per_provider:
                        continue
                    break

                raise ModelGatewayError(
                    "The AI request could not be processed."
                )

        raise ModelGatewayError(
            "AI assistance is currently unavailable."
        )

    @staticmethod
    def _request(
        *,
        client: httpx.Client,
        provider: _Provider,
        prompt: str,
        timeout: float,
    ) -> httpx.Response:
        if provider.name == "gemini":
            return client.post(
                (
                    "https://generativelanguage.googleapis.com"
                    f"/v1beta/models/{provider.model}:generateContent"
                ),
                headers={"x-goog-api-key": provider.api_key},
                json={
                    "contents": [
                        {
                            "role": "user",
                            "parts": [{"text": prompt}],
                        }
                    ]
                },
                timeout=timeout,
            )

        return client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {provider.api_key}",
            },
            json={
                "model": provider.model,
                "messages": [
                    {"role": "user", "content": prompt}
                ],
            },
            timeout=timeout,
        )

    @staticmethod
    def _extract_text(
        provider: _Provider,
        response: httpx.Response,
    ) -> str:
        data = response.json()

        if provider.name == "gemini":
            text = data["candidates"][0]["content"]["parts"][0]["text"]
        else:
            text = data["choices"][0]["message"]["content"]

        if not isinstance(text, str) or not text.strip():
            raise ValueError("Provider returned empty text.")

        return text