"""The model layer: Gemini first, Groq as the free fallback, behind a tiny interface the agents depend on.
Agents never import a provider. Tests plug in a scripted fake with the same two methods."""
from typing import Protocol

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel

from app.config import Settings


class LLMUnavailable(Exception):
    """No configured model could answer (both providers failed, or none is configured)."""


class LLM(Protocol):
    def structured(self, schema: type[BaseModel], messages: list) -> BaseModel: ...
    def step(self, tools: list, messages: list) -> AIMessage: ...


class ChatLLM:
    """models: [(chat model, structured-output method or None)] in priority order. .with_fallbacks() moves to the next one on any error."""

    def __init__(self, models: list):
        self.models = models

    def _chain(self, build):
        runnables = [build(m, method) for m, method in self.models]
        return runnables[0].with_fallbacks(runnables[1:]) if len(runnables) > 1 else runnables[0]

    def structured(self, schema, messages):
        def check(out):
            if not isinstance(out, schema):
                raise ValueError("model did not return the requested structure")
            return out
        build = lambda m, method: m.with_structured_output(schema, **({"method": method} if method else {})) | RunnableLambda(check)
        return self._invoke(build, messages)

    def step(self, tools, messages):
        specs = [t.spec() for t in tools]

        def check(out):
            if not out.content and not out.tool_calls:
                raise ValueError("model returned nothing")
            return out
        return self._invoke(lambda m, _: m.bind_tools(specs) | RunnableLambda(check), messages)

    def _invoke(self, build, messages):
        try:
            return self._chain(build).invoke(messages)
        except Exception as e:                                   # provider errors can quote URLs: keep only the type name
            raise LLMUnavailable(f"model call failed ({type(e).__name__})") from e


def build_llm(s: Settings) -> ChatLLM:
    models = []
    if s.gemini_api_key and s.gemini_model:
        from langchain_google_genai import ChatGoogleGenerativeAI
        # No temperature: Google recommends the default for Gemini 3 models. 30 s timeout, one retry (NFR-6 budget).
        models.append((ChatGoogleGenerativeAI(model=s.gemini_model, google_api_key=s.gemini_api_key, timeout=30, max_retries=1), None))
    if s.groq_api_key and s.groq_model:
        from langchain_groq import ChatGroq
        models.append((ChatGroq(model=s.groq_model, api_key=s.groq_api_key, temperature=0, timeout=30, max_retries=1), "function_calling"))
    if not models:
        raise LLMUnavailable("no model is configured: set GEMINI_API_KEY/GEMINI_MODEL or GROQ_API_KEY/GROQ_MODEL in .env")
    return ChatLLM(models)