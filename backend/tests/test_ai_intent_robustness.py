import pytest

from app.ai.coordinator import build_coordinator
from app.ai.gateway import ModelGatewayError, ModelResult
from app.ai.intent import InvalidIntentError, parse_intent


@pytest.mark.parametrize(
    "text",
    [
        '{"kind": ["stock_age"]}',
        '{"kind": {"name": "stock_age"}}',
        '{"kind": null}',
        '{"kind": 42}',
    ],
)
def test_non_string_intent_kind_is_rejected(text: str) -> None:
    with pytest.raises(InvalidIntentError):
        parse_intent(text)


def test_invalid_model_intent_requests_clarification() -> None:
    class FakeGateway:
        def generate(self, prompt: str) -> ModelResult:
            return ModelResult(
                text='{"kind": ["stock_age"]}',
                provider="fake",
            )

    calls = []

    def reader(sku_id, bin_id):
        calls.append((sku_id, bin_id))
        return {}

    graph = build_coordinator(
        gateway=FakeGateway(),
        stock_age_reader=reader,
    )

    result = graph.invoke({"message": "Show stock age"})

    assert calls == []
    assert result["response"]["status"] == "clarify"


def test_provider_failure_is_reported_as_unavailable() -> None:
    class FailingGateway:
        def generate(self, prompt: str) -> ModelResult:
            raise ModelGatewayError("Provider unavailable.")

    calls = []

    def reader(sku_id, bin_id):
        calls.append((sku_id, bin_id))
        return {}

    graph = build_coordinator(
        gateway=FailingGateway(),
        stock_age_reader=reader,
    )

    result = graph.invoke({"message": "Show stock age"})

    assert calls == []
    assert result["response"]["status"] == "unavailable"