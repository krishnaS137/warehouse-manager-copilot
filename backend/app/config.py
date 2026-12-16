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


def _parse_csv(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    items: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if cleaned and cleaned not in items:
            items.append(cleaned)
    return tuple(items)


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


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
    model_timeout_sec: int = 20
    run_budget_sec: int = 120
    gemini_models: tuple[str, ...] = ()
    groq_models: tuple[str, ...] = ()
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_models: tuple[str, ...] = ()
    provider_cooldown_sec: int = 60
    gemini_thinking_budget: int = 0
    groq_reasoning_effort: str = "low"
    max_output_tokens: int = 1024
    coordinator_models: tuple[str, ...] = ()
    enable_fast_router: bool = True
    compact_tool_outputs: bool = True


def load_settings() -> Settings:
    env_file = BACKEND_DIR / ".env"
    if env_file.exists():
        load_dotenv(env_file)
    else:
        load_dotenv()
    env = os.environ.get
    db_path = _resolve_db_path(env("DB_PATH") or "warehouse.db")
    ckpt_default = ":memory:" if db_path == ":memory:" else str(Path(db_path).with_name("checkpoints.db"))

    raw_gemini_model = _parse_csv(env("GEMINI_MODEL"))
    gemini_models = _parse_csv(env("GEMINI_MODELS"))
    if not gemini_models and len(raw_gemini_model) > 1:
        gemini_models = raw_gemini_model
    gemini_model = raw_gemini_model[0] if raw_gemini_model else (gemini_models[0] if gemini_models else "gemini-3.5-flash")
    gemini_fallback_model = env("GEMINI_FALLBACK_MODEL") or (
        gemini_models[1] if len(gemini_models) > 1 else "gemini-3.5-flash-lite"
    )
    if not gemini_models:
        gemini_models = tuple(dict.fromkeys(m for m in (gemini_model, gemini_fallback_model) if m))

    raw_groq_model = _parse_csv(env("GROQ_MODEL"))
    groq_models = _parse_csv(env("GROQ_MODELS"))
    if not groq_models and len(raw_groq_model) > 1:
        groq_models = raw_groq_model
    groq_model = raw_groq_model[0] if raw_groq_model else (groq_models[0] if groq_models else "openai/gpt-oss-120b")
    if not groq_models:
        groq_models = (groq_model,) if groq_model else ()

    llm_models = _parse_csv(env("LLM_MODELS") or env("LLM_MODEL"))
    coordinator_models = _parse_csv(env("COORDINATOR_MODELS") or env("COORDINATOR_MODEL"))

    return Settings(
        db_path=db_path,
        checkpoint_db_path=env("CHECKPOINT_DB_PATH") or ckpt_default,
        timezone=env("TIMEZONE") or "Asia/Kolkata",
        clock_override=env("CLOCK_OVERRIDE") or "",
        gemini_api_key=env("GEMINI_API_KEY") or "",
        gemini_model=gemini_model,
        gemini_fallback_model=gemini_fallback_model,
        groq_api_key=env("GROQ_API_KEY") or "",
        groq_model=groq_model,
        max_agent_steps=int(env("MAX_AGENT_STEPS") or "8"),
        max_provider_attempts=int(env("MAX_PROVIDER_ATTEMPTS") or "2"),
        model_timeout_sec=int(env("MODEL_TIMEOUT_SEC") or "20"),
        run_budget_sec=int(env("RUN_BUDGET_SEC") or "120"),
        gemini_models=gemini_models,
        groq_models=groq_models,
        llm_base_url=(env("LLM_BASE_URL") or "").strip(),
        llm_api_key=(env("LLM_API_KEY") or "").strip(),
        llm_models=llm_models,
        provider_cooldown_sec=int(env("PROVIDER_COOLDOWN_SEC") or "60"),
        gemini_thinking_budget=int(env("GEMINI_THINKING_BUDGET") or "0"),
        groq_reasoning_effort=(env("GROQ_REASONING_EFFORT") or "low").strip(),
        max_output_tokens=int(env("LLM_MAX_OUTPUT_TOKENS") or "1024"),
        coordinator_models=coordinator_models,
        enable_fast_router=_parse_bool(env("ENABLE_FAST_ROUTER"), True),
        compact_tool_outputs=_parse_bool(env("COMPACT_TOOL_OUTPUTS"), True),
    )