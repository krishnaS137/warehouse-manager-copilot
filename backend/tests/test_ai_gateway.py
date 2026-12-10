import httpx

from app.ai.config import ProviderSettings
from app.ai.gateway import ModelGateway


def test_gateway_extracts_gemini_text() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "test-key"

        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": '{"kind":"stock_age"}'}]
                        }
                    }
                ]
            },
        )

    transport = httpx.MockTransport(handler)

    with httpx.Client(transport=transport) as client:
        gateway = ModelGateway(
            ProviderSettings(
                gemini_api_key="test-key",
                gemini_model="test-model",
                groq_api_key=None,
                groq_model=None,
            ),
            client=client,
        )

        result = gateway.generate("Test prompt")

    assert result.provider == "gemini"
    assert result.text == '{"kind":"stock_age"}'


def test_gateway_falls_back_to_groq() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)

        if request.url.host == "generativelanguage.googleapis.com":
            return httpx.Response(429)

        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": '{"kind":"clarify"}'}}
                ]
            },
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler)
    ) as client:
        gateway = ModelGateway(
            ProviderSettings(
                gemini_api_key="gemini-test-key",
                gemini_model="test-model",
                groq_api_key="groq-test-key",
                groq_model="test-model",
            ),
            client=client,
        )

        result = gateway.generate("Test prompt")

    assert result.provider == "groq"
    assert calls == [
        "generativelanguage.googleapis.com",
        "api.groq.com",
    ]