from app.ai.gateway import ModelResult
from app.services.chat_assistant import run_read_only_assistant


class FakeGateway:
    def generate(self, prompt: str) -> ModelResult:
        return ModelResult(
            text=(
                '{"kind":"stock_age",'
                '"sku_id":"SKU-01",'
                '"bin_id":null}'
            ),
            provider="fake",
        )


def test_coordinator_uses_shared_stock_age_tool(
    stock_age_environment,
) -> None:
    _, database_path = stock_age_environment

    result = run_read_only_assistant(
        database_path=database_path,
        gateway=FakeGateway(),
        message="Show expiry for SKU-01",
    )

    assert result["kind"] == "insight"
    assert result["data"]["capability"] == "INS-06"
    assert len(result["data"]["items"]) == 2