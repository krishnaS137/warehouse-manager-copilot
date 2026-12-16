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
    "503",
    "unavailable",
    "high demand",
    "overloaded",
    "504",
    "deadline_exceeded",
    "timeout",
    "timed out",
    "empty model response",
    "400",
    "invalid_argument",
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


def _is_connection_down(exc: Exception) -> bool:
    """Return True for unreachable local/remote endpoints so they cool down longer."""
    msg = f"{type(exc).__name__}: {exc}".lower()
    return any(m in msg for m in ("connection error", "connecterror", "getaddrinfo", "connection refused"))


def _extract_usage(msg: Any) -> dict[str, int]:
    """Extract normalized token usage counts from LangChain AIMessage metadata when present."""
    usage: dict[str, int] = {}
    meta = getattr(msg, "usage_metadata", None)
    if isinstance(meta, dict):
        for k in ("input_tokens", "output_tokens", "total_tokens"):
            val = meta.get(k)
            if isinstance(val, (int, float)):
                usage[k] = int(val)
        details = meta.get("output_token_details")
        if isinstance(details, dict) and isinstance(details.get("reasoning"), (int, float)):
            usage["reasoning_tokens"] = int(details["reasoning"])
    if not usage:
        rmeta = getattr(msg, "response_metadata", None)
        if isinstance(rmeta, dict):
            tu = rmeta.get("token_usage") or rmeta.get("usage_metadata")
            if isinstance(tu, dict):
                in_t = tu.get("prompt_tokens") or tu.get("input_tokens") or tu.get("prompt_token_count")
                out_t = tu.get("completion_tokens") or tu.get("output_tokens") or tu.get("candidates_token_count")
                tot_t = tu.get("total_tokens") or tu.get("total_token_count")
                if isinstance(in_t, (int, float)):
                    usage["input_tokens"] = int(in_t)
                if isinstance(out_t, (int, float)):
                    usage["output_tokens"] = int(out_t)
                if isinstance(tot_t, (int, float)):
                    usage["total_tokens"] = int(tot_t)
    return usage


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


def _prepare_messages_for_provider(messages: list[BaseMessage], provider: str) -> list[BaseMessage]:
    """Keep Gemini thought signatures/thinking blocks intact for Gemini; sanitize for other providers."""
    if provider != "gemini":
        return _sanitize_messages(messages)
    prepared: list[BaseMessage] = []
    for m in messages:
        if isinstance(m, SystemMessage):
            prepared.append(SystemMessage(content=extract_text(m.content)))
        elif isinstance(m, HumanMessage):
            prepared.append(HumanMessage(content=extract_text(m.content)))
        elif isinstance(m, ToolMessage):
            prepared.append(ToolMessage(content=str(m.content), tool_call_id=m.tool_call_id, name=getattr(m, "name", None)))
        elif isinstance(m, AIMessage):
            tcs = getattr(m, "tool_calls", None) or []
            raw_akw = getattr(m, "additional_kwargs", None) or {}
            akw = {k: v for k, v in raw_akw.items() if k.startswith("__gemini")}
            raw_rmeta = getattr(m, "response_metadata", None) or {}
            rmeta = {k: v for k, v in raw_rmeta.items() if k in ("model_name", "model_provider", "output_version")}
            # Preserve Gemini list content blocks (e.g. thinking/signature extras) and thought_signature kwargs
            raw_content = m.content if isinstance(m.content, list) else extract_text(m.content)
            prepared.append(
                AIMessage(
                    content=raw_content,
                    tool_calls=tcs,
                    additional_kwargs=akw,
                    response_metadata=rmeta,
                )
            )
        else:
            prepared.append(HumanMessage(content=extract_text(m.content)))
    return prepared


def _is_empty_response(out: Any) -> bool:
    """Return True if a model returned neither tool calls, invalid tool calls, nor non-empty text/structured data."""
    if out is None:
        return True
    if isinstance(out, AIMessage):
        return not (
            getattr(out, "tool_calls", None)
            or getattr(out, "invalid_tool_calls", None)
            or extract_text(out.content)
        )
    return False


class ModelGateway:
    """Bounded retry & fallback wrapper; never leaks keys or exposes internal backup notices."""

    def __init__(self, settings: Settings, providers: list[ProviderSpec] | None = None):
        self.settings = settings
        self._providers = providers if providers is not None else self._build_default_providers(settings)
        self._cooldowns: dict[tuple[str, str], float] = _PROVIDER_COOLDOWNS if providers is None else {}
        self._bound_cache: dict[tuple[Any, ...], Any] = {}

    @staticmethod
    def _build_default_providers(settings: Settings) -> list[ProviderSpec]:
        specs: list[ProviderSpec] = []
        if settings.llm_base_url and settings.llm_models:
            if ChatOpenAI is None:
                raise ImportError("langchain-openai is required when LLM_BASE_URL is configured.")
            for model_id in settings.llm_models:
                if model_id and all((s.provider, s.model_name) != ("openai_compat", model_id) for s in specs):
                    kwargs: dict[str, Any] = {
                        "model": model_id,
                        "base_url": settings.llm_base_url,
                        "api_key": settings.llm_api_key or "omniroute",
                        "temperature": 0,
                        "timeout": settings.model_timeout_sec,
                        "max_retries": 0,
                    }
                    if settings.max_output_tokens > 0:
                        kwargs["max_tokens"] = settings.max_output_tokens
                    client = ChatOpenAI(**kwargs)
                    specs.append(ProviderSpec("openai_compat", model_id, client))
        if settings.gemini_api_key:
            gem_list = settings.gemini_models or (settings.gemini_model, settings.gemini_fallback_model)
            for model_id in gem_list:
                if model_id and all((s.provider, s.model_name) != ("gemini", model_id) for s in specs):
                    # Omit temperature on Gemini 3.5+ so fixed defaults do not emit warnings
                    kwargs = {
                        "model": model_id,
                        "google_api_key": settings.gemini_api_key,
                        "timeout": settings.model_timeout_sec,
                        "max_retries": 0,
                    }
                    if settings.gemini_thinking_budget >= 0 and "flash-lite" not in model_id.lower():
                        kwargs["thinking_budget"] = settings.gemini_thinking_budget
                    if settings.max_output_tokens > 0:
                        kwargs["max_output_tokens"] = settings.max_output_tokens
                    client = ChatGoogleGenerativeAI(**kwargs)
                    specs.append(ProviderSpec("gemini", model_id, client))
        if settings.groq_api_key:
            groq_list = settings.groq_models or ((settings.groq_model,) if settings.groq_model else ())
            for model_id in groq_list:
                if model_id and all((s.provider, s.model_name) != ("groq", model_id) for s in specs):
                    kwargs = {
                        "model": model_id,
                        "api_key": settings.groq_api_key,
                        "temperature": 0,
                        "timeout": settings.model_timeout_sec,
                        "max_retries": 0,
                    }
                    if settings.max_output_tokens > 0:
                        kwargs["max_tokens"] = settings.max_output_tokens
                    if settings.groq_reasoning_effort and any(
                        tag in model_id.lower() for tag in ("gpt-oss", "qwen", "deepseek", "r1")
                    ):
                        kwargs["reasoning_effort"] = settings.groq_reasoning_effort
                    client = ChatGroq(**kwargs)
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
        usage: dict[str, int] | None = None,
    ) -> None:
        detail: dict[str, Any] = {
            "role": role,
            "provider": spec.provider,
            "model": spec.model_name,
            "outcome": outcome,
            "duration_ms": duration_ms,
        }
        if usage:
            detail.update(usage)
        if error:
            detail["error"] = error[:240]
        try:
            with transaction(conn):
                audit(conn, clock, corr_id, "AGENT", "AGENT_CALL", role, detail)
        except Exception:
            pass

    def _ordered_providers(
        self,
        preferred: tuple[str, str] | None = None,
        role: str | None = None,
    ) -> list[ProviderSpec]:
        if self.settings.provider_cooldown_sec <= 0:
            ordered = list(self._providers)
        else:
            now = time.monotonic()
            ready = [s for s in self._providers if self._cooldowns.get((s.provider, s.model_name), 0.0) <= now]
            ordered = ready if ready else sorted(self._providers, key=lambda s: self._cooldowns.get((s.provider, s.model_name), 0.0))

        # Route lightweight COORDINATOR classification to fast/lite models when configured
        if role == "COORDINATOR" and preferred is None and len(ordered) > 1:
            coord_models = self.settings.coordinator_models
            if coord_models:
                prioritized = [s for m in coord_models for s in ordered if s.model_name == m]
                if prioritized:
                    ordered = prioritized + [s for s in ordered if s not in prioritized]
            elif self.settings.gemini_fallback_model:
                fb_specs = [
                    s for s in ordered
                    if s.provider == "gemini" and s.model_name == self.settings.gemini_fallback_model
                ]
                if fb_specs:
                    first_gem_idx = next((i for i, s in enumerate(ordered) if s.provider == "gemini"), None)
                    if first_gem_idx is not None:
                        rest = [s for s in ordered if s not in fb_specs]
                        ordered = rest[:first_gem_idx] + fb_specs + rest[first_gem_idx:]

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
            elif exc is not None and _is_connection_down(exc):
                dur = max(dur, 180)
            self._cooldowns[(spec.provider, spec.model_name)] = time.monotonic() + dur

    def _run_with_fallback(
        self,
        conn: sqlite3.Connection,
        clock: Clock,
        corr_id: str,
        role: str,
        cache_key: Any,
        fn_builder: Any,
        messages: list[BaseMessage],
        deadline: float,
    ) -> Any:
        if not self._providers:
            raise ModelUnavailableError("No LLM providers configured.")

        msg_cache: dict[str, list[BaseMessage]] = {}
        last_err: Exception | None = None
        if not hasattr(self, "_sticky"):
            self._sticky: dict[tuple[str, str], tuple[str, str]] = {}
        if not hasattr(self, "_bound_cache"):
            self._bound_cache = {}
        preferred = self._sticky.get((corr_id, role))
        for spec in self._ordered_providers(preferred=preferred, role=role):
            msg_key = "gemini" if spec.provider == "gemini" else "neutral"
            provider_msgs = msg_cache.get(msg_key)
            if provider_msgs is None:
                provider_msgs = _prepare_messages_for_provider(messages, spec.provider)
                msg_cache[msg_key] = provider_msgs
            for attempt in range(max(1, self.settings.max_provider_attempts)):
                if time.monotonic() >= deadline:
                    raise ModelUnavailableError("Request run budget exceeded while calling models.")
                t0 = time.monotonic()
                try:
                    full_key = (id(spec.client), spec.provider, spec.model_name, cache_key)
                    runnable = self._bound_cache.get(full_key)
                    if runnable is None:
                        runnable = fn_builder(spec)
                        self._bound_cache[full_key] = runnable
                    out = runnable.invoke(provider_msgs)
                    if _is_empty_response(out):
                        usage = _extract_usage(out)
                        finish = (getattr(out, "response_metadata", None) or {}).get("finish_reason")
                        raise ValueError(
                            f"Empty model response (finish_reason={finish or 'unknown'}, output_tokens={usage.get('output_tokens', 0)})"
                        )
                    self._cooldowns.pop((spec.provider, spec.model_name), None)
                    self._sticky[(corr_id, role)] = (spec.provider, spec.model_name)
                    if len(self._sticky) > 200:
                        self._sticky.pop(next(iter(self._sticky)))
                    self._audit_call(
                        conn, clock, corr_id, role, spec, "OK",
                        int((time.monotonic() - t0) * 1000),
                        usage=_extract_usage(out),
                    )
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

        return self._run_with_fallback(conn, clock, corr_id, role, ("struct", schema), _build, messages, deadline)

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
        cache_key = ("tools", tuple(getattr(t, "name", str(t)) for t in tools))
        return self._run_with_fallback(
            conn, clock, corr_id, role, cache_key, lambda spec: spec.client.bind_tools(tools), messages, deadline
        )