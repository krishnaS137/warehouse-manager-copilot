import argparse
import json

from app.ai.config import load_provider_settings
from app.ai.gateway import ModelGateway
from app.core.config import load_settings
from app.services.chat_assistant import run_read_only_assistant


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the read-only stock-age assistant demo."
    )

    parser.add_argument(
        "message",
        help="A fictional warehouse question.",
    )

    args = parser.parse_args()

    settings = load_settings()

    if not settings.database_path.is_file():
        print("Database not found. Initialize it before running the demo.")
        return 1

    result = run_read_only_assistant(
        database_path=settings.database_path,
        gateway=ModelGateway(load_provider_settings()),
        message=args.message,
    )

    print(json.dumps(result, indent=2, ensure_ascii=False))

    if result.get("status") == "unavailable":
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())