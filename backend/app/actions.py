"""DRY action registry covering ACT-11..ACT-30, ACT-29 completions, and EXT-01."""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Any, Callable

from app.clock import Clock
from app.db import next_id
from app.domain import (
    IST,
    PRIORITY_RANK,
    DateOnlyValueError,
    allocate_sellable_dest_bins,
    apply_stock_move,
    bin_free_room,
    eligible_stock_rows,
    get_committed_incoming_skus,
    get_committed_outgoing,
    get_settings_map,
    parse_iso,
    resolve_date_input,
    resolve_datetime_input,
    resolve_held_dest_bin,
    resolve_sku_row,
    resolve_staff_candidates,
    resolve_zone_code,
    setting_float,
    setting_int,
    shift_for_instant,
    summarize_qualified_staff,
    validate_operating_slot,
)
from app.insights import (
    ins_02_daily_plan_comparison,
    ins_04_sku_and_pick_bin_stock,
    ins_07_count_discrepancies,
    ins_08_picking_performance,
    ins_09_staffing_workload,
    ins_10_operational_priorities,
)


@dataclass(frozen=True)
class ActionSpec:
    code: str
    prepare: Callable[[sqlite3.Connection, Clock, dict[str, Any]], dict[str, Any]]
    execute: Callable[[sqlite3.Connection, Clock, str, dict[str, Any]], tuple[str, dict[str, Any]]]


# --- Shared Helpers -----------------------------------------------------------

_FORBIDDEN_EMAIL_KEYS = frozenset({
    "email", "recipient_email", "contact_email", "to_email", "new_email", "supplier_email", "carrier_email",
})
_IDENTITY_REF_KEYS = frozenset({
    "recipient_id", "target_id", "delivery_id", "order_id", "supplier_id", "carrier_id",
    "entity_ref", "operator", "owner", "new_owner", "from_owner",
})


def validate_action_params(raw_params: dict[str, Any]) -> dict[str, Any] | None:
    """Reject chat-provided email overrides or email addresses passed as entity/contact IDs."""
    if not isinstance(raw_params, dict):
        return None
    for k, v in raw_params.items():
        if v is None or v == "":
            continue
        kl = str(k).strip().lower()
        if kl in _FORBIDDEN_EMAIL_KEYS:
            return _invalid(
                "Cannot update contact emails or send external messages to chat-provided email addresses. "
                "Only verified email addresses stored in warehouse contact records can be used.",
                wrong_action=True,
            )
        if kl in _IDENTITY_REF_KEYS and isinstance(v, str) and "@" in v:
            return _invalid(
                f"Cannot use chat-provided email address '{v.strip()}' as a contact or target. "
                "External messages can only go to verified email addresses stored in warehouse contact records.",
                wrong_action=True,
            )
    return None


def _needs(missing: list[str], reason: str, **extra) -> dict[str, Any]:
    return {"status": "needs_input", "missing_fields": missing, "reason": reason, **extra}


def _conflict(reason: str, existing_ref: str | None = None, **extra) -> dict[str, Any]:
    return {"status": "conflict", "reason": reason, "existing_ref": existing_ref, **extra}


def _invalid(reason: str, **extra) -> dict[str, Any]:
    return {"status": "invalid", "reason": reason, **extra}


def _ready(payload: dict, validated: dict, summary: str, effects: list[str], warnings: list[str] | None = None) -> dict[str, Any]:
    return {
        "status": "ready",
        "payload": payload,
        "validated": validated,
        "summary": summary,
        "effects": effects,
        "warnings": warnings or [],
    }


def _notify(
    conn: sqlite3.Connection,
    clock: Clock,
    corr_id: str,
    msg_kind: str,
    recipient_id: str,
    subject: str,
    body: str,
    linked_ref: str | None = None,
    purpose: str | None = None,
    dup_key: str | None = None,
) -> str:
    msg_id = next_id(conn, "MSG")
    conn.execute(
        "INSERT INTO task_outbox VALUES (?,?,?,?,?,?,?,?,'SENT',?,?)",
        (msg_id, msg_kind, recipient_id, subject, body, linked_ref, purpose, dup_key, corr_id, clock.now_iso()),
    )
    return msg_id


def _add_history(
    conn: sqlite3.Connection,
    clock: Clock,
    corr_id: str,
    entity_ref: str,
    note: str | None,
    old_status: str | None = None,
    new_status: str | None = None,
    old_owner: str | None = None,
    new_owner: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO task_history(entity_ref,note,old_status,new_status,old_owner,new_owner,correlation_id,created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (entity_ref, note, old_status, new_status, old_owner, new_owner, corr_id, clock.now_iso()),
    )


def _create_task(
    conn: sqlite3.Connection,
    clock: Clock,
    corr_id: str,
    task_type: str,
    title: str,
    owner_id: str,
    due_at: str,
    work_units: float,
    linked_ref: str,
    target_key: str,
    priority: str = "NORMAL",
    lines: list[dict] | None = None,
    notify_assignee: bool = True,
) -> str:
    tsk_id = next_id(conn, "TSK")
    conn.execute(
        "INSERT INTO task_task VALUES (?,?,?,?,?,?,'OPEN',?,?,?,NULL,'MANAGER',?,NULL)",
        (tsk_id, task_type, title, owner_id, priority, due_at, work_units, linked_ref, target_key, clock.now_iso()),
    )
    for idx, ln in enumerate(lines or [], start=1):
        conn.execute(
            "INSERT INTO task_line VALUES (?,?,?,?,?,?,?)",
            (tsk_id, idx, ln["sku_id"], ln["batch_id"], ln["qty"], ln["from_loc"], ln["to_loc"]),
        )
    if notify_assignee:
        _notify(
            conn, clock, corr_id, "ASSIGNEE_NOTICE", owner_id,
            f"Assigned {task_type}: {title}",
            f"Task {tsk_id} ({task_type}) assigned to you for {linked_ref}, due {due_at}.",
            linked_ref=tsk_id, purpose="ASSIGNED",
        )
    return tsk_id


def _inventory_controller_id(conn: sqlite3.Connection, clock: Clock) -> str:
    res = resolve_staff_candidates(conn, clock, required_skill="COUNTING")
    if res["status"] == "resolved":
        return res["staff"]["staff_id"]
    row = conn.execute("SELECT staff_id FROM hr_staff_skill WHERE skill='COUNTING' ORDER BY is_primary DESC, staff_id LIMIT 1").fetchone()
    return row["staff_id"] if row else "EMP-02"


def _supervisor_id(conn: sqlite3.Connection, clock: Clock, at_utc: datetime | None = None) -> str:
    res = resolve_staff_candidates(conn, clock, required_skill="SUPERVISION", at_utc=at_utc)
    if res["status"] == "resolved":
        return res["staff"]["staff_id"]
    row = conn.execute("SELECT staff_id FROM hr_staff_skill WHERE skill='SUPERVISION' ORDER BY is_primary DESC, staff_id LIMIT 1").fetchone()
    return row["staff_id"] if row else "EMP-02"


def _default_due(clock: Clock, raw_due: str | None) -> str:
    tz = getattr(clock, "tz", None) or getattr(clock, "_tz", IST)
    now_local = clock.now().astimezone(tz)
    if raw_due:
        try:
            dt = resolve_datetime_input(raw_due, clock)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except DateOnlyValueError as exc:
            if exc.resolved_date != now_local.date():
                return datetime.combine(exc.resolved_date, time(9, 0), tzinfo=tz).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    op_end = datetime.combine(now_local.date(), time(21, 59), tzinfo=tz)
    if now_local.time() < time(6, 0):
        due_local = datetime.combine(now_local.date(), time(8, 0), tzinfo=tz)
    elif now_local <= op_end:
        due_local = min(now_local + timedelta(hours=2), op_end)
    else:
        due_local = datetime.combine(now_local.date() + timedelta(days=1), time(8, 0), tzinfo=tz)
    return due_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _resolve_due(clock: Clock, raw_due: str | None) -> tuple[str | None, dict | None]:
    try:
        return _default_due(clock, raw_due), None
    except ValueError as exc:
        return None, _invalid(str(exc))


_GENERIC_STAFF_HINTS = frozenset({
    "any", "anyone", "anybody", "someone", "somebody", "someone else",
    "auto", "available", "eligible", "on shift", "on-shift", "any eligible",
    "least loaded", "least-loaded", "best", "other", "another",
})


def _clean_staff_query(raw: Any) -> str | None:
    if raw is None:
        return None
    s = " ".join(str(raw).strip().split())
    if not s or s.lower() in _GENERIC_STAFF_HINTS:
        return None
    return s


def _other_shift_staff(
    conn: sqlite3.Connection,
    clock: Clock,
    skill: str,
    exclude_staff_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    rows = summarize_qualified_staff(conn, clock, required_skill=skill)
    out: list[dict[str, Any]] = []
    for r in rows:
        if exclude_staff_ids and r["staff_id"] in exclude_staff_ids:
            continue
        out.append({
            **r,
            "on_required_shift": False,
            "shift_note": f"{r['default_shift']} shift only (not on the task's required shift)",
        })
    return out


def _task_check_dt(clock: Clock, due_iso: str) -> datetime:
    due_dt = parse_iso(due_iso)
    now_dt = clock.now()
    if due_dt < now_dt and shift_for_instant(now_dt) is not None:
        return now_dt
    return due_dt


def _resolve_staff_for_action(
    conn: sqlite3.Connection,
    clock: Clock,
    operator_query: str | None,
    skill: str,
    at_iso: str,
    warnings: list[str],
    exclude_staff_ids: set[str] | None = None,
) -> tuple[dict | None, dict | None]:
    cleaned_q = _clean_staff_query(operator_query)
    res = resolve_staff_candidates(conn, clock, query=cleaned_q, required_skill=skill, at_utc=parse_iso(at_iso))
    if res["status"] == "ambiguous":
        return None, _needs(["operator"], res["reason"], candidates=[{"staff_id": c["staff_id"], "full_name": c["full_name"], "shift": c["target_shift"], "committed_hours": c["committed_hours"]} for c in res["candidates"]])
    if res["status"] in ("not_found", "ineligible", "outside_hours", "no_eligible_staff"):
        alts = [
            {"staff_id": a["staff_id"], "full_name": a["full_name"], "shift": a["target_shift"]}
            for a in res.get("alternatives", [])
            if not exclude_staff_ids or a["staff_id"] not in exclude_staff_ids
        ]
        extra: dict[str, Any] = {"alternatives": alts}
        if not alts:
            other_shift = _other_shift_staff(conn, clock, skill, exclude_staff_ids=exclude_staff_ids)
            if other_shift:
                extra["other_shift_staff"] = other_shift
        return None, _invalid(res["reason"], **extra)
    staff = res["staff"]
    if staff["overloaded"]:
        warnings.append(f"{staff['full_name']} is already overloaded ({staff['committed_hours']:.1f}h / {staff['capacity_hours']:.1f}h).")
    return staff, None


_resolve_sku = resolve_sku_row

_GENERIC_TOP_HINTS = frozenset({
    "first", "top", "next", "all", "auto", "any", "latest", "oldest",
    "overdue", "late", "arrived", "urgent", "at risk", "at-risk",
    "expired", "held", "quarantined", "damaged", "discrepancy",
    "recount", "understaffed", "overloaded", "open", "pending",
})


def _is_generic_hint(val: Any) -> bool:
    if val is None:
        return False
    s = " ".join(str(val).strip().lower().split())
    return s in _GENERIC_TOP_HINTS or s.startswith(("the first", "first ", "top ", "all "))


def _match_named_rows(
    rows: list[sqlite3.Row],
    raw_query: str,
    text_fn: Callable[[sqlite3.Row], str],
    noise_words: frozenset[str],
) -> list[sqlite3.Row]:
    """Match rows by substring or token inclusion, falling back to noise-stripped tokens."""
    low = raw_query.strip().lower()
    direct = [r for r in rows if low in text_fn(r).lower()]
    if direct:
        return direct
    raw_toks = [t for t in re.split(r"[\s,()]+", low) if t]
    if raw_toks:
        tok_matches = [r for r in rows if all(t in text_fn(r).lower() for t in raw_toks)]
        if tok_matches:
            return tok_matches
    clean_toks = [t for t in raw_toks if t not in noise_words]
    if clean_toks and clean_toks != raw_toks:
        return [r for r in rows if all(t in text_fn(r).lower() for t in clean_toks)]
    return []


def _auto_note(raw: str | None, default_text: str, warnings: list[str], label: str = "note") -> str:
    txt = (raw or "").strip()
    if txt:
        return txt
    warnings.append(f"Auto-filled {label} ('{default_text}'). You can Edit Proposal to customize it.")
    return default_text


def _resolve_delivery_row(
    conn: sqlite3.Connection,
    clock: Clock,
    raw_query: str | None,
    *,
    exclude_statuses: tuple[str, ...] = ("RECEIVED", "CANCELLED"),
    include_only_statuses: tuple[str, ...] | None = None,
    require_no_open_unload: bool = False,
    require_unscheduled: bool = False,
    prefer_arrived: bool = False,
    require_variance: bool = False,
) -> tuple[sqlite3.Row | None, dict | None]:
    """Resolve an inbound delivery by ID, PO, supplier name, hint, or single eligible match."""
    q = (raw_query or "").strip()
    if q.upper().startswith("DLV-"):
        row = conn.execute("SELECT * FROM tms_delivery WHERE UPPER(delivery_id)=UPPER(?)", (q,)).fetchone()
        if not row:
            return None, _invalid(f"Delivery {q} not found.")
        return row, None

    ex_ph = ",".join("?" * len(exclude_statuses))
    sql = (
        f"SELECT d.*, c.name AS supplier_name "
        f"FROM tms_delivery d JOIN tms_contact c ON c.contact_id=d.supplier_id "
        f"WHERE d.status NOT IN ({ex_ph})"
    )
    params: list[Any] = list(exclude_statuses)
    if include_only_statuses:
        in_ph = ",".join("?" * len(include_only_statuses))
        sql += f" AND d.status IN ({in_ph})"
        params.extend(include_only_statuses)
    rows = conn.execute(sql, params).fetchall()

    now_iso = clock.now_iso()
    open_unloads = {
        r["target_key"]
        for r in conn.execute("SELECT target_key FROM task_task WHERE task_type='UNLOADING_RECEIPT' AND status IN ('OPEN','IN_PROGRESS','BLOCKED')")
    } if require_no_open_unload else set()
    booked_apts = {
        r["delivery_id"]: r["end_at"]
        for r in conn.execute("SELECT delivery_id, end_at FROM tms_appointment WHERE status='BOOKED'")
    } if require_unscheduled else {}
    var_dlvs = {
        r["delivery_id"]
        for r in conn.execute(
            "SELECT DISTINCT delivery_id FROM tms_delivery_line WHERE received_qty IS NOT NULL AND received_qty <> expected_qty"
        )
    } if require_variance else set()

    filtered = []
    for r in rows:
        did = r["delivery_id"]
        if require_no_open_unload and did in open_unloads:
            continue
        if require_unscheduled and did in booked_apts and booked_apts[did] >= now_iso:
            continue
        if require_variance and did not in var_dlvs:
            continue
        filtered.append(r)

    def _sort_key(r: sqlite3.Row):
        arr_rank = 0 if (prefer_arrived and r["status"] == "ARRIVED") else 1
        overdue = 0 if (r["expected_at"] and r["expected_at"] < now_iso) else 1
        return (arr_rank, overdue, 0 if r["expected_at"] else 1, r["expected_at"] or "9999", r["delivery_id"])

    filtered.sort(key=_sort_key)

    if q and not _is_generic_hint(q):
        low = q.lower()
        po_match = [r for r in filtered if r["po_id"].lower() == low]
        if po_match:
            return po_match[0], None
        dlv_noise = frozenset({"delivery", "inbound", "shipment", "the", "for", "from", "of"})
        sup_matches = _match_named_rows(filtered, q, lambda r: f"{r['po_id']} {r['supplier_id']} {r['supplier_name']}", dlv_noise)
        if not sup_matches:
            # Fall back to all active deliveries so specific conflict/status errors still surface cleanly
            all_sup = _match_named_rows(rows, q, lambda r: f"{r['po_id']} {r['supplier_id']} {r['supplier_name']}", dlv_noise)
            if all_sup:
                return all_sup[0], None
            return None, _invalid(f"No eligible inbound delivery found matching '{raw_query}'.")
        return sup_matches[0], None

    if q and _is_generic_hint(q):
        low = q.lower()
        if "arrived" in low:
            arr = [r for r in filtered if r["status"] == "ARRIVED"]
            if arr:
                return arr[0], None
        if "overdue" in low or "late" in low:
            ov = [r for r in filtered if r["expected_at"] and r["expected_at"] < now_iso]
            if ov:
                return ov[0], None
        if filtered:
            return filtered[0], None

    if len(filtered) == 1:
        return filtered[0], None
    if not filtered:
        return None, _invalid("No eligible inbound deliveries found right now.")
    cands = [
        {"delivery_id": r["delivery_id"], "supplier": r["supplier_name"], "status": r["status"], "expected_at": r["expected_at"]}
        for r in filtered[:4]
    ]
    desc = "; ".join(f"{c['supplier']} ({c['status']}, expected {c['expected_at'] or 'TBD'})" for c in cands)
    return None, _needs(["delivery_id"], f"Multiple inbound deliveries are eligible: {desc}. Tell me which supplier or say 'the most overdue one'.", candidates=cands)


def _resolve_order_row(
    conn: sqlite3.Connection,
    clock: Clock,
    raw_query: str | None,
    allowed_statuses: tuple[str, ...],
    *,
    exclude_task_type: str | None = None,
    exclude_booked_slot: bool = False,
    exclude_handover: bool = False,
    exclude_priorities: tuple[str, ...] = (),
) -> tuple[sqlite3.Row | None, dict | None]:
    """Resolve an outbound order by ID, customer name, hint, or single eligible match."""
    q = (raw_query or "").strip()
    if q.upper().startswith("SO-"):
        row = conn.execute("SELECT * FROM erp_order WHERE UPPER(order_id)=UPPER(?)", (q,)).fetchone()
        if not row:
            return None, _invalid(f"Order {q} not found.")
        return row, None

    st_ph = ",".join("?" * len(allowed_statuses))
    rows = conn.execute(
        f"SELECT o.*, c.name AS customer_name FROM erp_order o JOIN erp_customer c ON c.customer_id=o.customer_id "
        f"WHERE o.status IN ({st_ph})",
        allowed_statuses,
    ).fetchall()

    open_tasks = {
        r["target_key"]
        for r in conn.execute("SELECT target_key FROM task_task WHERE task_type=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')", (exclude_task_type,))
    } if exclude_task_type else set()
    booked_slots = {
        r["order_id"]
        for r in conn.execute("SELECT order_id FROM tms_dispatch_slot WHERE status='BOOKED'")
    } if exclude_booked_slot else set()
    handovers = {
        r["order_id"]
        for r in conn.execute("SELECT order_id FROM tms_handover")
    } if exclude_handover else set()

    filtered = [
        r for r in rows
        if r["order_id"] not in open_tasks
        and r["order_id"] not in booked_slots
        and r["order_id"] not in handovers
        and r["priority"] not in exclude_priorities
    ]
    filtered.sort(key=lambda o: (PRIORITY_RANK.get(o["priority"], 9), 0 if o["cutoff_at"] else 1, o["cutoff_at"] or "9999", o["order_id"]))

    if q and not _is_generic_hint(q):
        ord_noise = frozenset({"order", "outbound", "customer", "the", "for", "from", "of"})
        matches = _match_named_rows(filtered, q, lambda r: f"{r['customer_id']} {r['customer_name']}", ord_noise)
        if not matches:
            all_cust = _match_named_rows(rows, q, lambda r: f"{r['customer_id']} {r['customer_name']}", ord_noise)
            if all_cust:
                return all_cust[0], None
            return None, _invalid(f"No eligible customer order found matching '{raw_query}'.")
        return matches[0], None

    if q and _is_generic_hint(q) and filtered:
        return filtered[0], None

    if len(filtered) == 1:
        return filtered[0], None
    if not filtered:
        return None, _invalid(f"No eligible orders in {'/'.join(allowed_statuses)} status found.")
    cands = [
        {"order_id": r["order_id"], "customer": r["customer_name"], "priority": r["priority"], "status": r["status"], "cutoff_at": r["cutoff_at"]}
        for r in filtered[:4]
    ]
    desc = "; ".join(f"{c['customer']} ({c['priority']}, {c['status']}, cutoff {c['cutoff_at'] or 'unset'})" for c in cands)
    return None, _needs(["order_id"], f"Multiple customer orders are eligible: {desc}. Tell me which customer or say 'the top priority one'.", candidates=cands)


def _resolve_contact_row(
    conn: sqlite3.Connection,
    raw_query: str | None,
    kinds: tuple[str, ...] = ("SUPPLIER", "CARRIER"),
) -> sqlite3.Row | None:
    """Resolve a contact by ID or token-based name match within allowed contact kinds."""
    if not raw_query:
        return None
    q = raw_query.strip()
    ph = ",".join("?" * len(kinds))
    row = conn.execute(
        f"SELECT * FROM tms_contact WHERE UPPER(contact_id)=UPPER(?) AND kind IN ({ph})",
        (q, *kinds),
    ).fetchone()
    if row:
        return row
    rows = conn.execute(
        f"SELECT * FROM tms_contact WHERE kind IN ({ph}) ORDER BY contact_id",
        kinds,
    ).fetchall()
    noise = frozenset({"supplier", "carrier", "contact", "the", "for", "from", "of", "to"})
    matches = _match_named_rows(rows, q, lambda r: f"{r['contact_id']} {r['name']} {r['contact_person'] or ''}", noise)
    return matches[0] if len(matches) == 1 else None


def _resolve_carrier_row(conn: sqlite3.Connection, raw_query: str | None) -> sqlite3.Row | None:
    return _resolve_contact_row(conn, raw_query, ("CARRIER",))


def read_back_entity(conn: sqlite3.Connection, ref: str | None) -> dict[str, Any] | None:
    if not ref:
        return None
    if "," in ref:
        refs = [r.strip() for r in ref.split(",") if r.strip()]
        items = [read_back_entity(conn, r) for r in refs]
        if not items or any(it is None for it in items):
            return None
        return {"refs": refs, "items": items, "count": len(items)}
    prefix = ref.split("-")[0]
    table_map = {
        "TSK": ("task_task", "task_id"),
        "TKT": ("task_ticket", "tkt_id"),
        "APT": ("tms_appointment", "apt_id"),
        "DSP": ("tms_dispatch_slot", "dsp_id"),
        "HOV": ("tms_handover", "hov_id"),
        "DSC": ("wms_discrepancy", "dsc_id"),
        "ADJ": ("wms_adjustment_request", "adj_id"),
        "QDR": ("wms_disposal_request", "qdr_id"),
        "TRF": ("wms_transfer_request", "trf_id"),
        "COV": ("hr_coverage_request", "cov_id"),
        "MSG": ("task_outbox", "msg_id"),
        "RPR": ("erp_reprioritisation", "rpr_id"),
    }
    if prefix in table_map:
        tbl, col = table_map[prefix]
        row = conn.execute(f"SELECT * FROM {tbl} WHERE {col}=?", (ref,)).fetchone()
        return dict(row) if row else None
    return None


# --- ACT-11 Inbound Dock Appointment -----------------------------------------

def _find_free_dock_slot(
    conn: sqlite3.Connection,
    clock: Clock,
    direction: str,
    preferred_dock: str | None,
    preferred_start: datetime | None,
    duration_min: int,
    exclude_apt_id: str | None = None,
    max_hours: int = 12,
) -> tuple[sqlite3.Row | None, datetime | None, datetime | None, list[str]]:
    """Find the best free active dock and valid operating-hours slot."""
    settings = get_settings_map(conn)
    if preferred_dock:
        docks = conn.execute(
            "SELECT * FROM tms_dock WHERE dock_id=? AND active=1 AND direction=?",
            (preferred_dock, direction),
        ).fetchall()
    else:
        docks = conn.execute(
            "SELECT * FROM tms_dock WHERE active=1 AND direction=? ORDER BY dock_id",
            (direction,),
        ).fetchall()
    if not docks:
        return None, None, None, []

    base_start = preferred_start if preferred_start is not None else clock.now() + timedelta(minutes=15)
    # Round up to next 15-minute mark for neat scheduling
    base_utc = base_start.astimezone(timezone.utc).replace(second=0, microsecond=0)
    rem_m = base_utc.minute % 15
    if rem_m:
        base_utc += timedelta(minutes=(15 - rem_m))
    min_start = clock.now().astimezone(timezone.utc) + timedelta(minutes=5)
    if base_utc < min_start:
        base_utc = min_start.replace(second=0, microsecond=0)
        rem_m = base_utc.minute % 15
        if rem_m:
            base_utc += timedelta(minutes=(15 - rem_m))

    tbl = "tms_appointment" if direction == "INBOUND" else "tms_dispatch_slot"
    id_col = "apt_id" if direction == "INBOUND" else "dsp_id"

    # Try preferred time first, then step forward in 30-min increments up to max_hours
    for offset_min in range(0, max_hours * 60 + 1, 30):
        cand_start = base_utc + timedelta(minutes=offset_min)
        cand_end = cand_start + timedelta(minutes=duration_min)
        if validate_operating_slot(cand_start, cand_end, clock.now(), settings):
            continue
        s_iso = cand_start.strftime("%Y-%m-%dT%H:%M:%SZ")
        e_iso = cand_end.strftime("%Y-%m-%dT%H:%M:%SZ")
        for dock in docks:
            if direction == "INBOUND":
                clash = conn.execute(
                    f"SELECT {id_col} FROM {tbl} WHERE dock_id=? AND status='BOOKED' AND start_at<? AND end_at>? AND {id_col}<>?",
                    (dock["dock_id"], e_iso, s_iso, exclude_apt_id or ""),
                ).fetchone()
            else:
                clash = conn.execute(
                    f"SELECT {id_col} FROM {tbl} WHERE dock_id=? AND status='BOOKED' AND start_at<? AND end_at>?",
                    (dock["dock_id"], e_iso, s_iso),
                ).fetchone()
            if not clash:
                return dock, cand_start, cand_end, [d["dock_id"] for d in docks]
    return None, None, None, [d["dock_id"] for d in docks]


def _resolve_dock_row(conn: sqlite3.Connection, raw_dock: Any, direction: str) -> tuple[sqlite3.Row | None, dict | None]:
    """Resolve dock by ID or friendly label ('Dock 1', 'Inbound Dock 1', '1') and verify direction."""
    q = " ".join(str(raw_dock).strip().split())
    dock = conn.execute("SELECT * FROM tms_dock WHERE UPPER(dock_id)=UPPER(?) AND active=1", (q,)).fetchone()
    if not dock:
        m = re.fullmatch(r"(?:(?:inbound|outbound)\s+)?(?:dock[\s-]*)?(\d+)", q, flags=re.IGNORECASE)
        if m:
            dock = conn.execute(
                "SELECT * FROM tms_dock WHERE UPPER(dock_id)=? AND active=1",
                (f"DOCK-{m.group(1)}",),
            ).fetchone()
    if not dock or dock["direction"] != direction:
        return None, _invalid(f"Selected dock is not an active {direction.lower()} dock.")
    return dock, None


def _resolve_dock_and_slot(
    conn: sqlite3.Connection,
    clock: Clock,
    direction: str,
    raw_dock: Any,
    raw_start: str | None,
    raw_end: str | None,
    duration_min: int,
    has_duration: bool,
    pref_default_start: datetime | None,
    exclude_apt_id: str | None = None,
) -> tuple[sqlite3.Row | None, datetime | None, datetime | None, list[str], dict | None]:
    """Resolve dock and slot window from ISO or natural-language start/end inputs."""
    tz = getattr(clock, "tz", None) or getattr(clock, "_tz", IST)
    dock_label = "dock" if direction == "INBOUND" else "free outbound dock"
    auto_picked: list[str] = []

    dock = None
    if raw_dock:
        dock, d_err = _resolve_dock_row(conn, raw_dock, direction)
        if d_err:
            return None, None, None, auto_picked, d_err

    if raw_start:
        settings = get_settings_map(conn)
        try:
            start_dt = resolve_datetime_input(raw_start, clock)
        except DateOnlyValueError as exc:
            if raw_end:
                return None, None, None, auto_picked, _invalid("Specify a start time (e.g., 10:00 AM) when providing an end time.")
            op_start = time.fromisoformat(settings.get("op_start", "06:00"))
            day_start_utc = datetime.combine(exc.resolved_date, op_start, tzinfo=tz).astimezone(timezone.utc)
            pref_start = max(day_start_utc, clock.now() + timedelta(minutes=15))
            dock, start_dt, end_dt, _ = _find_free_dock_slot(
                conn, clock, direction, dock["dock_id"] if dock else None, pref_start, duration_min,
                exclude_apt_id=exclude_apt_id, max_hours=16,
            )
            if dock is None or start_dt is None or end_dt is None or start_dt.astimezone(tz).date() != exc.resolved_date:
                return None, None, None, auto_picked, _conflict(
                    f"No free {direction.lower()} dock slot is available on {exc.resolved_date.isoformat()}."
                )
            if not raw_dock:
                auto_picked.append(dock_label)
            auto_picked.append("time slot")
            if not has_duration:
                auto_picked.append(f"default duration ({duration_min} min)")
            return dock, start_dt, end_dt, auto_picked, None
        except ValueError as exc:
            return None, None, None, auto_picked, _invalid(str(exc))

        if raw_end:
            try:
                end_dt = resolve_datetime_input(raw_end, clock, default_date=start_dt.astimezone(tz).date())
            except ValueError as exc:
                return None, None, None, auto_picked, _invalid(str(exc))
        else:
            end_dt = start_dt + timedelta(minutes=duration_min)

        slot_err = validate_operating_slot(start_dt, end_dt, clock.now(), settings)
        if slot_err:
            return None, None, None, auto_picked, _invalid(slot_err)
        if dock is None:
            dock, _, _, _ = _find_free_dock_slot(
                conn, clock, direction, None, start_dt, duration_min, exclude_apt_id=exclude_apt_id, max_hours=0
            )
            if dock is None:
                msg = (
                    "No inbound dock is free in that time window. Would you like me to suggest the next available slot?"
                    if direction == "INBOUND"
                    else "No outbound dock is free at that time. Would you like me to suggest the next open slot?"
                )
                return None, None, None, auto_picked, _conflict(msg)
            auto_picked.append(dock_label)
        return dock, start_dt, end_dt, auto_picked, None

    dock, start_dt, end_dt, _ = _find_free_dock_slot(
        conn, clock, direction, dock["dock_id"] if dock else None, pref_default_start, duration_min, exclude_apt_id=exclude_apt_id
    )
    if dock is None or start_dt is None or end_dt is None:
        return None, None, None, auto_picked, _conflict(
            f"No free {direction.lower()} dock slot is available within the next 12 operating hours."
        )
    if not raw_dock:
        auto_picked.append(dock_label)
    auto_picked.append("start time" if direction == "INBOUND" else "time slot")
    if not has_duration and not raw_end:
        auto_picked.append(f"default duration ({duration_min} min)")
    return dock, start_dt, end_dt, auto_picked, None


def _prep_act11(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    dlv, err = _resolve_delivery_row(
        conn, clock, p.get("delivery_id"),
        exclude_statuses=("RECEIVED", "CANCELLED", "ARRIVED", "UNLOADING"),
        require_unscheduled=not bool(p.get("reschedule")),
    )
    if err:
        return err
    if dlv["status"] in ("RECEIVED", "CANCELLED"):
        return _invalid(f"Delivery {dlv['delivery_id']} is already {dlv['status']}.")
    if dlv["status"] in ("ARRIVED", "UNLOADING"):
        return _invalid(
            f"Delivery {dlv['delivery_id']} is already {dlv['status']} at the dock; no dock appointment is needed "
            "(use ACT-12 to assign unloading or ACT-29 to complete unloading)."
        )

    warnings: list[str] = []
    auto_picked: list[str] = []
    if not p.get("delivery_id") or not str(p.get("delivery_id")).upper().startswith("DLV-"):
        auto_picked.append("inbound delivery")

    reschedule_id = p.get("reschedule_apt_id")
    existing = conn.execute("SELECT apt_id, end_at FROM tms_appointment WHERE delivery_id=? AND status='BOOKED'", (dlv["delivery_id"],)).fetchone()
    if existing and existing["apt_id"] != reschedule_id:
        if p.get("reschedule") or (existing["end_at"] and existing["end_at"] < clock.now_iso() and p.get("reschedule") is not False):
            reschedule_id = existing["apt_id"]
        else:
            return _conflict("This inbound delivery already has a booked dock appointment.", existing_ref=existing["apt_id"])

    duration_min = int(p["duration_min"]) if p.get("duration_min") else 60
    pref_start = parse_iso(dlv["expected_at"]) if dlv["expected_at"] else None
    dock, start_dt, end_dt, slot_auto, slot_err = _resolve_dock_and_slot(
        conn, clock, "INBOUND", p.get("dock_id"), p.get("start_at"), p.get("end_at"),
        duration_min, bool(p.get("duration_min")), pref_start, exclude_apt_id=reschedule_id,
    )
    if slot_err:
        return slot_err
    auto_picked.extend(slot_auto)

    start_iso = start_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    end_iso = end_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    clash = conn.execute(
        "SELECT apt_id, delivery_id FROM tms_appointment WHERE dock_id=? AND status='BOOKED' AND start_at<? AND end_at>? AND apt_id<>?",
        (dock["dock_id"], end_iso, start_iso, reschedule_id or ""),
    ).fetchone()
    if clash:
        return _conflict("That inbound dock is already booked in this time window.", existing_ref=clash["apt_id"])

    if auto_picked:
        warnings.append(f"Auto-selected eligible {', '.join(auto_picked)}. You can edit before approving.")

    sup = conn.execute("SELECT name FROM tms_contact WHERE contact_id=?", (dlv["supplier_id"],)).fetchone()
    sup_label = sup["name"] if sup else "supplier"
    payload = {"delivery_id": dlv["delivery_id"], "dock_id": dock["dock_id"], "start_at": start_iso, "end_at": end_iso, "reschedule_apt_id": reschedule_id}
    verb = "Reschedule" if reschedule_id else "Schedule"
    return _ready(
        payload, payload,
        f"{verb} inbound appointment for {sup_label} delivery on Inbound {dock['label'] if 'label' in dock.keys() and dock['label'] else dock['dock_id'].replace('DOCK-', 'Dock ')} ({start_iso} to {end_iso}).",
        ["Create booked dock appointment", "Mark delivery as scheduled"] + (["Mark previous appointment as rescheduled"] if reschedule_id else []),
        warnings,
    )


def _exec_act11(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    if v["reschedule_apt_id"]:
        conn.execute("UPDATE tms_appointment SET status='RESCHEDULED' WHERE apt_id=? AND status='BOOKED'", (v["reschedule_apt_id"],))
    apt_id = next_id(conn, "APT")
    conn.execute(
        "INSERT INTO tms_appointment VALUES (?,?,?,?,?,'BOOKED',?)",
        (apt_id, v["delivery_id"], v["dock_id"], v["start_at"], v["end_at"], clock.now_iso()),
    )
    conn.execute("UPDATE tms_delivery SET status='SCHEDULED' WHERE delivery_id=? AND status='EXPECTED'", (v["delivery_id"],))
    return apt_id, {"delivery_id": v["delivery_id"], "dock_id": v["dock_id"]}


# --- ACT-12 Unloading & Goods Receipt Task -----------------------------------

def _prep_act12(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    dlv, err = _resolve_delivery_row(conn, clock, p.get("delivery_id"), require_no_open_unload=True, prefer_arrived=True)
    if err:
        return err
    if dlv["status"] in ("RECEIVED", "CANCELLED"):
        return _invalid(f"Delivery {dlv['delivery_id']} is already {dlv['status']}.")

    dup = conn.execute(
        "SELECT t.task_id, s.full_name AS owner_name "
        "FROM task_task t LEFT JOIN hr_staff s ON s.staff_id=t.owner_id "
        "WHERE t.task_type='UNLOADING_RECEIPT' AND t.target_key=? AND t.status IN ('OPEN','IN_PROGRESS','BLOCKED')",
        (dlv["delivery_id"],),
    ).fetchone()
    if dup:
        owner_txt = f" (assigned to {dup['owner_name']})" if dup["owner_name"] else ""
        return _conflict(
            f"Delivery {dlv['delivery_id']} already has open unloading task {dup['task_id']}{owner_txt}. "
            "Use ACT-27 (mode='REASSIGN') to assign someone else, or ACT-29 (CLOSE) if unloading is finished.",
            existing_ref=dup["task_id"],
        )

    due_at, err = _resolve_due(clock, p.get("due_at"))
    if err:
        return err
    warnings: list[str] = []
    if dlv["status"] in ("EXPECTED", "SCHEDULED"):
        warnings.append(f"{dlv['delivery_id']} is still {dlv['status']} (not yet marked ARRIVED at the dock).")
    staff, err = _resolve_staff_for_action(conn, clock, p.get("operator"), "RECEIVING", due_at, warnings)
    if err:
        return err

    units = conn.execute("SELECT COALESCE(SUM(expected_qty),0) FROM tms_delivery_line WHERE delivery_id=?", (dlv["delivery_id"],)).fetchone()[0]
    payload = {"delivery_id": dlv["delivery_id"], "operator": staff["staff_id"], "due_at": due_at}
    validated = {**payload, "staff_name": staff["full_name"], "work_units": int(units)}
    return _ready(
        payload, validated,
        f"Assign unloading & goods receipt for {dlv['delivery_id']} ({units} units) to {staff['full_name']} ({staff['staff_id']}).",
        ["Create UNLOADING_RECEIPT task (OPEN)", f"Send assignee notice to {staff['full_name']}"],
        warnings,
    )


def _exec_act12(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    tsk = _create_task(
        conn, clock, corr_id, "UNLOADING_RECEIPT", f"Unload {v['delivery_id']}",
        v["operator"], v["due_at"], v["work_units"], v["delivery_id"], v["delivery_id"],
    )
    return tsk, {"delivery_id": v["delivery_id"], "owner_id": v["operator"]}


# --- ACT-13 Goods Receipt Discrepancy ----------------------------------------

def _prep_act13(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    raw_dlv = p.get("delivery_id")
    if raw_dlv and str(raw_dlv).upper().startswith("DLV-"):
        dlv = conn.execute("SELECT * FROM tms_delivery WHERE UPPER(delivery_id)=UPPER(?)", (str(raw_dlv).strip(),)).fetchone()
        if not dlv:
            return _invalid(f"Delivery {raw_dlv} not found.")
    else:
        dlv, err = _resolve_delivery_row(
            conn, clock, raw_dlv,
            exclude_statuses=("CANCELLED",),
            include_only_statuses=("RECEIVED", "PARTIAL"),
            require_variance=True,
        )
        if err:
            return err

    dlv_id = dlv["delivery_id"]
    warnings: list[str] = []
    if not raw_dlv or not str(raw_dlv).upper().startswith("DLV-"):
        warnings.append(f"Auto-selected delivery {dlv_id} from warehouse records.")

    sku_row = _resolve_sku(conn, p.get("sku_id")) if p.get("sku_id") else None
    if p.get("sku_id") and not sku_row:
        return _invalid(f"SKU '{p['sku_id']}' not found.")

    if sku_row:
        line = conn.execute(
            "SELECT d.status AS dlv_status, l.* FROM tms_delivery d JOIN tms_delivery_line l ON l.delivery_id=d.delivery_id "
            "WHERE d.delivery_id=? AND l.sku_id=?",
            (dlv_id, sku_row["sku_id"]),
        ).fetchone()
        if not line:
            return _invalid(f"SKU {sku_row['sku_id']} is not on delivery {dlv_id}.")
    else:
        dlv_lines = conn.execute(
            "SELECT d.status AS dlv_status, l.* FROM tms_delivery d JOIN tms_delivery_line l ON l.delivery_id=d.delivery_id "
            "WHERE d.delivery_id=? ORDER BY l.line_no",
            (dlv_id,),
        ).fetchall()
        var_lines = [l for l in dlv_lines if l["received_qty"] is not None and int(l["received_qty"]) != int(l["expected_qty"])]
        chosen = var_lines[0] if var_lines else (dlv_lines[0] if len(dlv_lines) == 1 else None)
        if not chosen:
            return _needs(["sku_id"], f"Delivery {dlv_id} has multiple lines with no variance highlighted; specify which product has a discrepancy.")
        line = chosen
        sku_row = _resolve_sku(conn, line["sku_id"])
        warnings.append(f"Auto-selected {sku_row['name']} line from {dlv_id}.")

    if line["received_qty"] is None and line["dlv_status"] not in ("RECEIVED", "PARTIAL"):
        return _invalid(f"Delivery {dlv_id} has no closed receipt yet (status {line['dlv_status']}).")

    exp_q = int(line["expected_qty"])
    rec_q = int(line["received_qty"] or 0)

    raw_dtype = p.get("disc_type")
    if raw_dtype:
        disc_type = str(raw_dtype).upper()
    elif rec_q < exp_q:
        disc_type = "MISSING"
        warnings.append("Auto-detected MISSING discrepancy from short receipt.")
    elif rec_q > exp_q:
        disc_type = "EXCESS"
        warnings.append("Auto-detected EXCESS discrepancy from over-receipt.")
    else:
        return _needs(["disc_type", "qty"], f"{sku_row['name']} on {dlv_id} matched expected qty ({exp_q}); specify disc_type (e.g. DAMAGED) and qty.")

    if disc_type not in ("MISSING", "EXCESS", "DAMAGED"):
        return _invalid("disc_type must be MISSING, EXCESS, or DAMAGED.")

    if p.get("qty") in (None, ""):
        if disc_type == "MISSING" and exp_q > rec_q:
            qty = exp_q - rec_q
        elif disc_type == "EXCESS" and rec_q > exp_q:
            qty = rec_q - exp_q
        elif disc_type == "DAMAGED" and rec_q > 0:
            qty = rec_q
            warnings.append(f"Proposed damaged qty ({qty}) from received units; Edit Proposal if partial.")
        else:
            return _needs(["qty"], f"Specify discrepancy quantity for {disc_type} on {sku_row['name']}.")
    else:
        qty = int(p["qty"])
    if qty <= 0:
        return _invalid("Discrepancy quantity must be positive.")

    if disc_type == "MISSING":
        if qty > exp_q or qty != max(0, exp_q - rec_q):
            return _invalid(f"MISSING qty ({qty}) must equal expected ({exp_q}) minus received ({rec_q}) = {max(0, exp_q - rec_q)}.")
    elif disc_type == "EXCESS":
        if rec_q <= exp_q or qty != rec_q - exp_q:
            return _invalid(f"EXCESS qty ({qty}) must equal received ({rec_q}) minus expected ({exp_q}) = {max(0, rec_q - exp_q)}.")
    elif disc_type == "DAMAGED" and qty > rec_q:
        return _invalid(f"DAMAGED qty ({qty}) cannot exceed received ({rec_q}).")

    dup = conn.execute(
        "SELECT dsc_id FROM wms_discrepancy WHERE delivery_id=? AND line_no=? AND disc_type=? AND status='OPEN'",
        (dlv_id, line["line_no"], disc_type),
    ).fetchone()
    if dup:
        return _conflict(f"Open {disc_type} discrepancy {dup['dsc_id']} already exists on {dlv_id} line {line['line_no']}.", existing_ref=dup["dsc_id"])

    payload = {"delivery_id": dlv_id, "sku_id": sku_row["sku_id"], "disc_type": disc_type, "qty": qty, "notes": p.get("notes") or ""}
    validated = {**payload, "line_no": int(line["line_no"]), "ic_id": _inventory_controller_id(conn, clock)}
    return _ready(
        payload, validated,
        f"Record {disc_type} discrepancy of {qty} x {sku_row['name']} on {dlv_id}.",
        ["Create wms_discrepancy (OPEN)", "Notify inventory controller (no stock change)"],
        warnings,
    )


def _exec_act13(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    dsc_id = next_id(conn, "DSC")
    conn.execute(
        "INSERT INTO wms_discrepancy VALUES (?,?,?,?,?,?,'OPEN',?)",
        (dsc_id, v["delivery_id"], v["line_no"], v["disc_type"], v["qty"], v["notes"], clock.now_iso()),
    )
    _notify(
        conn, clock, corr_id, "ASSIGNEE_NOTICE", v["ic_id"],
        f"Receipt discrepancy {dsc_id} ({v['disc_type']})",
        f"{v['disc_type']} {v['qty']} of {v['sku_id']} on delivery {v['delivery_id']}.",
        linked_ref=dsc_id, purpose="DISCREPANCY",
    )
    return dsc_id, {"delivery_id": v["delivery_id"], "disc_type": v["disc_type"], "qty": v["qty"]}


# --- ACT-14 Quality Inspection Task ------------------------------------------

def _prep_act14(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    batch_id = p.get("batch_id")
    warnings: list[str] = []
    if batch_id and not str(batch_id).upper().startswith("LOT-"):
        # Treat descriptive batch_id as SKU/delivery/hint query
        if not p.get("sku_id") and _resolve_sku(conn, str(batch_id)):
            p = {**p, "sku_id": batch_id}
            batch_id = None
        elif _is_generic_hint(batch_id):
            batch_id = None

    if not batch_id:
        open_qc = {
            r["target_key"]
            for r in conn.execute("SELECT target_key FROM task_task WHERE task_type='QUALITY_INSPECTION' AND status IN ('OPEN','IN_PROGRESS','BLOCKED')")
        }
        done_qc = {
            r["linked_ref"]
            for r in conn.execute("SELECT linked_ref FROM task_task WHERE task_type='QUALITY_INSPECTION' AND status='DONE' AND linked_ref IS NOT NULL")
        }
        cand_rows: list[sqlite3.Row] = []
        if p.get("delivery_id"):
            dlv, err = _resolve_delivery_row(conn, clock, p["delivery_id"], exclude_statuses=("CANCELLED",), include_only_statuses=("RECEIVED", "PARTIAL"))
            if err:
                return err
            cand_rows = conn.execute(
                "SELECT DISTINCT b.* FROM tms_delivery_line l JOIN wms_batch b ON b.batch_id=l.batch_id "
                "WHERE l.delivery_id=? AND l.batch_id IS NOT NULL ORDER BY l.line_no",
                (dlv["delivery_id"],),
            ).fetchall()
        else:
            sku_filter = _resolve_sku(conn, p.get("sku_id")) if p.get("sku_id") else None
            if p.get("sku_id") and not sku_filter:
                return _invalid(f"SKU '{p['sku_id']}' not found.")
            bin_filter = p.get("bin_id") or p.get("source_bin_id") or p.get("source")
            sql = (
                "SELECT b.*, d.zone_type, d.stock_status, d.qty FROM v_stock_detail d "
                "JOIN wms_batch b ON b.batch_id=d.batch_id WHERE 1=1"
            )
            params: list[Any] = []
            if sku_filter:
                sql += " AND d.sku_id=?"
                params.append(sku_filter["sku_id"])
            if bin_filter:
                sql += " AND d.bin_id=?"
                params.append(bin_filter)
            rows = conn.execute(sql, params).fetchall()
            rows.sort(key=lambda r: (
                0 if r["batch_id"] not in open_qc else 1,
                0 if r["batch_id"] not in done_qc else 1,
                0 if r["zone_type"] in ("QUARANTINE", "STAGING") or r["stock_status"] == "HOLD" else 1,
                r["received_date"] or "0000",
                r["batch_id"],
            ))
            # Prefer uninspected batches when no specific SKU/delivery given
            if not sku_filter and not bin_filter:
                rows = [r for r in rows if r["batch_id"] not in open_qc and (r["batch_id"] not in done_qc or r["zone_type"] in ("QUARANTINE", "STAGING") or r["stock_status"] == "HOLD")]
            cand_rows = rows

        if not cand_rows:
            return _invalid("No eligible batch found in WH-01 for quality inspection.")
        free_cands = [r for r in cand_rows if r["batch_id"] not in open_qc]
        chosen = free_cands[0] if free_cands else cand_rows[0]
        if not p.get("sku_id") and not p.get("delivery_id") and not p.get("bin_id") and len(free_cands) > 1 and not _is_generic_hint(p.get("batch_id")):
            # Multiple uninspected batches with zero target context: auto-pick only if 1 quarantined/staged, else ask
            high_prio = [r for r in free_cands if r["zone_type"] in ("QUARANTINE", "STAGING") or r["stock_status"] == "HOLD"]
            if len(high_prio) == 1:
                chosen = high_prio[0]
            else:
                opts = []
                for r in (high_prio or free_cands)[:4]:
                    sn = conn.execute("SELECT name FROM wms_sku WHERE sku_id=?", (r["sku_id"],)).fetchone()["name"]
                    opts.append({"batch_id": r["batch_id"], "sku_name": sn, "zone_type": r["zone_type"], "stock_status": r["stock_status"]})
                desc = "; ".join(f"{o['sku_name']} ({o['zone_type']}, {o['stock_status']})" for o in opts)
                return _needs(["batch_id"], f"Multiple batches can be inspected: {desc}. Specify which product to inspect.", candidates=opts)
        batch_id = chosen["batch_id"]
        warnings.append("Auto-selected eligible batch from warehouse records.")

    batch = conn.execute("SELECT * FROM wms_batch WHERE batch_id=?", (batch_id,)).fetchone()
    if not batch:
        return _invalid(f"Batch {batch_id} not found.")
    has_stock = conn.execute("SELECT 1 FROM wms_stock WHERE batch_id=? AND qty>0", (batch["batch_id"],)).fetchone()
    if not has_stock and not batch["received_date"]:
        return _invalid(f"Batch {batch['batch_id']} has not been received in WH-01.")

    dup = conn.execute(
        "SELECT task_id FROM task_task WHERE task_type='QUALITY_INSPECTION' AND target_key=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')",
        (batch["batch_id"],),
    ).fetchone()
    if dup:
        return _conflict(f"Batch {batch['batch_id']} already has open QC task {dup['task_id']}.", existing_ref=dup["task_id"])

    due_at, err = _resolve_due(clock, p.get("due_at"))
    if err:
        return err
    staff, err = _resolve_staff_for_action(conn, clock, p.get("operator"), "QC", due_at, warnings)
    if err:
        return err

    reason = p.get("reason") or "Routine batch quality inspection"
    payload = {"batch_id": batch["batch_id"], "operator": staff["staff_id"], "due_at": due_at, "reason": reason}
    return _ready(
        payload, {**payload, "sku_id": batch["sku_id"]},
        f"Assign QC inspection for batch {batch['batch_id']} ({batch['sku_id']}) to {staff['full_name']}.",
        ["Create QUALITY_INSPECTION task (OPEN)", f"Notify {staff['full_name']}"],
        warnings,
    )


def _exec_act14(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    tsk = _create_task(
        conn, clock, corr_id, "QUALITY_INSPECTION", f"QC inspect {v['batch_id']} ({v['reason']})",
        v["operator"], v["due_at"], 1, v["batch_id"], v["batch_id"],
    )
    return tsk, {"batch_id": v["batch_id"], "owner_id": v["operator"]}


# --- ACT-15 Putaway Task (D19 Slotting + AC-12 Multi-line) ------------------

def _prep_act15(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    due_at, err = _resolve_due(clock, p.get("due_at"))
    if err:
        return err
    warnings: list[str] = []
    staff, err = _resolve_staff_for_action(conn, clock, p.get("operator"), "FORKLIFT", due_at, warnings)
    if err:
        return err

    batch_ctx = p.get("_batch_ctx") or {}
    extra_incoming: dict[str, int] = dict(batch_ctx.get("incoming") or {})
    extra_bin_skus: dict[str, set[str]] = {k: set(v) for k, v in (batch_ctx.get("bin_skus") or {}).items()}
    raw_lines = p.get("lines")
    if not raw_lines:
        sku_arg = p.get("sku_id")
        if not sku_arg and p.get("delivery_id"):
            dlv, dlv_err = _resolve_delivery_row(conn, clock, p["delivery_id"], exclude_statuses=("CANCELLED",), include_only_statuses=("RECEIVED", "PARTIAL"))
            if dlv_err:
                return dlv_err
            dlv_skus = [
                r["sku_id"]
                for r in conn.execute("SELECT DISTINCT sku_id FROM tms_delivery_line WHERE delivery_id=? AND batch_id IS NOT NULL", (dlv["delivery_id"],))
            ]
            if len(dlv_skus) == 1:
                sku_arg = dlv_skus[0]
        if not sku_arg or _is_generic_hint(sku_arg):
            # Inspect all SKUs currently holding free STAGING stock
            staged_sku_ids = [
                r["sku_id"]
                for r in conn.execute(
                    "SELECT DISTINCT d.sku_id FROM v_stock_detail d WHERE d.zone_type='STAGING' ORDER BY d.sku_id"
                )
                if sum(sr["free_qty"] for sr in eligible_stock_rows(conn, r["sku_id"], zone_types=("STAGING",))) > 0
            ]
            if not staged_sku_ids:
                return _invalid("No free staged stock found waiting for putaway in WH-01.")
            if len(staged_sku_ids) == 1:
                sku_arg = staged_sku_ids[0]
            else:
                # Build lines across all staged SKUs if hinted, or ask only when multiple unrelated staged SKUs exist
                if sku_arg or p.get("delivery_id"):
                    built_lines = []
                    for sid in staged_sku_ids:
                        s_rows = eligible_stock_rows(conn, sid, zone_types=("STAGING",))
                        tot = sum(r["free_qty"] for r in s_rows)
                    allocs, rem = allocate_sellable_dest_bins(conn, sid, tot, extra_incoming=extra_incoming, extra_bin_skus=extra_bin_skus)
                    if rem > 0:
                        return _invalid(f"Not enough free sellable bin capacity for {tot} units of {sid} (short {rem}).")
                    for cb, aq in allocs:
                        extra_incoming[cb] = extra_incoming.get(cb, 0) + aq
                        extra_bin_skus.setdefault(cb, set()).add(sid)
                        s_idx, s_rem = 0, s_rows[0]["free_qty"]
                        for d_bin, d_qty in allocs:
                            need = d_qty
                            while need > 0:
                                take = min(need, s_rem)
                                built_lines.append({"sku_id": sid, "batch_id": s_rows[s_idx]["batch_id"], "qty": take, "from_loc": s_rows[s_idx]["bin_id"], "to_loc": d_bin})
                                need -= take
                                s_rem -= take
                                if s_rem == 0 and (s_idx + 1) < len(s_rows):
                                    s_idx += 1
                                    s_rem = s_rows[s_idx]["free_qty"]
                    warnings.append("Auto-selected all free staged stock and D19 destination bins.")
                    raw_lines = built_lines
                else:
                    names = [conn.execute("SELECT name FROM wms_sku WHERE sku_id=?", (sid,)).fetchone()["name"] for sid in staged_sku_ids[:4]]
                    return _needs(["sku_id"], f"Multiple products have stock in staging: {', '.join(names)}. Specify which product or say 'all staged stock'.")

        if not raw_lines:
            sku_row = _resolve_sku(conn, sku_arg)
            if not sku_row:
                return _invalid(f"SKU '{sku_arg}' not found.")
            if p.get("qty") is None:
                staged_avail = sum(r["free_qty"] for r in eligible_stock_rows(conn, sku_row["sku_id"], zone_types=("STAGING",)))
                if staged_avail <= 0:
                    return _invalid(f"No free staged stock found for {sku_row['sku_id']}.")
                qty = staged_avail
            else:
                qty = int(p["qty"])
            if qty <= 0:
                return _invalid("Putaway quantity must be positive.")

            staged_rows = eligible_stock_rows(conn, sku_row["sku_id"], zone_types=("STAGING",))
            total_staged = sum(r["free_qty"] for r in staged_rows)
            if total_staged < qty:
                return _invalid(f"Insufficient free staged stock for {sku_row['sku_id']} ({total_staged} available, {qty} requested).")

            dest_pref = p.get("destination_bin_id")
            if dest_pref:
                b = conn.execute(
                    "SELECT b.*, z.zone_type FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.bin_id=? AND b.active=1 AND z.wh_id='WH-01'",
                    (dest_pref,),
                ).fetchone()
                if not b or b["zone_type"] not in ("PICK", "RESERVE"):
                    return _invalid(f"Destination {dest_pref} must be an active PICK or RESERVE bin in WH-01.")
                if b["home_sku_id"] and b["home_sku_id"] != sku_row["sku_id"]:
                    return _invalid(f"Bin {dest_pref} is home bin for {b['home_sku_id']}, not {sku_row['sku_id']}.")
                other = conn.execute(
                    "SELECT 1 FROM wms_stock s JOIN wms_batch bt ON bt.batch_id=s.batch_id WHERE s.bin_id=? AND s.qty>0 AND bt.sku_id<>?",
                    (dest_pref, sku_row["sku_id"]),
                ).fetchone()
                if other:
                    return _invalid(f"Bin {dest_pref} already holds a different SKU (D12).")
                room = max(0, bin_free_room(conn, dest_pref) - extra_incoming.get(dest_pref, 0))
                if room < qty:
                    cands = [r["bin_id"] for r in conn.execute("SELECT bin_id FROM v_bin_load WHERE zone_type IN ('PICK','RESERVE') AND free_units>0 ORDER BY free_units DESC LIMIT 5")]
                    return _invalid(f"Bin {dest_pref} only has {room} free capacity (need {qty}).", alternatives=cands)
                dest_allocs = [(dest_pref, qty)]
            else:
                dest_allocs, rem = allocate_sellable_dest_bins(
                    conn, sku_row["sku_id"], qty, extra_incoming=extra_incoming, extra_bin_skus=extra_bin_skus,
                )
                if rem > 0:
                    return _invalid(f"Not enough free sellable bin capacity for {qty} units of {sku_row['sku_id']} (short {rem}).")
                warnings.append("Auto-selected destination bin(s) using D19 slotting rules.")

            built_lines = []
            s_idx = 0
            s_rem = staged_rows[0]["free_qty"]
            for d_bin, d_qty in dest_allocs:
                need = d_qty
                while need > 0:
                    take = min(need, s_rem)
                    built_lines.append({
                        "sku_id": sku_row["sku_id"],
                        "batch_id": staged_rows[s_idx]["batch_id"],
                        "qty": take,
                        "from_loc": staged_rows[s_idx]["bin_id"],
                        "to_loc": d_bin,
                    })
                    need -= take
                    s_rem -= take
                    if s_rem == 0 and (s_idx + 1) < len(staged_rows):
                        s_idx += 1
                        s_rem = staged_rows[s_idx]["free_qty"]
        else:
            built_lines = raw_lines
    else:
        built_lines = raw_lines

    target_key = "|".join(sorted(f"{l['batch_id']}:{l['from_loc']}->{l['to_loc']}" for l in built_lines))
    dup = conn.execute(
        "SELECT task_id FROM task_task WHERE task_type='PUTAWAY' AND target_key=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')",
        (target_key,),
    ).fetchone()
    if dup:
        return _conflict(f"Identical open putaway task {dup['task_id']} already exists.", existing_ref=dup["task_id"])

    tot_qty = sum(int(l["qty"]) for l in built_lines)
    payload = {"lines": built_lines, "operator": staff["staff_id"], "due_at": due_at}
    return _ready(
        payload, {**payload, "target_key": target_key, "total_qty": tot_qty},
        f"Assign putaway of {tot_qty} units across {len(built_lines)} line(s) to {staff['full_name']}: " + ", ".join(f"{l['qty']} {l['batch_id']} {l['from_loc']}->{l['to_loc']}" for l in built_lines),
        ["Create putaway task (stock updates once the task is completed)", f"Notify {staff['full_name']}"],
        warnings,
    )


def _exec_act15(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    sku = v["lines"][0]["sku_id"]
    tsk = _create_task(
        conn, clock, corr_id, "PUTAWAY", f"Putaway {v['total_qty']} x {sku}",
        v["operator"], v["due_at"], v["total_qty"], sku, v["target_key"], lines=v["lines"],
    )
    return tsk, {"lines": v["lines"], "owner_id": v["operator"]}


# --- ACT-16 Reserve-to-Pick Replenishment -----------------------------------

def _plan_single_replenish(conn: sqlite3.Connection, item: dict[str, Any]) -> dict[str, Any]:
    sku_row = _resolve_sku(conn, item.get("sku_id")) if item.get("sku_id") else None
    pick_bin_id = item.get("pick_bin_id")
    if pick_bin_id and not sku_row:
        b = conn.execute("SELECT home_sku_id FROM wms_bin WHERE bin_id=?", (pick_bin_id,)).fetchone()
        if b and b["home_sku_id"]:
            sku_row = _resolve_sku(conn, b["home_sku_id"])
    if not sku_row and not pick_bin_id:
        return _needs(["sku_id", "pick_bin_id"], "Please specify which SKU or picking bin to replenish.")
    if not sku_row:
        return _invalid(f"Could not determine product for pick bin '{pick_bin_id}'.")

    pb = conn.execute(
        "SELECT b.bin_id, b.capacity_units, b.home_sku_id, z.zone_type FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code "
        "WHERE " + ("b.bin_id=?" if pick_bin_id else "b.home_sku_id=?"),
        (pick_bin_id or sku_row["sku_id"],),
    ).fetchone()
    if not pb or pb["zone_type"] != "PICK" or pb["home_sku_id"] != sku_row["sku_id"]:
        return _invalid(f"Pick bin invalid or does not belong to {sku_row['name']} ({sku_row['sku_id']}).")
    pick_bin_id = pb["bin_id"]

    dup = conn.execute(
        "SELECT task_id FROM task_task WHERE task_type='REPLENISH' AND target_key=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')",
        (pick_bin_id,),
    ).fetchone()
    if dup:
        return _conflict(
            f"{sku_row['name']} ({pick_bin_id}) already has open replenishment task {dup['task_id']}.",
            existing_ref=dup["task_id"],
        )

    rsv_rows = eligible_stock_rows(conn, sku_row["sku_id"], zone_types=("RESERVE",))
    if item.get("source_bin_id"):
        rsv_rows = [r for r in rsv_rows if r["bin_id"] == item["source_bin_id"]]
    if not rsv_rows:
        return _invalid(f"No free usable reserve stock available for {sku_row['name']} ({sku_row['sku_id']}).")

    room = bin_free_room(conn, pick_bin_id)
    if room <= 0:
        return _invalid(f"Pick bin {pick_bin_id} for {sku_row['name']} has no free room.")
    max_rsv = sum(r["free_qty"] for r in rsv_rows)
    qty = int(item["qty"]) if item.get("qty") is not None else min(room, max_rsv)
    if qty <= 0:
        return _invalid(f"Replenishment quantity for {sku_row['name']} must be positive.")
    if qty > max_rsv:
        return _invalid(f"Requested {qty} for {sku_row['name']} exceeds usable free reserve stock ({max_rsv}).")
    if qty > room:
        return _invalid(f"Requested {qty} for {sku_row['name']} exceeds free pick-bin capacity ({room}).")

    lines = []
    rem = qty
    for r in rsv_rows:
        take = min(rem, r["free_qty"])
        lines.append({"sku_id": sku_row["sku_id"], "batch_id": r["batch_id"], "qty": take, "from_loc": r["bin_id"], "to_loc": pick_bin_id})
        rem -= take
        if rem == 0:
            break

    return {
        "status": "ok",
        "sku_id": sku_row["sku_id"],
        "sku_name": sku_row["name"],
        "pick_bin_id": pick_bin_id,
        "source_bin_id": lines[0]["from_loc"],
        "qty": qty,
        "lines": lines,
    }


def _prep_act16(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    p = {
        **p,
        "source_bin_id": p.get("source_bin_id") or p.get("source") or p.get("from_loc"),
        "pick_bin_id": p.get("pick_bin_id") or p.get("target") or p.get("target_bin_id") or p.get("to_loc"),
    }
    raw_items = p.get("items")
    if not raw_items and not p.get("pick_bin_id") and (not p.get("sku_id") or _is_generic_hint(p.get("sku_id"))):
        ins4 = ins_04_sku_and_pick_bin_stock(conn, clock, low_only=True)
        auto_items = [
            {"sku_id": it["sku_id"], "pick_bin_id": it["pick_bin"]["bin_id"]}
            for it in ins4.get("items", [])
            if it.get("pick_bin")
            and it["pick_bin"].get("is_low")
            and not it["pick_bin"].get("open_replenishment_task_id")
            and it["pick_bin"].get("suggested_replenish_qty", 0) > 0
        ]
        if not auto_items:
            return _invalid("No low picking bins with free reserve stock and no open replenishment task were found.")
        raw_items = auto_items
    if not raw_items:
        plan = _plan_single_replenish(conn, p)
        if plan["status"] != "ok":
            return plan
        due_at, err = _resolve_due(clock, p.get("due_at"))
        if err:
            return err
        warnings: list[str] = []
        staff, err = _resolve_staff_for_action(conn, clock, p.get("operator"), "FORKLIFT", due_at, warnings)
        if err:
            return err
        payload = {
            "sku_id": plan["sku_id"],
            "pick_bin_id": plan["pick_bin_id"],
            "source_bin_id": plan["source_bin_id"],
            "qty": plan["qty"],
            "operator": staff["staff_id"],
            "due_at": due_at,
        }
        return _ready(
            payload, {**payload, "lines": plan["lines"]},
            f"Replenish {plan['qty']} units of {plan['sku_name']} ({plan['source_bin_id']} -> {plan['pick_bin_id']}), assigned to {staff['full_name']}.",
            ["Create replenishment task (stock updates once the task is completed)", f"Notify {staff['full_name']}"],
            warnings,
        )

    norm_items = [it if isinstance(it, dict) else {"sku_id": str(it)} for it in raw_items]
    valid_plans: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    seen_bins: set[str] = set()
    for it in norm_items:
        res = _plan_single_replenish(conn, it)
        if res["status"] == "ok":
            if res["pick_bin_id"] in seen_bins:
                continue
            seen_bins.add(res["pick_bin_id"])
            valid_plans.append(res)
        else:
            blocked.append(res)

    if blocked and p.get("strict_batch"):
        reasons = "; ".join(b["reason"] for b in blocked)
        out = _conflict(reasons) if all(b["status"] == "conflict" for b in blocked) else _invalid(reasons)
        if valid_plans:
            out["fresh_params"] = {
                "items": [{"sku_id": it["sku_id"], "pick_bin_id": it["pick_bin_id"], "source_bin_id": it["source_bin_id"], "qty": it["qty"]} for it in valid_plans],
                "operator": p.get("operator"),
                "due_at": p.get("due_at"),
                "strict_batch": True,
            }
        return out

    if not valid_plans:
        reasons = "; ".join(b["reason"] for b in blocked) or "No valid replenishment items."
        if blocked and all(b["status"] == "conflict" for b in blocked):
            return _conflict(reasons, existing_ref=blocked[0].get("existing_ref"))
        return _invalid(reasons)

    due_at, err = _resolve_due(clock, p.get("due_at"))
    if err:
        return err
    warnings = [f"Skipped: {b['reason']}" for b in blocked]
    staff, err = _resolve_staff_for_action(conn, clock, p.get("operator"), "FORKLIFT", due_at, warnings)
    if err:
        return err

    payload_items = [{"sku_id": it["sku_id"], "pick_bin_id": it["pick_bin_id"], "source_bin_id": it["source_bin_id"], "qty": it["qty"]} for it in valid_plans]
    payload = {"items": payload_items, "operator": staff["staff_id"], "due_at": due_at, "strict_batch": True}
    item_summary = ", ".join(f"{it['sku_name']} ({it['qty']} units)" for it in valid_plans)
    return _ready(
        payload,
        {**payload, "plan_items": valid_plans},
        f"Replenish {len(valid_plans)} product(s) assigned to {staff['full_name']}: {item_summary}.",
        [f"Create {len(valid_plans)} replenishment task(s) (stock updates once completed)", f"Send 1 grouped assignment notice to {staff['full_name']}"],
        warnings,
    )


def _exec_act16(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    if "plan_items" not in v:
        tsk = _create_task(
            conn, clock, corr_id, "REPLENISH", f"Replenish {v['pick_bin_id']} ({v['qty']} x {v['sku_id']})",
            v["operator"], v["due_at"], v["qty"], v["pick_bin_id"], v["pick_bin_id"], lines=v["lines"],
        )
        return tsk, {"pick_bin_id": v["pick_bin_id"], "qty": v["qty"], "owner_id": v["operator"]}

    plans = v["plan_items"]
    tsk_ids: list[str] = []
    for it in plans:
        tid = _create_task(
            conn, clock, corr_id, "REPLENISH", f"Replenish {it['pick_bin_id']} ({it['qty']} x {it['sku_id']})",
            v["operator"], v["due_at"], it["qty"], it["pick_bin_id"], it["pick_bin_id"],
            lines=it["lines"], notify_assignee=False,
        )
        tsk_ids.append(tid)

    if len(tsk_ids) == 1:
        it = plans[0]
        _notify(
            conn, clock, corr_id, "ASSIGNEE_NOTICE", v["operator"],
            f"Assigned REPLENISH: Replenish {it['pick_bin_id']} ({it['qty']} x {it['sku_id']})",
            f"Task {tsk_ids[0]} (REPLENISH) assigned to you for {it['pick_bin_id']}, due {v['due_at']}.",
            linked_ref=tsk_ids[0], purpose="ASSIGNED",
        )
        return tsk_ids[0], {"pick_bin_id": it["pick_bin_id"], "qty": it["qty"], "owner_id": v["operator"]}

    details = ", ".join(f"{it['sku_name']} {it['qty']}u ({tid})" for tid, it in zip(tsk_ids, plans))
    _notify(
        conn, clock, corr_id, "ASSIGNEE_NOTICE", v["operator"],
        f"Assigned {len(tsk_ids)} REPLENISH tasks",
        f"Assigned {len(tsk_ids)} replenishment tasks to you: {details}, due {v['due_at']}.",
        linked_ref=tsk_ids[0], purpose="ASSIGNED",
    )
    return ",".join(tsk_ids), {"task_ids": tsk_ids, "count": len(tsk_ids), "owner_id": v["operator"]}


# --- ACT-17 Cycle Count Task --------------------------------------------------

def _prep_act17(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    raw_kind = (p.get("target_kind") or "").strip().upper()
    raw_tid = (p.get("target_id") or p.get("target") or "").strip()
    warnings: list[str] = []

    if raw_tid.upper().startswith("WH-02"):
        return _invalid("WH-02 is out of scope for cycle counting (WH-01 only).")

    tkind = raw_kind
    tid = raw_tid
    if tid and not _is_generic_hint(tid):
        # Infer target_kind when omitted, and normalize zone/SKU names to canonical IDs
        if not tkind or tkind == "BIN":
            b_row = conn.execute("SELECT b.bin_id FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE UPPER(b.bin_id)=UPPER(?) AND z.wh_id='WH-01' AND b.active=1", (tid,)).fetchone()
            if b_row:
                tkind, tid = "BIN", b_row["bin_id"]
        if not tkind or tkind == "ZONE":
            zc = resolve_zone_code(conn, tid)
            if zc:
                tkind, tid = "ZONE", zc
        if not tkind or tkind == "SKU":
            sr = _resolve_sku(conn, tid)
            if sr:
                tkind, tid = "SKU", sr["sku_id"]
        if not tkind:
            return _invalid(f"Could not find an active WH-01 bin, zone, or product matching '{raw_tid}'.")
    else:
        # No concrete target given: look up unscheduled discrepancies needing recount from INS-07
        ins7 = ins_07_count_discrepancies(conn, clock)
        planned_bins = {r["bin_id"] for r in conn.execute("SELECT bin_id FROM wms_count WHERE status='PLANNED'")}
        recount_cands = [it for it in ins7.get("items", []) if it.get("needs_recount") and it["bin_id"] not in planned_bins]
        other_cands = [it for it in ins7.get("items", []) if it["bin_id"] not in planned_bins]
        cands = recount_cands or other_cands
        if len(cands) == 1 or (_is_generic_hint(tid) and cands):
            tkind, tid = "BIN", cands[0]["bin_id"]
            warnings.append(f"Auto-selected {tid} ({cands[0]['sku_name']}, variance {cands[0]['variance_pct']}%) from recent count discrepancies.")
        elif len(cands) > 1:
            desc = "; ".join(f"{c['bin_id']} ({c['sku_name']}, {c['variance']}u)" for c in cands[:4])
            return _needs(["target_id"], f"Multiple bins have count discrepancies: {desc}. Tell me which product, bin, or zone to count.", candidates=cands[:4])
        else:
            return _needs(["target_kind", "target_id"], "Specify which product, bin, or zone in the main warehouse to cycle count.")

    if tkind == "BIN":
        bins = conn.execute("SELECT b.bin_id, z.zone_code FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.bin_id=? AND z.wh_id='WH-01' AND b.active=1", (tid,)).fetchall()
    elif tkind == "ZONE":
        bins = conn.execute("SELECT b.bin_id, z.zone_code FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE z.zone_code=? AND z.wh_id='WH-01' AND b.active=1 ORDER BY b.bin_id", (tid,)).fetchall()
    elif tkind == "SKU":
        bins = conn.execute(
            "SELECT DISTINCT b.bin_id, z.zone_code FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code "
            "LEFT JOIN wms_stock s ON s.bin_id=b.bin_id LEFT JOIN wms_batch bt ON bt.batch_id=s.batch_id "
            "WHERE z.wh_id='WH-01' AND b.active=1 AND (b.home_sku_id=? OR (s.qty>0 AND bt.sku_id=?)) ORDER BY b.bin_id",
            (tid, tid),
        ).fetchall()
    else:
        return _invalid("target_kind must be SKU, BIN, or ZONE.")

    if not bins:
        return _invalid(f"No active WH-01 bins found for {tkind} {tid}.")
    bin_ids = [b["bin_id"] for b in bins]
    ph = ",".join("?" * len(bin_ids))
    overlap = conn.execute(f"SELECT cnt_id, bin_id, task_id FROM wms_count WHERE status='PLANNED' AND bin_id IN ({ph})", bin_ids).fetchone()
    if overlap:
        return _conflict(f"Bin {overlap['bin_id']} already has planned count {overlap['cnt_id']} (task {overlap['task_id']}).", existing_ref=overlap["task_id"] or overlap["cnt_id"])

    due_at, err = _resolve_due(clock, p.get("due_at"))
    if err:
        return err
    staff, err = _resolve_staff_for_action(conn, clock, p.get("operator"), "COUNTING", due_at, warnings)
    if err:
        return err

    planned = []
    for bid in bin_ids:
        row = conn.execute(
            "SELECT COALESCE(MAX(bt.sku_id), MAX(b.home_sku_id)) AS sku_id, COALESCE(SUM(s.qty),0) AS expected_qty "
            "FROM wms_bin b LEFT JOIN wms_stock s ON s.bin_id=b.bin_id AND s.qty>0 LEFT JOIN wms_batch bt ON bt.batch_id=s.batch_id "
            "WHERE b.bin_id=?",
            (bid,),
        ).fetchone()
        if row and row["sku_id"]:
            planned.append({"bin_id": bid, "sku_id": row["sku_id"], "expected_qty": int(row["expected_qty"])})
    if not planned:
        return _invalid(f"Target {tkind} {tid} has no SKU-assigned or stocked bins to count.")

    payload = {"target_kind": tkind, "target_id": tid, "operator": staff["staff_id"], "due_at": due_at}
    return _ready(
        payload, {**payload, "planned": planned},
        f"Assign cycle count for {tkind} {tid} ({len(planned)} bin(s)) to {staff['full_name']}.",
        [f"Create CYCLE_COUNT task and {len(planned)} PLANNED wms_count record(s)", f"Notify {staff['full_name']}"],
        warnings,
    )


def _exec_act17(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    tkey = f"{v['target_kind']}:{v['target_id']}"
    tsk = _create_task(
        conn, clock, corr_id, "CYCLE_COUNT", f"Cycle count {tkey}",
        v["operator"], v["due_at"], len(v["planned"]), v["target_id"], tkey,
    )
    for item in v["planned"]:
        cnt_id = next_id(conn, "CNT")
        conn.execute(
            "INSERT INTO wms_count VALUES (?,?,?,?,NULL,'PLANNED',?,?,?,NULL)",
            (cnt_id, item["bin_id"], item["sku_id"], item["expected_qty"], tsk, v["operator"], clock.now_iso()),
        )
    return tsk, {"bins": [i["bin_id"] for i in v["planned"]], "owner_id": v["operator"]}


# --- ACT-18 Stock Adjustment Request (R3 Multi-Batch) -----------------------

def _prep_act18(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    warnings: list[str] = []
    cnt_id = p.get("cnt_id")
    if cnt_id and not str(cnt_id).upper().startswith("CNT-"):
        # Treat non-CNT query as SKU/bin/hint
        if _resolve_sku(conn, str(cnt_id)) and not p.get("sku_id"):
            p = {**p, "sku_id": cnt_id}
        cnt_id = None

    if cnt_id:
        cnt = conn.execute("SELECT * FROM wms_count WHERE UPPER(cnt_id)=UPPER(?)", (str(cnt_id).strip(),)).fetchone()
    else:
        sku_row = _resolve_sku(conn, p.get("sku_id")) if p.get("sku_id") else None
        if p.get("sku_id") and not sku_row:
            return _invalid(f"SKU '{p['sku_id']}' not found.")
        sql = (
            "SELECT c.* FROM wms_count c "
            "WHERE c.status='COMPLETED' AND c.counted_qty <> c.expected_qty "
            "AND NOT EXISTS (SELECT 1 FROM wms_adjustment_request a WHERE a.cnt_id=c.cnt_id AND a.status='PENDING') "
        )
        params: list[Any] = []
        if p.get("bin_id"):
            sql += "AND UPPER(c.bin_id)=UPPER(?) "
            params.append(str(p["bin_id"]).strip())
        if sku_row:
            sql += "AND c.sku_id=? "
            params.append(sku_row["sku_id"])
        sql += "ORDER BY c.completed_at DESC, c.cnt_id DESC"
        rows = conn.execute(sql, params).fetchall()
        # Keep only latest completed count per (bin_id, sku_id) that is not stale
        latest_cands: list[sqlite3.Row] = []
        seen_pairs: set[tuple[str, str]] = set()
        for r in rows:
            pair = (r["bin_id"], r["sku_id"])
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            cur_q = int(conn.execute("SELECT COALESCE(SUM(qty),0) FROM wms_stock WHERE bin_id=?", (r["bin_id"],)).fetchone()[0])
            if cur_q == int(r["expected_qty"]):
                latest_cands.append(r)

        if not latest_cands:
            return _invalid("No eligible verified cycle count discrepancy found for stock adjustment.")
        if len(latest_cands) == 1 or sku_row or p.get("bin_id") or _is_generic_hint(p.get("cnt_id")):
            cnt = latest_cands[0]
            warnings.append(f"Auto-selected verified count on {cnt['bin_id']} (variance {int(cnt['counted_qty']) - int(cnt['expected_qty']):+d}).")
        else:
            # Prefer discrepancies that don't require recount first (< recount_pct)
            ins7 = ins_07_count_discrepancies(conn, clock)
            verified_ids = {it["cnt_id"] for it in ins7.get("items", []) if not it["needs_recount"] and not it["open_adjustment_id"]}
            preferred = [c for c in latest_cands if c["cnt_id"] in verified_ids]
            if len(preferred) == 1:
                cnt = preferred[0]
                warnings.append(f"Auto-selected verified count on {cnt['bin_id']}.")
            else:
                opts = []
                for c in (preferred or latest_cands)[:4]:
                    sn = conn.execute("SELECT name FROM wms_sku WHERE sku_id=?", (c["sku_id"],)).fetchone()["name"]
                    opts.append({"cnt_id": c["cnt_id"], "bin_id": c["bin_id"], "sku_name": sn, "variance": int(c["counted_qty"]) - int(c["expected_qty"])})
                desc = "; ".join(f"{o['sku_name']} in {o['bin_id']} ({o['variance']:+d}u)" for o in opts)
                return _needs(["cnt_id"], f"Multiple count discrepancies are open for adjustment: {desc}. Specify which product or bin to adjust.", candidates=opts)

    if not cnt or cnt["status"] != "COMPLETED":
        return _invalid("No COMPLETED cycle count found for this adjustment.")
    diff = int(cnt["counted_qty"]) - int(cnt["expected_qty"])
    if diff == 0:
        return _invalid(f"Count {cnt['cnt_id']} has zero variance; no adjustment needed.")
    newer = conn.execute(
        "SELECT cnt_id FROM wms_count WHERE bin_id=? AND sku_id=? AND status='COMPLETED' AND (completed_at>? OR (completed_at=? AND cnt_id>?))",
        (cnt["bin_id"], cnt["sku_id"], cnt["completed_at"], cnt["completed_at"], cnt["cnt_id"]),
    ).fetchone()
    if newer:
        return _invalid(f"Count {cnt['cnt_id']} was superseded by newer count {newer['cnt_id']}.")

    dup = conn.execute("SELECT adj_id FROM wms_adjustment_request WHERE cnt_id=? AND status='PENDING'", (cnt["cnt_id"],)).fetchone()
    if dup:
        return _conflict(f"Open adjustment request {dup['adj_id']} already exists for count {cnt['cnt_id']}.", existing_ref=dup["adj_id"])

    cur_bin_qty = int(conn.execute("SELECT COALESCE(SUM(qty),0) FROM wms_stock WHERE bin_id=?", (cnt["bin_id"],)).fetchone()[0])
    if cur_bin_qty != int(cnt["expected_qty"]):
        return _invalid(f"Count {cnt['cnt_id']} is stale (expected {cnt['expected_qty']}, current bin qty {cur_bin_qty}). Run a fresh cycle count (ACT-17) first.")

    outgoing, _ = get_committed_outgoing(conn)
    batches_in_bin = conn.execute(
        "SELECT s.batch_id, s.qty, b.received_date, b.expiry_date FROM wms_stock s "
        "JOIN wms_batch b ON b.batch_id=s.batch_id "
        "WHERE s.bin_id=? AND s.qty>0 ORDER BY COALESCE(b.expiry_date,'9999'), COALESCE(b.received_date,'9999'), s.batch_id",
        (cnt["bin_id"],),
    ).fetchall()

    raw_changes = p.get("batch_changes")
    if not raw_changes:
        if p.get("batch_id"):
            raw_changes = [{"batch_id": p["batch_id"], "qty_change": diff}]
        elif len(batches_in_bin) == 1:
            raw_changes = [{"batch_id": batches_in_bin[0]["batch_id"], "qty_change": diff}]
        elif len(batches_in_bin) > 1:
            # Propose a deterministic uncommitted batch split in the preview so the manager can review/edit/approve
            if diff > 0:
                raw_changes = [{"batch_id": batches_in_bin[-1]["batch_id"], "qty_change": diff}]
            else:
                rem_neg = abs(diff)
                proposed = []
                for b in batches_in_bin:
                    free_b = int(b["qty"]) - outgoing.get((cnt["bin_id"], b["batch_id"]), 0)
                    if free_b <= 0:
                        continue
                    take = min(rem_neg, free_b)
                    proposed.append({"batch_id": b["batch_id"], "qty_change": -take})
                    rem_neg -= take
                    if rem_neg == 0:
                        break
                if rem_neg > 0:
                    return _invalid(f"Not enough uncommitted stock across batches in {cnt['bin_id']} to adjust {diff} units.")
                raw_changes = proposed
            warnings.append(
                f"Auto-proposed adjustment split across {len(batches_in_bin)} batches in {cnt['bin_id']} — review and Edit Proposal if variance belongs to a different batch."
            )
        else:
            return _invalid(f"No batches found in {cnt['bin_id']} to adjust.")

    if sum(int(x["qty_change"]) for x in raw_changes) != diff:
        return _invalid(f"Sum of batch_changes must equal count variance ({diff}).")

    bin_cap = conn.execute("SELECT capacity_units FROM wms_bin WHERE bin_id=?", (cnt["bin_id"],)).fetchone()["capacity_units"]
    if cur_bin_qty + diff > int(bin_cap):
        return _invalid(f"Adjustment would exceed {cnt['bin_id']} capacity ({cur_bin_qty + diff} > {bin_cap}).")

    for ch in raw_changes:
        b_row = conn.execute("SELECT sku_id, received_date, expiry_date FROM wms_batch WHERE batch_id=?", (ch["batch_id"],)).fetchone()
        if not b_row or b_row["sku_id"] != cnt["sku_id"]:
            return _invalid(f"Batch {ch['batch_id']} does not belong to {cnt['sku_id']}.")
        delta = int(ch["qty_change"])
        if delta == 0:
            return _invalid("Each batch_change must be non-zero.")
        if delta < 0:
            cur_b = conn.execute("SELECT COALESCE(SUM(qty),0) FROM wms_stock WHERE batch_id=? AND bin_id=?", (ch["batch_id"], cnt["bin_id"])).fetchone()[0]
            free_b = int(cur_b) - outgoing.get((cnt["bin_id"], ch["batch_id"]), 0)
            if free_b + delta < 0:
                return _invalid(f"Batch {ch['batch_id']} only has {free_b} free units in {cnt['bin_id']} after commitments.")

    reason = (p.get("reason") or "").strip()
    if not reason:
        reason = "Verified cycle count discrepancy"
        warnings.append("Auto-filled adjustment reason. You can Edit Proposal to customize it.")
    payload = {"cnt_id": cnt["cnt_id"], "batch_changes": raw_changes, "reason": reason}
    validated = {
        **payload, "bin_id": cnt["bin_id"], "sku_id": cnt["sku_id"],
        "primary_batch_id": raw_changes[0]["batch_id"], "qty_change": diff,
        "ic_id": _inventory_controller_id(conn, clock),
    }
    return _ready(
        payload, validated,
        f"Raise stock adjustment on {cnt['bin_id']} ({cnt['sku_id']}) for {diff:+d} units from {cnt['cnt_id']}: {raw_changes}.",
        ["Create pending stock adjustment request (stock updates once approved/closed)", "Notify inventory controller"],
        warnings,
    )


def _exec_act18(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    adj_id = next_id(conn, "ADJ")
    conn.execute(
        "INSERT INTO wms_adjustment_request VALUES (?,?,?,?,?,?,?,'PENDING',?,NULL)",
        (adj_id, v["cnt_id"], v["bin_id"], v["sku_id"], v["primary_batch_id"], v["qty_change"], v["reason"], clock.now_iso()),
    )
    for idx, ch in enumerate(v["batch_changes"], start=1):
        conn.execute("INSERT INTO wms_adjustment_line VALUES (?,?,?,?)", (adj_id, idx, ch["batch_id"], int(ch["qty_change"])))
    _notify(
        conn, clock, corr_id, "ASSIGNEE_NOTICE", v["ic_id"],
        f"Stock adjustment request {adj_id}",
        f"Adjustment {adj_id} for {v['bin_id']} ({v['sku_id']}): {v['qty_change']:+d} units ({v['reason']}).",
        linked_ref=adj_id, purpose="ADJUSTMENT",
    )
    return adj_id, {"cnt_id": v["cnt_id"], "qty_change": v["qty_change"]}


# --- ACT-19 Quarantine or Disposal Request -----------------------------------

def _normalize_qdr_reason(raw_reason: str | None, note: str | None, is_expired_batch: bool, has_qc_fail: bool) -> tuple[str | None, str, bool]:
    """Normalize free-text reason to ACT-19 enum while keeping strict explicit EXPIRED checks."""
    raw = (raw_reason or "").strip()
    note_txt = (note or "").strip()
    if not raw:
        if is_expired_batch:
            return "EXPIRED", note_txt, True
        if has_qc_fail:
            return "QUALITY_FAIL", note_txt, True
        return "OTHER", note_txt or "Quarantine/disposal requested by manager", True
    up = raw.upper()
    if up in ("EXPIRED", "DAMAGED", "QUALITY_FAIL", "OTHER"):
        return up, note_txt, False
    low = raw.lower()
    preserved_note = note_txt or raw
    if "expir" in low:
        return "EXPIRED", preserved_note, True
    if any(k in low for k in ("damag", "broken", "leak", "spoil", "crush")):
        return "DAMAGED", preserved_note, True
    if any(k in low for k in ("quality", "fail", "qc", "defect", "contamin")):
        return "QUALITY_FAIL", preserved_note, True
    return "OTHER", preserved_note, True


def _prep_act19(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    p = {
        **p,
        "source_bin_id": p.get("source_bin_id") or p.get("source") or p.get("from_loc"),
        "target_bin_id": p.get("target_bin_id") or p.get("target") or p.get("to_loc"),
    }
    batch_ctx = p.get("_batch_ctx") or {}
    extra_incoming: dict[str, int] = dict(batch_ctx.get("incoming") or {})
    extra_outgoing: dict[tuple[str, str], int] = dict(batch_ctx.get("outgoing") or {})
    extra_bin_skus: dict[str, set[str]] = {k: set(v) for k, v in (batch_ctx.get("bin_skus") or {}).items()}
    warnings: list[str] = []
    auto_notes: list[str] = []

    raw_req = (p.get("request_type") or "").strip().upper()
    raw_reason = (p.get("reason") or "").strip()
    raw_note = (p.get("note") or "").strip()
    if not raw_req:
        hint_blob = f"{raw_reason} {raw_note}".lower()
        if any(k in hint_blob for k in ("dispos", "discard", "destroy", "scrap", "write off", "write-off")) and "quarant" not in hint_blob:
            req_type = "DISPOSAL"
        else:
            req_type = "QUARANTINE"
        auto_notes.append(f"request type ({req_type})")
    else:
        req_type = raw_req
    if req_type not in ("QUARANTINE", "DISPOSAL"):
        return _invalid("request_type must be QUARANTINE or DISPOSAL.")

    raw_batch = (p.get("batch_id") or "").strip()
    sku_query = p.get("sku_id")
    if raw_batch and not raw_batch.upper().startswith("LOT-"):
        if not sku_query and not _is_generic_hint(raw_batch):
            sku_query = raw_batch
        raw_batch = ""

    sku_row = _resolve_sku(conn, sku_query) if sku_query else None
    if sku_query and not sku_row:
        return _invalid(f"SKU '{sku_query}' not found.")

    outgoing, _ = get_committed_outgoing(conn)

    if not raw_batch or not p.get("source_bin_id"):
        if raw_batch:
            batch_chk = conn.execute("SELECT * FROM wms_batch WHERE batch_id=?", (raw_batch,)).fetchone()
            if not batch_chk:
                return _invalid(f"Batch {raw_batch} not found.")
        pending_keys = {
            (r["bin_id"], r["batch_id"])
            for r in conn.execute("SELECT bin_id, batch_id FROM wms_disposal_request WHERE request_type=? AND status='PENDING'", (req_type,))
        }
        sql = (
            "SELECT d.bin_id, d.batch_id, d.sku_id, d.qty, d.received_date, d.expiry_date, d.zone_code, d.zone_type, d.stock_status, k.name AS sku_name "
            "FROM v_stock_detail d JOIN wms_sku k ON k.sku_id=d.sku_id WHERE d.qty > 0"
        )
        params: list[Any] = []
        if raw_batch:
            sql += " AND d.batch_id=?"
            params.append(raw_batch)
        if sku_row:
            sql += " AND d.sku_id=?"
            params.append(sku_row["sku_id"])
        if p.get("source_bin_id"):
            sql += " AND UPPER(d.bin_id)=UPPER(?)"
            params.append(str(p["source_bin_id"]).strip())
        elif req_type == "QUARANTINE":
            sql += " AND d.zone_type NOT IN ('QUARANTINE','DAMAGED')"
        else:
            sql += " AND d.zone_type <> 'DAMAGED'"

        rows = conn.execute(sql, params).fetchall()
        cands = []
        for r in rows:
            free_q = int(r["qty"]) - outgoing.get((r["bin_id"], r["batch_id"]), 0) - extra_outgoing.get((r["bin_id"], r["batch_id"]), 0)
            if free_q > 0:
                cands.append({**dict(r), "free_qty": free_q, "has_pending": (r["bin_id"], r["batch_id"]) in pending_keys})

        if not cands:
            if raw_batch and p.get("source_bin_id"):
                return _invalid(f"Source bin {p['source_bin_id']} does not hold free stock of {raw_batch}.")
            label = sku_row["name"] if sku_row else (raw_batch or "matching stock")
            return _invalid(f"No free eligible stock found for {label} outside held zones.")

        prefer_expired = "expir" in raw_reason.lower() or "expir" in str(p.get("batch_id") or "").lower()
        cands.sort(key=lambda c: (
            1 if c["has_pending"] else 0,
            0 if c["stock_status"] == "EXPIRED" else (1 if (not prefer_expired and c["stock_status"] == "HOLD") else 2),
            0 if c["zone_type"] in ("PICK", "RESERVE", "STAGING", "RETURNS") else 1,
            c["expiry_date"] or "9999-12-31",
            c["received_date"] or "9999-12-31",
            -c["free_qty"],
            c["bin_id"],
        ))

        if not raw_batch and not sku_row and not p.get("source_bin_id"):
            # Unscoped call: auto-pick only if 1 flagged candidate or generic hint given
            flagged = [c for c in cands if not c["has_pending"] and c["stock_status"] in ("EXPIRED", "HOLD")]
            pool = flagged or [c for c in cands if not c["has_pending"]]
            if len(pool) != 1 and not _is_generic_hint(p.get("batch_id")):
                show = (pool or cands)[:4]
                desc = "; ".join(f"{x['sku_name']} in {x['bin_id']} ({x['free_qty']}u, {x['stock_status']})" for x in show)
                return _needs(["sku_id"], f"Multiple stock lots can be moved: {desc}. Specify which product or say 'all expired stock'.", candidates=show)
            chosen = (pool or cands)[0]
        else:
            non_pending = [c for c in cands if not c["has_pending"]]
            chosen = non_pending[0] if non_pending else cands[0]

        if not raw_batch:
            raw_batch = chosen["batch_id"]
            auto_notes.append("batch")
        if not p.get("source_bin_id"):
            p["source_bin_id"] = chosen["bin_id"]
            auto_notes.append(f"source bin ({chosen['bin_id']})")

    batch = conn.execute("SELECT * FROM wms_batch WHERE batch_id=?", (raw_batch,)).fetchone()
    if not batch:
        return _invalid(f"Batch {raw_batch} not found.")

    st = conn.execute("SELECT qty FROM wms_stock WHERE batch_id=? AND bin_id=?", (batch["batch_id"], p["source_bin_id"])).fetchone()
    if not st or int(st["qty"]) <= 0:
        return _invalid(f"Source bin {p['source_bin_id']} does not hold any units of {batch['batch_id']}.")

    dup = conn.execute(
        "SELECT qdr_id FROM wms_disposal_request WHERE bin_id=? AND batch_id=? AND request_type=? AND status='PENDING'",
        (p["source_bin_id"], batch["batch_id"], req_type),
    ).fetchone()
    if dup:
        return _conflict(f"Pending {req_type} request {dup['qdr_id']} already exists for {batch['batch_id']} in {p['source_bin_id']}.", existing_ref=dup["qdr_id"])

    free_here = int(st["qty"]) - outgoing.get((p["source_bin_id"], batch["batch_id"]), 0) - extra_outgoing.get((p["source_bin_id"], batch["batch_id"]), 0)
    if p.get("qty") in (None, ""):
        if free_here <= 0:
            return _conflict(f"Only 0 units of {batch['batch_id']} in {p['source_bin_id']} are uncommitted (active tasks/picks protect the rest).")
        qty = free_here
        auto_notes.append(f"full uncommitted quantity ({qty})")
    else:
        qty = int(p["qty"])
    if qty <= 0:
        return _invalid("Quantity must be positive.")
    if int(st["qty"]) < qty:
        return _invalid(f"Source bin {p['source_bin_id']} does not hold {qty} units of {batch['batch_id']}.")
    if free_here < qty:
        return _conflict(f"Only {free_here} units of {batch['batch_id']} in {p['source_bin_id']} are uncommitted (active tasks/picks protect the rest).")

    is_expired_batch = bool(batch["expiry_date"] and batch["expiry_date"] < clock.business_date())
    qc_row = conn.execute(
        "SELECT json_extract(outcome_json, '$.result') AS res FROM task_task "
        "WHERE task_type='QUALITY_INSPECTION' AND linked_ref=? AND status='DONE' "
        "ORDER BY closed_at DESC, task_id DESC LIMIT 1",
        (batch["batch_id"],),
    ).fetchone()
    has_qc_fail = bool(qc_row and qc_row["res"] == "FAIL")

    reason, note_text, reason_auto = _normalize_qdr_reason(raw_reason, raw_note, is_expired_batch, has_qc_fail)
    if reason == "EXPIRED" and not is_expired_batch:
        return _invalid(f"Batch {batch['batch_id']} is NOT expired as of {clock.business_date()} (expiry: {batch['expiry_date']}).")
    if reason == "DAMAGED" and not note_text:
        note_text = "Damaged stock flagged for quarantine/disposal"
        auto_notes.append("damage note")
    if reason_auto:
        auto_notes.append(f"reason ({reason})")

    target_ztype = "QUARANTINE" if req_type == "QUARANTINE" else "DAMAGED"
    target_bin = p.get("target_bin_id")
    if target_bin:
        tb = conn.execute("SELECT z.zone_type FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.bin_id=? AND b.active=1", (target_bin,)).fetchone()
        room = max(0, bin_free_room(conn, target_bin) - extra_incoming.get(target_bin, 0))
        c_skus = (get_committed_incoming_skus(conn).get(target_bin, set()) | extra_bin_skus.get(target_bin, set())) - {batch["sku_id"]}
        if not tb or tb["zone_type"] != target_ztype or room < qty or c_skus:
            return _invalid(f"Target bin {target_bin} is invalid, holds another SKU, or lacks {qty} free space in {target_ztype}.")
    else:
        target_bin = resolve_held_dest_bin(
            conn, batch["sku_id"], target_ztype, qty,
            extra_incoming=extra_incoming, extra_bin_skus=extra_bin_skus,
        )
        if not target_bin and not raw_req and req_type == "QUARANTINE" and is_expired_batch:
            dmg_dup = conn.execute(
                "SELECT qdr_id FROM wms_disposal_request WHERE bin_id=? AND batch_id=? AND request_type='DISPOSAL' AND status='PENDING'",
                (p["source_bin_id"], batch["batch_id"]),
            ).fetchone()
            dmg_bin = None if dmg_dup else resolve_held_dest_bin(
                conn, batch["sku_id"], "DAMAGED", qty,
                extra_incoming=extra_incoming, extra_bin_skus=extra_bin_skus,
            )
            if dmg_bin:
                req_type = "DISPOSAL"
                target_bin = dmg_bin
                auto_notes = [n if not n.startswith("request type") else "request type (DISPOSAL)" for n in auto_notes]
                warnings.append("Quarantine zone has no remaining free bin under one-SKU-per-bin rules; auto-selected DISPOSAL into Damaged & Disposal zone.")
        if not target_bin:
            return _invalid(f"No {target_ztype} bin has {qty} free space compatible with this product (zone may be full).")
        auto_notes.append(f"target bin ({target_bin})")

    if auto_notes:
        warnings.append(f"Auto-selected {', '.join(auto_notes)} from warehouse records. Review and Approve, Edit, or Reject.")
    open_orders = [r[0] for r in conn.execute("SELECT DISTINCT o.order_id FROM erp_order o JOIN erp_order_line l ON l.order_id=o.order_id WHERE l.sku_id=? AND o.status NOT IN ('DISPATCHED','CANCELLED')", (batch["sku_id"],))]
    if open_orders:
        warnings.append(f"Open orders exist for {batch['sku_id']}: {', '.join(open_orders[:5])}.")

    sku_name_row = conn.execute("SELECT name FROM wms_sku WHERE sku_id=?", (batch["sku_id"],)).fetchone()
    sku_disp = sku_name_row["name"] if sku_name_row else batch["sku_id"]
    payload = {
        "request_type": req_type, "batch_id": batch["batch_id"], "sku_id": batch["sku_id"],
        "source_bin_id": p["source_bin_id"], "qty": qty, "reason": reason,
        "note": note_text, "target_bin_id": target_bin,
    }
    return _ready(
        payload, {**payload, "ic_id": _inventory_controller_id(conn, clock)},
        f"Request {req_type} of {qty} x {sku_disp} ({batch['batch_id']}) from {p['source_bin_id']} to {target_bin} ({reason}).",
        [f"Create pending {req_type.lower()} request", "Notify inventory controller (stock moves once completed)"],
        warnings,
    )


def _exec_act19(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    qdr_id = next_id(conn, "QDR")
    conn.execute(
        "INSERT INTO wms_disposal_request VALUES (?,?,?,?,?,?,?, ?, ?, 'PENDING', ?, NULL)",
        (qdr_id, v["request_type"], v["source_bin_id"], v["batch_id"], v["sku_id"], v["qty"], v["reason"], v["note"], v["target_bin_id"], clock.now_iso()),
    )
    _notify(
        conn, clock, corr_id, "ASSIGNEE_NOTICE", v["ic_id"],
        f"{v['request_type']} request {qdr_id}",
        f"{v['request_type']} {v['qty']} x {v['batch_id']} from {v['source_bin_id']} -> {v['target_bin_id']} ({v['reason']}).",
        linked_ref=qdr_id, purpose=v["request_type"],
    )
    return qdr_id, {"request_type": v["request_type"], "target_bin_id": v["target_bin_id"]}


# --- ACT-20 Stock Transfer Request (D6 / D30) --------------------------------

def _normalize_transfer_loc(conn: sqlite3.Connection, raw: Any) -> tuple[str, str | None]:
    """Classify transfer location string as WH01, WH02, BIN, ZONE, or RAW."""
    if raw is None or str(raw).strip() == "":
        return ("NONE", None)
    s = str(raw).strip()
    low = s.lower()
    if low in ("wh-01", "wh01", "wh1", "main", "main warehouse"):
        return ("WH01", None)
    if low in ("wh-02", "wh02", "wh2", "backup", "backup warehouse"):
        return ("WH02", "WH-02")
    b = conn.execute("SELECT bin_id FROM wms_bin WHERE UPPER(bin_id)=UPPER(?)", (s,)).fetchone()
    if b:
        return ("BIN", b["bin_id"])
    zc = resolve_zone_code(conn, s)
    if zc:
        return ("ZONE", zc)
    return ("RAW", s)


def _prep_act20(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    src_val = p.get("source") or p.get("from_loc") or p.get("source_bin_id")
    dst_val = p.get("target") or p.get("to_loc") or p.get("target_bin_id") or p.get("pick_bin_id")
    batch_ctx = p.get("_batch_ctx") or {}
    extra_incoming: dict[str, int] = dict(batch_ctx.get("incoming") or {})
    extra_outgoing: dict[tuple[str, str], int] = dict(batch_ctx.get("outgoing") or {})
    extra_bin_skus: dict[str, set[str]] = {k: set(v) for k, v in (batch_ctx.get("bin_skus") or {}).items()}
    warnings: list[str] = []
    auto_notes: list[str] = []

    src_kind, src_norm = _normalize_transfer_loc(conn, src_val)
    dst_kind, dst_norm = _normalize_transfer_loc(conn, dst_val)

    # Reject explicit unknown / WH-03 locations upfront
    if src_kind == "RAW":
        return _invalid("Transfer out of scope: source must be a valid WH-01 bin/zone or WH-02.")
    if dst_kind == "RAW":
        return _invalid("Transfer out of scope: destination must be a valid WH-01 bin/zone or WH-02.")

    sku_row = _resolve_sku(conn, p.get("sku_id")) if p.get("sku_id") else None
    if p.get("sku_id") and not sku_row:
        return _invalid(f"SKU '{p['sku_id']}' not found.")
    if not sku_row and src_kind == "BIN":
        bin_skus = conn.execute(
            "SELECT DISTINCT b.sku_id FROM wms_stock s JOIN wms_batch b ON b.batch_id=s.batch_id WHERE s.bin_id=? AND s.qty>0",
            (src_norm,),
        ).fetchall()
        if len(bin_skus) == 1:
            sku_row = _resolve_sku(conn, bin_skus[0]["sku_id"])
            auto_notes.append(f"product ({sku_row['name']})")
    if not sku_row:
        return _needs(["sku_id"], "Specify which product you want to transfer.")

    req_qty = int(p["qty"]) if p.get("qty") not in (None, "") else None
    if req_qty is not None and req_qty <= 0:
        return _invalid("Transfer quantity must be positive.")

    batch_id = p.get("batch_id")
    _, wh2_out = get_committed_outgoing(conn)

    # Resolve source location when omitted, WH01, or ZONE
    if src_kind in ("NONE", "WH01", "ZONE"):
        src_zone = src_norm if src_kind == "ZONE" else None
        elig = [
            r for r in eligible_stock_rows(conn, sku_row["sku_id"])
            if (not batch_id or r["batch_id"] == batch_id)
            and (not src_zone or r["zone_code"] == src_zone)
            and (dst_kind != "BIN" or r["bin_id"] != dst_norm)
        ]
        # Subtract intra-batch outgoing
        elig = [
            {**r, "free_qty": r["free_qty"] - extra_outgoing.get((r["bin_id"], r["batch_id"]), 0)}
            for r in elig
        ]
        elig = [r for r in elig if r["free_qty"] > 0]
        if elig:
            # Prefer RESERVE bins in fuller zones first (so transfers relieve crowded reserve zones cleanly)
            zone_fills = {zf["zone_code"]: float(zf["fill_pct"]) for zf in conn.execute("SELECT zone_code, fill_pct FROM v_zone_fill")}
            elig.sort(key=lambda r: (0 if r["zone_type"] == "RESERVE" else 1, -zone_fills.get(r["zone_code"], 0.0), -r["free_qty"], r["bin_id"]))
            src = elig[0]["bin_id"]
            auto_notes.append(f"source ({src})")
        elif src_kind == "NONE" and dst_kind != "WH02":
            w2_row = conn.execute("SELECT COALESCE(qty,0) AS q FROM wms_wh2_stock WHERE sku_id=?", (sku_row["sku_id"],)).fetchone()
            w2_free = (int(w2_row["q"]) if w2_row else 0) - wh2_out.get(sku_row["sku_id"], 0)
            if w2_free > 0:
                src = "WH-02"
                src_kind = "WH02"
                auto_notes.append("source (WH-02)")
            else:
                return _invalid(f"No free stock available in WH-01 or WH-02 to transfer for {sku_row['name']}.")
        else:
            return _invalid(f"No free eligible stock found in {src_zone or 'WH-01'} for {sku_row['name']}.")
    else:
        src = src_norm

    # Enforce WH-02 -> WH-01 perishable check right away before resolving destination
    if src == "WH-02" and dst_kind != "WH02" and sku_row["is_perishable"] == 1:
        return _invalid(
            f"{sku_row['name']} is perishable and cannot be transferred from the backup warehouse to the main warehouse because expiry dates are not tracked there."
        )

    # Resolve destination location when omitted, WH01, or ZONE
    if dst_kind in ("NONE", "WH01", "ZONE"):
        dst_zone = dst_norm if dst_kind == "ZONE" else None
        need_probe = req_qty or 1
        allocs, rem = allocate_sellable_dest_bins(
            conn, sku_row["sku_id"], need_probe, preferred_zone=dst_zone, exclude_bin=src,
            extra_incoming=extra_incoming, extra_bin_skus=extra_bin_skus, allow_split=False,
        )
        if not allocs and req_qty is None:
            allocs, rem = allocate_sellable_dest_bins(
                conn, sku_row["sku_id"], 1, preferred_zone=dst_zone, exclude_bin=src,
                extra_incoming=extra_incoming, extra_bin_skus=extra_bin_skus, allow_split=False,
            )
        if allocs:
            dst = allocs[0][0]
            auto_notes.append(f"target ({dst})")
        elif dst_kind == "NONE" and src != "WH-02":
            dst = "WH-02"
            auto_notes.append("target (WH-02)")
        else:
            return _invalid(f"No eligible sellable bin in {dst_zone or 'WH-01'} has free room for {sku_row['name']}.")
    else:
        dst = dst_norm

    if src == dst:
        return _invalid("Source and destination must differ.")
    if src != "WH-02" and dst != "WH-02":
        s_bin = conn.execute("SELECT z.wh_id, z.zone_type FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.bin_id=?", (src,)).fetchone()
        d_bin = conn.execute("SELECT z.wh_id, z.zone_type FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.bin_id=?", (dst,)).fetchone()
        if not s_bin or not d_bin or s_bin["wh_id"] != "WH-01" or d_bin["wh_id"] != "WH-01":
            return _invalid("Transfer out of scope: at least one end must be in WH-01 and neither WH-03/external.")
        trf_type = "BIN_TO_BIN"
    elif src == "WH-02":
        d_bin = conn.execute("SELECT z.wh_id, z.zone_type FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.bin_id=?", (dst,)).fetchone()
        if not d_bin or d_bin["wh_id"] != "WH-01":
            return _invalid("Transfer from WH-02 must go to a valid WH-01 bin (WH-02 to external site is refused).")
        if sku_row["is_perishable"] == 1:
            return _invalid(
                f"{sku_row['name']} is perishable and cannot be transferred from the backup warehouse to the main warehouse because expiry dates are not tracked there."
            )
        trf_type = "FROM_WH02"
    else:
        s_bin = conn.execute("SELECT z.wh_id, z.zone_type FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.bin_id=?", (src,)).fetchone()
        if not s_bin or s_bin["wh_id"] != "WH-01":
            return _invalid("Transfer to WH-02 must originate from a valid WH-01 bin.")
        trf_type = "TO_WH02"

    dst_room = None
    if dst != "WH-02":
        d_info = conn.execute("SELECT b.home_sku_id, z.zone_type FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.bin_id=? AND b.active=1", (dst,)).fetchone()
        if not d_info or d_info["zone_type"] not in ("PICK", "RESERVE"):
            return _invalid(f"Destination {dst} is not a sellable PICK/RESERVE bin. For quarantine/disposal use ACT-19.")
        if d_info["home_sku_id"] and d_info["home_sku_id"] != sku_row["sku_id"]:
            return _invalid(f"Destination {dst} is home bin for {d_info['home_sku_id']}.")
        other = conn.execute("SELECT 1 FROM wms_stock s JOIN wms_batch bt ON bt.batch_id=s.batch_id WHERE s.bin_id=? AND s.qty>0 AND bt.sku_id<>?", (dst, sku_row["sku_id"])).fetchone()
        if other:
            return _invalid(f"Destination {dst} already holds a different SKU.")
        dst_room = max(0, bin_free_room(conn, dst) - extra_incoming.get(dst, 0))
        if dst_room <= 0:
            return _invalid(f"Destination {dst} has no free capacity.")

    dup = conn.execute("SELECT trf_id FROM wms_transfer_request WHERE from_loc=? AND to_loc=? AND sku_id=? AND status='PENDING'", (src, dst, sku_row["sku_id"])).fetchone()
    if dup:
        return _conflict(f"Pending transfer {dup['trf_id']} already exists for {sku_row['sku_id']} ({src} -> {dst}).", existing_ref=dup["trf_id"])

    if trf_type == "FROM_WH02":
        w2_row = conn.execute("SELECT COALESCE(qty,0) AS q FROM wms_wh2_stock WHERE sku_id=?", (sku_row["sku_id"],)).fetchone()
        w2_qty = (int(w2_row["q"]) if w2_row else 0) - wh2_out.get(sku_row["sku_id"], 0)
        if w2_qty <= 0:
            return _invalid(f"WH-02 only has {w2_qty} free units of {sku_row['sku_id']}.")
        max_take = min(w2_qty, dst_room) if dst_room is not None else w2_qty
        qty = req_qty if req_qty is not None else max_take
        if req_qty is None:
            auto_notes.append(f"quantity ({qty})")
        if w2_qty < qty:
            return _invalid(f"WH-02 only has {w2_qty} free units of {sku_row['sku_id']}.")
        batch_id = None
    else:
        rows = [
            {**r, "free_qty": r["free_qty"] - extra_outgoing.get((r["bin_id"], r["batch_id"]), 0)}
            for r in eligible_stock_rows(conn, sku_row["sku_id"])
            if r["bin_id"] == src and (not batch_id or r["batch_id"] == batch_id)
        ]
        rows = [r for r in rows if r["free_qty"] > 0]
        if not rows:
            return _invalid(f"Source {src} lacks free usable units of {sku_row['sku_id']}.")
        max_batch = rows[0]["free_qty"]
        max_take = min(max_batch, dst_room) if dst_room is not None else max_batch
        qty = req_qty if req_qty is not None else max_take
        if req_qty is None:
            auto_notes.append(f"quantity ({qty})")
        if sum(r["free_qty"] for r in rows) < qty:
            return _invalid(f"Source {src} lacks {qty} free usable units of {sku_row['sku_id']}.")
        if not batch_id:
            if rows[0]["rem_qty"] < qty:
                return _invalid(f"Single batch {rows[0]['batch_id']} in {src} only has {rows[0]['rem_qty']} free; specify batch_id or split.")
            batch_id = rows[0]["batch_id"]

    if dst_room is not None and dst_room < qty:
        return _invalid(f"Destination {dst} lacks {qty} free capacity (has {dst_room}).")

    if auto_notes:
        warnings.append(f"Auto-selected {', '.join(auto_notes)} from warehouse records. Review and Approve, Edit, or Reject.")

    payload = {"transfer_type": trf_type, "sku_id": sku_row["sku_id"], "batch_id": batch_id, "qty": qty, "from_loc": src, "to_loc": dst}
    return _ready(
        payload, {**payload, "ic_id": _inventory_controller_id(conn, clock)},
        f"Request {trf_type} transfer of {qty} x {sku_row['name']} from {src} to {dst}.",
        ["Create pending transfer request (stock moves once completed)", "Notify inventory controller"],
        warnings,
    )


def _exec_act20(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    trf_id = next_id(conn, "TRF")
    conn.execute(
        "INSERT INTO wms_transfer_request VALUES (?,?,?,?,?,?,?,'PENDING',?,NULL)",
        (trf_id, v["transfer_type"], v["sku_id"], v["batch_id"], v["qty"], v["from_loc"], v["to_loc"], clock.now_iso()),
    )
    _notify(
        conn, clock, corr_id, "ASSIGNEE_NOTICE", v["ic_id"],
        f"Transfer request {trf_id}",
        f"{v['transfer_type']}: {v['qty']} x {v['sku_id']} from {v['from_loc']} to {v['to_loc']}.",
        linked_ref=trf_id, purpose="TRANSFER",
    )
    return trf_id, {"transfer_type": v["transfer_type"], "from": v["from_loc"], "to": v["to_loc"]}


# --- ACT-21 Picking Task ------------------------------------------------------

def _prep_act21(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    order, err = _resolve_order_row(conn, clock, p.get("order_id"), ("OPEN", "PICKING"), exclude_task_type="PICK")
    if err:
        return err
    if order["status"] not in ("OPEN", "PICKING"):
        return _invalid(f"Order {order['order_id']} is {order['status']} (must be OPEN or partially PICKING).")

    dup = conn.execute(
        "SELECT task_id FROM task_task WHERE task_type='PICK' AND target_key=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')",
        (order["order_id"],),
    ).fetchone()
    if dup:
        return _conflict(f"Order {order['order_id']} already has active picking task {dup['task_id']}.", existing_ref=dup["task_id"])

    due_at, err = _resolve_due(clock, p.get("due_at"))
    if err:
        return err
    warnings: list[str] = []
    if not p.get("order_id") or not str(p.get("order_id")).upper().startswith("SO-"):
        warnings.append(f"Auto-selected customer order {order['order_id']} ({order['priority']}) from warehouse records.")
    staff, err = _resolve_staff_for_action(conn, clock, p.get("operator"), "PICKING", due_at, warnings)
    if err:
        return err

    lines = conn.execute("SELECT line_no, sku_id, qty FROM erp_order_line WHERE order_id=?", (order["order_id"],)).fetchall()
    total_rem = 0
    for l in lines:
        already = int(conn.execute("SELECT COALESCE(SUM(qty),0) FROM wms_pick_commitment WHERE order_id=? AND line_no=? AND status='ACTIVE'", (order["order_id"], l["line_no"])).fetchone()[0])
        rem = max(0, int(l["qty"]) - already)
        total_rem += rem
        if rem > 0:
            free_sku = sum(r["free_qty"] for r in eligible_stock_rows(conn, l["sku_id"]))
            if free_sku < rem:
                warnings.append(f"Short stock for {l['sku_id']}: needs {rem} unpicked, {free_sku} free usable (partial pick allowed).")

    payload = {"order_id": order["order_id"], "operator": staff["staff_id"], "due_at": due_at}
    return _ready(
        payload, {**payload, "priority": order["priority"], "work_units": total_rem},
        f"Assign picking task for {order['order_id']} ({total_rem} remaining units) to {staff['full_name']} ({staff['staff_id']}).",
        ["Create PICK task (OPEN)", "Set order status to PICKING", f"Notify {staff['full_name']}"],
        warnings,
    )


def _exec_act21(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    tsk = _create_task(
        conn, clock, corr_id, "PICK", f"Pick {v['order_id']}",
        v["operator"], v["due_at"], v["work_units"], v["order_id"], v["order_id"], priority=v["priority"],
    )
    conn.execute("UPDATE erp_order SET status='PICKING' WHERE order_id=? AND status='OPEN'", (v["order_id"],))
    return tsk, {"order_id": v["order_id"], "owner_id": v["operator"]}


# --- ACT-22 Reprioritise Order ------------------------------------------------

def _prep_act22(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    req_new_p = str(p["new_priority"]).upper() if p.get("new_priority") else None
    order, err = _resolve_order_row(
        conn, clock, p.get("order_id"), ("OPEN", "PICKING"),
        exclude_priorities=(req_new_p,) if req_new_p else ("URGENT",),
    )
    if err:
        return err
    if order["status"] not in ("OPEN", "PICKING"):
        return _invalid(f"Order {order['order_id']} is already {order['status']} (must be OPEN or PICKING).")

    warnings: list[str] = []
    if not p.get("order_id") or not str(p.get("order_id")).upper().startswith("SO-"):
        warnings.append(f"Auto-selected customer order {order['order_id']}.")

    if p.get("new_priority"):
        new_p = str(p["new_priority"]).upper()
    else:
        step_up = {"LOW": "NORMAL", "NORMAL": "HIGH", "HIGH": "URGENT", "URGENT": "URGENT"}
        new_p = "URGENT" if (order["cutoff_at"] and order["cutoff_at"] <= clock.now_iso()) else step_up.get(order["priority"], "URGENT")
        warnings.append(f"Auto-selected priority {new_p}.")
    if new_p not in ("LOW", "NORMAL", "HIGH", "URGENT"):
        return _invalid("new_priority must be LOW, NORMAL, HIGH, or URGENT.")
    if order["priority"] == new_p:
        return _invalid(f"No change: order {order['order_id']} is already {new_p}.")

    reason = (p.get("reason") or "").strip()
    if not reason:
        reason = "Urgent dispatch cutoff / priority escalation"
        warnings.append("Auto-filled reprioritisation reason. You can Edit Proposal to customize it.")

    picker_row = conn.execute(
        "SELECT task_id, owner_id FROM task_task WHERE task_type='PICK' AND linked_ref=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED') LIMIT 1",
        (order["order_id"],),
    ).fetchone()
    payload = {"order_id": order["order_id"], "new_priority": new_p, "reason": reason}
    return _ready(
        payload, {**payload, "old_priority": order["priority"], "picker_id": picker_row["owner_id"] if picker_row else None, "pick_task_id": picker_row["task_id"] if picker_row else None},
        f"Change priority of {order['order_id']} from {order['priority']} to {new_p} ({reason}).",
        ["Update erp_order.priority", "Insert erp_reprioritisation record"] + (["Notify assigned picker"] if picker_row else []),
        warnings,
    )


def _exec_act22(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    rpr_id = next_id(conn, "RPR")
    conn.execute("UPDATE erp_order SET priority=? WHERE order_id=?", (v["new_priority"], v["order_id"]))
    conn.execute("INSERT INTO erp_reprioritisation VALUES (?,?,?,?,?,?)", (rpr_id, v["order_id"], v["old_priority"], v["new_priority"], v["reason"], clock.now_iso()))
    if v["pick_task_id"]:
        conn.execute("UPDATE task_task SET priority=? WHERE task_id=?", (v["new_priority"], v["pick_task_id"]))
        _notify(
            conn, clock, corr_id, "ASSIGNEE_NOTICE", v["picker_id"],
            f"Order {v['order_id']} reprioritised to {v['new_priority']}",
            f"Order {v['order_id']} changed from {v['old_priority']} to {v['new_priority']}: {v['reason']}.",
            linked_ref=v["order_id"], purpose="REPRIORITISED",
        )
    return rpr_id, {"order_id": v["order_id"], "old_priority": v["old_priority"], "new_priority": v["new_priority"]}


# --- ACT-23 Packing & Verification Task ---------------------------------------

def _prep_act23(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    order, err = _resolve_order_row(conn, clock, p.get("order_id"), ("PICKED",), exclude_task_type="PACK_VERIFY")
    if err:
        return err
    if order["status"] != "PICKED":
        return _invalid(f"Order {order['order_id']} is {order['status']} (must be fully PICKED before packing).")
    dup = conn.execute("SELECT task_id FROM task_task WHERE task_type='PACK_VERIFY' AND target_key=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')", (order["order_id"],)).fetchone()
    if dup:
        return _conflict(f"Order {order['order_id']} already has open packing task {dup['task_id']}.", existing_ref=dup["task_id"])

    due_at, err = _resolve_due(clock, p.get("due_at"))
    if err:
        return err
    warnings: list[str] = []
    if not p.get("order_id") or not str(p.get("order_id")).upper().startswith("SO-"):
        warnings.append(f"Auto-selected picked order {order['order_id']} from warehouse records.")
    staff, err = _resolve_staff_for_action(conn, clock, p.get("operator"), "PACKING", due_at, warnings)
    if err:
        return err

    payload = {"order_id": order["order_id"], "operator": staff["staff_id"], "due_at": due_at}
    return _ready(
        payload, {**payload, "priority": order["priority"]},
        f"Assign packing & verification for {order['order_id']} to {staff['full_name']}.",
        ["Create PACK_VERIFY task (OPEN)", "Set order status to PACKING", f"Notify {staff['full_name']}"],
        warnings,
    )


def _exec_act23(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    tsk = _create_task(
        conn, clock, corr_id, "PACK_VERIFY", f"Pack {v['order_id']}",
        v["operator"], v["due_at"], 1, v["order_id"], v["order_id"], priority=v["priority"],
    )
    conn.execute("UPDATE erp_order SET status='PACKING' WHERE order_id=?", (v["order_id"],))
    return tsk, {"order_id": v["order_id"], "owner_id": v["operator"]}


# --- ACT-24 Dispatch Dock Slot + Loading Task (Atomic Multi-System) -----------

def _prep_act24(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    order, err = _resolve_order_row(
        conn, clock, p.get("order_id"), ("PACKED",),
        exclude_task_type="LOADING", exclude_booked_slot=True,
    )
    if err:
        return err
    if order["status"] != "PACKED":
        return _invalid(f"This order is currently {order['status'].lower()} (it must be packed before booking a dispatch slot).")

    dup_slot = conn.execute("SELECT dsp_id FROM tms_dispatch_slot WHERE order_id=? AND status='BOOKED'", (order["order_id"],)).fetchone()
    if dup_slot:
        return _conflict("This order already has a booked dispatch slot.", existing_ref=dup_slot["dsp_id"])
    dup_tsk = conn.execute("SELECT task_id FROM task_task WHERE task_type='LOADING' AND target_key=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')", (order["order_id"],)).fetchone()
    if dup_tsk:
        return _conflict("This order already has an open loading task.", existing_ref=dup_tsk["task_id"])

    duration_min = int(p["duration_min"]) if p.get("duration_min") else 30
    auto_picked: list[str] = []
    if not p.get("order_id") or not str(p.get("order_id")).upper().startswith("SO-"):
        auto_picked.append("packed order")

    if p.get("carrier_id"):
        car = _resolve_carrier_row(conn, p["carrier_id"])
        if not car:
            return _invalid("Selected carrier could not be found.")
    else:
        # Auto-pick the active carrier with fewest booked slots today for balanced eligibility
        car = conn.execute(
            "SELECT c.*, COUNT(s.dsp_id) AS booked_count "
            "FROM tms_contact c "
            "LEFT JOIN tms_dispatch_slot s ON s.carrier_id=c.contact_id AND s.status='BOOKED' "
            "WHERE c.kind='CARRIER' "
            "GROUP BY c.contact_id "
            "ORDER BY booked_count ASC, c.contact_id ASC LIMIT 1"
        ).fetchone()
        if not car:
            return _invalid("No active carrier is configured in the system.")
        auto_picked.append(f"carrier ({car['name']})")

    pref_start: datetime | None = None
    if not p.get("start_at") and order["cutoff_at"]:
        cutoff_dt = parse_iso(order["cutoff_at"])
        candidate = cutoff_dt - timedelta(minutes=duration_min)
        if candidate > clock.now() + timedelta(minutes=5):
            pref_start = candidate
    dock, start_dt, end_dt, slot_auto, slot_err = _resolve_dock_and_slot(
        conn, clock, "OUTBOUND", p.get("dock_id"), p.get("start_at"), p.get("end_at"),
        duration_min, bool(p.get("duration_min")), pref_start,
    )
    if slot_err:
        return slot_err
    auto_picked.extend(slot_auto)

    start_iso = start_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    end_iso = end_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    clash = conn.execute(
        "SELECT dsp_id, order_id FROM tms_dispatch_slot WHERE dock_id=? AND status='BOOKED' AND start_at<? AND end_at>?",
        (dock["dock_id"], end_iso, start_iso),
    ).fetchone()
    if clash:
        return _conflict("That outbound dock is already booked during this time window.", existing_ref=clash["dsp_id"])

    warnings: list[str] = []
    if auto_picked:
        warnings.append(f"Auto-selected eligible {', '.join(auto_picked)}. You can edit before approving.")
    if order["cutoff_at"] and end_iso > order["cutoff_at"]:
        warnings.append(f"Dispatch slot ends ({end_iso}) after the order cutoff ({order['cutoff_at']}).")
    staff, err = _resolve_staff_for_action(conn, clock, p.get("operator"), "LOADING", start_iso, warnings)
    if err:
        return err

    cust = conn.execute("SELECT name FROM erp_customer WHERE customer_id=?", (order["customer_id"],)).fetchone()
    cust_name = cust["name"] if cust else "customer"
    dock_label = f"Outbound {dock['dock_id'].replace('DOCK-', 'Dock ')}"
    payload = {"order_id": order["order_id"], "dock_id": dock["dock_id"], "carrier_id": car["contact_id"], "start_at": start_iso, "end_at": end_iso, "operator": staff["staff_id"]}
    return _ready(
        payload, {**payload, "priority": order["priority"]},
        f"Book dispatch slot on {dock_label} ({start_iso}–{end_iso}, {car['name']}) and assign loading task for {cust_name} order to {staff['full_name']}.",
        ["Create booked dispatch slot and loading task together", f"Notify {staff['full_name']}"],
        warnings,
    )


def _exec_act24(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    from app.db import maybe_fail
    dsp_id = next_id(conn, "DSP")
    conn.execute(
        "INSERT INTO tms_dispatch_slot VALUES (?,?,?,?,?,?,'BOOKED',?)",
        (dsp_id, v["order_id"], v["dock_id"], v["carrier_id"], v["start_at"], v["end_at"], clock.now_iso()),
    )
    maybe_fail("ACT-24:after_slot")
    tsk_id = _create_task(
        conn, clock, corr_id, "LOADING", f"Load {v['order_id']} at {v['dock_id']}",
        v["operator"], v["end_at"], 1, v["order_id"], v["order_id"], priority=v["priority"],
    )
    return tsk_id, {"dsp_id": dsp_id, "task_id": tsk_id, "order_id": v["order_id"]}


# --- ACT-25 Shipment Handover (Deducts Actual Picked Stock Atomically) -------

def _prep_act25(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    order, err = _resolve_order_row(conn, clock, p.get("order_id"), ("LOADED", "PACKED"), exclude_handover=True)
    if err:
        return err
    if order["status"] not in ("PACKED", "LOADED"):
        return _invalid(f"Order {order['order_id']} is {order['status']} (must be PACKED or LOADED).")

    dup_hov = conn.execute("SELECT hov_id FROM tms_handover WHERE order_id=?", (order["order_id"],)).fetchone()
    if dup_hov:
        return _conflict(f"Order {order['order_id']} already has handover {dup_hov['hov_id']}.", existing_ref=dup_hov["hov_id"])

    warnings: list[str] = []
    if not p.get("order_id") or not str(p.get("order_id")).upper().startswith("SO-"):
        warnings.append(f"Auto-selected order {order['order_id']} ready for handover.")

    slot = conn.execute("SELECT * FROM tms_dispatch_slot WHERE order_id=? AND status IN ('BOOKED','COMPLETED')", (order["order_id"],)).fetchone()
    if p.get("carrier_id"):
        car = _resolve_carrier_row(conn, p["carrier_id"])
        if not car:
            return _invalid(f"Carrier {p['carrier_id']} not found.")
    elif slot:
        car = conn.execute("SELECT * FROM tms_contact WHERE contact_id=? AND kind='CARRIER'", (slot["carrier_id"],)).fetchone()
        warnings.append(f"Auto-selected booked slot carrier ({car['name']}).")
    else:
        car = conn.execute("SELECT * FROM tms_contact WHERE kind='CARRIER' ORDER BY contact_id LIMIT 1").fetchone()
        if not car:
            return _invalid("No active carrier is configured in the system.")
        warnings.append(f"Auto-selected carrier ({car['name']}).")

    if slot and slot["carrier_id"] != car["contact_id"]:
        return _invalid(f"Carrier {car['contact_id']} does not match booked slot carrier {slot['carrier_id']}.")

    ref_no = (p.get("reference_no") or "").strip()
    if not ref_no:
        ymd = clock.business_date()[2:].replace("-", "")
        ord_num = order["order_id"].split("-")[-1]
        base_ref = f"HOV-REF-{ymd}-{ord_num}"
        ref_no = base_ref
        suffix = 1
        while conn.execute("SELECT 1 FROM tms_handover WHERE reference_no=?", (ref_no,)).fetchone():
            suffix += 1
            ref_no = f"{base_ref}-{suffix}"
        warnings.append(f"Auto-generated provisional handover reference ({ref_no}). Edit Proposal if you have a carrier waybill number.")
    else:
        dup_ref = conn.execute("SELECT hov_id FROM tms_handover WHERE reference_no=?", (ref_no,)).fetchone()
        if dup_ref:
            return _conflict(f"Handover reference '{ref_no}' already used by {dup_ref['hov_id']}.", existing_ref=dup_ref["hov_id"])

    # Verify ACTIVE pick commitments cover every order line & physical bins remain valid/available
    lines = conn.execute("SELECT line_no, sku_id, qty FROM erp_order_line WHERE order_id=?", (order["order_id"],)).fetchall()
    commits = conn.execute("SELECT * FROM wms_pick_commitment WHERE order_id=? AND status='ACTIVE' ORDER BY commitment_id", (order["order_id"],)).fetchall()
    by_line: dict[int, int] = {}
    for c in commits:
        by_line[int(c["line_no"])] = by_line.get(int(c["line_no"]), 0) + int(c["qty"])
        sd = conn.execute("SELECT qty, stock_status FROM v_stock_detail WHERE bin_id=? AND batch_id=?", (c["source_bin_id"], c["batch_id"])).fetchone()
        if not sd or sd["stock_status"] != "AVAILABLE" or int(sd["qty"]) < int(c["qty"]):
            return _invalid(f"Committed batch {c['batch_id']} in {c['source_bin_id']} is no longer AVAILABLE in quantity {c['qty']}.")
    for l in lines:
        if by_line.get(int(l["line_no"]), 0) != int(l["qty"]):
            return _invalid(f"Order {order['order_id']} line {l['line_no']} is not 100% picked ({by_line.get(int(l['line_no']), 0)}/{l['qty']}); no partial shipment.")

    payload = {"order_id": order["order_id"], "carrier_id": car["contact_id"], "reference_no": ref_no}
    return _ready(
        payload, {**payload, "commits": [dict(c) for c in commits]},
        f"Record shipment handover for {order['order_id']} with {car['name']} (ref {ref_no}), deducting {sum(c['qty'] for c in commits)} picked units.",
        ["Create tms_handover", "Mark order DISPATCHED", "Deduct committed stock + write DISPATCH ledger rows (no notification)"],
        warnings,
    )


def _exec_act25(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    hov_id = next_id(conn, "HOV")
    now_iso = clock.now_iso()
    conn.execute("INSERT INTO tms_handover VALUES (?,?,?,?,?,?)", (hov_id, v["order_id"], v["carrier_id"], v["reference_no"], now_iso, now_iso))
    conn.execute("UPDATE erp_order SET status='DISPATCHED', dispatched_at=? WHERE order_id=?", (now_iso, v["order_id"]))
    conn.execute("UPDATE tms_dispatch_slot SET status='COMPLETED' WHERE order_id=? AND status='BOOKED'", (v["order_id"],))
    movs = []
    for c in v["commits"]:
        conn.execute("UPDATE wms_pick_commitment SET status='DISPATCHED', dispatched_at=? WHERE commitment_id=?", (now_iso, c["commitment_id"]))
        movs.append(apply_stock_move(conn, clock, corr_id, "DISPATCH", c["sku_id"], c["batch_id"], c["source_bin_id"], "EXT", int(c["qty"]), v["order_id"]))
    return hov_id, {"order_id": v["order_id"], "movements": movs}


# --- ACT-26 Return Inspection & Restocking Task -----------------------------

def _prep_act26(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    raw_ret = (p.get("return_id") or "").strip()
    warnings: list[str] = []
    if raw_ret.upper().startswith("RTN-"):
        rtn = conn.execute("SELECT * FROM wms_return WHERE UPPER(rtn_id)=UPPER(?)", (raw_ret,)).fetchone()
        if not rtn:
            return _invalid(f"Return {raw_ret} not found.")
    else:
        open_ret_tasks = {
            r["target_key"]
            for r in conn.execute("SELECT target_key FROM task_task WHERE task_type='RETURN_INSPECTION' AND status IN ('OPEN','IN_PROGRESS','BLOCKED')")
        }
        rows = conn.execute(
            "SELECT r.*, k.name AS sku_name FROM wms_return r JOIN wms_sku k ON k.sku_id=r.sku_id "
            "WHERE r.status='RECEIVED' ORDER BY r.returned_at ASC, r.rtn_id ASC"
        ).fetchall()
        avail = [r for r in rows if r["rtn_id"] not in open_ret_tasks]
        raw_sku = (p.get("sku_id") or "").strip()
        sku_q = _resolve_sku(conn, (None if _is_generic_hint(raw_sku) else raw_sku) or (raw_ret if raw_ret and not _is_generic_hint(raw_ret) else None))
        if raw_sku and not _is_generic_hint(raw_sku) and not sku_q:
            return _invalid(f"Product '{raw_sku}' not found.")
        if sku_q:
            avail = [r for r in avail if r["sku_id"] == sku_q["sku_id"]]
        elif raw_ret and not _is_generic_hint(raw_ret):
            avail = [r for r in avail if raw_ret.lower() in r["sku_name"].lower() or raw_ret.upper() == r["order_id"].upper()]
        if not avail:
            return _invalid("No open received returns found awaiting inspection.")
        if len(avail) == 1 or sku_q or _is_generic_hint(raw_ret) or _is_generic_hint(raw_sku):
            rtn = avail[0]
            warnings.append(f"Auto-selected return for {rtn['sku_name']} ({rtn['qty']} units, {rtn['reason']}).")
        else:
            desc = "; ".join(f"{r['sku_name']} ({r['qty']}u, {r['reason']})" for r in avail[:4])
            return _needs(["return_id"], f"Multiple returns await inspection: {desc}. Specify which product to inspect.", candidates=[dict(r) for r in avail[:4]])

    if rtn["status"] != "RECEIVED":
        return _invalid(f"Return {rtn['rtn_id']} is already {rtn['status']}.")
    qty = int(p.get("qty") or rtn["qty"])
    if qty <= 0 or qty > int(rtn["qty"]):
        return _invalid(f"Inspection quantity ({qty}) must be between 1 and {rtn['qty']}.")
    dup = conn.execute("SELECT task_id FROM task_task WHERE task_type='RETURN_INSPECTION' AND target_key=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')", (rtn["rtn_id"],)).fetchone()
    if dup:
        return _conflict(f"Return {rtn['rtn_id']} already has open inspection task {dup['task_id']}.", existing_ref=dup["task_id"])

    due_at, err = _resolve_due(clock, p.get("due_at"))
    if err:
        return err
    staff, err = _resolve_staff_for_action(conn, clock, p.get("operator"), "RETURNS", due_at, warnings)
    if err:
        return err

    payload = {"return_id": rtn["rtn_id"], "sku_id": rtn["sku_id"], "qty": qty, "operator": staff["staff_id"], "due_at": due_at}
    return _ready(
        payload, payload,
        f"Assign return inspection for {rtn['rtn_id']} ({qty} x {rtn['sku_id']}, reason {rtn['reason']}) to {staff['full_name']}.",
        ["Create RETURN_INSPECTION task (OPEN)", f"Notify {staff['full_name']}"],
        warnings,
    )


def _exec_act26(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    tsk = _create_task(
        conn, clock, corr_id, "RETURN_INSPECTION", f"Inspect return {v['return_id']}",
        v["operator"], v["due_at"], v["qty"], v["return_id"], v["return_id"],
    )
    return tsk, {"return_id": v["return_id"], "owner_id": v["operator"]}


# --- ACT-27 Shift Coverage or Task Reassignment -------------------------------

def _prep_act27(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    raw_mode = str(p.get("mode") or "").strip().upper()
    if not raw_mode:
        if p.get("task_ids") or p.get("task_id") or p.get("new_owner") or p.get("owner") or p.get("from_owner"):
            raw_mode = "REASSIGN"
        elif p.get("shift_code") or p.get("skill") or p.get("headcount"):
            raw_mode = "COVERAGE"
        else:
            ins9 = ins_09_staffing_workload(conn, clock)
            flagged = [x for x in ins9.get("items", []) if x["status"] in ("UNDERSTAFFED", "OVERLOADED")]
            raw_mode = "COVERAGE" if flagged else "REASSIGN"
    mode = raw_mode
    if mode not in ("COVERAGE", "REASSIGN"):
        return _needs(["mode"], "Specify mode: COVERAGE (request extra shift headcount) or REASSIGN (move open tasks to another eligible staff member).")

    if mode == "COVERAGE":
        warnings: list[str] = []
        if p.get("work_date"):
            try:
                work_date = resolve_date_input(p["work_date"], clock)
            except ValueError as exc:
                return _invalid(str(exc))
        else:
            work_date = clock.business_date()
        sc = str(p["shift_code"]).upper() if p.get("shift_code") else None
        sk = str(p["skill"]).upper() if p.get("skill") else None
        hc = int(p["headcount"]) if p.get("headcount") not in (None, "") else None
        reason = (p.get("reason") or "").strip()

        if not sc or not sk or hc is None:
            ins9 = ins_09_staffing_workload(conn, clock, work_date=work_date, shift_filter=sc)
            cands = [
                it for it in ins9.get("items", [])
                if (not sc or it["shift_code"] == sc)
                and (not sk or it["skill"] == sk)
                and it["status"] in ("UNDERSTAFFED", "OVERLOADED", "WARNING")
            ]
            # Exclude shift/skill that already has a PENDING coverage request
            pend_cov = {
                (r["shift_code"], r["skill"])
                for r in conn.execute("SELECT shift_code, skill FROM hr_coverage_request WHERE work_date=? AND status='PENDING'", (work_date,))
            }
            cands = [c for c in cands if (c["shift_code"], c["skill"]) not in pend_cov]
            cands.sort(key=lambda c: (0 if c["status"] == "UNDERSTAFFED" else (1 if c["status"] == "OVERLOADED" else 2), -(c["min_headcount"] - c["available_headcount"])))
            if not sc or not sk:
                if not cands:
                    return _invalid(f"No understaffed or overloaded shift/skill found on {work_date} needing coverage.")
                chosen = cands[0]
                if not sc:
                    sc = chosen["shift_code"]
                    warnings.append(f"Auto-selected {sc} shift.")
                if not sk:
                    sk = chosen["skill"]
                    warnings.append(f"Auto-selected {sk} skill ({chosen['status']}).")
            else:
                chosen = cands[0] if cands else None
            if hc is None:
                deficit = max(1, (chosen["min_headcount"] - chosen["available_headcount"]) if chosen else 1)
                hc = deficit
                warnings.append(f"Auto-selected +{hc} staff needed.")
        if not reason:
            reason = "Understaffed / workload coverage"
            warnings.append("Auto-filled coverage reason. You can Edit Proposal to customize it.")

        if not conn.execute("SELECT 1 FROM hr_shift WHERE shift_code=?", (sc,)).fetchone():
            return _invalid(f"Shift {sc} not found.")
        if not conn.execute("SELECT 1 FROM hr_skill WHERE skill=?", (sk,)).fetchone():
            return _invalid(f"Skill {sk} not found.")
        if hc <= 0:
            return _invalid("Headcount must be positive.")
        dup = conn.execute("SELECT cov_id FROM hr_coverage_request WHERE work_date=? AND shift_code=? AND skill=? AND status='PENDING'", (work_date, sc, sk)).fetchone()
        if dup:
            return _conflict(f"Pending coverage request {dup['cov_id']} already exists for {work_date} {sc} {sk}.", existing_ref=dup["cov_id"])
        sup = _supervisor_id(conn, clock)
        payload = {"mode": "COVERAGE", "work_date": work_date, "shift_code": sc, "skill": sk, "headcount": hc, "reason": reason}
        return _ready(
            payload, {**payload, "supervisor_id": sup},
            f"Request +{hc} {sk} coverage for {sc} shift on {work_date} ({reason}).",
            ["Create PENDING hr_coverage_request", f"Notify supervisor {sup}"],
            warnings,
        )

    # mode == "REASSIGN"
    warnings = []
    raw_tids = p.get("task_ids") or ([p["task_id"]] if p.get("task_id") else [])
    if not raw_tids:
        from_q = (p.get("from_owner") or "").strip()
        sql = (
            "SELECT t.*, s.full_name AS owner_name FROM task_task t JOIN hr_staff s ON s.staff_id=t.owner_id "
            "WHERE t.status IN ('OPEN','IN_PROGRESS','BLOCKED') ORDER BY t.due_at ASC, t.task_id ASC"
        )
        open_tasks = conn.execute(sql).fetchall()
        if from_q:
            open_tasks = [t for t in open_tasks if from_q.lower() in t["owner_name"].lower() or from_q.upper() == t["owner_id"].upper()]
        overdue_tasks = [t for t in open_tasks if t["due_at"] < clock.now_iso()]
        pool = overdue_tasks or open_tasks
        if not pool:
            return _invalid("No open tasks found to reassign.")
        if len(pool) == 1 or from_q:
            raw_tids = [pool[0]["task_id"]]
            warnings.append(f"Auto-selected task '{pool[0]['title']}' (currently assigned to {pool[0]['owner_name']}).")
        else:
            desc = "; ".join(f"{t['title']} ({t['owner_name']}, due {t['due_at']})" for t in pool[:4])
            return _needs(["task_ids"], f"Multiple open tasks can be reassigned: {desc}. Specify which task or current assignee.", candidates=[{"task_id": t["task_id"], "title": t["title"], "owner": t["owner_name"]} for t in pool[:4]])

    # Resolve any descriptive entries in task_ids
    task_ids: list[str] = []
    for tid in raw_tids:
        if str(tid).upper().startswith("TSK-"):
            task_ids.append(str(tid).upper())
        else:
            resolved_ref, r_err = _resolve_entity_ref(conn, clock, str(tid), "UPDATE", prefix_filter="TSK")
            if r_err:
                return r_err
            task_ids.append(resolved_ref)

    tasks = []
    for tid in task_ids:
        t = conn.execute("SELECT t.*, r.skill FROM task_task t JOIN task_type_ref r ON r.task_type=t.task_type WHERE t.task_id=?", (tid,)).fetchone()
        if not t:
            return _invalid(f"Task {tid} not found.")
        if t["status"] not in ("OPEN", "IN_PROGRESS", "BLOCKED"):
            return _invalid(f"Task {tid} is {t['status']}; only open tasks can be reassigned.")
        tasks.append(dict(t))

    new_owner_q = _clean_staff_query(p.get("new_owner") or p.get("owner"))
    cur_owners = {t["owner_id"] for t in tasks}
    chosen_staff = None
    if new_owner_q:
        for t in tasks:
            at_iso = _task_check_dt(clock, t["due_at"]).strftime("%Y-%m-%dT%H:%M:%SZ")
            st, err = _resolve_staff_for_action(
                conn, clock, new_owner_q, t["skill"], at_iso, warnings,
                exclude_staff_ids=cur_owners,
            )
            if err:
                return err
            chosen_staff = st
    else:
        # Auto-pick least-loaded eligible staff excluding current owner(s)
        first_t = tasks[0]
        check_dt = _task_check_dt(clock, first_t["due_at"])
        res = resolve_staff_candidates(conn, clock, required_skill=first_t["skill"], at_utc=check_dt)
        alts = [c for c in res.get("candidates", []) if c["staff_id"] not in cur_owners]
        if not alts:
            other_shift = _other_shift_staff(conn, clock, first_t["skill"], exclude_staff_ids=cur_owners)
            sh_info = shift_for_instant(check_dt)
            sh_lbl = f"{sh_info[1]} ({sh_info[0]})" if sh_info else "that shift"
            msg = f"No other eligible {first_t['skill']} staff member is on shift for {sh_lbl} to take over this task."
            if other_shift:
                details = ", ".join(
                    f"{s['full_name']} ({s['default_shift']} shift only: today {s['today_status']}, tomorrow {s['tomorrow_status']})"
                    for s in other_shift
                )
                msg += f" Qualified {first_t['skill']} staff on OTHER shifts (cannot be assigned to {sh_lbl}; consider requesting coverage or keeping current owner): {details}."
            return _invalid(msg, alternatives=[], other_shift_staff=other_shift)
        # Ensure chosen person holds skill for all tasks in batch
        req_skills = {t["skill"] for t in tasks}
        chosen_staff = next((a for a in alts if req_skills.issubset(set(a["skills"]))), alts[0])
        if chosen_staff["overloaded"]:
            warnings.append(f"{chosen_staff['full_name']} is already overloaded ({chosen_staff['committed_hours']:.1f}h / {chosen_staff['capacity_hours']:.1f}h).")
        warnings.append(f"Auto-selected least-loaded eligible staff member ({chosen_staff['full_name']}).")

    payload = {"mode": "REASSIGN", "task_ids": task_ids, "new_owner": chosen_staff["staff_id"], "reason": p.get("reason") or "Workload reassignment"}
    return _ready(
        payload, {**payload, "tasks": tasks, "staff_name": chosen_staff["full_name"]},
        f"Reassign {len(tasks)} task(s) ({', '.join(task_ids)}) to {chosen_staff['full_name']} ({chosen_staff['staff_id']}).",
        ["Update task owner_id + task_history", f"Send single notice to {chosen_staff['full_name']}"],
        warnings,
    )


def _exec_act27(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    if v["mode"] == "COVERAGE":
        cov_id = next_id(conn, "COV")
        conn.execute(
            "INSERT INTO hr_coverage_request VALUES (?,?,?,?,?,?,'PENDING',?,NULL)",
            (cov_id, v["work_date"], v["shift_code"], v["skill"], v["headcount"], v["reason"], clock.now_iso()),
        )
        _notify(
            conn, clock, corr_id, "ASSIGNEE_NOTICE", v["supervisor_id"],
            f"Shift coverage request {cov_id}",
            f"Need +{v['headcount']} {v['skill']} on {v['shift_code']} ({v['work_date']}): {v['reason']}.",
            linked_ref=cov_id, purpose="COVERAGE",
        )
        return cov_id, {"mode": "COVERAGE", "shift_code": v["shift_code"], "skill": v["skill"]}

    for t in v["tasks"]:
        conn.execute("UPDATE task_task SET owner_id=? WHERE task_id=?", (v["new_owner"], t["task_id"]))
        _add_history(conn, clock, corr_id, t["task_id"], v["reason"], old_owner=t["owner_id"], new_owner=v["new_owner"])
    _notify(
        conn, clock, corr_id, "ASSIGNEE_NOTICE", v["new_owner"],
        f"Reassigned {len(v['tasks'])} task(s)",
        f"Tasks {', '.join(v['task_ids'])} reassigned to you: {v['reason']}.",
        linked_ref=v["task_ids"][0], purpose="REASSIGNED",
    )
    return v["task_ids"][0], {"mode": "REASSIGN", "task_ids": v["task_ids"], "new_owner": v["new_owner"]}


# --- ACT-28 Maintenance or Safety Ticket --------------------------------------

def _prep_act28(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    raw_tid = (p.get("target_id") or p.get("target") or "").strip()
    raw_tkind = (p.get("target_kind") or "").strip().upper()
    raw_ttype = (p.get("ticket_type") or "").strip().upper()
    raw_sev = (p.get("severity") or "").strip().upper()
    desc = (p.get("description") or "").strip()
    warnings: list[str] = []

    if not raw_tid:
        return _needs(["target_id"], "Specify which zone or equipment in the main warehouse needs a ticket.")

    tkind = raw_tkind
    tid = raw_tid
    if not tkind or tkind == "ZONE":
        zc = resolve_zone_code(conn, tid)
        if zc:
            tkind, tid = "ZONE", zc
    if (not tkind or tkind == "EQUIPMENT") and tkind != "ZONE":
        eq = conn.execute("SELECT equipment_id FROM wms_equipment WHERE UPPER(equipment_id)=UPPER(?) AND active=1", (tid,)).fetchone()
        if not eq:
            eqs = conn.execute("SELECT equipment_id, name, equipment_type FROM wms_equipment WHERE active=1").fetchall()
            low = tid.lower()
            matches = [e for e in eqs if low in e["name"].lower() or low in e["equipment_type"].lower()]
            if not matches:
                toks = [tok for tok in low.split() if tok]
                matches = [e for e in eqs if all(tok in e["name"].lower() or tok in e["equipment_type"].lower() for tok in toks)]
            if len(matches) == 1:
                eq = matches[0]
        if eq:
            tkind, tid = "EQUIPMENT", eq["equipment_id"]

    if not tkind:
        return _invalid(f"Target '{raw_tid}' was not found as an active WH-01 zone or equipment.")

    if not raw_ttype:
        blob = f"{desc} {raw_tid}".lower()
        if tkind == "EQUIPMENT" or any(k in blob for k in ("repair", "broken", "maint", "fault", "battery", "charger", "wheel", "scanner", "forklift")):
            ttype = "MAINTENANCE"
        else:
            ttype = "SAFETY"
        warnings.append(f"Auto-selected ticket type ({ttype}).")
    else:
        ttype = raw_ttype

    if not raw_sev:
        low_d = desc.lower()
        if any(k in low_d for k in ("critical", "fire", "electric", "injury", "toxic", "emergency")):
            sev = "CRITICAL"
        elif any(k in low_d for k in ("spill", "leak", "urgent", "blocked", "hazard", "unsafe", "broken")):
            sev = "HIGH"
        else:
            sev = "MEDIUM"
        warnings.append(f"Auto-selected severity ({sev}).")
    else:
        sev = raw_sev

    if not desc:
        desc = f"{ttype.title()} issue reported on {tid}"
        warnings.append("Auto-filled ticket description. You can Edit Proposal to customize it.")

    if ttype not in ("MAINTENANCE", "SAFETY") or tkind not in ("EQUIPMENT", "ZONE") or sev not in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
        return _invalid("Invalid ticket_type, target_kind, or severity.")

    if tkind == "EQUIPMENT":
        if not conn.execute("SELECT 1 FROM wms_equipment WHERE equipment_id=? AND active=1", (tid,)).fetchone():
            return _invalid(f"Equipment {tid} not found in WH-01.")
    else:
        if not conn.execute("SELECT 1 FROM wms_zone WHERE zone_code=? AND wh_id='WH-01'", (tid,)).fetchone():
            return _invalid(f"Zone {tid} not found in WH-01.")

    dup = conn.execute("SELECT tkt_id FROM task_ticket WHERE ticket_type=? AND target_id=? AND status IN ('OPEN','IN_PROGRESS','ESCALATED')", (ttype, tid)).fetchone()
    if dup:
        return _conflict(f"Open {ttype} ticket {dup['tkt_id']} already exists for {tid}.", existing_ref=dup["tkt_id"])

    if p.get("owner"):
        st, err = _resolve_staff_for_action(conn, clock, p["owner"], "SUPERVISION", clock.now_iso(), warnings)
        if err:
            return err
        owner_id, owner_name = st["staff_id"], st["full_name"]
    else:
        owner_id = _supervisor_id(conn, clock)
        owner_name = conn.execute("SELECT full_name FROM hr_staff WHERE staff_id=?", (owner_id,)).fetchone()["full_name"]

    payload = {"ticket_type": ttype, "target_kind": tkind, "target_id": tid, "severity": sev, "description": desc, "owner": owner_id}
    return _ready(
        payload, {**payload, "owner_name": owner_name},
        f"Raise {sev} {ttype} ticket on {tkind} {tid} assigned to {owner_name}: {desc}",
        ["Create task_ticket (OPEN)", f"Notify {owner_name}"],
        warnings,
    )


def _exec_act28(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    tkt_id = next_id(conn, "TKT")
    conn.execute(
        "INSERT INTO task_ticket VALUES (?,?,?,?,?,'OPEN',?,?,?,NULL)",
        (tkt_id, v["ticket_type"], v["target_kind"], v["target_id"], v["severity"], v["owner"], v["description"], clock.now_iso()),
    )
    _notify(
        conn, clock, corr_id, "ASSIGNEE_NOTICE", v["owner"],
        f"{v['severity']} {v['ticket_type']} ticket {tkt_id}",
        f"{v['ticket_type']} on {v['target_kind']} {v['target_id']}: {v['description']}",
        linked_ref=tkt_id, purpose="TICKET",
    )
    return tkt_id, {"ticket_type": v["ticket_type"], "severity": v["severity"]}


# --- ACT-29 Update, Escalate, or Close (Option B Floor Confirmation) ----------

def _resolve_entity_ref(
    conn: sqlite3.Connection,
    clock: Clock,
    raw_ref: str | None,
    operation: str,
    prefix_filter: str | None = None,
) -> tuple[str | None, dict | None]:
    """Resolve an open TSK/TKT/ADJ/QDR/TRF/COV entity_ref by ID or human description."""
    q = (raw_ref or "").strip()
    if q and q.split("-")[0].upper() in ("TSK", "TKT", "ADJ", "QDR", "TRF", "COV") and len(q.split("-")) >= 2 and q.split("-")[1].isdigit():
        return q.upper(), None

    cands: list[dict[str, str]] = []
    # Tickets (OPEN, IN_PROGRESS, ESCALATED)
    if not prefix_filter or prefix_filter == "TKT":
        for r in conn.execute(
            "SELECT t.tkt_id, t.ticket_type, t.target_kind, t.target_id, t.severity, t.description, t.status, "
            "COALESCE(z.name, e.name, t.target_id) AS target_name "
            "FROM task_ticket t "
            "LEFT JOIN wms_zone z ON t.target_kind='ZONE' AND z.zone_code=t.target_id "
            "LEFT JOIN wms_equipment e ON t.target_kind='EQUIPMENT' AND e.equipment_id=t.target_id "
            "WHERE t.status IN ('OPEN','IN_PROGRESS','ESCALATED') "
            "ORDER BY CASE t.severity WHEN 'CRITICAL' THEN 0 WHEN 'HIGH' THEN 1 WHEN 'MEDIUM' THEN 2 ELSE 3 END, t.tkt_id"
        ):
            blob = f"{r['tkt_id']} {r['ticket_type']} {r['severity']} {r['target_id']} {r['target_name']} {r['description']} ticket"
            cands.append({"ref": r["tkt_id"], "label": f"{r['severity']} {r['ticket_type']} ticket on {r['target_name']}: {r['description']}", "blob": blob.lower(), "prio": 0})

    # Tasks (OPEN, IN_PROGRESS, BLOCKED)
    if not prefix_filter or prefix_filter == "TSK":
        for r in conn.execute(
            "SELECT t.task_id, t.task_type, t.title, t.status, t.priority, t.linked_ref, t.due_at, "
            "s.full_name AS owner_name, k.name AS sku_name, c.name AS cust_name, sup.name AS sup_name "
            "FROM task_task t "
            "LEFT JOIN hr_staff s ON s.staff_id=t.owner_id "
            "LEFT JOIN wms_sku k ON k.sku_id=t.linked_ref "
            "LEFT JOIN erp_order o ON o.order_id=t.linked_ref "
            "LEFT JOIN erp_customer c ON c.customer_id=o.customer_id "
            "LEFT JOIN tms_delivery d ON d.delivery_id=t.linked_ref "
            "LEFT JOIN tms_contact sup ON sup.contact_id=d.supplier_id "
            "WHERE t.status IN ('OPEN','IN_PROGRESS','BLOCKED') "
            "ORDER BY t.due_at ASC, t.task_id ASC"
        ):
            extra_lbl = r["sku_name"] or r["cust_name"] or r["sup_name"] or ""
            blob = f"{r['task_id']} {r['task_type']} {r['title']} {r['linked_ref'] or ''} {r['owner_name'] or ''} {extra_lbl} task"
            cands.append({"ref": r["task_id"], "label": f"{r['title']} ({r['owner_name']}, {r['status']})", "blob": blob.lower(), "prio": 1})

    # Pending Requests (CLOSE only)
    if operation in ("", "CLOSE") and not prefix_filter:
        for r in conn.execute(
            "SELECT q.qdr_id, q.request_type, q.bin_id, q.qty, q.reason, k.name AS sku_name "
            "FROM wms_disposal_request q JOIN wms_sku k ON k.sku_id=q.sku_id WHERE q.status='PENDING' ORDER BY q.qdr_id"
        ):
            blob = f"{r['qdr_id']} {r['request_type']} {r['sku_name']} {r['bin_id']} {r['reason']} quarantine disposal request"
            cands.append({"ref": r["qdr_id"], "label": f"{r['request_type']} {r['qty']} x {r['sku_name']} ({r['reason']})", "blob": blob.lower(), "prio": 2})

        for r in conn.execute(
            "SELECT t.trf_id, t.transfer_type, t.from_loc, t.to_loc, t.qty, k.name AS sku_name "
            "FROM wms_transfer_request t JOIN wms_sku k ON k.sku_id=t.sku_id WHERE t.status='PENDING' ORDER BY t.trf_id"
        ):
            blob = f"{r['trf_id']} {r['transfer_type']} {r['sku_name']} {r['from_loc']} {r['to_loc']} transfer request"
            cands.append({"ref": r["trf_id"], "label": f"Transfer {r['qty']} x {r['sku_name']} ({r['from_loc']} -> {r['to_loc']})", "blob": blob.lower(), "prio": 2})

        for r in conn.execute(
            "SELECT a.adj_id, a.bin_id, a.qty_change, a.reason, k.name AS sku_name "
            "FROM wms_adjustment_request a JOIN wms_sku k ON k.sku_id=a.sku_id WHERE a.status='PENDING' ORDER BY a.adj_id"
        ):
            blob = f"{r['adj_id']} {r['sku_name']} {r['bin_id']} {r['reason']} adjustment request"
            cands.append({"ref": r["adj_id"], "label": f"Adjustment {r['qty_change']:+d} x {r['sku_name']} in {r['bin_id']}", "blob": blob.lower(), "prio": 2})

        for r in conn.execute("SELECT cov_id, shift_code, skill, headcount, reason FROM hr_coverage_request WHERE status='PENDING' ORDER BY cov_id"):
            blob = f"{r['cov_id']} {r['shift_code']} {r['skill']} {r['reason']} coverage request"
            cands.append({"ref": r["cov_id"], "label": f"Coverage +{r['headcount']} {r['skill']} ({r['shift_code']})", "blob": blob.lower(), "prio": 2})

    if not cands:
        return None, _invalid("No open tasks, tickets, or pending requests were found.")

    if q and not _is_generic_hint(q):
        toks = [t for t in q.lower().replace(",", " ").split() if t not in ("the", "a", "an", "for", "on", "of", "open", "pending")]
        matches = [c for c in cands if all(t in c["blob"] for t in toks)] if toks else cands
        if not matches:
            return None, _invalid(f"No open task, ticket, or request found matching '{raw_ref}'.")
        if len(matches) == 1:
            return matches[0]["ref"], None
        # If ticket/task matches cleanly at top priority (e.g. "safety ticket"), return #1 if distinct or ask
        if len({m["ref"][:3] for m in matches}) == 1 and matches[0]["ref"].startswith("TKT-"):
            return matches[0]["ref"], None
        desc = "; ".join(m["label"] for m in matches[:4])
        return None, _needs(["entity_ref"], f"Multiple open items match '{raw_ref}': {desc}. Tell me which one you mean.", candidates=[{"ref": m["ref"], "label": m["label"]} for m in matches[:4]])

    if q and _is_generic_hint(q):
        return cands[0]["ref"], None
    if len(cands) == 1:
        return cands[0]["ref"], None
    desc = "; ".join(c["label"] for c in cands[:4])
    return None, _needs(["entity_ref"], f"Multiple open tasks/tickets/requests exist: {desc}. Specify which one to update, escalate, or close.", candidates=[{"ref": c["ref"], "label": c["label"]} for c in cands[:4]])


def _prep_act29(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    op = str(p.get("operation") or "").strip().upper()
    if not op:
        if p.get("new_status") or p.get("new_owner"):
            op = "UPDATE"
        elif any(p.get(k) is not None for k in ("received_lines", "counted_bins", "result", "picked_lines", "outcome")):
            op = "CLOSE"
    if op not in ("UPDATE", "ESCALATE", "CLOSE"):
        return _needs(["entity_ref", "operation"], "Specify entity_ref (TSK-/TKT-/ADJ-/QDR-/TRF-/COV-) and operation (UPDATE, ESCALATE, or CLOSE).")

    ref, ref_err = _resolve_entity_ref(conn, clock, p.get("entity_ref"), op)
    if ref_err:
        return ref_err

    warnings: list[str] = []
    if not p.get("entity_ref") or ref != str(p.get("entity_ref")).strip().upper():
        warnings.append(f"Auto-selected record {ref} from warehouse records.")

    prefix = ref.split("-")[0]
    now_iso = clock.now_iso()
    note = (p.get("note") or "").strip() or None
    if op == "CLOSE" and not note:
        note = _auto_note(None, "Closed per manager confirmation", warnings, "closing note")

    # --- Task Desk Tasks (TSK-) ---
    if prefix == "TSK":
        t = conn.execute("SELECT t.*, r.skill FROM task_task t JOIN task_type_ref r ON r.task_type=t.task_type WHERE t.task_id=?", (ref,)).fetchone()
        if not t:
            return _invalid(f"Task {ref} not found.")
        if t["status"] in ("DONE", "CANCELLED"):
            return _conflict(f"Task {ref} is already {t['status']}.", existing_ref=ref)

        if op == "UPDATE":
            new_owner = t["owner_id"]
            raw_new_owner = p.get("new_owner")
            if raw_new_owner:
                cleaned_owner = _clean_staff_query(raw_new_owner)
                if cleaned_owner is None:
                    return _invalid(
                        "To find and assign an eligible replacement staff member, use ACT-27 (mode='REASSIGN') with new_owner omitted."
                    )
                at_iso = _task_check_dt(clock, t["due_at"]).strftime("%Y-%m-%dT%H:%M:%SZ")
                st, err = _resolve_staff_for_action(
                    conn, clock, cleaned_owner, t["skill"], at_iso, warnings,
                    exclude_staff_ids={t["owner_id"]},
                )
                if err:
                    return err
                new_owner = st["staff_id"]
            new_status = str(p.get("new_status") or t["status"]).upper()
            if new_status not in ("OPEN", "IN_PROGRESS", "BLOCKED"):
                return _invalid("For UPDATE, status must be OPEN, IN_PROGRESS, or BLOCKED (use CLOSE to finish).")
            if not raw_new_owner and (not p.get("new_status") or new_status == t["status"]) and not note:
                return _invalid(
                    "No update specified. Provide a note or new_status, or use ACT-27 (mode='REASSIGN') to reassign this task to an eligible staff member."
                )
            payload = {"entity_ref": ref, "operation": "UPDATE", "note": note or "Status/owner update", "new_status": new_status, "new_owner": new_owner}
            return _ready(payload, {**payload, "kind": "TSK", "old_status": t["status"], "old_owner": t["owner_id"]}, f"Update {ref}: status {t['status']}->{new_status}, owner {new_owner}.", ["Update task & append task_history"], warnings)

        if op == "ESCALATE":
            sup = _supervisor_id(conn, clock)
            payload = {"entity_ref": ref, "operation": "ESCALATE", "note": note or "Escalated by manager"}
            return _ready(payload, {**payload, "kind": "TSK", "old_owner": t["owner_id"], "old_status": t["status"], "supervisor_id": sup}, f"Escalate {ref} to URGENT and notify supervisor ({sup}) and owner ({t['owner_id']}).", ["Set task priority=URGENT, owner=supervisor", "Notify supervisor and original owner"], warnings)

        # CLOSE completion paths by task_type
        ttype = t["task_type"]
        extra: dict[str, Any] = {}
        effects = [f"Close {ref} -> DONE + task_history (no notification)"]
        resolved_p = {**p, "entity_ref": ref, "operation": "CLOSE", "note": note}

        if ttype == "UNLOADING_RECEIPT":
            dlv_lines = conn.execute("SELECT * FROM tms_delivery_line WHERE delivery_id=? ORDER BY line_no", (t["linked_ref"],)).fetchall()
            rec_in = resolved_p.get("received_lines")
            if not rec_in:
                rec_in = [{"line_no": int(l["line_no"]), "received_qty": int(l["expected_qty"])} for l in dlv_lines]
                resolved_p["received_lines"] = rec_in
                warnings.append("Assumed full expected quantities received for unloading — Edit Proposal if short or damaged.")
            by_lno = {int(x["line_no"]): int(x["received_qty"]) for x in rec_in}
            allocs = []
            stg_bins = [r["bin_id"] for r in conn.execute("SELECT bin_id FROM v_bin_load WHERE zone_type='STAGING' ORDER BY bin_id")]
            stg_reserved: dict[str, int] = {}
            for l in dlv_lines:
                rq = by_lno.get(int(l["line_no"]))
                if rq is None or rq < 0:
                    return _invalid(f"Provide valid non-negative received_qty for line {l['line_no']}.")
                if rq > 0:
                    sb = next(
                        (
                            b for b in stg_bins
                            if bin_free_room(conn, b) - stg_reserved.get(b, 0) >= rq
                            and not conn.execute("SELECT 1 FROM wms_stock s JOIN wms_batch bt ON bt.batch_id=s.batch_id WHERE s.bin_id=? AND s.qty>0 AND bt.sku_id<>?", (b, l["sku_id"])).fetchone()
                        ),
                        None,
                    )
                    if not sb:
                        return _invalid(f"No STAGING bin with {rq} free room for {l['sku_id']}.")
                    stg_reserved[sb] = stg_reserved.get(sb, 0) + rq
                    allocs.append({"line_no": int(l["line_no"]), "sku_id": l["sku_id"], "expected_qty": int(l["expected_qty"]), "received_qty": rq, "expiry_date": l["expiry_date"], "stg_bin": sb})
                else:
                    allocs.append({"line_no": int(l["line_no"]), "sku_id": l["sku_id"], "expected_qty": int(l["expected_qty"]), "received_qty": 0, "expiry_date": l["expiry_date"], "stg_bin": None})
            extra = {"delivery_id": t["linked_ref"], "allocs": allocs}
            effects.append("Create batch(es), RECEIPT ledger into STG, update delivery status")

        elif ttype in ("PUTAWAY", "REPLENISH"):
            tlines = [dict(r) for r in conn.execute("SELECT * FROM task_line WHERE task_id=? ORDER BY line_no", (ref,))]
            if not tlines:
                return _invalid(f"Task {ref} has no task_line rows.")
            outgoing, _ = get_committed_outgoing(conn, exclude_ref=ref)
            for l in tlines:
                st = conn.execute("SELECT qty FROM wms_stock WHERE batch_id=? AND bin_id=?", (l["batch_id"], l["from_loc"])).fetchone()
                free_src = (int(st["qty"]) if st else 0) - outgoing.get((l["from_loc"], l["batch_id"]), 0)
                if free_src < int(l["qty"]):
                    return _invalid(f"Source {l['from_loc']} only holds {free_src} free units of {l['batch_id']} (need {l['qty']}).")
                if bin_free_room(conn, l["to_loc"], exclude_ref=ref) < int(l["qty"]):
                    return _invalid(f"Destination {l['to_loc']} no longer has {l['qty']} free space.")
            extra = {"lines": tlines, "mov_type": ttype}
            effects.append(f"Move stock and write {ttype} ledger row(s)")

        elif ttype == "CYCLE_COUNT":
            planned_cnts = [dict(r) for r in conn.execute("SELECT * FROM wms_count WHERE task_id=? AND status='PLANNED'", (ref,))]
            counted_in = resolved_p.get("counted_bins")
            if not counted_in:
                counted_in = [{"bin_id": c["bin_id"], "counted_qty": int(c["expected_qty"])} for c in planned_cnts]
                resolved_p["counted_bins"] = counted_in
                warnings.append("Proposed counted quantities equal to system expected — Edit Proposal with actual floor count if different.")
            by_bin = {x["bin_id"]: int(x["counted_qty"]) for x in counted_in}
            updates = []
            for c in planned_cnts:
                if c["bin_id"] not in by_bin or by_bin[c["bin_id"]] < 0:
                    return _invalid(f"Provide non-negative counted_qty for bin {c['bin_id']}.")
                updates.append({"cnt_id": c["cnt_id"], "bin_id": c["bin_id"], "counted_qty": by_bin[c["bin_id"]]})
            extra = {"updates": updates}
            effects.append("Complete wms_count records (no stock movement)")

        elif ttype == "QUALITY_INSPECTION":
            res = str(resolved_p.get("result") or "").upper()
            if not res:
                low_n = (note or "").lower()
                res = "FAIL" if any(k in low_n for k in ("fail", "reject", "defect", "spoil", "damaged")) else "PASS"
                resolved_p["result"] = res
                warnings.append(f"Proposed QC result ({res}) — Edit Proposal to change if inspection outcome differs.")
            if res not in ("PASS", "FAIL"):
                return _invalid("QC inspection result must be PASS or FAIL.")
            extra = {"result": res, "batch_id": t["linked_ref"]}
            effects.append(f"Record QC {res} on batch {t['linked_ref']}")

        elif ttype == "PICK":
            order = conn.execute("SELECT * FROM erp_order WHERE order_id=?", (t["linked_ref"],)).fetchone()
            ol_rows = conn.execute("SELECT line_no, sku_id, qty FROM erp_order_line WHERE order_id=? ORDER BY line_no", (t["linked_ref"],)).fetchall()
            already_by_line = {
                int(l["line_no"]): int(conn.execute("SELECT COALESCE(SUM(qty),0) FROM wms_pick_commitment WHERE order_id=? AND line_no=? AND status='ACTIVE'", (t["linked_ref"], l["line_no"])).fetchone()[0])
                for l in ol_rows
            }
            picked_in = resolved_p.get("picked_lines")
            if not picked_in:
                # Auto-allocate FEFO/FIFO usable stock up to remaining ordered quantities
                auto_picks = []
                taken_by_bin_batch: dict[tuple[str, str], int] = {}
                for l in ol_rows:
                    lno = int(l["line_no"])
                    rem = max(0, int(l["qty"]) - already_by_line[lno])
                    if rem <= 0:
                        continue
                    for r in eligible_stock_rows(conn, l["sku_id"], prefer_pick_first=True):
                        key = (r["bin_id"], r["batch_id"])
                        avail = r["free_qty"] - taken_by_bin_batch.get(key, 0)
                        if avail <= 0:
                            continue
                        take = min(rem, avail)
                        auto_picks.append({"line_no": lno, "batch_id": r["batch_id"], "source_bin_id": r["bin_id"], "qty": take})
                        taken_by_bin_batch[key] = taken_by_bin_batch.get(key, 0) + take
                        rem -= take
                        if rem == 0:
                            break
                if not auto_picks:
                    return _invalid(f"No free AVAILABLE stock found in WH-01 to pick for order {t['linked_ref']}.")
                picked_in = auto_picks
                resolved_p["picked_lines"] = picked_in
                warnings.append("Auto-proposed FEFO/FIFO pick quantities & bins — Edit Proposal if floor pick differed.")

            validated_picks = []
            line_targets = {int(l["line_no"]): (l["sku_id"], int(l["qty"])) for l in ol_rows}
            new_by_line: dict[int, int] = {}
            outgoing, _ = get_committed_outgoing(conn)
            for pl in picked_in:
                lno = int(pl["line_no"])
                if lno not in line_targets:
                    return _invalid(f"Invalid line_no {lno} for order {t['linked_ref']}.")
                sku_id, ord_q = line_targets[lno]
                pq = int(pl["qty"])
                if pq <= 0:
                    return _invalid("Picked qty must be positive.")
                new_by_line[lno] = new_by_line.get(lno, 0) + pq
                if already_by_line[lno] + new_by_line[lno] > ord_q:
                    return _invalid(f"Picked total for line {lno} exceeds ordered qty {ord_q}.")
                sd = conn.execute("SELECT qty, stock_status, sku_id FROM v_stock_detail WHERE bin_id=? AND batch_id=?", (pl["source_bin_id"], pl["batch_id"])).fetchone()
                free_b = (int(sd["qty"]) if sd and sd["stock_status"] == "AVAILABLE" and sd["sku_id"] == sku_id else 0) - outgoing.get((pl["source_bin_id"], pl["batch_id"]), 0)
                if free_b < pq:
                    return _invalid(f"Source {pl['source_bin_id']} batch {pl['batch_id']} only has {free_b} free AVAILABLE units of {sku_id}.")
                validated_picks.append({"line_no": lno, "sku_id": sku_id, "batch_id": pl["batch_id"], "source_bin_id": pl["source_bin_id"], "qty": pq})
            fully_picked = all(already_by_line[lno] + new_by_line.get(lno, 0) == ord_q for lno, (_s, ord_q) in line_targets.items())
            extra = {"order_id": t["linked_ref"], "picks": validated_picks, "fully_picked": fully_picked}
            effects.append("Create ACTIVE wms_pick_commitments + wms_pick_line; order -> " + ("PICKED" if fully_picked else "PICKING (partial)"))

        elif ttype == "PACK_VERIFY":
            extra = {"order_id": t["linked_ref"]}
            effects.append(f"Advance order {t['linked_ref']} -> PACKED")

        elif ttype == "LOADING":
            extra = {"order_id": t["linked_ref"]}
            effects.append(f"Advance order {t['linked_ref']} -> LOADED")

        elif ttype == "RETURN_INSPECTION":
            rtn = conn.execute("SELECT * FROM wms_return WHERE rtn_id=?", (t["linked_ref"],)).fetchone()
            outcome = str(resolved_p.get("outcome") or "").upper()
            if not outcome:
                outcome = "DAMAGED" if (rtn["reason"] == "DAMAGED" or "damag" in (note or "").lower()) else "RESTOCK"
                resolved_p["outcome"] = outcome
                warnings.append(f"Proposed return inspection outcome ({outcome}) — Edit Proposal if outcome differs.")
            if outcome not in ("RESTOCK", "DAMAGED"):
                return _invalid("Return inspection outcome must be RESTOCK or DAMAGED.")
            ret_stock = conn.execute(
                "SELECT s.bin_id, s.qty FROM wms_stock s JOIN wms_bin b ON b.bin_id=s.bin_id JOIN wms_zone z ON z.zone_code=b.zone_code "
                "WHERE s.batch_id=? AND z.zone_type='RETURNS' AND s.qty>=?",
                (rtn["batch_id"], int(t["work_units"])),
            ).fetchone()
            if outcome == "RESTOCK":
                dst = resolved_p.get("destination_bin_id")
                if not dst:
                    allocs, rem = allocate_sellable_dest_bins(conn, rtn["sku_id"], int(t["work_units"]), allow_split=False)
                    if not allocs or rem > 0:
                        return _invalid(f"No sellable PICK or RESERVE bin has {int(t['work_units'])} free room for restocking {rtn['sku_id']}.")
                    dst = allocs[0][0]
                    resolved_p["destination_bin_id"] = dst
                    warnings.append(f"Auto-selected restock destination bin ({dst}) via D19 slotting.")
                db = conn.execute("SELECT b.home_sku_id, z.zone_type FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.bin_id=? AND b.active=1", (dst,)).fetchone()
                if not db or db["zone_type"] not in ("PICK", "RESERVE") or (db["home_sku_id"] and db["home_sku_id"] != rtn["sku_id"]):
                    return _invalid(f"Destination {dst} invalid for restocking {rtn['sku_id']}.")
                if not ret_stock or bin_free_room(conn, dst) < int(t["work_units"]):
                    return _invalid("Insufficient return stock in RET or destination room.")
                extra = {"outcome": "RESTOCK", "return_id": rtn["rtn_id"], "sku_id": rtn["sku_id"], "batch_id": rtn["batch_id"], "qty": int(t["work_units"]), "from_bin": ret_stock["bin_id"], "to_bin": dst}
                effects.append(f"Move {t['work_units']} from {ret_stock['bin_id']} -> {dst} (RETURN_RESTOCK) & close return")
            else:
                extra = {"outcome": "DAMAGED", "return_id": rtn["rtn_id"]}
                effects.append("Close return inspection as DAMAGED (no move; follow with ACT-19)")

        payload = {k: v for k, v in resolved_p.items() if k in ("entity_ref", "operation", "note", "received_lines", "counted_bins", "result", "picked_lines", "outcome", "destination_bin_id")}
        return _ready(payload, {**payload, "kind": "TSK", "task_type": ttype, "old_status": t["status"], "owner_id": t["owner_id"], "extra": extra}, f"Close {ttype} task {ref}.", effects, warnings)

    # --- Tickets (TKT-) ---
    if prefix == "TKT":
        tkt = conn.execute("SELECT * FROM task_ticket WHERE tkt_id=?", (ref,)).fetchone()
        if not tkt:
            return _invalid(f"Ticket {ref} not found.")
        if tkt["status"] in ("RESOLVED", "CLOSED"):
            return _conflict(f"Ticket {ref} is already {tkt['status']}.", existing_ref=ref)
        if op == "ESCALATE":
            sup = _supervisor_id(conn, clock)
            payload = {"entity_ref": ref, "operation": "ESCALATE", "note": note or "Escalated"}
            return _ready(payload, {**payload, "kind": "TKT", "old_status": tkt["status"], "old_owner": tkt["owner_id"], "supervisor_id": sup}, f"Escalate ticket {ref} to ESCALATED.", ["Set status=ESCALATED", "Notify supervisor & owner"], warnings)
        new_st = "CLOSED" if op == "CLOSE" else str(p.get("new_status") or tkt["status"]).upper()
        payload = {"entity_ref": ref, "operation": op, "note": note or "Updated", "new_status": new_st}
        return _ready(payload, {**payload, "kind": "TKT", "old_status": tkt["status"], "old_owner": tkt["owner_id"]}, f"{op} ticket {ref} -> {new_st}.", [f"Update ticket {ref} -> {new_st} + task_history"], warnings)

    # --- Requests: ADJ-, QDR-, TRF-, COV- ---
    if op != "CLOSE":
        return _invalid(f"Requests ({prefix}) only support CLOSE (fulfilment) via ACT-29.")

    if prefix == "ADJ":
        adj = conn.execute("SELECT * FROM wms_adjustment_request WHERE adj_id=?", (ref,)).fetchone()
        if not adj or adj["status"] != "PENDING":
            return _conflict(f"Adjustment {ref} not found or already closed.", existing_ref=ref)
        lines = [dict(r) for r in conn.execute("SELECT batch_id, qty_change FROM wms_adjustment_line WHERE adj_id=? ORDER BY line_no", (ref,))] or [{"batch_id": adj["batch_id"], "qty_change": adj["qty_change"]}]
        outgoing, _ = get_committed_outgoing(conn, exclude_ref=ref)
        for ln in lines:
            d = int(ln["qty_change"])
            if d < 0:
                cur = conn.execute("SELECT COALESCE(SUM(qty),0) FROM wms_stock WHERE batch_id=? AND bin_id=?", (ln["batch_id"], adj["bin_id"])).fetchone()[0]
                if int(cur) - outgoing.get((adj["bin_id"], ln["batch_id"]), 0) + d < 0:
                    return _invalid(f"Insufficient free qty for negative adjustment on {ln['batch_id']} in {adj['bin_id']}.")
        if adj["qty_change"] > 0 and bin_free_room(conn, adj["bin_id"]) < int(adj["qty_change"]):
            return _invalid(f"Bin {adj['bin_id']} lacks capacity for +{adj['qty_change']} adjustment.")
        payload = {"entity_ref": ref, "operation": "CLOSE", "note": note}
        return _ready(payload, {**payload, "kind": "ADJ", "adj": dict(adj), "lines": lines}, f"Fulfil adjustment {ref} ({adj['qty_change']:+d} in {adj['bin_id']}).", ["Apply ADJUSTMENT ledger moves + mark FULFILLED"], warnings)

    if prefix == "QDR":
        qdr = conn.execute("SELECT * FROM wms_disposal_request WHERE qdr_id=?", (ref,)).fetchone()
        if not qdr or qdr["status"] != "PENDING":
            return _conflict(f"Disposal/quarantine request {ref} not found or already closed.", existing_ref=ref)
        outgoing, _ = get_committed_outgoing(conn, exclude_ref=ref)
        st = conn.execute("SELECT qty FROM wms_stock WHERE batch_id=? AND bin_id=?", (qdr["batch_id"], qdr["bin_id"])).fetchone()
        free_q = (int(st["qty"]) if st else 0) - outgoing.get((qdr["bin_id"], qdr["batch_id"]), 0)
        if free_q < int(qdr["qty"]):
            return _invalid(f"Source {qdr['bin_id']} batch {qdr['batch_id']} no longer has {qdr['qty']} free units.")
        if bin_free_room(conn, qdr["target_bin_id"], exclude_ref=ref) < int(qdr["qty"]):
            return _invalid(f"Target bin {qdr['target_bin_id']} no longer has {qdr['qty']} free space.")
        payload = {"entity_ref": ref, "operation": "CLOSE", "note": note}
        return _ready(payload, {**payload, "kind": "QDR", "qdr": dict(qdr)}, f"Fulfil {qdr['request_type']} {ref}: move {qdr['qty']} {qdr['batch_id']} -> {qdr['target_bin_id']}.", [f"Move stock & write {qdr['request_type']} ledger + mark FULFILLED"], warnings)

    if prefix == "TRF":
        trf = conn.execute("SELECT * FROM wms_transfer_request WHERE trf_id=?", (ref,)).fetchone()
        if not trf or trf["status"] != "PENDING":
            return _conflict(f"Transfer request {ref} not found or already closed.", existing_ref=ref)
        outgoing, wh2_out = get_committed_outgoing(conn, exclude_ref=ref)
        if trf["transfer_type"] == "FROM_WH02":
            w2 = int(conn.execute("SELECT COALESCE(qty,0) FROM wms_wh2_stock WHERE sku_id=?", (trf["sku_id"],)).fetchone()[0]) - wh2_out.get(trf["sku_id"], 0)
            if w2 < int(trf["qty"]):
                return _invalid(f"WH-02 only has {w2} free units.")
        else:
            st = conn.execute("SELECT qty FROM wms_stock WHERE batch_id=? AND bin_id=?", (trf["batch_id"], trf["from_loc"])).fetchone()
            if (int(st["qty"]) if st else 0) - outgoing.get((trf["from_loc"], trf["batch_id"]), 0) < int(trf["qty"]):
                return _invalid(f"Source {trf['from_loc']} lacks {trf['qty']} free units.")
        if trf["to_loc"] != "WH-02" and bin_free_room(conn, trf["to_loc"], exclude_ref=ref) < int(trf["qty"]):
            return _invalid(f"Destination {trf['to_loc']} lacks {trf['qty']} free space.")
        payload = {"entity_ref": ref, "operation": "CLOSE", "note": note}
        return _ready(payload, {**payload, "kind": "TRF", "trf": dict(trf)}, f"Fulfil transfer {ref} ({trf['transfer_type']}: {trf['qty']} {trf['sku_id']} {trf['from_loc']}->{trf['to_loc']}).", ["Move stock + write transfer ledger + mark FULFILLED"], warnings)

    if prefix == "COV":
        cov = conn.execute("SELECT * FROM hr_coverage_request WHERE cov_id=?", (ref,)).fetchone()
        if not cov or cov["status"] != "PENDING":
            return _conflict(f"Coverage request {ref} not found or already closed.", existing_ref=ref)
        outcome = str(p.get("outcome") or "FULFILLED").upper()
        if outcome not in ("FULFILLED", "REJECTED"):
            return _invalid("Coverage close outcome must be FULFILLED or REJECTED.")
        payload = {"entity_ref": ref, "operation": "CLOSE", "note": note, "outcome": outcome}
        return _ready(payload, {**payload, "kind": "COV"}, f"Close coverage request {ref} -> {outcome}.", [f"Mark {ref} {outcome}"], warnings)

    return _invalid(f"Unsupported entity reference prefix in {ref}.")


def _exec_act29(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    ref = v["entity_ref"]
    kind = v["kind"]
    op = v["operation"]
    now_iso = clock.now_iso()

    if kind == "TSK":
        if op == "UPDATE":
            conn.execute("UPDATE task_task SET status=?, owner_id=? WHERE task_id=?", (v["new_status"], v["new_owner"], ref))
            _add_history(conn, clock, corr_id, ref, v["note"], v["old_status"], v["new_status"], v["old_owner"], v["new_owner"])
            if v["new_owner"] != v["old_owner"]:
                _notify(conn, clock, corr_id, "ASSIGNEE_NOTICE", v["new_owner"], f"Task {ref} assigned to you", v["note"], linked_ref=ref, purpose="REASSIGNED")
            return ref, {"operation": "UPDATE", "status": v["new_status"]}
        if op == "ESCALATE":
            conn.execute("UPDATE task_task SET priority='URGENT', owner_id=? WHERE task_id=?", (v["supervisor_id"], ref))
            _add_history(conn, clock, corr_id, ref, v["note"], v["old_status"], v["old_status"], v["old_owner"], v["supervisor_id"])
            for target_staff in {v["supervisor_id"], v["old_owner"]}:
                _notify(conn, clock, corr_id, "ASSIGNEE_NOTICE", target_staff, f"Task {ref} ESCALATED", v["note"], linked_ref=ref, purpose="ESCALATED")
            return ref, {"operation": "ESCALATE", "supervisor_id": v["supervisor_id"]}

        # CLOSE
        ttype = v["task_type"]
        ex = v["extra"]
        if ttype == "UNLOADING_RECEIPT":
            all_full = True
            for a in ex["allocs"]:
                if a["received_qty"] < a["expected_qty"]:
                    all_full = False
                bid = None
                if a["received_qty"] > 0:
                    bid = next_id(conn, "MOV").replace("MOV-", f"LOT-{clock.business_date()[2:].replace('-', '')}-")
                    conn.execute("INSERT INTO wms_batch VALUES (?,?,?,?)", (bid, a["sku_id"], clock.business_date(), a["expiry_date"]))
                    apply_stock_move(conn, clock, corr_id, "RECEIPT", a["sku_id"], bid, "EXT", a["stg_bin"], a["received_qty"], ex["delivery_id"])
                conn.execute("UPDATE tms_delivery_line SET received_qty=?, batch_id=? WHERE delivery_id=? AND line_no=?", (a["received_qty"], bid, ex["delivery_id"], a["line_no"]))
            new_dlv_st = "RECEIVED" if all_full else "PARTIAL"
            conn.execute("UPDATE tms_delivery SET status=?, received_at=? WHERE delivery_id=?", (new_dlv_st, now_iso, ex["delivery_id"]))
            conn.execute("UPDATE tms_appointment SET status='COMPLETED' WHERE delivery_id=? AND status='BOOKED'", (ex["delivery_id"],))
        elif ttype in ("PUTAWAY", "REPLENISH"):
            for l in ex["lines"]:
                apply_stock_move(conn, clock, corr_id, ex["mov_type"], l["sku_id"], l["batch_id"], l["from_loc"], l["to_loc"], int(l["qty"]), ref)
        elif ttype == "CYCLE_COUNT":
            for u in ex["updates"]:
                conn.execute("UPDATE wms_count SET counted_qty=?, status='COMPLETED', completed_at=? WHERE cnt_id=?", (u["counted_qty"], now_iso, u["cnt_id"]))
        elif ttype == "PICK":
            for pk in ex["picks"]:
                pkc = next_id(conn, "PKC")
                conn.execute("INSERT INTO wms_pick_commitment VALUES (?,?,?,?,?,?,?,?,'ACTIVE',?,NULL)", (pkc, ex["order_id"], pk["line_no"], pk["sku_id"], pk["batch_id"], pk["source_bin_id"], pk["qty"], ref, now_iso))
                conn.execute("INSERT INTO wms_pick_line(order_id,line_no,sku_id,staff_id,qty,picked_at,is_error) VALUES (?,?,?,?,?,?,0)", (ex["order_id"], pk["line_no"], pk["sku_id"], v["owner_id"], pk["qty"], now_iso))
            conn.execute("UPDATE erp_order SET status=? WHERE order_id=?", ("PICKED" if ex["fully_picked"] else "PICKING", ex["order_id"]))
        elif ttype == "PACK_VERIFY":
            conn.execute("UPDATE erp_order SET status='PACKED' WHERE order_id=?", (ex["order_id"],))
        elif ttype == "LOADING":
            conn.execute("UPDATE erp_order SET status='LOADED' WHERE order_id=?", (ex["order_id"],))
            conn.execute("UPDATE tms_dispatch_slot SET status='COMPLETED' WHERE order_id=? AND status='BOOKED'", (ex["order_id"],))
        elif ttype == "RETURN_INSPECTION":
            if ex["outcome"] == "RESTOCK":
                apply_stock_move(conn, clock, corr_id, "RETURN_RESTOCK", ex["sku_id"], ex["batch_id"], ex["from_bin"], ex["to_bin"], ex["qty"], ex["return_id"])
            conn.execute("UPDATE wms_return SET status='CLOSED' WHERE rtn_id=?", (ex["return_id"],))

        conn.execute("UPDATE task_task SET status='DONE', outcome_json=?, closed_at=? WHERE task_id=?", (json.dumps(ex), now_iso, ref))
        _add_history(conn, clock, corr_id, ref, v["note"], v["old_status"], "DONE")
        return ref, {"operation": "CLOSE", "task_type": ttype}

    if kind == "TKT":
        if op == "ESCALATE":
            conn.execute("UPDATE task_ticket SET status='ESCALATED', owner_id=? WHERE tkt_id=?", (v["supervisor_id"], ref))
            _add_history(conn, clock, corr_id, ref, v["note"], v["old_status"], "ESCALATED", v["old_owner"], v["supervisor_id"])
            for target_staff in {v["supervisor_id"], v["old_owner"]}:
                _notify(conn, clock, corr_id, "ASSIGNEE_NOTICE", target_staff, f"Ticket {ref} ESCALATED", v["note"], linked_ref=ref, purpose="ESCALATED")
            return ref, {"operation": "ESCALATE"}
        closed = now_iso if v["new_status"] in ("RESOLVED", "CLOSED") else None
        conn.execute("UPDATE task_ticket SET status=?, closed_at=COALESCE(?, closed_at) WHERE tkt_id=?", (v["new_status"], closed, ref))
        _add_history(conn, clock, corr_id, ref, v["note"], v["old_status"], v["new_status"])
        return ref, {"operation": op, "status": v["new_status"]}

    if kind == "ADJ":
        adj = v["adj"]
        for ln in v["lines"]:
            d = int(ln["qty_change"])
            if d > 0:
                apply_stock_move(conn, clock, corr_id, "ADJUSTMENT", adj["sku_id"], ln["batch_id"], "EXT", adj["bin_id"], d, ref)
            else:
                apply_stock_move(conn, clock, corr_id, "ADJUSTMENT", adj["sku_id"], ln["batch_id"], adj["bin_id"], "EXT", abs(d), ref)
        conn.execute("UPDATE wms_adjustment_request SET status='FULFILLED', closed_at=? WHERE adj_id=?", (now_iso, ref))
        _add_history(conn, clock, corr_id, ref, v["note"], "PENDING", "FULFILLED")
        return ref, {"operation": "CLOSE", "status": "FULFILLED"}

    if kind == "QDR":
        q = v["qdr"]
        apply_stock_move(conn, clock, corr_id, q["request_type"], q["sku_id"], q["batch_id"], q["bin_id"], q["target_bin_id"], int(q["qty"]), ref)
        conn.execute("UPDATE wms_disposal_request SET status='FULFILLED', closed_at=? WHERE qdr_id=?", (now_iso, ref))
        _add_history(conn, clock, corr_id, ref, v["note"], "PENDING", "FULFILLED")
        return ref, {"operation": "CLOSE", "status": "FULFILLED"}

    if kind == "TRF":
        t = v["trf"]
        mtype = {"BIN_TO_BIN": "TRANSFER_BIN", "TO_WH02": "TRANSFER_OUT", "FROM_WH02": "TRANSFER_IN"}[t["transfer_type"]]
        bid = t["batch_id"]
        if t["transfer_type"] == "FROM_WH02":
            bid = next_id(conn, "MOV").replace("MOV-", f"LOT-{clock.business_date()[2:].replace('-', '')}-")
            conn.execute("INSERT INTO wms_batch VALUES (?,?,?,NULL)", (bid, t["sku_id"], clock.business_date()))
        apply_stock_move(conn, clock, corr_id, mtype, t["sku_id"], bid, t["from_loc"], t["to_loc"], int(t["qty"]), ref)
        conn.execute("UPDATE wms_transfer_request SET status='FULFILLED', closed_at=? WHERE trf_id=?", (now_iso, ref))
        _add_history(conn, clock, corr_id, ref, v["note"], "PENDING", "FULFILLED")
        return ref, {"operation": "CLOSE", "status": "FULFILLED"}

    conn.execute("UPDATE hr_coverage_request SET status=?, closed_at=? WHERE cov_id=?", (v["outcome"], now_iso, ref))
    _add_history(conn, clock, corr_id, ref, v["note"], "PENDING", v["outcome"])
    return ref, {"operation": "CLOSE", "status": v["outcome"]}


# --- ACT-30 Daily Summary & EXT-01 Supplier/Carrier Message -------------------

def _prep_act30(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    allowed_keys = {"report_date", "recipient_id", "resend", "_batch_ctx"}
    bad_keys = sorted(k for k, v in p.items() if k not in allowed_keys and v not in (None, ""))
    if bad_keys:
        return _invalid(
            f"ACT-30 is only for the internal Daily Performance Summary (accepts report_date, recipient_id, resend), "
            f"not {', '.join(bad_keys)}. Use EXT-01 with target_id and draft_note to message a supplier or carrier.",
            wrong_action=True,
        )
    settings = get_settings_map(conn)
    raw_rec = p.get("recipient_id")
    rec_id = str(raw_rec).strip() if raw_rec else settings.get("ops_manager_contact", "OPS-01")
    contact = _resolve_contact_row(conn, rec_id, ("OPS_MANAGER", "SUPPLIER", "CARRIER"))
    if not contact:
        contact = conn.execute("SELECT * FROM tms_contact WHERE contact_id=?", (rec_id,)).fetchone()
    if contact and contact["kind"] in ("SUPPLIER", "CARRIER"):
        return _invalid(
            f"ACT-30 is only for internal Daily Performance Summary reports, not supplier/carrier contact {contact['name']}. "
            "Use EXT-01 with target_id and draft_note to message a supplier or carrier.",
            wrong_action=True,
        )
    if not contact or not contact["email"]:
        return _invalid(f"Recipient {rec_id} not found or lacks an email address.")
    rec_id = contact["contact_id"]
    if p.get("report_date"):
        try:
            rep_date = resolve_date_input(p["report_date"], clock)
        except ValueError as exc:
            return _invalid(str(exc))
    else:
        rep_date = clock.business_date()
    base_key = f"SUMMARY|{rep_date}|{rec_id}"
    existing = conn.execute("SELECT msg_id FROM task_outbox WHERE dup_key=?", (base_key,)).fetchone()
    resend = bool(p.get("resend"))
    if existing and not resend:
        return _conflict(f"Daily summary for {rep_date} already sent to {contact['name']} ({existing['msg_id']}). Set resend=true to resend.", existing_ref=existing["msg_id"])

    n_sent = conn.execute("SELECT COUNT(*) FROM task_outbox WHERE dup_key LIKE ?", (f"{base_key}%",)).fetchone()[0]
    dup_key = base_key if n_sent == 0 else f"{base_key}|r{n_sent + 1}"

    i2 = ins_02_daily_plan_comparison(conn, clock, target_date=rep_date)
    i4 = ins_04_sku_and_pick_bin_stock(conn, clock)
    i8 = ins_08_picking_performance(conn, clock, start_date=rep_date, end_date=rep_date)
    i10 = ins_10_operational_priorities(conn, clock)
    created_today = conn.execute("SELECT COUNT(*) FROM sys_audit WHERE event_type='WRITE_OK' AND ts>=?", (rep_date,)).fetchone()[0]

    def _fmt_plan_row(row: dict[str, Any]) -> str:
        kind = str(row.get("kind", "")).title()
        actual = row.get("actual", 0)
        plan = row.get("plan")
        if plan is None:
            return f"{kind}: {actual} units actual (no plan recorded)"
        pct = f" ({row['variance_pct']:+.1f}%)" if row.get("variance_pct") is not None else ""
        return f"{kind}: {actual} of {plan} planned units{pct}"

    plan_txt = "; ".join(_fmt_plan_row(r) for r in i2["items"]) or "No plan data recorded"
    tm = i8["metrics"]["team"]
    rate_txt = f"{tm['units_per_hour']} u/hr" if tm.get("units_per_hour") is not None else "n/a"
    acc_txt = f"{tm['accuracy_pct']}%" if tm.get("accuracy_pct") is not None else "n/a"
    pick_txt = f"{tm['units']} units picked in {tm['hours_logged']} hrs (rate {rate_txt}, accuracy {acc_txt})"

    subject = f"Warehouse Daily Summary — {rep_date}"
    body = (
        f"Daily Performance Summary ({rep_date})\n"
        f"- Plan vs Actual: {plan_txt}\n"
        f"- Low Stock / Pick Bins: {i4['metrics']['flagged_count']} flagged products, {i4['metrics']['low_pick_bins']} low pick bins\n"
        f"- Picking Performance: {pick_txt}\n"
        f"- Top Operational Risks: {len(i10['items'])} priority item(s)\n"
        f"- Actions committed today: {created_today}"
    )
    payload = {"report_date": rep_date, "recipient_id": rec_id, "resend": resend}
    return _ready(
        payload, {**payload, "subject": subject, "body": body, "dup_key": dup_key},
        f"Send daily summary for {rep_date} to {contact['name']} ({contact['email']}).",
        [
            "Write mock Daily Summary message to Outbox (nothing sent externally)",
            f"Includes: {plan_txt}; {i4['metrics']['flagged_count']} low SKUs, {len(i10['items'])} priority risks",
        ],
    )


def _exec_act30(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    msg_id = _notify(conn, clock, corr_id, "DAILY_SUMMARY", v["recipient_id"], v["subject"], v["body"], linked_ref=v["report_date"], purpose="DAILY_SUMMARY", dup_key=v["dup_key"])
    return msg_id, {"recipient_id": v["recipient_id"], "report_date": v["report_date"]}


def _prep_ext01(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    raw_tid = str(p.get("target_id") or p.get("delivery_id") or p.get("order_id") or "").strip()
    raw_rec = str(p.get("recipient_id") or "").strip()
    warnings: list[str] = []

    dlv = None
    ord_r = None
    if raw_tid.upper().startswith("DLV-"):
        dlv = conn.execute("SELECT * FROM tms_delivery WHERE UPPER(delivery_id)=UPPER(?)", (raw_tid,)).fetchone()
        if not dlv:
            return _invalid(f"Target {raw_tid} not found or already closed.")
    elif raw_tid.upper().startswith("SO-"):
        ord_r = conn.execute("SELECT * FROM erp_order WHERE UPPER(order_id)=UPPER(?)", (raw_tid,)).fetchone()
        if not ord_r:
            return _invalid(f"Target {raw_tid} not found or already closed.")
    else:
        # Try matching supplier name/delivery or customer order, or auto-pick overdue delivery
        q_hint = raw_tid or raw_rec
        dlv_rows = conn.execute(
            "SELECT d.*, c.name AS supplier_name, c.email AS supplier_email "
            "FROM tms_delivery d JOIN tms_contact c ON c.contact_id=d.supplier_id "
            "WHERE d.status NOT IN ('RECEIVED','CANCELLED') "
            "ORDER BY CASE WHEN d.expected_at IS NOT NULL AND d.expected_at < ? THEN 0 ELSE 1 END, "
            "CASE WHEN c.email IS NOT NULL THEN 0 ELSE 1 END, d.expected_at ASC NULLS LAST, d.delivery_id ASC",
            (clock.now_iso(),),
        ).fetchall()
        if q_hint and not _is_generic_hint(q_hint):
            dlv_noise = frozenset({"delivery", "inbound", "shipment", "supplier", "the", "for", "from", "of"})
            sup_m = _match_named_rows(
                dlv_rows, q_hint, lambda r: f"{r['po_id']} {r['supplier_id']} {r['supplier_name']}", dlv_noise
            )
            if sup_m:
                dlv = sup_m[0]
            else:
                ord_rows = conn.execute(
                    "SELECT o.*, c.name AS customer_name FROM erp_order o JOIN erp_customer c ON c.customer_id=o.customer_id "
                    "WHERE o.status NOT IN ('DISPATCHED','CANCELLED') ORDER BY o.cutoff_at ASC NULLS LAST, o.order_id ASC"
                ).fetchall()
                ord_noise = frozenset({"order", "customer", "the", "for", "of"})
                ord_m = _match_named_rows(ord_rows, q_hint, lambda r: f"{r['customer_id']} {r['customer_name']}", ord_noise)
                if ord_m:
                    ord_r = ord_m[0]
        elif dlv_rows:
            overdue_m = [r for r in dlv_rows if r["expected_at"] and r["expected_at"] < clock.now_iso() and r["supplier_email"]]
            pool = overdue_m or dlv_rows
            if len(pool) == 1 or _is_generic_hint(q_hint):
                dlv = pool[0]
            else:
                desc = "; ".join(f"{r['supplier_name']} ({r['status']}, expected {r['expected_at'] or 'TBD'})" for r in pool[:4])
                return _needs(["target_id"], f"Multiple deliveries/orders can be followed up: {desc}. Specify which supplier or customer order.", candidates=[{"delivery_id": r["delivery_id"], "supplier": r["supplier_name"]} for r in pool[:4]])
        if not dlv and not ord_r:
            return _invalid(f"Target '{raw_tid or raw_rec}' not found or already closed.")
        warnings.append(f"Auto-selected {(dlv['delivery_id'] if dlv else ord_r['order_id'])} from warehouse records.")

    tid = dlv["delivery_id"] if dlv else ord_r["order_id"]

    if dlv:
        if dlv["status"] in ("RECEIVED", "CANCELLED"):
            return _invalid(f"Delivery {tid} is already {dlv['status']}.")
        rec_id = raw_rec or dlv["supplier_id"]
        if raw_rec and not raw_rec.upper().startswith(("SUP-", "CAR-")):
            c_match = _resolve_contact_row(conn, raw_rec, ("SUPPLIER", "CARRIER"))
            if c_match:
                rec_id = c_match["contact_id"]
        facts = f"Delivery {tid} (PO {dlv['po_id']}, status {dlv['status']}, expected {dlv['expected_at'] or 'unscheduled'})"
        default_purpose = "LATE_DELIVERY_FOLLOWUP" if (dlv["expected_at"] and dlv["expected_at"] < clock.now_iso()) else "DELIVERY_ETA_CHECK"
    else:
        if ord_r["status"] in ("DISPATCHED", "CANCELLED"):
            return _invalid(f"Target {tid} not found or already closed.")
        rec_id = raw_rec
        if raw_rec and not raw_rec.upper().startswith(("SUP-", "CAR-")):
            c_match = _resolve_carrier_row(conn, raw_rec)
            if c_match:
                rec_id = c_match["contact_id"]
        if not rec_id:
            slot = conn.execute("SELECT carrier_id FROM tms_dispatch_slot WHERE order_id=? AND status='BOOKED'", (tid,)).fetchone()
            if slot:
                rec_id = slot["carrier_id"]
            else:
                car = conn.execute("SELECT contact_id FROM tms_contact WHERE kind='CARRIER' AND email IS NOT NULL ORDER BY contact_id LIMIT 1").fetchone()
                rec_id = car["contact_id"] if car else None
                if rec_id:
                    warnings.append("Auto-selected carrier contact on file.")
        if not rec_id:
            return _needs(["recipient_id"], f"Specify carrier contact_id for order {tid}.")
        facts = f"Order {tid} (status {ord_r['status']}, cutoff {ord_r['cutoff_at'] or 'unset'})"
        default_purpose = "DISPATCH_COORDINATION"

    purpose = str(p.get("purpose") or default_purpose).strip().upper().replace(" ", "_")
    if not p.get("purpose"):
        warnings.append(f"Auto-selected purpose ({purpose}).")

    contact = conn.execute("SELECT * FROM tms_contact WHERE contact_id=? AND kind IN ('SUPPLIER','CARRIER')", (rec_id,)).fetchone()
    if not contact:
        return _invalid(f"Supplier/carrier contact {rec_id} not found.")
    if not contact["email"]:
        return _invalid(f"Contact {contact['name']} ({rec_id}) has no email address on file; external message refused.")

    today = clock.business_date()
    base_key = f"EXT|{tid}|{purpose}|{today}"
    existing = conn.execute("SELECT msg_id FROM task_outbox WHERE dup_key=?", (base_key,)).fetchone()
    resend = bool(p.get("resend"))
    if existing and not resend:
        return _conflict(f"Message for {tid} ({purpose}) already queued today ({existing['msg_id']}). Set resend=true to resend.", existing_ref=existing["msg_id"])

    n_sent = conn.execute("SELECT COUNT(*) FROM task_outbox WHERE dup_key LIKE ?", (f"{base_key}%",)).fetchone()[0]
    dup_key = base_key if n_sent == 0 else f"{base_key}|r{n_sent + 1}"

    note = str(p.get("draft_note") or p.get("note") or "").strip() or "Please confirm updated ETA / dock readiness."
    subject = f"{purpose.replace('_', ' ').title()} — {tid}"
    body = f"To: {contact['contact_person'] or contact['name']} ({contact['email']})\nVerified details: {facts}\nMessage: {note}"
    payload = {"target_id": tid, "recipient_id": rec_id, "purpose": purpose, "draft_note": note, "resend": resend}
    return _ready(
        payload, {**payload, "subject": subject, "body": body, "dup_key": dup_key},
        f"Mock external message to {contact['name']} ({contact['email']}):\n{body}",
        ["Write mock EXTERNAL message to task_outbox (nothing sent externally)"],
        warnings,
    )


def _exec_ext01(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    msg_id = _notify(conn, clock, corr_id, "EXTERNAL", v["recipient_id"], v["subject"], v["body"], linked_ref=v["target_id"], purpose=v["purpose"], dup_key=v["dup_key"])
    return msg_id, {"recipient_id": v["recipient_id"], "target_id": v["target_id"]}


# --- BATCH Multi-Action Preview (Atomic All-or-Nothing Execution) -------------

def _prep_batch(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    raw_actions = p.get("actions") or []
    if not isinstance(raw_actions, list) or not raw_actions:
        return _needs(["actions"], "Provide at least one action to include in the batch preview.")

    valid_entries: list[dict[str, Any]] = []
    skipped_warnings: list[str] = []
    effects: list[str] = []
    summaries: list[str] = []

    # Track intra-batch dock windows, bin incoming capacity, bin SKUs (D12), and outgoing stock commitments
    reserved_windows: list[tuple[str, str, str]] = []
    batch_ctx: dict[str, Any] = {"incoming": {}, "outgoing": {}, "bin_skus": {}}
    seen_targets: set[tuple[str, ...]] = set()

    for idx, item in enumerate(raw_actions, start=1):
        if not isinstance(item, dict):
            return _invalid(f"Item {idx} has invalid format; expected {{'action_code': 'ACT-11..ACT-30 or EXT-01', 'params': {{...}}}}.")
        code = str(item.get("action_code") or "").strip().upper()
        params = dict(item.get("params") or {})
        if not code or code == "BATCH" or code not in ACTIONS:
            return _invalid(
                f"Item {idx} has invalid action_code '{code or ''}'. Each item must use 'ACT-11..ACT-30' or 'EXT-01' with 'params'."
            )
        params["_batch_ctx"] = batch_ctx
        email_err = validate_action_params(params)
        if email_err:
            return _invalid(email_err["reason"])
        spec = ACTIONS[code]
        prep = spec.prepare(conn, clock, params)
        if prep["status"] != "ready":
            if prep.get("wrong_action"):
                return _invalid(prep["reason"])
            skipped_warnings.append(f"{prep.get('reason', 'Could not prepare this item.')}")
            continue

        expanded = _expand_act20_if_split(params) if code == "ACT-20" else None
        sub_params_list = expanded if expanded is not None else [params]

        for sub_params in sub_params_list:
            spec = ACTIONS[code]
            call_params = (
                {
                    **sub_params,
                    "_reserved_src_used": reserved_src_used,
                    "_reserved_dst_sku": reserved_dst_sku,
                    "_reserved_dst_used": reserved_dst_used,
                    "_reserved_trf_triples": reserved_trf_triples,
                }
                if code == "ACT-20"
                else sub_params
            )
            prep = spec.prepare(conn, clock, call_params)
            if prep["status"] != "ready":
                skipped_warnings.append(f"{prep.get('reason', 'Could not prepare this item.')}")
                continue
            reserved_windows.append((d_id, s_at, e_at))

        # Prevent duplicate targets and track intra-batch bin room / D12 SKUs / outgoing stock
        if code == "ACT-19":
            tkey = (code, pl["source_bin_id"], pl["batch_id"], pl["request_type"])
            if tkey in seen_targets:
                continue
            seen_targets.add(tkey)
            batch_ctx["incoming"][pl["target_bin_id"]] = batch_ctx["incoming"].get(pl["target_bin_id"], 0) + int(pl["qty"])
            batch_ctx["bin_skus"].setdefault(pl["target_bin_id"], set()).add(pl["sku_id"])
            out_k = (pl["source_bin_id"], pl["batch_id"])
            batch_ctx["outgoing"][out_k] = batch_ctx["outgoing"].get(out_k, 0) + int(pl["qty"])
        elif code == "ACT-20":
            tkey = (code, pl["from_loc"], pl["to_loc"], pl["sku_id"])
            if tkey in seen_targets:
                continue
            seen_targets.add(tkey)
            if pl["to_loc"] != "WH-02":
                batch_ctx["incoming"][pl["to_loc"]] = batch_ctx["incoming"].get(pl["to_loc"], 0) + int(pl["qty"])
                batch_ctx["bin_skus"].setdefault(pl["to_loc"], set()).add(pl["sku_id"])
            if pl["from_loc"] != "WH-02" and pl.get("batch_id"):
                out_k = (pl["from_loc"], pl["batch_id"])
                batch_ctx["outgoing"][out_k] = batch_ctx["outgoing"].get(out_k, 0) + int(pl["qty"])
        elif code == "ACT-15":
            for ln in pl.get("lines", []):
                batch_ctx["incoming"][ln["to_loc"]] = batch_ctx["incoming"].get(ln["to_loc"], 0) + int(ln["qty"])
                batch_ctx["bin_skus"].setdefault(ln["to_loc"], set()).add(ln["sku_id"])
                out_k = (ln["from_loc"], ln["batch_id"])
                batch_ctx["outgoing"][out_k] = batch_ctx["outgoing"].get(out_k, 0) + int(ln["qty"])
        elif code == "ACT-30" and not pl.get("resend"):
            tkey = (code, pl["report_date"], pl["recipient_id"])
            if tkey in seen_targets:
                continue
            seen_targets.add(tkey)
        elif code == "EXT-01" and not pl.get("resend"):
            tkey = (code, pl["target_id"], pl["purpose"])
            if tkey in seen_targets:
                continue
            seen_targets.add(tkey)

        valid_entries.append({
            "action_code": code,
            "payload": pl,
            "validated": prep["validated"],
            "summary": prep["summary"],
            "effects": prep.get("effects", []),
            "warnings": prep.get("warnings", []),
        })
        summaries.append(f"{len(valid_entries)}. {prep['summary']}")
        for ef in prep.get("effects", []):
            if ef not in effects:
                effects.append(ef)
        for w in prep.get("warnings", []):
            skipped_warnings.append(w)

    if not valid_entries:
        reason = "; ".join(skipped_warnings) or "No valid actions could be prepared."
        return _invalid(reason)

    payload = {
        "actions": [{"action_code": e["action_code"], "params": e["payload"]} for e in valid_entries],
    }
    validated = {
        "entries": valid_entries,
    }
    summary = f"Combined approval for {len(valid_entries)} action(s):\n" + "\n".join(summaries)
    return _ready(payload, validated, summary, effects, skipped_warnings)


def _exec_batch(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    entries = v["entries"]
    refs: list[str] = []
    details: list[dict[str, Any]] = []
    for entry in entries:
        code = entry["action_code"]
        spec = ACTIONS[code]
        ref, det = spec.execute(conn, clock, corr_id, entry["validated"])
        refs.append(ref)
        details.append({"action_code": code, "result_ref": ref, "detail": det})
    return ",".join(refs), {"count": len(refs), "items": details}


ACTIONS: dict[str, ActionSpec] = {
    "ACT-11": ActionSpec("ACT-11", _prep_act11, _exec_act11),
    "ACT-12": ActionSpec("ACT-12", _prep_act12, _exec_act12),
    "ACT-13": ActionSpec("ACT-13", _prep_act13, _exec_act13),
    "ACT-14": ActionSpec("ACT-14", _prep_act14, _exec_act14),
    "ACT-15": ActionSpec("ACT-15", _prep_act15, _exec_act15),
    "ACT-16": ActionSpec("ACT-16", _prep_act16, _exec_act16),
    "ACT-17": ActionSpec("ACT-17", _prep_act17, _exec_act17),
    "ACT-18": ActionSpec("ACT-18", _prep_act18, _exec_act18),
    "ACT-19": ActionSpec("ACT-19", _prep_act19, _exec_act19),
    "ACT-20": ActionSpec("ACT-20", _prep_act20, _exec_act20),
    "ACT-21": ActionSpec("ACT-21", _prep_act21, _exec_act21),
    "ACT-22": ActionSpec("ACT-22", _prep_act22, _exec_act22),
    "ACT-23": ActionSpec("ACT-23", _prep_act23, _exec_act23),
    "ACT-24": ActionSpec("ACT-24", _prep_act24, _exec_act24),
    "ACT-25": ActionSpec("ACT-25", _prep_act25, _exec_act25),
    "ACT-26": ActionSpec("ACT-26", _prep_act26, _exec_act26),
    "ACT-27": ActionSpec("ACT-27", _prep_act27, _exec_act27),
    "ACT-28": ActionSpec("ACT-28", _prep_act28, _exec_act28),
    "ACT-29": ActionSpec("ACT-29", _prep_act29, _exec_act29),
    "ACT-30": ActionSpec("ACT-30", _prep_act30, _exec_act30),
    "EXT-01": ActionSpec("EXT-01", _prep_ext01, _exec_ext01),
    "BATCH": ActionSpec("BATCH", _prep_batch, _exec_batch),
}