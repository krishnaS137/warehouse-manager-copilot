"""Model gateway: optional OpenAI-compatible/OmniRoute -> Gemini list -> Groq list with fail-fast, cooldown, and audit."""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Protocol

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from pydantic import BaseModel

try:
    from langchain_openai import ChatOpenAI
except ImportError:  # pragma: no cover - optional when only direct Gemini/Groq providers are used
    ChatOpenAI = None  # type: ignore[assignment]

from app.clock import Clock
from app.config import Settings
from app.db import audit, transaction

_PROVIDER_COOLDOWNS: dict[tuple[str, str], float] = {}

_NON_RETRYABLE_MARKERS = (
    "429",
    "resource_exhausted",
    "rate limit",
    "rate_limit",
    "quota",
    "504",
    "deadline_exceeded",
    "timeout",
    "timed out",
    "401",
    "403",
    "404",
    "not found",
    "not_found",
    "permission",
    "authentication",
    "api key",
    "connection error",
    "connecterror",
    "getaddrinfo",
)


def clear_provider_cooldowns() -> None:
    """Reset the shared in-process provider cooldown table (useful in tests)."""
    _PROVIDER_COOLDOWNS.clear()


def _is_quota_exhausted(exc: Exception) -> bool:
    """Return True for hard quota exhaustion (use a longer cooldown than transient blips)."""
    msg = f"{type(exc).__name__}: {exc}".lower()
    return "resource_exhausted" in msg or "exceeded your current quota" in msg


def _is_non_retryable(exc: Exception) -> bool:
    """Return True when retrying the exact same model immediately would waste quota or time."""
    msg = f"{type(exc).__name__}: {exc}".lower()
    return any(marker in msg for marker in _NON_RETRYABLE_MARKERS)


class ModelUnavailableError(RuntimeError):
    """Raised when every configured provider fails or exhausts budget."""


class ChatModelLike(Protocol):
    def invoke(self, messages: list[BaseMessage]) -> AIMessage: ...
    def with_structured_output(self, schema: type[BaseModel]) -> Any: ...
    def bind_tools(self, tools: list[Any]) -> Any: ...


@dataclass(frozen=True)
class ProviderSpec:
    provider: str
    model_name: str
    client: Any


def extract_text(content: Any) -> str:
    """Extract plain text from either a string or Gemini/LangChain content-block list."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "\n".join(p for p in parts if p).strip()
    return str(content).strip()


def _sanitize_messages(messages: list[BaseMessage]) -> list[BaseMessage]:
    """Rebuild provider-neutral LangChain messages so Gemini <-> Groq fallback is portable."""
    clean: list[BaseMessage] = []
    for m in messages:
        if isinstance(m, SystemMessage):
            clean.append(SystemMessage(content=extract_text(m.content)))
        elif isinstance(m, HumanMessage):
            clean.append(HumanMessage(content=extract_text(m.content)))
        elif isinstance(m, ToolMessage):
            clean.append(ToolMessage(content=str(m.content), tool_call_id=m.tool_call_id, name=getattr(m, "name", None)))
        elif isinstance(m, AIMessage):
            tcs = getattr(m, "tool_calls", None) or []
            clean.append(AIMessage(content=extract_text(m.content), tool_calls=tcs))
        else:
            clean.append(HumanMessage(content=extract_text(m.content)))
    return clean


class ModelGateway:
    """Bounded retry & fallback wrapper; never leaks keys or exposes internal backup notices."""

    def __init__(self, settings: Settings, providers: list[ProviderSpec] | None = None):
        self.settings = settings
        self._providers = providers if providers is not None else self._build_default_providers(settings)
        self._cooldowns: dict[tuple[str, str], float] = _PROVIDER_COOLDOWNS if providers is None else {}

    @staticmethod
    def _build_default_providers(settings: Settings) -> list[ProviderSpec]:
        specs: list[ProviderSpec] = []
        if settings.llm_base_url and settings.llm_models:
            if ChatOpenAI is None:
                raise ImportError("langchain-openai is required when LLM_BASE_URL is configured.")
            for model_id in settings.llm_models:
                if model_id and all((s.provider, s.model_name) != ("openai_compat", model_id) for s in specs):
                    client = ChatOpenAI(
                        model=model_id,
                        base_url=settings.llm_base_url,
                        api_key=settings.llm_api_key or "omniroute",
                        temperature=0,
                        timeout=settings.model_timeout_sec,
                        max_retries=0,
                    )
                    specs.append(ProviderSpec("openai_compat", model_id, client))
        if settings.gemini_api_key:
            gem_list = settings.gemini_models or (settings.gemini_model, settings.gemini_fallback_model)
            for model_id in gem_list:
                if model_id and all((s.provider, s.model_name) != ("gemini", model_id) for s in specs):
                    # Omit temperature on Gemini 3.5+ so fixed defaults do not emit warnings
                    client = ChatGoogleGenerativeAI(
                        model=model_id,
                        google_api_key=settings.gemini_api_key,
                        timeout=settings.model_timeout_sec,
                        max_retries=0,
                    )
                    specs.append(ProviderSpec("gemini", model_id, client))
        if settings.groq_api_key:
            groq_list = settings.groq_models or ((settings.groq_model,) if settings.groq_model else ())
            for model_id in groq_list:
                if model_id and all((s.provider, s.model_name) != ("groq", model_id) for s in specs):
                    client = ChatGroq(
                        model=model_id,
                        api_key=settings.groq_api_key,
                        temperature=0,
                        timeout=settings.model_timeout_sec,
                        max_retries=0,
                    )
                    specs.append(ProviderSpec("groq", model_id, client))
        return specs

    def _audit_call(
        self,
        conn: sqlite3.Connection,
        clock: Clock,
        corr_id: str,
        role: str,
        spec: ProviderSpec,
        outcome: str,
        duration_ms: int,
        error: str | None = None,
    ) -> None:
        detail = {"role": role, "provider": spec.provider, "model": spec.model_name, "outcome": outcome, "duration_ms": duration_ms}
        if error:
            detail["error"] = error[:240]
        try:
            with transaction(conn):
                audit(conn, clock, corr_id, "AGENT", "AGENT_CALL", role, detail)
        except Exception:
            pass

    def _ordered_providers(self, preferred: tuple[str, str] | None = None) -> list[ProviderSpec]:
        if self.settings.provider_cooldown_sec <= 0:
            ordered = list(self._providers)
        else:
            now = time.monotonic()
            ready = [s for s in self._providers if self._cooldowns.get((s.provider, s.model_name), 0.0) <= now]
            ordered = ready if ready else sorted(self._providers, key=lambda s: self._cooldowns.get((s.provider, s.model_name), 0.0))
        if preferred is not None:
            pref_matches = [s for s in ordered if (s.provider, s.model_name) == preferred]
            if pref_matches:
                return pref_matches + [s for s in ordered if (s.provider, s.model_name) != preferred]
        return ordered

    def _mark_cooldown(self, spec: ProviderSpec, exc: Exception | None = None) -> None:
        if self.settings.provider_cooldown_sec > 0:
            dur = self.settings.provider_cooldown_sec
            if exc is not None and _is_quota_exhausted(exc):
                dur = max(dur, 300)
            self._cooldowns[(spec.provider, spec.model_name)] = time.monotonic() + dur

    def _run_with_fallback(
        self,
        conn: sqlite3.Connection,
        clock: Clock,
        corr_id: str,
        role: str,
        fn_builder: Any,
        messages: list[BaseMessage],
        deadline: float,
    ) -> Any:
        if not self._providers:
            raise ModelUnavailableError("No LLM providers configured.")

        neutral = _sanitize_messages(messages)
        last_err: Exception | None = None
        if not hasattr(self, "_sticky"):
            self._sticky: dict[tuple[str, str], tuple[str, str]] = {}
        preferred = self._sticky.get((corr_id, role))
        for spec in self._ordered_providers(preferred=preferred):
            for attempt in range(max(1, self.settings.max_provider_attempts)):
                if time.monotonic() >= deadline:
                    raise ModelUnavailableError("Request run budget exceeded while calling models.")
                t0 = time.monotonic()
                try:
                    runnable = fn_builder(spec)
                    out = runnable.invoke(neutral)
                    self._cooldowns.pop((spec.provider, spec.model_name), None)
                    self._sticky[(corr_id, role)] = (spec.provider, spec.model_name)
                    if len(self._sticky) > 200:
                        self._sticky.pop(next(iter(self._sticky)))
                    self._audit_call(conn, clock, corr_id, role, spec, "OK", int((time.monotonic() - t0) * 1000))
                    return out
                except Exception as exc:
                    last_err = exc
                    self._audit_call(conn, clock, corr_id, role, spec, "ERROR", int((time.monotonic() - t0) * 1000), str(exc))
                    if _is_non_retryable(exc):
                        self._mark_cooldown(spec, exc)
                        break
                    if attempt + 1 < self.settings.max_provider_attempts:
                        sleep_s = min(1.0 * (attempt + 1), max(0.0, deadline - time.monotonic()))
                        if sleep_s > 0:
                            time.sleep(sleep_s)
                    else:
                        self._mark_cooldown(spec, exc)
        raise ModelUnavailableError(f"All AI providers are currently unavailable ({type(last_err).__name__}).")

    def invoke_structured(
        self,
        conn: sqlite3.Connection,
        clock: Clock,
        corr_id: str,
        role: str,
        schema: type[BaseModel],
        messages: list[BaseMessage],
        deadline: float,
    ) -> BaseModel:
        def _build(spec: ProviderSpec) -> Any:
            if spec.provider == "openai_compat":
                try:
                    return spec.client.with_structured_output(schema, method="function_calling")
                except TypeError:
                    return spec.client.with_structured_output(schema)
            return spec.client.with_structured_output(schema)

        return self._run_with_fallback(conn, clock, corr_id, role, _build, messages, deadline)

    def invoke_with_tools(
        self,
        conn: sqlite3.Connection,
        clock: Clock,
        corr_id: str,
        role: str,
        tools: list[Any],
        messages: list[BaseMessage],
        deadline: float,
    ) -> AIMessage:
        return self._run_with_fallback(
            conn, clock, corr_id, role, lambda spec: spec.client.bind_tools(tools), messages, deadline
        )