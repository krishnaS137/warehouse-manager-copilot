from app.ai.gateway import ModelResult
from app.services.chat_assistant import run_read_only_assistant


class FakeGateway:
    def __init__(self, text: str):
        self.text = text

    def generate(self, prompt: str) -> ModelResult:
        return ModelResult(text=self.text, provider="fake")


def test_assistant_connects_graph_to_real_test_database(
    stock_age_environment,
) -> None:
    _, database_path = stock_age_environment

    result = run_read_only_assistant(
        database_path=database_path,
        gateway=FakeGateway(
            '{"kind":"stock_age","sku_id":"SKU-01","bin_id":null}'
        ),
        message="Show expiry for SKU-01",
    )

    assert result["kind"] == "insight"
    assert result["data"]["capability"] == "INS-06"
    assert len(result["data"]["items"]) == 2


def test_assistant_clarifies_invented_filter(
    stock_age_environment,
) -> None:
    _, database_path = stock_age_environment

    result = run_read_only_assistant(
        database_path=database_path,
        gateway=FakeGateway(
            '{"kind":"stock_age","sku_id":"SKU-01","bin_id":null}'
        ),
        message="Show stock expiry",
    )

    assert result["status"] == "clarify"
    assert result["kind"] == "message"