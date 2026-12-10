from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.core.config import load_settings


def get_database_path() -> Path:
    """Read the configured database path for the current request."""
    return load_settings().database_path


def new_id(prefix: str) -> str:
    """Generate a server-owned opaque identifier."""
    return f"{prefix}-{uuid4().hex}"


def utc_now_text() -> str:
    """Return the current UTC instant as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()