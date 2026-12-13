"""Protected preview, approval, rejection, edit, and atomic execution service (D4, D5, AC-4..AC-8)."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from app.actions import ACTIONS, read_back_entity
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


def _row_to_preview(row: sqlite3.Row) -> dict[str, Any]:
    data = json.loads(row["payload_json"])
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
        "payload": data.get("payload", {}),
        "summary": data.get("summary", ""),
        "effects": data.get("effects", []),
        "warnings": data.get("warnings", []),
    }


def get_pending_preview(conn: sqlite3.Connection, conversation_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM sys_preview WHERE conversation_id=? AND status='PENDING'",
        (conversation_id,),
    ).fetchone()
    return _row_to_preview(row) if row else None


def get_preview(conn: sqlite3.Connection, preview_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM sys_preview WHERE preview_id=?", (preview_id,)).fetchone()
    return _row_to_preview(row) if row else None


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

    prv = _row_to_preview(row)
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