"""Protected preview, approval, rejection, edit, and atomic execution service (D4, D5, AC-4..AC-8)."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from app.actions import ACTIONS, read_back_entity, validate_action_params
from app.clock import Clock
from app.db import apply_clock, audit, maybe_fail, next_id, transaction


def canonical_hash(action_code: str, payload: dict[str, Any]) -> str:
    blob = json.dumps({"action_code": action_code, "payload": payload}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def ensure_conversation(conn: sqlite3.Connection, clock: Clock, conversation_id: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO sys_conversation(conversation_id, created_at) VALUES (?,?)",
        (conversation_id, clock.now_iso()),
    )


def append_turn(conn: sqlite3.Connection, clock: Clock, conversation_id: str, role: str, text: str) -> None:
    with transaction(conn):
        ensure_conversation(conn, clock, conversation_id)
        next_no = conn.execute(
            "SELECT COALESCE(MAX(turn_no),0)+1 FROM sys_turn WHERE conversation_id=?",
            (conversation_id,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO sys_turn VALUES (?,?,?,?,?)",
            (conversation_id, next_no, role, text, clock.now_iso()),
        )


def _humanize_preview_value(conn: sqlite3.Connection, key: str, value: Any) -> tuple[str, str] | None:
    """Map raw payload keys/IDs to manager-friendly label/value pairs. Keeps task_id only."""
    if value is None or value == "":
        return None
    if key == "strict_batch":
        return None
    if key in ("operator", "owner", "new_owner", "staff_id", "picker_id", "ic_id"):
        row = conn.execute("SELECT full_name FROM hr_staff WHERE staff_id=?", (str(value),)).fetchone()
        return ("Assigned Staff", row["full_name"] if row else str(value))
    if key == "sku_id":
        row = conn.execute("SELECT name FROM wms_sku WHERE sku_id=?", (str(value),)).fetchone()
        return ("Product", row["name"] if row else str(value))
    if key == "order_id":
        row = conn.execute(
            "SELECT c.name AS customer_name FROM erp_order o JOIN erp_customer c ON c.customer_id=o.customer_id WHERE o.order_id=?",
            (str(value),),
        ).fetchone()
        return ("Customer Order", f"{row['customer_name']} order" if row else "Customer order")
    if key == "delivery_id":
        row = conn.execute(
            "SELECT s.name AS supplier_name FROM tms_delivery d JOIN tms_contact s ON s.contact_id=d.supplier_id WHERE d.delivery_id=?",
            (str(value),),
        ).fetchone()
        return ("Inbound Delivery", f"{row['supplier_name']} delivery" if row else "Inbound delivery")
    if key == "carrier_id" or key == "recipient_id":
        row = conn.execute("SELECT name FROM tms_contact WHERE contact_id=?", (str(value),)).fetchone()
        if not row and key == "recipient_id":
            row = conn.execute("SELECT full_name AS name FROM hr_staff WHERE staff_id=?", (str(value),)).fetchone()
        return ("Carrier" if key == "carrier_id" else "Recipient", row["name"] if row else str(value))
    if key == "dock_id":
        s = str(value)
        row = conn.execute("SELECT direction FROM tms_dock WHERE dock_id=?", (s,)).fetchone()
        dir_lbl = (row["direction"].title() + " ") if row else ""
        return ("Dock", f"{dir_lbl}{s.replace('DOCK-', 'Dock ')}")
    if key in ("from_loc", "to_loc", "source_bin_id", "target_bin_id", "pick_bin_id", "destination_bin_id", "bin_id"):
        s = str(value)
        if s == "WH-01":
            s = "Main warehouse"
        elif s == "WH-02":
            s = "Backup warehouse"
        lbl_map = {
            "from_loc": "From Location",
            "to_loc": "To Location",
            "source_bin_id": "Source Bin",
            "target_bin_id": "Target Bin",
            "pick_bin_id": "Picking Location",
            "destination_bin_id": "Destination Location",
            "bin_id": "Location",
        }
        return (lbl_map.get(key, key.replace("_", " ").title()), s)
    if key == "task_id":
        return ("Task ID", str(value))
    if key == "entity_ref":
        s = str(value)
        if s.startswith("TSK-"):
            return ("Task ID", s)
        return ("Record", "Selected record")
    if key == "items" and isinstance(value, list):
        parts = []
        for it in value:
            if isinstance(it, dict):
                sname = it.get("sku_id", "")
                r = conn.execute("SELECT name FROM wms_sku WHERE sku_id=?", (str(sname),)).fetchone()
                sname = r["name"] if r else str(sname)
                qty = it.get("qty")
                src_b = it.get("source_bin_id")
                dst_b = it.get("pick_bin_id")
                loc_txt = f" ({src_b} -> {dst_b})" if (src_b and dst_b) else ""
                parts.append(f"{sname}: {qty} units{loc_txt}" if qty is not None else sname)
        return ("Products", ", ".join(parts))
    if key == "lines" and isinstance(value, list):
        parts = []
        for it in value:
            if isinstance(it, dict):
                r = conn.execute("SELECT name FROM wms_sku WHERE sku_id=?", (str(it.get("sku_id", "")),)).fetchone()
                sname = r["name"] if r else "product"
                parts.append(f"{sname}: {it.get('qty')}u ({it.get('from_loc')} -> {it.get('to_loc')})")
        return ("Move Lines", "; ".join(parts))
    if key == "batch_changes" and isinstance(value, list):
        parts = [f"Batch #{i}: {int(ch['qty_change']):+d} units" for i, ch in enumerate(value, start=1) if isinstance(ch, dict) and "qty_change" in ch]
        return ("Batch Adjustments", ", ".join(parts))
    if key == "received_lines" and isinstance(value, list):
        parts = [f"Line {ln.get('line_no')}: {ln.get('received_qty')} received" for ln in value if isinstance(ln, dict)]
        return ("Received Quantities", ", ".join(parts))
    if key == "counted_bins" and isinstance(value, list):
        parts = [f"{cb.get('bin_id')}: {cb.get('counted_qty')} counted" for cb in value if isinstance(cb, dict)]
        return ("Counted Bins", ", ".join(parts))
    if key == "picked_lines" and isinstance(value, list):
        parts = [f"Line {pl.get('line_no')}: {pl.get('qty')}u from {pl.get('source_bin_id')}" for pl in value if isinstance(pl, dict)]
        return ("Picked Lines", ", ".join(parts))
    if key == "actions" and isinstance(value, list):
        action_names = {
            "ACT-11": "Schedule Dock Appointment",
            "ACT-12": "Unload & Receive Delivery",
            "ACT-13": "Log Delivery Discrepancy",
            "ACT-14": "Assign Quality Inspection",
            "ACT-15": "Assign Putaway",
            "ACT-16": "Replenish Pick Bin",
            "ACT-17": "Assign Cycle Count",
            "ACT-18": "Stock Adjustment",
            "ACT-19": "Quarantine / Disposal",
            "ACT-20": "Stock Transfer",
            "ACT-21": "Assign Order Picking",
            "ACT-22": "Reprioritise Order",
            "ACT-23": "Assign Order Packing",
            "ACT-24": "Book Dispatch & Loading",
            "ACT-25": "Shipment Handover",
            "ACT-26": "Inspect Return",
            "ACT-27": "Shift Coverage / Reassign",
            "ACT-28": "Raise Safety/Maint Ticket",
            "ACT-29": "Update / Close Record",
            "ACT-30": "Send Daily Summary",
            "EXT-01": "Message Supplier / Carrier",
        }
        parts = []
        for idx, act in enumerate(value, start=1):
            if not isinstance(act, dict):
                continue
            code = str(act.get("action_code") or "")
            pr = act.get("params") or {}
            subject_lbl = ""
            if pr.get("sku_id"):
                r = conn.execute("SELECT name FROM wms_sku WHERE sku_id=?", (str(pr["sku_id"]),)).fetchone()
                subject_lbl = r["name"] if r else str(pr["sku_id"])
            elif pr.get("delivery_id"):
                r = conn.execute(
                    "SELECT s.name AS supplier_name FROM tms_delivery d JOIN tms_contact s ON s.contact_id=d.supplier_id WHERE d.delivery_id=?",
                    (str(pr["delivery_id"]),),
                ).fetchone()
                subject_lbl = f"{r['supplier_name']} delivery" if r else "Inbound delivery"
            elif pr.get("order_id"):
                r = conn.execute(
                    "SELECT c.name AS customer_name FROM erp_order o JOIN erp_customer c ON c.customer_id=o.customer_id WHERE o.order_id=?",
                    (str(pr["order_id"]),),
                ).fetchone()
                subject_lbl = f"{r['customer_name']} order" if r else "Customer order"
            elif pr.get("recipient_id"):
                r = conn.execute("SELECT name FROM tms_contact WHERE contact_id=?", (str(pr["recipient_id"]),)).fetchone()
                subject_lbl = f"to {r['name']}" if r else ""
            qty = pr.get("qty")
            op = pr.get("operator") or pr.get("owner") or pr.get("new_owner")
            op_name = ""
            if op:
                r_op = conn.execute("SELECT full_name FROM hr_staff WHERE staff_id=?", (str(op),)).fetchone()
                op_name = r_op["full_name"] if r_op else str(op)
            title = action_names.get(code, code)
            seg = f"{idx}. {title}"
            if subject_lbl:
                seg += f": {subject_lbl}"
            if qty is not None:
                seg += f" ({qty} units)"
            if op_name:
                seg += f" — {op_name}"
            parts.append(seg)
        return ("Included Actions", "\n".join(parts) if parts else f"{len(value)} actions combined in this preview")
    if key in ("reschedule_apt_id", "batch_id", "cnt_id"):
        return None
    label_map = {
        "qty": "Quantity",
        "start_at": "Start Time",
        "end_at": "End Time",
        "due_at": "Due Time",
        "duration_min": "Duration (min)",
        "new_priority": "New Priority",
        "reason": "Reason",
        "note": "Note",
        "notes": "Notes",
        "description": "Description",
        "severity": "Severity",
        "operation": "Operation",
        "disc_type": "Discrepancy Type",
        "request_type": "Request Type",
        "transfer_type": "Transfer Type",
        "shift_code": "Shift",
        "work_date": "Date",
        "skill": "Skill",
        "headcount": "Staff Needed",
        "report_date": "Report Date",
        "purpose": "Purpose",
        "ticket_type": "Ticket Type",
        "reference_no": "Reference",
    }
    label = label_map.get(key, key.replace("_", " ").title())
    return (label, str(value))


def _scrub_preview_text(conn: sqlite3.Connection, text: str) -> str:
    """Replace internal IDs in preview text with human names while keeping Task IDs (TSK-...)."""
    import re
    if not text:
        return text

    def _rep_sku(m: re.Match[str]) -> str:
        r = conn.execute("SELECT name FROM wms_sku WHERE sku_id=?", (m.group(0),)).fetchone()
        return r["name"] if r else "product"

    def _rep_emp(m: re.Match[str]) -> str:
        r = conn.execute("SELECT full_name FROM hr_staff WHERE staff_id=?", (m.group(0),)).fetchone()
        return r["full_name"] if r else "staff member"

    def _rep_ord(m: re.Match[str]) -> str:
        r = conn.execute(
            "SELECT c.name AS customer_name FROM erp_order o JOIN erp_customer c ON c.customer_id=o.customer_id WHERE o.order_id=?",
            (m.group(0),),
        ).fetchone()
        return f"{r['customer_name']} order" if r else "customer order"

    def _rep_dlv(m: re.Match[str]) -> str:
        r = conn.execute(
            "SELECT s.name AS supplier_name FROM tms_delivery d JOIN tms_contact s ON s.contact_id=d.supplier_id WHERE d.delivery_id=?",
            (m.group(0),),
        ).fetchone()
        return f"{r['supplier_name']} delivery" if r else "inbound delivery"

    def _rep_contact(m: re.Match[str]) -> str:
        r = conn.execute("SELECT name FROM tms_contact WHERE contact_id=?", (m.group(0),)).fetchone()
        return r["name"] if r else "partner"

    def _rep_dock(m: re.Match[str]) -> str:
        num = m.group(0).replace("DOCK-", "")
        r = conn.execute("SELECT direction FROM tms_dock WHERE dock_id=?", (m.group(0),)).fetchone()
        return f"{r['direction'].title()} Dock {num}" if (r and r["direction"]) else f"Dock {num}"

    def _rep_lot(m: re.Match[str]) -> str:
        r = conn.execute(
            "SELECT s.name AS sku_name FROM wms_batch b JOIN wms_sku s ON s.sku_id=b.sku_id WHERE b.batch_id=?",
            (m.group(0),),
        ).fetchone()
        return f"of {r['sku_name']}" if (r and r["sku_name"]) else "selected"

    def _rep_bin(m: re.Match[str]) -> str:
        bid = m.group(0)
        r = conn.execute(
            "SELECT z.name AS zone_name, s.name AS sku_name FROM wms_bin b "
            "JOIN wms_zone z ON z.zone_code=b.zone_code "
            "LEFT JOIN wms_sku s ON s.sku_id=b.home_sku_id "
            "WHERE b.bin_id=?",
            (bid,),
        ).fetchone()
        if r:
            if r["sku_name"]:
                return f"{r['sku_name']} bin in {r['zone_name']}"
            return f"a bin in {r['zone_name']}"
        return "storage bin"

    out = text
    out = re.sub(r"\s*\(EMP-\d+\)", "", out)
    out = re.sub(r"\s*\(SKU-\d+\)", "", out)
    out = re.sub(r"\s*\(D\d+:[^)]*\)", "", out)
    out = re.sub(r"\bEMP-\d+\b", _rep_emp, out)
    out = re.sub(r"\bSKU-\d+\b", _rep_sku, out)
    out = re.sub(r"\bSO-\d+\b", _rep_ord, out)
    out = re.sub(r"\bDLV-\d+\b", _rep_dlv, out)
    out = re.sub(r"\bLOT-[A-Z0-9-]+\b", _rep_lot, out)
    out = re.sub(r"\bx\s+of\s+", "x ", out)
    out = re.sub(r"\b(?:CAR|SUP|OPS)-\d+\b", _rep_contact, out)
    out = re.sub(r"\bDOCK-\d+\b", _rep_dock, out)
    out = re.sub(r"\b(?:PCK|RSV|QTN|STG|DMG|HLD|EXP|RTN)-[A-Z0-9-]+\b", _rep_bin, out)
    out = re.sub(r"\bWH-01\b", "main warehouse", out)
    out = re.sub(r"\bWH-02\b", "backup warehouse", out)
    out = re.sub(r"\s*\(\s*stock moves(?: only)? on ACT-\d+\s+CLOSE\s*\)", " (stock updates once completed)", out, flags=re.IGNORECASE)
    out = re.sub(r"\bACT-\d+\b", "this action", out)
    out = re.sub(r"\s*\+\s*task_lines\b", "", out)
    return out


def _row_to_preview(row: sqlite3.Row, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    data = json.loads(row["payload_json"])
    payload = data.get("payload", {})
    display_fields: list[dict[str, str]] = []
    summary = data.get("summary", "")
    effects = data.get("effects", [])
    warnings = data.get("warnings", [])
    if conn is not None:
        if isinstance(payload, dict):
            for k, v in payload.items():
                hv = _humanize_preview_value(conn, k, v)
                if hv is not None:
                    display_fields.append({"label": hv[0], "value": hv[1]})
        summary = _scrub_preview_text(conn, summary)
        effects = [_scrub_preview_text(conn, e) for e in effects]
        warnings = [_scrub_preview_text(conn, w) for w in warnings]
    return {
        "preview_id": row["preview_id"],
        "conversation_id": row["conversation_id"],
        "action_code": row["action_code"],
        "status": row["status"],
        "content_hash": row["content_hash"],
        "result_ref": row["result_ref"],
        "correlation_id": row["correlation_id"],
        "created_at": row["created_at"],
        "decided_at": row["decided_at"],
        "payload": payload,
        "display_fields": display_fields,
        "summary": summary,
        "effects": effects,
        "warnings": warnings,
    }


def get_pending_preview(conn: sqlite3.Connection, conversation_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM sys_preview WHERE conversation_id=? AND status='PENDING'",
        (conversation_id,),
    ).fetchone()
    return _row_to_preview(row, conn) if row else None


def get_preview(conn: sqlite3.Connection, preview_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM sys_preview WHERE preview_id=?", (preview_id,)).fetchone()
    return _row_to_preview(row, conn) if row else None


def prepare_preview(
    conn: sqlite3.Connection,
    clock: Clock,
    conversation_id: str,
    correlation_id: str,
    action_code: str,
    raw_params: dict[str, Any],
    supersede_preview_id: str | None = None,
) -> dict[str, Any]:
    """Validate an action request and persist one PENDING preview in sys_preview."""
    apply_clock(conn, clock)
    if action_code not in ACTIONS:
        return {"status": "invalid", "reason": f"Unknown action code: {action_code}"}

    existing = get_pending_preview(conn, conversation_id)
    if existing and existing["preview_id"] != supersede_preview_id:
        return {
            "status": "conflict",
            "reason": "Another preview is already pending approval in this conversation. Approve, reject, or edit it first.",
            "existing_preview": existing,
        }

    email_err = validate_action_params(raw_params)
    if email_err:
        return email_err

    spec = ACTIONS[action_code]
    prep = spec.prepare(conn, clock, raw_params)
    if prep["status"] != "ready":
        return prep

    payload = prep["payload"]
    envelope = {
        "payload": payload,
        "summary": prep["summary"],
        "effects": prep["effects"],
        "warnings": prep.get("warnings", []),
    }
    c_hash = canonical_hash(action_code, payload)
    now_iso = clock.now_iso()

    with transaction(conn):
        ensure_conversation(conn, clock, conversation_id)
        if supersede_preview_id:
            updated = conn.execute(
                "UPDATE sys_preview SET status='SUPERSEDED', decided_at=? WHERE preview_id=? AND status='PENDING'",
                (now_iso, supersede_preview_id),
            )
            if updated.rowcount != 1:
                raise RuntimeError("Could not supersede original preview (no longer PENDING).")
            audit(conn, clock, correlation_id, "MANAGER", "SUPERSEDED", supersede_preview_id, {"action_code": action_code})

        prv_id = next_id(conn, "PRV")
        conn.execute(
            "INSERT INTO sys_preview VALUES (?,?,?,?,?,'PENDING',NULL,?,?,NULL)",
            (prv_id, conversation_id, action_code, json.dumps(envelope), c_hash, correlation_id, now_iso),
        )
        audit(conn, clock, correlation_id, "SYSTEM", "PREVIEW", prv_id, {"action_code": action_code, "warnings": prep.get("warnings", [])})

    saved = get_preview(conn, prv_id)
    return {"status": "ready", "preview": saved}


def decide_preview(
    conn: sqlite3.Connection,
    clock: Clock,
    preview_id: str,
    decision: str,
    expected_hash: str,
    correlation_id: str,
    edit_patch: dict[str, Any] | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Handle explicit manager UI decision: approve | reject | edit (no model call)."""
    apply_clock(conn, clock)
    row = conn.execute("SELECT * FROM sys_preview WHERE preview_id=?", (preview_id,)).fetchone()
    if not row:
        return {"status": "invalid", "reason": f"Preview {preview_id} not found."}

    # Idempotent replay on already approved preview (AC-7, D4)
    if decision == "approve" and row["status"] == "APPROVED":
        return {
            "status": "committed",
            "replayed": True,
            "preview_id": preview_id,
            "result_ref": row["result_ref"],
            "record": read_back_entity(conn, row["result_ref"]),
        }

    if row["status"] != "PENDING":
        return {"status": "invalid", "reason": f"Preview {preview_id} is {row['status']}, not PENDING."}
    if row["content_hash"] != expected_hash:
        return {"status": "invalid", "reason": "Preview content hash mismatch; reload the latest preview."}

    prv = _row_to_preview(row, conn)
    action_code = prv["action_code"]
    now_iso = clock.now_iso()

    if decision == "reject":
        with transaction(conn):
            res = conn.execute(
                "UPDATE sys_preview SET status='REJECTED', decided_at=? WHERE preview_id=? AND status='PENDING'",
                (now_iso, preview_id),
            )
            if res.rowcount != 1:
                return {"status": "invalid", "reason": "Preview is no longer PENDING."}
            audit(conn, clock, correlation_id, "MANAGER", "REJECTED", preview_id, {"action_code": action_code, "reason": reason})
        return {"status": "rejected", "preview_id": preview_id, "reason": reason or "Rejected by manager."}

    if decision == "edit":
        merged = {**prv["payload"], **(edit_patch or {})}
        out = prepare_preview(
            conn, clock, prv["conversation_id"], correlation_id, action_code, merged, supersede_preview_id=preview_id
        )
        if out["status"] != "ready":
            return {"status": out["status"], "reason": out.get("reason"), "details": out}
        return {"status": "superseded", "old_preview_id": preview_id, "preview": out["preview"]}

    if decision != "approve":
        return {"status": "invalid", "reason": f"Unsupported decision: {decision}"}

    # Approve: revalidate relevant current state and commit atomically (D4, AC-4, AC-5)
    spec = ACTIONS[action_code]
    result_ref: str | None = None
    stale_info: tuple[str, dict[str, Any] | None] | None = None
    try:
        with transaction(conn):
            reval = spec.prepare(conn, clock, prv["payload"])
            if reval["status"] != "ready":
                conn.execute(
                    "UPDATE sys_preview SET status='REFUSED', decided_at=? WHERE preview_id=? AND status='PENDING'",
                    (now_iso, preview_id),
                )
                audit(conn, clock, correlation_id, "SYSTEM", "REFUSED", preview_id, {"reason": reval.get("reason")})
                stale_info = (reval.get("reason", "Warehouse state changed before approval."), reval.get("fresh_params"))
            else:
                result_ref, exec_detail = spec.execute(conn, clock, correlation_id, reval["validated"])
                upd = conn.execute(
                    "UPDATE sys_preview SET status='APPROVED', result_ref=?, decided_at=? WHERE preview_id=? AND status='PENDING'",
                    (result_ref, now_iso, preview_id),
                )
                if upd.rowcount != 1:
                    raise RuntimeError("Concurrent approval detected; preview is no longer PENDING.")
                audit(conn, clock, correlation_id, "MANAGER", "APPROVED", preview_id, {"action_code": action_code, "result_ref": result_ref})
                audit(conn, clock, correlation_id, "SYSTEM", "WRITE_OK", result_ref, exec_detail)
                maybe_fail(f"{action_code}:before_commit")
                maybe_fail("WRITE:before_commit")
    except Exception as exc:
        try:
            with transaction(conn):
                audit(conn, clock, correlation_id, "SYSTEM", "WRITE_FAILED", preview_id, {"action_code": action_code, "error": str(exc)})
        except Exception:
            pass
        return {
            "status": "failed",
            "preview_id": preview_id,
            "reason": f"Change was NOT saved ({exc}). You may retry.",
        }

    if stale_info is not None:
        stale_reason, fresh_params = stale_info
        fresh_preview = None
        if fresh_params is not None:
            fresh = prepare_preview(conn, clock, prv["conversation_id"], correlation_id, action_code, fresh_params)
            if fresh.get("status") == "ready":
                fresh_preview = fresh["preview"]
        return {
            "status": "stale",
            "preview_id": preview_id,
            "reason": stale_reason,
            "fresh_preview": fresh_preview,
        }

    # AC-5: bounded read-back after commit
    for _ in range(3):
        try:
            record = read_back_entity(conn, result_ref)
            if record is not None:
                return {
                    "status": "committed",
                    "replayed": False,
                    "preview_id": preview_id,
                    "result_ref": result_ref,
                    "record": record,
                }
        except Exception:
            pass

    return {
        "status": "outcome_unknown",
        "preview_id": preview_id,
        "result_ref": result_ref,
        "reason": "Commit completed but read-back verification failed; check created records before retrying.",
    }


class _StaleRefusal(Exception):
    def __init__(self, reason: str, fresh_params: dict[str, Any] | None = None):
        super().__init__(reason)
        self.reason = reason
        self.fresh_params = fresh_params