"""Organic seed generation. Profiles: 'demo' (adds planted exceptions via pins.py) and 'clean' (none).
Everything is relative to the injected clock, so it works on any date."""
import math
import sqlite3
from datetime import timedelta

from app.db import apply_clock, transaction
from seed import master_data as md
from seed.common import CUTOFFS, Ctx, iso, make_appointment, make_delivery, make_order, new_batch

PRIORITIES, PRIORITY_WEIGHTS = ["LOW", "NORMAL", "HIGH", "URGENT"], [10, 70, 15, 5]
OPEN_STATUSES = ["OPEN"] * 8 + ["PICKING"] * 6 + ["PICKED"] * 4 + ["PACKING"] * 4 + ["PACKED"] * 4 + ["LOADED"] * 4
DEMO_SLOW_SKUS = {"SKU-1008", "SKU-1010", "SKU-1015", "SKU-1022"}  # no picks in the last 14 days (demo only)


def seed(conn, clock, profile="demo", days=21, rng_seed=42):
    from seed import checks, pins
    assert profile in ("demo", "clean"), "profile must be demo or clean"
    c = Ctx(conn, clock, profile, days, rng_seed)
    with transaction(conn):
        load_master(c)
        make_roster(c)
        open_orders = make_open_orders(c)
        place_stock(c, open_orders)
        make_history_orders(c)
        make_deliveries(c)
        make_plans(c)
        make_open_tasks(c, open_orders)
        make_slots(c, open_orders)
        make_matching_counts(c)
        if c.demo:
            pins.apply(c)
        opening_ledger(c)
    apply_clock(conn, clock)
    return checks.run_all(conn)


# ---------------------------------------------------------------- master data
def load_master(c):
    c.conn.executemany("INSERT INTO tms_contact VALUES (?,?,?,?,?)", md.CONTACTS)
    c.conn.executemany("INSERT INTO erp_customer VALUES (?,?)", md.CUSTOMERS)
    c.conn.executemany("INSERT INTO tms_dock VALUES (?,?,1)", md.DOCKS)
    c.conn.executemany("INSERT INTO wms_equipment VALUES (?,?,?,1)", md.EQUIPMENT)
    c.conn.executemany("INSERT INTO wms_zone VALUES (?,'WH-01',?,?)", [(z, n, t) for z, t, n in md.ZONES])
    for sku, name, cat, perish, cls, avg, sup, home, cap in md.SKUS:
        c.q("INSERT INTO wms_sku VALUES (?,?,?,?,?,?)", sku, name, cat, perish, 7 * avg, sup)
        c.q("INSERT INTO wms_bin VALUES (?,?,?,?,?,1)", home, home.rsplit("-", 1)[0], cap, sku, cap // 4)
    for zone, (count, cap) in md.FIXED_BINS.items():
        for i in range(1, count + 1):
            c.q("INSERT INTO wms_bin VALUES (?,?,?,NULL,NULL,1)", f"{zone}-{i:02d}", zone, cap)
    for sid, name, shift, skills, off in md.STAFF:
        c.q("INSERT INTO hr_staff VALUES (?,?,?,?,1)", sid, name, shift, off)
        for s in skills.split(","):
            c.q("INSERT INTO hr_staff_skill VALUES (?,?,?)", sid, s.rstrip("*"), 1 if s.endswith("*") else 0)


def make_roster(c):
    for offset in range(-c.days, 8):
        d = c.today + timedelta(days=offset)
        for r in c.rows("SELECT staff_id, shift_code, weekly_off_dow FROM hr_staff"):
            status = "OFF" if d.weekday() == r["weekly_off_dow"] else "ON_SHIFT"
            c.q("INSERT INTO hr_roster VALUES (?,?,?,?)", r["staff_id"], d.isoformat(), r["shift_code"], status)


# ---------------------------------------------------------------- orders
def pick_lines(c, n, exclude=()):
    skus = [s for s in md.SKUS if s[0] not in exclude]
    chosen: dict[str, int] = {}
    while len(chosen) < n:
        s = c.rng.choices(skus, weights=[x[5] for x in skus])[0]
        chosen.setdefault(s[0], min(60, int(c.rng.expovariate(1 / 18)) + 1))
    return list(chosen.items())


def make_open_orders(c):
    slots = [c.at(c.today + timedelta(days=k), h) for k in range(3) for h in CUTOFFS]
    slots = [s for s in slots if s >= c.now + timedelta(hours=5)]  # organic open orders are not at risk
    out = []
    for status in OPEN_STATUSES:
        cutoff = c.rng.choice(slots)
        lines = [(s, min(q, 40)) for s, q in pick_lines(c, c.rng.randint(1, 4))]
        priority = c.rng.choices(PRIORITIES, PRIORITY_WEIGHTS)[0]
        oid = make_order(c, status=status, cutoff=cutoff, lines=lines, priority=priority,
                         created=c.ago(hours=c.rng.uniform(1, 20)))
        out.append({"order_id": oid, "status": status, "cutoff": cutoff, "lines": lines})
    return out


def make_history_orders(c):
    pickers: dict = {}
    for r in c.rows("""SELECT r.work_date, r.shift_code, r.staff_id FROM hr_roster r JOIN hr_staff_skill k
                       ON k.staff_id=r.staff_id AND k.skill='PICKING' WHERE r.status='ON_SHIFT'"""):
        pickers.setdefault((r["work_date"], r["shift_code"]), []).append(r["staff_id"])
    accuracy = {s: c.rng.uniform(0.94, 0.99) for r in pickers.values() for s in r}
    units: dict = {}
    for back in range(c.days, 0, -1):
        d = c.today - timedelta(days=back)
        recent = back <= 14
        n = c.rng.randint(25, 40) // (2 if d.weekday() == 6 else 1)
        for _ in range(n):
            cutoff = c.at(d, c.rng.choice(CUTOFFS))
            late = c.rng.random() < 0.05
            dispatched = cutoff + timedelta(minutes=c.rng.randint(15, 90)) if late else cutoff - timedelta(minutes=c.rng.randint(10, 180))
            picked_at = dispatched - timedelta(minutes=c.rng.randint(60, 240))
            lines = pick_lines(c, c.rng.randint(1, 5), DEMO_SLOW_SKUS if (c.demo and recent) else ())
            oid = make_order(c, status="DISPATCHED", cutoff=cutoff, lines=lines, dispatched=dispatched,
                             priority=c.rng.choices(PRIORITIES, PRIORITY_WEIGHTS)[0],
                             created=picked_at - timedelta(minutes=c.rng.randint(30, 180)))
            shift = "MORNING" if picked_at.astimezone(c.tz).hour < 14 else "EVENING"
            who = c.rng.choice(pickers[(d.isoformat(), shift)])
            for n_line, (sku, qty) in enumerate(lines, 1):
                err = 1 if c.rng.random() > accuracy[who] else 0
                c.q("INSERT INTO wms_pick_line(order_id,line_no,sku_id,staff_id,qty,picked_at,is_error) VALUES (?,?,?,?,?,?,?)",
                    oid, n_line, sku, who, qty, iso(picked_at), err)
                units[(who, d)] = units.get((who, d), 0) + qty
    keep_alive(c)
    for (who, d), u in units.items():
        back = (c.today - d).days
        if c.demo and who == "EMP-07" and back <= 7:
            continue  # demo: a picker with picks but no logged hours
        rate = 35 if (c.demo and who == "EMP-06" and back <= 5) else c.rng.uniform(50, 65)
        c.q("INSERT INTO hr_labour_log VALUES (?,?,'PICK',?)", who, d.isoformat(), round(max(u / rate, 0.25), 2))


def keep_alive(c):
    """Every SKU gets a recent pick, so nothing is slow-moving unless a demo pin makes it so."""
    if c.demo:
        return
    since = iso(c.ago(days=10))
    d = c.today - timedelta(days=1)
    when = c.at(d, "10:00")
    for s in md.SKUS:
        if not c.q("SELECT 1 FROM wms_pick_line WHERE sku_id=? AND picked_at>=?", s[0], since).fetchone():
            oid = make_order(c, status="DISPATCHED", cutoff=c.at(d, "12:00"), lines=[(s[0], 5)], created=when - timedelta(hours=2),
                             dispatched=c.at(d, "11:00"))
            c.q("INSERT INTO wms_pick_line(order_id,line_no,sku_id,staff_id,qty,picked_at,is_error) VALUES (?,1,?,'EMP-01',5,?,0)",
                oid, s[0], iso(when))


# ---------------------------------------------------------------- stock
def place_stock(c, open_orders):
    demand: dict[str, int] = {}
    for o in open_orders:
        for sku, qty in o["lines"]:
            demand[sku] = demand.get(sku, 0) + qty
    pool = [f"RSV-{z}-{i:02d}" for z in "AB" for i in range(1, 21)]
    for sku, name, cat, perish, cls, avg, sup, home, cap in md.SKUS:
        min_level = 7 * avg
        received_a = c.today - timedelta(days=c.rng.randint(8, 30 if perish else 45))
        received_b = c.today - timedelta(days=c.rng.randint(1, 7))
        two = perish or c.rng.random() < 0.5
        life = lambda rec: rec + timedelta(days=c.rng.randint(90, 180)) if perish else None
        batch_a = new_batch(c, sku, received_a, life(received_a))
        batch_b = new_batch(c, sku, received_b, life(received_b)) if two else batch_a
        target = demand.get(sku, 0) + 2 * min_level + c.rng.randint(50, 250)
        pick_qty = round(cap * c.rng.uniform(0.45, 0.85))
        c.q("INSERT INTO wms_stock VALUES (?,?,?)", batch_a, home, pick_qty)
        remaining = max(target - pick_qty, 0)
        n_bins = math.ceil(remaining / 700) if remaining else 0
        for k in range(n_bins):
            qty = remaining // n_bins + (1 if k < remaining % n_bins else 0)
            bin_id = pool.pop(0)
            bin_cap = min(1000, max(400, round(qty / c.rng.uniform(0.4, 0.7), -1)))
            c.q("INSERT INTO wms_bin VALUES (?,?,?,NULL,NULL,1)", bin_id, bin_id[:5], int(bin_cap))
            c.q("INSERT INTO wms_stock VALUES (?,?,?)", batch_b, bin_id, qty)
    for bin_id in pool:  # unused reserve bins stay empty
        c.q("INSERT INTO wms_bin VALUES (?,?,?,NULL,NULL,1)", bin_id, bin_id[:5], c.rng.randint(40, 100) * 10)


def opening_ledger(c):
    """D27: one OPENING movement per stock row, so ledger and balances reconcile from row one."""
    start = iso(c.at(c.today - timedelta(days=c.days), "06:00"))
    for r in c.rows("SELECT s.batch_id, s.bin_id, s.qty, b.sku_id FROM wms_stock s JOIN wms_batch b USING(batch_id) WHERE s.qty>0"):
        c.q("INSERT INTO wms_movement VALUES (?,?,?,?,?,?,?,NULL,?,?)", c.id("MOV"), "OPENING", r["sku_id"], r["batch_id"],
            "EXT", r["bin_id"], r["qty"], "seed", start)
    for sku, *_ in md.SKUS:
        qty = c.rng.choice([0, 0, 40, 80, 120, 200, 300])
        c.q("INSERT INTO wms_wh2_stock VALUES (?,?)", sku, qty)
        if qty:
            c.q("INSERT INTO wms_movement VALUES (?,?,?,NULL,?,?,?,NULL,?,?)", c.id("MOV"), "OPENING", sku, "EXT", "WH-02",
                qty, "seed", start)


# ---------------------------------------------------------------- deliveries and plans
def make_deliveries(c):
    suppliers = [x[0] for x in md.CONTACTS if x[1] == "SUPPLIER"]
    for back in range(c.days, 0, -1):
        d = c.today - timedelta(days=back)
        for _ in range(c.rng.randint(4, 8)):
            exp = c.at(d, f"{c.rng.randint(7, 18):02d}:{c.rng.choice(['00', '30'])}")
            arrived = exp + timedelta(minutes=c.rng.randint(0, 20))
            partial = c.rng.random() < 0.15
            make_delivery(c, c.rng.choice(suppliers), exp, "PARTIAL" if partial else "RECEIVED", arrived=arrived,
                          received=arrived + timedelta(minutes=c.rng.randint(30, 90)), partial=partial)
    for _ in range(8):  # today: status follows the expected time against "now"
        exp = c.at(c.today, f"{c.rng.randint(7, 18):02d}:{c.rng.choice(['00', '30'])}")
        sup = c.rng.choice(suppliers)
        if exp <= c.now - timedelta(minutes=120):
            arr = exp + timedelta(minutes=c.rng.randint(0, 20))
            make_delivery(c, sup, exp, "RECEIVED", arrived=arr, received=arr + timedelta(minutes=c.rng.randint(30, 60)))
        elif exp <= c.now:
            dlv = make_delivery(c, sup, exp, "ARRIVED", arrived=exp, appointment=(exp, "BOOKED"))
            units = c.q("SELECT SUM(expected_qty) FROM tms_delivery_line WHERE delivery_id=?", dlv).fetchone()[0]
            make_task(c, "UNLOADING_RECEIPT", c.rng.choice(staff_with_skill(c, "RECEIVING")), c.now + timedelta(hours=2), units, dlv,
                      f"Unload delivery {dlv}", dlv)
        elif c.rng.random() < 0.5:
            make_delivery(c, sup, exp, "SCHEDULED", appointment=(exp, "BOOKED"))
        else:
            make_delivery(c, sup, exp, "EXPECTED")
    # a SCHEDULED delivery needs its appointment; if both docks clashed, it is simply EXPECTED
    c.q("""UPDATE tms_delivery SET status='EXPECTED' WHERE status='SCHEDULED' AND NOT EXISTS
           (SELECT 1 FROM tms_appointment a WHERE a.delivery_id=tms_delivery.delivery_id AND a.status='BOOKED')""")


def make_plans(c):
    ist = "date({col},'+330 minutes')"
    recv = {r[0]: r[1] for r in c.conn.execute(
        f"SELECT {ist.format(col='d.received_at')}, SUM(l.received_qty) FROM tms_delivery d JOIN tms_delivery_line l USING(delivery_id) "
        "WHERE d.received_at IS NOT NULL GROUP BY 1")}
    disp = {r[0]: r[1] for r in c.conn.execute(
        f"SELECT {ist.format(col='o.dispatched_at')}, SUM(l.qty) FROM erp_order o JOIN erp_order_line l USING(order_id) "
        "WHERE o.dispatched_at IS NOT NULL GROUP BY 1")}
    for kind, actual in (("RECEIVING", recv), ("DISPATCH", disp)):
        for day, units in actual.items():
            if day < c.today.isoformat():
                c.q("INSERT INTO erp_daily_plan VALUES (?,?,?)", day, kind, round(units * c.rng.uniform(0.92, 1.08), -1))
    today_expected = c.q("""SELECT COALESCE(SUM(l.expected_qty),0) FROM tms_delivery d JOIN tms_delivery_line l USING(delivery_id)
                            WHERE d.expected_at>=? AND d.expected_at<?""", *c.clock.day_bounds(c.today.isoformat())).fetchone()[0]
    recent = list(disp.values())[-7:]
    c.q("INSERT INTO erp_daily_plan VALUES (?,?,?)", c.today.isoformat(), "RECEIVING", today_expected)
    c.q("INSERT INTO erp_daily_plan VALUES (?,?,?)", c.today.isoformat(), "DISPATCH", round(sum(recent) / max(len(recent), 1), -1))


# ---------------------------------------------------------------- tasks, slots, counts
def make_task(c, task_type, owner, due, units, target, title, linked=None, priority="NORMAL"):
    tid = c.id("TSK")
    c.q("INSERT INTO task_task VALUES (?,?,?,?,?,?,'OPEN',?,?,?,NULL,'seed',?,NULL)", tid, task_type, title, owner, priority,
        iso(due), units, linked, target, iso(c.now))
    return tid


def staff_with_skill(c, skill, day=None):
    day = (day or c.today).isoformat()
    return [r[0] for r in c.q("""SELECT r.staff_id FROM hr_roster r JOIN hr_staff_skill k ON k.staff_id=r.staff_id
                                 WHERE r.work_date=? AND r.status='ON_SHIFT' AND k.skill=? ORDER BY r.staff_id""", day, skill)]


def make_open_tasks(c, open_orders):
    for o in open_orders:
        if o["status"] == "PICKING":
            make_task(c, "PICK", c.rng.choice(staff_with_skill(c, "PICKING")), o["cutoff"] - timedelta(minutes=90),
                      sum(q for _, q in o["lines"]), o["order_id"], f"Pick order {o['order_id']}", o["order_id"])
        elif o["status"] == "PACKING":
            make_task(c, "PACK_VERIFY", c.rng.choice(staff_with_skill(c, "PACKING")), o["cutoff"] - timedelta(minutes=60),
                      1, o["order_id"], f"Pack and verify order {o['order_id']}", o["order_id"])


def make_slots(c, open_orders):
    carriers = [x[0] for x in md.CONTACTS if x[1] == "CARRIER"]
    for o in open_orders:
        if o["status"] in ("PACKED", "LOADED") or (o["status"] in ("PICKED", "PACKING") and c.rng.random() < 0.5):
            for dock in ("DOCK-3", "DOCK-4"):
                try:
                    c.q("INSERT INTO tms_dispatch_slot VALUES (?,?,?,?,?,?,'BOOKED',?)", c.id("DSP"), o["order_id"], dock,
                        c.rng.choice(carriers), iso(o["cutoff"] - timedelta(minutes=60)), iso(o["cutoff"]), iso(c.now))
                    break
                except sqlite3.IntegrityError:  # dock clash: try the other dock, else leave the order without a slot
                    continue


def make_matching_counts(c):
    """Recent completed counts that match the system quantity (no discrepancy)."""
    for k, sku in enumerate(["SKU-1001", "SKU-1006", "SKU-1014"]):
        bin_id = next(s[7] for s in md.SKUS if s[0] == sku)
        qty = c.q("SELECT COALESCE(SUM(qty),0) FROM wms_stock WHERE bin_id=?", bin_id).fetchone()[0]
        c.q("INSERT INTO wms_count VALUES (?,?,?,?,?, 'COMPLETED', NULL, 'EMP-02', ?, ?)", c.id("CNT"), bin_id, sku, qty, qty,
            iso(c.ago(days=3 + k)), iso(c.ago(days=2 + k)))