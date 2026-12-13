import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _resolve_db_path(raw: str) -> str:
    if raw == ":memory:":
        return raw
    p = Path(raw)
    if p.is_absolute():
        return str(p)
    if p.parent == Path("."):
        return str(BACKEND_DIR / "data" / p.name)
    return str(BACKEND_DIR / p)


@dataclass(frozen=True)
class Settings:
    db_path: str
    checkpoint_db_path: str
    timezone: str
    clock_override: str  # demo only; empty = real clock
    gemini_api_key: str
    gemini_model: str
    gemini_fallback_model: str
    groq_api_key: str
    groq_model: str
    max_agent_steps: int = 8
    max_provider_attempts: int = 2
    model_timeout_sec: int = 30
    run_budget_sec: int = 90


def load_settings() -> Settings:
    env_file = BACKEND_DIR / ".env"
    if env_file.exists():
        load_dotenv(env_file)
    else:
        load_dotenv()
    env = os.environ.get
    db_path = _resolve_db_path(env("DB_PATH") or "warehouse.db")
    ckpt_default = ":memory:" if db_path == ":memory:" else str(Path(db_path).with_name("checkpoints.db"))
    return Settings(
        db_path=db_path,
        checkpoint_db_path=env("CHECKPOINT_DB_PATH") or ckpt_default,
        timezone=env("TIMEZONE") or "Asia/Kolkata",
        clock_override=env("CLOCK_OVERRIDE") or "",
        gemini_api_key=env("GEMINI_API_KEY") or "",
        gemini_model=env("GEMINI_MODEL") or "gemini-3.5-flash",
        gemini_fallback_model=env("GEMINI_FALLBACK_MODEL") or "gemini-3.5-flash-lite",
        groq_api_key=env("GROQ_API_KEY") or "",
        groq_model=env("GROQ_MODEL") or "openai/gpt-oss-120b",
        max_agent_steps=int(env("MAX_AGENT_STEPS") or "8"),
        max_provider_attempts=int(env("MAX_PROVIDER_ATTEMPTS") or "2"),
        model_timeout_sec=int(env("MODEL_TIMEOUT_SEC") or "30"),
        run_budget_sec=int(env("RUN_BUDGET_SEC") or "90"),
    )