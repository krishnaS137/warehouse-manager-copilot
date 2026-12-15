"""DRY action registry covering ACT-11..ACT-30, ACT-29 completions, and EXT-01."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Any, Callable

from app.clock import Clock
from app.db import next_id
from app.domain import (
    IST,
    apply_stock_move,
    bin_free_room,
    eligible_stock_rows,
    get_committed_outgoing,
    get_settings_map,
    parse_iso,
    resolve_staff_candidates,
    setting_float,
    setting_int,
    shift_for_instant,
    validate_operating_slot,
)
from app.insights import ins_02_daily_plan_comparison, ins_04_sku_and_pick_bin_stock, ins_08_picking_performance, ins_10_operational_priorities


@dataclass(frozen=True)
class ActionSpec:
    code: str
    prepare: Callable[[sqlite3.Connection, Clock, dict[str, Any]], dict[str, Any]]
    execute: Callable[[sqlite3.Connection, Clock, str, dict[str, Any]], tuple[str, dict[str, Any]]]


# --- Shared Helpers -----------------------------------------------------------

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
    if raw_due:
        return parse_iso(raw_due).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    now_ist = clock.now().astimezone(IST)
    op_end = datetime.combine(now_ist.date(), time(21, 59), tzinfo=IST)
    if now_ist.time() < time(6, 0):
        due_ist = datetime.combine(now_ist.date(), time(8, 0), tzinfo=IST)
    elif now_ist <= op_end:
        due_ist = min(now_ist + timedelta(hours=2), op_end)
    else:
        due_ist = datetime.combine(now_ist.date() + timedelta(days=1), time(8, 0), tzinfo=IST)
    return due_ist.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _resolve_staff_for_action(
    conn: sqlite3.Connection, clock: Clock, operator_query: str | None, skill: str, at_iso: str, warnings: list[str]
) -> tuple[dict | None, dict | None]:
    res = resolve_staff_candidates(conn, clock, query=operator_query, required_skill=skill, at_utc=parse_iso(at_iso))
    if res["status"] == "ambiguous":
        return None, _needs(["operator"], res["reason"], candidates=[{"staff_id": c["staff_id"], "full_name": c["full_name"], "shift": c["target_shift"], "committed_hours": c["committed_hours"]} for c in res["candidates"]])
    if res["status"] in ("not_found", "ineligible", "outside_hours", "no_eligible_staff"):
        alts = [{"staff_id": a["staff_id"], "full_name": a["full_name"], "shift": a["target_shift"]} for a in res.get("alternatives", [])]
        return None, _invalid(res["reason"], alternatives=alts)
    staff = res["staff"]
    if staff["overloaded"]:
        warnings.append(f"{staff['full_name']} is already overloaded ({staff['committed_hours']:.1f}h / {staff['capacity_hours']:.1f}h).")
    return staff, None


def _resolve_sku(conn: sqlite3.Connection, sku_query: str | None) -> sqlite3.Row | None:
    if not sku_query:
        return None
    q = sku_query.strip()
    row = conn.execute("SELECT * FROM wms_sku WHERE UPPER(sku_id)=UPPER(?)", (q,)).fetchone()
    if row:
        return row
    rows = conn.execute("SELECT * FROM wms_sku WHERE LOWER(name) LIKE ?", (f"%{q.lower()}%",)).fetchall()
    return rows[0] if len(rows) == 1 else None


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

    # Try preferred time first, then step forward in 30-min increments up to 12 hours
    for offset_min in range(0, 12 * 60 + 1, 30):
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


def _prep_act11(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    if not p.get("delivery_id"):
        return _needs(["delivery_id"], "Please tell me which inbound delivery you want to schedule.")

    dlv = conn.execute("SELECT * FROM tms_delivery WHERE delivery_id=?", (p["delivery_id"],)).fetchone()
    if not dlv:
        return _invalid(f"Delivery {p['delivery_id']} not found.")
    if dlv["status"] in ("RECEIVED", "CANCELLED"):
        return _invalid(f"Delivery {dlv['delivery_id']} is already {dlv['status']}.")

    reschedule_id = p.get("reschedule_apt_id")
    existing = conn.execute("SELECT apt_id FROM tms_appointment WHERE delivery_id=? AND status='BOOKED'", (dlv["delivery_id"],)).fetchone()
    if existing and existing["apt_id"] != reschedule_id:
        if p.get("reschedule"):
            reschedule_id = existing["apt_id"]
        else:
            return _conflict("This inbound delivery already has a booked dock appointment.", existing_ref=existing["apt_id"])

    duration_min = int(p["duration_min"]) if p.get("duration_min") else 60
    warnings: list[str] = []
    auto_picked: list[str] = []

    if p.get("dock_id"):
        dock = conn.execute("SELECT * FROM tms_dock WHERE dock_id=? AND active=1", (p["dock_id"],)).fetchone()
        if not dock or dock["direction"] != "INBOUND":
            return _invalid("Selected dock is not an active inbound dock.")
    else:
        dock = None

    if p.get("start_at"):
        start_dt = parse_iso(p["start_at"])
        end_dt = parse_iso(p["end_at"]) if p.get("end_at") else start_dt + timedelta(minutes=duration_min)
        settings = get_settings_map(conn)
        slot_err = validate_operating_slot(start_dt, end_dt, clock.now(), settings)
        if slot_err:
            return _invalid(slot_err)
        if dock is None:
            dock, _, _, _ = _find_free_dock_slot(conn, clock, "INBOUND", None, start_dt, duration_min, exclude_apt_id=reschedule_id)
            if dock is None:
                return _conflict("No inbound dock is free in that time window. Would you like me to suggest the next available slot?")
            auto_picked.append("dock")
    else:
        pref_start = parse_iso(dlv["expected_at"]) if dlv["expected_at"] else None
        dock, start_dt, end_dt, _ = _find_free_dock_slot(
            conn, clock, "INBOUND", dock["dock_id"] if dock else None, pref_start, duration_min, exclude_apt_id=reschedule_id
        )
        if dock is None or start_dt is None or end_dt is None:
            return _conflict("No free inbound dock slot is available within the next 12 operating hours.")
        if not p.get("dock_id"):
            auto_picked.append("dock")
        auto_picked.append("start time")
        if not p.get("duration_min") and not p.get("end_at"):
            auto_picked.append(f"default duration ({duration_min} min)")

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
    if not p.get("delivery_id"):
        return _needs(["delivery_id"], "Please specify which delivery to unload.")
    dlv = conn.execute("SELECT * FROM tms_delivery WHERE delivery_id=?", (p["delivery_id"],)).fetchone()
    if not dlv:
        return _invalid(f"Delivery {p['delivery_id']} not found.")
    if dlv["status"] in ("RECEIVED", "CANCELLED"):
        return _invalid(f"Delivery {dlv['delivery_id']} is already {dlv['status']}.")

    dup = conn.execute(
        "SELECT task_id FROM task_task WHERE task_type='UNLOADING_RECEIPT' AND target_key=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')",
        (dlv["delivery_id"],),
    ).fetchone()
    if dup:
        return _conflict(f"Delivery {dlv['delivery_id']} already has open unloading task {dup['task_id']}.", existing_ref=dup["task_id"])

    due_at = _default_due(clock, p.get("due_at"))
    warnings: list[str] = []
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
    missing = [k for k in ("delivery_id", "sku_id", "disc_type", "qty") if p.get(k) in (None, "")]
    if missing:
        return _needs(missing, f"Missing required discrepancy fields: {', '.join(missing)}.")
    disc_type = str(p["disc_type"]).upper()
    if disc_type not in ("MISSING", "EXCESS", "DAMAGED"):
        return _invalid("disc_type must be MISSING, EXCESS, or DAMAGED.")
    qty = int(p["qty"])
    if qty <= 0:
        return _invalid("Discrepancy quantity must be positive.")

    sku_row = _resolve_sku(conn, p["sku_id"])
    if not sku_row:
        return _invalid(f"SKU '{p['sku_id']}' not found.")
    line = conn.execute(
        "SELECT d.status AS dlv_status, l.* FROM tms_delivery d JOIN tms_delivery_line l ON l.delivery_id=d.delivery_id "
        "WHERE d.delivery_id=? AND l.sku_id=?",
        (p["delivery_id"], sku_row["sku_id"]),
    ).fetchone()
    if not line:
        return _invalid(f"SKU {sku_row['sku_id']} is not on delivery {p['delivery_id']}.")
    if line["received_qty"] is None and line["dlv_status"] not in ("RECEIVED", "PARTIAL"):
        return _invalid(f"Delivery {p['delivery_id']} has no closed receipt yet (status {line['dlv_status']}).")

    exp_q = int(line["expected_qty"])
    rec_q = int(line["received_qty"] or 0)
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
        (p["delivery_id"], line["line_no"], disc_type),
    ).fetchone()
    if dup:
        return _conflict(f"Open {disc_type} discrepancy {dup['dsc_id']} already exists on {p['delivery_id']} line {line['line_no']}.", existing_ref=dup["dsc_id"])

    payload = {"delivery_id": p["delivery_id"], "sku_id": sku_row["sku_id"], "disc_type": disc_type, "qty": qty, "notes": p.get("notes") or ""}
    validated = {**payload, "line_no": int(line["line_no"]), "ic_id": _inventory_controller_id(conn, clock)}
    return _ready(
        payload, validated,
        f"Record {disc_type} discrepancy of {qty} x {sku_row['name']} on {p['delivery_id']}.",
        ["Create wms_discrepancy (OPEN)", "Notify inventory controller (no stock change)"],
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
    if not p.get("batch_id"):
        return _needs(["batch_id"], "Please specify which batch_id to inspect.")
    batch = conn.execute("SELECT * FROM wms_batch WHERE batch_id=?", (p["batch_id"],)).fetchone()
    if not batch:
        return _invalid(f"Batch {p['batch_id']} not found.")
    has_stock = conn.execute("SELECT 1 FROM wms_stock WHERE batch_id=? AND qty>0", (batch["batch_id"],)).fetchone()
    if not has_stock and not batch["received_date"]:
        return _invalid(f"Batch {batch['batch_id']} has not been received in WH-01.")

    dup = conn.execute(
        "SELECT task_id FROM task_task WHERE task_type='QUALITY_INSPECTION' AND target_key=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')",
        (batch["batch_id"],),
    ).fetchone()
    if dup:
        return _conflict(f"Batch {batch['batch_id']} already has open QC task {dup['task_id']}.", existing_ref=dup["task_id"])

    due_at = _default_due(clock, p.get("due_at"))
    warnings: list[str] = []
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
    if not p.get("sku_id") and not p.get("lines"):
        return _needs(["sku_id", "qty"], "Specify SKU and quantity (and optional destination bin) to put away.")
    due_at = _default_due(clock, p.get("due_at"))
    warnings: list[str] = []
    staff, err = _resolve_staff_for_action(conn, clock, p.get("operator"), "FORKLIFT", due_at, warnings)
    if err:
        return err

    raw_lines = p.get("lines")
    if not raw_lines:
        sku_row = _resolve_sku(conn, p.get("sku_id"))
        if not sku_row:
            return _invalid(f"SKU '{p.get('sku_id')}' not found.")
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
            room = bin_free_room(conn, dest_pref)
            if room < qty:
                # Suggest candidate bins with free space
                cands = [r["bin_id"] for r in conn.execute("SELECT bin_id FROM v_bin_load WHERE zone_type IN ('PICK','RESERVE') AND free_units>0 ORDER BY free_units DESC LIMIT 5")]
                return _invalid(f"Bin {dest_pref} only has {room} free capacity (need {qty}).", alternatives=cands)
            dest_allocs = [(dest_pref, qty)]
        else:
            # D19: home pick bin -> same-SKU reserve bin -> empty reserve bin
            candidates = []
            home = conn.execute("SELECT bin_id FROM wms_bin WHERE home_sku_id=? AND active=1", (sku_row["sku_id"],)).fetchone()
            if home:
                candidates.append(home["bin_id"])
            for r in conn.execute(
                "SELECT DISTINCT b.bin_id FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code "
                "JOIN wms_stock s ON s.bin_id=b.bin_id JOIN wms_batch bt ON bt.batch_id=s.batch_id "
                "WHERE z.zone_type='RESERVE' AND b.active=1 AND s.qty>0 AND bt.sku_id=? ORDER BY b.bin_id",
                (sku_row["sku_id"],),
            ):
                candidates.append(r["bin_id"])
            for r in conn.execute(
                "SELECT bin_id FROM v_bin_load WHERE zone_type='RESERVE' AND units=0 ORDER BY bin_id"
            ):
                candidates.append(r["bin_id"])

            rem = qty
            dest_allocs = []
            for cb in candidates:
                room = bin_free_room(conn, cb)
                if room > 0:
                    take = min(rem, room)
                    dest_allocs.append((cb, take))
                    rem -= take
                if rem == 0:
                    break
            if rem > 0:
                return _invalid(f"Not enough free sellable bin capacity for {qty} units of {sku_row['sku_id']} (short {rem}).")

        # Match staged batches FIFO/FEFO against destination allocations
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
    if not raw_items:
        plan = _plan_single_replenish(conn, p)
        if plan["status"] != "ok":
            return plan
        due_at = _default_due(clock, p.get("due_at"))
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

    due_at = _default_due(clock, p.get("due_at"))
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
    if not p.get("target_kind") or not p.get("target_id"):
        return _needs(["target_kind", "target_id"], "Specify target_kind (SKU, BIN, or ZONE) and target_id in WH-01.")
    tkind = str(p["target_kind"]).upper()
    tid = str(p["target_id"]).strip()
    if tid.upper().startswith("WH-02"):
        return _invalid("WH-02 is out of scope for cycle counting (WH-01 only).")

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

    due_at = _default_due(clock, p.get("due_at"))
    warnings: list[str] = []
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
    cnt_id = p.get("cnt_id")
    if cnt_id:
        cnt = conn.execute("SELECT * FROM wms_count WHERE cnt_id=?", (cnt_id,)).fetchone()
    elif p.get("bin_id") and p.get("sku_id"):
        cnt = conn.execute(
            "SELECT * FROM wms_count WHERE bin_id=? AND sku_id=? AND status='COMPLETED' ORDER BY completed_at DESC, cnt_id DESC LIMIT 1",
            (p["bin_id"], p["sku_id"]),
        ).fetchone()
    else:
        return _needs(["cnt_id", "reason"], "Provide the verified count ID (or bin_id and sku_id) and adjustment reason.")

    if not cnt or cnt["status"] != "COMPLETED":
        return _invalid("No COMPLETED cycle count found for this adjustment.")
    diff = int(cnt["counted_qty"]) - int(cnt["expected_qty"])
    if diff == 0:
        return _invalid(f"Count {cnt['cnt_id']} has zero variance; no adjustment needed.")
    # Ensure it is the latest COMPLETED count for that (sku_id, bin_id)
    newer = conn.execute(
        "SELECT cnt_id FROM wms_count WHERE bin_id=? AND sku_id=? AND status='COMPLETED' AND (completed_at>? OR (completed_at=? AND cnt_id>?))",
        (cnt["bin_id"], cnt["sku_id"], cnt["completed_at"], cnt["completed_at"], cnt["cnt_id"]),
    ).fetchone()
    if newer:
        return _invalid(f"Count {cnt['cnt_id']} was superseded by newer count {newer['cnt_id']}.")

    dup = conn.execute("SELECT adj_id FROM wms_adjustment_request WHERE cnt_id=? AND status='PENDING'", (cnt["cnt_id"],)).fetchone()
    if dup:
        return _conflict(f"Open adjustment request {dup['adj_id']} already exists for count {cnt['cnt_id']}.", existing_ref=dup["adj_id"])

    # Stale count check: verify bin balance has not changed since count expected_qty
    cur_bin_qty = int(conn.execute("SELECT COALESCE(SUM(qty),0) FROM wms_stock WHERE bin_id=?", (cnt["bin_id"],)).fetchone()[0])
    if cur_bin_qty != int(cnt["expected_qty"]):
        return _invalid(f"Count {cnt['cnt_id']} is stale (expected {cnt['expected_qty']}, current bin qty {cur_bin_qty}). Run a fresh cycle count (ACT-17) first.")

    batches_in_bin = conn.execute(
        "SELECT s.batch_id, s.qty FROM wms_stock s WHERE s.bin_id=? AND s.qty>0 ORDER BY s.batch_id",
        (cnt["bin_id"],),
    ).fetchall()

    raw_changes = p.get("batch_changes")
    if not raw_changes:
        if p.get("batch_id"):
            raw_changes = [{"batch_id": p["batch_id"], "qty_change": diff}]
        elif len(batches_in_bin) == 1:
            raw_changes = [{"batch_id": batches_in_bin[0]["batch_id"], "qty_change": diff}]
        else:
            return _needs(
                ["batch_changes"],
                f"Bin {cnt['bin_id']} holds multiple batches {[dict(b) for b in batches_in_bin]}. Confirm exact batch_changes summing to {diff}.",
                batches=[dict(b) for b in batches_in_bin],
            )

    if sum(int(x["qty_change"]) for x in raw_changes) != diff:
        return _invalid(f"Sum of batch_changes must equal count variance ({diff}).")

    outgoing, _ = get_committed_outgoing(conn)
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

    reason = p.get("reason") or "Verified cycle count discrepancy"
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

def _prep_act19(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    p = {
        **p,
        "source_bin_id": p.get("source_bin_id") or p.get("source") or p.get("from_loc"),
        "target_bin_id": p.get("target_bin_id") or p.get("target") or p.get("to_loc"),
    }
    missing = [k for k in ("request_type", "batch_id", "source_bin_id", "qty", "reason") if not p.get(k)]
    if missing:
        return _needs(missing, f"Missing quarantine/disposal fields: {', '.join(missing)}.")
    req_type = str(p["request_type"]).upper()
    reason = str(p["reason"]).upper()
    if req_type not in ("QUARANTINE", "DISPOSAL"):
        return _invalid("request_type must be QUARANTINE or DISPOSAL.")
    if reason not in ("EXPIRED", "DAMAGED", "QUALITY_FAIL", "OTHER"):
        return _invalid("reason must be EXPIRED, DAMAGED, QUALITY_FAIL, or OTHER.")
    if reason == "DAMAGED" and not p.get("note"):
        return _needs(["note"], "Reason DAMAGED requires a descriptive note.")

    qty = int(p["qty"])
    if qty <= 0:
        return _invalid("Quantity must be positive.")

    batch = conn.execute("SELECT * FROM wms_batch WHERE batch_id=?", (p["batch_id"],)).fetchone()
    if not batch:
        return _invalid(f"Batch {p['batch_id']} not found.")
    if reason == "EXPIRED":
        if not batch["expiry_date"] or batch["expiry_date"] >= clock.business_date():
            return _invalid(f"Batch {batch['batch_id']} is NOT expired as of {clock.business_date()} (expiry: {batch['expiry_date']}).")

    st = conn.execute("SELECT qty FROM wms_stock WHERE batch_id=? AND bin_id=?", (batch["batch_id"], p["source_bin_id"])).fetchone()
    if not st or st["qty"] < qty:
        return _invalid(f"Source bin {p['source_bin_id']} does not hold {qty} units of {batch['batch_id']}.")

    dup = conn.execute(
        "SELECT qdr_id FROM wms_disposal_request WHERE bin_id=? AND batch_id=? AND request_type=? AND status='PENDING'",
        (p["source_bin_id"], batch["batch_id"], req_type),
    ).fetchone()
    if dup:
        return _conflict(f"Pending {req_type} request {dup['qdr_id']} already exists for {batch['batch_id']} in {p['source_bin_id']}.", existing_ref=dup["qdr_id"])

    # Check outgoing claims & warn if open/committed orders need this SKU
    outgoing, _ = get_committed_outgoing(conn)
    free_here = int(st["qty"]) - outgoing.get((p["source_bin_id"], batch["batch_id"]), 0)
    if free_here < qty:
        return _conflict(f"Only {free_here} units of {batch['batch_id']} in {p['source_bin_id']} are uncommitted (active tasks/picks protect the rest).")

    target_ztype = "QUARANTINE" if req_type == "QUARANTINE" else "DAMAGED"
    target_bin = p.get("target_bin_id")
    if target_bin:
        tb = conn.execute("SELECT z.zone_type FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.bin_id=? AND b.active=1", (target_bin,)).fetchone()
        if not tb or tb["zone_type"] != target_ztype or bin_free_room(conn, target_bin) < qty:
            return _invalid(f"Target bin {target_bin} is invalid or lacks {qty} free space in {target_ztype}.")
    else:
        cands = conn.execute(
            "SELECT b.bin_id FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code "
            "LEFT JOIN wms_stock s ON s.bin_id=b.bin_id AND s.qty>0 LEFT JOIN wms_batch bt ON bt.batch_id=s.batch_id "
            "WHERE z.zone_type=? AND b.active=1 GROUP BY b.bin_id "
            "HAVING COUNT(DISTINCT bt.sku_id)=0 OR MAX(bt.sku_id)=? ORDER BY b.bin_id",
            (target_ztype, batch["sku_id"]),
        ).fetchall()
        target_bin = next((c["bin_id"] for c in cands if bin_free_room(conn, c["bin_id"]) >= qty), None)
        if not target_bin:
            return _invalid(f"No {target_ztype} bin has {qty} free space (zone may be full).")

    warnings: list[str] = []
    open_orders = [r[0] for r in conn.execute("SELECT DISTINCT o.order_id FROM erp_order o JOIN erp_order_line l ON l.order_id=o.order_id WHERE l.sku_id=? AND o.status NOT IN ('DISPATCHED','CANCELLED')", (batch["sku_id"],))]
    if open_orders:
        warnings.append(f"Open orders exist for {batch['sku_id']}: {', '.join(open_orders[:5])}.")

    payload = {
        "request_type": req_type, "batch_id": batch["batch_id"], "sku_id": batch["sku_id"],
        "source_bin_id": p["source_bin_id"], "qty": qty, "reason": reason,
        "note": p.get("note") or "", "target_bin_id": target_bin,
    }
    return _ready(
        payload, {**payload, "ic_id": _inventory_controller_id(conn, clock)},
        f"Request {req_type} of {qty} x {batch['batch_id']} ({batch['sku_id']}) from {p['source_bin_id']} to {target_bin} ({reason}).",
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

def _normalize_wh_or_zone_loc(conn: sqlite3.Connection, loc: str) -> tuple[str, str | None]:
    """Normalize 'backup warehouse' -> 'WH-02', or resolve a WH-01 zone name/code if loc is not a bin_id."""
    s = loc.strip()
    low = s.lower()
    if low in ("wh-02", "wh02", "wh 02", "backup warehouse", "backup"):
        return "WH-02", None
    if conn.execute("SELECT 1 FROM wms_bin WHERE bin_id=?", (s,)).fetchone():
        return s, None
    z = conn.execute(
        "SELECT zone_code FROM wms_zone WHERE wh_id='WH-01' AND (UPPER(zone_code)=UPPER(?) OR LOWER(name)=LOWER(?))",
        (s, s),
    ).fetchone()
    if not z:
        z = conn.execute(
            "SELECT zone_code FROM wms_zone WHERE wh_id='WH-01' AND LOWER(name) LIKE ? ORDER BY zone_code ASC LIMIT 1",
            (f"%{low}%",),
        ).fetchone()
    return (s, z["zone_code"]) if z else (s, None)


def _prep_act20(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    src_val = p.get("source") or p.get("from_loc") or p.get("source_bin_id")
    dst_val = p.get("target") or p.get("to_loc") or p.get("target_bin_id") or p.get("pick_bin_id")
    p = {**p, "from_loc": src_val, "to_loc": dst_val}
    missing = [k for k in ("sku_id", "qty", "from_loc", "to_loc") if not p.get(k)]
    if missing:
        friendly = {"sku_id": "product", "qty": "quantity", "from_loc": "source location", "to_loc": "target location"}
        return _needs(missing, f"Missing transfer details: {', '.join(friendly.get(m, m) for m in missing)}.")
    sku_row = _resolve_sku(conn, p["sku_id"])
    if not sku_row:
        return _invalid(f"SKU '{p['sku_id']}' not found.")
    qty = int(p["qty"])
    if qty <= 0:
        return _invalid("Transfer quantity must be positive.")

    src, src_zone = _normalize_wh_or_zone_loc(conn, str(p["from_loc"]))
    dst, dst_zone = _normalize_wh_or_zone_loc(conn, str(p["to_loc"]))
    batch_id = p.get("batch_id")

    reserved_src_used: dict[tuple[str, str], int] = p.get("_reserved_src_used") or {}
    reserved_dst_sku: dict[str, str] = p.get("_reserved_dst_sku") or {}
    reserved_dst_used: dict[str, int] = p.get("_reserved_dst_used") or {}
    reserved_trf_triples: set[tuple[str, str, str]] = p.get("_reserved_trf_triples") or set()

    if src_zone:
        zone_bins = {
            r["bin_id"]
            for r in conn.execute("SELECT bin_id FROM wms_bin WHERE zone_code=? AND active=1", (src_zone,)).fetchall()
        }
        cand_rows = []
        avail_rows = []
        for r in eligible_stock_rows(conn, sku_row["sku_id"]):
            if r["bin_id"] not in zone_bins or (batch_id and r["batch_id"] != batch_id):
                continue
            rem = int(r["free_qty"]) - reserved_src_used.get((r["bin_id"], r["batch_id"]), 0)
            if rem > 0:
                avail_rows.append((r["bin_id"], r["batch_id"], rem))
            if rem >= qty:
                cand_rows.append(r)
        if not cand_rows:
            total_free = sum(q for _, _, q in avail_rows)
            avail_txt = ", ".join(f"{b}: {q}" for b, _, q in avail_rows[:5]) or "none"
            if total_free < qty:
                return _invalid(
                    f"Zone {src_zone} only has {total_free} free usable units of {sku_row['name']} (requested {qty}; available per bin: {avail_txt})."
                )
            return _invalid(
                f"Zone {src_zone} does not have a single bin/batch with {qty} free usable units of {sku_row['name']} (total free: {total_free}; per bin: {avail_txt})."
            )
        src = cand_rows[0]["bin_id"]
        if not batch_id:
            batch_id = cand_rows[0]["batch_id"]

    if dst_zone:
        z_bins = conn.execute(
            "SELECT l.bin_id, l.home_sku_id, l.units, l.free_units, z.zone_type "
            "FROM v_bin_load l JOIN wms_zone z ON z.zone_code=l.zone_code "
            "WHERE l.zone_code=? AND z.zone_type IN ('PICK','RESERVE') "
            "ORDER BY l.bin_id ASC",
            (dst_zone,),
        ).fetchall()
        if not z_bins:
            return _invalid(f"Destination zone {dst_zone} has no sellable PICK/RESERVE bins.")
        chosen_dst = None
        for b in z_bins:
            rem_dst = int(b["free_units"]) - reserved_dst_used.get(b["bin_id"], 0)
            claimed_sku = reserved_dst_sku.get(b["bin_id"])
            if b["bin_id"] == src or rem_dst < qty or (claimed_sku and claimed_sku != sku_row["sku_id"]):
                continue
            if (src, b["bin_id"], sku_row["sku_id"]) in reserved_trf_triples:
                continue
            if b["home_sku_id"] and b["home_sku_id"] != sku_row["sku_id"]:
                continue
            same_sku = conn.execute(
                "SELECT 1 FROM wms_stock s JOIN wms_batch bt ON bt.batch_id=s.batch_id "
                "WHERE s.bin_id=? AND s.qty>0 AND bt.sku_id=?",
                (b["bin_id"], sku_row["sku_id"]),
            ).fetchone()
            if same_sku or b["home_sku_id"] == sku_row["sku_id"] or claimed_sku == sku_row["sku_id"]:
                chosen_dst = b["bin_id"]
                break
        if not chosen_dst:
            for b in z_bins:
                rem_dst = int(b["free_units"]) - reserved_dst_used.get(b["bin_id"], 0)
                claimed_sku = reserved_dst_sku.get(b["bin_id"])
                if b["bin_id"] == src or rem_dst < qty or b["units"] != 0 or claimed_sku:
                    continue
                if (src, b["bin_id"], sku_row["sku_id"]) in reserved_trf_triples:
                    continue
                if b["home_sku_id"] and b["home_sku_id"] != sku_row["sku_id"]:
                    continue
                chosen_dst = b["bin_id"]
                break
        if not chosen_dst:
            return _invalid(f"No compatible bin in {dst_zone} has {qty} free capacity for {sku_row['name']}.")
        dst = chosen_dst

    if src == dst:
        return _invalid("Source and destination must differ.")
    if src != "WH-02" and dst != "WH-02":
        # Both must be WH-01 bins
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

    if dst != "WH-02":
        d_info = conn.execute("SELECT b.home_sku_id, z.zone_type FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.bin_id=? AND b.active=1", (dst,)).fetchone()
        if not d_info or d_info["zone_type"] not in ("PICK", "RESERVE"):
            return _invalid(f"Destination {dst} is not a sellable PICK/RESERVE bin. For quarantine/disposal use ACT-19.")
        if d_info["home_sku_id"] and d_info["home_sku_id"] != sku_row["sku_id"]:
            return _invalid(f"Destination {dst} is home bin for {d_info['home_sku_id']}.")
        other = conn.execute("SELECT 1 FROM wms_stock s JOIN wms_batch bt ON bt.batch_id=s.batch_id WHERE s.bin_id=? AND s.qty>0 AND bt.sku_id<>?", (dst, sku_row["sku_id"])).fetchone()
        if other:
            return _invalid(f"Destination {dst} already holds a different SKU.")
        if bin_free_room(conn, dst) - reserved_dst_used.get(dst, 0) < qty:
            return _invalid(f"Destination {dst} lacks {qty} free capacity (has {bin_free_room(conn, dst) - reserved_dst_used.get(dst, 0)}).")

    dup = conn.execute("SELECT trf_id FROM wms_transfer_request WHERE from_loc=? AND to_loc=? AND sku_id=? AND status='PENDING'", (src, dst, sku_row["sku_id"])).fetchone()
    if dup:
        return _conflict(f"Pending transfer {dup['trf_id']} already exists for {sku_row['sku_id']} ({src} -> {dst}).", existing_ref=dup["trf_id"])

    if trf_type == "FROM_WH02":
        _, wh2_out = get_committed_outgoing(conn)
        w2_qty = int(conn.execute("SELECT COALESCE(qty,0) FROM wms_wh2_stock WHERE sku_id=?", (sku_row["sku_id"],)).fetchone()[0]) - wh2_out.get(sku_row["sku_id"], 0)
        if w2_qty < qty:
            return _invalid(f"WH-02 only has {w2_qty} free units of {sku_row['sku_id']}.")
        batch_id = None
    else:
        rows = [
            {**r, "rem_qty": int(r["free_qty"]) - reserved_src_used.get((src, r["batch_id"]), 0)}
            for r in eligible_stock_rows(conn, sku_row["sku_id"])
            if r["bin_id"] == src and (not batch_id or r["batch_id"] == batch_id)
        ]
        rows = [r for r in rows if r["rem_qty"] > 0]
        if not rows or sum(r["rem_qty"] for r in rows) < qty:
            return _invalid(f"Source {src} lacks {qty} free usable units of {sku_row['sku_id']}.")
        if not batch_id:
            if rows[0]["rem_qty"] < qty:
                return _invalid(f"Single batch {rows[0]['batch_id']} in {src} only has {rows[0]['rem_qty']} free; specify batch_id or split.")
            batch_id = rows[0]["batch_id"]

    payload = {"transfer_type": trf_type, "sku_id": sku_row["sku_id"], "batch_id": batch_id, "qty": qty, "from_loc": src, "to_loc": dst}
    return _ready(
        payload, {**payload, "ic_id": _inventory_controller_id(conn, clock)},
        f"Request {trf_type} transfer of {qty} x {sku_row['name']} from {src} to {dst}.",
        ["Create pending transfer request (stock moves once completed)", "Notify inventory controller"],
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
    if not p.get("order_id"):
        return _needs(["order_id"], "Specify which outbound order_id to pick.")
    order = conn.execute("SELECT * FROM erp_order WHERE order_id=?", (p["order_id"],)).fetchone()
    if not order:
        return _invalid(f"Order {p['order_id']} not found.")
    if order["status"] not in ("OPEN", "PICKING"):
        return _invalid(f"Order {order['order_id']} is {order['status']} (must be OPEN or partially PICKING).")

    dup = conn.execute(
        "SELECT task_id FROM task_task WHERE task_type='PICK' AND target_key=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')",
        (order["order_id"],),
    ).fetchone()
    if dup:
        return _conflict(f"Order {order['order_id']} already has active picking task {dup['task_id']}.", existing_ref=dup["task_id"])

    due_at = _default_due(clock, p.get("due_at"))
    warnings: list[str] = []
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
    missing = [k for k in ("order_id", "new_priority", "reason") if not p.get(k)]
    if missing:
        return _needs(missing, f"Missing reprioritisation fields: {', '.join(missing)}.")
    new_p = str(p["new_priority"]).upper()
    if new_p not in ("LOW", "NORMAL", "HIGH", "URGENT"):
        return _invalid("new_priority must be LOW, NORMAL, HIGH, or URGENT.")
    order = conn.execute("SELECT * FROM erp_order WHERE order_id=?", (p["order_id"],)).fetchone()
    if not order:
        return _invalid(f"Order {p['order_id']} not found.")
    if order["status"] not in ("OPEN", "PICKING"):
        return _invalid(f"Order {order['order_id']} is already {order['status']} (must be OPEN or PICKING).")
    if order["priority"] == new_p:
        return _invalid(f"No change: order {order['order_id']} is already {new_p}.")

    picker_row = conn.execute(
        "SELECT task_id, owner_id FROM task_task WHERE task_type='PICK' AND linked_ref=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED') LIMIT 1",
        (order["order_id"],),
    ).fetchone()
    payload = {"order_id": order["order_id"], "new_priority": new_p, "reason": p["reason"]}
    return _ready(
        payload, {**payload, "old_priority": order["priority"], "picker_id": picker_row["owner_id"] if picker_row else None, "pick_task_id": picker_row["task_id"] if picker_row else None},
        f"Change priority of {order['order_id']} from {order['priority']} to {new_p} ({p['reason']}).",
        ["Update erp_order.priority", "Insert erp_reprioritisation record"] + (["Notify assigned picker"] if picker_row else []),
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
    if not p.get("order_id"):
        return _needs(["order_id"], "Specify which PICKED order_id to pack.")
    order = conn.execute("SELECT * FROM erp_order WHERE order_id=?", (p["order_id"],)).fetchone()
    if not order:
        return _invalid(f"Order {p['order_id']} not found.")
    if order["status"] != "PICKED":
        return _invalid(f"Order {order['order_id']} is {order['status']} (must be fully PICKED before packing).")
    dup = conn.execute("SELECT task_id FROM task_task WHERE task_type='PACK_VERIFY' AND target_key=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')", (order["order_id"],)).fetchone()
    if dup:
        return _conflict(f"Order {order['order_id']} already has open packing task {dup['task_id']}.", existing_ref=dup["task_id"])

    due_at = _default_due(clock, p.get("due_at"))
    warnings: list[str] = []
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
    if not p.get("order_id"):
        return _needs(["order_id"], "Please tell me which packed customer order you want to dispatch.")

    order = conn.execute("SELECT * FROM erp_order WHERE order_id=?", (p["order_id"],)).fetchone()
    if not order:
        return _invalid("That customer order could not be found.")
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

    if p.get("dock_id"):
        dock = conn.execute("SELECT * FROM tms_dock WHERE dock_id=? AND active=1", (p["dock_id"],)).fetchone()
        if not dock or dock["direction"] != "OUTBOUND":
            return _invalid("Selected dock is not an active outbound dock.")
    else:
        dock = None

    if p.get("carrier_id"):
        car = conn.execute("SELECT * FROM tms_contact WHERE contact_id=? AND kind='CARRIER'", (p["carrier_id"],)).fetchone()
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

    if p.get("start_at"):
        start_dt = parse_iso(p["start_at"])
        end_dt = parse_iso(p["end_at"]) if p.get("end_at") else start_dt + timedelta(minutes=duration_min)
        settings = get_settings_map(conn)
        slot_err = validate_operating_slot(start_dt, end_dt, clock.now(), settings)
        if slot_err:
            return _invalid(slot_err)
        if dock is None:
            dock, _, _, _ = _find_free_dock_slot(conn, clock, "OUTBOUND", None, start_dt, duration_min)
            if dock is None:
                return _conflict("No outbound dock is free at that time. Would you like me to suggest the next open slot?")
            auto_picked.append("free outbound dock")
    else:
        # Aim to finish before order cutoff when possible; otherwise earliest valid free slot
        pref_start: datetime | None = None
        if order["cutoff_at"]:
            cutoff_dt = parse_iso(order["cutoff_at"])
            candidate = cutoff_dt - timedelta(minutes=duration_min)
            if candidate > clock.now() + timedelta(minutes=5):
                pref_start = candidate
        dock, start_dt, end_dt, _ = _find_free_dock_slot(
            conn, clock, "OUTBOUND", dock["dock_id"] if dock else None, pref_start, duration_min
        )
        if dock is None or start_dt is None or end_dt is None:
            return _conflict("No free outbound dock slot is available within the next 12 operating hours.")
        if not p.get("dock_id"):
            auto_picked.append("free outbound dock")
        auto_picked.append("time slot")
        if not p.get("duration_min") and not p.get("end_at"):
            auto_picked.append(f"default duration ({duration_min} min)")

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
    missing = [k for k in ("order_id", "carrier_id", "reference_no") if not p.get(k)]
    if missing:
        return _needs(missing, f"Missing handover fields: {', '.join(missing)}.")

    order = conn.execute("SELECT * FROM erp_order WHERE order_id=?", (p["order_id"],)).fetchone()
    if not order:
        return _invalid(f"Order {p['order_id']} not found.")
    if order["status"] not in ("PACKED", "LOADED"):
        return _invalid(f"Order {order['order_id']} is {order['status']} (must be PACKED or LOADED).")

    dup_hov = conn.execute("SELECT hov_id FROM tms_handover WHERE order_id=?", (order["order_id"],)).fetchone()
    if dup_hov:
        return _conflict(f"Order {order['order_id']} already has handover {dup_hov['hov_id']}.", existing_ref=dup_hov["hov_id"])
    dup_ref = conn.execute("SELECT hov_id FROM tms_handover WHERE reference_no=?", (p["reference_no"],)).fetchone()
    if dup_ref:
        return _conflict(f"Handover reference '{p['reference_no']}' already used by {dup_ref['hov_id']}.", existing_ref=dup_ref["hov_id"])

    car = conn.execute("SELECT * FROM tms_contact WHERE contact_id=? AND kind='CARRIER'", (p["carrier_id"],)).fetchone()
    if not car:
        return _invalid(f"Carrier {p['carrier_id']} not found.")
    slot = conn.execute("SELECT * FROM tms_dispatch_slot WHERE order_id=? AND status IN ('BOOKED','COMPLETED')", (order["order_id"],)).fetchone()
    if slot and slot["carrier_id"] != car["contact_id"]:
        return _invalid(f"Carrier {car['contact_id']} does not match booked slot carrier {slot['carrier_id']}.")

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

    payload = {"order_id": order["order_id"], "carrier_id": car["contact_id"], "reference_no": p["reference_no"]}
    return _ready(
        payload, {**payload, "commits": [dict(c) for c in commits]},
        f"Record shipment handover for {order['order_id']} with {car['name']} (ref {p['reference_no']}), deducting {sum(c['qty'] for c in commits)} picked units.",
        ["Create tms_handover", "Mark order DISPATCHED", "Deduct committed stock + write DISPATCH ledger rows (no notification)"],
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
    if not p.get("return_id"):
        return _needs(["return_id"], "Specify which return_id to inspect.")
    rtn = conn.execute("SELECT * FROM wms_return WHERE rtn_id=?", (p["return_id"],)).fetchone()
    if not rtn:
        return _invalid(f"Return {p['return_id']} not found.")
    if rtn["status"] != "RECEIVED":
        return _invalid(f"Return {rtn['rtn_id']} is already {rtn['status']}.")
    qty = int(p.get("qty") or rtn["qty"])
    if qty <= 0 or qty > int(rtn["qty"]):
        return _invalid(f"Inspection quantity ({qty}) must be between 1 and {rtn['qty']}.")
    dup = conn.execute("SELECT task_id FROM task_task WHERE task_type='RETURN_INSPECTION' AND target_key=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')", (rtn["rtn_id"],)).fetchone()
    if dup:
        return _conflict(f"Return {rtn['rtn_id']} already has open inspection task {dup['task_id']}.", existing_ref=dup["task_id"])

    due_at = _default_due(clock, p.get("due_at"))
    warnings: list[str] = []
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
    mode = str(p.get("mode") or "").upper()
    if mode not in ("COVERAGE", "REASSIGN"):
        return _needs(["mode"], "Specify mode: COVERAGE (request extra shift headcount) or REASSIGN (move open tasks to another eligible staff member).")

    if mode == "COVERAGE":
        missing = [k for k in ("shift_code", "skill", "headcount", "reason") if not p.get(k)]
        if missing:
            return _needs(missing, f"Missing coverage request fields: {', '.join(missing)}.")
        work_date = p.get("work_date") or clock.business_date()
        sc = str(p["shift_code"]).upper()
        sk = str(p["skill"]).upper()
        hc = int(p["headcount"])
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
        payload = {"mode": "COVERAGE", "work_date": work_date, "shift_code": sc, "skill": sk, "headcount": hc, "reason": p["reason"]}
        return _ready(
            payload, {**payload, "supervisor_id": sup},
            f"Request +{hc} {sk} coverage for {sc} shift on {work_date} ({p['reason']}).",
            ["Create PENDING hr_coverage_request", f"Notify supervisor {sup}"],
        )

    # mode == "REASSIGN"
    task_ids = p.get("task_ids") or ([p["task_id"]] if p.get("task_id") else [])
    if not task_ids or not p.get("new_owner"):
        return _needs([k for k, v in [("task_ids", task_ids), ("new_owner", p.get("new_owner"))] if not v], "Specify task_ids and new_owner to reassign.")
    tasks = []
    warnings: list[str] = []
    chosen_staff = None
    for tid in task_ids:
        t = conn.execute("SELECT t.*, r.skill FROM task_task t JOIN task_type_ref r ON r.task_type=t.task_type WHERE t.task_id=?", (tid,)).fetchone()
        if not t:
            return _invalid(f"Task {tid} not found.")
        if t["status"] not in ("OPEN", "IN_PROGRESS", "BLOCKED"):
            return _invalid(f"Task {tid} is {t['status']}; only open tasks can be reassigned.")
        st, err = _resolve_staff_for_action(conn, clock, p["new_owner"], t["skill"], t["due_at"], warnings)
        if err:
            return err
        chosen_staff = st
        tasks.append(dict(t))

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
    missing = [k for k in ("ticket_type", "target_kind", "target_id", "severity", "description") if not p.get(k)]
    if missing:
        return _needs(missing, f"Missing ticket fields: {', '.join(missing)}.")
    ttype = str(p["ticket_type"]).upper()
    tkind = str(p["target_kind"]).upper()
    sev = str(p["severity"]).upper()
    tid = str(p["target_id"]).strip()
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

    warnings: list[str] = []
    if p.get("owner"):
        st, err = _resolve_staff_for_action(conn, clock, p["owner"], "SUPERVISION", clock.now_iso(), warnings)
        if err:
            return err
        owner_id, owner_name = st["staff_id"], st["full_name"]
    else:
        owner_id = _supervisor_id(conn, clock)
        owner_name = conn.execute("SELECT full_name FROM hr_staff WHERE staff_id=?", (owner_id,)).fetchone()["full_name"]

    payload = {"ticket_type": ttype, "target_kind": tkind, "target_id": tid, "severity": sev, "description": p["description"], "owner": owner_id}
    return _ready(
        payload, {**payload, "owner_name": owner_name},
        f"Raise {sev} {ttype} ticket on {tkind} {tid} assigned to {owner_name}: {p['description']}",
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

def _prep_act29(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    ref = p.get("entity_ref")
    op = str(p.get("operation") or "").upper()
    if not ref or op not in ("UPDATE", "ESCALATE", "CLOSE"):
        return _needs(["entity_ref", "operation"], "Specify entity_ref (TSK-/TKT-/ADJ-/QDR-/TRF-/COV-) and operation (UPDATE, ESCALATE, or CLOSE).")

    prefix = ref.split("-")[0]
    now_iso = clock.now_iso()
    note = p.get("note")
    if op == "CLOSE" and not note:
        return _needs(["note"], f"Closing {ref} requires a closing note (AC-1 / ACT-29).")

    # --- Task Desk Tasks (TSK-) ---
    if prefix == "TSK":
        t = conn.execute("SELECT t.*, r.skill FROM task_task t JOIN task_type_ref r ON r.task_type=t.task_type WHERE t.task_id=?", (ref,)).fetchone()
        if not t:
            return _invalid(f"Task {ref} not found.")
        if t["status"] in ("DONE", "CANCELLED"):
            return _conflict(f"Task {ref} is already {t['status']}.", existing_ref=ref)

        if op == "UPDATE":
            new_owner = t["owner_id"]
            warnings: list[str] = []
            if p.get("new_owner"):
                st, err = _resolve_staff_for_action(conn, clock, p["new_owner"], t["skill"], t["due_at"], warnings)
                if err:
                    return err
                new_owner = st["staff_id"]
            new_status = str(p.get("new_status") or t["status"]).upper()
            if new_status not in ("OPEN", "IN_PROGRESS", "BLOCKED"):
                return _invalid("For UPDATE, status must be OPEN, IN_PROGRESS, or BLOCKED (use CLOSE to finish).")
            payload = {"entity_ref": ref, "operation": "UPDATE", "note": note or "Status/owner update", "new_status": new_status, "new_owner": new_owner}
            return _ready(payload, {**payload, "kind": "TSK", "old_status": t["status"], "old_owner": t["owner_id"]}, f"Update {ref}: status {t['status']}->{new_status}, owner {new_owner}.", ["Update task & append task_history"], warnings)

        if op == "ESCALATE":
            sup = _supervisor_id(conn, clock)
            payload = {"entity_ref": ref, "operation": "ESCALATE", "note": note or "Escalated by manager"}
            return _ready(payload, {**payload, "kind": "TSK", "old_owner": t["owner_id"], "old_status": t["status"], "supervisor_id": sup}, f"Escalate {ref} to URGENT and notify supervisor ({sup}) and owner ({t['owner_id']}).", ["Set task priority=URGENT, owner=supervisor", "Notify supervisor and original owner"])

        # CLOSE completion paths by task_type
        ttype = t["task_type"]
        extra: dict[str, Any] = {}
        effects = [f"Close {ref} -> DONE + task_history (no notification)"]

        if ttype == "UNLOADING_RECEIPT":
            dlv_lines = conn.execute("SELECT * FROM tms_delivery_line WHERE delivery_id=? ORDER BY line_no", (t["linked_ref"],)).fetchall()
            rec_in = p.get("received_lines")
            if not rec_in:
                return _needs(["received_lines"], f"Closing unloading {ref} requires received_lines (e.g. [{{'line_no': 1, 'received_qty': ...}}]).")
            by_lno = {int(x["line_no"]): int(x["received_qty"]) for x in rec_in}
            allocs = []
            stg_bins = [r["bin_id"] for r in conn.execute("SELECT bin_id FROM v_bin_load WHERE zone_type='STAGING' ORDER BY bin_id")]
            for l in dlv_lines:
                rq = by_lno.get(int(l["line_no"]))
                if rq is None or rq < 0:
                    return _invalid(f"Provide valid non-negative received_qty for line {l['line_no']}.")
                if rq > 0:
                    sb = next((b for b in stg_bins if bin_free_room(conn, b) >= rq and not conn.execute("SELECT 1 FROM wms_stock s JOIN wms_batch bt ON bt.batch_id=s.batch_id WHERE s.bin_id=? AND s.qty>0 AND bt.sku_id<>?", (b, l["sku_id"])).fetchone()), None)
                    if not sb:
                        return _invalid(f"No STAGING bin with {rq} free room for {l['sku_id']}.")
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
            counted_in = p.get("counted_bins")
            if not counted_in:
                return _needs(["counted_bins"], f"Closing cycle count {ref} requires counted_bins ([{{'bin_id': ..., 'counted_qty': ...}}]) for {[c['bin_id'] for c in planned_cnts]}.")
            by_bin = {x["bin_id"]: int(x["counted_qty"]) for x in counted_in}
            updates = []
            for c in planned_cnts:
                if c["bin_id"] not in by_bin or by_bin[c["bin_id"]] < 0:
                    return _invalid(f"Provide non-negative counted_qty for bin {c['bin_id']}.")
                updates.append({"cnt_id": c["cnt_id"], "bin_id": c["bin_id"], "counted_qty": by_bin[c["bin_id"]]})
            extra = {"updates": updates}
            effects.append("Complete wms_count records (no stock movement)")

        elif ttype == "QUALITY_INSPECTION":
            res = str(p.get("result") or "").upper()
            if res not in ("PASS", "FAIL"):
                return _needs(["result"], f"Closing QC inspection {ref} requires result: PASS or FAIL.")
            extra = {"result": res, "batch_id": t["linked_ref"]}
            effects.append(f"Record QC {res} on batch {t['linked_ref']}")

        elif ttype == "PICK":
            order = conn.execute("SELECT * FROM erp_order WHERE order_id=?", (t["linked_ref"],)).fetchone()
            ol_rows = conn.execute("SELECT line_no, sku_id, qty FROM erp_order_line WHERE order_id=? ORDER BY line_no", (t["linked_ref"],)).fetchall()
            picked_in = p.get("picked_lines")
            if not picked_in:
                return _needs(["picked_lines"], f"Closing pick {ref} requires actual picked_lines ([{{'line_no': 1, 'batch_id': ..., 'source_bin_id': ..., 'qty': ...}}]).")
            validated_picks = []
            line_targets = {int(l["line_no"]): (l["sku_id"], int(l["qty"])) for l in ol_rows}
            already_by_line = {
                int(l["line_no"]): int(conn.execute("SELECT COALESCE(SUM(qty),0) FROM wms_pick_commitment WHERE order_id=? AND line_no=? AND status='ACTIVE'", (t["linked_ref"], l["line_no"])).fetchone()[0])
                for l in ol_rows
            }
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
            outcome = str(p.get("outcome") or "").upper()
            if outcome not in ("RESTOCK", "DAMAGED"):
                return _needs(["outcome"], f"Closing return inspection {ref} requires outcome RESTOCK (with destination_bin_id) or DAMAGED.")
            rtn = conn.execute("SELECT * FROM wms_return WHERE rtn_id=?", (t["linked_ref"],)).fetchone()
            ret_stock = conn.execute(
                "SELECT s.bin_id, s.qty FROM wms_stock s JOIN wms_bin b ON b.bin_id=s.bin_id JOIN wms_zone z ON z.zone_code=b.zone_code "
                "WHERE s.batch_id=? AND z.zone_type='RETURNS' AND s.qty>=?",
                (rtn["batch_id"], int(t["work_units"])),
            ).fetchone()
            if outcome == "RESTOCK":
                dst = p.get("destination_bin_id")
                if not dst:
                    return _needs(["destination_bin_id"], "Outcome RESTOCK requires destination_bin_id in PICK or RESERVE.")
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

        payload = {k: v for k, v in p.items() if k in ("entity_ref", "operation", "note", "received_lines", "counted_bins", "result", "picked_lines", "outcome", "destination_bin_id")}
        return _ready(payload, {**payload, "kind": "TSK", "task_type": ttype, "old_status": t["status"], "owner_id": t["owner_id"], "extra": extra}, f"Close {ttype} task {ref}.", effects)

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
            return _ready(payload, {**payload, "kind": "TKT", "old_status": tkt["status"], "old_owner": tkt["owner_id"], "supervisor_id": sup}, f"Escalate ticket {ref} to ESCALATED.", ["Set status=ESCALATED", "Notify supervisor & owner"])
        new_st = "CLOSED" if op == "CLOSE" else str(p.get("new_status") or tkt["status"]).upper()
        payload = {"entity_ref": ref, "operation": op, "note": note or "Updated", "new_status": new_st}
        return _ready(payload, {**payload, "kind": "TKT", "old_status": tkt["status"], "old_owner": tkt["owner_id"]}, f"{op} ticket {ref} -> {new_st}.", [f"Update ticket {ref} -> {new_st} + task_history"])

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
        return _ready(payload, {**payload, "kind": "ADJ", "adj": dict(adj), "lines": lines}, f"Fulfil adjustment {ref} ({adj['qty_change']:+d} in {adj['bin_id']}).", ["Apply ADJUSTMENT ledger moves + mark FULFILLED"])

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
        return _ready(payload, {**payload, "kind": "QDR", "qdr": dict(qdr)}, f"Fulfil {qdr['request_type']} {ref}: move {qdr['qty']} {qdr['batch_id']} -> {qdr['target_bin_id']}.", [f"Move stock & write {qdr['request_type']} ledger + mark FULFILLED"])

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
        return _ready(payload, {**payload, "kind": "TRF", "trf": dict(trf)}, f"Fulfil transfer {ref} ({trf['transfer_type']}: {trf['qty']} {trf['sku_id']} {trf['from_loc']}->{trf['to_loc']}).", ["Move stock + write transfer ledger + mark FULFILLED"])

    if prefix == "COV":
        cov = conn.execute("SELECT * FROM hr_coverage_request WHERE cov_id=?", (ref,)).fetchone()
        if not cov or cov["status"] != "PENDING":
            return _conflict(f"Coverage request {ref} not found or already closed.", existing_ref=ref)
        outcome = str(p.get("outcome") or "FULFILLED").upper()
        if outcome not in ("FULFILLED", "REJECTED"):
            return _invalid("Coverage close outcome must be FULFILLED or REJECTED.")
        payload = {"entity_ref": ref, "operation": "CLOSE", "note": note, "outcome": outcome}
        return _ready(payload, {**payload, "kind": "COV"}, f"Close coverage request {ref} -> {outcome}.", [f"Mark {ref} {outcome}"])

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
    settings = get_settings_map(conn)
    rec_id = p.get("recipient_id") or settings.get("ops_manager_contact", "OPS-01")
    contact = conn.execute("SELECT * FROM tms_contact WHERE contact_id=?", (rec_id,)).fetchone()
    if not contact or not contact["email"]:
        return _invalid(f"Recipient {rec_id} not found or lacks an email address.")
    rep_date = p.get("report_date") or clock.business_date()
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

    subject = f"Warehouse Daily Summary — {rep_date}"
    body = (
        f"Daily Performance Summary ({rep_date}) as of {clock.now_iso()}\n"
        f"- Plan vs Actual: {i2['items']}\n"
        f"- Low Stock / Pick Bins: {i4['metrics']['flagged_count']} flagged SKUs, {i4['metrics']['low_pick_bins']} low pick bins\n"
        f"- Picking Performance: team={i8['metrics']['team']}\n"
        f"- Top Operational Risks: {len(i10['items'])} item(s)\n"
        f"- Actions committed today: {created_today}"
    )
    payload = {"report_date": rep_date, "recipient_id": rec_id, "resend": resend}
    return _ready(
        payload, {**payload, "subject": subject, "body": body, "dup_key": dup_key},
        f"Send daily summary for {rep_date} to {contact['name']} ({contact['email']}).\n\n{body}",
        ["Write mock DAILY_SUMMARY message to task_outbox (status SENT)"],
    )


def _exec_act30(conn: sqlite3.Connection, clock: Clock, corr_id: str, v: dict) -> tuple[str, dict]:
    msg_id = _notify(conn, clock, corr_id, "DAILY_SUMMARY", v["recipient_id"], v["subject"], v["body"], linked_ref=v["report_date"], purpose="DAILY_SUMMARY", dup_key=v["dup_key"])
    return msg_id, {"recipient_id": v["recipient_id"], "report_date": v["report_date"]}


def _prep_ext01(conn: sqlite3.Connection, clock: Clock, p: dict) -> dict:
    missing = [k for k in ("target_id", "purpose") if not p.get(k)]
    if missing:
        return _needs(missing, f"Missing external message fields: {', '.join(missing)}.")
    tid = str(p["target_id"])
    purpose = str(p["purpose"]).upper()

    dlv = conn.execute("SELECT * FROM tms_delivery WHERE delivery_id=?", (tid,)).fetchone()
    if dlv:
        if dlv["status"] in ("RECEIVED", "CANCELLED"):
            return _invalid(f"Delivery {tid} is already {dlv['status']}.")
        rec_id = p.get("recipient_id") or dlv["supplier_id"]
        facts = f"Delivery {tid} (PO {dlv['po_id']}, status {dlv['status']}, expected {dlv['expected_at'] or 'unscheduled'})"
    else:
        ord_r = conn.execute("SELECT * FROM erp_order WHERE order_id=?", (tid,)).fetchone()
        if not ord_r or ord_r["status"] in ("DISPATCHED", "CANCELLED"):
            return _invalid(f"Target {tid} not found or already closed.")
        rec_id = p.get("recipient_id")
        if not rec_id:
            slot = conn.execute("SELECT carrier_id FROM tms_dispatch_slot WHERE order_id=? AND status='BOOKED'", (tid,)).fetchone()
            rec_id = slot["carrier_id"] if slot else None
        if not rec_id:
            return _needs(["recipient_id"], f"Specify carrier contact_id for order {tid}.")
        facts = f"Order {tid} (status {ord_r['status']}, cutoff {ord_r['cutoff_at'] or 'unset'})"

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

    note = p.get("draft_note") or "Please confirm updated ETA / dock readiness."
    subject = f"{purpose.replace('_', ' ').title()} — {tid}"
    body = f"To: {contact['contact_person'] or contact['name']} ({contact['email']})\nVerified details: {facts}\nMessage: {note}"
    payload = {"target_id": tid, "recipient_id": rec_id, "purpose": purpose, "draft_note": note, "resend": resend}
    return _ready(
        payload, {**payload, "subject": subject, "body": body, "dup_key": dup_key},
        f"Mock external message to {contact['name']} ({contact['email']}):\n{body}",
        ["Write mock EXTERNAL message to task_outbox (nothing sent externally)"],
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

    # Track dock windows reserved by earlier ACT-11/ACT-24 items and source/destination bins reserved by ACT-20 items
    reserved_windows: list[tuple[str, str, str]] = []
    reserved_src_used: dict[tuple[str, str], int] = {}
    reserved_dst_sku: dict[str, str] = {}
    reserved_dst_used: dict[str, int] = {}
    reserved_trf_triples: set[tuple[str, str, str]] = set()

    def _expand_act20_if_split(params: dict[str, Any]) -> list[dict[str, Any]] | None:
        src_val = params.get("source") or params.get("from_loc") or params.get("source_bin_id")
        dst_val = params.get("target") or params.get("to_loc") or params.get("target_bin_id") or params.get("pick_bin_id")
        sku_val = params.get("sku_id")
        raw_qty = params.get("qty")
        if not (src_val and dst_val and sku_val and raw_qty):
            return None
        try:
            need = int(raw_qty)
        except (TypeError, ValueError):
            return None
        if need <= 0:
            return None
        sku_row = _resolve_sku(conn, sku_val)
        _, src_zone = _normalize_wh_or_zone_loc(conn, str(src_val))
        if not sku_row or not src_zone:
            return None
        zone_bins = {
            r["bin_id"]
            for r in conn.execute("SELECT bin_id FROM wms_bin WHERE zone_code=? AND active=1", (src_zone,)).fetchall()
        }
        chunks: list[dict[str, Any]] = []
        remaining = need
        for r in eligible_stock_rows(conn, sku_row["sku_id"]):
            if r["bin_id"] not in zone_bins:
                continue
            avail = int(r["free_qty"]) - reserved_src_used.get((r["bin_id"], r["batch_id"]), 0)
            if avail <= 0:
                continue
            take = min(avail, remaining)
            chunks.append({
                **params,
                "sku_id": sku_row["sku_id"],
                "batch_id": r["batch_id"],
                "qty": take,
                "source": r["bin_id"],
                "target": dst_val,
            })
            remaining -= take
            if remaining == 0:
                break
        return chunks if (chunks and remaining == 0 and len(chunks) > 1) else None

    for idx, item in enumerate(raw_actions, start=1):
        if not isinstance(item, dict):
            skipped_warnings.append(f"Item {idx} skipped: invalid format.")
            continue
        code = str(item.get("action_code") or "").strip().upper()
        params = dict(item.get("params") or {})
        if not code or code == "BATCH" or code not in ACTIONS:
            skipped_warnings.append(
                f"Item {idx} skipped: missing valid action_code (each item must be {{'action_code': 'ACT-XX', 'params': {{...}}}})."
            )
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

            pl = prep["payload"]
            # Prevent intra-batch dock clashes for ACT-11 / ACT-24
            if code in ("ACT-11", "ACT-24") and pl.get("dock_id") and pl.get("start_at") and pl.get("end_at"):
                d_id, s_at, e_at = pl["dock_id"], pl["start_at"], pl["end_at"]
                clash_in_batch = any(rd == d_id and rs < e_at and re > s_at for rd, rs, re in reserved_windows)
                if clash_in_batch:
                    skipped_warnings.append(f"Item {idx} skipped: dock window overlaps another action in this preview.")
                    continue
                reserved_windows.append((d_id, s_at, e_at))
            elif code == "ACT-20":
                if pl.get("from_loc") and pl.get("batch_id"):
                    key_src = (pl["from_loc"], pl["batch_id"])
                    reserved_src_used[key_src] = reserved_src_used.get(key_src, 0) + int(pl["qty"])
                if pl.get("to_loc") and pl["to_loc"] != "WH-02":
                    reserved_dst_sku[pl["to_loc"]] = pl["sku_id"]
                    reserved_dst_used[pl["to_loc"]] = reserved_dst_used.get(pl["to_loc"], 0) + int(pl["qty"])
                if pl.get("from_loc") and pl.get("to_loc") and pl.get("sku_id"):
                    reserved_trf_triples.add((pl["from_loc"], pl["to_loc"], pl["sku_id"]))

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