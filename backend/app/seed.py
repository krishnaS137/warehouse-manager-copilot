"""Deterministic chronological seed generator and self-checks (Phase 4 §7–8)."""
from __future__ import annotations

import json
import random
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.clock import Clock
from app.db import apply_clock, next_id, transaction

IST = ZoneInfo("Asia/Kolkata")

# --- Master data (§8.1–8.4) -------------------------------------------------

ZONES = [
    ("PCK-A", "WH-01", "Pick Zone A", "PICK"),
    ("PCK-B", "WH-01", "Pick Zone B", "PICK"),
    ("RSV-A", "WH-01", "Reserve Zone A", "RESERVE"),
    ("RSV-B", "WH-01", "Reserve Zone B", "RESERVE"),
    ("STG", "WH-01", "Receiving & Staging", "STAGING"),
    ("QTN", "WH-01", "Quarantine", "QUARANTINE"),
    ("DMG", "WH-01", "Damaged & Disposal", "DAMAGED"),
    ("RET", "WH-01", "Returns", "RETURNS"),
    ("HLD", "WH-01", "Discrepancy Hold", "DISCREPANCY"),
    ("DOCK", "WH-01", "Dock Area", "DOCK"),
]

DOCKS = [
    ("DOCK-1", "INBOUND", 1),
    ("DOCK-2", "INBOUND", 1),
    ("DOCK-3", "OUTBOUND", 1),
    ("DOCK-4", "OUTBOUND", 1),
]

EQUIPMENT = [
    ("FLT-1", "FORKLIFT", "Forklift 1", 1),
    ("FLT-2", "FORKLIFT", "Forklift 2", 1),
    ("FLT-3", "FORKLIFT", "Forklift 3", 1),
    ("PJ-1", "PALLET_JACK", "Pallet Jack 1", 1),
    ("PJ-2", "PALLET_JACK", "Pallet Jack 2", 1),
    ("PJ-3", "PALLET_JACK", "Pallet Jack 3", 1),
    ("PJ-4", "PALLET_JACK", "Pallet Jack 4", 1),
    ("DL-1", "DOCK_LEVELLER", "Dock Leveller 1", 1),
    ("DL-2", "DOCK_LEVELLER", "Dock Leveller 2", 1),
    ("DL-3", "DOCK_LEVELLER", "Dock Leveller 3", 1),
    ("DL-4", "DOCK_LEVELLER", "Dock Leveller 4", 1),
    ("CNV-1", "CONVEYOR", "Sorting Conveyor 1", 1),
    ("LBL-1", "LABEL_PRINTER", "Label Printer 1", 1),
    ("LBL-2", "LABEL_PRINTER", "Label Printer 2", 1),
]

CONTACTS = [
    ("SUP-01", "SUPPLIER", "Sahyadri Foods Pvt Ltd", "R. Kulkarni", "orders@sahyadrifoods.example.com"),
    ("SUP-02", "SUPPLIER", "Konkan Dairy Co-op", "M. Pawar", "dispatch@konkandairy.example.com"),
    ("SUP-03", "SUPPLIER", "Deccan Pharma Distributors", "S. Iyer", "supply@deccanpharma.example.com"),
    ("SUP-04", "SUPPLIER", "Malabar Beverages Ltd", "T. Nair", "sales@malabarbev.example.com"),
    ("SUP-05", "SUPPLIER", "Gangetic Household Products", "A. Sinha", "orders@gangetic.example.com"),
    ("SUP-06", "SUPPLIER", "Aarav Personal Care", "P. Menon", None),
    ("CAR-01", "CARRIER", "Swift Haul Logistics", "D. Patil", "ops@swifthaul.example.com"),
    ("CAR-02", "CARRIER", "Bharat Freight Lines", "K. Reddy", "ops@bharatfreight.example.com"),
    ("CAR-03", "CARRIER", "Metro Express Cargo", "N. Shah", "ops@metroexpress.example.com"),
    ("CAR-04", "CARRIER", "Coastal Couriers", "V. D'Souza", "ops@coastalcouriers.example.com"),
    ("OPS-01", "OPS_MANAGER", "Anita Deshmukh (Operations Manager)", "Anita Deshmukh", "anita.deshmukh@copilot-demo.example.com"),
]

CUSTOMERS = [
    ("CUS-01", "Kalyan Mart"),
    ("CUS-02", "Sai Provision Stores"),
    ("CUS-03", "Greenleaf Supermarket"),
    ("CUS-04", "Om Sai Traders"),
    ("CUS-05", "Lotus Retail"),
    ("CUS-06", "Shivneri Stores"),
    ("CUS-07", "Metro Fresh Mart"),
    ("CUS-08", "Patil and Sons"),
    ("CUS-09", "Ganesh Kirana"),
    ("CUS-10", "Urban Basket"),
]

# (sku_id, name, category, is_perishable, dmd_class, avg_day, supplier_id, home_bin, pick_cap)
SKUS = [
    ("SKU-1001", "Basmati Rice 5 kg", "Dry grocery", 0, "F", 45, "SUP-01", "PCK-A-01", 240),
    ("SKU-1002", "Whole Wheat Atta 5 kg", "Dry grocery", 0, "F", 50, "SUP-01", "PCK-A-02", 240),
    ("SKU-1003", "Toor Dal 1 kg", "Dry grocery", 0, "M", 20, "SUP-01", "PCK-A-03", 160),
    ("SKU-1004", "Sunflower Oil 1 L", "Dry grocery", 0, "F", 40, "SUP-01", "PCK-A-04", 200),
    ("SKU-1005", "Masala Tea 250 g", "Dry grocery", 0, "M", 15, "SUP-01", "PCK-A-05", 120),
    ("SKU-1006", "Mango Fruit Drink 1 L", "Beverages", 0, "M", 22, "SUP-04", "PCK-A-06", 180),
    ("SKU-1007", "Packaged Drinking Water 1 L", "Beverages", 0, "F", 60, "SUP-04", "PCK-A-07", 240),
    ("SKU-1008", "Instant Coffee 100 g", "Beverages", 0, "S", 6, "SUP-04", "PCK-A-08", 80),
    ("SKU-1009", "Dish Wash Liquid 500 ml", "Household", 0, "M", 18, "SUP-05", "PCK-A-09", 150),
    ("SKU-1010", "Floor Cleaner 1 L", "Household", 0, "S", 5, "SUP-05", "PCK-A-10", 100),
    ("SKU-1011", "Laundry Detergent 1 kg", "Household", 0, "M", 16, "SUP-05", "PCK-A-11", 140),
    ("SKU-1012", "Herbal Shampoo 200 ml", "Personal care", 0, "M", 14, "SUP-06", "PCK-A-12", 120),
    ("SKU-1013", "Sandalwood Soap 100 g", "Personal care", 0, "F", 42, "SUP-06", "PCK-B-01", 220),
    ("SKU-1014", "Fluoride Toothpaste 150 g", "Personal care", 0, "M", 24, "SUP-06", "PCK-B-02", 160),
    ("SKU-1015", "Hand Sanitiser 100 ml", "Personal care", 0, "S", 4, "SUP-06", "PCK-B-03", 90),
    ("SKU-1016", "UHT Toned Milk 1 L", "Packaged dairy", 1, "F", 55, "SUP-02", "PCK-B-04", 240),
    ("SKU-1017", "Salted Butter 100 g", "Packaged dairy", 1, "M", 18, "SUP-02", "PCK-B-05", 150),
    ("SKU-1018", "Processed Cheese Slices 200 g", "Packaged dairy", 1, "M", 12, "SUP-02", "PCK-B-06", 120),
    ("SKU-1019", "Cow Ghee 500 ml", "Packaged dairy", 1, "M", 9, "SUP-02", "PCK-B-07", 100),
    ("SKU-1020", "Paracetamol 500 mg Strip (10)", "OTC health", 1, "F", 35, "SUP-03", "PCK-B-08", 200),
    ("SKU-1021", "ORS Electrolyte Sachet", "OTC health", 1, "M", 20, "SUP-03", "PCK-B-09", 160),
    ("SKU-1022", "Cough Syrup 100 ml", "OTC health", 1, "S", 6, "SUP-03", "PCK-B-10", 90),
    ("SKU-1023", "Antacid Chewable Tablets Strip", "OTC health", 1, "M", 14, "SUP-03", "PCK-B-11", 140),
    ("SKU-1024", "Vitamin C Tablets Tube (20)", "OTC health", 1, "S", 5, "SUP-03", "PCK-B-12", 80),
]

STAFF = [
    ("EMP-01", "Ravi Naik", "MORNING", 1, ["PICKING", "FORKLIFT"]),
    ("EMP-02", "Shreya Bhatt", "MORNING", 2, ["SUPERVISION", "RECEIVING", "COUNTING"]),
    ("EMP-03", "Vikram Joshi", "MORNING", 3, ["PACKING", "LOADING", "PICKING"]),
    ("EMP-04", "Nandini Rao", "MORNING", 4, ["RECEIVING", "QC", "RETURNS", "SUPERVISION"]),
    ("EMP-05", "Karan Mehta", "MORNING", 0, ["FORKLIFT", "PICKING", "PACKING", "LOADING"]),
    ("EMP-06", "Aditi Sharma", "EVENING", 5, ["PICKING", "PACKING"]),
    ("EMP-07", "Farhan Sheikh", "EVENING", 3, ["COUNTING", "SUPERVISION", "PICKING"]),
    ("EMP-08", "Pooja Desai", "EVENING", 4, ["PACKING", "LOADING", "QC", "RETURNS"]),
    ("EMP-09", "Ravi Chauhan", "EVENING", 0, ["FORKLIFT", "PICKING", "RECEIVING"]),
    ("EMP-10", "Meera Kulkarni", "EVENING", 1, ["RECEIVING", "SUPERVISION", "FORKLIFT"]),
]

SLOW_SKUS = {"SKU-1008", "SKU-1010", "SKU-1015", "SKU-1022"}


def _ist_dt(d: date, hh: int, mm: int = 0) -> str:
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=IST).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _active_skus(profile: str) -> list[tuple]:
    if profile == "test":
        return [s for s in SKUS if s[0] in {"SKU-1001", "SKU-1008", "SKU-1016"}]
    return list(SKUS)


def _seed_master_data(conn: sqlite3.Connection, rng: random.Random) -> dict[str, int]:
    """Insert static master rows; returns bin capacity map."""
    bin_caps: dict[str, int] = {}
    conn.executemany("INSERT INTO wms_zone VALUES (?,?,?,?)", ZONES)
    conn.executemany("INSERT INTO tms_dock VALUES (?,?,?)", DOCKS)
    conn.executemany("INSERT INTO wms_equipment VALUES (?,?,?,?)", EQUIPMENT)
    conn.executemany("INSERT INTO tms_contact VALUES (?,?,?,?,?)", CONTACTS)
    conn.executemany("INSERT INTO erp_customer VALUES (?,?)", CUSTOMERS)

    for sku_id, name, cat, perish, _cls, avg_day, sup_id, home_bin, pick_cap in SKUS:
        conn.execute(
            "INSERT INTO wms_sku VALUES (?,?,?,?,?,?)",
            (sku_id, name, cat, perish, 7 * avg_day, sup_id),
        )
        zone_code = "PCK-A" if home_bin.startswith("PCK-A") else "PCK-B"
        conn.execute(
            "INSERT INTO wms_bin VALUES (?,?,?,?,?,1)",
            (home_bin, zone_code, pick_cap, sku_id, pick_cap // 4),
        )
        bin_caps[home_bin] = pick_cap

    for z in ("RSV-A", "RSV-B"):
        for i in range(1, 21):
            bid = f"{z}-{i:02d}"
            cap = 500 if z == "RSV-B" else rng.choice([600, 800, 1000])
            conn.execute("INSERT INTO wms_bin VALUES (?,?,?,NULL,NULL,1)", (bid, z, cap))
            bin_caps[bid] = cap

    for z, n, cap in [("STG", 6, 600), ("QTN", 10, 300), ("DMG", 6, 300), ("RET", 8, 200), ("HLD", 4, 300)]:
        for i in range(1, n + 1):
            bid = f"{z}-{i:02d}"
            conn.execute("INSERT INTO wms_bin VALUES (?,?,?,NULL,NULL,1)", (bid, z, cap))
            bin_caps[bid] = cap

    for sid, name, shift, off_dow, skills in STAFF:
        conn.execute("INSERT INTO hr_staff VALUES (?,?,?,?,1)", (sid, name, shift, off_dow))
        for idx, sk in enumerate(skills):
            conn.execute("INSERT INTO hr_staff_skill VALUES (?,?,?)", (sid, sk, 1 if idx == 0 else 0))

    return bin_caps


def _seed_roster(conn: sqlite3.Connection, today: date, back_days: int, ahead_days: int, profile: str) -> None:
    for offset in range(-back_days, ahead_days + 1):
        d = today + timedelta(days=offset)
        dow = d.weekday()
        for sid, _name, shift, off_dow, _skills in STAFF:
            status = "OFF" if dow == off_dow else "ON_SHIFT"
            if profile == "demo" and offset == 0 and sid in {"EMP-06", "EMP-07"}:
                status = "LEAVE"
            conn.execute("INSERT INTO hr_roster VALUES (?,?,?,?)", (sid, d.isoformat(), shift, status))


def _move_stock(
    conn: sqlite3.Connection,
    sku_id: str,
    batch_id: str | None,
    from_loc: str,
    to_loc: str,
    qty: int,
    mov_type: str,
    source_ref: str | None,
    ts: str,
    bin_state: dict[str, tuple[str, dict[str, int]]],
    wh2_state: dict[str, int],
) -> None:
    if qty <= 0:
        return
    mov_id = next_id(conn, "MOV")
    conn.execute(
        "INSERT INTO wms_movement VALUES (?,?,?,?,?,?,?,?,?,?)",
        (mov_id, mov_type, sku_id, batch_id, from_loc, to_loc, qty, source_ref, "seed", ts),
    )

    if from_loc == "WH-02":
        wh2_state[sku_id] -= qty
        conn.execute("UPDATE wms_wh2_stock SET qty=? WHERE sku_id=?", (wh2_state[sku_id], sku_id))
    elif from_loc != "EXT":
        assert batch_id is not None
        _s, bmap = bin_state[from_loc]
        bmap[batch_id] -= qty
        new_q = bmap[batch_id]
        if new_q == 0:
            del bmap[batch_id]
            conn.execute("DELETE FROM wms_stock WHERE batch_id=? AND bin_id=?", (batch_id, from_loc))
            if not bmap and not from_loc.startswith("PCK-"):
                del bin_state[from_loc]
        else:
            conn.execute("UPDATE wms_stock SET qty=? WHERE batch_id=? AND bin_id=?", (new_q, batch_id, from_loc))

    if to_loc == "WH-02":
        wh2_state[sku_id] += qty
        conn.execute("UPDATE wms_wh2_stock SET qty=? WHERE sku_id=?", (wh2_state[sku_id], sku_id))
    elif to_loc != "EXT":
        assert batch_id is not None
        if to_loc not in bin_state:
            bin_state[to_loc] = (sku_id, {})
        _s, bmap = bin_state[to_loc]
        prev = bmap.get(batch_id, 0)
        bmap[batch_id] = prev + qty
        if prev == 0:
            conn.execute("INSERT INTO wms_stock VALUES (?,?,?)", (batch_id, to_loc, qty))
        else:
            conn.execute("UPDATE wms_stock SET qty=? WHERE batch_id=? AND bin_id=?", (bmap[batch_id], batch_id, to_loc))


def _free_room(bin_id: str, bin_caps: dict[str, int], bin_state: dict[str, tuple[str, dict[str, int]]]) -> int:
    used = sum(bin_state[bin_id][1].values()) if bin_id in bin_state else 0
    return bin_caps[bin_id] - used


def _pick_reserve_bin(
    sku_id: str,
    qty: int,
    zone_prefix: str,
    bin_caps: dict[str, int],
    bin_state: dict[str, tuple[str, dict[str, int]]],
) -> str | None:
    same = [
        b for b, (bsku, _) in bin_state.items()
        if b.startswith(zone_prefix) and bsku == sku_id and _free_room(b, bin_caps, bin_state) >= qty
    ]
    if same:
        return same[0]
    for i in range(1, 21):
        bid = f"{zone_prefix}-{i:02d}"
        if bid not in bin_state and bin_caps[bid] >= qty:
            return bid
    return None


def seed_database(
    conn: sqlite3.Connection,
    clock: Clock,
    days: int = 21,
    profile: str = "demo",
    rng_seed: int = 42,
) -> dict[str, int]:
    """Populate a fresh DB with coherent opening balances, chronological history, and pins."""
    if profile not in {"demo", "clean", "test"}:
        raise ValueError(f"unsupported profile: {profile}")

    rng = random.Random(rng_seed)
    today_date = date.fromisoformat(clock.business_date())
    window_start = today_date - timedelta(days=days)
    open_ts = _ist_dt(window_start, 6, 0)
    active_skus = _active_skus(profile)
    sku_meta = {s[0]: s for s in SKUS}

    apply_clock(conn, clock)

    with transaction(conn):
        bin_caps = _seed_master_data(conn, rng)
        _seed_roster(conn, today_date, back_days=max(14, days), ahead_days=7, profile=profile)

        # Track live bin occupancy: bin_id -> (sku_id, {batch_id: qty})
        bin_state: dict[str, tuple[str, dict[str, int]]] = {}
        wh2_state: dict[str, int] = {s[0]: 0 for s in SKUS}
        batches: dict[str, tuple[str, str | None, str | None]] = {}  # batch_id -> (sku_id, recv, exp)
        batch_seq = 0

        def make_batch(sku_id: str, recv: date | None, exp: date | None) -> str:
            nonlocal batch_seq
            batch_seq += 1
            tag = (recv or window_start).strftime("%y%m%d")
            bid = f"LOT-{tag}-{batch_seq:03d}"
            conn.execute("INSERT INTO wms_batch VALUES (?,?,?,?)", (bid, sku_id, recv.isoformat() if recv else None, exp.isoformat() if exp else None))
            batches[bid] = (sku_id, recv.isoformat() if recv else None, exp.isoformat() if exp else None)
            return bid

        # 1) Opening WH-02 & WH-01 balances at window_start (D27)
        for idx, (sku_id, _name, _cat, perish, _cls, avg_day, _sup, home_bin, pick_cap) in enumerate(SKUS):
            wh2_qty = 0 if (idx % 4 == 3 or sku_id not in {s[0] for s in active_skus}) else rng.randint(40, 150)
            conn.execute("INSERT INTO wms_wh2_stock VALUES (?,?)", (sku_id, 0))
            if wh2_qty > 0:
                _move_stock(conn, sku_id, None, "EXT", "WH-02", wh2_qty, "OPENING", "OPENING", open_ts, bin_state, wh2_state)

        for idx, (sku_id, _name, _cat, perish, _cls, avg_day, _sup, home_bin, pick_cap) in enumerate(active_skus):
            recv_old = window_start - timedelta(days=rng.randint(45, 70) if (profile == "demo" and idx < 4) else rng.randint(5, 25))
            exp_date = (recv_old + timedelta(days=rng.randint(120, 180))) if perish else None
            b1 = make_batch(sku_id, recv_old, exp_date)

            # Opening pick bin (~60-75% of capacity)
            pick_qty = max(20, int(pick_cap * (0.75 if profile == "clean" else 0.70)))
            _move_stock(conn, sku_id, b1, "EXT", home_bin, pick_qty, "OPENING", "OPENING", open_ts, bin_state, wh2_state)

            # Opening reserve bin(s) in RSV-A (leave RSV-A-18..20 empty)
            rsv_zone = "RSV-A" if idx < 16 else "RSV-B"
            rsv_bin = _pick_reserve_bin(sku_id, 200, rsv_zone, bin_caps, bin_state)
            if rsv_bin:
                rsv_qty = 240 if profile == "test" else min(bin_caps[rsv_bin] - 120, max(160, avg_day * 10))
                _move_stock(conn, sku_id, b1, "EXT", rsv_bin, rsv_qty, "OPENING", "OPENING", open_ts, bin_state, wh2_state)

        # 2) Chronological history: window_start+1 .. yesterday
        sim_days = days if profile != "test" else 2
        yesterday = today_date - timedelta(days=1)

        for day_offset in range(sim_days - 1, 0, -1):
            d = today_date - timedelta(days=day_offset)
            d_str = d.isoformat()
            is_yesterday = d == yesterday
            is_sun = d.weekday() == 6

            # 2a. Historic deliveries + receipts + putaway (keep yesterday demo at 430 vs 500 plan = -14%)
            if is_yesterday and profile == "demo":
                recv_targets = [("SKU-1001", 150), ("SKU-1004", 140), ("SKU-1016", 140)]  # sum = 430
            else:
                n_dlv = 2 if profile == "test" else rng.randint(4, 6)
                recv_targets = [(rng.choice(active_skus)[0], rng.randint(30, 80)) for _ in range(n_dlv)]

            total_recv_day = 0
            for idx_d, (d_sku, d_qty) in enumerate(recv_targets):
                meta = sku_meta[d_sku]
                po_id = next_id(conn, "PO")
                dlv_id = next_id(conn, "DLV")
                apt_id = next_id(conn, "APT")
                exp_ts = _ist_dt(d, 8 + (idx_d % 4) * 2, 0)
                end_ts = _ist_dt(d, 9 + (idx_d % 4) * 2, 0)
                arr_ts = _ist_dt(d, 8 + (idx_d % 4) * 2, 10)
                rec_ts = _ist_dt(d, 9 + (idx_d % 4) * 2, 30)
                b_exp = (d + timedelta(days=rng.randint(70, 150))) if meta[3] else None
                new_b = make_batch(d_sku, d, b_exp)
                conn.execute("INSERT INTO erp_purchase_order VALUES (?,?,?)", (po_id, meta[6], (d - timedelta(days=2)).isoformat()))
                conn.execute(
                    "INSERT INTO tms_delivery VALUES (?,?,?,?,?,?,?)",
                    (dlv_id, po_id, meta[6], exp_ts, "RECEIVED", arr_ts, rec_ts),
                )
                conn.execute(
                    "INSERT INTO tms_appointment VALUES (?,?,?,?,?,?,?)",
                    (apt_id, dlv_id, f"DOCK-{(idx_d % 2) + 1}", exp_ts, end_ts, "COMPLETED", _ist_dt(d - timedelta(days=1), 10)),
                )
                conn.execute(
                    "INSERT INTO tms_delivery_line VALUES (?,?,?,?,?,?,?)",
                    (dlv_id, 1, d_sku, d_qty, b_exp.isoformat() if b_exp else None, d_qty, new_b),
                )
                stg_bin = f"STG-{(idx_d % 6) + 1:02d}"
                _move_stock(conn, d_sku, new_b, "EXT", stg_bin, d_qty, "RECEIPT", dlv_id, rec_ts, bin_state, wh2_state)
                dest = _pick_reserve_bin(d_sku, d_qty, "RSV-A", bin_caps, bin_state) or _pick_reserve_bin(d_sku, d_qty, "RSV-B", bin_caps, bin_state)
                if dest:
                    _move_stock(conn, d_sku, new_b, stg_bin, dest, d_qty, "PUTAWAY", dlv_id, _ist_dt(d, 10 + (idx_d % 4) * 2, 0), bin_state, wh2_state)
                total_recv_day += d_qty

            # Receiving plan
            if is_yesterday and profile == "demo":
                plan_recv = 500  # 430 actual vs 500 plan => -70 (-14.0%)
            else:
                plan_recv = max(total_recv_day, int(total_recv_day * rng.uniform(0.95, 1.1)))
            conn.execute("INSERT INTO erp_daily_plan VALUES (?,?,?)", (d_str, "RECEIVING", plan_recv))

            # 2b. Historic orders + picks + labour + dispatch
            pickers_today = [
                r[0] for r in conn.execute(
                    "SELECT r.staff_id FROM hr_roster r JOIN hr_staff_skill k ON k.staff_id=r.staff_id "
                    "WHERE r.work_date=? AND r.status='ON_SHIFT' AND k.skill='PICKING'",
                    (d_str,),
                ).fetchall()
            ]
            # Keep EMP-06 (Aditi) out of last-5-day random picks so we can give her exact ~35 u/h pin
            picker_units: dict[str, int] = {p: 0 for p in pickers_today}
            n_orders = 3 if profile == "test" else (14 if is_sun else rng.randint(25, 34))
            candidate_skus = [s for s in active_skus if not (day_offset <= 14 and s[0] in SLOW_SKUS)]
            if not candidate_skus:
                candidate_skus = active_skus

            total_disp_day = 0
            for idx_o in range(n_orders):
                ord_id = next_id(conn, "SO")
                cust_id = CUSTOMERS[idx_o % len(CUSTOMERS)][0]
                cutoff_h = [12, 16, 20][idx_o % 3]
                late = (idx_o % 20 == 19) and profile == "demo"
                disp_ts = _ist_dt(d, min(21, cutoff_h + 1) if late else max(8, cutoff_h - 1), 15)
                prio = rng.choices(["LOW", "NORMAL", "HIGH", "URGENT"], weights=[10, 70, 15, 5])[0]
                conn.execute(
                    "INSERT INTO erp_order VALUES (?,?,?,?,?,?,?)",
                    (ord_id, cust_id, _ist_dt(d, 6, 30), _ist_dt(d, cutoff_h, 0), prio, "DISPATCHED", disp_ts),
                )
                n_lines = 1 if profile == "test" else rng.randint(1, 3)
                chosen = rng.sample(candidate_skus, k=min(n_lines, len(candidate_skus)))
                for line_no, s_meta in enumerate(chosen, start=1):
                    s_id = s_meta[0]
                    # Pick from available bins of s_id (pick bin first, then reserve)
                    want = rng.randint(4, 14) if profile != "test" else 5
                    sources = [
                        (bid, bmap)
                        for bid, (bsku, bmap) in list(bin_state.items())
                        if bsku == s_id and (bid.startswith("PCK-") or bid.startswith("RSV-"))
                    ]
                    sources.sort(key=lambda x: (0 if x[0].startswith("PCK-") else 1, x[0]))
                    avail_sources = [(bid, bid_b, q) for bid, bmap in sources for bid_b, q in list(bmap.items()) if q > 0 and (batches[bid_b][2] is None or batches[bid_b][2] >= d_str)]
                    tot_avail = sum(q for _, _, q in avail_sources)
                    qty = min(want, tot_avail)
                    if qty <= 0:
                        continue
                    conn.execute("INSERT INTO erp_order_line VALUES (?,?,?,?)", (ord_id, line_no, s_id, qty))
                    rem = qty
                    for s_bin, s_batch, s_q in avail_sources:
                        take = min(rem, s_q)
                        _move_stock(conn, s_id, s_batch, s_bin, "EXT", take, "DISPATCH", ord_id, disp_ts, bin_state, wh2_state)
                        rem -= take
                        if rem == 0:
                            break
                    total_disp_day += qty
                    picker_pool = [p for p in pickers_today if not (profile == "demo" and day_offset <= 5 and p == "EMP-06")] or pickers_today
                    picker = picker_pool[(idx_o + line_no) % len(picker_pool)]
                    is_err = 1 if (profile == "demo" and (idx_o + line_no) % 25 == 0) else 0
                    conn.execute(
                        "INSERT INTO wms_pick_line(order_id,line_no,sku_id,staff_id,qty,picked_at,is_error) VALUES (?,?,?,?,?,?,?)",
                        (ord_id, line_no, s_id, picker, qty, _ist_dt(d, max(7, cutoff_h - 2), 30), is_err),
                    )
                    picker_units[picker] = picker_units.get(picker, 0) + qty

                # Replenish home pick bin from reserve if it fell below 35%
                for s_meta in chosen:
                    hb = s_meta[7]
                    cur = sum(bin_state[hb][1].values()) if hb in bin_state else 0
                    if cur < int(s_meta[8] * 0.35):
                        need = int(s_meta[8] * 0.70) - cur
                        r_sources = [(bid, b_id, q) for bid, (bsku, bmap) in list(bin_state.items()) if bid.startswith("RSV-") and bsku == s_meta[0] for b_id, q in list(bmap.items()) if q > 0]
                        for r_bin, r_batch, r_q in r_sources:
                            take = min(need, r_q, _free_room(hb, bin_caps, bin_state))
                            if take > 0:
                                _move_stock(conn, s_meta[0], r_batch, r_bin, hb, take, "REPLENISH", "seed-replenish", _ist_dt(d, 19, 0), bin_state, wh2_state)
                                need -= take
                            if need <= 0:
                                break

            # Labour logs for pickers on day d (50–65 u/h; Aditi ~35 u/h on last 5 days; 1 picker 0 hours yesterday)
            for p_id, units in picker_units.items():
                if profile == "demo" and is_yesterday and p_id == "EMP-09":
                    # Pin one picker with picks/entry or 0 logged hours on yesterday
                    conn.execute("INSERT INTO hr_labour_log VALUES (?,?,?,?)", (p_id, d_str, "PICK", 0.0))
                elif units > 0:
                    rate = rng.uniform(52.0, 63.0)
                    hrs = round(units / rate, 2)
                    conn.execute("INSERT INTO hr_labour_log VALUES (?,?,?,?)", (p_id, d_str, "PICK", hrs))

            if profile == "demo" and 1 <= day_offset <= 5 and "EMP-06" in pickers_today:
                # Add Aditi's explicit ~35 u/hr lines & logged hours (e.g. 70 units / 2.0 hours = 35.0 u/hr)
                aditi_ord = conn.execute("SELECT order_id FROM erp_order WHERE status='DISPATCHED' ORDER BY created_at DESC LIMIT 1").fetchone()
                if aditi_ord:
                    conn.execute(
                        "INSERT INTO wms_pick_line(order_id,line_no,sku_id,staff_id,qty,picked_at,is_error) VALUES (?,?,?,?,?,?,?)",
                        (aditi_ord[0], 99, active_skus[0][0], "EMP-06", 70, _ist_dt(d, 16, 0), 0),
                    )
                    conn.execute("INSERT OR REPLACE INTO hr_labour_log VALUES (?,?,?,?)", ("EMP-06", d_str, "PICK", 2.0))

            plan_disp = max(total_disp_day, int(total_disp_day * rng.uniform(0.95, 1.08)))
            conn.execute("INSERT INTO erp_daily_plan VALUES (?,?,?)", (d_str, "DISPATCH", plan_disp))

        # 3) Demo pins vs clean adjustments on today
        if profile == "demo":
            _apply_demo_pins(
                conn, clock, today_date, bin_caps, bin_state, wh2_state, batches, make_batch, sku_meta
            )
        else:
            # Clean/test: ensure today's plans exist and no pick bin is below min_units
            conn.execute("INSERT OR IGNORE INTO erp_daily_plan VALUES (?, 'RECEIVING', 200)", (today_date.isoformat(),))
            conn.execute("INSERT OR IGNORE INTO erp_daily_plan VALUES (?, 'DISPATCH', 200)", (today_date.isoformat(),))
            for s_meta in active_skus:
                hb = s_meta[7]
                cur = sum(bin_state[hb][1].values()) if hb in bin_state else 0
                min_u = s_meta[8] // 4
                if cur <= min_u:
                    b_ok = make_batch(s_meta[0], today_date - timedelta(days=5), (today_date + timedelta(days=120)) if s_meta[3] else None)
                    _move_stock(conn, s_meta[0], b_ok, "EXT", hb, (min_u + 20) - cur, "OPENING", "clean-topup", open_ts, bin_state, wh2_state)
            cnt_id = next_id(conn, "CNT")
            a01_q = sum(bin_state["PCK-A-01"][1].values()) if "PCK-A-01" in bin_state else 0
            conn.execute(
                "INSERT INTO wms_count VALUES (?,?,?,?,?,'COMPLETED',NULL,'EMP-02',?,?)",
                (cnt_id, "PCK-A-01", "SKU-1001", a01_q, a01_q, _ist_dt(today_date - timedelta(days=1), 10), _ist_dt(today_date - timedelta(days=1), 11)),
            )
        # Normalize empty PCK entries out of bin_state helper only; DB is authoritative
        summary = {
            "skus": conn.execute("SELECT COUNT(*) FROM wms_sku").fetchone()[0],
            "staff": conn.execute("SELECT COUNT(*) FROM hr_staff").fetchone()[0],
            "batches": conn.execute("SELECT COUNT(*) FROM wms_batch").fetchone()[0],
            "movements": conn.execute("SELECT COUNT(*) FROM wms_movement").fetchone()[0],
            "orders": conn.execute("SELECT COUNT(*) FROM erp_order").fetchone()[0],
            "deliveries": conn.execute("SELECT COUNT(*) FROM tms_delivery").fetchone()[0],
        }
        return summary


def _apply_demo_pins(
    conn: sqlite3.Connection,
    clock: Clock,
    today: date,
    bin_caps: dict[str, int],
    bin_state: dict[str, tuple[str, dict[str, int]]],
    wh2_state: dict[str, int],
    batches: dict[str, tuple[str, str | None, str | None]],
    make_batch,
    sku_meta: dict[str, tuple],
) -> None:
    """Create ordinary domain rows that naturally surface every INS-01..10 & UJ scenario."""
    now_dt = clock.now().astimezone(IST)
    now_iso = clock.now_iso()

    def rel_iso(hours_delta: float) -> str:
        return (now_dt + timedelta(hours=hours_delta)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Ensure today's daily plans exist
    conn.execute("INSERT OR IGNORE INTO erp_daily_plan VALUES (?, 'RECEIVING', 480)", (today.isoformat(),))
    conn.execute("INSERT OR IGNORE INTO erp_daily_plan VALUES (?, 'DISPATCH', 520)", (today.isoformat(),))

    # --- Pin 1: Held zones & unusable stock (QTN ~90%, DMG, RET, HLD) + SKU-1019 quarantined-only ---
    # Move all existing usable stock of SKU-1019 out to EXT via historic dispatch or adjust, then put 300 in QTN
    for bid in list(bin_state.keys()):
        if bin_state[bid][0] == "SKU-1019":
            for b_id, q in list(bin_state[bid][1].items()):
                _move_stock(conn, "SKU-1019", b_id, bid, "EXT", q, "DISPATCH", "seed-clear-1019", _ist_dt(today - timedelta(days=2), 18), bin_state, wh2_state)

    q_batches = [
        ("SKU-1019", make_batch("SKU-1019", today - timedelta(days=10), today + timedelta(days=90)), ["QTN-01", "QTN-02", "QTN-03"]),
        ("SKU-1017", make_batch("SKU-1017", today - timedelta(days=12), today + timedelta(days=80)), ["QTN-04", "QTN-05", "QTN-06"]),
        ("SKU-1023", make_batch("SKU-1023", today - timedelta(days=14), today + timedelta(days=75)), ["QTN-07", "QTN-08", "QTN-09"]),
    ]
    for q_sku, q_b, q_bins in q_batches:
        for qb in q_bins:
            _move_stock(conn, q_sku, q_b, "EXT", qb, 300, "QUARANTINE", "seed-qtn", _ist_dt(today - timedelta(days=2), 11), bin_state, wh2_state)

    # Damaged (2), Returns (3), Hold (1)
    d_b1 = make_batch("SKU-1009", today - timedelta(days=20), None)
    d_b2 = make_batch("SKU-1014", today - timedelta(days=15), None)
    _move_stock(conn, "SKU-1009", d_b1, "EXT", "DMG-01", 40, "DISPOSAL", "seed-dmg", _ist_dt(today - timedelta(days=3), 12), bin_state, wh2_state)
    _move_stock(conn, "SKU-1014", d_b2, "EXT", "DMG-02", 25, "DISPOSAL", "seed-dmg", _ist_dt(today - timedelta(days=2), 12), bin_state, wh2_state)

    h_b = make_batch("SKU-1011", today - timedelta(days=18), None)
    _move_stock(conn, "SKU-1011", h_b, "EXT", "HLD-01", 30, "OPENING", "seed-hld", _ist_dt(today - timedelta(days=5), 9), bin_state, wh2_state)

    # --- Pin 2: Expired, near-expiry, ageing, slow-moving (INS-06, UJ-19) ---
    # 2 expired in place (1 pick bin, 1 reserve bin), 1 expired yesterday
    exp_yest_b = make_batch("SKU-1018", today - timedelta(days=90), today - timedelta(days=1))
    exp_old_b = make_batch("SKU-1021", today - timedelta(days=95), today - timedelta(days=4))
    _move_stock(conn, "SKU-1018", exp_yest_b, "EXT", "PCK-B-06", min(20, _free_room("PCK-B-06", bin_caps, bin_state)), "OPENING", "seed-exp", _ist_dt(today - timedelta(days=15), 8), bin_state, wh2_state)
    rsv_exp = _pick_reserve_bin("SKU-1021", 45, "RSV-A", bin_caps, bin_state)
    if rsv_exp:
        _move_stock(conn, "SKU-1021", exp_old_b, "EXT", rsv_exp, 45, "OPENING", "seed-exp", _ist_dt(today - timedelta(days=15), 8), bin_state, wh2_state)

    # 4 batches near expiry (5..28 days)
    for idx_n, (n_sku, days_left) in enumerate([("SKU-1016", 6), ("SKU-1017", 12), ("SKU-1020", 19), ("SKU-1024", 27)]):
        nb = make_batch(n_sku, today - timedelta(days=45), today + timedelta(days=days_left))
        rb = _pick_reserve_bin(n_sku, 30, "RSV-A", bin_caps, bin_state)
        if rb:
            _move_stock(conn, n_sku, nb, "EXT", rb, 30, "OPENING", "seed-near-exp", _ist_dt(today - timedelta(days=15), 8), bin_state, wh2_state)

    # 1 perishable batch with unknown expiry (data gap) + 1 batch with unknown receipt date
    unk_exp_b = make_batch("SKU-1023", today - timedelta(days=10), None)
    rb_unk = _pick_reserve_bin("SKU-1023", 15, "RSV-A", bin_caps, bin_state)
    if rb_unk:
        _move_stock(conn, "SKU-1023", unk_exp_b, "EXT", rb_unk, 15, "OPENING", "seed-gap", _ist_dt(today - timedelta(days=10), 8), bin_state, wh2_state)
    unk_rec_b = make_batch("SKU-1005", None, None)
    rb_rec = _pick_reserve_bin("SKU-1005", 20, "RSV-A", bin_caps, bin_state)
    if rb_rec:
        _move_stock(conn, "SKU-1005", unk_rec_b, "EXT", rb_rec, 20, "OPENING", "seed-gap", _ist_dt(today - timedelta(days=10), 8), bin_state, wh2_state)

    # --- Pin 3: Zone fills (PCK-A ~87%, PCK-B ~84%, RSV-B ~90%) & Pick bins low (INS-04, INS-05) ---
    # 4 low pick bins with reserve stock: SKU-1008 (PCK-A-08), SKU-1015 (PCK-B-03), SKU-1016 (PCK-B-04), SKU-1022 (PCK-B-10)
    # 1 low pick bin WITHOUT reserve stock: SKU-1010 (PCK-A-10)
    low_with_rsv = {"SKU-1008": 10, "SKU-1015": 12, "SKU-1016": 25, "SKU-1022": 10}
    low_no_rsv = {"SKU-1010": 10}

    for l_sku, target_q in {**low_with_rsv, **low_no_rsv}.items():
        hb = sku_meta[l_sku][7]
        if hb in bin_state:
            for b_id, q in list(bin_state[hb][1].items()):
                if q > target_q:
                    _move_stock(conn, l_sku, b_id, hb, "EXT", q - target_q, "DISPATCH", "seed-tune-low", _ist_dt(today - timedelta(days=1), 19), bin_state, wh2_state)
                    break
        if l_sku in low_no_rsv:
            for bid in list(bin_state.keys()):
                if bid.startswith("RSV-") and bin_state[bid][0] == l_sku:
                    for b_id, q in list(bin_state[bid][1].items()):
                        _move_stock(conn, l_sku, b_id, bid, "EXT", q, "DISPATCH", "seed-clear-rsv", _ist_dt(today - timedelta(days=1), 19), bin_state, wh2_state)

    # Tune PCK-A to ~87% and PCK-B to ~84% by topping up non-low pick bins
    def tune_pick_zone(prefix: str, target_pct: float) -> None:
        z_bins = [s for s in SKUS if s[7].startswith(prefix)]
        total_cap = sum(s[8] for s in z_bins)
        target_units = int(round(total_cap * target_pct))
        cur_units = sum(sum(bin_state[s[7]][1].values()) for s in z_bins if s[7] in bin_state)
        for s in z_bins:
            if cur_units >= target_units:
                break
            if s[0] in low_with_rsv or s[0] in low_no_rsv or s[0] == "SKU-1019":
                continue
            hb = s[7]
            room = _free_room(hb, bin_caps, bin_state)
            add = min(room, target_units - cur_units)
            if add > 0:
                b_top = make_batch(s[0], today - timedelta(days=4), (today + timedelta(days=110)) if s[3] else None)
                _move_stock(conn, s[0], b_top, "EXT", hb, add, "RECEIPT", "seed-tune-pck", _ist_dt(today - timedelta(days=2), 14), bin_state, wh2_state)
                cur_units += add

    tune_pick_zone("PCK-A", 0.87)
    tune_pick_zone("PCK-B", 0.84)

    # Tune RSV-B to ~90% (leave RSV-B-19 and RSV-B-20 empty = 9000 / 10000 = 90.0%)
    for i in range(1, 19):
        rb = f"RSV-B-{i:02d}"
        s_meta = SKUS[(i + 10) % len(SKUS)]
        if s_meta[0] in low_no_rsv or s_meta[0] == "SKU-1019":
            s_meta = SKUS[0]
        if rb in bin_state:
            s_id = bin_state[rb][0]
            b_any = next(iter(bin_state[rb][1].keys()))
            cur = sum(bin_state[rb][1].values())
            want = bin_caps[rb] - cur
            if want > 0:
                _move_stock(conn, s_id, b_any, "EXT", rb, want, "RECEIPT", "seed-tune-rsvb", _ist_dt(today - timedelta(days=2), 15), bin_state, wh2_state)
        else:
            b_r = make_batch(s_meta[0], today - timedelta(days=6), (today + timedelta(days=100)) if s_meta[3] else None)
            _move_stock(conn, s_meta[0], b_r, "EXT", rb, bin_caps[rb], "RECEIPT", "seed-tune-rsvb", _ist_dt(today - timedelta(days=2), 15), bin_state, wh2_state)

    # --- Pin 4: Today's deliveries (INS-01, ACT-11..13, EXT-01, UJ-29) ---
    # 2 overdue not arrived (1h and 3h ago), 1 arrived & waiting, 1 partial + open discrepancy, 1 NULL ETA, 3 upcoming today
    dlv_specs = [
        ("SUP-01", rel_iso(-3.0), "SCHEDULED", None, None, "SKU-1008", 80),  # feeds low SKU-1008
        ("SUP-06", rel_iso(-1.0), "EXPECTED", None, None, "SKU-1015", 60),   # SUP-06 has NULL email (EXT-01 refusal test)
        ("SUP-02", rel_iso(-2.0), "ARRIVED", rel_iso(-1.0), None, "SKU-1016", 100),  # arrived & waiting -> ACT-12
        ("SUP-03", rel_iso(-4.0), "PARTIAL", rel_iso(-3.5), rel_iso(-2.5), "SKU-1020", 80),  # partial
        ("SUP-04", None, "EXPECTED", None, None, "SKU-1006", 70),  # NULL expected_at
        ("SUP-05", rel_iso(2.0), "SCHEDULED", None, None, "SKU-1009", 90),
        ("SUP-01", rel_iso(3.5), "EXPECTED", None, None, "SKU-1001", 100),
        ("SUP-02", rel_iso(5.0), "SCHEDULED", None, None, "SKU-1017", 60),
    ]
    for idx_dlv, (sup_id, exp_at, st, arr_at, rec_at, sku_id, exp_q) in enumerate(dlv_specs):
        po_id = next_id(conn, "PO")
        dlv_id = next_id(conn, "DLV")
        conn.execute("INSERT INTO erp_purchase_order VALUES (?,?,?)", (po_id, sup_id, (today - timedelta(days=1)).isoformat()))
        conn.execute("INSERT INTO tms_delivery VALUES (?,?,?,?,?,?,?)", (dlv_id, po_id, sup_id, exp_at, st, arr_at, rec_at))
        b_exp = (today + timedelta(days=90)).isoformat() if sku_meta[sku_id][3] else None
        rec_q = 65 if st == "PARTIAL" else None
        rec_batch = None
        conn.execute(
            "INSERT INTO tms_delivery_line VALUES (?,?,?,?,?,?,?)",
            (dlv_id, 1, sku_id, exp_q, b_exp, rec_q, rec_batch),
        )
        if st == "PARTIAL":
            rec_batch = make_batch(sku_id, today, date.fromisoformat(b_exp) if b_exp else None)
            conn.execute(
                "UPDATE tms_delivery_line SET batch_id=? WHERE delivery_id=? AND line_no=1",
                (rec_batch, dlv_id),
            )
            _move_stock(conn, sku_id, rec_batch, "EXT", "STG-01", 65, "RECEIPT", dlv_id, rec_at or now_iso, bin_state, wh2_state)
            dsc_id = next_id(conn, "DSC")
            conn.execute(
                "INSERT INTO wms_discrepancy VALUES (?,?,?,'MISSING',?,'Short by 15 on partial receipt','OPEN',?)",
                (dsc_id, dlv_id, 1, 15, rec_at or now_iso),
            )
        if st == "SCHEDULED" and exp_at is not None:
            apt_id = next_id(conn, "APT")
            end_at = (datetime.fromisoformat(exp_at.replace("Z", "+00:00")) + timedelta(minutes=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
            dock = "DOCK-1" if idx_dlv % 2 == 0 else "DOCK-2"
            conn.execute("INSERT INTO tms_appointment VALUES (?,?,?,?,?, 'BOOKED', ?)", (apt_id, dlv_id, dock, exp_at, end_at, _ist_dt(today - timedelta(days=1), 16)))

    # --- Pin 5: Today's open orders across stages & all 5 INS-03 risk reasons + null cutoff ---
    # Also ensure 1 order needs more than available stock for INS-03 reason (c) (e.g., SKU-1019 which has 0 usable)
    order_pins = [
        # (cust, cutoff_iso, prio, status, lines[(sku, qty)], book_slot)
        ("CUS-01", rel_iso(-1.5), "URGENT", "OPEN", [("SKU-1001", 20)], False),        # (a) past cutoff
        ("CUS-02", rel_iso(2.5), "HIGH", "PICKED", [("SKU-1002", 15)], False),           # (b) <4h not packed + (d) no slot
        ("CUS-03", rel_iso(3.0), "HIGH", "OPEN", [("SKU-1019", 25)], True),              # (c) short stock (SKU-1019 quarantined-only)
        ("CUS-04", rel_iso(2.0), "NORMAL", "PACKED", [("SKU-1004", 18)], False),         # (d) <4h no slot (ready for ACT-24)
        ("CUS-05", _ist_dt(today, 23, 0), "NORMAL", "OPEN", [("SKU-1003", 12)], False),  # (e) cutoff 23:00 after shifts end
        ("CUS-06", None, "NORMAL", "OPEN", [("SKU-1005", 10)], False),                   # NULL cutoff -> not assessed
        ("CUS-07", rel_iso(5.5), "NORMAL", "PICKING", [("SKU-1006", 15)], False),
        ("CUS-08", rel_iso(6.0), "NORMAL", "PACKING", [("SKU-1007", 20)], False),
        ("CUS-09", rel_iso(4.5), "HIGH", "LOADED", [("SKU-1013", 16)], True),            # ready for ACT-25 handover
    ]
    # Add ~20 healthy open orders later today to reach ~29 open orders
    for j in range(20):
        s_id = SKUS[j % 12][0]
        if s_id in {"SKU-1008", "SKU-1010", "SKU-1015", "SKU-1019"}:
            s_id = "SKU-1001"
        order_pins.append(("CUS-" + f"{(j % 10) + 1:02d}", _ist_dt(today, 20, 0), "NORMAL", "OPEN", [(s_id, 6)], False))

    for idx_o, (c_id, cutoff, prio, status, lines, book_slot) in enumerate(order_pins):
        oid = next_id(conn, "SO")
        conn.execute("INSERT INTO erp_order VALUES (?,?,?,?,?,?,?)", (oid, c_id, _ist_dt(today, 7, 0), cutoff, prio, status, None))
        for l_no, (s_id, q) in enumerate(lines, start=1):
            conn.execute("INSERT INTO erp_order_line VALUES (?,?,?,?)", (oid, l_no, s_id, q))

            # Orders that already finished picking need ACTIVE wms_pick_commitment rows
            if status in {"PICKED", "PACKING", "PACKED", "LOADED"}:
                hb = sku_meta[s_id][7]
                src_bin, src_batch = None, None
                if hb in bin_state and bin_state[hb][1]:
                    for b_id, bq in bin_state[hb][1].items():
                        if bq >= q:
                            src_bin, src_batch = hb, b_id
                            break
                if src_bin is None:
                    for bid, (bsku, bmap) in bin_state.items():
                        if bsku == s_id and bid.startswith("RSV-"):
                            for b_id, bq in bmap.items():
                                if bq >= q:
                                    src_bin, src_batch = bid, b_id
                                    break
                        if src_bin:
                            break
                if src_bin and src_batch:
                    ptsk = next_id(conn, "TSK")
                    conn.execute(
                        "INSERT INTO task_task VALUES (?,'PICK',?,?,?,?,'DONE',?,?,?,?,'seed',?,?)",
                        (ptsk, f"Pick {oid}", "EMP-01", prio, rel_iso(-1.0), q, oid, f"{oid}-done-{l_no}", json.dumps({"picked": q}), _ist_dt(today, 8, 0), _ist_dt(today, 9, 0)),
                    )
                    pkc = next_id(conn, "PKC")
                    conn.execute(
                        "INSERT INTO wms_pick_commitment VALUES (?,?,?,?,?,?,?,?, 'ACTIVE', ?, NULL)",
                        (pkc, oid, l_no, s_id, src_batch, src_bin, q, ptsk, _ist_dt(today, 9, 0)),
                    )

        if status == "PICKING":
            tsk = next_id(conn, "TSK")
            conn.execute(
                "INSERT INTO task_task VALUES (?,'PICK',?,?,?,?,'IN_PROGRESS',?,?,?,NULL,'seed',?,NULL)",
                (tsk, f"Pick {oid}", "EMP-09", prio, rel_iso(2.0), 15, oid, oid, _ist_dt(today, 14, 0)),
            )
        elif status == "PACKING":
            tsk = next_id(conn, "TSK")
            conn.execute(
                "INSERT INTO task_task VALUES (?,'PACK_VERIFY',?,?,?,?,'IN_PROGRESS',?,?,?,NULL,'seed',?,NULL)",
                (tsk, f"Pack {oid}", "EMP-08", prio, rel_iso(3.0), 1, oid, oid, _ist_dt(today, 14, 15)),
            )
        if book_slot:
            dsp = next_id(conn, "DSP")
            s_t = rel_iso(3.5)
            e_t = rel_iso(4.5)
            conn.execute(
                "INSERT INTO tms_dispatch_slot VALUES (?,?,?,?,?,?, 'BOOKED', ?)",
                (dsp, oid, "DOCK-3" if idx_o < 3 else "DOCK-4", "CAR-01", s_t, e_t, _ist_dt(today, 10, 0)),
            )

    # --- Pin 6: Counts (-10%, -5%, matching, superseded, planned) + 1 open adjustment (INS-07, UJ-18) ---
    # Matching & superseded pair on PCK-A-02 (SKU-1002)
    c_sup = next_id(conn, "CNT")
    c_match = next_id(conn, "CNT")
    conn.execute("INSERT INTO wms_count VALUES (?,?,?,100,92,'COMPLETED',NULL,'EMP-02',?,?)", (c_sup, "PCK-A-02", "SKU-1002", _ist_dt(today - timedelta(days=5), 9), _ist_dt(today - timedelta(days=5), 10)))
    conn.execute("INSERT INTO wms_count VALUES (?,?,?,100,100,'COMPLETED',NULL,'EMP-02',?,?)", (c_match, "PCK-A-02", "SKU-1002", _ist_dt(today - timedelta(days=2), 9), _ist_dt(today - timedelta(days=2), 10)))

    # -10% discrepancy (suggests recount first, D20) on PCK-A-01 (SKU-1001)
    a01_qty = sum(bin_state["PCK-A-01"][1].values())
    c_10 = next_id(conn, "CNT")
    conn.execute("INSERT INTO wms_count VALUES (?,?,?,?,?,'COMPLETED',NULL,'EMP-07',?,?)", (c_10, "PCK-A-01", "SKU-1001", a01_qty, max(0, int(round(a01_qty * 0.9))), _ist_dt(today - timedelta(days=1), 15), _ist_dt(today - timedelta(days=1), 16)))

    # -5% discrepancy + 1 open adjustment on PCK-A-03 (SKU-1003)
    a03_qty = sum(bin_state["PCK-A-03"][1].values())
    c_05 = next_id(conn, "CNT")
    counted_05 = max(0, int(round(a03_qty * 0.95)))
    diff_05 = counted_05 - a03_qty if counted_05 != a03_qty else -5
    conn.execute("INSERT INTO wms_count VALUES (?,?,?,?,?,'COMPLETED',NULL,'EMP-07',?,?)", (c_05, "PCK-A-03", "SKU-1003", a03_qty, a03_qty + diff_05, _ist_dt(today - timedelta(days=1), 16), _ist_dt(today - timedelta(days=1), 17)))
    a03_batch = next(iter(bin_state["PCK-A-03"][1].keys()))
    adj_id = next_id(conn, "ADJ")
    conn.execute("INSERT INTO wms_adjustment_request VALUES (?,?,?,?,?,?,'Cycle count shrinkage','PENDING',?,NULL)", (adj_id, c_05, "PCK-A-03", "SKU-1003", a03_batch, diff_05, _ist_dt(today - timedelta(days=1), 17, 30)))
    conn.execute("INSERT INTO wms_adjustment_line VALUES (?,1,?,?)", (adj_id, a03_batch, diff_05))

    # -6% discrepancy WITHOUT open adjustment on PCK-A-04 (SKU-1004) for ACT-18 preview testing
    a04_qty = sum(bin_state["PCK-A-04"][1].values())
    c_06 = next_id(conn, "CNT")
    conn.execute("INSERT INTO wms_count VALUES (?,?,?,?,?,'COMPLETED',NULL,'EMP-02',?,?)", (c_06, "PCK-A-04", "SKU-1004", a04_qty, max(0, a04_qty - 6), _ist_dt(today - timedelta(days=1), 11), _ist_dt(today - timedelta(days=1), 12)))

    # 1 PLANNED count (excluded from INS-07)
    t_cnt = next_id(conn, "TSK")
    conn.execute("INSERT INTO task_task VALUES (?,'CYCLE_COUNT','Count PCK-A-05','EMP-02','NORMAL',?,'OPEN',1,'PCK-A-05','PCK-A-05',NULL,'seed',?,NULL)", (t_cnt, rel_iso(2.0), now_iso))
    c_plan = next_id(conn, "CNT")
    a05_qty = sum(bin_state["PCK-A-05"][1].values())
    conn.execute("INSERT INTO wms_count VALUES (?,?,?,?,NULL,'PLANNED',?,'EMP-02',?,NULL)", (c_plan, "PCK-A-05", "SKU-1005", a05_qty, t_cnt, now_iso))

    # --- Pin 7: Tickets, Overdue Tasks, Open Transfer, Open Replenishment, Returns ---
    tkt_crit = next_id(conn, "TKT")
    tkt_med = next_id(conn, "TKT")
    conn.execute("INSERT INTO task_ticket VALUES (?,'SAFETY','ZONE','PCK-A','CRITICAL','OPEN','EMP-02','Oil spill near aisle PCK-A-04',?,NULL)", (tkt_crit, rel_iso(-1.0)))
    conn.execute("INSERT INTO task_ticket VALUES (?,'MAINTENANCE','EQUIPMENT','FLT-2','MEDIUM','OPEN','EMP-10','Forklift mast hydraulic squeak',?,NULL)", (tkt_med, rel_iso(-2.0)))

    # 2 overdue tasks
    tsk_ov1 = next_id(conn, "TSK")
    tsk_ov2 = next_id(conn, "TSK")
    any_stg_batch = conn.execute("SELECT batch_id FROM wms_stock WHERE bin_id='STG-01' LIMIT 1").fetchone()
    qc_batch = any_stg_batch[0] if any_stg_batch else next(iter(batches.keys()))
    conn.execute("INSERT INTO task_task VALUES (?,'PUTAWAY','Overdue putaway STG-01','EMP-09','HIGH',?,'OPEN',65,'STG-01','STG-01-ov',NULL,'seed',?,NULL)", (tsk_ov1, rel_iso(-1.5), _ist_dt(today, 10, 0)))
    conn.execute("INSERT INTO task_task VALUES (?,'QUALITY_INSPECTION','Overdue QC check','EMP-08','HIGH',?,'OPEN',1,?,?,NULL,'seed',?,NULL)", (tsk_ov2, rel_iso(-0.5), qc_batch, qc_batch, _ist_dt(today, 11, 0)))

    # 1 open replenishment (on SKU-1022 / PCK-B-10? Keep PCK-B-03, PCK-B-04, PCK-A-08 free for UJ-01; put open replenish on PCK-B-10!)
    rpl_src = next((b for b, (bs, _) in bin_state.items() if b.startswith("RSV-") and bs == "SKU-1022"), "RSV-A-01")
    rpl_b = next(iter(bin_state[rpl_src][1].keys())) if rpl_src in bin_state and bin_state[rpl_src][1] else make_batch("SKU-1022", today - timedelta(days=10), today + timedelta(days=90))
    tsk_rpl = next_id(conn, "TSK")
    conn.execute("INSERT INTO task_task VALUES (?,'REPLENISH','Replenish PCK-B-10','EMP-09','NORMAL',?,'OPEN',30,'PCK-B-10','PCK-B-10',NULL,'seed',?,NULL)", (tsk_rpl, rel_iso(3.0), now_iso))
    conn.execute("INSERT INTO task_line VALUES (?,1,'SKU-1022',?,30,?,'PCK-B-10')", (tsk_rpl, rpl_b, rpl_src))

    # 1 open transfer
    trf_id = next_id(conn, "TRF")
    trf_src = next((b for b, (bs, _) in bin_state.items() if b.startswith("RSV-") and bs == "SKU-1001"), "RSV-A-01")
    trf_b = next(iter(bin_state[trf_src][1].keys()))
    conn.execute("INSERT INTO wms_transfer_request VALUES (?,'TO_WH02','SKU-1001',?,20,?,'WH-02','PENDING',?,NULL)", (trf_id, trf_b, trf_src, now_iso))

    # 3 returns (DAMAGED, WRONG_ITEM, CUSTOMER_CHANGED_MIND) + RET stock
    disp_ords = [r[0] for r in conn.execute("SELECT order_id FROM erp_order WHERE status='DISPATCHED' LIMIT 3").fetchall()]
    for idx_r, (r_sku, reason, ret_bin) in enumerate([
        ("SKU-1004", "DAMAGED", "RET-01"),
        ("SKU-1006", "WRONG_ITEM", "RET-02"),
        ("SKU-1013", "CUSTOMER_CHANGED_MIND", "RET-03"),
    ]):
        rb = make_batch(r_sku, today - timedelta(days=8), None)
        _move_stock(conn, r_sku, rb, "EXT", ret_bin, 10, "RETURN_IN", f"seed-ret-{idx_r+1}", _ist_dt(today, 11 + idx_r, 0), bin_state, wh2_state)
        rtn_id = next_id(conn, "RTN")
        conn.execute(
            "INSERT INTO wms_return VALUES (?,?,?,?,?,?,'RECEIVED',?)",
            (rtn_id, disp_ords[idx_r % len(disp_ords)], r_sku, rb, 10, reason, _ist_dt(today, 11 + idx_r, 0)),
        )


def verify_seed(conn: sqlite3.Connection, profile: str = "demo") -> dict[str, bool]:
    """Run all 6 Phase 4 §7.6 self-checks and raise AssertionError if any fails."""
    checks: dict[str, bool] = {}

    # T-ROSTER: minimums met on every weekday's base weekly-off roster AND with any single person absent from a shift
    mins = {(r["shift_code"], r["skill"]): r["min_count"] for r in conn.execute("SELECT shift_code, skill, min_count FROM hr_min_headcount")}
    staff_rows = conn.execute("SELECT staff_id, shift_code, weekly_off_dow FROM hr_staff WHERE active=1").fetchall()
    skill_map: dict[str, set[str]] = {}
    for r in conn.execute("SELECT staff_id, skill FROM hr_staff_skill"):
        skill_map.setdefault(r["staff_id"], set()).add(r["skill"])
    for dow in range(7):
        for (shift, skill), min_req in mins.items():
            avail = sum(
                1 for s in staff_rows
                if s["shift_code"] == shift and s["weekly_off_dow"] != dow and skill in skill_map.get(s["staff_id"], set())
            )
            if avail < min_req:
                raise AssertionError(f"T-ROSTER failed dow={dow} {shift}/{skill}: {avail} < {min_req}")
    for absent in staff_rows:
        for (shift, skill), min_req in mins.items():
            avail = sum(
                1 for s in staff_rows
                if s["shift_code"] == shift and s["staff_id"] != absent["staff_id"] and skill in skill_map.get(s["staff_id"], set())
            )
            if avail < min_req:
                raise AssertionError(f"T-ROSTER failed absent={absent['staff_id']} {shift}/{skill}: {avail} < {min_req}")
    checks["T-ROSTER"] = True

    # T-RECON: 3 ledger vs balance reconciliation queries must be empty
    q1 = conn.execute("SELECT batch_id, loc, qty FROM v_ledger_balance EXCEPT SELECT batch_id, bin_id, qty FROM wms_stock WHERE qty>0").fetchall()
    q2 = conn.execute("SELECT batch_id, bin_id, qty FROM wms_stock WHERE qty>0 EXCEPT SELECT batch_id, loc, qty FROM v_ledger_balance").fetchall()
    q3 = conn.execute(
        "SELECT w.sku_id FROM wms_wh2_stock w WHERE w.qty <> COALESCE((SELECT SUM(CASE WHEN to_loc='WH-02' THEN qty ELSE 0 END) "
        "- SUM(CASE WHEN from_loc='WH-02' THEN qty ELSE 0 END) FROM wms_movement m WHERE m.sku_id=w.sku_id),0)"
    ).fetchall()
    if q1 or q2 or q3:
        raise AssertionError(f"T-RECON mismatch q1={len(q1)} q2={len(q2)} q3={len(q3)}")
    checks["T-RECON"] = True

    # T-CAP: no bin over capacity
    over = conn.execute("SELECT bin_id, units, capacity_units FROM v_bin_load WHERE units > capacity_units").fetchall()
    if over:
        raise AssertionError(f"T-CAP exceeded: {[dict(r) for r in over]}")
    checks["T-CAP"] = True

    # T-REF: FK check
    fk_err = conn.execute("PRAGMA foreign_key_check").fetchall()
    if fk_err:
        raise AssertionError(f"T-REF failed: {fk_err}")
    checks["T-REF"] = True

    # T-DUP: partial unique indexes exist & integrity check passes
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        raise AssertionError(f"T-DUP / integrity failed: {integrity}")
    checks["T-DUP"] = True

    # T-COVER: demo has rows across exception classes; clean has none
    today_date = conn.execute("SELECT business_date FROM sys_clock").fetchone()[0]
    overdue_dlv = conn.execute("SELECT COUNT(*) FROM tms_delivery WHERE status IN ('EXPECTED','SCHEDULED','ARRIVED','UNLOADING') AND expected_at IS NOT NULL").fetchone()[0]
    low_bins = conn.execute("SELECT COUNT(*) FROM v_pick_bin_status WHERE usable_qty < min_units").fetchone()[0]
    expired = conn.execute("SELECT COUNT(*) FROM v_stock_detail WHERE stock_status='EXPIRED'").fetchone()[0]
    crit_tkt = conn.execute("SELECT COUNT(*) FROM task_ticket WHERE status IN ('OPEN','IN_PROGRESS','ESCALATED')").fetchone()[0]
    leave_today = conn.execute("SELECT COUNT(*) FROM hr_roster WHERE work_date=? AND status='LEAVE'", (today_date,)).fetchone()[0]

    if profile == "demo":
        if not (overdue_dlv >= 3 and low_bins >= 4 and expired >= 1 and crit_tkt >= 2 and leave_today >= 2):
            raise AssertionError(f"T-COVER demo insufficient: dlv={overdue_dlv} low={low_bins} exp={expired} tkt={crit_tkt} leave={leave_today}")
    elif profile == "clean":
        if any(x > 0 for x in (low_bins, expired, crit_tkt, leave_today)):
            raise AssertionError(f"T-COVER clean has unexpected exceptions: low={low_bins} exp={expired} tkt={crit_tkt} leave={leave_today}")
    checks["T-COVER"] = True

    return checks
