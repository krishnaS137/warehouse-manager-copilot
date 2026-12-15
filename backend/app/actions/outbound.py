"""ACT-21 pick, ACT-22 reprioritise, ACT-23 pack, ACT-24 dispatch slot and loading, ACT-25 handover, ACT-26 return inspection."""
from typing import Literal

from pydantic import BaseModel, Field

from app.actions.base import Conflict, Draft, Invalid, Result, action, many, one
from app.actions.common import (block_if_open, commit_task, dock_clash, history, insert, keep, local_window, need, notify, open_task, pick_owner, read_task,
                                sku_name, task_draft)
from app.db import next_id


def get_order(conn, order_id):
    o = one(conn, """SELECT o.*, c.name AS customer FROM erp_order o JOIN erp_customer c ON c.customer_id=o.customer_id WHERE o.order_id=?""", order_id)
    if not o:
        raise Invalid(f"There is no order {order_id}")
    return o


def orders_in(conn, *statuses):
    return many(conn, f"""SELECT order_id, priority, status, cutoff_at FROM erp_order WHERE status IN ({','.join('?' * len(statuses))})
                          ORDER BY cutoff_at IS NULL, cutoff_at LIMIT 10""", *statuses)


def require_status(o, *statuses, hint=""):
    if o["status"] not in statuses:
        raise Invalid(f"Order {o['order_id']} is {o['status']}; this needs it to be {' or '.join(statuses)}. {hint}".strip())


def set_order_status(conn, order_id, new, *old):
    if conn.execute(f"UPDATE erp_order SET status=? WHERE order_id=? AND status IN ({','.join('?' * len(old))})", (new, order_id, *old)).rowcount != 1:
        raise Conflict(f"Order {order_id} is no longer {' or '.join(old)}")


ORDER_CARD = lambda o, lines: [("Order", f"{o['order_id']} for {o['customer']}"), ("Lines / units", f"{len(lines)} / {sum(x['qty'] for x in lines)}"), ("Priority", o["priority"])]


# ------------------------------------------------------------------ ACT-21 pick
class Act21Args(BaseModel):
    order_id: str | None = Field(None, description="Open order to pick, e.g. SO-000002")
    owner_id: str | None = Field(None, description="Staff id of the picker")
    due_in_hours: int | None = Field(None, description="Hours from now until it is due (default 4)")


def commit_pick(conn, clock, d, corr):
    r = commit_task(conn, clock, d, corr)
    set_order_status(conn, d["order_id"], "PICKING", "OPEN")
    return r


@action("ACT-21", "Create a picking task for an open order and assign a picker; the order becomes PICKING", Act21Args, commit=commit_pick, read_back=read_task)
def prepare_pick(conn, clock, a: Act21Args) -> Draft:
    missing = {}
    if not a.order_id:
        missing["order_id"] = orders_in(conn, "OPEN")
    owner = pick_owner(conn, clock, "PICKING", a.owner_id, missing)
    need(missing)
    o = get_order(conn, a.order_id)
    block_if_open(conn, "PICK", a.order_id, f"Order {a.order_id}")
    require_status(o, "OPEN")
    lines = many(conn, "SELECT line_no, sku_id, qty FROM erp_order_line WHERE order_id=? ORDER BY line_no", a.order_id)
    short = []
    for l in lines:
        s = one(conn, "SELECT usable, available FROM v_sku_stock WHERE sku_id=?", l["sku_id"])
        gap = min(l["qty"], max(-s["available"], 0)) if s["available"] < 0 else 0
        if gap:
            short.append({"sku_id": l["sku_id"], "ordered": l["qty"], "short_by": gap, "usable": s["usable"]})
    if short:
        raise Invalid("There is not enough available stock for every line, and partial picks are not supported: " +
                      "; ".join(f"{x['sku_id']} short by {x['short_by']}" for x in short) + ". Replenish or transfer stock first.", short=short)
    units = sum(l["qty"] for l in lines)
    return task_draft(conn, clock, "PICK", owner, keep(order_id=a.order_id, owner_id=owner["staff_id"], due_in_hours=a.due_in_hours),
                      title=f"Pick order {a.order_id}", target_key=a.order_id, linked_ref=a.order_id, units=units, due_hours=a.due_in_hours,
                      card=ORDER_CARD(o, lines) + [("Effect", "The order becomes PICKING. Stock does not move.")],
                      done=f"the picking of order {a.order_id}", notice=f"Pick order {a.order_id} ({len(lines)} lines, {units} units).", extra={"order_id": a.order_id})


# ------------------------------------------------------------------ ACT-22 priority
class Act22Args(BaseModel):
    order_id: str | None = None
    new_priority: Literal["LOW", "NORMAL", "HIGH", "URGENT"] | None = None
    reason: str | None = Field(None, description="Why the priority changes")


def commit_priority(conn, clock, d, corr):
    rpr = next_id(conn, "RPR")
    insert(conn, "erp_reprioritisation", dict(rpr_id=rpr, order_id=d["order_id"], old_priority=d["old"], new_priority=d["new"], reason=d["reason"], created_at=clock.now_iso()))
    conn.execute("UPDATE erp_order SET priority=? WHERE order_id=?", (d["new"], d["order_id"]))
    task = open_task(conn, "PICK", d["order_id"])
    if task:
        conn.execute("UPDATE task_task SET priority=? WHERE task_id=?", (d["new"], task["task_id"]))
        history(conn, clock, corr, task["task_id"], f"Priority {d['old']} to {d['new']}: {d['reason']}")
        notify(conn, clock, corr, d["picker_id"], f"Priority of {d['order_id']} is now {d['new']}", f"{d['reason']} (task {task['task_id']}).", task["task_id"], "PRIORITY")
    return Result(rpr, f"I've changed order {d['order_id']} from {d['old']} to {d['new']}.")


@action("ACT-22", "Change the priority of an order that is OPEN or PICKING, with a reason", Act22Args, commit=commit_priority,
        read_back=lambda conn, ref: one(conn, "SELECT * FROM erp_reprioritisation WHERE rpr_id=?", ref))
def prepare_priority(conn, clock, a: Act22Args) -> Draft:
    missing = {}
    if not a.order_id:
        missing["order_id"] = orders_in(conn, "OPEN", "PICKING")
    if not a.new_priority:
        missing["new_priority"] = ["LOW", "NORMAL", "HIGH", "URGENT"]
    if not a.reason:
        missing["reason"] = "why the priority changes"
    need(missing)
    o = get_order(conn, a.order_id)
    require_status(o, "OPEN", "PICKING", hint="It is already picked or beyond.")
    if o["priority"] == a.new_priority:
        raise Invalid(f"Order {a.order_id} is already {a.new_priority}. No change was needed.")
    pick = one(conn, """SELECT t.task_id, s.staff_id, s.full_name FROM task_task t JOIN hr_staff s ON s.staff_id=t.owner_id
                        WHERE t.task_type='PICK' AND t.target_key=? AND t.status IN ('OPEN','IN_PROGRESS','BLOCKED')""", a.order_id)
    card = [("Order", f"{a.order_id} for {o['customer']}"), ("Priority", f"{o['priority']} to {a.new_priority}"), ("Reason", a.reason),
            ("Notice", f"{pick['full_name']} (picker, {pick['task_id']}) is notified" if pick else "Nobody is picking it yet, so nobody is notified")]
    data = {"order_id": a.order_id, "old": o["priority"], "new": a.new_priority, "reason": a.reason, "picker_id": pick and pick["staff_id"]}
    return Draft(keep(order_id=a.order_id, new_priority=a.new_priority, reason=a.reason), data, f"Set {a.order_id} to {a.new_priority}", card)


# ------------------------------------------------------------------ ACT-23 pack
class Act23Args(BaseModel):
    order_id: str | None = Field(None, description="Fully picked order")
    owner_id: str | None = Field(None, description="Staff id of the packer")
    due_in_hours: int | None = Field(None, description="Hours from now until it is due (default 4)")


def commit_pack(conn, clock, d, corr):
    r = commit_task(conn, clock, d, corr)
    set_order_status(conn, d["order_id"], "PACKING", "PICKED")
    return r


@action("ACT-23", "Assign a packing and verification task for a picked order; the order becomes PACKING", Act23Args, commit=commit_pack, read_back=read_task)
def prepare_pack(conn, clock, a: Act23Args) -> Draft:
    missing = {}
    if not a.order_id:
        missing["order_id"] = orders_in(conn, "PICKED")
    owner = pick_owner(conn, clock, "PACKING", a.owner_id, missing)
    need(missing)
    o = get_order(conn, a.order_id)
    block_if_open(conn, "PACK_VERIFY", a.order_id, f"Order {a.order_id}")
    require_status(o, "PICKED", hint="Only a fully picked order can be packed.")
    lines = many(conn, "SELECT qty FROM erp_order_line WHERE order_id=?", a.order_id)
    return task_draft(conn, clock, "PACK_VERIFY", owner, keep(order_id=a.order_id, owner_id=owner["staff_id"], due_in_hours=a.due_in_hours),
                      title=f"Pack and verify order {a.order_id}", target_key=a.order_id, linked_ref=a.order_id, units=1, due_hours=a.due_in_hours,
                      card=ORDER_CARD(o, lines) + [("Effect", "The order becomes PACKING")],
                      done=f"the packing of order {a.order_id}", notice=f"Pack and verify order {a.order_id}.", extra={"order_id": a.order_id})


# ------------------------------------------------------------------ ACT-24 dispatch slot + loading
class Act24Args(BaseModel):
    order_id: str | None = Field(None, description="Packed order")
    dock_id: str | None = Field(None, description="Outbound dock, e.g. DOCK-3")
    start: str | None = Field(None, description="Slot start in IST as YYYY-MM-DD HH:MM")
    duration_min: int = Field(60, description="Minutes: 30 to 120, in steps of 30")
    carrier_id: str | None = Field(None, description="Carrier contact id, e.g. CAR-01")
    owner_id: str | None = Field(None, description="Staff id of the loader")


def commit_dispatch(conn, clock, d, corr):
    dsp = next_id(conn, "DSP")
    insert(conn, "tms_dispatch_slot", dict(dsp_id=dsp, order_id=d["order_id"], dock_id=d["dock_id"], carrier_id=d["carrier_id"], start_at=d["start_at"],
                                           end_at=d["end_at"], status="BOOKED", created_at=clock.now_iso()))
    r = commit_task(conn, clock, d, corr)
    return Result(r.ref, f"I've booked {d['dock_id']} for order {d['order_id']} (slot {dsp}) and assigned the loading to {d['owner_name']}.")


@action("ACT-24", "Book a dispatch dock slot with a carrier for a packed order and assign a loading task, together", Act24Args, commit=commit_dispatch, read_back=read_task)
def prepare_dispatch(conn, clock, a: Act24Args) -> Draft:
    missing = {}
    if not a.order_id:
        missing["order_id"] = orders_in(conn, "PACKED")
    if not a.dock_id:
        missing["dock_id"] = many(conn, "SELECT dock_id FROM tms_dock WHERE direction='OUTBOUND' AND active=1")
    if not a.carrier_id:
        missing["carrier_id"] = many(conn, "SELECT contact_id AS carrier_id, name FROM tms_contact WHERE kind='CARRIER' ORDER BY contact_id")
    if not a.start:
        missing["start"] = "slot date and time in IST, like 2026-12-13 14:00"
    owner = pick_owner(conn, clock, "LOADING", a.owner_id, missing)
    need(missing)
    o = get_order(conn, a.order_id)
    require_status(o, "PACKED", hint="Pack it first.")
    booked = one(conn, "SELECT dsp_id FROM tms_dispatch_slot WHERE order_id=? AND status='BOOKED'", a.order_id)
    if booked:
        raise Conflict(f"Order {a.order_id} already has a dispatch slot: {booked['dsp_id']}", existing_ref=booked["dsp_id"])
    block_if_open(conn, "LOADING", a.order_id, f"Order {a.order_id}")
    dock = one(conn, "SELECT * FROM tms_dock WHERE dock_id=? AND active=1", a.dock_id)
    if not dock or dock["direction"] != "OUTBOUND":
        raise Invalid(f"{a.dock_id} is not an active outbound dock", alternatives=many(conn, "SELECT dock_id FROM tms_dock WHERE direction='OUTBOUND' AND active=1"))
    car = one(conn, "SELECT name FROM tms_contact WHERE contact_id=? AND kind='CARRIER'", a.carrier_id)
    if not car:
        raise Invalid(f"{a.carrier_id} is not a carrier", alternatives=many(conn, "SELECT contact_id AS carrier_id, name FROM tms_contact WHERE kind='CARRIER'"))
    start, end = local_window(conn, clock, a.start, a.duration_min)
    clash = dock_clash(conn, "outbound", a.dock_id, start, end, a.order_id)
    if clash:
        raise Conflict(f"{a.dock_id} is already booked then: {clash['ref']} ({clock.local(clash['start_at'])} IST)", existing_ref=clash["ref"])
    lines = many(conn, "SELECT qty FROM erp_order_line WHERE order_id=?", a.order_id)
    draft = task_draft(conn, clock, "LOADING", owner, keep(order_id=a.order_id, dock_id=a.dock_id, start=a.start, duration_min=a.duration_min, carrier_id=a.carrier_id,
                                                           owner_id=owner["staff_id"]),
                       title=f"Load order {a.order_id} on {car['name']}", target_key=a.order_id, linked_ref=a.order_id, units=1, due_at=start,
                       card=ORDER_CARD(o, lines)[:2] + [("Carrier", f"{car['name']} ({a.carrier_id})"), ("Dock", a.dock_id),
                                                       ("Slot", f"{clock.local(start)} to {clock.local(end)[11:]} IST")],
                       done=f"the loading of order {a.order_id}", notice=f"Load order {a.order_id} on {car['name']} at {a.dock_id}.",
                       extra={"order_id": a.order_id, "dock_id": a.dock_id, "carrier_id": a.carrier_id, "start_at": start, "end_at": end})
    if o["cutoff_at"] and end > o["cutoff_at"]:
        draft.warnings.append(f"The slot ends after the order's cutoff of {clock.local(o['cutoff_at'])} IST.")
    return draft


# ------------------------------------------------------------------ ACT-25 handover
class Act25Args(BaseModel):
    order_id: str | None = Field(None, description="Packed or loaded order")
    carrier_id: str | None = Field(None, description="Carrier contact id")
    reference_no: str | None = Field(None, description="Shipment reference given by the manager. Never invent one")


def plan_dispatch(conn, order_id):
    """Which batches in which bins cover each order line: picking bins first, then earliest expiry. Usable stock only."""
    used, moves = {}, []
    totals = many(conn, "SELECT sku_id, SUM(qty) AS qty FROM erp_order_line WHERE order_id=? GROUP BY sku_id ORDER BY sku_id", order_id)
    for t in totals:
        left = t["qty"]
        rows = many(conn, """SELECT d.bin_id, d.batch_id, d.qty - COALESCE((SELECT SUM(c.qty) FROM v_commitment c WHERE c.from_loc=d.bin_id AND c.batch_id=d.batch_id),0) AS free
                             FROM v_stock_detail d WHERE d.sku_id=? AND d.stock_status='AVAILABLE'
                             ORDER BY d.zone_type<>'PICK', d.expiry_date IS NULL, d.expiry_date, d.received_date, d.batch_id, d.bin_id""", t["sku_id"])
        for r in rows:
            take = min(left, r["free"] - used.get((r["bin_id"], r["batch_id"]), 0))
            if take > 0:
                moves.append({"sku_id": t["sku_id"], "batch_id": r["batch_id"], "bin_id": r["bin_id"], "qty": take})
                used[(r["bin_id"], r["batch_id"])] = used.get((r["bin_id"], r["batch_id"]), 0) + take
                left -= take
            if not left:
                break
        if left:
            raise Invalid(f"Only {t['qty'] - left} usable units of {t['sku_id']} are on hand for the {t['qty']} the order needs", sku_id=t["sku_id"], short_by=left)
    return moves


def commit_handover(conn, clock, d, corr):
    from app.actions.common import move_stock
    hov = next_id(conn, "HOV")
    insert(conn, "tms_handover", dict(hov_id=hov, order_id=d["order_id"], carrier_id=d["carrier_id"], reference_no=d["reference_no"], handed_over_at=clock.now_iso(),
                                      created_at=clock.now_iso()))
    set_order_status(conn, d["order_id"], "DISPATCHED", "PACKED", "LOADED")
    conn.execute("UPDATE erp_order SET dispatched_at=? WHERE order_id=?", (clock.now_iso(), d["order_id"]))
    conn.execute("UPDATE tms_dispatch_slot SET status='COMPLETED' WHERE order_id=? AND status='BOOKED'", (d["order_id"],))
    for m in d["moves"]:
        move_stock(conn, clock, corr, mtype="DISPATCH", sku_id=m["sku_id"], batch_id=m["batch_id"], from_loc=m["bin_id"], to_loc="EXT", qty=m["qty"], ref=hov)
    history(conn, clock, corr, d["order_id"], f"Handed over to {d['carrier_name']}, reference {d['reference_no']}", old="PACKED", new="DISPATCHED")
    return Result(hov, f"I've recorded the handover of order {d['order_id']} to {d['carrier_name']}; it is now DISPATCHED.")


def read_handover(conn, ref):
    h = one(conn, "SELECT h.*, o.status AS order_status FROM tms_handover h JOIN erp_order o ON o.order_id=h.order_id WHERE h.hov_id=?", ref)
    return h if h and h["order_status"] == "DISPATCHED" else None


@action("ACT-25", "Record the shipment handover of a packed or loaded order to a carrier; it becomes DISPATCHED and its stock leaves", Act25Args,
        commit=commit_handover, read_back=read_handover)
def prepare_handover(conn, clock, a: Act25Args) -> Draft:
    missing = {}
    if not a.order_id:
        missing["order_id"] = orders_in(conn, "PACKED", "LOADED")
    if not a.carrier_id:
        missing["carrier_id"] = many(conn, "SELECT contact_id AS carrier_id, name FROM tms_contact WHERE kind='CARRIER' ORDER BY contact_id")
    if not a.reference_no:
        missing["reference_no"] = "the carrier's shipment reference number (I will not make one up)"
    need(missing)
    o = get_order(conn, a.order_id)
    require_status(o, "PACKED", "LOADED", hint="Only a packed or loaded order can be handed over.")
    car = one(conn, "SELECT name FROM tms_contact WHERE contact_id=? AND kind='CARRIER'", a.carrier_id)
    if not car:
        raise Invalid(f"{a.carrier_id} is not a carrier")
    used = one(conn, "SELECT order_id FROM tms_handover WHERE reference_no=?", a.reference_no)
    if used:
        raise Conflict(f"Reference {a.reference_no} is already used for order {used['order_id']}", existing_ref=used["order_id"])
    slot = one(conn, "SELECT dsp_id, carrier_id FROM tms_dispatch_slot WHERE order_id=? AND status='BOOKED'", a.order_id)
    if slot and slot["carrier_id"] != a.carrier_id:
        raise Invalid(f"The booked slot {slot['dsp_id']} is with {slot['carrier_id']}, not {a.carrier_id}")
    moves = plan_dispatch(conn, a.order_id)
    units = sum(m["qty"] for m in moves)
    card = [("Order", f"{a.order_id} for {o['customer']}"), ("Carrier", f"{car['name']} ({a.carrier_id})"), ("Reference", a.reference_no),
            ("Stock leaving", f"{units} units from {len(moves)} batch/bin picks: " + "; ".join(f"{sku_name(conn, m['sku_id'])} {m['qty']} from {m['bin_id']}" for m in moves[:6])),
            ("Effect", "The order becomes DISPATCHED, its stock is deducted and its reservation released, all together"),
            ("Note", "This records the handover you tell me happened. It does not confirm anything physically.")]
    data = {"order_id": a.order_id, "carrier_id": a.carrier_id, "carrier_name": car["name"], "reference_no": a.reference_no, "moves": moves}
    return Draft(keep(order_id=a.order_id, carrier_id=a.carrier_id, reference_no=a.reference_no), data, f"Hand over {a.order_id} to {car['name']}", card)


# ------------------------------------------------------------------ ACT-26 return inspection
class Act26Args(BaseModel):
    return_id: str | None = Field(None, description="Return reference, e.g. RTN-000001")
    quantity: int | None = Field(None, description="Units to inspect. Default: the whole return")
    owner_id: str | None = Field(None, description="Staff id of the returns inspector")
    due_in_hours: int | None = Field(None, description="Hours from now until it is due (default 4)")


@action("ACT-26", "Create a return inspection and restocking task for a returned item", Act26Args, commit=commit_task, read_back=read_task)
def prepare_return(conn, clock, a: Act26Args) -> Draft:
    missing = {}
    if not a.return_id:
        missing["return_id"] = many(conn, "SELECT rtn_id AS return_id, sku_id, qty, reason FROM wms_return WHERE status='RECEIVED' ORDER BY rtn_id")
    owner = pick_owner(conn, clock, "RETURNS", a.owner_id, missing)
    need(missing)
    r = one(conn, "SELECT * FROM wms_return WHERE rtn_id=?", a.return_id)
    if not r:
        raise Invalid(f"There is no return {a.return_id}")
    if r["status"] != "RECEIVED":
        raise Invalid(f"{a.return_id} is already {r['status'].lower()}")
    qty = a.quantity if a.quantity is not None else r["qty"]
    if not 0 < qty <= r["qty"]:
        raise Invalid(f"{a.return_id} came back with {r['qty']} units; {qty} were asked for", max_quantity=r["qty"])
    block_if_open(conn, "RETURN_INSPECTION", a.return_id, f"Return {a.return_id}")
    name = sku_name(conn, r["sku_id"])
    return task_draft(conn, clock, "RETURN_INSPECTION", owner, keep(return_id=a.return_id, quantity=qty, owner_id=owner["staff_id"], due_in_hours=a.due_in_hours),
                      title=f"Inspect return {a.return_id}", target_key=a.return_id, linked_ref=a.return_id, units=qty, due_hours=a.due_in_hours,
                      card=[("Return", f"{a.return_id} from order {r['order_id']}"), ("Item", f"{name} ({r['sku_id']}), {qty} units"), ("Reason", r["reason"]),
                            ("Effect", "Stays unusable in the returns zone until the inspection is closed")],
                      done=f"the inspection of return {a.return_id}", notice=f"Inspect {qty} units of {name} returned on order {r['order_id']}.",
                      proposed=["quantity"] if a.quantity is None else [])