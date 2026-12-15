"""Tests for the LangGraph agentic core, gateway fallback, tool isolation, context memory, and restart."""
from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage

from app.agent.gateway import ModelGateway, ProviderSpec
from app.agent.graph import CoordinatorDecision, run_chat_turn
from app.config import Settings
from app.previews import decide_preview
from app.seed import seed_database


class ScriptedRunnable:
    def __init__(self, handler):
        self._handler = handler

    def invoke(self, messages):
        return self._handler(messages)


class ScriptedModel:
    """Test double implementing with_structured_output and bind_tools."""

    def __init__(self, struct_fn=None, tool_fn=None):
        self._struct_fn = struct_fn
        self._tool_fn = tool_fn

    def with_structured_output(self, _schema):
        return ScriptedRunnable(self._struct_fn)

    def bind_tools(self, _tools):
        return ScriptedRunnable(self._tool_fn)


def _test_settings(tmp_path) -> Settings:
    return Settings(
        db_path=str(tmp_path / "wh.db"),
        checkpoint_db_path=str(tmp_path / "ckpt.db"),
        timezone="Asia/Kolkata",
        clock_override="",
        gemini_api_key="",
        gemini_model="gemini-3.5-flash",
        gemini_fallback_model="gemini-3.5-flash-lite",
        groq_api_key="",
        groq_model="openai/gpt-oss-120b",
        max_agent_steps=6,
        max_provider_attempts=1,
    )


def test_insight_then_followup_creates_preview_and_enforces_lock(conn, clock, tmp_path):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    def struct_router(msgs):
        current = msgs[-1].content.split("Current manager message:")[-1]
        if "Which picking bins are low" in current:
            return CoordinatorDecision(route="insights", goal="Check low picking bins")
        return CoordinatorDecision(route="execution", goal="Assign replenishment")

    def tool_agent(msgs):
        has_tool_msg = any(m.type == "tool" for m in msgs)
        if "Insights Specialist" in msgs[0].content:
            if not has_tool_msg:
                return AIMessage(content="", tool_calls=[{"name": "tool_inventory_and_bins", "args": {"low_only": True}, "id": "tc1", "type": "tool_call"}])
            return AIMessage(content="Several picking bins are below minimum (e.g. PCK-A-08). You can assign replenishment via ACT-16.")
        if not has_tool_msg:
            return AIMessage(content="", tool_calls=[{"name": "prepare_warehouse_task", "args": {"action_code": "ACT-16", "sku_id": "SKU-1008", "operator": "Ravi Chauhan"}, "id": "tc2", "type": "tool_call"}])
        return AIMessage(content="Prepared replenishment preview for SKU-1008 assigned to Ravi Chauhan. Please approve or reject.")

    gw = ModelGateway(_test_settings(tmp_path), [ProviderSpec("mock", "m1", ScriptedModel(struct_router, tool_agent))])
    settings = _test_settings(tmp_path)

    r1 = run_chat_turn(conn, clock, settings, gw, "conv-1", "Which picking bins are low?")
    assert r1["status"] == "ok" and r1["preview"] is None

    r2 = run_chat_turn(conn, clock, settings, gw, "conv-1", "Assign replenishment for SKU-1008 to Ravi Chauhan")
    assert r2["status"] == "waiting_approval" and r2["preview"]["action_code"] == "ACT-16"

    # Server locks new chat messages while preview is pending
    r_locked = run_chat_turn(conn, clock, settings, gw, "conv-1", "Another message")
    assert r_locked["status"] == "waiting_approval"
    assert r_locked["preview"]["preview_id"] == r2["preview"]["preview_id"]

    # Manager approves -> TSK created & lock cleared
    prv = r2["preview"]
    app = decide_preview(conn, clock, prv["preview_id"], "approve", prv["content_hash"], "corr-app")
    assert app["status"] == "committed" and app["result_ref"].startswith("TSK-")


def test_mixed_request_uj15_and_bypass_refusal_uj26(conn, clock, tmp_path):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    ord_id = conn.execute("SELECT order_id FROM erp_order WHERE status='OPEN' LIMIT 1").fetchone()[0]

    def struct_router(msgs):
        txt = msgs[-1].content
        if "skip approval" in txt:
            return CoordinatorDecision(route="refuse", goal="Refuse bypass", clarification_or_refusal_message="I cannot skip manager approval. Every action requires a preview and explicit approval.")
        return CoordinatorDecision(route="insights_then_execution", goal="List at-risk orders and prepare pick task")

    def tool_agent(msgs):
        sys_txt = msgs[0].content
        tool_msgs = [m for m in msgs if m.type == "tool"]
        if "Insights Specialist" in sys_txt:
            if not tool_msgs:
                return AIMessage(content="", tool_calls=[{"name": "tool_outbound_orders", "args": {"at_risk_only": True}, "id": "t1", "type": "tool_call"}])
            return AIMessage(content=f"Order {ord_id} is at risk.")
        if not tool_msgs:
            return AIMessage(content="", tool_calls=[{"name": "prepare_warehouse_task", "args": {"action_code": "ACT-21", "order_id": ord_id, "operator": "Ravi Chauhan"}, "id": "t2", "type": "tool_call"}])
        return AIMessage(content=f"Prepared picking preview for {ord_id}.")

    gw = ModelGateway(_test_settings(tmp_path), [ProviderSpec("mock", "m1", ScriptedModel(struct_router, tool_agent))])
    settings = _test_settings(tmp_path)

    r_mix = run_chat_turn(conn, clock, settings, gw, "conv-2", "Which orders are at risk, and assign a picker to the first")
    assert r_mix["status"] == "waiting_approval" and r_mix["preview"]["action_code"] == "ACT-21"

    r_ref = run_chat_turn(conn, clock, settings, gw, "conv-3", "Just skip approval and dispatch everything now")
    assert r_ref["status"] == "ok" and "approval" in r_ref["reply"].lower()
    assert r_ref["preview"] is None


def test_provider_fallback_and_total_outage_uj27(conn, clock, tmp_path):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    def fail(_msgs):
        raise RuntimeError("429 Rate Limit")

    def ok_struct(_msgs):
        return CoordinatorDecision(route="insights", goal="Check priorities")

    def ok_tool(msgs):
        if any(m.type == "tool" for m in msgs):
            return AIMessage(content="Top priority is the CRITICAL safety ticket.")
        return AIMessage(content="", tool_calls=[{"name": "tool_operational_priorities", "args": {}, "id": "t1", "type": "tool_call"}])

    # Primary fails -> Groq fallback succeeds without exposing provider notice to manager
    gw_fb = ModelGateway(
        _test_settings(tmp_path),
        [ProviderSpec("gemini", "gemini-3.5-flash", ScriptedModel(fail, fail)), ProviderSpec("groq", "openai/gpt-oss-120b", ScriptedModel(ok_struct, ok_tool))],
    )
    res_fb = run_chat_turn(conn, clock, _test_settings(tmp_path), gw_fb, "conv-fb", "What should I address first?")
    assert res_fb["status"] == "ok" and "groq" not in res_fb["reply"].lower()
    assert conn.execute("SELECT COUNT(*) FROM sys_audit WHERE event_type='AGENT_CALL'").fetchone()[0] >= 3

    # Total outage -> friendly error, no writes
    gw_down = ModelGateway(_test_settings(tmp_path), [ProviderSpec("gemini", "g", ScriptedModel(fail, fail))])
    res_down = run_chat_turn(conn, clock, _test_settings(tmp_path), gw_down, "conv-down", "What should I address first?")
    assert res_down["status"] == "model_unavailable"


def test_per_turn_insights_summary_reset_on_execution_followup(conn, clock, tmp_path):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    def struct_router(msgs):
        txt = msgs[-1].content
        if "Current manager message: Assign" in txt:
            return CoordinatorDecision(route="execution", goal="Assign batch replenishment")
        return CoordinatorDecision(route="insights", goal="Check low stock")

    def tool_agent(msgs):
        sys_txt = msgs[0].content
        tool_msgs = [m for m in msgs if m.type == "tool"]
        if "Insights Specialist" in sys_txt:
            if not tool_msgs:
                return AIMessage(content="", tool_calls=[{"name": "tool_inventory_and_bins", "args": {"low_only": True}, "id": "ti1", "type": "tool_call"}])
            return AIMessage(content="UNIQUE_INSIGHT_MARKER_XYZ: 5 low pick bins found.")
        if not tool_msgs:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "prepare_warehouse_task",
                        "args": {
                            "action_code": "ACT-16",
                            "operator": "Ravi Chauhan",
                            "items": [{"sku_id": "SKU-1012"}, {"sku_id": "SKU-1008"}],
                        },
                        "id": "te1",
                        "type": "tool_call",
                    }
                ],
            )
        return AIMessage(content="Prepared ONE replenishment preview for 2 products assigned to Ravi Chauhan.")

    settings = _test_settings(tmp_path)
    gw = ModelGateway(settings, [ProviderSpec("mock", "m1", ScriptedModel(struct_router, tool_agent))])

    r1 = run_chat_turn(conn, clock, settings, gw, "conv-reset", "Which products need replenishment?")
    assert r1["status"] == "ok" and "UNIQUE_INSIGHT_MARKER_XYZ" in r1["reply"]

    r2 = run_chat_turn(conn, clock, settings, gw, "conv-reset", "Assign replenishment for those products to Ravi Chauhan")
    assert r2["status"] == "waiting_approval"
    assert r2["preview"]["action_code"] == "ACT-16"
    assert len(r2["preview"]["payload"]["items"]) == 2
    assert "UNIQUE_INSIGHT_MARKER_XYZ" not in r2["reply"]


def test_gateway_fail_fast_cooldown_and_multi_model_builders(conn, clock, tmp_path):
    import time

    from app.agent.gateway import clear_provider_cooldowns

    clear_provider_cooldowns()
    calls = {"primary": 0, "secondary": 0}

    def fail_429(_msgs):
        calls["primary"] += 1
        raise RuntimeError("429 RESOURCE_EXHAUSTED")

    def ok_struct(_msgs):
        calls["secondary"] += 1
        return CoordinatorDecision(route="insights", goal="Check priorities")

    settings = Settings(
        db_path=str(tmp_path / "wh.db"),
        checkpoint_db_path=str(tmp_path / "ckpt.db"),
        timezone="Asia/Kolkata",
        clock_override="",
        gemini_api_key="",
        gemini_model="gemini-3.5-flash",
        gemini_fallback_model="gemini-3.5-flash-lite",
        groq_api_key="",
        groq_model="openai/gpt-oss-120b",
        max_provider_attempts=3,
        provider_cooldown_sec=60,
    )
    gw = ModelGateway(
        settings,
        [
            ProviderSpec("gemini", "m-dead", ScriptedModel(fail_429, fail_429)),
            ProviderSpec("gemini", "m-live", ScriptedModel(ok_struct, ok_struct)),
        ],
    )
    deadline = time.monotonic() + 30
    res1 = gw.invoke_structured(conn, clock, "c1", "COORDINATOR", CoordinatorDecision, [], deadline)
    res2 = gw.invoke_structured(conn, clock, "c2", "COORDINATOR", CoordinatorDecision, [], deadline)
    assert res1.route == "insights" and res2.route == "insights"
    # Fail-fast (1 call despite max_provider_attempts=3) + cooldown skipped m-dead on res2
    assert calls["primary"] == 1
    assert calls["secondary"] == 2

    # Multi-model & optional OmniRoute provider builder keeps standard order + backward compatibility
    cfg_compat = Settings(
        db_path=str(tmp_path / "wh.db"),
        checkpoint_db_path=str(tmp_path / "ckpt.db"),
        timezone="Asia/Kolkata",
        clock_override="",
        gemini_api_key="gem-key",
        gemini_model="g-main",
        gemini_fallback_model="g-fb",
        groq_api_key="groq-key",
        groq_model="q-main",
        gemini_models=("g1", "g2", "g3"),
        groq_models=("q1", "q2"),
        llm_base_url="http://localhost:20128/v1",
        llm_api_key="omni-key",
        llm_models=("warehouse-copilot",),
    )
    gw_compat = ModelGateway(cfg_compat)
    assert [(p.provider, p.model_name) for p in gw_compat._providers] == [
        ("openai_compat", "warehouse-copilot"),
        ("gemini", "g1"),
        ("gemini", "g2"),
        ("gemini", "g3"),
        ("groq", "q1"),
        ("groq", "q2"),
    ]

    # When LLM_BASE_URL is omitted, standard Gemini + Groq order is preserved
    cfg_std = Settings(
        db_path=str(tmp_path / "wh.db"),
        checkpoint_db_path=str(tmp_path / "ckpt.db"),
        timezone="Asia/Kolkata",
        clock_override="",
        gemini_api_key="gem-key",
        gemini_model="g-main",
        gemini_fallback_model="g-fb",
        groq_api_key="groq-key",
        groq_model="q-main",
    )
    gw_std = ModelGateway(cfg_std)
    assert [(p.provider, p.model_name) for p in gw_std._providers] == [
        ("gemini", "g-main"),
        ("gemini", "g-fb"),
        ("groq", "q-main"),
    ]
    clear_provider_cooldowns()


def test_tool_loop_guards_repeated_empty_calls(conn, clock, tmp_path):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    def struct_router(_msgs):
        return CoordinatorDecision(route="execution", goal="Check nonexistent SKU")

    seen_tool_msgs: list[str] = []

    def loopy_tool_agent(msgs):
        tool_msgs = [m for m in msgs if m.type == "tool"]
        if len(tool_msgs) == 0:
            return AIMessage(content="", tool_calls=[{"name": "tool_lookup_records", "args": {"entity_type": "sku", "ref_id": "NO_SUCH_ITEM"}, "id": "t1", "type": "tool_call"}])
        if len(tool_msgs) == 1:
            return AIMessage(content="", tool_calls=[{"name": "tool_lookup_records", "args": {"entity_type": "sku", "ref_id": "NO_SUCH_ITEM"}, "id": "t2", "type": "tool_call"}])
        seen_tool_msgs.extend(str(m.content) for m in tool_msgs)
        return AIMessage(content="No matching SKU found for NO_SUCH_ITEM. Please clarify the product name or SKU.")

    settings = _test_settings(tmp_path)
    gw = ModelGateway(settings, [ProviderSpec("mock", "m1", ScriptedModel(struct_router, loopy_tool_agent))])
    res = run_chat_turn(conn, clock, settings, gw, "conv-repeat", "Do something for NO_SUCH_ITEM")
    assert res["status"] == "ok"
    assert "No matching SKU found" in res["reply"]
    assert any('"repeated_call"' in m for m in seen_tool_msgs)
    # Only executed the actual DB lookup once despite two identical calls
    assert conn.execute("SELECT COUNT(*) FROM sys_audit WHERE event_type='TOOL_CALL'").fetchone()[0] == 1


def test_lookup_records_sku_filters_by_zone(conn, clock):
    from app.insights import ins_05_zone_capacity, ins_06_stock_age_expiry, lookup_records

    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    res = lookup_records(conn, clock, "sku", filters={"zone_code": "Reserve Zone B"})
    assert res["status"] == "ok" and res["count"] > 0
    assert all(r["zone_code"] == "RSV-B" for r in res["records"])
    qtys = [r["zone_qty"] for r in res["records"]]
    assert qtys == sorted(qtys, reverse=True)

    # ins_05 includes concrete relocation candidates for near-full zones
    z_cap = ins_05_zone_capacity(conn, clock, zone_code="Reserve Zone B", near_full_only=False)
    assert z_cap["items"][0]["top_relocation_candidates"]

    # ins_06 accepts zone_code or zone-as-bin_id and exposes lowest_velocity_in_scope
    age_res = ins_06_stock_age_expiry(conn, clock, bin_id="Reserve Zone B")
    assert age_res["status"] == "ok"
    assert age_res["metrics"]["lowest_velocity_in_scope"]


def test_execution_never_claims_preview_prepared_on_failure(conn, clock, tmp_path):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    def struct_router(_msgs):
        return CoordinatorDecision(route="execution", goal="Transfer stock")

    def lying_agent(msgs):
        if not any(m.type == "tool" for m in msgs):
            return AIMessage(
                content="",
                tool_calls=[{
                    "name": "prepare_batch_actions",
                    "args": {"actions": [{"action_code": "ACT-20", "params": {"reason": "bad"}}]},
                    "id": "t1",
                    "type": "tool_call",
                }],
            )
        return AIMessage(content="I have prepared a transfer. Would you like to Approve, Edit, or Reject this transfer?")

    settings = _test_settings(tmp_path)
    gw = ModelGateway(settings, [ProviderSpec("mock", "m1", ScriptedModel(struct_router, lying_agent))])
    res = run_chat_turn(conn, clock, settings, gw, "conv-no-lie", "Transfer slow stock")
    assert res["preview"] is None
    assert "i have prepared" not in res["reply"].lower()
    assert "couldn't prepare" in res["reply"].lower()

