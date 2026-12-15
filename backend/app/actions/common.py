"""Helpers every action shares (DRY): staff eligibility, task and notice writers, bin room, stock moves, time slots."""
from datetime import datetime, timedelta

from app.actions.base import Conflict, Draft, Invalid, NeedsInput, Result, many, one
from app.clock import to_iso
from app.db import next_id

HELD_ZONES = ("STAGING", "QUARANTINE", "DAMAGED", "RETURNS", "DISCREPANCY", "DOCK")   # never a normal storage destination
ROTATION = "ORDER BY d.expiry_date IS NULL, d.expiry_date, d.received_date, d.batch_id"   # earliest expiry first, then oldest receipt


def insert(conn, table: str, row: dict):
    conn.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))


def cfg(conn, key: str) -> str:
    return conn.execute("SELECT value FROM sys_setting WHERE key=?", (key,)).fetchone()[0]


def need(missing: dict, **proposal):
    """One question for everything still missing (AC-1). The candidates travel in `missing`."""
    if missing:
        raise NeedsInput("Still needed: " + ", ".join(missing), missing=missing, **({"proposal": proposal} if proposal else {}))


def keep(**kw) -> dict:
    return {k: v for k, v in kw.items() if v is not None}


# ---------------------------------------------------------------- people
def staff_with(conn, clock, skill: str) -> list[dict]:
    """Active staff holding the skill and on shift today (not on leave, not off)."""
    return many(conn, """SELECT s.staff_id, s.full_name AS name, r.shift_code FROM hr_roster r JOIN hr_staff s ON s.staff_id=r.staff_id
                         JOIN hr_staff_skill k ON k.staff_id=s.staff_id AND k.skill=?
                         WHERE r.work_date=? AND r.status='ON_SHIFT' AND s.active=1 ORDER BY s.staff_id""", skill, clock.business_date())


def why_not(conn, clock, staff_id: str, skill: str) -> str:
    s = one(conn, "SELECT full_name FROM hr_staff WHERE staff_id=? AND active=1", staff_id)
    if not s:
        return f"{staff_id} is not an active member of staff"
    if not one(conn, "SELECT 1 AS x FROM hr_staff_skill WHERE staff_id=? AND skill=?", staff_id, skill):
        return f"{s['full_name']} does not hold the {skill} skill"
    row = one(conn, "SELECT status FROM hr_roster WHERE staff_id=? AND work_date=?", staff_id, clock.business_date())
    return f"{s['full_name']} is {row['status'].lower().replace('_', ' ') if row else 'not rostered'} today"


def pick_owner(conn, clock, skill: str, owner_id: str | None, missing: dict) -> dict | None:
    """The chosen owner, or None (and the eligible people listed in `missing`) when none was named."""
    eligible = staff_with(conn, clock, skill)
    if owner_id is None:
        missing["owner_id"] = eligible
        return None
    owner = next((o for o in eligible if o["staff_id"] == owner_id), None)
    if not owner:
        raise Invalid(f"{why_not(conn, clock, owner_id, skill)}, so cannot take this task", eligible=eligible)
    return owner


def supervisor(conn, clock) -> dict | None:
    return (staff_with(conn, clock, "SUPERVISION") or [None])[0]


def controller(conn) -> dict | None:
    return one(conn, """SELECT s.staff_id, s.full_name AS name FROM hr_staff s JOIN hr_staff_skill k ON k.staff_id=s.staff_id AND k.skill='COUNTING'
                        WHERE s.active=1 ORDER BY s.staff_id LIMIT 1""")


def owner_warnings(conn, clock, owner: dict, task_type: str, units: float) -> list[str]:
    """Warnings, never blocks (D9): the person's shift is not running now; open work would exceed their shift hours."""
    out = []
    shift = one(conn, "SELECT * FROM hr_shift WHERE shift_code=?", owner["shift_code"])
    hhmm = clock.local(clock.now_iso())[11:16]
    if not shift["start_time"] <= hhmm < shift["end_time"]:
        out.append(f"{owner['name']}'s {owner['shift_code'].lower()} shift runs {shift['start_time']} to {shift['end_time']}; it is {hhmm} now.")
    rate = conn.execute("SELECT rate_per_hour FROM task_type_ref WHERE task_type=?", (task_type,)).fetchone()[0]
    open_hours = conn.execute("""SELECT COALESCE(SUM(t.work_units/f.rate_per_hour),0) FROM task_task t JOIN task_type_ref f USING(task_type)
                                 WHERE t.owner_id=? AND t.status IN ('OPEN','IN_PROGRESS','BLOCKED')""", (owner["staff_id"],)).fetchone()[0]
    total = open_hours + units / rate
    if total > shift["productive_hours"]:
        out.append(f"{owner['name']} would have {total:.1f} h of open work against {shift['productive_hours']:g} productive hours on shift.")
    return out


# ---------------------------------------------------------------- records, history, notices
def history(conn, clock, corr, ref, note, old=None, new=None, old_owner=None, new_owner=None):
    conn.execute("""INSERT INTO task_history(entity_ref,note,old_status,new_status,old_owner,new_owner,correlation_id,created_at)
                    VALUES (?,?,?,?,?,?,?,?)""", (ref, note, old, new, old_owner, new_owner, corr, clock.now_iso()))


def notify(conn, clock, corr, recipient, subject, body, ref=None, purpose=None, dup_key=None, kind="ASSIGNEE_NOTICE") -> str:
    msg = next_id(conn, "MSG")
    insert(conn, "task_outbox", dict(msg_id=msg, msg_kind=kind, recipient_id=recipient, subject=subject, body=body, linked_ref=ref, purpose=purpose,
                                     dup_key=dup_key, status="SENT", correlation_id=corr, created_at=clock.now_iso()))
    return msg


def notify_person(conn, clock, corr, person, subject, body, ref):
    if person:
        notify(conn, clock, corr, person["staff_id"], subject, body, ref, "NOTICE")


def open_task(conn, task_type: str, key: str) -> dict | None:
    return one(conn, """SELECT t.task_id, s.full_name AS owner, t.work_units AS qty FROM task_task t JOIN hr_staff s ON s.staff_id=t.owner_id
                        WHERE t.task_type=? AND t.target_key=? AND t.status IN ('OPEN','IN_PROGRESS','BLOCKED')""", task_type, key)


def block_if_open(conn, task_type: str, key: str, what: str):
    t = open_task(conn, task_type, key)
    if t:
        raise Conflict(f"{what} already has an open task: {t['task_id']} (assigned to {t['owner']}).", existing_ref=t["task_id"])


def task_draft(conn, clock, task_type, owner, inputs, *, title, target_key, linked_ref, units, card, done, notice,
               lines=(), due_hours=None, due_at=None, proposed=(), extra=None) -> Draft:
    """The preview for any 'create a task' action. `data` holds everything commit_task needs."""
    due = due_at or clock.plus(hours=due_hours or 4)
    data = {"task_type": task_type, "title": title, "owner_id": owner["staff_id"], "owner_name": owner["name"], "due_at": due, "units": units,
            "linked_ref": linked_ref, "target_key": target_key, "lines": list(lines), "notice": notice, "done": done, **(extra or {})}
    shown = list(card) + [("Assigned to", owner["name"]), ("Due", f"{clock.local(due)} IST"), ("Notice", "The assignee is notified when you approve")]
    return Draft(inputs, data, title, shown, owner_warnings(conn, clock, owner, task_type, units), list(proposed))


def commit_task(conn, clock, d, corr) -> Result:
    tsk = next_id(conn, "TSK")
    insert(conn, "task_task", dict(task_id=tsk, task_type=d["task_type"], title=d["title"], owner_id=d["owner_id"], priority="NORMAL", due_at=d["due_at"],
                                   status="OPEN", work_units=d["units"], linked_ref=d["linked_ref"], target_key=d["target_key"], created_by="copilot",
                                   created_at=clock.now_iso()))
    for n, line in enumerate(d["lines"], 1):
        insert(conn, "task_line", dict(task_id=tsk, line_no=n, sku_id=line["sku_id"], batch_id=line["batch_id"], qty=line["qty"],
                                       from_loc=line["from_loc"], to_loc=line["to_loc"]))
    history(conn, clock, corr, tsk, "Created by the copilot after manager approval", new="OPEN", new_owner=d["owner_id"])
    notify(conn, clock, corr, d["owner_id"], f"New task {tsk}: {d['title']}", f"{d['notice']} Due by {clock.local(d['due_at'])} IST.", tsk, "ASSIGNMENT",
           f"ASSIGN|{tsk}|{d['owner_id']}")
    return Result(tsk, f"I've assigned {d['done']} to {d['owner_name']}.")


def read_task(conn, ref):
    task = one(conn, "SELECT * FROM task_task WHERE task_id=?", ref)
    if task:
        task["lines"] = many(conn, "SELECT * FROM task_line WHERE task_id=? ORDER BY line_no", ref)
    return task


# ---------------------------------------------------------------- bins and stock
def room_for(conn, bin_id: str, exclude_ref: str | None = None) -> int:
    """Free units in the bin, less stock already on its way there (open tasks and requests), optionally ignoring one of them."""
    free = conn.execute("SELECT free_units FROM v_bin_load WHERE bin_id=?", (bin_id,)).fetchone()
    coming = conn.execute("SELECT COALESCE(SUM(qty),0) FROM v_commitment WHERE to_loc=? AND (? IS NULL OR ref<>?)", (bin_id, exclude_ref, exclude_ref)).fetchone()[0]
    return (free[0] if free else 0) - coming


def holds_other_sku(conn, bin_id: str, sku_id: str) -> bool:
    return bool(conn.execute("""SELECT 1 FROM wms_stock s JOIN wms_batch b ON b.batch_id=s.batch_id
                                WHERE s.bin_id=? AND s.qty>0 AND b.sku_id<>?""", (bin_id, sku_id)).fetchone())


def storage_problem(conn, bin_id: str, sku_id: str) -> str | None:
    """Why this bin cannot take this SKU as normal sellable stock (pick or reserve zones only, D12), or None."""
    b = one(conn, """SELECT b.bin_id, b.active, b.home_sku_id, z.zone_type FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code
                     WHERE b.bin_id=? AND z.wh_id='WH-01'""", bin_id)
    if not b or not b["active"]:
        return f"{bin_id} is not an active bin in this warehouse"
    if b["zone_type"] in HELD_ZONES:
        return f"{bin_id} is in a {b['zone_type'].lower()} zone; sellable stock goes only to picking or reserve bins"
    if b["home_sku_id"] and b["home_sku_id"] != sku_id:
        return f"{bin_id} is the picking bin for {b['home_sku_id']}"
    if holds_other_sku(conn, bin_id, sku_id):
        return f"{bin_id} already holds a different SKU"
    return None


def free_batches(conn, bin_id: str, sku_id: str, status: str = "AVAILABLE", exclude_ref: str | None = None) -> list[dict]:
    """Batches of a SKU in a bin with the given stock status, quantity net of open commitments, in rotation order."""
    rows = many(conn, f"""SELECT d.batch_id, d.expiry_date, d.qty - COALESCE((SELECT SUM(c.qty) FROM v_commitment c WHERE c.from_loc=d.bin_id
                            AND c.batch_id=d.batch_id AND (? IS NULL OR c.ref<>?)),0) AS free
                          FROM v_stock_detail d WHERE d.bin_id=? AND d.sku_id=? AND d.stock_status=? {ROTATION}""", exclude_ref, exclude_ref, bin_id, sku_id, status)
    return [r for r in rows if r["free"] > 0]


def allocate(batches: list[dict], qty: int) -> list[dict]:
    """Take qty from batches in order. Returns [{batch_id, qty, expiry_date}]; short if the batches cannot cover it."""
    out, need_ = [], qty
    for b in batches:
        take = min(need_, b["free"])
        out.append({"batch_id": b["batch_id"], "qty": take, "expiry_date": b["expiry_date"]})
        need_ -= take
        if need_ == 0:
            break
    return out


def move_stock(conn, clock, corr, *, mtype, sku_id, batch_id, from_loc, to_loc, qty, ref):
    """One stock movement: the balance on both ends and the ledger row, together (NFR-13). Locations: a bin, 'EXT' or 'WH-02'."""
    if from_loc == "WH-02":
        if conn.execute("UPDATE wms_wh2_stock SET qty=qty-? WHERE sku_id=? AND qty>=?", (qty, sku_id, qty)).rowcount != 1:
            raise Conflict(f"WH-02 no longer holds {qty} units of {sku_id}")
    elif from_loc != "EXT":
        if conn.execute("UPDATE wms_stock SET qty=qty-? WHERE batch_id=? AND bin_id=? AND qty>=?", (qty, batch_id, from_loc, qty)).rowcount != 1:
            raise Conflict(f"{from_loc} no longer holds {qty} units of batch {batch_id}")
    if to_loc == "WH-02":
        conn.execute("INSERT INTO wms_wh2_stock VALUES (?,?) ON CONFLICT(sku_id) DO UPDATE SET qty=qty+excluded.qty", (sku_id, qty))
    elif to_loc != "EXT":
        conn.execute("INSERT INTO wms_stock VALUES (?,?,?) ON CONFLICT(batch_id,bin_id) DO UPDATE SET qty=qty+excluded.qty", (batch_id, to_loc, qty))
    insert(conn, "wms_movement", dict(movement_id=next_id(conn, "MOV"), movement_type=mtype, sku_id=sku_id, batch_id=batch_id, from_loc=from_loc,
                                      to_loc=to_loc, qty=qty, source_ref=ref, correlation_id=corr, created_at=clock.now_iso()))


def sku_name(conn, sku_id: str) -> str:
    r = conn.execute("SELECT name FROM wms_sku WHERE sku_id=?", (sku_id,)).fetchone()
    return r[0] if r else sku_id


# ---------------------------------------------------------------- times and slots
def local_window(conn, clock, start_text: str, minutes: int) -> tuple[str, str]:
    """'YYYY-MM-DD HH:MM' (IST) + minutes -> (start, end) as UTC text. Future, inside operating hours, a valid length."""
    try:
        day, hhmm = start_text.strip().replace("T", " ").split()[:2]
        start = clock.local_to_iso(day, hhmm[:5])
    except Exception:
        raise Invalid("Give the start as a date and time in IST, like 2026-12-13 10:00")
    lo, hi, step = (int(cfg(conn, k)) for k in ("slot_min_min", "slot_max_min", "slot_step_min"))
    if not lo <= minutes <= hi or minutes % step:
        raise Invalid(f"A slot lasts {lo} to {hi} minutes, in steps of {step}")
    end = to_iso(datetime.fromisoformat(start.replace("Z", "+00:00")) + timedelta(minutes=minutes))
    if start <= clock.now_iso():
        raise Invalid(f"{clock.local(start)} IST is in the past")
    op_start, op_end = cfg(conn, "op_start"), cfg(conn, "op_end")
    if clock.local(start)[:10] != clock.local(end)[:10] or clock.local(start)[11:16] < op_start or clock.local(end)[11:16] > op_end:
        raise Invalid(f"The slot must fall inside operating hours, {op_start} to {op_end} IST")
    return start, end


def dock_clash(conn, kind: str, dock_id: str, start: str, end: str, owner_ref: str) -> dict | None:
    table, ref_col, owner_col = {"inbound": ("tms_appointment", "apt_id", "delivery_id"),
                                 "outbound": ("tms_dispatch_slot", "dsp_id", "order_id")}[kind]
    return one(conn, f"""SELECT {ref_col} AS ref, start_at, end_at FROM {table} WHERE dock_id=? AND status='BOOKED'
                         AND start_at<? AND end_at>? AND {owner_col}<>?""", dock_id, end, start, owner_ref)