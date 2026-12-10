import httpx
import pytest

from app.ai.config import ProviderSettings
from app.ai.gateway import ModelGateway, ModelGatewayError


def test_unconfigured_gateway_returns_safe_error() -> None:
    gateway = ModelGateway(
        ProviderSettings(
            gemini_api_key=None,
            gemini_model=None,
            groq_api_key=None,
            groq_model=None,
        )
    )

    with pytest.raises(
        ModelGatewayError,
        match="No AI provider is configured",
    ):
        gateway.generate("Test prompt")


def test_both_providers_unavailable_returns_safe_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="internal provider details")

    with httpx.Client(
        transport=httpx.MockTransport(handler)
    ) as client:
        gateway = ModelGateway(
            ProviderSettings(
                gemini_api_key="secret-one",
                gemini_model="test-model",
                groq_api_key="secret-two",
                groq_model="test-model",
            ),
            client=client,
        )

        with pytest.raises(ModelGatewayError) as exc:
            gateway.generate("Test prompt")

    assert "secret-one" not in str(exc.value)
    assert "secret-two" not in str(exc.value)
    assert "internal provider details" not in str(exc.value)