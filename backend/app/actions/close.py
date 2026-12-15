"""ACT-29: update, close or escalate a task, ticket or request.
A CLOSE is the completion approval (Option B): the manager declares the floor work done, and this one preview carries every
status change and stock movement. prepare() works out the exact effects; commit() applies them in the engine's single transaction."""
import json
from typing import Literal

from pydantic import BaseModel, Field

from app.actions.base import Conflict, Draft, Invalid, Result, action, many, one
from app.actions.common import (history, holds_other_sku, insert, keep, move_stock, need, notify, room_for, sku_name, staff_with, supervisor, why_not)
from app.actions.outbound import set_order_status

REQUESTS = {"ADJ": ("wms_adjustment_request", "adj_id"), "QDR": ("wms_disposal_request", "qdr_id"), "TRF": ("wms_transfer_request", "trf_id"),
            "COV": ("hr_coverage_request", "cov_id")}
TRANSITIONS = {"task": {"OPEN": {"IN_PROGRESS", "BLOCKED"}, "IN_PROGRESS": {"BLOCKED", "OPEN"}, "BLOCKED": {"IN_PROGRESS", "OPEN"}},
               "ticket": {"OPEN": {"IN_PROGRESS"}, "IN_PROGRESS": {"RESOLVED"}, "ESCALATED": {"IN_PROGRESS"}}}


class ReceivedLine(BaseModel):
    sku_id: str
    received_qty: int


class CountedBin(BaseModel):
    bin_id: str
    counted_qty: int


class Act29Args(BaseModel):
    ref: str | None = Field(None, description="Task, ticket or request reference, e.g. TSK-000015")
    operation: Literal["UPDATE", "CLOSE", "ESCALATE"] | None = None
    note: str | None = Field(None, description="Required to CLOSE")
    new_owner_id: str | None = Field(None, description="UPDATE: staff id of the new owner")
    new_status: Literal["OPEN", "IN_PROGRESS", "BLOCKED", "RESOLVED"] | None = Field(None, description="UPDATE: the new status")
    result: Literal["PASS", "FAIL", "RESTOCK", "DAMAGED", "REJECTED"] | None = Field(
        None, description="CLOSE: PASS or FAIL (inspection), RESTOCK or DAMAGED (return), REJECTED (reject a request instead of fulfilling it)")
    restock_bin_id: str | None = Field(None, description="CLOSE a return with RESTOCK: the sellable bin to put it in")
    received: list[ReceivedLine] | None = Field(None, description="CLOSE an unloading task: received units for every delivery line")
    counted: list[CountedBin] | None = Field(None, description="CLOSE a cycle count: counted units for every bin")


def batch_ids(conn, clock, how_many):
    day = clock.business_date()
    prefix = f"LOT-{day[2:4]}{day[5:7]}{day[8:10]}-"
    n = conn.execute("SELECT COUNT(*) FROM wms_batch WHERE batch_id LIKE ?", (prefix + "%",)).fetchone()[0]
    out = []
    while len(out) < how_many:
        n += 1
        if not conn.execute("SELECT 1 FROM wms_batch WHERE batch_id=?", (f"{prefix}{n:02d}",)).fetchone():
            out.append(f"{prefix}{n:02d}")
    return out


def held(conn, bin_id, batch_id):
    r = conn.execute("SELECT qty FROM wms_stock WHERE bin_id=? AND batch_id=?", (bin_id, batch_id)).fetchone()
    return r[0] if r else 0


def mv(sku, batch, frm, to, qty, kind):
    return {"do": "move", "type": kind, "sku_id": sku, "batch_id": batch, "from": frm, "to": to, "qty": qty}


# ---------------------------------------------------------------- what closing each kind of task does
def complete_unloading(conn, clock, t, a):
    d = one(conn, "SELECT * FROM tms_delivery WHERE delivery_id=?", t["linked_ref"])
    if d["status"] in ("RECEIVED", "CANCELLED"):
        raise Conflict(f"{d['delivery_id']} is already {d['status'].lower()}")
    lines = many(conn, "SELECT l.line_no, l.sku_id, l.expected_qty, l.expiry_date, k.name, k.is_perishable FROM tms_delivery_line l JOIN wms_sku k ON k.sku_id=l.sku_id "
                       "WHERE l.delivery_id=? ORDER BY l.line_no", d["delivery_id"])
    got = {r.sku_id: r.received_qty for r in (a.received or [])}
    if any(l["sku_id"] not in got for l in lines):
        need({"received": [{"sku_id": l["sku_id"], "product": l["name"], "expected_qty": l["expected_qty"]} for l in lines]})
    if any(v < 0 for v in got.values()):
        raise Invalid("Received quantities cannot be negative")
    ids, planned, effects, card, warns = iter(batch_ids(conn, clock, len(lines))), {}, [], [], []
    for l in lines:
        q = got[l["sku_id"]]
        batch = bin_id = None
        if q:
            batch = next(ids)
            bin_id = next((b["bin_id"] for b in many(conn, """SELECT b.bin_id FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code
                                                              WHERE z.zone_type='STAGING' AND z.wh_id='WH-01' AND b.active=1 ORDER BY b.bin_id""")
                            if not holds_other_sku(conn, b["bin_id"], l["sku_id"]) and planned.get(b["bin_id"], (l["sku_id"], 0))[0] == l["sku_id"]
                            and room_for(conn, b["bin_id"], t["task_id"]) - planned.get(b["bin_id"], (0, 0))[1] >= q), None)
            if not bin_id:
                raise Invalid(f"No staging bin has room for {q} units of {l['name']}")
            planned[bin_id] = (l["sku_id"], planned.get(bin_id, (0, 0))[1] + q)
            if l["is_perishable"] and not l["expiry_date"]:
                warns.append(f"{l['name']} is perishable and no expiry date was advised, so the batch will be flagged as a data gap.")
        effects.append({"do": "receive", "delivery_id": d["delivery_id"], "line_no": l["line_no"], "sku_id": l["sku_id"], "batch_id": batch, "bin_id": bin_id,
                        "qty": q, "expiry_date": l["expiry_date"]})
        card.append((l["name"], f"received {q} of {l['expected_qty']}" + (f" into {bin_id}, batch {batch}" if q else "")))
        if q != l["expected_qty"]:
            warns.append(f"{l['name']}: expected {l['expected_qty']}, received {q}. ACT-13 can record the discrepancy afterwards.")
    status = "RECEIVED" if all(got[l["sku_id"]] >= l["expected_qty"] for l in lines) else "PARTIAL"
    effects.append({"do": "delivery", "delivery_id": d["delivery_id"], "status": status})
    card.append(("Delivery", f"{d['delivery_id']} becomes {status}"))
    return effects, {"received": got}, card, warns, f"closed the unloading of {d['delivery_id']}; it is {status} and the units are in staging."


def complete_moves(conn, clock, t, a):
    kind = {"PUTAWAY": "PUTAWAY", "REPLENISH": "REPLENISH"}[t["task_type"]]
    lines = many(conn, "SELECT * FROM task_line WHERE task_id=? ORDER BY line_no", t["task_id"])
    effects, card, incoming = [], [], {}
    for l in lines:
        if held(conn, l["from_loc"], l["batch_id"]) < l["qty"]:
            raise Conflict(f"{l['from_loc']} no longer holds {l['qty']} units of batch {l['batch_id']}")
        incoming[l["to_loc"]] = incoming.get(l["to_loc"], 0) + l["qty"]
        effects.append(mv(l["sku_id"], l["batch_id"], l["from_loc"], l["to_loc"], l["qty"], kind))
        card.append((f"Move {l['qty']} x {sku_name(conn, l['sku_id'])}", f"{l['from_loc']} to {l['to_loc']} (batch {l['batch_id']})"))
    for bin_id, qty in incoming.items():
        if room_for(conn, bin_id, t["task_id"]) < qty:
            raise Conflict(f"{bin_id} no longer has room for {qty} units")
    return effects, {}, card, [], f"closed {t['task_id']}; {sum(incoming.values())} units moved to {', '.join(incoming)}."


def complete_count(conn, clock, t, a):
    counts = many(conn, "SELECT * FROM wms_count WHERE task_id=? AND status='PLANNED' ORDER BY bin_id", t["task_id"])
    got = {c.bin_id: c.counted_qty for c in (a.counted or [])}
    if any(c["bin_id"] not in got for c in counts):
        need({"counted": [{"bin_id": c["bin_id"], "sku": sku_name(conn, c["sku_id"])} for c in counts]})
    pct = int(conn.execute("SELECT value FROM sys_setting WHERE key='recount_pct'").fetchone()[0])
    effects, card, warns = [], [], []
    for c in counts:
        n = got[c["bin_id"]]
        if n < 0:
            raise Invalid("Counted quantities cannot be negative")
        effects.append({"do": "count", "cnt_id": c["cnt_id"], "counted_qty": n, "staff_id": t["owner_id"]})
        card.append((c["bin_id"], f"counted {n}, system {c['expected_qty']}"))
        if c["expected_qty"] and 100 * abs(n - c["expected_qty"]) / c["expected_qty"] >= pct:
            warns.append(f"{c['bin_id']} differs by {abs(n - c['expected_qty'])} units ({round(100 * abs(n - c['expected_qty']) / c['expected_qty'])}%): a recount is advised.")
    return effects, {"counted": got}, card + [("Effect", "Counts are recorded. Stock does not change.")], warns, f"closed the count {t['task_id']}; {len(counts)} bins recorded."


def complete_inspection(conn, clock, t, a):
    if a.result not in ("PASS", "FAIL"):
        need({"result": ["PASS", "FAIL"]})
    warns = ["FAIL: the batch is flagged. ACT-19 can quarantine it."] if a.result == "FAIL" else []
    return [], {"result": a.result}, [("Result", a.result), ("Effect", "No stock moves")], warns, f"closed the inspection of {t['linked_ref']}: {a.result}."


def complete_return(conn, clock, t, a):
    r = one(conn, "SELECT * FROM wms_return WHERE rtn_id=?", t["linked_ref"])
    if r["status"] != "RECEIVED":
        raise Conflict(f"{r['rtn_id']} is already {r['status'].lower()}")
    if a.result not in ("RESTOCK", "DAMAGED"):
        need({"result": ["RESTOCK", "DAMAGED"]})
    qty, effects = int(t["work_units"]), [{"do": "return", "rtn_id": r["rtn_id"]}]
    if a.result == "DAMAGED":
        return effects, {"result": "DAMAGED"}, [("Result", "DAMAGED"), ("Effect", "No stock moves. ACT-19 can quarantine or dispose of it.")], [], f"closed {t['task_id']}: returned goods are damaged."
    from app.actions.stockctl import destinations
    if not a.restock_bin_id:
        need({"restock_bin_id": destinations(conn, r["sku_id"], qty)})
    from app.actions.common import storage_problem
    problem = storage_problem(conn, a.restock_bin_id, r["sku_id"])
    if problem or room_for(conn, a.restock_bin_id) < qty:
        raise Invalid(problem or f"{a.restock_bin_id} has no room for {qty} units", alternatives=destinations(conn, r["sku_id"], qty))
    src = one(conn, "SELECT bin_id FROM v_stock_detail WHERE batch_id=? AND zone_type='RETURNS' AND qty>=?", r["batch_id"], qty)
    if not src:
        raise Conflict(f"The returned units of batch {r['batch_id']} are no longer in the returns zone")
    effects.append(mv(r["sku_id"], r["batch_id"], src["bin_id"], a.restock_bin_id, qty, "RETURN_RESTOCK"))
    return effects, {"result": "RESTOCK", "to": a.restock_bin_id}, [("Result", "RESTOCK"), (f"Move {qty} x {sku_name(conn, r['sku_id'])}", f"{src['bin_id']} to {a.restock_bin_id}")], [], \
        f"closed {t['task_id']}: {qty} units restocked into {a.restock_bin_id}."


def order_step(old, new, done):
    def complete(conn, clock, t, a):
        o = one(conn, "SELECT status FROM erp_order WHERE order_id=?", t["linked_ref"])
        if o["status"] != old:
            raise Conflict(f"Order {t['linked_ref']} is {o['status']}, not {old}")
        effects = [{"do": "order", "order_id": t["linked_ref"], "old": old, "new": new}]
        if t["task_type"] == "PICK":
            effects.append({"do": "picks", "order_id": t["linked_ref"], "staff_id": t["owner_id"]})
        return effects, {}, [("Order", f"{t['linked_ref']} becomes {new}")] + ([("Effect", "No stock change")] if t["task_type"] == "PICK" else []), [], f"closed {t['task_id']}; order {t['linked_ref']} is {new}."
    return complete


COMPLETE = {"UNLOADING_RECEIPT": complete_unloading, "PUTAWAY": complete_moves, "REPLENISH": complete_moves, "CYCLE_COUNT": complete_count,
            "QUALITY_INSPECTION": complete_inspection, "RETURN_INSPECTION": complete_return, "PICK": order_step("PICKING", "PICKED", ""),
            "PACK_VERIFY": order_step("PACKING", "PACKED", ""), "LOADING": order_step("PACKED", "LOADED", "")}


# ---------------------------------------------------------------- what fulfilling each kind of request does
def fulfil_request(conn, clock, ref, row, a):
    prefix = ref.split("-")[0]
    if prefix == "COV":
        return [], {}, [("Effect", "The coverage request is marked fulfilled")], [], f"closed {ref}: coverage fulfilled."
    if prefix == "ADJ":
        b, n = row["bin_id"], row["qty_change"]
        if n < 0 and held(conn, b, row["batch_id"]) < -n:
            raise Conflict(f"{b} no longer holds {-n} units of batch {row['batch_id']}")
        if n > 0 and room_for(conn, b) < n:
            raise Conflict(f"{b} no longer has room for {n} units")
        e = mv(row["sku_id"], row["batch_id"], b if n < 0 else "EXT", "EXT" if n < 0 else b, abs(n), "ADJUSTMENT")
        return [e], {}, [(f"Adjust {sku_name(conn, row['sku_id'])}", f"{n:+d} units in {b} (batch {row['batch_id']})")], [], f"fulfilled {ref}: {b} adjusted by {n:+d}."
    if prefix == "QDR":
        if held(conn, row["bin_id"], row["batch_id"]) < row["qty"]:
            raise Conflict(f"{row['bin_id']} no longer holds {row['qty']} units of batch {row['batch_id']}")
        if room_for(conn, row["target_bin_id"], ref) < row["qty"]:
            raise Conflict(f"{row['target_bin_id']} no longer has room for {row['qty']} units")
        e = mv(row["sku_id"], row["batch_id"], row["bin_id"], row["target_bin_id"], row["qty"], row["request_type"])
        return [e], {}, [(f"Move {row['qty']} x {sku_name(conn, row['sku_id'])}", f"{row['bin_id']} to {row['target_bin_id']} ({row['request_type'].lower()})")], [], \
            f"fulfilled {ref}: {row['qty']} units moved to {row['target_bin_id']}."
    # TRF
    f, t, qty, sku, batch, kind = row["from_loc"], row["to_loc"], row["qty"], row["sku_id"], row["batch_id"], row["transfer_type"]
    effects = []
    if kind == "FROM_WH02":
        have = (conn.execute("SELECT qty FROM wms_wh2_stock WHERE sku_id=?", (sku,)).fetchone() or [0])[0]
        if have < qty:
            raise Conflict(f"WH-02 no longer holds {qty} units of {sku}")
        batch = batch_ids(conn, clock, 1)[0]
        effects.append({"do": "newbatch", "batch_id": batch, "sku_id": sku})
    elif held(conn, f, batch) < qty:
        raise Conflict(f"{f} no longer holds {qty} units of batch {batch}")
    if kind != "TO_WH02" and room_for(conn, t, ref) < qty:
        raise Conflict(f"{t} no longer has room for {qty} units")
    effects.append(mv(sku, batch, f, t, qty, {"BIN_TO_BIN": "TRANSFER_BIN", "TO_WH02": "TRANSFER_OUT", "FROM_WH02": "TRANSFER_IN"}[kind]))
    return effects, {}, [(f"Move {qty} x {sku_name(conn, sku)}", f"{f} to {t}")], [], f"fulfilled {ref}: {qty} units moved from {f} to {t}."


# ---------------------------------------------------------------- effects, applied in commit
def e_receive(conn, clock, corr, e, ref):
    if e["qty"]:
        insert(conn, "wms_batch", dict(batch_id=e["batch_id"], sku_id=e["sku_id"], received_date=clock.business_date(), expiry_date=e["expiry_date"]))
        move_stock(conn, clock, corr, mtype="RECEIPT", sku_id=e["sku_id"], batch_id=e["batch_id"], from_loc="EXT", to_loc=e["bin_id"], qty=e["qty"], ref=ref)
    conn.execute("UPDATE tms_delivery_line SET received_qty=?, batch_id=? WHERE delivery_id=? AND line_no=?", (e["qty"], e["batch_id"], e["delivery_id"], e["line_no"]))


def e_delivery(conn, clock, corr, e, ref):
    if conn.execute("UPDATE tms_delivery SET status=?, received_at=? WHERE delivery_id=? AND status NOT IN ('RECEIVED','CANCELLED')",
                    (e["status"], clock.now_iso(), e["delivery_id"])).rowcount != 1:
        raise Conflict(f"{e['delivery_id']} was received in the meantime")
    conn.execute("UPDATE tms_appointment SET status='COMPLETED' WHERE delivery_id=? AND status='BOOKED'", (e["delivery_id"],))


def e_count(conn, clock, corr, e, ref):
    if conn.execute("UPDATE wms_count SET counted_qty=?, status='COMPLETED', completed_at=?, counted_by=? WHERE cnt_id=? AND status='PLANNED'",
                    (e["counted_qty"], clock.now_iso(), e["staff_id"], e["cnt_id"])).rowcount != 1:
        raise Conflict(f"{e['cnt_id']} was already completed")


def e_picks(conn, clock, corr, e, ref):
    for l in many(conn, "SELECT line_no, sku_id, qty FROM erp_order_line WHERE order_id=?", e["order_id"]):
        insert(conn, "wms_pick_line", dict(order_id=e["order_id"], line_no=l["line_no"], sku_id=l["sku_id"], staff_id=e["staff_id"], qty=l["qty"],
                                           picked_at=clock.now_iso(), is_error=0))


def e_newbatch(conn, clock, corr, e, ref):
    insert(conn, "wms_batch", dict(batch_id=e["batch_id"], sku_id=e["sku_id"], received_date=clock.business_date(), expiry_date=None))


EFFECTS = {
    "move": lambda c, k, r, e, ref: move_stock(c, k, r, mtype=e["type"], sku_id=e["sku_id"], batch_id=e["batch_id"], from_loc=e["from"], to_loc=e["to"], qty=e["qty"], ref=ref),
    "receive": e_receive, "delivery": e_delivery, "count": e_count, "picks": e_picks, "newbatch": e_newbatch,
    "order": lambda c, k, r, e, ref: set_order_status(c, e["order_id"], e["new"], e["old"]),
    "return": lambda c, k, r, e, ref: c.execute("UPDATE wms_return SET status='CLOSED' WHERE rtn_id=? AND status='RECEIVED'", (e["rtn_id"],)),
}


# ---------------------------------------------------------------- commit and prepare
def commit_close(conn, clock, d, corr):
    ref, now = d["ref"], clock.now_iso()
    if d["kind"] == "task":
        n = conn.execute("""UPDATE task_task SET status=?, owner_id=?, priority=?, closed_at=?, outcome_json=COALESCE(?,outcome_json) WHERE task_id=? AND status=?""",
                         (d["to_status"], d["to_owner"], d["to_priority"], now if d["to_status"] == "DONE" else None,
                          json.dumps(d["outcome"]) if d["outcome"] else None, ref, d["from_status"])).rowcount
    elif d["kind"] == "ticket":
        n = conn.execute("UPDATE task_ticket SET status=?, owner_id=?, closed_at=? WHERE tkt_id=? AND status=?",
                         (d["to_status"], d["to_owner"], now if d["to_status"] == "CLOSED" else None, ref, d["from_status"])).rowcount
    else:
        table, key = REQUESTS[ref.split("-")[0]]
        n = conn.execute(f"UPDATE {table} SET status=?, closed_at=? WHERE {key}=? AND status='PENDING'", (d["to_status"], now, ref)).rowcount
    if n != 1:
        raise Conflict(f"{ref} was changed in the meantime")
    history(conn, clock, corr, ref, d["note"], old=d["from_status"], new=d["to_status"], old_owner=d["from_owner"] if d["from_owner"] != d["to_owner"] else None,
            new_owner=d["to_owner"] if d["from_owner"] != d["to_owner"] else None)
    for e in d["effects"]:
        EFFECTS[e["do"]](conn, clock, corr, e, ref)
    for m in d["notices"]:
        notify(conn, clock, corr, m["to"], m["subject"], m["body"], ref, "NOTICE")
    return Result(ref, "I've " + d["done"])


def load(conn, ref):
    prefix = ref.split("-")[0]
    if prefix == "TSK":
        return "task", one(conn, "SELECT * FROM task_task WHERE task_id=?", ref)
    if prefix == "TKT":
        return "ticket", one(conn, "SELECT * FROM task_ticket WHERE tkt_id=?", ref)
    if prefix in REQUESTS:
        table, key = REQUESTS[prefix]
        return "request", one(conn, f"SELECT * FROM {table} WHERE {key}=?", ref)
    raise Invalid(f"{ref} is not a task, ticket or request reference")


def read_close(conn, ref):
    from app.records import get_record
    r = get_record(conn, ref)
    return r.get("record")


@action("ACT-29", "Update, close (complete) or escalate an existing task, ticket or request. Closing a task or request applies its stock and status effects",
        Act29Args, commit=commit_close, read_back=read_close)
def prepare_close(conn, clock, a: Act29Args) -> Draft:
    missing = {}
    if not a.ref:
        missing["ref"] = many(conn, "SELECT task_id AS ref, title, due_at FROM task_task WHERE status IN ('OPEN','IN_PROGRESS','BLOCKED') ORDER BY due_at LIMIT 10")
    if not a.operation:
        missing["operation"] = ["UPDATE", "CLOSE", "ESCALATE"]
    need(missing)
    ref = a.ref.strip().upper()
    kind, row = load(conn, ref)
    if not row:
        raise Invalid(f"There is no record {ref}")
    status = row["status"]
    if (kind == "task" and status in ("DONE", "CANCELLED")) or (kind == "ticket" and status == "CLOSED") or (kind == "request" and status != "PENDING"):
        first = f" It was closed at {clock.local(row.get('closed_at'))} IST." if row.get("closed_at") else ""
        raise Invalid(f"{ref} is already {status.lower()}.{first} Nothing was changed.", first_result=row.get("outcome_json"))
    owner = row.get("owner_id")
    plan = {"ref": ref, "kind": kind, "op": a.operation, "note": a.note, "from_status": status, "to_status": status, "from_owner": owner, "to_owner": owner,
            "to_priority": row.get("priority"), "effects": [], "outcome": {}, "notices": [], "done": f"updated {ref}."}
    card, warns = [("Record", f"{ref}: {row.get('title') or row.get('description') or ''}".strip(": ")), ("Operation", a.operation), ("Currently", status)], []

    if a.operation == "CLOSE":
        if not a.note:
            need({"note": "a note to close it"})
        if kind == "ticket":
            plan["to_status"] = "CLOSED"
            plan["done"] = f"closed {ref}."
        elif kind == "request":
            if a.result == "REJECTED":
                plan["to_status"], plan["done"] = "REJECTED", f"rejected {ref}."
                card.append(("Effect", "The request is rejected. Nothing moves."))
            else:
                plan["effects"], plan["outcome"], more, warns, done = fulfil_request(conn, clock, ref, row, a)
                plan["to_status"], plan["done"] = "FULFILLED", done
                card += more
        else:
            plan["effects"], plan["outcome"], more, warns, done = COMPLETE[row["task_type"]](conn, clock, row, a)
            plan["to_status"], plan["done"] = "DONE", done
            card += more
        card.append(("Note", a.note))
    elif a.operation == "ESCALATE":
        if kind == "request":
            raise Invalid("Requests cannot be escalated; close or reject them")
        sup = supervisor(conn, clock)
        if not sup:
            raise Invalid("No supervisor is on shift to escalate to")
        if (kind == "task" and row["priority"] == "URGENT" and owner == sup["staff_id"]) or (kind == "ticket" and status == "ESCALATED"):
            raise Invalid(f"{ref} is already escalated")
        if kind == "task":
            plan["to_priority"] = "URGENT"
        else:
            plan["to_status"] = "ESCALATED"
        plan["to_owner"], plan["done"] = sup["staff_id"], f"escalated {ref} to {sup['name']}."
        plan["notices"] = [{"to": sup["staff_id"], "subject": f"Escalated: {ref}", "body": a.note or f"{ref} was escalated to you."}]
        if owner and owner != sup["staff_id"]:
            plan["notices"].append({"to": owner, "subject": f"{ref} was escalated", "body": f"{ref} now belongs to {sup['name']}."})
        card += [("Effect", "Priority URGENT" if kind == "task" else "Status ESCALATED"), ("New owner", sup["name"]), ("Notice", f"{sup['name']} and the previous owner are notified")]
    else:  # UPDATE
        if kind == "request":
            raise Invalid("Requests can only be closed (fulfilled or rejected)")
        if not (a.note or a.new_status or a.new_owner_id):
            need({"note": "what to update: a note, a new status or a new owner"})
        if a.new_status:
            if a.new_status not in TRANSITIONS[kind].get(status, set()):
                raise Invalid(f"{ref} cannot go from {status} to {a.new_status}", allowed=sorted(TRANSITIONS[kind].get(status, set())))
            plan["to_status"] = a.new_status
            card.append(("New status", a.new_status))
        if a.new_owner_id:
            skill = conn.execute("SELECT skill FROM task_type_ref WHERE task_type=?", (row["task_type"],)).fetchone()[0] if kind == "task" else "SUPERVISION"
            pool = staff_with(conn, clock, skill) if kind == "task" else many(conn, "SELECT staff_id, full_name AS name FROM hr_staff WHERE active=1")
            new = next((p for p in pool if p["staff_id"] == a.new_owner_id), None)
            if not new:
                raise Invalid(f"{why_not(conn, clock, a.new_owner_id, skill) if kind == 'task' else a.new_owner_id + ' is not active staff'}, so cannot take {ref}", eligible=pool)
            plan["to_owner"] = new["staff_id"]
            plan["notices"] = [{"to": new["staff_id"], "subject": f"{ref} is now yours", "body": a.note or f"{ref} was assigned to you."}]
            card += [("New owner", new["name"]), ("Notice", f"{new['name']} is notified")]
        if a.note:
            card.append(("Note", a.note))
        plan["done"] = f"updated {ref}."
    inputs = keep(ref=ref, operation=a.operation, note=a.note, new_owner_id=a.new_owner_id, new_status=a.new_status, result=a.result, restock_bin_id=a.restock_bin_id,
                  received=[x.model_dump() for x in a.received] if a.received else None, counted=[x.model_dump() for x in a.counted] if a.counted else None)
    return Draft(inputs, plan, f"{a.operation.title()} {ref}", card, warns)