from pathlib import Path
from typing import Any

from app.ai.coordinator import build_coordinator
from app.ai.gateway import ModelGateway
from app.services.stock_age_reader import create_stock_age_reader


def run_read_only_assistant(
    *,
    database_path: str | Path,
    gateway: ModelGateway,
    message: str,
) -> dict[str, Any]:
    """
    Run the current read-only assistant slice.

    This is not the full conversation service. It does not store
    transcript history, resolve displayed-list references, enforce
    preview locks or execute actions.
    """
    if not isinstance(message, str) or not message.strip():
        raise ValueError("Message cannot be empty.")

    reader = create_stock_age_reader(database_path)

    graph = build_coordinator(
        gateway=gateway,
        stock_age_reader=reader,
    )

    state = graph.invoke({"message": message})
    return state["response"]