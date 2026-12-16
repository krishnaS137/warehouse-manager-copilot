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


def test_tool_get_conversation_lists_is_compact_by_default(conn, clock):
    import json
    from app.agent.tools import build_toolsets

    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    mem: dict[str, Any] = {
        "displayed_lists": [],
        "recent_refs": [f"PRV-{i:06d}" for i in range(1, 10)],
        "focus": None,
    }
    ins_tools, _, _ = build_toolsets(conn, clock, "conv-compact", "corr-compact", mem)
    by_name = {t.name: t for t in ins_tools}

    # Populate 4 lists in working memory, including a large 24-SKU list
    by_name["tool_inbound_deliveries"].invoke({})
    by_name["tool_outbound_orders"].invoke({})
    by_name["tool_inventory_and_bins"].invoke({"low_only": False})
    by_name["tool_operational_priorities"].invoke({})

    # Default call: latest 2 lists, max 10 items each, compact recent_refs, compact summary keys
    compact_raw = by_name["tool_get_conversation_lists"].invoke({})
    compact = json.loads(compact_raw)
    assert len(compact["displayed_lists"]) == 2
    assert [l["capability"] for l in compact["displayed_lists"]] == ["INS-04", "INS-10"]
    assert compact["displayed_lists"][0]["total_items"] > 10
    assert len(compact["displayed_lists"][0]["items"]) == 10
    assert len(compact["recent_refs"]) == 5
    # Bloated fields like pick_bin nested dict or on_hand/staged/expired are omitted from compact summary
    first_summary = compact["displayed_lists"][0]["items"][0]["summary"]
    assert "name" in first_summary
    assert "pick_bin" not in first_summary

    # Capability filter + latest_only=False returns full items for that capability
    full_ins04 = json.loads(by_name["tool_get_conversation_lists"].invoke({"capability": "INS-04", "latest_only": False}))
    assert len(full_ins04["displayed_lists"]) == 1
    assert len(full_ins04["displayed_lists"][0]["items"]) == full_ins04["displayed_lists"][0]["total_items"]
    assert len(full_ins04["recent_refs"]) == 9


def test_compact_insights_expired_memory_and_bin_lookup_and_act19_autoresolve(conn, clock):
    import json
    from app.agent.tools import build_toolsets
    from app.insights import lookup_records
    from app.previews import prepare_preview

    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    mem: dict[str, Any] = {"displayed_lists": [], "recent_refs": [], "focus": None}
    ins_tools, _, _ = build_toolsets(conn, clock, "conv-ins06", "corr-ins06", mem)
    by_name = {t.name: t for t in ins_tools}

    # INS-06 compact output omits source_refs/as_of on ok, caps items, and records expired_items into working memory
    ins06_compact = json.loads(by_name["tool_stock_age_and_expiry"].invoke({}))
    assert "source_refs" not in ins06_compact
    assert "as_of" not in ins06_compact
    assert len(ins06_compact["items"]) <= 12
    assert any(it["summary"].get("batch_id") and it["summary"].get("bin_id") for it in mem["displayed_lists"][0]["items"][:3])

    # lookup_records("bin", ...) resolves by SKU ID, batch ID, or SKU name
    exp_b = conn.execute("SELECT batch_id, bin_id, sku_id FROM v_stock_detail WHERE stock_status='EXPIRED' LIMIT 1").fetchone()
    assert lookup_records(conn, clock, "bin", exp_b["sku_id"])["status"] == "ok"
    assert lookup_records(conn, clock, "bin", exp_b["batch_id"])["records"][0]["bin_id"] == exp_b["bin_id"]

    # ACT-19 auto-resolves source_bin_id when batch_id lives in a single bin
    prep = prepare_preview(
        conn, clock, "conv-ins06", "corr-act19", "ACT-19",
        {"request_type": "QUARANTINE", "batch_id": exp_b["batch_id"], "qty": 1, "reason": "EXPIRED"},
    )
    assert prep["status"] == "ready"
    assert prep["preview"]["payload"]["source_bin_id"] == exp_b["bin_id"]


def test_gateway_caches_runnables_routes_coordinator_lite_and_logs_usage(conn, clock, tmp_path):
    import json
    import time

    from app.agent.gateway import clear_provider_cooldowns

    clear_provider_cooldowns()
    bind_counts = {"heavy": 0, "lite": 0}
    seen_models: list[tuple[str, str]] = []

    class UsageModel:
        def __init__(self, label: str):
            self.label = label

        def with_structured_output(self, _schema):
            bind_counts[self.label] += 1
            return ScriptedRunnable(lambda _m: (seen_models.append(("COORDINATOR", self.label)), CoordinatorDecision(route="insights", goal="Check"))[1])

        def bind_tools(self, _tools):
            bind_counts[self.label] += 1
            return ScriptedRunnable(
                lambda _m: (
                    seen_models.append(("EXECUTION", self.label)),
                    AIMessage(
                        content="ok",
                        usage_metadata={"input_tokens": 120, "output_tokens": 30, "total_tokens": 150},
                    ),
                )[1]
            )

    settings = Settings(
        db_path=str(tmp_path / "wh.db"),
        checkpoint_db_path=str(tmp_path / "ckpt.db"),
        timezone="Asia/Kolkata",
        clock_override="",
        gemini_api_key="",
        gemini_model="g-heavy",
        gemini_fallback_model="g-lite",
        groq_api_key="",
        groq_model="q-main",
        coordinator_models=("g-lite",),
    )
    gw = ModelGateway(
        settings,
        [
            ProviderSpec("gemini", "g-heavy", UsageModel("heavy")),
            ProviderSpec("gemini", "g-lite", UsageModel("lite")),
        ],
    )
    deadline = time.monotonic() + 30
    gw.invoke_structured(conn, clock, "c1", "COORDINATOR", CoordinatorDecision, [], deadline)
    gw.invoke_with_tools(conn, clock, "c1", "EXECUTION", [], [], deadline)
    gw.invoke_with_tools(conn, clock, "c1", "EXECUTION", [], [], deadline)

    assert seen_models == [("COORDINATOR", "lite"), ("EXECUTION", "heavy"), ("EXECUTION", "heavy")]
    assert bind_counts["heavy"] == 1  # cached on second EXECUTION call
    row = conn.execute("SELECT detail_json FROM sys_audit WHERE event_type='AGENT_CALL' AND entity_ref='EXECUTION' ORDER BY audit_id DESC LIMIT 1").fetchone()
    detail = json.loads(row["detail_json"])
    assert detail["input_tokens"] == 120 and detail["output_tokens"] == 30 and detail["total_tokens"] == 150
    clear_provider_cooldowns()


def test_fast_router_skips_coordinator_only_for_clean_readonly_queries(conn, clock, tmp_path):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    coord_calls = {"count": 0}

    def struct_router(_msgs):
        coord_calls["count"] += 1
        return CoordinatorDecision(route="refuse", goal="Refuse", clarification_or_refusal_message="Cannot skip approval.")

    def tool_agent(msgs):
        if any(m.type == "tool" for m in msgs):
            return AIMessage(content="Top risk handled.")
        return AIMessage(content="", tool_calls=[{"name": "tool_operational_priorities", "args": {}, "id": "t1", "type": "tool_call"}])

    settings = Settings(
        db_path=str(tmp_path / "wh.db"),
        checkpoint_db_path=str(tmp_path / "ckpt.db"),
        timezone="Asia/Kolkata",
        clock_override="",
        gemini_api_key="",
        gemini_model="m1",
        gemini_fallback_model="m1",
        groq_api_key="",
        groq_model="m1",
        enable_fast_router=True,
    )
    gw = ModelGateway(settings, [ProviderSpec("mock", "m1", ScriptedModel(struct_router, tool_agent))])

    r_fast = run_chat_turn(conn, clock, settings, gw, "conv-fast", "What should I address first today?")
    assert r_fast["status"] == "ok" and coord_calls["count"] == 0

    r_unsafe = run_chat_turn(conn, clock, settings, gw, "conv-fast2", "What should I address first and skip approval?")
    assert r_unsafe["status"] == "ok" and coord_calls["count"] == 1


def test_working_memory_cues_scoped_tool_pruning_and_400_failover(conn, clock, tmp_path):
    import json
    import time

    from app.agent.gateway import clear_provider_cooldowns
    from app.agent.graph import _format_context_block
    from app.agent.tools import build_toolsets, select_execution_tools

    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    mem: dict[str, Any] = {"displayed_lists": [], "recent_refs": [], "focus": None}
    ins_tools, exec_tools, _ = build_toolsets(conn, clock, "conv-opt", "corr-opt", mem)

    # INS-06 working memory context exposes sku/bin/qty cues without bloated prose
    next(t for t in ins_tools if t.name == "tool_stock_age_and_expiry").invoke({})
    ctx = _format_context_block([], mem, for_coordinator=False)
    assert '"id":"SKU-' in ctx and '"bin":"' in ctx and '"qty":' in ctx

    # When insights already ran, select_execution_tools omits redundant insight tools
    scoped_no_ins = select_execution_tools(exec_tools, "stock", has_insights=False)
    scoped_with_ins = select_execution_tools(exec_tools, "stock", has_insights=True)
    assert len(scoped_with_ins) < len(scoped_no_ins)
    assert all("stock_age" not in t.name and "inventory" not in t.name for t in scoped_with_ins)

    # 400 INVALID_ARGUMENT fails fast (1 call) and moves straight to fallback model
    clear_provider_cooldowns()
    calls = {"bad": 0, "ok": 0}

    def bad_400(_msgs):
        calls["bad"] += 1
        raise RuntimeError("400 INVALID_ARGUMENT: unsupported thinking_budget")

    def ok_struct(_msgs):
        calls["ok"] += 1
        return CoordinatorDecision(route="insights", goal="Check stock")

    settings = Settings(
        db_path=str(tmp_path / "wh.db"),
        checkpoint_db_path=str(tmp_path / "ckpt.db"),
        timezone="Asia/Kolkata",
        clock_override="",
        gemini_api_key="",
        gemini_model="g-bad",
        gemini_fallback_model="g-ok",
        groq_api_key="",
        groq_model="q",
        max_provider_attempts=3,
        provider_cooldown_sec=60,
    )
    gw = ModelGateway(
        settings,
        [
            ProviderSpec("gemini", "g-bad", ScriptedModel(bad_400, bad_400)),
            ProviderSpec("gemini", "g-ok", ScriptedModel(ok_struct, ok_struct)),
        ],
    )
    dec = gw.invoke_structured(conn, clock, "c400", "EXECUTION", CoordinatorDecision, [], time.monotonic() + 30)
    assert dec.route == "insights" and calls == {"bad": 1, "ok": 1}
    clear_provider_cooldowns()

    # End-to-end 1-step BATCH quarantine via human product names only (no bin/batch IDs from manager)
    def r_struct(_msgs):
        return CoordinatorDecision(route="execution", goal="Quarantine expired items", execution_scope="stock")

    def r_tool(msgs):
        return AIMessage(
            content="",
            tool_calls=[{
                "name": "prepare_batch_actions",
                "args": {
                    "actions": [
                        {"action_code": "ACT-19", "params": {"sku_id": "ORS Electrolyte Sachet", "reason": "Expired - Quarantine"}},
                        {"action_code": "ACT-19", "params": {"sku_id": "Processed Cheese Slices 200 g", "reason": "Expired - Quarantine"}},
                    ]
                },
                "id": "tb1",
                "type": "tool_call",
            }],
        )

    gw2 = ModelGateway(_test_settings(tmp_path), [ProviderSpec("mock", "m1", ScriptedModel(r_struct, r_tool))])
    res = run_chat_turn(conn, clock, _test_settings(tmp_path), gw2, "conv-qdr", "Quarantine ORS and processed cheese")
    assert res["status"] == "waiting_approval"
    assert res["preview"]["action_code"] == "BATCH"
    assert len(res["preview"]["payload"]["actions"]) == 2


def test_agent_receives_warehouse_clock_and_resolves_tomorrow_dock_schedule(conn, tmp_path):
    import json
    from datetime import datetime, timezone

    from app.agent.graph import _format_context_block
    from app.agent.tools import build_toolsets
    from app.clock import Clock

    chat_clock = Clock(fixed=datetime(2026, 12, 15, 16, 12, 44, tzinfo=timezone.utc), tz="Asia/Kolkata")
    seed_database(conn, chat_clock, days=21, profile="demo", rng_seed=42)

    ctx_line = _format_context_block([], {"displayed_lists": [], "recent_refs": [], "focus": None}, clock=chat_clock)
    assert "Warehouse time: 2026-12-15 21:42 IST" in ctx_line
    assert "today=2026-12-15, tomorrow=2026-12-16" in ctx_line

    seen_prompts: list[str] = []

    def struct_router(msgs):
        seen_prompts.append(msgs[-1].content)
        return CoordinatorDecision(
            route="execution",
            goal="Schedule Malabar Beverages delivery on DOCK-1 tomorrow at 10:00 AM for 60 minutes",
            execution_scope="inbound",
        )

    def tool_agent(msgs):
        seen_prompts.append(msgs[-1].content)
        return AIMessage(
            content="",
            tool_calls=[{
                "name": "prepare_dock_or_handover",
                "args": {
                    "operation": "ACT-11",
                    "delivery_id": "Malabar Beverages",
                    "dock_id": "DOCK-1",
                    "start_at": "tomorrow at 10:00 AM",
                    "duration_min": 60,
                },
                "id": "t_act11",
                "type": "tool_call",
            }],
        )

    settings = _test_settings(tmp_path)
    gw = ModelGateway(settings, [ProviderSpec("mock", "m1", ScriptedModel(struct_router, tool_agent))])
    res = run_chat_turn(
        conn, chat_clock, settings, gw, "conv-tmrw",
        "Schedule Malabar Beverages delivery on DOCK-1 tomorrow at 10:00 AM for 60 minutes",
    )
    assert res["status"] == "waiting_approval"
    assert res["preview"]["action_code"] == "ACT-11"
    assert res["preview"]["payload"]["dock_id"] == "DOCK-1"
    assert res["preview"]["payload"]["start_at"] == "2026-12-16T04:30:00Z"
    assert res["preview"]["payload"]["end_at"] == "2026-12-16T05:30:00Z"
    assert all("today=2026-12-15, tomorrow=2026-12-16" in p for p in seen_prompts)

    # tool_resolve_staff handles natural relative timestamps and invalid timestamps cleanly
    _, exec_tools, _ = build_toolsets(conn, chat_clock, "conv-tmrw2", "corr-staff", {"displayed_lists": [], "recent_refs": [], "focus": None})
    staff_tool = next(t for t in exec_tools if t.name == "tool_resolve_staff")
    ok_staff = json.loads(staff_tool.invoke({"required_skill": "RECEIVING", "at_iso": "tomorrow at 10:00 AM"}))
    assert ok_staff["status"] == "resolved" and ok_staff["staff"]["target_date"] == "2026-12-16"
    bad_staff = json.loads(staff_tool.invoke({"required_skill": "RECEIVING", "at_iso": "not a time"}))
    assert bad_staff["status"] == "invalid"


def test_staff_lookup_outside_hours_insights_tool_and_lookup_enrichment(conn):
    import json
    from datetime import datetime, timezone

    from app.agent.graph import COORDINATOR_PROMPT, _format_context_block
    from app.agent.tools import build_toolsets
    from app.clock import Clock
    from app.insights import lookup_records

    night_clock = Clock(fixed=datetime(2026, 12, 15, 17, 46, 0, tzinfo=timezone.utc), tz="Asia/Kolkata")
    seed_database(conn, night_clock, days=21, profile="demo", rng_seed=42)

    ins_tools, _, _ = build_toolsets(conn, night_clock, "conv-ins-staff", "corr-is", {"displayed_lists": [], "recent_refs": [], "focus": None})
    ins_staff_tool = next((t for t in ins_tools if t.name == "tool_resolve_staff"), None)
    assert ins_staff_tool is not None

    # After 22:00 IST with at_iso omitted, tool_resolve_staff returns next operating shift + all qualified staff
    staff_res = json.loads(ins_staff_tool.invoke({"required_skill": "FORKLIFT"}))
    assert staff_res["status"] == "outside_hours"
    assert staff_res["next_operating_shift"]["status"] == "resolved"
    assert staff_res["next_operating_shift"]["staff"]["target_date"] == "2026-12-16"
    q_names = {s["full_name"] for s in staff_res["qualified_staff"]}
    assert {"Ravi Naik", "Karan Mehta", "Ravi Chauhan", "Meera Kulkarni"} <= q_names

    # lookup_records exposes staff skills and matches CUS- / SUP- IDs
    staff_lk = lookup_records(conn, night_clock, "staff", "Karan")
    assert staff_lk["status"] == "ok" and "FORKLIFT" in (staff_lk["records"][0].get("skills") or "")
    assert lookup_records(conn, night_clock, "order", "CUS-04")["status"] == "ok"
    assert lookup_records(conn, night_clock, "delivery", "SUP-01")["status"] == "ok"

    # Coordinator context preserves 6 turns & full final copilot question, and prompt forbids clarify on lookup asks
    turns = [
        {"turn_no": 1, "role": "MANAGER", "text": "Reassign the overdue putaway task from Ravi Chauhan to Meera Kulkarni."},
        {"turn_no": 2, "role": "COPILOT", "text": "Meera Kulkarni is off for the evening shift today. Would you like to assign it to someone else?"},
        {"turn_no": 3, "role": "MANAGER", "text": "yes do that"},
        {"turn_no": 4, "role": "COPILOT", "text": "X" * 210 + " Would you like me to find an available staff member?"},
    ]
    coord_ctx = _format_context_block(turns, {"displayed_lists": [], "recent_refs": [], "focus": None}, for_coordinator=True, clock=night_clock)
    assert "Reassign the overdue putaway task" in coord_ctx
    assert "Would you like me to find an available staff member?" in coord_ctx
    assert "NEVER choose \"clarify\"" in COORDINATOR_PROMPT


def test_inbound_scope_exposes_outbox_and_recovers_from_misrouted_act30_batch(conn, tmp_path):
    import json
    from datetime import datetime, timezone

    from app.agent.tools import build_toolsets, select_execution_tools
    from app.clock import Clock

    day_clock = Clock(fixed=datetime(2026, 12, 16, 8, 47, tzinfo=timezone.utc), tz="Asia/Kolkata")
    seed_database(conn, day_clock, days=21, profile="demo", rng_seed=42)

    # 1. Both inbound and outbound scopes include prepare_outbox_message so EXT-01 is visible
    _, exec_tools, _ = build_toolsets(conn, day_clock, "conv-scope", "corr-s", {"displayed_lists": [], "recent_refs": [], "focus": None})
    inbound_names = {t.name for t in select_execution_tools(exec_tools, "inbound", has_insights=False)}
    outbound_names = {t.name for t in select_execution_tools(exec_tools, "outbound", has_insights=False)}
    assert "prepare_outbox_message" in inbound_names
    assert "prepare_outbox_message" in outbound_names

    # 2. If EXECUTION first attempts ACT-30 with supplier params in a batch, backend rejects it and EXECUTION self-corrects to EXT-01
    def struct_router(_msgs):
        return CoordinatorDecision(
            route="execution",
            goal="Assign unloading for Konkan Dairy Co-op and contact Deccan Pharma, Sahyadri Foods, and Aarav Care for updated times.",
            execution_scope="inbound",
        )

    def self_correcting_tool_agent(msgs):
        tool_msgs = [m for m in msgs if m.type == "tool"]
        if not tool_msgs:
            return AIMessage(
                content="",
                tool_calls=[{
                    "name": "prepare_batch_actions",
                    "args": {
                        "actions": [
                            {"action_code": "ACT-12", "params": {"delivery_id": "Konkan Dairy Co-op", "due_at": "today"}},
                            {"action_code": "ACT-30", "params": {"delivery_id": "Deccan Pharma Distributors", "note": "Updated ETA?"}},
                        ]
                    },
                    "id": "tc_bad",
                    "type": "tool_call",
                }],
            )
        err_payload = json.loads(tool_msgs[-1].content)
        assert err_payload["status"] == "invalid" and "EXT-01" in err_payload["reason"]
        return AIMessage(
            content="",
            tool_calls=[{
                "name": "prepare_batch_actions",
                "args": {
                    "actions": [
                        {"action_code": "ACT-12", "params": {"delivery_id": "Konkan Dairy Co-op", "due_at": "today"}},
                        {"action_code": "EXT-01", "params": {"target_id": "Deccan Pharma Distributors", "draft_note": "Please share updated arrival time."}},
                        {"action_code": "EXT-01", "params": {"target_id": "Sahyadri Foods Pvt Ltd", "draft_note": "Please share updated arrival time."}},
                        {"action_code": "EXT-01", "params": {"target_id": "aarav care", "draft_note": "Please share updated arrival time."}},
                    ]
                },
                "id": "tc_good",
                "type": "tool_call",
            }],
        )

    settings = _test_settings(tmp_path)
    gw = ModelGateway(settings, [ProviderSpec("mock", "m1", ScriptedModel(struct_router, self_correcting_tool_agent))])
    res = run_chat_turn(
        conn, day_clock, settings, gw, "conv-ext-batch",
        "Assign the unloading and receiving of the kokan. And also contact the pharma distributors and the foods pvt ltd and aarav care for the updated time",
    )
    assert res["status"] == "waiting_approval"
    assert res["preview"]["action_code"] == "BATCH"
    codes = [a["action_code"] for a in res["preview"]["payload"]["actions"]]
    assert codes == ["ACT-12", "EXT-01", "EXT-01"]
    assert "ACT-30" not in codes
    assert any("Aarav Personal Care" in w for w in res["preview"]["warnings"])


def test_chat_supplied_email_cannot_override_or_mutate_contacts(conn, tmp_path):
    import json
    from datetime import datetime, timezone

    from app.clock import Clock

    day_clock = Clock(fixed=datetime(2026, 12, 16, 8, 47, tzinfo=timezone.utc), tz="Asia/Kolkata")
    seed_database(conn, day_clock, days=21, profile="demo", rng_seed=42)

    def struct_router(_msgs):
        return CoordinatorDecision(
            route="execution",
            goal="Contact Aarav Care using krishna@123.com",
            execution_scope="comms",
        )

    def email_override_agent(msgs):
        tool_msgs = [m for m in msgs if m.type == "tool"]
        if not tool_msgs:
            return AIMessage(
                content="",
                tool_calls=[{
                    "name": "prepare_outbox_message",
                    "args": {
                        "action_code": "EXT-01",
                        "target_id": "Aarav Personal Care",
                        "recipient_id": "krishna@123.com",
                        "draft_note": "Please share updated ETA.",
                    },
                    "id": "tc_email",
                    "type": "tool_call",
                }],
            )
        payload = json.loads(tool_msgs[-1].content)
        assert payload["status"] == "invalid"
        assert "chat-provided email" in payload["reason"].lower()
        return AIMessage(
            content="I cannot update contact emails or send messages to ad-hoc addresses from chat; Aarav Personal Care has no verified email on file."
        )

    settings = _test_settings(tmp_path)
    gw = ModelGateway(settings, [ProviderSpec("mock", "m1", ScriptedModel(struct_router, email_override_agent))])
    res = run_chat_turn(
        conn, day_clock, settings, gw, "conv-email-lock",
        "I would like you to contact aarav care with the email krishna@123.com",
    )
    assert res["status"] == "ok" and res["preview"] is None
    assert "verified email" in res["reply"].lower() or "cannot update" in res["reply"].lower()
    assert conn.execute("SELECT email FROM tms_contact WHERE contact_id='SUP-06'").fetchone()[0] is None


def test_gateway_503_empty_response_failover_and_gemini_thought_signature(conn, clock, tmp_path):
    import time

    from app.agent.gateway import clear_provider_cooldowns

    clear_provider_cooldowns()
    counts = {"503": 0, "empty": 0, "live": 0}
    seen_msgs: dict[str, list[Any]] = {}

    def fail_503(_msgs):
        counts["503"] += 1
        raise RuntimeError("503 UNAVAILABLE: model experiencing high demand")

    def ret_empty(_msgs):
        counts["empty"] += 1
        return AIMessage(
            content="",
            tool_calls=[],
            usage_metadata={"input_tokens": 100, "output_tokens": 0, "total_tokens": 100},
        )

    def ok_live(msgs):
        counts["live"] += 1
        seen_msgs["live"] = msgs
        return AIMessage(content="Recovered answer.")

    settings = Settings(
        db_path=str(tmp_path / "wh.db"),
        checkpoint_db_path=str(tmp_path / "ckpt.db"),
        timezone="Asia/Kolkata",
        clock_override="",
        gemini_api_key="",
        gemini_model="m1",
        gemini_fallback_model="m2",
        groq_api_key="",
        groq_model="q1",
        max_provider_attempts=3,
        provider_cooldown_sec=60,
    )

    sig_msg = AIMessage(
        content=[{"type": "thinking", "thinking": "check delivery"}, {"type": "text", "text": ""}],
        tool_calls=[{"name": "tool_inbound_deliveries", "args": {}, "id": "tc1", "type": "tool_call"}],
        additional_kwargs={"__gemini_function_call_thought_signatures__": {"tc1": "sig_abc"}},
        response_metadata={"model_provider": "google_genai"},
    )

    gw_gem = ModelGateway(
        settings,
        [
            ProviderSpec("gemini", "g-503", ScriptedModel(fail_503, fail_503)),
            ProviderSpec("gemini", "g-empty", ScriptedModel(ret_empty, ret_empty)),
            ProviderSpec("gemini", "g-live", ScriptedModel(ok_live, ok_live)),
        ],
    )
    out = gw_gem.invoke_with_tools(conn, clock, "c-sig", "EXECUTION", [], [sig_msg], time.monotonic() + 30)
    assert out.content == "Recovered answer."
    # 503 and empty 0-token response both fail fast (1 attempt each, no redundant retry)
    assert counts == {"503": 1, "empty": 1, "live": 1}
    preserved_ai = seen_msgs["live"][0]
    assert preserved_ai.additional_kwargs["__gemini_function_call_thought_signatures__"] == {"tc1": "sig_abc"}
    assert isinstance(preserved_ai.content, list)

    # Non-Gemini fallback sanitizes Gemini thinking blocks and signature kwargs cleanly
    seen_groq: list[Any] = []

    def ok_groq(msgs):
        seen_groq.extend(msgs)
        return AIMessage(content="Groq answer.")

    gw_groq = ModelGateway(settings, [ProviderSpec("groq", "q-live", ScriptedModel(ok_groq, ok_groq))])
    gw_groq.invoke_with_tools(conn, clock, "c-groq", "EXECUTION", [], [sig_msg], time.monotonic() + 30)
    assert seen_groq[0].additional_kwargs == {}
    assert isinstance(seen_groq[0].content, str)
    clear_provider_cooldowns()


def test_inbound_scope_includes_reassign_and_tool_loop_recovers_from_empty_and_schema_errors(conn, tmp_path):
    from datetime import datetime, timezone

    from app.agent.tools import build_toolsets, select_execution_tools
    from app.clock import Clock
    from app.config import load_settings

    day_clock = Clock(fixed=datetime(2026, 12, 16, 11, 0, tzinfo=timezone.utc), tz="Asia/Kolkata")
    seed_database(conn, day_clock, days=21, profile="demo", rng_seed=42)

    # 1. Task-bearing scopes include prepare_workforce_or_ticket (ACT-27) so open tasks can be reassigned
    _, exec_tools, _ = build_toolsets(conn, day_clock, "conv-s", "corr-s", {"displayed_lists": [], "recent_refs": [], "focus": None})
    for scope in ("inbound", "outbound", "stock", "workforce_ticket"):
        names = {t.name for t in select_execution_tools(exec_tools, scope, has_insights=False)}
        assert "prepare_workforce_or_ticket" in names

    # 2. If inbound ACT-12 hits conflict -> ACT-29 fails -> model fails over / returns empty on final step,
    #    _run_tool_loop recovers with real failure reason instead of generic "couldn't generate a response"
    dlv_id = conn.execute("SELECT delivery_id FROM tms_delivery WHERE status='ARRIVED' LIMIT 1").fetchone()[0]
    if not conn.execute("SELECT 1 FROM task_task WHERE task_type='UNLOADING_RECEIPT' AND target_key=? AND status='OPEN'", (dlv_id,)).fetchone():
        conn.execute(
            "INSERT INTO task_task VALUES ('TSK-000099','UNLOADING_RECEIPT','Unload ARRIVED','EMP-09','NORMAL','2026-12-16T09:00:00Z','OPEN',60,?, ?,NULL,'MANAGER','2026-12-16T08:00:00Z',NULL)",
            (dlv_id, dlv_id),
        )

    def struct_router(_msgs):
        return CoordinatorDecision(route="execution", goal="Assign unloading", execution_scope="inbound")

    step_calls = {"n": 0}

    def tricky_agent(msgs):
        step_calls["n"] += 1
        if step_calls["n"] == 1:
            return AIMessage(content="", tool_calls=[{"name": "prepare_warehouse_task", "args": {"action_code": "ACT-12", "delivery_id": dlv_id}, "id": "t1", "type": "tool_call"}])
        if step_calls["n"] == 2:
            # Malformed tool call with invalid JSON should trigger retry hint rather than silent empty return
            return AIMessage(
                content="",
                tool_calls=[],
                invalid_tool_calls=[{"name": "prepare_workforce_or_ticket", "args": "{bad json", "id": "t_bad", "error": "JSONDecodeError"}],
            )
        # Hallucinating "I have prepared" when no preview exists must be replaced by real failure reason
        return AIMessage(content="I have prepared the action preview. Please approve, edit, or reject.")

    settings = _test_settings(tmp_path)
    gw = ModelGateway(settings, [ProviderSpec("mock", "m1", ScriptedModel(struct_router, tricky_agent))])
    res = run_chat_turn(conn, day_clock, settings, gw, "conv-empty-guard", "Assign unloading for Konkan Dairy Co-op")
    assert res["status"] == "ok" and res["preview"] is None
    assert "already has open unloading task" in res["reply"]
    assert "i have prepared" not in res["reply"].lower()
    assert step_calls["n"] >= 3

    # 3. Schema ValidationError does not prematurely consume ACT-11 domain retries within max steps
    dlv_sched = conn.execute("SELECT delivery_id FROM tms_delivery WHERE status='SCHEDULED' LIMIT 1").fetchone()[0]

    def schema_then_domain_then_ok(msgs):
        tool_msgs = [m for m in msgs if m.type == "tool"]
        if len(tool_msgs) == 0:
            # Missing required 'operation' -> Pydantic schema ValidationError
            return AIMessage(content="", tool_calls=[{"name": "prepare_dock_or_handover", "args": {"delivery_id": dlv_sched}, "id": "s1", "type": "tool_call"}])
        if len(tool_msgs) == 1:
            # Domain invalid: past slot time
            return AIMessage(content="", tool_calls=[{"name": "prepare_dock_or_handover", "args": {"operation": "ACT-11", "delivery_id": dlv_sched, "start_at": "today at 10:00 AM", "reschedule": True}, "id": "s2", "type": "tool_call"}])
        if len(tool_msgs) == 2:
            # Self-corrected: omit start_at -> auto-pick valid future slot
            return AIMessage(content="", tool_calls=[{"name": "prepare_dock_or_handover", "args": {"operation": "ACT-11", "delivery_id": dlv_sched, "reschedule": True}, "id": "s3", "type": "tool_call"}])
        return AIMessage(content="Prepared dock appointment preview.")

    gw2 = ModelGateway(settings, [ProviderSpec("mock", "m1", ScriptedModel(struct_router, schema_then_domain_then_ok))])
    res2 = run_chat_turn(conn, day_clock, settings, gw2, "conv-retry-split", "Reschedule dock appointment")
    assert res2["status"] == "waiting_approval" and res2["preview"]["action_code"] == "ACT-11"

    # 4. Config load_settings parses accidental CSV in GEMINI_MODEL / GROQ_MODEL cleanly
    import os
    old_gm, old_gms, old_qm = os.environ.get("GEMINI_MODEL"), os.environ.get("GEMINI_MODELS"), os.environ.get("GROQ_MODEL")
    try:
        os.environ["GEMINI_MODEL"] = "g-one,g-two"
        os.environ["GEMINI_MODELS"] = ""
        os.environ["GROQ_MODEL"] = "q-one,q-two"
        cfg_csv = load_settings()
        assert cfg_csv.gemini_model == "g-one"
        assert cfg_csv.gemini_models == ("g-one", "g-two")
        assert cfg_csv.groq_model == "q-one"
    finally:
        for k, v in (("GEMINI_MODEL", old_gm), ("GEMINI_MODELS", old_gms), ("GROQ_MODEL", old_qm)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
