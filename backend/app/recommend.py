"""Proactive recommendations (UJ-02/03): the insights already name a next action. This turns one into a ready preview with plain code, no model.
It still ends at a PENDING preview: the manager presses Approve."""
from app import engine
from app.actions.base import ACTIONS, ActionError, NeedsInput, many, one
from app.insights import run


def to_action(conn, ref: str, target: dict, reason: str) -> tuple[str, dict] | None:
    """A suggestion (insight pointer) -> (action code, inputs for that action's prepare). None if it points at a follow-up insight."""
    if ref not in ACTIONS:
        return None
    t = target
    if ref == "ACT-16":
        return ref, {"pick_bin_id": t.get("bin_id"), "sku_id": t.get("sku_id"), "quantity": t.get("qty")}
    if ref == "ACT-17":
        return ref, {"scope_kind": "BIN", "scope_id": t.get("bin_id")}
    if ref == "ACT-18":
        c = one(conn, "SELECT bin_id, sku_id FROM wms_count WHERE cnt_id=?", t.get("cnt_id"))
        return ref, {"bin_id": c and c["bin_id"], "sku_id": c and c["sku_id"], "reason": reason}
    if ref == "ACT-19":
        return ref, {"request_type": "DISPOSAL", "reason": "EXPIRED", "bin_id": t.get("bin_id"), "batch_id": t.get("batch_id"), "quantity": t.get("qty")}
    if ref == "ACT-22":
        return ref, {"order_id": t.get("order_id"), "new_priority": "HIGH", "reason": reason}
    if ref == "ACT-27":
        mode = "COVERAGE" if t.get("skill") else "REASSIGN" if "reassign" in reason.lower() else None
        return ref, {"mode": mode, "work_date": t.get("work_date"), "shift_code": t.get("shift"), "skill": t.get("skill"), "reason": reason if mode else None}
    return ref, dict(t)                                   # ACT-11, 12, 21, 24 and the rest: the target keys already match the action's arguments


def clean(inputs: dict) -> dict:
    return {k: v for k, v in inputs.items() if v not in (None, "")}


def recommendations(conn, clock) -> list[dict]:
    """INS-10's top suggestions, each tagged with the action it would prepare."""
    out = []
    for s in run("INS-10", conn, clock)["suggestions"]:
        mapped = to_action(conn, s["ref"], s["target"], s["reason"])
        if mapped:
            out.append({"reason": s["reason"], "action_code": mapped[0], "action": ACTIONS[mapped[0]].description, "inputs": clean(mapped[1])})
    return out


def prepare(conn, clock, conversation_id: str, correlation_id: str, action_code: str, inputs: dict, extra: dict) -> dict:
    """A ready preview, or a plain list of what is still missing. Never writes business data."""
    pending = engine.pending(conn, conversation_id)
    if pending:
        return {"state": "waiting_approval", "message": "There is a preview waiting for your decision. Please approve, reject or edit it first.", "preview": pending}
    try:
        card = engine.create_preview(conn, clock, conversation_id, correlation_id, action_code, clean({**inputs, **extra}))
    except NeedsInput as e:
        return {"state": "needs_input", "message": e.message, "missing": e.data.get("missing", {}), "inputs": inputs}
    except ActionError as e:
        return {"state": "failed", "message": e.message, "detail": {k: v for k, v in e.data.items()}}
    return {"state": "waiting_approval", "message": "Here is the preview. Nothing is saved until you approve it.", "preview": card}