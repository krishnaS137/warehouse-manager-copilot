"""Tests for shared domain rules and all 10 deterministic insights (INS-01..INS-10)."""
from datetime import datetime, timezone

from app.clock import Clock
from app.domain import eligible_stock_rows, resolve_staff_candidates
from app.insights import (
    ins_01_inbound_status,
    ins_02_daily_plan_comparison,
    ins_03_order_risk,
    ins_04_sku_and_pick_bin_stock,
    ins_05_zone_capacity,
    ins_06_stock_age_expiry,
    ins_07_count_discrepancies,
    ins_08_picking_performance,
    ins_09_staffing_workload,
    ins_10_operational_priorities,
    lookup_records,
)
from app.seed import seed_database


def test_all_ten_insights_run_on_demo_seed(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    r1 = ins_01_inbound_status(conn, clock)
    assert r1["metrics"]["overdue"] >= 2
    assert r1["missing"]  # NULL expected_at listed separately

    r2 = ins_02_daily_plan_comparison(conn, clock)
    recv = next(i for i in r2["items"] if i["kind"] == "RECEIVING")
    assert recv["plan"] == 500 and recv["actual"] == 430 and recv["variance"] == -70 and recv["variance_pct"] == -14.0

    r3 = ins_03_order_risk(conn, clock)
    reasons_all = {reason for it in r3["items"] for reason in it["risk_reasons"]}
    assert {"PAST_CUTOFF", "DUE_SOON_NOT_PACKED", "SHORT_STOCK", "NO_DISPATCH_SLOT", "NO_STAFFED_SHIFT_BEFORE_CUTOFF"} <= reasons_all
    assert r3["missing"]  # NULL cutoff listed

    r4 = ins_04_sku_and_pick_bin_stock(conn, clock)
    assert r4["metrics"]["low_pick_bins"] >= 4
    assert any(it["sku_id"] == "SKU-1019" and it["usable"] == 0 and it["quarantined"] > 0 for it in r4["items"])

    r5 = ins_05_zone_capacity(conn, clock)
    zones = {z["zone_code"]: z for z in r5["items"]}
    assert "PCK-A" in zones and "RSV-B" in zones and "PCK-B" not in zones
    assert any(h["zone_code"] == "QTN" and h["fill_pct"] >= 85.0 for h in r5["metrics"]["held_zones"])

    r6 = ins_06_stock_age_expiry(conn, clock)
    assert r6["metrics"]["expired_count"] >= 2
    assert any("NEAR_EXPIRY" in it["flags"] for it in r6["items"])
    assert any("AGEING" in it["flags"] for it in r6["items"])
    assert any("SLOW_MOVING" in it["flags"] for it in r6["items"])
    assert len(r6["missing"]) >= 2

    r7 = ins_07_count_discrepancies(conn, clock)
    assert any(it["needs_recount"] for it in r7["items"])
    assert any(it["open_adjustment_id"] is not None for it in r7["items"])

    r8 = ins_08_picking_performance(conn, clock)
    assert r8["metrics"]["team"]["units_per_hour"] is not None
    assert any("0 picking hours logged" in m for m in r8["missing"])

    r9 = ins_09_staffing_workload(conn, clock)
    assert any(it["status"] == "UNDERSTAFFED" and it["shift_code"] == "EVENING" and it["skill"] == "PICKING" for it in r9["items"])

    r10 = ins_10_operational_priorities(conn, clock)
    assert r10["items"][0]["rank_tier"] == 1
    assert r10["items"][0]["source_insight"] == "TICKET"


def test_clean_seed_gives_empty_exception_insights(conn, clock):
    seed_database(conn, clock, days=21, profile="clean", rng_seed=42)
    assert ins_01_inbound_status(conn, clock)["status"] == "empty"
    assert ins_03_order_risk(conn, clock)["status"] == "empty"
    assert ins_05_zone_capacity(conn, clock)["status"] == "empty"
    assert ins_07_count_discrepancies(conn, clock)["status"] == "empty"


def test_missing_plan_and_zero_plan_handling(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    conn.execute("DELETE FROM erp_daily_plan WHERE plan_date='2026-12-11' AND kind='RECEIVING'")
    conn.execute("UPDATE erp_daily_plan SET planned_units=0 WHERE plan_date='2026-12-11' AND kind='DISPATCH'")
    res = ins_02_daily_plan_comparison(conn, clock)
    recv = next(i for i in res["items"] if i["kind"] == "RECEIVING")
    disp = next(i for i in res["items"] if i["kind"] == "DISPATCH")
    assert recv["plan"] is None and recv["variance"] is None
    assert disp["plan"] == 0 and disp["variance_pct"] is None
    assert len(res["missing"]) == 2


def test_competing_order_protects_picked_commitments_first(conn, clock):
    conn.executescript("""
    INSERT INTO wms_zone VALUES ('PCK-A','WH-01','Pick A','PICK');
    INSERT INTO hr_staff VALUES ('EMP-01','Picker','MORNING',1,1);
    INSERT INTO wms_sku VALUES ('SKU-1','Rice','Dry',0,10,NULL);
    INSERT INTO wms_bin VALUES ('PCK-A-01','PCK-A',200,'SKU-1',20,1);
    INSERT INTO wms_batch VALUES ('LOT-1','SKU-1','2026-12-01',NULL);
    INSERT INTO wms_stock VALUES ('LOT-1','PCK-A-01',100);
    INSERT INTO erp_customer VALUES ('CUS-1','A'),('CUS-2','B');
    INSERT INTO erp_order VALUES ('SO-1','CUS-1','2026-12-12T06:00:00Z','2026-12-12T07:00:00Z','HIGH','OPEN',NULL);
    INSERT INTO erp_order VALUES ('SO-2','CUS-2','2026-12-12T06:00:00Z','2026-12-12T08:00:00Z','HIGH','PICKED',NULL);
    INSERT INTO erp_order_line VALUES ('SO-1',1,'SKU-1',60),('SO-2',1,'SKU-1',60);
    INSERT INTO task_task VALUES ('TSK-1','PICK','Pick SO-2','EMP-01','HIGH','2026-12-12T08:00:00Z','DONE',40,'SO-2','SO-2',NULL,'seed','2026-12-12T06:00:00Z','2026-12-12T07:00:00Z');
    INSERT INTO wms_pick_commitment VALUES ('PKC-1','SO-2',1,'SKU-1','LOT-1','PCK-A-01',40,'TSK-1','ACTIVE','2026-12-12T07:00:00Z',NULL);
    """)
    res = ins_03_order_risk(conn, clock, at_risk_only=False)
    by_id = {x["order_id"]: x for x in res["items"]}
    # SO-2's 40 committed units are protected first, leaving 60 for SO-1 -> SO-2 is 20 short
    assert by_id["SO-1"]["lines"][0]["shortfall"] == 0
    assert by_id["SO-2"]["lines"][0]["picked_committed"] == 40
    assert by_id["SO-2"]["lines"][0]["shortfall"] == 20


def test_staff_resolution_ravi_ambiguity_and_fefo_order(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    # At 15:00 IST (EVENING), only Ravi Chauhan is on EVENING shift; test ambiguous when two Ravis share a shift
    conn.execute("UPDATE hr_staff SET shift_code='EVENING' WHERE staff_id='EMP-01'")
    conn.execute("UPDATE hr_roster SET shift_code='EVENING', status='ON_SHIFT' WHERE staff_id='EMP-01' AND work_date='2026-12-12'")
    amb = resolve_staff_candidates(conn, clock, query="Ravi", required_skill="FORKLIFT")
    assert amb["status"] == "ambiguous"
    assert len(amb["candidates"]) == 2

    # FEFO sorts perishable earliest expiry first
    rows = eligible_stock_rows(conn, "SKU-1016")
    exps = [r["expiry_date"] for r in rows]
    assert exps == sorted(exps)
    assert lookup_records(conn, clock, "sku", "SKU-1001")["count"] == 1

    # Fuzzy / cross-key lookup for sku, batch, staff, contact while unknown IDs remain empty
    ghee_sku = lookup_records(conn, clock, "sku", "cow ghee")
    assert ghee_sku["status"] == "ok" and ghee_sku["records"][0]["sku_id"] == "SKU-1019"
    ghee_batches_by_sku = lookup_records(conn, clock, "batch", "SKU-1019")
    ghee_batches_by_name = lookup_records(conn, clock, "batch", "cow ghee")
    assert ghee_batches_by_sku["status"] == "ok" and ghee_batches_by_sku["count"] >= 1
    assert ghee_batches_by_name["status"] == "ok" and ghee_batches_by_name["records"][0]["sku_id"] == "SKU-1019"
    assert lookup_records(conn, clock, "staff", "Ravi")["count"] >= 1
    assert lookup_records(conn, clock, "sku", "NONEXISTENT_XYZ")["status"] == "empty"


def test_lookup_records_bin_zone_and_sku_filters(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    # Filtering by zone name or zone code finds all bins in that zone without 25-row truncation
    rsv_b = lookup_records(conn, clock, "bin", filters={"zone_code": "Reserve Zone B"})
    assert rsv_b["status"] == "ok" and rsv_b["count"] == 20
    assert all(r["zone_code"] == "RSV-B" for r in rsv_b["records"])

    # ref_id fallback for zone name/code also works
    rsv_b_ref = lookup_records(conn, clock, "bin", ref_id="RSV-B")
    assert rsv_b_ref["status"] == "ok" and rsv_b_ref["count"] == 20

    # Filtering by sku_id + zone_code finds Cough Syrup in RSV-B-06 and RSV-B-11
    syrup_bins = lookup_records(conn, clock, "bin", filters={"zone_code": "RSV-B", "sku_id": "Cough Syrup"})
    assert syrup_bins["status"] == "ok"
    found_ids = {r["bin_id"] for r in syrup_bins["records"]}
    assert {"RSV-B-06", "RSV-B-11"}.issubset(found_ids)

    # Empty bins in Reserve Zone A
    empty_a = lookup_records(conn, clock, "bin", filters={"zone_code": "RSV-A", "empty_only": True})
    assert empty_a["status"] == "ok"
    assert all(r["zone_code"] == "RSV-A" and r["units"] == 0 for r in empty_a["records"])


def test_zone_capacity_and_lookup_subtract_committed_stock(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    r5 = ins_05_zone_capacity(conn, clock, zone_code="RSV-B")
    rsv_b = next(it for it in r5["items"] if it["zone_code"] == "RSV-B")
    cough = next(c for c in rsv_b["top_relocation_candidates"] if c["sku_id"] == "SKU-1022")
    assert cough["zone_qty"] == 1000
    assert cough["free_usable_qty"] == 970
    assert cough["reserved_qty"] == 30
    by_bin: dict[str, int] = {}
    for b in cough["free_by_bin"]:
        by_bin[b["bin_id"]] = by_bin.get(b["bin_id"], 0) + b["free_qty"]
    assert by_bin == {"RSV-B-06": 470, "RSV-B-11": 500}

    rec = next(r for r in r5["recommendations"] if r["target"] == "RSV-B")
    assert "970 free usable" in rec["reason"]
    assert "Cough Syrup 100 ml (1000 units)" not in rec["reason"]

    r6 = ins_06_stock_age_expiry(conn, clock, zone_code="RSV-B")
    cough_lv = next(c for c in r6["metrics"]["lowest_velocity_in_scope"] if c["sku_id"] == "SKU-1022")
    assert cough_lv["qty"] == 1000
    assert cough_lv["free_usable_qty"] == 970

    lkp = lookup_records(conn, clock, "sku", filters={"zone_code": "RSV-B"})
    cough_lkp = next(r for r in lkp["records"] if r["sku_id"] == "SKU-1022")
    assert cough_lkp["zone_qty"] == 1000
    assert cough_lkp["free_usable_qty"] == 970


def test_lookup_records_task_status_and_sku_filter(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    active = lookup_records(conn, clock, "task", filters={"status": "OPEN,IN_PROGRESS,BLOCKED"})
    assert active["status"] == "ok" and active["count"] > 0
    assert all(r["status"] in ("OPEN", "IN_PROGRESS", "BLOCKED") for r in active["records"])
    assert any(r["status"] == "OPEN" for r in active["records"])
    assert any(r["owner_name"] for r in active["records"])

    syrup_tasks = lookup_records(conn, clock, "task", filters={"sku_id": "Cough Syrup 100 ml"})
    assert syrup_tasks["status"] == "ok" and syrup_tasks["count"] >= 1
    assert all(r["sku_name"] == "Cough Syrup 100 ml" for r in syrup_tasks["records"])

