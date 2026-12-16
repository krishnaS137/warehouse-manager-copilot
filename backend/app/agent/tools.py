"""Common, composable tools for Insights (read-only) and Execution (lookup + prepare-only)."""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
import json
import sqlite3
from typing import Any, Optional

from langchain_core.tools import tool
from pydantic import BaseModel, ConfigDict, Field

from app.clock import Clock
from app.db import audit, transaction
from app.domain import IST, resolve_staff_candidates, summarize_qualified_staff
from app.insights import (
    ins_01_inbound_status,
    ins_02_daily_plan_comparison,
    ins_03_order_risk,
    ins_04_sku_and_pick_bin_stock,
    ins_05_zone_capacity,
    ins_06_stock_age_expiry,
    ins_07_count_discrepancies,
    ins_08_picking_performance,
    ins_09_staffing_workload,
    ins_10_operational_priorities,
    lookup_records,
)
from app.previews import prepare_preview


class BatchActionParams(BaseModel):
    model_config = ConfigDict(extra="allow")

    sku_id: Optional[str] = None
    batch_id: Optional[str] = None
    qty: Optional[int] = None
    source: Optional[str] = None
    target: Optional[str] = None
    from_loc: Optional[str] = None
    to_loc: Optional[str] = None
    source_bin_id: Optional[str] = None
    target_bin_id: Optional[str] = None
    pick_bin_id: Optional[str] = None
    destination_bin_id: Optional[str] = None
    order_id: Optional[str] = None
    delivery_id: Optional[str] = None
    return_id: Optional[str] = None
    cnt_id: Optional[str] = None
    bin_id: Optional[str] = None
    dock_id: Optional[str] = None
    carrier_id: Optional[str] = None
    operator: Optional[str] = None
    start_at: Optional[str] = None
    duration_min: Optional[int] = None
    due_at: Optional[str] = None
    target_kind: Optional[str] = None
    target_id: Optional[str] = None
    items: Optional[list[dict[str, Any]]] = None
    lines: Optional[list[dict[str, Any]]] = None
    batch_changes: Optional[list[dict[str, Any]]] = None
    request_type: Optional[str] = None
    disc_type: Optional[str] = None
    new_priority: Optional[str] = None
    mode: Optional[str] = None
    work_date: Optional[str] = None
    shift_code: Optional[str] = None
    skill: Optional[str] = None
    headcount: Optional[int] = None
    task_ids: Optional[list[str]] = None
    new_owner: Optional[str] = None
    ticket_type: Optional[str] = None
    severity: Optional[str] = None
    description: Optional[str] = None
    owner: Optional[str] = None
    entity_ref: Optional[str] = None
    operation: Optional[str] = None
    new_status: Optional[str] = None
    result: Optional[str] = None
    outcome: Optional[str] = None
    report_date: Optional[str] = None
    recipient_id: Optional[str] = None
    purpose: Optional[str] = None
    draft_note: Optional[str] = None
    resend: Optional[bool] = None
    reason: Optional[str] = None
    note: Optional[str] = None
    notes: Optional[str] = None


class BatchActionItem(BaseModel):
    action_code: str = Field(
        ...,
        description="ACT-11..ACT-29, ACT-30 (daily summary only), or EXT-01 (supplier/carrier message).",
    )
    params: dict[str, Any] = Field(
        default_factory=dict,
        description="Action parameters; use 'source'/'target' for locations, or 'target_id'/'draft_note' for EXT-01.",
    )


def load_working_memory(conn: sqlite3.Connection, conversation_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT memory_json FROM sys_working_memory WHERE conversation_id=?", (conversation_id,)).fetchone()
    if row:
        return json.loads(row["memory_json"])
    return {"displayed_lists": [], "recent_refs": [], "focus": None}


def save_working_memory(conn: sqlite3.Connection, clock: Clock, conversation_id: str, mem: dict[str, Any]) -> None:
    mem["displayed_lists"] = mem.get("displayed_lists", [])[-10:]
    mem["recent_refs"] = mem.get("recent_refs", [])[-15:]
    with transaction(conn):
        conn.execute(
            "INSERT INTO sys_working_memory VALUES (?,?,?) "
            "ON CONFLICT(conversation_id) DO UPDATE SET memory_json=excluded.memory_json, updated_at=excluded.updated_at",
            (conversation_id, json.dumps(mem), clock.now_iso()),
        )


_LIST_SUMMARY_KEYS = (
    "name",
    "sku_name",
    "customer_name",
    "supplier_name",
    "full_name",
    "status",
    "priority",
    "bin_id",
    "sku_id",
    "batch_id",
    "qty",
    "expiry_date",
    "title",
    "days_left",
    "available",
    "shortfall",
    "hours_late",
    "open_replenishment_task_id",
)


def _strip_empty_fields(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if v is None or v == "" or v == [] or v == {}:
                continue
            cleaned = _strip_empty_fields(v)
            if cleaned is None or cleaned == "" or cleaned == [] or cleaned == {}:
                continue
            out[k] = cleaned
        return out
    if isinstance(obj, list):
        return [_strip_empty_fields(x) for x in obj]
    return obj


def _compact_insight_for_llm(res: dict[str, Any]) -> str:
    """Strip UI/API envelope bloat and cap verbose lists while preserving IC-4/UJ-13 rules."""
    cap = res.get("capability", "")
    status = res.get("status", "ok")
    missing = res.get("missing") or []
    items = res.get("items") or []
    metrics = dict(res.get("metrics") or {})

    # Preserve non-OK staffing rows first when INS-09 has many OK shift/skill entries
    if cap == "INS-09" and len(items) > 8:
        flagged = [it for it in items if it.get("status") != "OK"]
        ok_count = len(items) - len(flagged)
        shown_items = flagged[:15]
        if ok_count > 0:
            metrics["ok_shift_skill_rows"] = ok_count
    elif cap == "INS-06" and len(items) > 12:
        # Prioritize NEAR_EXPIRY & AGEING ahead of SLOW_MOVING-only items
        urgent = [it for it in items if any(f in ("NEAR_EXPIRY", "AGEING") for f in it.get("flags", []))]
        rest = [it for it in items if it not in urgent]
        shown_items = (urgent + rest)[:12]
    else:
        shown_items = items[:15]

    compact_items = []
    for it in shown_items:
        row = dict(it)
        if cap == "INS-04":
            for zkey in ("expired", "quarantined", "damaged", "return_pending", "on_hold", "staged", "open_transfer_qty", "wh2_qty"):
                if row.get(zkey) == 0:
                    row.pop(zkey, None)
        if cap == "INS-03" and isinstance(row.get("lines"), list):
            short_lines = [
                {"sku_id": l.get("sku_id"), "sku_name": l.get("sku_name"), "shortfall": l.get("shortfall")}
                for l in row["lines"]
                if (l.get("shortfall") or 0) > 0
            ]
            if short_lines:
                row["lines"] = short_lines
            else:
                row.pop("lines", None)
        if cap == "INS-01" and len(shown_items) > 5 and isinstance(row.get("lines"), list):
            row["line_count"] = len(row["lines"])
            row.pop("lines", None)
        compact_items.append(_strip_empty_fields(row))

    if cap == "INS-06" and isinstance(metrics.get("expired_items"), list):
        metrics["expired_items"] = [_strip_empty_fields(e) for e in metrics["expired_items"][:10]]

    out: dict[str, Any] = {
        "status": status,
        "capability": cap,
        "period": res.get("period"),
        "items": compact_items,
    }
    if len(items) > len(shown_items):
        out["total_items"] = len(items)
        out["truncated"] = True
    if metrics:
        out["metrics"] = _strip_empty_fields(metrics)
    if missing:
        out["missing"] = missing
    if status in ("empty", "missing_data") or missing:
        out["rule_description"] = res.get("rule_description")
    recs = res.get("recommendations") or []
    if recs:
        out["recommendations"] = recs[:3]
    return json.dumps(_strip_empty_fields(out), separators=(",", ":"))


def _compact_lookup_for_llm(res: dict[str, Any], ref_id: str | None) -> str:
    records = res.get("records") or []
    compact_recs = []
    for r in records[:15]:
        row = dict(r)
        if res.get("entity_type") == "audit" and not ref_id:
            row.pop("detail_json", None)
        compact_recs.append(_strip_empty_fields(row))
    out = {
        "status": res.get("status"),
        "entity_type": res.get("entity_type"),
        "count": res.get("count", len(records)),
        "records": compact_recs,
    }
    return json.dumps(_strip_empty_fields(out), separators=(",", ":"))


_EXEC_INSIGHT_TOOLS = frozenset({
    "tool_inventory_and_bins",
    "tool_outbound_orders",
    "tool_inbound_deliveries",
    "tool_staffing_and_workload",
    "tool_stock_age_and_expiry",
})


def select_execution_tools(execution_tools: list[Any], scope: str | None, has_insights: bool = False) -> list[Any]:
    """Return a focused subset of execution tools; drop insight tools when INSIGHTS already ran."""
    base = [t for t in execution_tools if not (has_insights and t.name in _EXEC_INSIGHT_TOOLS)]
    if not scope or scope == "all":
        return base
    common = {"tool_lookup_records", "tool_get_conversation_lists", "tool_resolve_staff"}
    scope_map = {
        "inbound": common | {"tool_inbound_deliveries", "prepare_dock_or_handover", "prepare_warehouse_task", "prepare_stock_control_request", "prepare_workforce_or_ticket", "prepare_record_update_or_close", "prepare_outbox_message", "prepare_batch_actions"},
        "outbound": common | {"tool_outbound_orders", "tool_inventory_and_bins", "prepare_dock_or_handover", "prepare_warehouse_task", "prepare_order_priority", "prepare_workforce_or_ticket", "prepare_record_update_or_close", "prepare_outbox_message", "prepare_batch_actions"},
        "stock": common | {"tool_inventory_and_bins", "tool_stock_age_and_expiry", "prepare_warehouse_task", "prepare_stock_control_request", "prepare_workforce_or_ticket", "prepare_record_update_or_close", "prepare_batch_actions"},
        "workforce_ticket": common | {"tool_staffing_and_workload", "prepare_workforce_or_ticket", "prepare_record_update_or_close", "prepare_batch_actions"},
        "comms": common | {"tool_inbound_deliveries", "tool_outbound_orders", "prepare_outbox_message", "prepare_batch_actions"},
    }
    allowed = scope_map.get(scope)
    if not allowed:
        return base
    return [t for t in base if t.name in allowed]


def _record_list(mem: dict[str, Any], capability: str, as_of: str, items: list[dict]) -> None:
    if not items:
        return
    compact = []
    for idx, it in enumerate(items[:25], start=1):
        eid = (
            it.get("delivery_id") or it.get("order_id") or it.get("sku_id") or it.get("zone_code")
            or it.get("batch_id") or it.get("cnt_id") or it.get("staff_id") or it.get("target_id")
            or it.get("task_id") or it.get("tkt_id") or it.get("rtn_id") or str(idx)
        )
        summary = {k: it[k] for k in _LIST_SUMMARY_KEYS if it.get(k) not in (None, "")}
        compact.append({
            "position": idx,
            "entity_id": eid,
            "summary": summary,
        })
    mem.setdefault("displayed_lists", []).append({
        "list_no": len(mem["displayed_lists"]) + 1,
        "capability": capability,
        "as_of": as_of,
        "items": compact,
    })
    mem["displayed_lists"] = mem["displayed_lists"][-10:]
    mem["focus"] = {"capability": capability, "top_id": compact[0]["entity_id"]}


def build_toolsets(
    conn: sqlite3.Connection,
    clock: Clock,
    conversation_id: str,
    correlation_id: str,
    working_memory: dict[str, Any],
    supersede_preview_id: str | None = None,
    compact: bool = True,
) -> tuple[list[Any], list[Any], dict[str, Any]]:
    """Return (insights_tools, execution_tools, shared_capture) scoped to this request."""
    capture: dict[str, Any] = {"preview": None}

    def _audit_tool(name: str, args: dict, outcome: str) -> None:
        try:
            with transaction(conn):
                audit(conn, clock, correlation_id, "TOOL", "TOOL_CALL", name, {"args": args, "outcome": outcome})
        except Exception:
            pass

    def _run_insight(name: str, fn, args: dict, record_items: bool = True) -> str:
        res = fn()
        if record_items:
            rec_items = list(res.get("items") or [])
            if res.get("capability") == "INS-06":
                exp_items = (res.get("metrics") or {}).get("expired_items") or []
                rec_items = list(exp_items) + rec_items
            if rec_items:
                _record_list(working_memory, res["capability"], res["as_of"], rec_items)
        _audit_tool(name, args, res.get("status", "ok"))
        return _compact_insight_for_llm(res) if compact else json.dumps(res, separators=(",", ":"))

    def _run_prepare(action_code: str, params: dict) -> str:
        res = prepare_preview(
            conn, clock, conversation_id, correlation_id, action_code, params,
            supersede_preview_id=supersede_preview_id,
        )
        if res.get("status") == "ready":
            capture["preview"] = res["preview"]
            working_memory.setdefault("recent_refs", []).append(res["preview"]["preview_id"])
        _audit_tool(f"prepare:{action_code}", params, res.get("status", "unknown"))
        return json.dumps(res, separators=(",", ":"))

    # --- Shared Read-Only Insight & Lookup Tools (IC-5) -----------------------

    @tool
    def tool_inbound_deliveries(target_date: Optional[str] = None, status_filter: Optional[str] = None) -> str:
        """INS-01: Check due and overdue inbound deliveries, expected times, statuses, and missing ETAs."""
        return _run_insight("ins_01", lambda: ins_01_inbound_status(conn, clock, target_date, status_filter), {"target_date": target_date, "status_filter": status_filter})

    @tool
    def tool_daily_plan_comparison(target_date: Optional[str] = None) -> str:
        """INS-02: Compare receiving & dispatch actuals against daily plan (defaults to yesterday)."""
        return _run_insight("ins_02", lambda: ins_02_daily_plan_comparison(conn, clock, target_date), {"target_date": target_date}, record_items=False)

    @tool
    def tool_outbound_orders(horizon_hours: Optional[float] = None, at_risk_only: bool = True) -> str:
        """INS-03: Check outbound orders at risk of missing dispatch cutoffs, provisional stock shortfalls, and reasons."""
        return _run_insight("ins_03", lambda: ins_03_order_risk(conn, clock, horizon_hours, at_risk_only), {"horizon_hours": horizon_hours, "at_risk_only": at_risk_only})

    @tool
    def tool_inventory_and_bins(sku_id: Optional[str] = None, low_only: bool = True) -> str:
        """INS-04: Check SKU on-hand, usable, held, reserved, available stock and low picking bins with reserve source."""
        return _run_insight("ins_04", lambda: ins_04_sku_and_pick_bin_stock(conn, clock, sku_id, low_only), {"sku_id": sku_id, "low_only": low_only})

    @tool
    def tool_zone_capacity(zone_code: Optional[str] = None, near_full_only: bool = True) -> str:
        """INS-05: Check storage zone fill percentages (pick/reserve vs held zones separately)."""
        return _run_insight("ins_05", lambda: ins_05_zone_capacity(conn, clock, zone_code, near_full_only), {"zone_code": zone_code, "near_full_only": near_full_only})

    @tool
    def tool_stock_age_and_expiry(
        sku_id: Optional[str] = None,
        bin_id: Optional[str] = None,
        zone_code: Optional[str] = None,
    ) -> str:
        """INS-06: Check ageing (>60d), slow-moving (14d), near-expiry (<=30d), and expired batches, plus lowest-velocity stock when scoped by zone_code or bin_id."""
        return _run_insight(
            "ins_06",
            lambda: ins_06_stock_age_expiry(conn, clock, sku_id, bin_id, zone_code),
            {"sku_id": sku_id, "bin_id": bin_id, "zone_code": zone_code},
        )

    @tool
    def tool_count_discrepancies(days: int = 14, sku_id: Optional[str] = None, bin_id: Optional[str] = None) -> str:
        """INS-07: Check latest completed cycle-count discrepancies, variance %, and open adjustments."""
        return _run_insight("ins_07", lambda: ins_07_count_discrepancies(conn, clock, days, sku_id, bin_id), {"days": days, "sku_id": sku_id, "bin_id": bin_id})

    @tool
    def tool_picking_performance(start_date: Optional[str] = None, end_date: Optional[str] = None, picker_query: Optional[str] = None) -> str:
        """INS-08: Check team and per-picker units/hour and line accuracy vs standard and 7-day baseline."""
        return _run_insight("ins_08", lambda: ins_08_picking_performance(conn, clock, start_date, end_date, picker_query), {"start_date": start_date, "end_date": end_date, "picker_query": picker_query})

    @tool
    def tool_staffing_and_workload(work_date: Optional[str] = None, shift_filter: Optional[str] = None) -> str:
        """INS-09: Check shift headcount vs minimum, capacity hours, workload hours, utilization, and leave."""
        return _run_insight("ins_09", lambda: ins_09_staffing_workload(conn, clock, work_date, shift_filter), {"work_date": work_date, "shift_filter": shift_filter})

    @tool
    def tool_operational_priorities() -> str:
        """INS-10: Rank today's top operational risks across tickets, deadlines, orders, stock, and shifts."""
        return _run_insight("ins_10", lambda: ins_10_operational_priorities(conn, clock), {})

    @tool
    def tool_lookup_records(entity_type: str, ref_id: Optional[str] = None, limit: int = 10) -> str:
        """Read-only lookup by ID, name/SKU search (sku/batch/bin/staff/contact), or omit ref_id to list recent records. Types: staff, sku, bin, dock, equipment, contact, delivery, appointment, order, dispatch_slot, handover, task, ticket, count, discrepancy, adjustment, disposal, transfer, coverage, return, batch, history, outbox, audit."""
        res = lookup_records(conn, clock, entity_type, ref_id, limit)
        _audit_tool("lookup_records", {"entity_type": entity_type, "ref_id": ref_id}, res.get("status", "ok"))
        return _compact_lookup_for_llm(res, ref_id) if compact else json.dumps(res, separators=(",", ":"))

    @tool
    def tool_get_conversation_lists(
        capability: Optional[str] = None,
        latest_only: bool = True,
    ) -> str:
        """Retrieve numbered result lists from conversation memory to resolve 'first one', 'second', or follow-ups."""
        lists = working_memory.get("displayed_lists", [])
        if capability:
            cap = capability.strip().upper()
            lists = [l for l in lists if l["capability"].upper() == cap]
            if latest_only:
                lists = lists[-1:]
        elif latest_only:
            lists = lists[-2:]

        compact_lists = []
        for l in lists:
            items = l.get("items", [])
            shown = items[:10] if latest_only else items
            compact_lists.append({
                "list_no": l["list_no"],
                "capability": l["capability"],
                "as_of": l["as_of"],
                "total_items": len(items),
                "items": shown,
            })

        recent_refs = working_memory.get("recent_refs", [])
        if latest_only:
            recent_refs = recent_refs[-5:]
        _audit_tool("get_conversation_lists", {"capability": capability, "latest_only": latest_only}, "ok")
        return json.dumps(
            {
                "displayed_lists": compact_lists,
                "focus": working_memory.get("focus"),
                "recent_refs": recent_refs,
            },
            separators=(",", ":"),
        )

    # --- Execution Lookup + 7 Common Mock-System Preparation Tools -----------

    @tool
    def tool_resolve_staff(query: Optional[str] = None, required_skill: Optional[str] = None, at_iso: Optional[str] = None) -> str:
        """Find/check staff by name/ID, skill (RECEIVING,FORKLIFT,PICKING,PACKING,LOADING,QC,RETURNS,COUNTING,SUPERVISION), shift roster, and workload. Omit query to list all eligible/qualified staff; omit at_iso to check current/next operating shift."""
        from app.domain import resolve_datetime_input
        if at_iso:
            try:
                at_dt = resolve_datetime_input(at_iso, clock, date_only_time=time(9, 0))
            except ValueError as exc:
                return json.dumps({"status": "invalid", "reason": str(exc)})
        else:
            at_dt = None
        res = resolve_staff_candidates(conn, clock, query=query, required_skill=required_skill, at_utc=at_dt)
        if res.get("status") == "outside_hours" and at_dt is None:
            tz = getattr(clock, "tz", None) or getattr(clock, "_tz", IST)
            now_local = clock.now().astimezone(tz)
            next_date = now_local.date() if now_local.time() < time(6, 0) else (now_local.date() + timedelta(days=1))
            next_utc = datetime.combine(next_date, time(8, 0), tzinfo=tz).astimezone(timezone.utc)
            res["next_operating_shift"] = resolve_staff_candidates(
                conn, clock, query=query, required_skill=required_skill, at_utc=next_utc
            )
        if res.get("status") in ("outside_hours", "no_eligible_staff", "ineligible") or len(res.get("candidates") or []) <= 1:
            res["qualified_staff"] = summarize_qualified_staff(conn, clock, query=query, required_skill=required_skill)
        _audit_tool("resolve_staff", {"query": query, "skill": required_skill}, res.get("status", "ok"))
        return json.dumps(res)

    @tool
    def prepare_dock_or_handover(
        operation: str,
        delivery_id: Optional[str] = None,
        order_id: Optional[str] = None,
        dock_id: Optional[str] = None,
        carrier_id: Optional[str] = None,
        start_at: Optional[str] = None,
        duration_min: Optional[int] = None,
        operator: Optional[str] = None,
        reference_no: Optional[str] = None,
        reschedule: bool = False,
    ) -> str:
        """Prepare preview: ACT-11 (inbound apt), ACT-24 (dispatch slot+load), ACT-25 (handover). Pass supplier/customer/dock names into delivery_id/order_id/dock_id; start_at accepts ISO or natural time (e.g. 'tomorrow at 10:00 AM'); optional fields auto-resolve."""
        op = operation.strip().upper()
        if op == "ACT-11":
            return _run_prepare("ACT-11", {"delivery_id": delivery_id, "dock_id": dock_id, "start_at": start_at, "duration_min": duration_min, "reschedule": reschedule})
        if op == "ACT-24":
            return _run_prepare("ACT-24", {"order_id": order_id, "dock_id": dock_id, "carrier_id": carrier_id, "start_at": start_at, "duration_min": duration_min, "operator": operator})
        if op == "ACT-25":
            return _run_prepare("ACT-25", {"order_id": order_id, "carrier_id": carrier_id, "reference_no": reference_no})
        return json.dumps({"status": "invalid", "reason": "operation must be ACT-11, ACT-24, or ACT-25."})

    @tool
    def prepare_warehouse_task(
        action_code: str,
        delivery_id: Optional[str] = None,
        batch_id: Optional[str] = None,
        sku_id: Optional[str] = None,
        qty: Optional[int] = None,
        source: Optional[str] = None,
        target: Optional[str] = None,
        target_kind: Optional[str] = None,
        order_id: Optional[str] = None,
        return_id: Optional[str] = None,
        operator: Optional[str] = None,
        due_at: Optional[str] = None,
        reason: Optional[str] = None,
        items: Optional[list[dict]] = None,
    ) -> str:
        """Prepare task preview: ACT-12 (unload), ACT-14 (QC), ACT-15 (putaway), ACT-16 (replenish; items=[{sku_id,qty}] for multi-SKU), ACT-17 (count), ACT-21 (pick), ACT-23 (pack), ACT-26 (return). Names ok; due_at accepts ISO or relative time; bins/batches/qty/staff auto-resolved."""
        code = action_code.strip().upper()
        params_map = {
            "ACT-12": {"delivery_id": delivery_id, "operator": operator, "due_at": due_at},
            "ACT-14": {"batch_id": batch_id, "sku_id": sku_id, "delivery_id": delivery_id, "bin_id": source, "operator": operator, "due_at": due_at, "reason": reason},
            "ACT-15": {"sku_id": sku_id, "delivery_id": delivery_id, "qty": qty, "destination_bin_id": target, "operator": operator, "due_at": due_at},
            "ACT-16": {"sku_id": sku_id, "source": source, "target": target, "qty": qty, "items": items, "operator": operator, "due_at": due_at},
            "ACT-17": {"target_kind": target_kind, "target_id": target or sku_id, "operator": operator, "due_at": due_at},
            "ACT-21": {"order_id": order_id, "operator": operator, "due_at": due_at},
            "ACT-23": {"order_id": order_id, "operator": operator, "due_at": due_at},
            "ACT-26": {"return_id": return_id, "sku_id": sku_id, "qty": qty, "operator": operator, "due_at": due_at},
        }
        if code not in params_map:
            return json.dumps({"status": "invalid", "reason": f"Unsupported task action_code {code}."})
        return _run_prepare(code, {k: v for k, v in params_map[code].items() if v is not None})

    @tool
    def prepare_stock_control_request(
        action_code: str,
        delivery_id: Optional[str] = None,
        sku_id: Optional[str] = None,
        disc_type: Optional[str] = None,
        cnt_id: Optional[str] = None,
        batch_id: Optional[str] = None,
        batch_changes: Optional[list[dict]] = None,
        request_type: Optional[str] = None,
        source: Optional[str] = None,
        target: Optional[str] = None,
        qty: Optional[int] = None,
        reason: Optional[str] = None,
        note: Optional[str] = None,
    ) -> str:
        """Prepare stock control: ACT-13 (discrepancy), ACT-18 (adjustment), ACT-19 (quarantine/disposal), ACT-20 (transfer). Names & omitted bins/batches/qty auto-resolved from DB."""
        code = action_code.strip().upper()
        params_map = {
            "ACT-13": {"delivery_id": delivery_id, "sku_id": sku_id, "disc_type": disc_type, "qty": qty, "notes": note},
            "ACT-18": {"cnt_id": cnt_id, "bin_id": source, "sku_id": sku_id, "batch_id": batch_id, "batch_changes": batch_changes, "reason": reason},
            "ACT-19": {"request_type": request_type, "sku_id": sku_id, "batch_id": batch_id, "source": source, "target": target, "qty": qty, "reason": reason, "note": note},
            "ACT-20": {"sku_id": sku_id, "batch_id": batch_id, "qty": qty, "source": source, "target": target},
        }
        if code not in params_map:
            return json.dumps({"status": "invalid", "reason": f"Unsupported stock control action_code {code}."})
        return _run_prepare(code, {k: v for k, v in params_map[code].items() if v is not None})

    @tool
    def prepare_order_priority(order_id: Optional[str] = None, new_priority: Optional[str] = None, reason: Optional[str] = None) -> str:
        """ACT-22: Reprioritise OPEN/PICKING order (LOW, NORMAL, HIGH, URGENT). Order name/priority/reason auto-resolved if omitted."""
        return _run_prepare("ACT-22", {k: v for k, v in {"order_id": order_id, "new_priority": new_priority, "reason": reason}.items() if v is not None})

    @tool
    def prepare_workforce_or_ticket(
        action_code: str,
        mode: Optional[str] = None,
        work_date: Optional[str] = None,
        shift_code: Optional[str] = None,
        skill: Optional[str] = None,
        headcount: Optional[int] = None,
        task_ids: Optional[list[str]] = None,
        from_owner: Optional[str] = None,
        new_owner: Optional[str] = None,
        ticket_type: Optional[str] = None,
        target_kind: Optional[str] = None,
        target_id: Optional[str] = None,
        severity: Optional[str] = None,
        description: Optional[str] = None,
        owner: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> str:
        """Prepare ACT-27 (COVERAGE or REASSIGN tasks) or ACT-28 (MAINTENANCE/SAFETY ticket). For task reassignment, use action_code='ACT-27', mode='REASSIGN' (omit new_owner to auto-pick an eligible replacement). work_date accepts YYYY-MM-DD or today/tomorrow."""
        code = action_code.strip().upper()
        if code == "ACT-27":
            params = {"mode": mode, "work_date": work_date, "shift_code": shift_code, "skill": skill, "headcount": headcount, "task_ids": task_ids, "from_owner": from_owner, "new_owner": new_owner, "reason": reason}
        elif code == "ACT-28":
            params = {"ticket_type": ticket_type, "target_kind": target_kind, "target_id": target_id, "severity": severity, "description": description, "owner": owner}
        else:
            return json.dumps({"status": "invalid", "reason": "action_code must be ACT-27 or ACT-28."})
        return _run_prepare(code, {k: v for k, v in params.items() if v is not None})

    @tool
    def prepare_record_update_or_close(
        entity_ref: Optional[str] = None,
        operation: str = "CLOSE",
        note: Optional[str] = None,
        new_status: Optional[str] = None,
        new_owner: Optional[str] = None,
        received_lines: Optional[list[dict]] = None,
        counted_bins: Optional[list[dict]] = None,
        result: Optional[str] = None,
        picked_lines: Optional[list[dict]] = None,
        outcome: Optional[str] = None,
        target: Optional[str] = None,
    ) -> str:
        """ACT-29: UPDATE, ESCALATE, or CLOSE a task, ticket, or pending request (use ACT-27 REASSIGN via prepare_workforce_or_ticket to reassign tasks to another employee)."""
        params = {
            "entity_ref": entity_ref, "operation": operation, "note": note,
            "new_status": new_status, "new_owner": new_owner,
            "received_lines": received_lines, "counted_bins": counted_bins,
            "result": result, "picked_lines": picked_lines,
            "outcome": outcome, "destination_bin_id": target,
        }
        return _run_prepare("ACT-29", {k: v for k, v in params.items() if v is not None})

    @tool
    def prepare_batch_actions(actions: list[BatchActionItem]) -> str:
        """Combine multiple actions into ONE atomic preview. Each item requires {"action_code": ..., "params": {...}} (use EXT-01 with target_id & draft_note for supplier/carrier messages; ACT-30 is daily summary only)."""
        raw = [a.model_dump() if hasattr(a, "model_dump") else dict(a) for a in actions]
        return _run_prepare("BATCH", {"actions": raw})

    @tool
    def prepare_outbox_message(
        action_code: str,
        report_date: Optional[str] = None,
        recipient_id: Optional[str] = None,
        target_id: Optional[str] = None,
        purpose: Optional[str] = None,
        draft_note: Optional[str] = None,
        resend: bool = False,
    ) -> str:
        """ACT-30 (daily summary) or EXT-01 (supplier/carrier message) mock outbox preview."""
        code = action_code.strip().upper()
        if code == "ACT-30":
            params = {"report_date": report_date, "recipient_id": recipient_id, "resend": resend}
        elif code == "EXT-01":
            params = {"target_id": target_id, "recipient_id": recipient_id, "purpose": purpose, "draft_note": draft_note, "resend": resend}
        else:
            return json.dumps({"status": "invalid", "reason": "action_code must be ACT-30 or EXT-01."})
        return _run_prepare(code, {k: v for k, v in params.items() if v is not None})

    insights_tools = [
        tool_inbound_deliveries, tool_daily_plan_comparison, tool_outbound_orders,
        tool_inventory_and_bins, tool_zone_capacity, tool_stock_age_and_expiry,
        tool_count_discrepancies, tool_picking_performance, tool_staffing_and_workload,
        tool_operational_priorities, tool_lookup_records, tool_get_conversation_lists,
        tool_resolve_staff,
    ]
    execution_tools = [
        tool_lookup_records, tool_get_conversation_lists, tool_resolve_staff,
        tool_inventory_and_bins, tool_outbound_orders, tool_inbound_deliveries,
        tool_staffing_and_workload, tool_stock_age_and_expiry,
        prepare_dock_or_handover, prepare_warehouse_task, prepare_stock_control_request,
        prepare_order_priority, prepare_workforce_or_ticket, prepare_record_update_or_close,
        prepare_outbox_message, prepare_batch_actions,
    ]
    return insights_tools, execution_tools, capture