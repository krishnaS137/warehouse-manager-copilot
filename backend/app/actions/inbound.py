"""ACT-11 appointment, ACT-12 unloading task, ACT-13 receipt discrepancy, ACT-14 quality inspection."""
from typing import Literal

from pydantic import BaseModel, Field

from app.actions.base import Conflict, Draft, Invalid, Result, action, many, one
from app.actions.common import (block_if_open, commit_task, controller, dock_clash, insert, keep, local_window, need, notify_person,
                                pick_owner, read_task, sku_name, task_draft)
from app.db import next_id


def open_deliveries(conn, limit=10):
    return many(conn, """SELECT d.delivery_id, c.name AS supplier, d.status, d.expected_at FROM tms_delivery d JOIN tms_contact c ON c.contact_id=d.supplier_id
                         WHERE d.status IN ('EXPECTED','SCHEDULED','ARRIVED','UNLOADING') ORDER BY d.expected_at IS NULL, d.expected_at LIMIT ?""", limit)


def get_delivery(conn, delivery_id):
    d = one(conn, """SELECT d.*, c.name AS supplier FROM tms_delivery d JOIN tms_contact c ON c.contact_id=d.supplier_id WHERE d.delivery_id=?""", delivery_id)
    if not d:
        raise Invalid(f"There is no delivery {delivery_id}")
    if d["status"] in ("RECEIVED", "CANCELLED"):
        raise Invalid(f"{delivery_id} is already {d['status'].lower()}")
    return d


# ------------------------------------------------------------------ ACT-11
class Act11Args(BaseModel):
    delivery_id: str | None = Field(None, description="Delivery to schedule, e.g. DLV-000123")
    dock_id: str | None = Field(None, description="Inbound dock, e.g. DOCK-1")
    start: str | None = Field(None, description="Start in IST as YYYY-MM-DD HH:MM")
    duration_min: int = Field(60, description="Length in minutes: 30 to 120, in steps of 30")


def commit_appointment(conn, clock, d, corr):
    if d["replaces"]:
        conn.execute("UPDATE tms_appointment SET status='RESCHEDULED' WHERE apt_id=?", (d["replaces"],))
    apt = next_id(conn, "APT")
    insert(conn, "tms_appointment", dict(apt_id=apt, delivery_id=d["delivery_id"], dock_id=d["dock_id"], start_at=d["start_at"], end_at=d["end_at"],
                                         status="BOOKED", created_at=clock.now_iso()))
    conn.execute("UPDATE tms_delivery SET status='SCHEDULED' WHERE delivery_id=? AND status='EXPECTED'", (d["delivery_id"],))
    return Result(apt, f"I've booked {d['dock_id']} for {d['supplier']}'s delivery {d['delivery_id']} from {clock.local(d['start_at'])} IST.")


@action("ACT-11", "Book or reschedule an inbound dock appointment for a delivery", Act11Args, commit=commit_appointment,
        read_back=lambda conn, ref: one(conn, "SELECT * FROM tms_appointment WHERE apt_id=? AND status='BOOKED'", ref))
def prepare_appointment(conn, clock, a: Act11Args) -> Draft:
    missing = {}
    if not a.delivery_id:
        missing["delivery_id"] = open_deliveries(conn)
    if not a.dock_id:
        missing["dock_id"] = many(conn, "SELECT dock_id FROM tms_dock WHERE direction='INBOUND' AND active=1")
    if not a.start:
        missing["start"] = "date and time in IST, like 2026-12-13 10:00"
    need(missing)
    d = get_delivery(conn, a.delivery_id)
    dock = one(conn, "SELECT * FROM tms_dock WHERE dock_id=? AND active=1", a.dock_id)
    if not dock or dock["direction"] != "INBOUND":
        raise Invalid(f"{a.dock_id} is not an active inbound dock", alternatives=many(conn, "SELECT dock_id FROM tms_dock WHERE direction='INBOUND' AND active=1"))
    start, end = local_window(conn, clock, a.start, a.duration_min)
    clash = dock_clash(conn, "inbound", a.dock_id, start, end, a.delivery_id)
    if clash:
        raise Conflict(f"{a.dock_id} is already booked then: {clash['ref']} ({clock.local(clash['start_at'])} to {clock.local(clash['end_at'])[11:]} IST)",
                       existing_ref=clash["ref"])
    old = one(conn, "SELECT apt_id, dock_id, start_at FROM tms_appointment WHERE delivery_id=? AND status='BOOKED'", a.delivery_id)
    card = [("Delivery", f"{a.delivery_id} from {d['supplier']}"), ("Dock", a.dock_id), ("From", f"{clock.local(start)} IST"), ("Until", f"{clock.local(end)[11:]} IST")]
    if old:
        card.append(("Replaces", f"{old['apt_id']} ({old['dock_id']}, {clock.local(old['start_at'])} IST), which is marked rescheduled"))
    card.append(("Notice", "Nobody is notified"))
    data = {"delivery_id": a.delivery_id, "supplier": d["supplier"], "dock_id": a.dock_id, "start_at": start, "end_at": end, "replaces": old and old["apt_id"]}
    return Draft(keep(delivery_id=a.delivery_id, dock_id=a.dock_id, start=a.start, duration_min=a.duration_min), data,
                 f"{'Reschedule' if old else 'Book'} dock for {a.delivery_id}", card)


# ------------------------------------------------------------------ ACT-12
class Act12Args(BaseModel):
    delivery_id: str | None = Field(None, description="Delivery to unload, e.g. DLV-000129")
    owner_id: str | None = Field(None, description="Staff id of the receiver")
    due_in_hours: int | None = Field(None, description="Hours from now until it is due (default 4)")


@action("ACT-12", "Assign an unloading and goods-receipt task for a delivery to a receiver", Act12Args, commit=commit_task, read_back=read_task)
def prepare_unloading(conn, clock, a: Act12Args) -> Draft:
    missing = {}
    if not a.delivery_id:
        missing["delivery_id"] = open_deliveries(conn)
    owner = pick_owner(conn, clock, "RECEIVING", a.owner_id, missing)
    need(missing)
    d = get_delivery(conn, a.delivery_id)
    block_if_open(conn, "UNLOADING_RECEIPT", a.delivery_id, f"Delivery {a.delivery_id}")
    lines = many(conn, "SELECT sku_id, expected_qty FROM tms_delivery_line WHERE delivery_id=? ORDER BY line_no", a.delivery_id)
    units = sum(x["expected_qty"] for x in lines)
    return task_draft(conn, clock, "UNLOADING_RECEIPT", owner, keep(delivery_id=a.delivery_id, owner_id=owner["staff_id"], due_in_hours=a.due_in_hours),
                      title=f"Unload and receive {a.delivery_id}", target_key=a.delivery_id, linked_ref=a.delivery_id, units=units, due_hours=a.due_in_hours,
                      card=[("Delivery", f"{a.delivery_id} from {d['supplier']}"), ("Status", d["status"]), ("Expected units", f"{units} on {len(lines)} lines")],
                      done=f"the unloading of {a.delivery_id} ({d['supplier']})", notice=f"Unload and receive delivery {a.delivery_id} from {d['supplier']}.")


# ------------------------------------------------------------------ ACT-13
class Act13Args(BaseModel):
    delivery_id: str | None = Field(None, description="Delivery with the receipt")
    sku_id: str | None = Field(None, description="SKU on the delivery")
    disc_type: Literal["MISSING", "EXCESS", "DAMAGED"] | None = None
    quantity: int | None = Field(None, description="Units. Code works out MISSING and EXCESS from expected and received; DAMAGED needs it")
    notes: str | None = None


def commit_discrepancy(conn, clock, d, corr):
    dsc = next_id(conn, "DSC")
    insert(conn, "wms_discrepancy", dict(dsc_id=dsc, delivery_id=d["delivery_id"], line_no=d["line_no"], disc_type=d["disc_type"], qty=d["quantity"],
                                         notes=d["notes"], status="OPEN", created_at=clock.now_iso()))
    notify_person(conn, clock, corr, controller(conn), f"Receipt discrepancy {dsc}", d["summary"], dsc)
    return Result(dsc, f"I've recorded {d['summary']}")


@action("ACT-13", "Record a goods-receipt discrepancy (missing, excess or damaged units) on a received delivery line", Act13Args, commit=commit_discrepancy,
        read_back=lambda conn, ref: one(conn, "SELECT * FROM wms_discrepancy WHERE dsc_id=?", ref))
def prepare_discrepancy(conn, clock, a: Act13Args) -> Draft:
    missing = {}
    if not a.delivery_id:
        missing["delivery_id"] = many(conn, """SELECT delivery_id, status FROM tms_delivery WHERE status IN ('RECEIVED','PARTIAL')
                                               ORDER BY received_at DESC LIMIT 10""")
    elif not a.sku_id:
        missing["sku_id"] = many(conn, "SELECT sku_id, expected_qty, received_qty FROM tms_delivery_line WHERE delivery_id=?", a.delivery_id)
    if not a.disc_type:
        missing["disc_type"] = ["MISSING", "EXCESS", "DAMAGED"]
    need(missing)
    if not one(conn, "SELECT 1 AS x FROM tms_delivery WHERE delivery_id=?", a.delivery_id):
        raise Invalid(f"There is no delivery {a.delivery_id}")
    line = one(conn, "SELECT * FROM tms_delivery_line WHERE delivery_id=? AND sku_id=?", a.delivery_id, a.sku_id)
    if not line:
        raise Invalid(f"{a.sku_id} is not on delivery {a.delivery_id}")
    if line["received_qty"] is None:
        raise Invalid(f"{a.delivery_id} has no receipt for {a.sku_id} yet. Close its unloading task first.")
    exp, got = line["expected_qty"], line["received_qty"]
    exact = {"MISSING": exp - got, "EXCESS": got - exp}.get(a.disc_type)
    if exact is not None and exact <= 0:
        raise Invalid(f"Nothing is {a.disc_type.lower()}: expected {exp}, received {got}")
    if a.disc_type == "DAMAGED" and a.quantity is None:
        need({"quantity": f"how many of the {got} received units are damaged"})
    qty = a.quantity if a.quantity is not None else exact
    if exact is not None and qty != exact:
        raise Invalid(f"{a.disc_type} must equal the difference between expected {exp} and received {got}, which is {exact}")
    if a.disc_type == "DAMAGED" and not 0 < qty <= got:
        raise Invalid(f"Damaged units must be between 1 and the {got} received")
    dup = one(conn, "SELECT dsc_id FROM wms_discrepancy WHERE delivery_id=? AND line_no=? AND disc_type=? AND status='OPEN'", a.delivery_id, line["line_no"], a.disc_type)
    if dup:
        raise Conflict(f"An open {a.disc_type.lower()} record already exists for that line: {dup['dsc_id']}", existing_ref=dup["dsc_id"])
    name = sku_name(conn, a.sku_id)
    summary = f"{qty} {a.disc_type.lower()} units of {name} on delivery {a.delivery_id} (expected {exp}, received {got})."
    data = {"delivery_id": a.delivery_id, "line_no": line["line_no"], "disc_type": a.disc_type, "quantity": qty, "notes": a.notes, "summary": summary}
    card = [("Delivery", a.delivery_id), ("Item", f"{name} ({a.sku_id})"), ("Type", a.disc_type), ("Quantity", f"{qty} units"), ("Expected / received", f"{exp} / {got}"),
            ("Notes", a.notes or "none"), ("Effect", "A discrepancy record is opened. Stock does not change."), ("Notice", "The inventory controller is notified")]
    return Draft(keep(delivery_id=a.delivery_id, sku_id=a.sku_id, disc_type=a.disc_type, quantity=qty, notes=a.notes), data, f"Record {a.disc_type.lower()} units on {a.delivery_id}",
                 card, proposed=["quantity"] if a.quantity is None else [])


# ------------------------------------------------------------------ ACT-14
class Act14Args(BaseModel):
    batch_id: str | None = Field(None, description="Received batch to inspect, e.g. LOT-261209-03")
    owner_id: str | None = Field(None, description="Staff id of the QC inspector")
    reason: str | None = Field(None, description="Why it needs inspecting")
    due_in_hours: int | None = Field(None, description="Hours from now until it is due (default 4)")


@action("ACT-14", "Create a quality inspection task for a received batch", Act14Args, commit=commit_task, read_back=read_task)
def prepare_inspection(conn, clock, a: Act14Args) -> Draft:
    missing = {}
    if not a.batch_id:
        missing["batch_id"] = "the batch to inspect"
    if not a.reason:
        missing["reason"] = "why it needs inspecting"
    owner = pick_owner(conn, clock, "QC", a.owner_id, missing)
    need(missing)
    b = one(conn, """SELECT b.batch_id, b.sku_id, k.name, SUM(s.qty) AS units FROM wms_batch b JOIN wms_sku k ON k.sku_id=b.sku_id
                     JOIN wms_stock s ON s.batch_id=b.batch_id WHERE b.batch_id=? GROUP BY b.batch_id""", a.batch_id)
    if not b or not b["units"]:
        raise Invalid(f"{a.batch_id} is not a received batch with stock in this warehouse")
    block_if_open(conn, "QUALITY_INSPECTION", a.batch_id, f"Batch {a.batch_id}")
    return task_draft(conn, clock, "QUALITY_INSPECTION", owner, keep(batch_id=a.batch_id, owner_id=owner["staff_id"], reason=a.reason, due_in_hours=a.due_in_hours),
                      title=f"Inspect batch {a.batch_id} ({b['name']})", target_key=a.batch_id, linked_ref=a.batch_id, units=1, due_hours=a.due_in_hours,
                      card=[("Batch", f"{a.batch_id}: {b['name']} ({b['sku_id']}), {b['units']} units"), ("Reason", a.reason), ("Effect", "No stock moves")],
                      done=f"the quality inspection of batch {a.batch_id}", notice=f"Inspect batch {a.batch_id} of {b['name']}. Reason: {a.reason}.")