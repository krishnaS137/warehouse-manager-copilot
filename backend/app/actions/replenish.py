"""ACT-16: reserve-to-picking replenishment task."""
from pydantic import BaseModel, Field

from app.actions.base import Conflict, Invalid, NeedsInput, action, many, one
from app.actions.common import (allocate, block_if_open, commit_task, free_batches, need, open_task, pick_owner, read_task,
                                room_for, sku_name, staff_with, task_draft, why_not)
from app.insights import run


class Act16Args(BaseModel):
    pick_bin_id: str | None = Field(None, description="Picking bin to refill, e.g. PCK-A-08")
    sku_id: str | None = Field(None, description="SKU of that bin. Its home picking bin is used if the bin is not given")
    quantity: int | None = Field(None, description="Units to move. Proposed by code if omitted")
    source_bin_id: str | None = Field(None, description="Reserve bin to take stock from. Proposed by code if omitted")
    owner_id: str | None = Field(None, description="Staff id of the forklift operator, e.g. EMP-01")


def _raise(err):
    raise err


def operators(conn, clock):
    """Forklift-skilled staff who are on shift today."""
    return staff_with(conn, clock, "FORKLIFT")


def pick_bin(conn, bin_id):
    return one(conn, "SELECT * FROM v_pick_bin_status WHERE bin_id=?", bin_id)


def reserve_sources(conn, sku_id):
    bins = [r["bin_id"] for r in many(conn, """SELECT DISTINCT bin_id FROM v_stock_detail
                                               WHERE sku_id=? AND zone_type='RESERVE' AND stock_status='AVAILABLE'""", sku_id)]
    found = [{"bin_id": b, "free": sum(x["free"] for x in free_batches(conn, b, sku_id))} for b in bins]
    return sorted([f for f in found if f["free"] > 0], key=lambda f: (-f["free"], f["bin_id"]))


# ---------- validate: the strict re-check run again at approval (kept explicit: this is the worked example in the PDF)
def validate(conn, clock, d):
    row = pick_bin(conn, d["pick_bin_id"])
    if not row or row["sku_id"] != d["sku_id"]:
        raise Conflict(f"{d['pick_bin_id']} is no longer a picking bin for {d['sku_id']}")
    existing = open_task(conn, "REPLENISH", d["pick_bin_id"])
    if existing:
        raise Conflict(f"A replenishment for {d['pick_bin_id']} was opened in the meantime: {existing['task_id']}", existing_ref=existing["task_id"])
    if room_for(conn, d["pick_bin_id"]) < d["quantity"]:
        raise Conflict(f"{d['pick_bin_id']} no longer has room for {d['quantity']} units")
    free = {b["batch_id"]: b["free"] for b in free_batches(conn, d["source_bin_id"], d["sku_id"])}
    for line in d["lines"]:
        if free.get(line["batch_id"], 0) < line["qty"]:
            raise Conflict(f"The stock to move from {d['source_bin_id']} (batch {line['batch_id']}) is no longer free")
    if not any(o["staff_id"] == d["owner_id"] for o in operators(conn, clock)):
        raise Conflict(f"{why_not(conn, clock, d['owner_id'], 'FORKLIFT')}, so cannot take this task")


@action("ACT-16", "Create a replenishment task that moves stock from a reserve bin to a picking bin and assigns it to a forklift operator",
        Act16Args, validate=validate, commit=commit_task, read_back=read_task)
def prepare(conn, clock, a: Act16Args):
    row = None
    if a.pick_bin_id:
        row = pick_bin(conn, a.pick_bin_id) or _raise(Invalid(f"{a.pick_bin_id} is not a picking bin"))
    elif a.sku_id:
        home = one(conn, "SELECT bin_id FROM wms_bin WHERE home_sku_id=?", a.sku_id)
        row = pick_bin(conn, home["bin_id"]) if home else _raise(Invalid(f"{a.sku_id} has no picking bin"))
    if row and a.sku_id and a.sku_id != row["sku_id"]:
        raise Invalid(f"{row['bin_id']} holds {row['sku_id']}, not {a.sku_id}")

    missing = {}
    if row is None:
        low = [i for i in run("INS-04", conn, clock, focus="pick_bins")["items"] if i["needs_replenishment"]]
        missing["pick_bin_id"] = [{"bin_id": i["bin_id"], "sku": i["sku_name"], "suggested_qty": i["suggested_replenish_qty"]} for i in low]
    else:
        block_if_open(conn, "REPLENISH", row["bin_id"], f"Picking bin {row['bin_id']}")
    owner = pick_owner(conn, clock, "FORKLIFT", a.owner_id, missing)
    if row is None:
        need(missing)

    sku = row["sku_id"]
    room = room_for(conn, row["bin_id"])
    sources = reserve_sources(conn, sku)
    if a.source_bin_id:
        src = next((s for s in sources if s["bin_id"] == a.source_bin_id), None)
        if not src:
            raise Invalid(f"{a.source_bin_id} has no usable stock of {sku} to take from", alternatives=sources)
    elif sources:
        src = sources[0]
    else:
        raise Invalid(f"No reserve bin holds usable stock of {sku}, so there is nothing to replenish from")
    suggested = max(min(room, src["free"]), 0)
    qty = a.quantity if a.quantity is not None else suggested
    if qty <= 0:
        raise Invalid(f"{row['bin_id']} has no room for more stock (room {room})")
    if qty > src["free"]:
        raise Invalid(f"Only {src['free']} usable units of {sku} are free in {src['bin_id']}; {qty} were asked for", max_quantity=src["free"])
    if qty > room:
        raise Invalid(f"{row['bin_id']} has room for only {room} more units; {qty} were asked for", max_quantity=room)
    if owner is None:
        raise NeedsInput("Who should do it?", missing=missing, proposal={"pick_bin_id": row["bin_id"], "quantity": qty, "source_bin_id": src["bin_id"]})

    lines = [{**b, "sku_id": sku, "from_loc": src["bin_id"], "to_loc": row["bin_id"]} for b in allocate(free_batches(conn, src["bin_id"], sku), qty)]
    name = sku_name(conn, sku)
    inputs = {"pick_bin_id": row["bin_id"], "sku_id": sku, "quantity": qty, "source_bin_id": src["bin_id"], "owner_id": owner["staff_id"]}
    draft = task_draft(conn, clock, "REPLENISH", owner, inputs, title=f"Replenish {row['bin_id']} with {name}", target_key=row["bin_id"],
                       linked_ref=row["bin_id"], units=qty, lines=lines,
                       card=[("Item", f"{name} ({sku})"), ("Quantity", f"{qty} units"), ("From", f"{src['bin_id']} (reserve)"),
                             ("To", f"{row['bin_id']} (picking bin)")],
                       done=f"the replenishment of {qty} units of {name}", notice=f"Move {qty} units of {name} from {src['bin_id']} to {row['bin_id']}.",
                       proposed=[k for k, given in (("quantity", a.quantity), ("source_bin_id", a.source_bin_id)) if given is None],
                       extra={"pick_bin_id": row["bin_id"], "sku_id": sku, "sku_name": name, "quantity": qty, "source_bin_id": src["bin_id"]})
    if row["usable_qty"] + qty < row["min_units"]:
        draft.warnings.append(f"Even after this move {row['bin_id']} stays below its minimum of {row['min_units']} units.")
    return draft