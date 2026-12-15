from dataclasses import dataclass
from typing import Any

from app.clock import Clock


@dataclass
class Deps:
    """Everything a graph node needs for one request. Built fresh per request, so nothing live is stored in a checkpoint."""
    conn: Any
    clock: Clock
    llm: Any
    conversation_id: str
    correlation_id: str