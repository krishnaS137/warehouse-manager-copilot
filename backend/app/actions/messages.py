"""ACT-30 daily summary to the operations manager, EXT-01 message to a supplier or carrier. Both write a mock outbox row only: nothing is sent anywhere."""
import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.actions.base import Conflict, Draft, Invalid, Result, action, many, one
from app.actions.common import cfg, keep, need, notify, sku_name
from app.insights import run


def dup_key(conn, base: str, resend: bool):
    """The first message for a key uses it as is; an explicit resend adds |r2, |r3 ... A plain repeat is blocked."""
    found = many(conn, "SELECT msg_id, dup_key FROM task_outbox WHERE dup_key=? OR dup_key LIKE ?", base, base + "|r%")
    if found and not resend:
        raise Conflict(f"That message was already sent: {found[0]['msg_id']}. Say 'resend' if you want it sent again.", existing_ref=found[0]["msg_id"])
    return f"{base}|r{len(found) + 1}" if found else base


def commit_message(conn, clock, d, corr):
    msg = notify(conn, clock, corr, d["recipient_id"], d["subject"], d["body"], d["linked_ref"], d["purpose"], d["dup_key"], d["kind"])
    return Result(msg, d["done"])


def read_message(conn, ref):
    return one(conn, "SELECT * FROM task_outbox WHERE msg_id=?", ref)


# ------------------------------------------------------------------ ACT-30
class Act30Args(BaseModel):
    report_date: str | None = Field(None, description="IST date YYYY-MM-DD. Default: today")
    recipient_id: str | None = Field(None, description="Contact or staff id. Default: the operations manager")
    resend: bool = Field(False, description="True only if the manager explicitly asks to send it again")


def fmt(v, suffix=""):
    return "n/a" if v is None else f"{v}{suffix}"


def build_summary(conn, clock, day: str) -> str:
    """Every figure is the result of an insight, computed by code (NFR-1)."""
    today = clock.business_date()
    i2, i4 = run("INS-02", conn, clock, date=day), run("INS-04", conn, clock)
    i8 = run("INS-08", conn, clock, days=(date.fromisoformat(today) - date.fromisoformat(day)).days + 1)
    lines = [f"Daily summary for {day}", ""]
    for it in i2["items"]:
        lines.append(f"{it['kind'].title()}: planned {fmt(it['plan_units'])}, actual {it['actual_units']}, variance {fmt(it['variance_units'])} ({fmt(it['variance_pct'], '%')})")
    team = i8["metrics"]["team"]
    lines += [f"Low stock: {i4['metrics']['skus_low']} SKUs out of stock or below minimum, {i4['metrics']['pick_bins_low']} picking bins below minimum",
              f"Picking ({i8['period']}): {fmt(team['units_per_hour'])} units per hour against a standard of {team['standard_units_per_hour']}, accuracy {fmt(team['accuracy_pct'], '%')}"]
    overdue_tasks = conn.execute("SELECT COUNT(*) FROM task_task WHERE status IN ('OPEN','IN_PROGRESS','BLOCKED') AND due_at<?", (clock.now_iso(),)).fetchone()[0]
    overdue_deliveries = run("INS-01", conn, clock)["metrics"]["OVERDUE"]
    tickets = many(conn, "SELECT severity, COUNT(*) AS n FROM task_ticket WHERE status IN ('OPEN','IN_PROGRESS','ESCALATED') GROUP BY severity")
    start, end = clock.day_bounds(day)
    refs = [r["entity_ref"] for r in many(conn, "SELECT entity_ref FROM sys_audit WHERE event_type='WRITE_OK' AND ts>=? AND ts<? ORDER BY ts", start, end)]
    lines += [f"Overdue now: {overdue_deliveries} deliveries, {overdue_tasks} tasks",
              f"Open tickets: {sum(t['n'] for t in tickets)}" + "".join(f", {t['n']} {t['severity'].lower()}" for t in tickets),
              f"Records created or closed through the copilot that day: {len(refs)}" + (f" ({', '.join(refs)})" if refs else "")]
    notes = i2["missing"] + i8["missing"]
    return "\n".join(lines + ([""] + ["Note: " + n for n in notes] if notes else []))


@action("ACT-30", "Send the daily performance summary to the operations manager (a mock outbox message)", Act30Args, commit=commit_message, read_back=read_message)
def prepare_summary(conn, clock, a: Act30Args) -> Draft:
    today = clock.business_date()
    day = a.report_date or today
    try:
        if date.fromisoformat(day) > date.fromisoformat(today):
            raise Invalid(f"{day} is in the future")
    except ValueError:
        raise Invalid("Give the date as YYYY-MM-DD")
    rcpt = a.recipient_id or cfg(conn, "ops_manager_contact")
    who = one(conn, "SELECT name FROM tms_contact WHERE contact_id=?", rcpt) or one(conn, "SELECT full_name AS name FROM hr_staff WHERE staff_id=?", rcpt)
    if not who:
        raise Invalid(f"{rcpt} is not a known contact or staff member")
    key = dup_key(conn, f"SUMMARY|{day}|{rcpt}", a.resend)
    body, subject = build_summary(conn, clock, day), f"Daily summary {day}"
    data = {"kind": "DAILY_SUMMARY", "recipient_id": rcpt, "subject": subject, "body": body, "linked_ref": None, "purpose": "DAILY_SUMMARY", "dup_key": key,
            "done": f"I've sent the daily summary for {day} to {who['name']}."}
    card = [("To", f"{who['name']} ({rcpt})"), ("Subject", subject), ("Message", body), ("Effect", "A message is saved in the mock outbox. Nothing is sent outside the app.")]
    return Draft(keep(report_date=day, recipient_id=rcpt, resend=a.resend or None), data, subject, card)


# ------------------------------------------------------------------ EXT-01
class Ext01Args(BaseModel):
    recipient_type: Literal["SUPPLIER", "CARRIER"] | None = None
    delivery_id: str | None = Field(None, description="For a supplier: the delivery")
    order_id: str | None = Field(None, description="For a carrier: the order")
    purpose: Literal["LATE_DELIVERY_FOLLOWUP", "RESCHEDULE_REQUEST"] | None = None
    note: str | None = Field(None, description="Optional extra sentence, plain words only. No dates, quantities or references: code inserts those")
    resend: bool = Field(False, description="True only if the manager explicitly asks to send it again")


def compose(clock, purpose, person, facts: str, when: str | None, note: str | None) -> str:
    greeting = f"Dear {person or 'colleague'},"
    ask = ("It has not arrived. Could you confirm its status and a revised arrival time?" if purpose == "LATE_DELIVERY_FOLLOWUP"
           else "We would like to move it to a different time. Please reply with a time that suits you.")
    return "\n\n".join(p for p in (greeting, f"{facts}{when or ''}", ask, note, "Regards,\nWarehouse Operations, WH-01") if p)


@action("EXT-01", "Message a supplier or carrier about a delivery or order (a mock outbox message). Not one of the 30 required activities", Ext01Args,
        commit=commit_message, read_back=read_message)
def prepare_external(conn, clock, a: Ext01Args) -> Draft:
    missing = {}
    if not a.recipient_type:
        missing["recipient_type"] = ["SUPPLIER", "CARRIER"]
    if not a.purpose:
        missing["purpose"] = ["LATE_DELIVERY_FOLLOWUP", "RESCHEDULE_REQUEST"]
    if a.recipient_type == "SUPPLIER" and not a.delivery_id:
        missing["delivery_id"] = "the delivery"
    if a.recipient_type == "CARRIER" and not a.order_id:
        missing["order_id"] = "the order"
    need(missing)
    if a.note and re.search(r"\d", a.note):
        raise Invalid("The extra note cannot contain numbers. Dates, quantities and references are inserted by code from stored data, so leave them out.")
    if a.recipient_type == "SUPPLIER":
        d = one(conn, "SELECT * FROM tms_delivery WHERE delivery_id=?", a.delivery_id)
        if not d:
            raise Invalid(f"There is no delivery {a.delivery_id}")
        if d["status"] in ("RECEIVED", "CANCELLED"):
            raise Invalid(f"{a.delivery_id} is already {d['status'].lower()}, so there is nothing to chase")
        contact, target = d["supplier_id"], a.delivery_id
        items = "; ".join(f"{sku_name(conn, l['sku_id'])} x {l['expected_qty']}" for l in many(conn, "SELECT sku_id, expected_qty FROM tms_delivery_line WHERE delivery_id=? ORDER BY line_no", target))
        facts = f"Delivery {target} (purchase order {d['po_id']}) containing {items}"
        when = f" was expected on {clock.local(d['expected_at'])} IST." if d["expected_at"] else " has no confirmed arrival time."
    else:
        o = one(conn, "SELECT * FROM erp_order WHERE order_id=?", a.order_id)
        if not o:
            raise Invalid(f"There is no order {a.order_id}")
        if o["status"] in ("DISPATCHED", "CANCELLED"):
            raise Invalid(f"Order {a.order_id} is already {o['status'].lower()}")
        slot = one(conn, "SELECT * FROM tms_dispatch_slot WHERE order_id=? AND status='BOOKED'", a.order_id)
        if not slot:
            raise Invalid(f"Order {a.order_id} has no booked dispatch slot, so there is no carrier to write to. Book one with ACT-24.")
        contact, target = slot["carrier_id"], a.order_id
        facts = f"Order {target}"
        when = f" is booked on dock {slot['dock_id']} for {clock.local(slot['start_at'])} IST."
    c = one(conn, "SELECT * FROM tms_contact WHERE contact_id=?", contact)
    if not c or not c["email"]:
        raise Invalid(f"{c['name'] if c else contact} has no email address on file, so no message can be prepared")
    key = dup_key(conn, f"EXT|{target}|{a.purpose}|{clock.business_date()}", a.resend)
    subject = f"{a.purpose.replace('_', ' ').title()}: {target}"
    body = compose(clock, a.purpose, c["contact_person"], facts, when, a.note)
    data = {"kind": "EXTERNAL", "recipient_id": contact, "subject": subject, "body": body, "linked_ref": target, "purpose": a.purpose, "dup_key": key,
            "done": f"I've saved the message to {c['name']} in the outbox. It was not sent outside the app."}
    card = [("To", f"{c['name']} ({contact}), {c['contact_person']}, {c['email']}"), ("Subject", subject), ("Message", body),
            ("Effect", "A message is saved in the mock outbox. Nothing is sent outside the app.")]
    return Draft(keep(recipient_type=a.recipient_type, delivery_id=a.delivery_id, order_id=a.order_id, purpose=a.purpose, note=a.note, resend=a.resend or None), data,
                 f"Message {c['name']} about {target}", card)