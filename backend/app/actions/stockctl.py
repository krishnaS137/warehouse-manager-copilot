"""ACT-15 putaway, ACT-17 cycle count, ACT-18 adjustment request, ACT-19 quarantine or disposal request, ACT-20 transfer request."""
from typing import Literal

from pydantic import BaseModel, Field

from app.actions.base import Conflict, Draft, Invalid, Result, action, many, one
from app.actions.common import (ROTATION, commit_task, controller, free_batches, holds_other_sku, insert, keep, need, notify_person, pick_owner,
                                read_task, room_for, sku_name, storage_problem, task_draft)
from app.db import next_id


# ------------------------------------------------------------------ ACT-15 putaway
class Act15Args(BaseModel):
    sku_id: str | None = Field(None, description="SKU waiting in staging")
    quantity: int | None = Field(None, description="Units to put away. Default: everything staged and not already assigned")
    destination_bin_id: str | None = Field(None, description="Picking or reserve bin. Code proposes one if omitted")
    owner_id: str | None = Field(None, description="Staff id of the forklift operator")
    due_in_hours: int | None = Field(None, description="Hours from now until it is due (default 4)")


def staged_lines(conn, sku_id):
    """Received stock waiting in staging, net of putaways already open, in rotation order."""
    rows = many(conn, f"""SELECT d.bin_id, d.batch_id, d.expiry_date, d.qty - COALESCE((SELECT SUM(c.qty) FROM v_commitment c WHERE c.from_loc=d.bin_id
                            AND c.batch_id=d.batch_id),0) AS free FROM v_stock_detail d WHERE d.sku_id=? AND d.stock_status='STAGED' {ROTATION}, d.bin_id""", sku_id)
    return [r for r in rows if r["free"] > 0]


def destinations(conn, sku_id, qty):
    """Where a putaway of qty could go, in the order of the slotting rule (D19): home picking bin, same-SKU reserve bin, empty reserve bin."""
    out = []
    for bin_id, why in [(r["bin_id"], r["why"]) for r in many(conn, """
            SELECT b.bin_id, CASE WHEN b.home_sku_id=? THEN 'the SKU''s home picking bin'
                                  WHEN EXISTS (SELECT 1 FROM wms_stock s JOIN wms_batch x ON x.batch_id=s.batch_id WHERE s.bin_id=b.bin_id AND s.qty>0 AND x.sku_id=?)
                                       THEN 'a reserve bin already holding this SKU' ELSE 'an empty reserve bin' END AS why,
                   CASE WHEN b.home_sku_id=? THEN 0 WHEN z.zone_type='RESERVE' AND EXISTS (SELECT 1 FROM wms_stock s JOIN wms_batch x ON x.batch_id=s.batch_id
                        WHERE s.bin_id=b.bin_id AND s.qty>0 AND x.sku_id=?) THEN 1 ELSE 2 END AS rank
            FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.active=1 AND z.wh_id='WH-01' AND z.zone_type IN ('PICK','RESERVE')
              AND (b.home_sku_id=? OR b.home_sku_id IS NULL) ORDER BY rank, b.bin_id""", sku_id, sku_id, sku_id, sku_id, sku_id)]:
        if storage_problem(conn, bin_id, sku_id) is None and (room := room_for(conn, bin_id)) >= qty:
            out.append({"bin_id": bin_id, "why": why, "room": room})
    return out


@action("ACT-15", "Assign a putaway task that moves received stock from staging to a picking or reserve bin", Act15Args, commit=commit_task, read_back=read_task)
def prepare_putaway(conn, clock, a: Act15Args) -> Draft:
    missing = {}
    if not a.sku_id:
        missing["sku_id"] = many(conn, """SELECT sku_id, SUM(qty) AS staged_units FROM v_stock_detail WHERE stock_status='STAGED' GROUP BY sku_id""")
    owner = pick_owner(conn, clock, "FORKLIFT", a.owner_id, missing)
    need(missing)
    staged = staged_lines(conn, a.sku_id)
    total = sum(s["free"] for s in staged)
    if not total:
        raise Invalid(f"{a.sku_id} has no received stock waiting in staging")
    qty = a.quantity if a.quantity is not None else total
    if qty <= 0 or qty > total:
        raise Invalid(f"Only {total} units of {a.sku_id} are waiting in staging, not already assigned to a putaway; {qty} were asked for", max_quantity=total)
    options = destinations(conn, a.sku_id, qty)
    if a.destination_bin_id:
        problem = storage_problem(conn, a.destination_bin_id, a.sku_id)
        if problem:
            raise Invalid(problem, alternatives=options)
        room = room_for(conn, a.destination_bin_id)
        if room < qty:
            raise Invalid(f"{a.destination_bin_id} has room for only {room} units after open putaways; {qty} were asked for", alternatives=options)
        dest, why = a.destination_bin_id, "chosen by the manager"
    elif options:
        dest, why = options[0]["bin_id"], options[0]["why"]
    else:
        raise Invalid(f"No single picking or reserve bin has room for {qty} units of {a.sku_id}. Try a smaller quantity.")
    lines, need_ = [], qty
    for s in staged:
        take = min(need_, s["free"])
        lines.append({"batch_id": s["batch_id"], "qty": take, "expiry_date": s["expiry_date"], "sku_id": a.sku_id, "from_loc": s["bin_id"], "to_loc": dest})
        need_ -= take
        if not need_:
            break
    name = sku_name(conn, a.sku_id)
    return task_draft(conn, clock, "PUTAWAY", owner, keep(sku_id=a.sku_id, quantity=qty, destination_bin_id=dest, owner_id=owner["staff_id"], due_in_hours=a.due_in_hours),
                      title=f"Put away {name} to {dest}", target_key=f"{a.sku_id}>{dest}", linked_ref=dest, units=qty, lines=lines, due_hours=a.due_in_hours,
                      card=[("Item", f"{name} ({a.sku_id})"), ("Quantity", f"{qty} units"), ("From", ", ".join(sorted({l['from_loc'] for l in lines})) + " (staging)"),
                            ("To", f"{dest} ({why})")],
                      done=f"the putaway of {qty} units of {name} to {dest}", notice=f"Move {qty} units of {name} from staging to {dest}.",
                      proposed=[k for k, v in (("quantity", a.quantity), ("destination_bin_id", a.destination_bin_id)) if v is None])


# ------------------------------------------------------------------ ACT-17 cycle count
class Act17Args(BaseModel):
    scope_kind: Literal["SKU", "BIN", "ZONE"] | None = None
    scope_id: str | None = Field(None, description="The SKU id, bin id or zone code to count")
    owner_id: str | None = Field(None, description="Staff id of the counter")
    due_in_hours: int | None = Field(None, description="Hours from now until it is due (default 4)")


def scope_bins(conn, kind, target):
    """Bins to count, each with the SKU it holds (or its home SKU). Empty reserve bins have nothing to count and are left out."""
    if str(target).upper().startswith("WH-02"):
        raise Invalid("WH-02 is outside this warehouse and cannot be counted here")
    sql = {"BIN": "b.bin_id=?", "ZONE": "b.zone_code=?",
           "SKU": "(b.home_sku_id=? OR EXISTS (SELECT 1 FROM wms_stock s JOIN wms_batch x ON x.batch_id=s.batch_id WHERE s.bin_id=b.bin_id AND s.qty>0 AND x.sku_id=?))"}[kind]
    rows = many(conn, f"""SELECT b.bin_id, COALESCE(b.home_sku_id, (SELECT x.sku_id FROM wms_stock s JOIN wms_batch x ON x.batch_id=s.batch_id
                                                                    WHERE s.bin_id=b.bin_id AND s.qty>0 LIMIT 1)) AS sku_id,
                                 COALESCE((SELECT SUM(qty) FROM wms_stock WHERE bin_id=b.bin_id),0) AS expected_qty
                          FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.active=1 AND z.wh_id='WH-01' AND {sql} ORDER BY b.bin_id""",
                *([target, target] if kind == "SKU" else [target]))
    if not rows:
        raise Invalid(f"There is no {kind.lower()} {target} in this warehouse, or it holds nothing to count")
    return [r for r in rows if r["sku_id"]]


def commit_count(conn, clock, d, corr):
    r = commit_task(conn, clock, d, corr)
    for b in d["bins"]:
        insert(conn, "wms_count", dict(cnt_id=next_id(conn, "CNT"), bin_id=b["bin_id"], sku_id=b["sku_id"], expected_qty=b["expected_qty"], status="PLANNED",
                                       task_id=r.ref, created_at=clock.now_iso()))
    return r


@action("ACT-17", "Assign a cycle-count task for a SKU, a bin or a whole zone", Act17Args, commit=commit_count, read_back=read_task)
def prepare_count(conn, clock, a: Act17Args) -> Draft:
    missing = {}
    if not a.scope_kind or not a.scope_id:
        missing["scope"] = "a SKU id, a bin id or a zone code"
    owner = pick_owner(conn, clock, "COUNTING", a.owner_id, missing)
    need(missing)
    bins = scope_bins(conn, a.scope_kind, a.scope_id)
    busy = many(conn, f"SELECT bin_id, cnt_id FROM wms_count WHERE status='PLANNED' AND bin_id IN ({','.join('?' * len(bins))})", *[b["bin_id"] for b in bins])
    if busy:
        raise Conflict("A count is already open for " + ", ".join(f"{x['bin_id']} ({x['cnt_id']})" for x in busy), existing_ref=busy[0]["cnt_id"])
    listed = ", ".join(b["bin_id"] for b in bins[:8]) + (f" and {len(bins) - 8} more" if len(bins) > 8 else "")
    return task_draft(conn, clock, "CYCLE_COUNT", owner, keep(scope_kind=a.scope_kind, scope_id=a.scope_id, owner_id=owner["staff_id"], due_in_hours=a.due_in_hours),
                      title=f"Count {a.scope_kind.lower()} {a.scope_id}", target_key=f"{a.scope_kind}:{a.scope_id}", linked_ref=a.scope_id, units=len(bins),
                      due_hours=a.due_in_hours, card=[("Scope", f"{a.scope_kind.lower()} {a.scope_id}"), ("Bins to count", f"{len(bins)}: {listed}"), ("Effect", "No stock changes")],
                      done=f"the count of {a.scope_kind.lower()} {a.scope_id} ({len(bins)} bins)", notice=f"Count {len(bins)} bins: {listed}.", extra={"bins": bins})


# ------------------------------------------------------------------ ACT-18 adjustment request
class Act18Args(BaseModel):
    sku_id: str | None = Field(None, description="SKU of the counted bin")
    bin_id: str | None = Field(None, description="Bin with the verified count difference")
    batch_id: str | None = Field(None, description="Batch to adjust. Needed only if the bin holds several batches")
    reason: str | None = Field(None, description="Why the stock differs")


def latest_count(conn, bin_id, sku_id):
    return one(conn, """SELECT * FROM wms_count WHERE bin_id=? AND sku_id=? AND status='COMPLETED' ORDER BY completed_at DESC, cnt_id DESC LIMIT 1""", bin_id, sku_id)


def commit_adjustment(conn, clock, d, corr):
    adj = next_id(conn, "ADJ")
    insert(conn, "wms_adjustment_request", dict(adj_id=adj, cnt_id=d["cnt_id"], bin_id=d["bin_id"], sku_id=d["sku_id"], batch_id=d["batch_id"],
                                                qty_change=d["qty_change"], reason=d["reason"], status="PENDING", created_at=clock.now_iso()))
    notify_person(conn, clock, corr, controller(conn), f"Adjustment request {adj}", d["summary"], adj)
    return Result(adj, f"I've raised {d['summary']}")


@action("ACT-18", "Raise a stock adjustment request for the latest verified count difference of a bin", Act18Args, commit=commit_adjustment,
        read_back=lambda conn, ref: one(conn, "SELECT * FROM wms_adjustment_request WHERE adj_id=?", ref))
def prepare_adjustment(conn, clock, a: Act18Args) -> Draft:
    missing = {}
    if not (a.sku_id and a.bin_id):
        missing["sku_id_and_bin_id"] = many(conn, """SELECT c.bin_id, c.sku_id, c.expected_qty, c.counted_qty FROM wms_count c WHERE c.status='COMPLETED'
                      AND c.counted_qty<>c.expected_qty AND c.cnt_id=(SELECT cnt_id FROM wms_count x WHERE x.bin_id=c.bin_id AND x.sku_id=c.sku_id AND x.status='COMPLETED'
                      ORDER BY completed_at DESC, cnt_id DESC LIMIT 1) AND NOT EXISTS (SELECT 1 FROM wms_adjustment_request r WHERE r.cnt_id=c.cnt_id AND r.status='PENDING')
                      ORDER BY c.completed_at DESC LIMIT 10""")
    if not a.reason:
        missing["reason"] = "why the stock differs"
    need(missing)
    c = latest_count(conn, a.bin_id, a.sku_id)
    if not c:
        raise Invalid(f"There is no completed count for {a.sku_id} in {a.bin_id}, so there is no verified discrepancy")
    change = c["counted_qty"] - c["expected_qty"]
    if change == 0:
        raise Invalid(f"The latest count of {a.bin_id} ({c['cnt_id']}) matched the system quantity, so there is nothing to adjust")
    dup = one(conn, "SELECT adj_id FROM wms_adjustment_request WHERE cnt_id=? AND status='PENDING'", c["cnt_id"])
    if dup:
        raise Conflict(f"An adjustment for that count is already pending: {dup['adj_id']}", existing_ref=dup["adj_id"])
    batches = many(conn, "SELECT s.batch_id, s.qty FROM wms_stock s JOIN wms_batch b ON b.batch_id=s.batch_id WHERE s.bin_id=? AND b.sku_id=? AND s.qty>0 ORDER BY s.batch_id", a.bin_id, a.sku_id)
    if a.batch_id is None:
        if len(batches) != 1:
            need({"batch_id": batches or "no batch of this SKU is in the bin"})
        a = a.model_copy(update={"batch_id": batches[0]["batch_id"]})
    held = next((b["qty"] for b in batches if b["batch_id"] == a.batch_id), None)
    if held is None:
        raise Invalid(f"Batch {a.batch_id} is not in {a.bin_id}", alternatives=batches)
    if change < 0 and held < -change:
        raise Invalid(f"Batch {a.batch_id} holds only {held} units, so it cannot lose {-change}. Name another batch.", alternatives=batches)
    if change > 0 and room_for(conn, a.bin_id) < change:
        raise Invalid(f"{a.bin_id} has no room for {change} more units")
    name = sku_name(conn, a.sku_id)
    summary = f"an adjustment of {change:+d} units of {name} in {a.bin_id} (count {c['cnt_id']}: expected {c['expected_qty']}, counted {c['counted_qty']})."
    data = {"cnt_id": c["cnt_id"], "bin_id": a.bin_id, "sku_id": a.sku_id, "batch_id": a.batch_id, "qty_change": change, "reason": a.reason, "summary": summary}
    card = [("Item", f"{name} ({a.sku_id})"), ("Bin / batch", f"{a.bin_id} / {a.batch_id}"), ("Count", f"{c['cnt_id']}: expected {c['expected_qty']}, counted {c['counted_qty']}"),
            ("Proposed change", f"{change:+d} units (calculated by code)"), ("Reason", a.reason), ("Effect", "A pending request. Stock changes only when it is fulfilled."),
            ("Notice", "The inventory controller is notified")]
    return Draft(keep(sku_id=a.sku_id, bin_id=a.bin_id, batch_id=a.batch_id, reason=a.reason), data, f"Adjust {a.bin_id} by {change:+d}", card)


# ------------------------------------------------------------------ ACT-19 quarantine / disposal
class Act19Args(BaseModel):
    request_type: Literal["QUARANTINE", "DISPOSAL"] | None = None
    bin_id: str | None = Field(None, description="Bin the stock is in")
    batch_id: str | None = Field(None, description="Batch to move")
    quantity: int | None = Field(None, description="Units. Default: all free units of that batch in the bin")
    reason: Literal["EXPIRED", "DAMAGED", "QUALITY_FAIL", "OTHER"] | None = None
    note: str | None = Field(None, description="Required when the reason is DAMAGED")
    target_bin_id: str | None = Field(None, description="Quarantine bin or damaged-zone bin. Code proposes one if omitted")


def commit_disposal(conn, clock, d, corr):
    qdr = next_id(conn, "QDR")
    insert(conn, "wms_disposal_request", dict(qdr_id=qdr, request_type=d["request_type"], bin_id=d["bin_id"], batch_id=d["batch_id"], sku_id=d["sku_id"], qty=d["quantity"],
                                              reason=d["reason"], note=d["note"], target_bin_id=d["target_bin_id"], status="PENDING", created_at=clock.now_iso()))
    notify_person(conn, clock, corr, controller(conn), f"{d['request_type'].title()} request {qdr}", d["summary"], qdr)
    return Result(qdr, f"I've raised {d['summary']}")


@action("ACT-19", "Request quarantine or disposal of damaged, expired or failed stock", Act19Args, commit=commit_disposal,
        read_back=lambda conn, ref: one(conn, "SELECT * FROM wms_disposal_request WHERE qdr_id=?", ref))
def prepare_disposal(conn, clock, a: Act19Args) -> Draft:
    missing = {}
    for key in ("request_type", "bin_id", "batch_id", "reason"):
        if getattr(a, key) is None:
            missing[key] = {"request_type": ["QUARANTINE", "DISPOSAL"], "reason": ["EXPIRED", "DAMAGED", "QUALITY_FAIL", "OTHER"]}.get(key, f"the {key.replace('_', ' ')}")
    need(missing)
    src = one(conn, "SELECT * FROM v_stock_detail WHERE bin_id=? AND batch_id=?", a.bin_id, a.batch_id)
    if not src:
        raise Invalid(f"{a.bin_id} holds no stock of batch {a.batch_id}")
    if src["zone_type"] in ("QUARANTINE", "DAMAGED"):
        raise Invalid(f"That stock is already in the {src['zone_type'].lower()} zone")
    free = sum(b["free"] for b in free_batches(conn, a.bin_id, src["sku_id"], src["stock_status"]) if b["batch_id"] == a.batch_id)
    qty = a.quantity if a.quantity is not None else free
    if qty <= 0 or qty > free:
        raise Invalid(f"{a.bin_id} has {free} free units of batch {a.batch_id} (the rest is committed to open work); {qty} were asked for", max_quantity=free)
    if a.reason == "EXPIRED" and not (src["expiry_date"] and src["expiry_date"] <= clock.business_date()):
        raise Invalid(f"Batch {a.batch_id} has not expired (expiry {src['expiry_date'] or 'unknown'}), so EXPIRED is not a valid reason")
    if a.reason == "DAMAGED" and not a.note:
        need({"note": "a note describing the damage"})
    zone = "QUARANTINE" if a.request_type == "QUARANTINE" else "DAMAGED"
    candidates = [r["bin_id"] for r in many(conn, """SELECT b.bin_id FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code
                                                     WHERE z.zone_type=? AND z.wh_id='WH-01' AND b.active=1 ORDER BY b.bin_id""", zone)]
    fits = [b for b in candidates if room_for(conn, b) >= qty and not holds_other_sku(conn, b, src["sku_id"])]
    if a.target_bin_id:
        if a.target_bin_id not in candidates:
            raise Invalid(f"{a.target_bin_id} is not a {zone.lower()}-zone bin", alternatives=fits)
        if a.target_bin_id not in fits:
            raise Invalid(f"{a.target_bin_id} cannot take {qty} units of this SKU (no room, or it holds another SKU)", alternatives=fits)
        target = a.target_bin_id
    elif fits:
        target = fits[0]
    else:
        raise Invalid(f"No {zone.lower()}-zone bin has room for {qty} units of this SKU", max_quantity=max((room_for(conn, b) for b in candidates), default=0))
    warnings = []
    if src["stock_status"] == "AVAILABLE":
        sku = one(conn, "SELECT available FROM v_sku_stock WHERE sku_id=?", src["sku_id"])
        if sku["available"] - qty < 0:
            orders = [r["order_id"] for r in many(conn, """SELECT DISTINCT l.order_id FROM erp_order_line l JOIN erp_order o ON o.order_id=l.order_id
                                                           WHERE l.sku_id=? AND o.status NOT IN ('DISPATCHED','CANCELLED') ORDER BY l.order_id LIMIT 6""", src["sku_id"])]
            warnings.append(f"Removing these units leaves open orders short of {src['sku_id']}: {', '.join(orders)}.")
    dup = one(conn, "SELECT qdr_id FROM wms_disposal_request WHERE bin_id=? AND batch_id=? AND request_type=? AND status='PENDING'", a.bin_id, a.batch_id, a.request_type)
    if dup:
        raise Conflict(f"A {a.request_type.lower()} request for that stock is already pending: {dup['qdr_id']}", existing_ref=dup["qdr_id"])
    name = sku_name(conn, src["sku_id"])
    summary = f"a {a.request_type.lower()} request for {qty} units of {name} (batch {a.batch_id}) from {a.bin_id} to {target}."
    data = {"request_type": a.request_type, "bin_id": a.bin_id, "batch_id": a.batch_id, "sku_id": src["sku_id"], "quantity": qty, "reason": a.reason, "note": a.note,
            "target_bin_id": target, "summary": summary}
    card = [("Type", a.request_type), ("Item", f"{name} ({src['sku_id']}), batch {a.batch_id}"), ("Quantity", f"{qty} units"), ("From", a.bin_id),
            ("To", f"{target} ({zone.lower()} zone)"), ("Reason", a.reason + (f": {a.note}" if a.note else "")),
            ("Effect", "A pending request. Units move only when it is fulfilled."), ("Notice", "The inventory controller is notified")]
    return Draft(keep(request_type=a.request_type, bin_id=a.bin_id, batch_id=a.batch_id, quantity=qty, reason=a.reason, note=a.note, target_bin_id=target), data,
                 f"{a.request_type.title()} {qty} units from {a.bin_id}", card, warnings, [k for k, v in (("quantity", a.quantity), ("target_bin_id", a.target_bin_id)) if v is None])


# ------------------------------------------------------------------ ACT-20 transfer request
class Act20Args(BaseModel):
    sku_id: str | None = None
    quantity: int | None = None
    from_loc: str | None = Field(None, description="Source bin id, or WH-02")
    to_loc: str | None = Field(None, description="Destination bin id, or WH-02")
    batch_id: str | None = Field(None, description="Batch to move (bin sources only). Code picks the earliest-expiry batch that covers the quantity")


def commit_transfer(conn, clock, d, corr):
    trf = next_id(conn, "TRF")
    insert(conn, "wms_transfer_request", dict(trf_id=trf, transfer_type=d["transfer_type"], sku_id=d["sku_id"], batch_id=d["batch_id"], qty=d["quantity"],
                                              from_loc=d["from_loc"], to_loc=d["to_loc"], status="PENDING", created_at=clock.now_iso()))
    notify_person(conn, clock, corr, controller(conn), f"Transfer request {trf}", d["summary"], trf)
    return Result(trf, f"I've raised {d['summary']}")


@action("ACT-20", "Request a stock transfer: bin to bin, WH-01 to WH-02, or WH-02 to WH-01", Act20Args, commit=commit_transfer,
        read_back=lambda conn, ref: one(conn, "SELECT * FROM wms_transfer_request WHERE trf_id=?", ref))
def prepare_transfer(conn, clock, a: Act20Args) -> Draft:
    missing = {k: f"the {k.replace('_', ' ')}" for k in ("sku_id", "quantity", "from_loc", "to_loc") if getattr(a, k) is None}
    need(missing)
    f, t = a.from_loc.upper(), a.to_loc.upper()
    if f == t:
        raise Invalid("The source and the destination are the same")
    for loc in (f, t):
        if loc.startswith("WH-") and loc not in ("WH-01", "WH-02"):
            raise Invalid(f"{loc} is another site. Only WH-01 and WH-02 are in scope")
    if "WH-01" in (f, t):
        raise Invalid("Name a bin in this warehouse (WH-01) instead of WH-01 itself")
    sku = one(conn, "SELECT * FROM wms_sku WHERE sku_id=?", a.sku_id)
    if not sku:
        raise Invalid(f"There is no SKU {a.sku_id}")
    if a.quantity <= 0:
        raise Invalid("The quantity must be above zero")
    ttype = "FROM_WH02" if f == "WH-02" else "TO_WH02" if t == "WH-02" else "BIN_TO_BIN"
    batch = None
    if ttype == "FROM_WH02":
        pending = conn.execute("SELECT COALESCE(SUM(qty),0) FROM wms_transfer_request WHERE transfer_type='FROM_WH02' AND status='PENDING' AND sku_id=?", (a.sku_id,)).fetchone()[0]
        have = (conn.execute("SELECT qty FROM wms_wh2_stock WHERE sku_id=?", (a.sku_id,)).fetchone() or [0])[0] - pending
        if have < a.quantity:
            raise Invalid(f"WH-02 has {max(have, 0)} units of {a.sku_id} available; {a.quantity} were asked for", max_quantity=max(have, 0))
        if sku["is_perishable"]:
            raise Invalid(f"{a.sku_id} is perishable and WH-02 keeps no expiry dates, so it cannot be received here safely")
    else:
        src = one(conn, "SELECT z.zone_type FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE b.bin_id=? AND z.wh_id='WH-01'", f)
        if not src:
            raise Invalid(f"{f} is not a bin in this warehouse")
        batches = free_batches(conn, f, a.sku_id)
        if a.batch_id:
            batches = [b for b in batches if b["batch_id"] == a.batch_id]
        fit = next((b for b in batches if b["free"] >= a.quantity), None)
        if not fit:
            raise Invalid(f"{f} has no single batch of {a.sku_id} with {a.quantity} usable units free (usable stock only, net of open work)",
                          alternatives=[{"batch_id": b["batch_id"], "free": b["free"]} for b in batches])
        batch = fit["batch_id"]
    if ttype != "TO_WH02":
        problem = storage_problem(conn, t, a.sku_id)
        if problem:
            raise Invalid(problem + (". Use ACT-19 to move stock into quarantine or damaged zones" if "zone" in problem else ""))
        if room_for(conn, t) < a.quantity:
            raise Invalid(f"{t} has room for only {room_for(conn, t)} units; {a.quantity} were asked for")
    dup = one(conn, "SELECT trf_id FROM wms_transfer_request WHERE from_loc=? AND to_loc=? AND sku_id=? AND status='PENDING'", f, t, a.sku_id)
    if dup:
        raise Conflict(f"A transfer for the same route and SKU is already pending: {dup['trf_id']}", existing_ref=dup["trf_id"])
    summary = f"a {ttype.replace('_', ' ').lower()} transfer of {a.quantity} units of {sku['name']} from {f} to {t}."
    data = {"transfer_type": ttype, "sku_id": a.sku_id, "batch_id": batch, "quantity": a.quantity, "from_loc": f, "to_loc": t, "summary": summary}
    card = [("Type", ttype.replace("_", " ").lower()), ("Item", f"{sku['name']} ({a.sku_id})"), ("Quantity", f"{a.quantity} units"), ("From", f), ("To", t),
            ("Batch", batch or "a new batch is created on receipt"), ("Effect", "A pending request. Stock moves only when it is fulfilled."), ("Notice", "The inventory controller is notified")]
    return Draft(keep(sku_id=a.sku_id, quantity=a.quantity, from_loc=f, to_loc=t, batch_id=batch), data, f"Transfer {a.quantity} units {f} to {t}", card)