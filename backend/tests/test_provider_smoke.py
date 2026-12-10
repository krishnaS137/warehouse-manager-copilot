from app.ai.gateway import ModelResult
from app.ai import provider_smoke


def test_smoke_command_uses_gateway_without_real_network(
    monkeypatch,
    capsys,
) -> None:
    class FakeGateway:
        def __init__(self, settings):
            pass

        def generate(self, prompt):
            return ModelResult(text="OK", provider="fake")

    monkeypatch.setattr(
        provider_smoke,
        "ModelGateway",
        FakeGateway,
    )

    result = provider_smoke.main()

    assert result == 0
    assert "Provider smoke test completed" in capsys.readouterr().out