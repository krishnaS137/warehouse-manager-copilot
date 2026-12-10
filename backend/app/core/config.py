import os
from dataclasses import dataclass
from pathlib import Path


# The backend folder, regardless of where a command is run from.
BACKEND_DIR = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    """Application settings needed by the backend."""

    database_path: Path


def load_settings() -> Settings:
    """
    Load settings from environment variables.

    A relative database path is interpreted relative to the backend folder.
    """
    configured_path = os.getenv(
        "WAREHOUSE_DB_PATH",
        "data/warehouse.db",
    ).strip()

    if not configured_path:
        raise ValueError("WAREHOUSE_DB_PATH cannot be empty.")

    database_path = Path(configured_path)

    if not database_path.is_absolute():
        database_path = BACKEND_DIR / database_path

    return Settings(database_path=database_path.resolve())