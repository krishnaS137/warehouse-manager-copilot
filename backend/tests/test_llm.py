"""Offline checks of the real model wrappers: no network, no keys. They prove our schemas and settings are accepted by both providers' libraries."""
import pytest

from app.agents.coordinator import Route
from app.agents.tools import insight_tools, lookup_tools, prepare_tools
from app.config import Settings
from app.deps import Deps
from app.llm import ChatLLM, LLMUnavailable, build_llm


def settings(**kw):
    base = dict(db_path=":memory:", timezone="Asia/Kolkata", clock_override="", gemini_api_key="dummy-g", gemini_model="gemini-test",
                groq_api_key="dummy-q", groq_model="groq-test", checkpoint_path=":memory:")
    return Settings(**{**base, **kw})


def test_both_providers_are_built_in_priority_order():
    llm = build_llm(settings())
    assert isinstance(llm, ChatLLM) and [type(m).__name__ for m, _ in llm.models] == ["ChatGoogleGenerativeAI", "ChatGroq"]


def test_no_key_means_no_model_and_a_clear_message():
    with pytest.raises(LLMUnavailable, match="no model is configured"):
        build_llm(settings(gemini_api_key="", groq_api_key=""))
    assert len(build_llm(settings(gemini_api_key="")).models) == 1                 # Groq alone still works


def test_tool_and_structured_schemas_are_accepted_by_both_provider_libraries():
    deps = Deps(None, None, None, "c", "k")
    specs = [t.spec() for t in insight_tools(deps) + lookup_tools(deps) + prepare_tools(deps)]
    for model, method in build_llm(settings()).models:
        model.bind_tools(specs)
        model.with_structured_output(Route, **({"method": method} if method else {}))