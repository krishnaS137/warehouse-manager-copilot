"""Demo-profile exceptions. Every pin inserts or updates ORDINARY rows at offsets from "now"; the app cannot tell
a pin from organic data (D31). The 'clean' profile skips this file entirely."""
import math
from datetime import timedelta

from seed import master_data as md
from seed.common import iso, make_delivery, make_order, new_batch
from seed.generate import make_task

HOME = {s[0]: s[7] for s in md.SKUS}
CAP = {s[0]: s[8] for s in md.SKUS}
PERISHABLE = {s[0]: s[3] for s in md.SKUS}


def apply(c):
    c.pin = {}
    deliveries(c)
    yesterday(c)
    low_bins(c)
    unusable_stock(c)
    expiry_and_ageing(c)
    tune_fills(c)
    risk_orders(c)
    counts(c)
    leave(c)
    tickets_and_tasks(c)
    returns(c)
    c.q("""UPDATE tms_delivery SET status='EXPECTED' WHERE status='SCHEDULED' AND NOT EXISTS
           (SELECT 1 FROM tms_appointment a WHERE a.delivery_id=tms_delivery.delivery_id AND a.status='BOOKED')""")


# ---- INS-01: late, waiting, partial and unscheduled deliveries
def deliveries(c):
    make_delivery(c, "SUP-02", c.ago(hours=3), "EXPECTED")
    make_delivery(c, "SUP-04", c.ago(hours=1), "SCHEDULED", appointment=(c.ago(hours=1), "BOOKED"))
    make_delivery(c, "SUP-01", c.ago(hours=2), "ARRIVED", arrived=c.ago(hours=1), appointment=(c.ago(hours=2), "BOOKED"))
    make_delivery(c, "SUP-03", c.ago(hours=6), "PARTIAL", arrived=c.ago(hours=5), received=c.ago(hours=4), partial=True,
                  discrepancy_status="OPEN")
    make_delivery(c, "SUP-05", None, "EXPECTED")


# ---- INS-02 / INS-03: yesterday's receiving 14% under plan; two orders left open past yesterday's cutoff
def yesterday(c):
    y = c.today - timedelta(days=1)
    lo, hi = c.clock.day_bounds(y.isoformat())
    actual = c.q("""SELECT COALESCE(SUM(l.received_qty),0) FROM tms_delivery d JOIN tms_delivery_line l USING(delivery_id)
                    WHERE d.received_at>=? AND d.received_at<?""", lo, hi).fetchone()[0]
    c.q("UPDATE erp_daily_plan SET planned_units=? WHERE plan_date=? AND kind='RECEIVING'", round(actual / 0.86, -1), y.isoformat())
    created = c.at(y, "08:00")
    c.pin["picked_late"] = make_order(c, status="PICKED", cutoff=c.at(y, "20:00"), lines=[("SKU-1001", 20)], priority="HIGH", created=created)
    c.pin["picking_late"] = make_order(c, status="PICKING", cutoff=c.at(y, "20:00"), lines=[("SKU-1013", 10)], created=created)


# ---- INS-04: low pick bins (some with reserve, one without) and a SKU whose only stock is quarantined
def set_pick_qty(c, sku, qty):
    c.q("UPDATE wms_stock SET qty=? WHERE bin_id=?", qty, HOME[sku])


def low_bins(c):
    for sku in ("SKU-1008", "SKU-1015", "SKU-1022", "SKU-1024"):
        set_pick_qty(c, sku, round(CAP[sku] // 4 * 0.4))
    c.q("DELETE FROM wms_stock WHERE bin_id LIKE 'RSV-%' AND batch_id IN (SELECT batch_id FROM wms_batch WHERE sku_id='SKU-1024')")
    c.q("DELETE FROM wms_stock WHERE batch_id IN (SELECT batch_id FROM wms_batch WHERE sku_id='SKU-1010')")


def put(c, sku, bin_id, qty, days_ago=3):
    rec = c.today - timedelta(days=days_ago)
    batch = new_batch(c, sku, rec, c.today + timedelta(days=120) if PERISHABLE[sku] else None)
    c.q("INSERT INTO wms_stock VALUES (?,?,?)", batch, bin_id, qty)
    return batch


def unusable_stock(c):
    for sku, bin_id, qty in [("SKU-1010", "QTN-01", 60), ("SKU-1020", "QTN-02", 30), ("SKU-1013", "QTN-03", 40),
                             ("SKU-1004", "DMG-01", 12), ("SKU-1007", "DMG-02", 20), ("SKU-1018", "HLD-01", 15)]:
        put(c, sku, bin_id, qty)


# ---- INS-06: expired in place, expiring soon, ageing
def batch_in(c, sku, where):
    like = "= ?" if where == "pick" else "LIKE 'RSV-%'"
    args = (HOME[sku],) if where == "pick" else ()
    return c.q(f"SELECT s.batch_id FROM wms_stock s JOIN wms_batch b USING(batch_id) WHERE b.sku_id=? AND s.bin_id {like} LIMIT 1",
               sku, *args).fetchone()[0]


def expire(c, sku, where, days_from_today):
    exp = c.today + timedelta(days=days_from_today)
    c.q("UPDATE wms_batch SET expiry_date=?, received_date=? WHERE batch_id=?", exp.isoformat(),
        (exp - timedelta(days=100)).isoformat(), batch_in(c, sku, where))


def expiry_and_ageing(c):
    for sku, where, d in [("SKU-1017", "pick", -5), ("SKU-1019", "reserve", -9), ("SKU-1018", "pick", -1),
                          ("SKU-1016", "pick", 5), ("SKU-1020", "pick", 12), ("SKU-1021", "reserve", 20), ("SKU-1023", "pick", 28)]:
        expire(c, sku, where, d)
    for sku, age in [("SKU-1001", 65), ("SKU-1003", 70), ("SKU-1009", 78), ("SKU-1012", 62)]:
        c.q("UPDATE wms_batch SET received_date=? WHERE batch_id=?", (c.today - timedelta(days=age)).isoformat(), batch_in(c, sku, "pick"))


# ---- INS-05: tuned fill levels (PCK-A just over the threshold, PCK-B just under, RSV-B and held QTN high)
def tune_pick_zone(c, zone, target, fixed):
    rows = c.rows("""SELECT b.bin_id, b.capacity_units cap, COALESCE(SUM(s.qty),0) qty FROM wms_bin b
                     LEFT JOIN wms_stock s ON s.bin_id=b.bin_id WHERE b.zone_code=? GROUP BY b.bin_id""", zone)
    free = [r for r in rows if r["bin_id"] not in fixed]
    need = target * sum(r["cap"] for r in rows) - sum(r["qty"] for r in rows if r["bin_id"] in fixed)
    ratio = need / sum(r["cap"] for r in free)
    assert 0 < ratio <= 1, f"cannot tune {zone}: ratio {ratio:.3f}"
    for r in free:
        c.q("UPDATE wms_stock SET qty=? WHERE bin_id=?", round(r["cap"] * ratio), r["bin_id"])


def tune_capacity(c, zone, target):
    rows = c.rows("""SELECT b.bin_id, COALESCE(SUM(s.qty),0) u FROM wms_bin b LEFT JOIN wms_stock s ON s.bin_id=b.bin_id
                     WHERE b.zone_code=? GROUP BY b.bin_id""", zone)
    used, empty = [r for r in rows if r["u"] > 0], [r for r in rows if r["u"] == 0]
    caps = {r["bin_id"]: math.ceil(r["u"] / 0.95) for r in used}
    budget = sum(r["u"] for r in used) / target - sum(caps.values())
    for r in empty:
        caps[r["bin_id"]] = max(1, int(budget // len(empty)))
    for bin_id, cap in caps.items():
        c.q("UPDATE wms_bin SET capacity_units=? WHERE bin_id=?", cap, bin_id)


def tune_fills(c):
    tune_pick_zone(c, "PCK-A", 0.86, {"PCK-A-08", "PCK-A-10"})
    tune_pick_zone(c, "PCK-B", 0.84, {"PCK-B-03", "PCK-B-10", "PCK-B-12"})
    tune_capacity(c, "RSV-B", 0.90)
    tune_capacity(c, "QTN", 0.90)


# ---- INS-03 reasons: near cutoff with no slot, and lines larger than available stock
def risk_orders(c):
    usable = lambda sku: c.q("SELECT COALESCE(SUM(qty),0) FROM v_stock_detail WHERE sku_id=? AND stock_status='AVAILABLE'", sku).fetchone()[0]
    made = c.ago(hours=2)
    make_order(c, status="OPEN", cutoff=c.now + timedelta(minutes=150), lines=[("SKU-1002", 30)], created=made)
    make_order(c, status="PICKING", cutoff=c.now + timedelta(hours=3), lines=[("SKU-1010", 10)], created=made)
    make_order(c, status="OPEN", cutoff=c.now + timedelta(minutes=210), lines=[("SKU-1008", usable("SKU-1008") + 25)],
               priority="HIGH", created=made)


# ---- INS-07: counts at -10%, -5%, a match that supersedes an older miss, and a planned count
def count(c, sku, ratio, *, status="COMPLETED", days_ago=1, by="EMP-02", task=None):
    bin_id = HOME[sku]
    qty = c.q("SELECT COALESCE(SUM(qty),0) FROM wms_stock WHERE bin_id=?", bin_id).fetchone()[0]
    counted = round(qty * ratio) if status == "COMPLETED" else None
    done = iso(c.ago(days=days_ago)) if status == "COMPLETED" else None
    cid = c.id("CNT")
    c.q("INSERT INTO wms_count VALUES (?,?,?,?,?,?,?,?,?,?)", cid, bin_id, sku, qty, counted, status, task,
        by if status == "COMPLETED" else None, iso(c.ago(days=days_ago + 1)), done)
    return cid, qty, counted


def counts(c):
    count(c, "SKU-1002", 0.90, days_ago=2)
    cid, qty, counted = count(c, "SKU-1003", 0.95, days_ago=1, by="EMP-07")
    c.q("INSERT INTO wms_adjustment_request VALUES (?,?,?,?,?,?,?,'PENDING',?,NULL)", c.id("ADJ"), cid, HOME["SKU-1003"], "SKU-1003",
        batch_in(c, "SKU-1003", "pick"), counted - qty, "Count variance", iso(c.now))
    count(c, "SKU-1009", 0.92, days_ago=4)
    count(c, "SKU-1009", 1.0, days_ago=1)
    task = make_task(c, "CYCLE_COUNT", "EMP-02", c.now - timedelta(hours=3), 1, HOME["SKU-1012"], "Cycle count PCK-A-12", HOME["SKU-1012"])
    count(c, "SKU-1012", 0, status="PLANNED", task=task)


# ---- INS-09: leave today
def leave(c):
    c.q("UPDATE hr_roster SET status='LEAVE' WHERE staff_id IN ('EMP-06','EMP-07') AND work_date=?", c.today.isoformat())


# ---- INS-10: tickets, overdue work, an open transfer and an open replenishment
def tickets_and_tasks(c):
    for kind, target_kind, target, sev, owner, text, hrs in [
            ("SAFETY", "ZONE", "RSV-B", "CRITICAL", "EMP-02", "Leaning pallet rack near RSV-B-07", 5),
            ("MAINTENANCE", "EQUIPMENT", "FLT-2", "MEDIUM", "EMP-05", "Forklift 2 hydraulic leak", 20)]:
        c.q("INSERT INTO task_ticket VALUES (?,?,?,?,?,'OPEN',?,?,?,NULL)", c.id("TKT"), kind, target_kind, target, sev, owner, text,
            iso(c.ago(hours=hrs)))
    make_task(c, "PICK", "EMP-01", c.now - timedelta(hours=20), 10, c.pin["picking_late"], f"Pick order {c.pin['picking_late']}",
              c.pin["picking_late"], "HIGH")
    row = c.q("SELECT s.batch_id, s.bin_id FROM wms_stock s JOIN wms_batch b USING(batch_id) WHERE b.sku_id='SKU-1001' AND s.bin_id LIKE 'RSV-%' LIMIT 1").fetchone()
    c.q("INSERT INTO wms_transfer_request VALUES (?,?,?,?,?,?,?,'PENDING',?,NULL)", c.id("TRF"), "TO_WH02", "SKU-1001", row["batch_id"], 50,
        row["bin_id"], "WH-02", iso(c.now))
    src = c.q("SELECT s.batch_id, s.bin_id FROM wms_stock s JOIN wms_batch b USING(batch_id) WHERE b.sku_id='SKU-1022' AND s.bin_id LIKE 'RSV-%' LIMIT 1").fetchone()
    tid = make_task(c, "REPLENISH", "EMP-05", c.now + timedelta(hours=3), 20, HOME["SKU-1022"], "Replenish PCK-B-10", HOME["SKU-1022"])
    c.q("INSERT INTO task_line VALUES (?,1,'SKU-1022',?,20,?,?)", tid, src["batch_id"], src["bin_id"], HOME["SKU-1022"])


# ---- UJ-23: three returns waiting in the returns zone
def returns(c):
    for sku, bin_id, qty, reason in [("SKU-1006", "RET-01", 4, "DAMAGED"), ("SKU-1014", "RET-02", 6, "WRONG_ITEM"),
                                     ("SKU-1013", "RET-03", 8, "CUSTOMER_CHANGED_MIND")]:
        batch = put(c, sku, bin_id, qty, days_ago=1)
        order = c.q("SELECT order_id FROM erp_order_line JOIN erp_order USING(order_id) WHERE sku_id=? AND status='DISPATCHED' LIMIT 1", sku).fetchone()[0]
        c.q("INSERT INTO wms_return VALUES (?,?,?,?,?,?,'RECEIVED',?)", c.id("RTN"), order, sku, batch, qty, reason, iso(c.ago(hours=20)))