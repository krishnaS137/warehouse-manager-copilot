"""Tests for chronological seed profiles, self-checks, and worldsim CLI."""
from datetime import datetime, timezone

import pytest

from app.cli import main as cli_main
from app.clock import Clock
from app.db import apply_clock, connect, init_db
from app.seed import seed_database, verify_seed


@pytest.mark.parametrize("profile", ["demo", "clean", "test"])
def test_seed_profiles_pass_all_self_checks(profile, clock):
    c = connect(":memory:")
    init_db(c)
    try:
        summary = seed_database(c, clock, days=21, profile=profile, rng_seed=42)
        assert summary["skus"] == 24
        assert summary["staff"] == 10
        checks = verify_seed(c, profile=profile)
        assert all(checks.values())
    finally:
        c.close()


def test_seed_is_reproducible_and_date_relative():
    c1 = connect(":memory:")
    c1_dup = connect(":memory:")
    c2 = connect(":memory:")
    init_db(c1)
    init_db(c1_dup)
    init_db(c2)
    try:
        clk1 = Clock(datetime(2026, 12, 12, 9, 30, tzinfo=timezone.utc))
        clk2 = Clock(datetime(2027, 1, 15, 9, 30, tzinfo=timezone.utc))
        s1 = seed_database(c1, clk1, days=21, profile="demo", rng_seed=42)
        s1_dup = seed_database(c1_dup, clk1, days=21, profile="demo", rng_seed=42)
        assert s1 == s1_dup
        seed_database(c2, clk2, days=21, profile="demo", rng_seed=42)
        assert c1.execute("SELECT business_date FROM sys_clock").fetchone()[0] == "2026-12-12"
        assert c2.execute("SELECT business_date FROM sys_clock").fetchone()[0] == "2027-01-15"
        assert c2.execute("SELECT COUNT(*) FROM erp_daily_plan WHERE plan_date='2027-01-14'").fetchone()[0] == 2
        assert verify_seed(c2, profile="demo")["T-RECON"]
    finally:
        c1.close()
        c1_dup.close()
        c2.close()


def test_demo_seed_pins_cover_all_insights(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    # Yesterday receiving vs plan ~14% below
    plan = conn.execute("SELECT planned_units FROM erp_daily_plan WHERE plan_date='2026-12-11' AND kind='RECEIVING'").fetchone()[0]
    rec = conn.execute("SELECT COALESCE(SUM(l.received_qty),0) FROM tms_delivery d JOIN tms_delivery_line l ON l.delivery_id=d.delivery_id WHERE d.received_at LIKE '2026-12-11%'").fetchone()[0]
    assert plan == 500 and rec == 430

    # Zone fills: PCK-A >= 85%, PCK-B < 85%, RSV-B >= 85%, QTN >= 85%
    fills = {r["zone_code"]: r["fill_pct"] for r in conn.execute("SELECT zone_code, fill_pct FROM v_zone_fill")}
    assert fills["PCK-A"] >= 85.0
    assert fills["PCK-B"] < 85.0
    assert fills["RSV-B"] >= 85.0
    assert fills["QTN"] >= 85.0

    # Active pick commitments protect picked stock without violating bin stock
    commits = conn.execute("SELECT COUNT(*) FROM wms_pick_commitment WHERE status='ACTIVE'").fetchone()[0]
    assert commits >= 3


def test_cli_seed_and_worldsim(tmp_path, monkeypatch):
    db_file = tmp_path / "cli_demo.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    cli_main(["seed", "--date", "2026-12-12", "--profile", "demo"])
    cli_main(["worldsim", "new-order", "--date", "2026-12-12", "--sku", "SKU-1001", "--qty", "5", "--priority", "URGENT"])
    cli_main(["worldsim", "set-leave", "--date", "2026-12-12", "--staff", "EMP-01", "--work-date", "2026-12-12"])
    cli_main(["worldsim", "receive-return", "--date", "2026-12-12", "--sku", "SKU-1001", "--qty", "3"])

    c = connect(db_file)
    try:
        apply_clock(c, Clock(datetime(2026, 12, 12, 9, 30, tzinfo=timezone.utc)))
        assert verify_seed(c, profile="demo")["T-RECON"]
        assert c.execute("SELECT status FROM hr_roster WHERE staff_id='EMP-01' AND work_date='2026-12-12'").fetchone()[0] == "LEAVE"
    finally:
        c.close()
