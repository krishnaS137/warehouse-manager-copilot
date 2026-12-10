from app.ai.config import load_provider_settings
from app.ai.gateway import ModelGateway, ModelGatewayError


def main() -> int:
    gateway = ModelGateway(load_provider_settings())

    try:
        result = gateway.generate(
            "Reply with the single word: OK"
        )
    except ModelGatewayError as exc:
        print(f"Provider smoke test failed: {exc}")
        return 1

    # This is a developer diagnostic, not the manager-facing UI.
    print(f"Provider responded: {result.provider}")
    print("Provider smoke test completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())