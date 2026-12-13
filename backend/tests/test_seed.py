from datetime import datetime, timezone

import pytest

from app.clock import Clock
from app.db import connect, init_db
from app.insights import REGISTRY, run
from seed.generate import seed

TIMES = [(11, 30), (20, 30), (2, 0)]  # 17:00, 02:00 next day and 07:30 IST: seeding works at any hour


def build(profile, hh=11, mm=30, rng_seed=42):
    conn = connect(":memory:")
    init_db(conn)
    clock = Clock(datetime(2026, 12, 12, hh, mm, tzinfo=timezone.utc))
    problems = seed(conn, clock, profile, rng_seed=rng_seed)
    return conn, clock, problems


@pytest.mark.parametrize("profile", ["demo", "clean"])
@pytest.mark.parametrize("hh,mm", TIMES)
def test_self_checks_pass(profile, hh, mm):
    _, _, problems = build(profile, hh, mm)
    assert problems == {"recon": [], "capacity": [], "references": [], "roster": []}


def test_same_inputs_give_same_data():
    a, b = build("demo")[0], build("demo")[0]
    q = "SELECT COUNT(*), SUM(qty) FROM wms_pick_line"
    assert tuple(a.execute(q).fetchone()) == tuple(b.execute(q).fetchone())


def test_demo_gives_every_insight_something_to_show():  # T-COVER
    conn, clock, _ = build("demo")
    for code in REGISTRY:
        res = run(code, conn, clock)
        assert res["status"] in ("ok", "missing_data") and res["items"], f"{code} returned nothing on the demo profile"


def test_clean_profile_proves_empty_answers():  # UJ-13
    conn, clock, _ = build("clean")
    for code in ("INS-01", "INS-03", "INS-04", "INS-05", "INS-06", "INS-07", "INS-09", "INS-10"):
        res = run(code, conn, clock)
        assert res["status"] == "empty" and res["rule"], code
    assert run("INS-01", conn, clock)["metrics"]["OVERDUE"] == 0


def test_demo_pins_are_ordinary_rows_the_insights_find():
    conn, clock, _ = build("demo")
    ins = {c: run(c, conn, clock) for c in REGISTRY}
    assert ins["INS-01"]["metrics"]["OVERDUE"] == 2 and ins["INS-01"]["metrics"]["NO_EXPECTED_TIME"] == 1
    assert ins["INS-02"]["items"][0]["variance_pct"] == pytest.approx(-14.0, abs=0.6)
    assert {r["code"] for o in ins["INS-03"]["items"] for r in o["reasons"]} >= {"PAST_CUTOFF", "NEAR_CUTOFF_NOT_PACKED", "NO_DISPATCH_SLOT", "SHORT_STOCK"}
    assert ins["INS-05"]["metrics"]["held_zones"] and [z["zone_code"] for z in ins["INS-05"]["items"]] == ["PCK-A", "RSV-B"]
    assert ins["INS-06"]["metrics"]["EXPIRED"] == 3 and ins["INS-06"]["metrics"]["NEAR_EXPIRY"] == 4
    assert len(ins["INS-07"]["items"]) == 2 and sum(i["recount_first"] for i in ins["INS-07"]["items"]) == 1
    low = [i for i in ins["INS-08"]["items"] if "LOW_RATE" in i["flags"]]
    assert [i["name"] for i in low] == ["Aditi Sharma"] and any("Farhan" in m for m in ins["INS-08"]["missing"])
    assert [s["shift"] for s in ins["INS-09"]["items"]] == ["EVENING"]
    assert ins["INS-10"]["items"][0]["category"] == "Safety ticket"