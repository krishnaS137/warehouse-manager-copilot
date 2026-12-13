"""Worked examples from the Phase 4 handoff (7.5) on tiny hand-made data, so expected values are exact."""
from datetime import datetime, timedelta, timezone

import pytest

from app.clock import Clock, to_iso
from app.db import apply_clock
from app.insights import run

NOW = datetime(2026, 12, 12, 9, 30, tzinfo=timezone.utc)  # 15:00 IST on 2026-12-12


def base(conn):
    conn.executescript("""
    INSERT INTO erp_customer VALUES ('CUS-1','Test Mart');
    INSERT INTO wms_zone VALUES ('PCK-A','WH-01','Pick A','PICK'),('RSV-A','WH-01','Reserve A','RESERVE'),('RSV-B','WH-01','Reserve B','RESERVE');
    INSERT INTO wms_sku(sku_id,name,category,is_perishable,min_level) VALUES ('SKU-1','Rice','Dry',0,10),('SKU-2','Milk','Dairy',1,NULL);
    INSERT INTO wms_bin(bin_id,zone_code,capacity_units,home_sku_id,min_units) VALUES ('PCK-A-01','PCK-A',100,'SKU-1',20),('PCK-A-02','PCK-A',100,'SKU-2',20);
    INSERT INTO wms_bin(bin_id,zone_code,capacity_units) VALUES ('RSV-A-01','RSV-A',1000),('RSV-B-01','RSV-B',1000);
    """)


def batch(conn, batch_id, sku, expiry=None, received="2026-12-01"):
    conn.execute("INSERT INTO wms_batch VALUES (?,?,?,?)", (batch_id, sku, received, expiry))


def order(conn, oid, qty, *, sku="SKU-1", status="OPEN", cutoff=None, priority="NORMAL"):
    conn.execute("INSERT INTO erp_order(order_id,customer_id,created_at,cutoff_at,priority,status) VALUES (?,?,?,?,?,?)",
                 (oid, "CUS-1", "2026-12-12T01:00:00Z", cutoff, priority, status))
    conn.execute("INSERT INTO erp_order_line VALUES (?,1,?,?)", (oid, sku, qty))


def test_ins04_low_stock_worked_examples(conn, clock):
    base(conn)
    batch(conn, "LOT-OK", "SKU-1")
    batch(conn, "LOT-OLD", "SKU-1", expiry="2026-12-01")  # 4 expired units in a sellable bin
    conn.execute("INSERT INTO wms_stock VALUES ('LOT-OK','PCK-A-01',26),('LOT-OLD','PCK-A-01',4)")
    order(conn, "SO-1", 20)
    r = run("INS-04", conn, clock, focus="skus", sku_id="SKU-1")["items"][0]
    assert (r["on_hand"], r["usable"], r["expired"], r["reserved"], r["available"], r["shortfall"], r["status"]) == (30, 26, 4, 20, 6, 4, "BELOW_MINIMUM")
    order(conn, "SO-2", 30)  # now 50 reserved against 26 usable
    assert run("INS-04", conn, clock, focus="skus", sku_id="SKU-1")["items"][0]["status"] == "OUT_OF_STOCK"


def test_ins04_pick_bin_suggestion_and_open_replenishment(conn, clock):
    base(conn)
    batch(conn, "LOT-1", "SKU-1")
    conn.execute("INSERT INTO wms_stock VALUES ('LOT-1','PCK-A-01',10),('LOT-1','RSV-A-01',200)")
    res = run("INS-04", conn, clock, focus="pick_bins", sku_id="SKU-1")
    item = res["items"][0]
    assert (item["bin_id"], item["suggested_replenish_qty"], item["needs_replenishment"]) == ("PCK-A-01", 90, True)
    assert res["suggestions"][0]["ref"] == "ACT-16"
    conn.executescript("""
    INSERT INTO hr_staff VALUES ('EMP-1','Ravi','MORNING',NULL,1);
    INSERT INTO task_task VALUES ('TSK-1','REPLENISH','r','EMP-1','NORMAL','2026-12-12T12:00:00Z','OPEN',90,NULL,'PCK-A-01',NULL,'t','2026-12-12T01:00:00Z',NULL);
    INSERT INTO task_line VALUES ('TSK-1',1,'SKU-1','LOT-1',90,'RSV-A-01','PCK-A-01');""")
    again = run("INS-04", conn, clock, focus="pick_bins", sku_id="SKU-1")
    assert again["items"][0]["needs_replenishment"] is False and again["suggestions"] == []  # never double-propose


def test_ins05_threshold_87_flagged_84_not(conn, clock):
    base(conn)
    batch(conn, "LOT-1", "SKU-1")
    conn.execute("INSERT INTO wms_stock VALUES ('LOT-1','RSV-A-01',870),('LOT-1','RSV-B-01',840)")
    res = run("INS-05", conn, clock)
    assert [(z["zone_code"], z["fill_pct"]) for z in res["items"]] == [("RSV-A", 87.0)]
    assert {z["zone_code"]: z["fill_pct"] for z in res["metrics"]["all_zones"]}["RSV-B"] == 84.0


def test_ins06_expiry_is_valid_through_the_expiry_date(conn, clock):
    base(conn)
    batch(conn, "LOT-TODAY", "SKU-2", expiry="2026-12-12")
    batch(conn, "LOT-YDAY", "SKU-2", expiry="2026-12-11")
    conn.execute("INSERT INTO wms_stock VALUES ('LOT-TODAY','PCK-A-02',5),('LOT-YDAY','PCK-A-02',6)")
    flags = {i["batch_id"]: i["flags"][0] for i in run("INS-06", conn, clock)["items"]}
    assert flags["LOT-YDAY"] == "EXPIRED" and flags["LOT-TODAY"] == "NEAR_EXPIRY"


def test_ins07_latest_count_wins_planned_excluded_recount_threshold(conn, clock):
    base(conn)
    conn.executescript("""
    INSERT INTO wms_count VALUES ('CNT-1','PCK-A-01','SKU-1',100,90,'COMPLETED',NULL,NULL,'2026-12-10T01:00:00Z','2026-12-10T02:00:00Z');
    INSERT INTO wms_count VALUES ('CNT-2','PCK-A-02','SKU-2',100,95,'COMPLETED',NULL,NULL,'2026-12-10T01:00:00Z','2026-12-10T02:00:00Z');
    INSERT INTO wms_count VALUES ('CNT-3','PCK-A-02','SKU-2',100,100,'COMPLETED',NULL,NULL,'2026-12-11T01:00:00Z','2026-12-11T02:00:00Z');
    INSERT INTO wms_count VALUES ('CNT-4','RSV-A-01','SKU-1',50,NULL,'PLANNED',NULL,NULL,'2026-12-11T01:00:00Z',NULL);""")
    res = run("INS-07", conn, clock)
    assert [(i["cnt_id"], i["difference"], i["difference_pct"], i["recount_first"]) for i in res["items"]] == [("CNT-1", -10, -10.0, True)]
    assert res["metrics"]["planned_counts_excluded"] == 1 and res["suggestions"][0]["ref"] == "ACT-17"


def test_ins03_shares_stock_by_priority_and_never_double_counts(conn, clock):
    base(conn)
    batch(conn, "LOT-1", "SKU-1")
    conn.execute("INSERT INTO wms_stock VALUES ('LOT-1','PCK-A-01',100)")
    far = to_iso(NOW + timedelta(days=2))
    order(conn, "SO-A", 60, cutoff=far)
    order(conn, "SO-B", 60, cutoff=to_iso(NOW + timedelta(days=3)))
    order(conn, "SO-C", 10, cutoff=None, priority="LOW")
    res = run("INS-03", conn, clock)
    by = {i["order_id"]: i for i in res["items"]}
    assert "SO-A" not in by  # usable 100: A gets 60, B gets 40, C gets nothing
    assert by["SO-B"]["short_lines"][0]["short_by"] == 20 and by["SO-C"]["short_lines"][0]["short_by"] == 10
    assert any("SO-C has no dispatch cutoff" in m for m in res["missing"])


def test_ins03_timing_reasons_and_no_staff_left(conn, clock):
    base(conn)
    batch(conn, "LOT-1", "SKU-1")
    conn.execute("INSERT INTO wms_stock VALUES ('LOT-1','PCK-A-01',100)")
    order(conn, "SO-NEAR", 5, cutoff=to_iso(NOW + timedelta(hours=2)), status="PICKING")
    order(conn, "SO-LATE", 5, cutoff=to_iso(NOW - timedelta(hours=1)), status="PACKED")
    codes = {i["order_id"]: {r["code"] for r in i["reasons"]} for i in run("INS-03", conn, clock)["items"]}
    assert codes["SO-NEAR"] == {"NEAR_CUTOFF_NOT_PACKED", "NO_DISPATCH_SLOT", "NO_STAFF_LEFT"}
    assert codes["SO-LATE"] == {"PAST_CUTOFF"}


def test_ins02_variance_and_missing_plan(conn, clock):
    conn.executescript("""
    INSERT INTO tms_contact(contact_id,kind,name) VALUES ('SUP-1','SUPPLIER','S');
    INSERT INTO erp_purchase_order VALUES ('PO-1','SUP-1','2026-12-09');
    INSERT INTO wms_sku(sku_id,name,category,is_perishable) VALUES ('SKU-1','Rice','Dry',0);
    INSERT INTO tms_delivery VALUES ('DLV-1','PO-1','SUP-1','2026-12-11T05:00:00Z','RECEIVED','2026-12-11T05:00:00Z','2026-12-11T06:00:00Z');
    INSERT INTO tms_delivery_line VALUES ('DLV-1',1,'SKU-1',100,NULL,86,NULL);
    INSERT INTO erp_daily_plan VALUES ('2026-12-11','RECEIVING',100);""")
    res = run("INS-02", conn, clock)
    recv, disp = res["items"]
    assert (recv["actual_units"], recv["variance_units"], recv["variance_pct"]) == (86, -14, -14.0)
    assert disp["plan_units"] is None and disp["variance_pct"] is None and res["status"] == "missing_data"
    assert "No dispatch plan" in res["missing"][0]


def test_ins01_overdue_means_past_expected_and_not_arrived(conn, clock):
    conn.executescript("""
    INSERT INTO tms_contact(contact_id,kind,name,email) VALUES ('SUP-1','SUPPLIER','Konkan Dairy','a@b.example');
    INSERT INTO erp_purchase_order VALUES ('PO-1','SUP-1','2026-12-09');""")
    conn.execute("INSERT INTO tms_delivery VALUES ('DLV-1','PO-1','SUP-1',?,'SCHEDULED',NULL,NULL)", (to_iso(NOW - timedelta(hours=2)),))
    res = run("INS-01", conn, clock)
    item = res["items"][0]
    assert (item["class"], item["minutes_late"]) == ("OVERDUE", 120) and res["suggestions"][0]["ref"] == "ACT-11"


def staff_and_picks(conn, who, units, lines, errors):
    conn.execute("INSERT OR IGNORE INTO hr_staff VALUES (?,?,'MORNING',NULL,1)", (who, f"Picker {who}"))
    conn.execute("INSERT INTO erp_order(order_id,customer_id,created_at,status) VALUES (?,?,?,?)", (f"SO-{who}", "CUS-1", "2026-12-12T01:00:00Z", "DISPATCHED"))
    for n in range(lines):
        conn.execute("INSERT INTO wms_pick_line(order_id,line_no,sku_id,staff_id,qty,picked_at,is_error) VALUES (?,?,?,?,?,?,?)",
                     (f"SO-{who}", n + 1, "SKU-1", who, units // lines, "2026-12-12T04:00:00Z", 1 if n < errors else 0))


def test_ins08_rates_team_rate_accuracy_and_zero_hours(conn, clock):
    base(conn)
    staff_and_picks(conn, "E1", 120, 10, 0)
    staff_and_picks(conn, "E2", 150, 50, 3)
    staff_and_picks(conn, "E3", 40, 4, 0)
    conn.executescript("""INSERT INTO hr_labour_log VALUES ('E1','2026-12-12','PICK',2),('E2','2026-12-12','PICK',3);""")
    res = run("INS-08", conn, clock, days=1)
    by = {i["staff_id"]: i for i in res["items"]}
    assert (by["E1"]["units_per_hour"], by["E2"]["units_per_hour"]) == (60.0, 50.0)
    assert res["metrics"]["team"]["units_per_hour"] == 54.0
    assert by["E2"]["accuracy_pct"] == 94.0 and "LOW_ACCURACY" in by["E2"]["flags"]
    assert by["E3"]["units_per_hour"] is None and "cannot be calculated" in res["missing"][0]


def test_ins09_utilisation_thresholds_and_understaffing():
    from tests_support import clean_conn
    conn, clock = clean_conn()

    def load_morning(hours):
        conn.execute("UPDATE task_task SET status='CANCELLED'")
        conn.execute("INSERT INTO task_task VALUES (?,?,?,?,?,?,?,?,?,?,NULL,'t',?,NULL)",
                     (f"TSK-X{int(hours)}", "PICK", "x", "EMP-01", "NORMAL", to_iso(NOW + timedelta(hours=1)), "OPEN", hours * 60, None,
                      f"K{hours}", to_iso(NOW)))
        return {s["shift"]: s for s in run("INS-09", conn, clock)["metrics"]["shifts"]}["MORNING"]

    assert load_morning(20)["status"] == "OK"            # 20 of 35 h = 57.1%
    assert load_morning(30)["status"] == "WARNING"       # 85.7%
    over = load_morning(40)                              # 114.3%
    assert (over["status"], over["utilisation_pct"]) == ("OVERLOADED", 114.3)
    conn.execute("UPDATE hr_roster SET status='LEAVE' WHERE staff_id IN ('EMP-07','EMP-09') AND work_date=?", (clock.business_date(),))
    evening = {s["shift"]: s for s in run("INS-09", conn, clock)["metrics"]["shifts"]}["EVENING"]
    assert evening["status"] == "UNDERSTAFFED" and evening["skill_shortfalls"][0]["skill"] == "PICKING"