"""Preview, approval and write engine. Plain code, no model. This is where AC-4 (the model cannot approve) is enforced:
the only way to a business write is approve(), which needs a PENDING preview, its exact hash, and re-passes every rule."""
import hashlib
import json

from pydantic import ValidationError

import app.actions  # noqa: F401  (registers actions)
from app.actions.base import ACTIONS, ActionError, Invalid
from app.db import audit, next_id, transaction


def content_hash(action_code: str, data: dict, card: dict) -> str:
    """Approval is bound to exactly this content (D4): the action, everything commit will use, and what the manager saw."""
    text = json.dumps({"action": action_code, "data": data, "card": card}, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def _row(conn, preview_id):
    r = conn.execute("SELECT * FROM sys_preview WHERE preview_id=?", (preview_id,)).fetchone()
    return dict(r) if r else None


def card(conn, preview_id: str) -> dict:
    r = _row(conn, preview_id)
    stored = json.loads(r["payload_json"])
    return {"preview_id": preview_id, "action_code": r["action_code"], "status": r["status"], "content_hash": r["content_hash"],
            **stored["card"]}


def pending(conn, conversation_id: str) -> dict | None:
    r = conn.execute("SELECT preview_id FROM sys_preview WHERE conversation_id=? AND status='PENDING'", (conversation_id,)).fetchone()
    return card(conn, r[0]) if r else None


def create_preview(conn, clock, conversation_id: str, correlation_id: str, action_code: str, inputs: dict) -> dict:
    """Prepare and store one PENDING preview, superseding any older one. Raises ActionError (needs input, conflict, invalid)."""
    spec = ACTIONS.get(action_code)
    if spec is None:
        raise Invalid(f"{action_code} is not an action I can prepare")
    try:
        args = spec.args(**inputs)
    except ValidationError as e:
        raise Invalid("Some details were not valid: " + "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()))
    draft = spec.prepare(conn, clock, args)
    spec.validate(conn, clock, draft.data)           # the same strict check that runs again at approval
    shown = {"title": draft.title, "lines": [list(x) for x in draft.lines], "warnings": draft.warnings}
    digest = content_hash(action_code, draft.data, shown)
    with transaction(conn):
        conn.execute("UPDATE sys_preview SET status='SUPERSEDED', decided_at=? WHERE conversation_id=? AND status='PENDING'",
                     (clock.now_iso(), conversation_id))
        preview_id = next_id(conn, "PRV")
        conn.execute("INSERT INTO sys_preview(preview_id,conversation_id,action_code,payload_json,content_hash,status,correlation_id,created_at) "
                     "VALUES (?,?,?,?,?,'PENDING',?,?)",
                     (preview_id, conversation_id, action_code, json.dumps({"inputs": draft.inputs, "proposed": draft.proposed, "data": draft.data, "card": shown}),
                      digest, correlation_id, clock.now_iso()))
        audit(conn, clock, correlation_id, "SYSTEM", "PREVIEW", preview_id, {"action": action_code, "hash": digest})
    return card(conn, preview_id)


def reject(conn, clock, preview_id: str, correlation_id: str) -> dict:
    r = _row(conn, preview_id)
    if not r or r["status"] != "PENDING":
        return {"outcome": "superseded", "message": "That preview is no longer waiting for a decision. Nothing was changed."}
    with transaction(conn):
        conn.execute("UPDATE sys_preview SET status='REJECTED', decided_at=? WHERE preview_id=?", (clock.now_iso(), preview_id))
        audit(conn, clock, correlation_id, "MANAGER", "REJECTED", preview_id, {"action": r["action_code"]})
    return {"outcome": "rejected", "message": "Okay, I've dropped it. Nothing was changed."}


def edit(conn, clock, preview_id: str, changes: dict, correlation_id: str) -> dict:
    """Edit = new preview from the old inputs plus changes. The old preview is superseded only if the new one is valid."""
    r = _row(conn, preview_id)
    if not r or r["status"] != "PENDING":
        return {"outcome": "superseded", "message": "That preview is no longer waiting for a decision."}
    inputs = {**json.loads(r["payload_json"])["inputs"], **changes}
    try:
        new = create_preview(conn, clock, r["conversation_id"], correlation_id, r["action_code"], inputs)
    except ActionError as e:
        return {"outcome": "edit_failed", "message": e.message}
    audit(conn, clock, correlation_id, "MANAGER", "EDITED", preview_id, {"changes": changes, "new_preview": new["preview_id"]})
    return {"outcome": "edited", "card": new}


def refresh(conn, clock, preview_id: str, correlation_id: str) -> dict | None:
    """After a stale approval: a fresh preview from the same inputs, if it is still feasible (D4)."""
    r = _row(conn, preview_id)
    stored = json.loads(r["payload_json"])
    inputs = {k: v for k, v in stored["inputs"].items() if k not in stored["proposed"]}   # keep the manager's choices, re-propose the rest
    try:
        return create_preview(conn, clock, r["conversation_id"], correlation_id, r["action_code"], inputs)
    except ActionError:
        return None


def approve(conn, clock, preview_id: str, expected_hash: str, correlation_id: str) -> dict:
    """The only path to a business write. Outcomes: committed | stale | superseded | invalid | failed | unknown."""
    r = _row(conn, preview_id)
    if r is None:
        return {"outcome": "invalid", "message": "I can't find that preview."}
    if r["status"] == "APPROVED":                                    # clicked twice (UJ-10): same reference, no second write
        return {"outcome": "committed", "ref": r["result_ref"], "repeat": True,
                "message": f"That was already approved. Reference {r['result_ref']}. Nothing new was created."}
    if r["status"] != "PENDING":
        return {"outcome": "superseded", "message": "That preview is no longer current, so nothing was changed."}
    stored = json.loads(r["payload_json"])
    spec = ACTIONS[r["action_code"]]
    if content_hash(r["action_code"], stored["data"], stored["card"]) != r["content_hash"]:
        audit(conn, clock, correlation_id, "SYSTEM", "REFUSED", preview_id, {"reason": "stored content does not match its hash"})
        return {"outcome": "invalid", "message": "The stored preview does not match its fingerprint, so I did not save anything."}
    if expected_hash != r["content_hash"]:
        return {"outcome": "stale", "message": "The preview you approved is not the one I have on record, so I did not save anything."}
    try:
        with transaction(conn):
            spec.validate(conn, clock, stored["data"])               # D4: every rule again, against today's rows
            result = spec.commit(conn, clock, stored["data"], correlation_id)
            conn.execute("UPDATE sys_preview SET status='APPROVED', result_ref=?, decided_at=? WHERE preview_id=?",
                         (result.ref, clock.now_iso(), preview_id))
            audit(conn, clock, correlation_id, "MANAGER", "APPROVED", preview_id, {"action": r["action_code"]})
            audit(conn, clock, correlation_id, "SYSTEM", "WRITE_OK", result.ref, {"preview": preview_id})
    except ActionError as e:                                         # something changed since the preview: refuse it, nothing written
        with transaction(conn):
            conn.execute("UPDATE sys_preview SET status='REFUSED', decided_at=? WHERE preview_id=?", (clock.now_iso(), preview_id))
            audit(conn, clock, correlation_id, "SYSTEM", "REFUSED", preview_id, {"reason": e.message})
        return {"outcome": "stale", "message": f"Things changed since the preview, so I did not save anything. {e.message}", "reason": e.message}
    except Exception as e:                                           # the write failed and was rolled back (UJ-11): never report success
        audit(conn, clock, correlation_id, "SYSTEM", "WRITE_FAILED", preview_id, {"error": f"{type(e).__name__}: {e}"})
        return {"outcome": "failed", "message": "That was not saved because of a system error. Nothing was changed. Do you want me to retry?"}
    record = spec.read_back(conn, result.ref)                        # only a read-back lets us say it is saved
    if record is None:
        return {"outcome": "unknown", "ref": result.ref,
                "message": f"The save went through but I could not read it back to confirm. Please check reference {result.ref}."}
    return {"outcome": "committed", "ref": result.ref, "record": record, "message": f"{result.message} Reference {result.ref}."}