"""Seed self-checks (handoff 7.6). Each returns a list of problems; empty = pass."""
from seed import master_data as md

RECON = [
    "SELECT batch_id, loc, qty FROM v_ledger_balance EXCEPT SELECT batch_id, bin_id, qty FROM wms_stock WHERE qty>0",
    "SELECT batch_id, bin_id, qty FROM wms_stock WHERE qty>0 EXCEPT SELECT batch_id, loc, qty FROM v_ledger_balance",
    """SELECT w.sku_id FROM wms_wh2_stock w WHERE w.qty <> COALESCE((SELECT SUM(CASE WHEN to_loc='WH-02' THEN qty ELSE 0 END)
       - SUM(CASE WHEN from_loc='WH-02' THEN qty ELSE 0 END) FROM wms_movement m WHERE m.sku_id=w.sku_id),0)""",
]


def recon(conn):
    """T-RECON / NFR-13: balances equal the ledger, per batch+bin and for WH-02."""
    return [tuple(r) for q in RECON for r in conn.execute(q)]


def capacity(conn):
    return [tuple(r) for r in conn.execute("SELECT bin_id, units, capacity_units FROM v_bin_load WHERE units > capacity_units")]


def references(conn):
    return [tuple(r) for r in conn.execute("PRAGMA foreign_key_check")]


def roster_minimums():
    """T-ROSTER: shift minimums hold (a) on every weekday with only the weekly offs away, and
    (b) with any one person of the full crew absent. Weekly off plus another absence can understaff (by design)."""
    mins = {"RECEIVING": 1, "FORKLIFT": 1, "PICKING": 2, "PACKING": 1, "SUPERVISION": 1}
    has = lambda crew, skill: sum(1 for s in crew if skill in [k.rstrip("*") for k in s[3].split(",")])
    problems = []
    for shift in ("MORNING", "EVENING"):
        full = [s for s in md.STAFF if s[2] == shift]
        for weekday in range(7):
            crew = [s for s in full if s[4] != weekday]
            problems += [("weekly off", weekday, shift, k, has(crew, k)) for k, n in mins.items() if has(crew, k) < n]
        for absent in full:
            crew = [s for s in full if s is not absent]
            problems += [("one absent", absent[0], shift, k, has(crew, k)) for k, n in mins.items() if has(crew, k) < n]
    return problems


def run_all(conn):
    return {"recon": recon(conn), "capacity": capacity(conn), "references": references(conn), "roster": roster_minimums()}