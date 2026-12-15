import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    db_path: str
    timezone: str
    clock_override: str  # demo only; empty = real clock
    gemini_api_key: str
    gemini_model: str
    groq_api_key: str
    groq_model: str
    checkpoint_path: str


def load_settings() -> Settings:
    load_dotenv()
    env = os.environ.get
    return Settings(
        db_path=env("DB_PATH", "warehouse.db"),
        timezone=env("TIMEZONE", "Asia/Kolkata"),
        clock_override=env("CLOCK_OVERRIDE", ""),
        gemini_api_key=env("GEMINI_API_KEY", ""),
        gemini_model=env("GEMINI_MODEL") or "gemini-3.8-flash",
        groq_api_key=env("GROQ_API_KEY", ""),
        groq_model=env("GROQ_MODEL") or "llama-3.3-70b-versatile",
        checkpoint_path=env("CHECKPOINT_PATH", "checkpoints.db"),
    )