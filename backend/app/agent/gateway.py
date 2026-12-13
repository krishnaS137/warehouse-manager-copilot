"""Model gateway: Gemini primary -> Gemini lite -> Groq fallback with bounded retries and audit."""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Protocol

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from pydantic import BaseModel

from app.clock import Clock
from app.config import Settings
from app.db import audit, transaction


class ModelUnavailableError(RuntimeError):
    """Raised when every configured free-tier provider fails or exhausts budget."""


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

    @staticmethod
    def _build_default_providers(settings: Settings) -> list[ProviderSpec]:
        specs: list[ProviderSpec] = []
        if settings.gemini_api_key:
            for model_id in (settings.gemini_model, settings.gemini_fallback_model):
                if model_id and all(s.model_name != model_id for s in specs):
                    # Omit temperature on Gemini 3.5 so fixed defaults do not emit warnings
                    client = ChatGoogleGenerativeAI(
                        model=model_id,
                        google_api_key=settings.gemini_api_key,
                        timeout=settings.model_timeout_sec,
                        max_retries=0,
                    )
                    specs.append(ProviderSpec("gemini", model_id, client))
        if settings.groq_api_key and settings.groq_model:
            client = ChatGroq(
                model=settings.groq_model,
                api_key=settings.groq_api_key,
                temperature=0,
                timeout=settings.model_timeout_sec,
                max_retries=0,
            )
            specs.append(ProviderSpec("groq", settings.groq_model, client))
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
        for spec in self._providers:
            for attempt in range(self.settings.max_provider_attempts):
                if time.monotonic() >= deadline:
                    raise ModelUnavailableError("Request run budget exceeded while calling models.")
                t0 = time.monotonic()
                try:
                    runnable = fn_builder(spec.client)
                    out = runnable.invoke(neutral)
                    self._audit_call(conn, clock, corr_id, role, spec, "OK", int((time.monotonic() - t0) * 1000))
                    return out
                except Exception as exc:
                    last_err = exc
                    self._audit_call(conn, clock, corr_id, role, spec, "ERROR", int((time.monotonic() - t0) * 1000), str(exc))
                    if attempt + 1 < self.settings.max_provider_attempts:
                        sleep_s = min(1.0 * (attempt + 1), max(0.0, deadline - time.monotonic()))
                        if sleep_s > 0:
                            time.sleep(sleep_s)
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
        return self._run_with_fallback(
            conn, clock, corr_id, role, lambda c: c.with_structured_output(schema), messages, deadline
        )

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
            conn, clock, corr_id, role, lambda c: c.bind_tools(tools), messages, deadline
        )