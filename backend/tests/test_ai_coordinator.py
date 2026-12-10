from app.ai.coordinator import build_coordinator
from app.ai.gateway import ModelResult


class FakeGateway:
    def __init__(self, text: str):
        self.text = text

    def generate(self, prompt: str) -> ModelResult:
        return ModelResult(text=self.text, provider="fake")


def test_stock_age_intent_calls_read_only_reader() -> None:
    calls = []

    def reader(sku_id, bin_id):
        calls.append((sku_id, bin_id))
        return {"capability": "INS-06", "items": []}

    graph = build_coordinator(
        gateway=FakeGateway(
            '{"kind":"stock_age","sku_id":"SKU-01","bin_id":null}'
        ),
        stock_age_reader=reader,
    )

    result = graph.invoke({"message": "Show expiry for SKU-01"})

    assert calls == [("SKU-01", None)]
    assert result["response"]["data"]["capability"] == "INS-06"


def test_unsupported_request_does_not_call_reader() -> None:
    calls = []

    def reader(sku_id, bin_id):
        calls.append((sku_id, bin_id))
        return {}

    graph = build_coordinator(
        gateway=FakeGateway('{"kind":"unsupported"}'),
        stock_age_reader=reader,
    )

    result = graph.invoke({"message": "Create a picking task"})

    assert calls == []
    assert result["response"]["status"] == "unsupported"


def test_invalid_model_output_does_not_call_reader() -> None:
    calls = []

    def reader(sku_id, bin_id):
        calls.append((sku_id, bin_id))
        return {}

    graph = build_coordinator(
        gateway=FakeGateway("not valid json"),
        stock_age_reader=reader,
    )

    result = graph.invoke({"message": "Show stock age"})

    assert calls == []
    assert result["response"]["status"] == "unavailable"