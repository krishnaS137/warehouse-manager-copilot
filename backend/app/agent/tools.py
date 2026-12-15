"""Common, composable tools for Insights (read-only) and Execution (lookup + prepare-only)."""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Optional

from langchain_core.tools import tool
from pydantic import BaseModel, ConfigDict, Field

from app.clock import Clock
from app.db import audit, transaction
from app.domain import resolve_staff_candidates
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
    action_code: str = Field(..., description="Action code such as ACT-11, ACT-12, ACT-14, ACT-15, ACT-16, ACT-17, ACT-20, ACT-21, ACT-22, ACT-23, ACT-24, ACT-25, ACT-27, ACT-28, ACT-29.")
    params: BatchActionParams = Field(default_factory=BatchActionParams, description="Parameters matching that action code (e.g., {'order_id': 'SO-000576', 'operator': 'Ravi Naik'} or {'sku_id': 'SKU-1015', 'qty': 500, 'source': 'RSV-B', 'target': 'RSV-A'}). Use 'source' and 'target' for locations.")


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
        compact.append({
            "position": idx,
            "entity_id": eid,
            "summary": {k: v for k, v in it.items() if k != "lines" and not isinstance(v, list)},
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
        if record_items and res.get("items"):
            _record_list(working_memory, res["capability"], res["as_of"], res["items"])
        _audit_tool(name, args, res.get("status", "ok"))
        return json.dumps(res)

    def _run_prepare(action_code: str, params: dict) -> str:
        res = prepare_preview(
            conn, clock, conversation_id, correlation_id, action_code, params,
            supersede_preview_id=supersede_preview_id,
        )
        if res.get("status") == "ready":
            capture["preview"] = res["preview"]
            working_memory.setdefault("recent_refs", []).append(res["preview"]["preview_id"])
        _audit_tool(f"prepare:{action_code}", params, res.get("status", "unknown"))
        return json.dumps(res)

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
    def tool_lookup_records(
        entity_type: str,
        ref_id: Optional[str] = None,
        zone_code: Optional[str] = None,
        sku_id: Optional[str] = None,
        status: Optional[str] = None,
        empty_only: Optional[bool] = None,
        limit: int = 25,
    ) -> str:
        """Read-only lookup with SQL filtering before LIMIT. Supports exact IDs, name/SKU search for sku/batch/staff/contact, and zone_code/sku_id/empty_only filters for bin (e.g. zone_code='RSV-B' or 'Reserve Zone B', sku_id='SKU-1022' or 'Cough Syrup', empty_only=True), plus status/sku_id filters for orders/tasks/transfers/batches. For task, status accepts comma-separated DB values from OPEN, IN_PROGRESS, BLOCKED, DONE, CANCELLED (omit status to list all). Entity types: staff, sku, bin, dock, equipment, contact, delivery, appointment, order, dispatch_slot, handover, task, ticket, count, discrepancy, adjustment, disposal, transfer, coverage, return, batch, history, outbox, audit."""
        filters = {k: v for k, v in {"zone_code": zone_code, "sku_id": sku_id, "status": status, "empty_only": empty_only}.items() if v is not None}
        res = lookup_records(conn, clock, entity_type, ref_id, limit, filters=filters or None)
        _audit_tool("lookup_records", {"entity_type": entity_type, "ref_id": ref_id, **filters}, res.get("status", "ok"))
        return json.dumps(res)

    @tool
    def tool_get_conversation_lists(capability: Optional[str] = None) -> str:
        """Retrieve numbered displayed result lists from conversation memory to resolve 'first one', 'second', or historical questions."""
        lists = working_memory.get("displayed_lists", [])
        if capability:
            lists = [l for l in lists if l["capability"].upper() == capability.upper()]
        return json.dumps({"displayed_lists": lists, "focus": working_memory.get("focus"), "recent_refs": working_memory.get("recent_refs", [])})

    # --- Execution Lookup + 7 Common Mock-System Preparation Tools -----------

    @tool
    def tool_resolve_staff(query: Optional[str] = None, required_skill: Optional[str] = None, at_iso: Optional[str] = None) -> str:
        """Check staff candidates by name/ID, skill (RECEIVING,FORKLIFT,PICKING,PACKING,LOADING,QC,RETURNS,COUNTING,SUPERVISION), shift roster, and workload."""
        from app.domain import parse_iso
        at_dt = parse_iso(at_iso) if at_iso else None
        res = resolve_staff_candidates(conn, clock, query=query, required_skill=required_skill, at_utc=at_dt)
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
        """Prepare preview for dock/dispatch/handover: operation in {'ACT-11' (inbound apt), 'ACT-24' (dispatch slot+load), 'ACT-25' (shipment handover)}."""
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
        destination_bin_id: Optional[str] = None,
        source: Optional[str] = None,
        target: Optional[str] = None,
        pick_bin_id: Optional[str] = None,
        source_bin_id: Optional[str] = None,
        target_kind: Optional[str] = None,
        target_id: Optional[str] = None,
        order_id: Optional[str] = None,
        return_id: Optional[str] = None,
        operator: Optional[str] = None,
        due_at: Optional[str] = None,
        reason: Optional[str] = None,
        items: Optional[list[dict]] = None,
    ) -> str:
        """Prepare preview for warehouse task: ACT-12 (unload), ACT-14 (QC), ACT-15 (putaway), ACT-16 (replenish; use source/target or pass items=[{sku_id, qty}, ...] to batch multiple products into ONE preview), ACT-17 (cycle count), ACT-21 (pick), ACT-23 (pack), ACT-26 (return inspect)."""
        code = action_code.strip().upper()
        params_map = {
            "ACT-12": {"delivery_id": delivery_id, "operator": operator, "due_at": due_at},
            "ACT-14": {"batch_id": batch_id, "operator": operator, "due_at": due_at, "reason": reason},
            "ACT-15": {"sku_id": sku_id, "qty": qty, "destination_bin_id": destination_bin_id or target, "operator": operator, "due_at": due_at},
            "ACT-16": {"sku_id": sku_id, "source": source or source_bin_id, "target": target or pick_bin_id, "qty": qty, "items": items, "operator": operator, "due_at": due_at},
            "ACT-17": {"target_kind": target_kind, "target_id": target_id, "operator": operator, "due_at": due_at},
            "ACT-21": {"order_id": order_id, "operator": operator, "due_at": due_at},
            "ACT-23": {"order_id": order_id, "operator": operator, "due_at": due_at},
            "ACT-26": {"return_id": return_id, "qty": qty, "operator": operator, "due_at": due_at},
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
        bin_id: Optional[str] = None,
        batch_id: Optional[str] = None,
        batch_changes: Optional[list[dict]] = None,
        request_type: Optional[str] = None,
        source: Optional[str] = None,
        target: Optional[str] = None,
        source_bin_id: Optional[str] = None,
        target_bin_id: Optional[str] = None,
        from_loc: Optional[str] = None,
        to_loc: Optional[str] = None,
        qty: Optional[int] = None,
        reason: Optional[str] = None,
        note: Optional[str] = None,
    ) -> str:
        """Prepare preview for stock control: ACT-13 (receipt discrepancy), ACT-18 (adjustment), ACT-19 (quarantine/disposal), ACT-20 (transfer). Use 'source' and 'target' for locations."""
        code = action_code.strip().upper()
        src = source or source_bin_id or from_loc
        tgt = target or target_bin_id or to_loc
        params_map = {
            "ACT-13": {"delivery_id": delivery_id, "sku_id": sku_id, "disc_type": disc_type, "qty": qty, "notes": note},
            "ACT-18": {"cnt_id": cnt_id, "bin_id": bin_id, "sku_id": sku_id, "batch_id": batch_id, "batch_changes": batch_changes, "reason": reason},
            "ACT-19": {"request_type": request_type, "batch_id": batch_id, "source": src, "target": tgt, "qty": qty, "reason": reason, "note": note},
            "ACT-20": {"sku_id": sku_id, "batch_id": batch_id, "qty": qty, "source": src, "target": tgt},
        }
        if code not in params_map:
            return json.dumps({"status": "invalid", "reason": f"Unsupported stock control action_code {code}."})
        return _run_prepare(code, {k: v for k, v in params_map[code].items() if v is not None})

    @tool
    def prepare_order_priority(order_id: str, new_priority: str, reason: str) -> str:
        """ACT-22: Prepare preview to reprioritise an OPEN or PICKING outbound order (LOW, NORMAL, HIGH, URGENT)."""
        return _run_prepare("ACT-22", {"order_id": order_id, "new_priority": new_priority, "reason": reason})

    @tool
    def prepare_workforce_or_ticket(
        action_code: str,
        mode: Optional[str] = None,
        work_date: Optional[str] = None,
        shift_code: Optional[str] = None,
        skill: Optional[str] = None,
        headcount: Optional[int] = None,
        task_ids: Optional[list[str]] = None,
        new_owner: Optional[str] = None,
        ticket_type: Optional[str] = None,
        target_kind: Optional[str] = None,
        target_id: Optional[str] = None,
        severity: Optional[str] = None,
        description: Optional[str] = None,
        owner: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> str:
        """Prepare preview for ACT-27 (COVERAGE or REASSIGN tasks) or ACT-28 (MAINTENANCE or SAFETY ticket)."""
        code = action_code.strip().upper()
        if code == "ACT-27":
            params = {"mode": mode, "work_date": work_date, "shift_code": shift_code, "skill": skill, "headcount": headcount, "task_ids": task_ids, "new_owner": new_owner, "reason": reason}
        elif code == "ACT-28":
            params = {"ticket_type": ticket_type, "target_kind": target_kind, "target_id": target_id, "severity": severity, "description": description, "owner": owner}
        else:
            return json.dumps({"status": "invalid", "reason": "action_code must be ACT-27 or ACT-28."})
        return _run_prepare(code, {k: v for k, v in params.items() if v is not None})

    @tool
    def prepare_record_update_or_close(
        entity_ref: str,
        operation: str,
        note: Optional[str] = None,
        new_status: Optional[str] = None,
        new_owner: Optional[str] = None,
        received_lines: Optional[list[dict]] = None,
        counted_bins: Optional[list[dict]] = None,
        result: Optional[str] = None,
        picked_lines: Optional[list[dict]] = None,
        outcome: Optional[str] = None,
        destination_bin_id: Optional[str] = None,
    ) -> str:
        """ACT-29: Prepare preview to UPDATE, ESCALATE, or CLOSE (simulated floor confirmation) an existing TSK-, TKT-, ADJ-, QDR-, TRF-, or COV- record."""
        params = {
            "entity_ref": entity_ref, "operation": operation, "note": note,
            "new_status": new_status, "new_owner": new_owner,
            "received_lines": received_lines, "counted_bins": counted_bins,
            "result": result, "picked_lines": picked_lines,
            "outcome": outcome, "destination_bin_id": destination_bin_id,
        }
        return _run_prepare("ACT-29", {k: v for k, v in params.items() if v is not None})

    @tool
    def prepare_batch_actions(actions: list[BatchActionItem]) -> str:
        """Prepare ONE combined atomic preview for MULTIPLE requested actions in a single turn. Each item MUST have {"action_code": "ACT-XX", "params": {...}} with all required parameters (for ACT-20 transfers: sku_id, qty, source, target)."""
        raw = []
        for a in actions:
            d = a.model_dump() if hasattr(a, "model_dump") else dict(a)
            if isinstance(d.get("params"), dict):
                d["params"] = {k: v for k, v in d["params"].items() if v is not None}
            raw.append(d)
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
        """Prepare preview for mock outbox messages: ACT-30 (daily performance summary) or EXT-01 (supplier/carrier message)."""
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
    ]
    execution_tools = [
        tool_lookup_records, tool_get_conversation_lists, tool_resolve_staff,
        tool_inventory_and_bins, tool_outbound_orders, tool_inbound_deliveries, tool_staffing_and_workload,
        prepare_dock_or_handover, prepare_warehouse_task, prepare_stock_control_request,
        prepare_order_priority, prepare_workforce_or_ticket, prepare_record_update_or_close,
        prepare_outbox_message, prepare_batch_actions,
    ]
    return insights_tools, execution_tools, capture