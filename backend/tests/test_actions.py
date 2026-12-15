"""ACT-11 to ACT-28 (creation approvals), through the same engine as ACT-16. No model involved.
Each action: the happy path writes exactly what the spec says, and the main refusals write nothing."""
import pytest

from app import engine
from app.actions import Conflict, Invalid, NeedsInput
from app.db import apply_clock, next_id
from tests_support import demo_conn

CONV, CORR = "CNV-1", "COR-test"
TOMORROW = "2026-12-13"


@pytest.fixture
def env():
    conn, clock = demo_conn()
    conn.execute("INSERT INTO sys_conversation VALUES (?,?)", (CONV, clock.now_iso()))
    apply_clock(conn, clock)
    return conn, clock


def go(env, code, **inputs):
    """Prepare, approve with the card's own hash, return the engine outcome."""
    conn, clock = env
    card = engine.create_preview(conn, clock, CONV, CORR, code, inputs)
    out = engine.approve(conn, clock, card["preview_id"], card["content_hash"], CORR)
    assert out["outcome"] == "committed", out
    return card, out


def refused(env, code, exc=Invalid, **inputs):
    conn, clock = env
    with pytest.raises(exc) as e:
        engine.create_preview(conn, clock, CONV, CORR, code, inputs)
    return e.value


def q(env, sql, *p):
    return [tuple(r) for r in env[0].execute(sql, p)]


def ledger_ok(env):
    assert q(env, """SELECT b.batch_id, b.loc FROM v_ledger_balance b LEFT JOIN wms_stock s ON s.batch_id=b.batch_id AND s.bin_id=b.loc
                     WHERE COALESCE(s.qty,0)<>b.qty""") == []
    assert q(env, """SELECT s.batch_id FROM wms_stock s LEFT JOIN v_ledger_balance b ON b.batch_id=s.batch_id AND b.loc=s.bin_id
                     WHERE s.qty>0 AND b.qty IS NULL""") == []


def stock_total(env):
    return env[0].execute("SELECT SUM(qty) FROM wms_stock").fetchone()[0]


# ---------------------------------------------------------------- inbound
def test_act11_books_a_dock_and_reschedule_leaves_one_booked(env):
    _, out = go(env, "ACT-11", delivery_id="DLV-000123", dock_id="DOCK-2", start=f"{TOMORROW} 10:00")
    assert q(env, "SELECT status FROM tms_delivery WHERE delivery_id='DLV-000123'") == [("SCHEDULED",)]
    first = out["ref"]
    clash = refused(env, "ACT-11", Conflict, delivery_id="DLV-000124", dock_id="DOCK-2", start=f"{TOMORROW} 10:30")
    assert first in clash.message and clash.data["existing_ref"] == first
    go(env, "ACT-11", delivery_id="DLV-000123", dock_id="DOCK-1", start=f"{TOMORROW} 12:00")
    assert q(env, "SELECT status FROM tms_appointment WHERE apt_id=?", first) == [("RESCHEDULED",)]
    assert q(env, "SELECT COUNT(*) FROM tms_appointment WHERE delivery_id='DLV-000123' AND status='BOOKED'") == [(1,)]


def test_act11_refuses_past_after_hours_received_and_bad_dock(env):
    assert "past" in refused(env, "ACT-11", delivery_id="DLV-000123", dock_id="DOCK-1", start="2026-12-12 10:00").message
    assert "operating hours" in refused(env, "ACT-11", delivery_id="DLV-000123", dock_id="DOCK-1", start=f"{TOMORROW} 21:30", duration_min=60).message
    assert "received" in refused(env, "ACT-11", delivery_id="DLV-000001", dock_id="DOCK-1", start=f"{TOMORROW} 10:00").message
    assert "inbound dock" in refused(env, "ACT-11", delivery_id="DLV-000123", dock_id="DOCK-3", start=f"{TOMORROW} 10:00").message
    miss = refused(env, "ACT-11", NeedsInput)
    assert set(miss.data["missing"]) == {"delivery_id", "dock_id", "start"}          # UJ-07: one question for everything missing
    assert q(env, "SELECT COUNT(*) FROM sys_preview") == [(0,)]


def test_act12_unloading_task_blocks_duplicates_and_wrong_skill(env):
    _, out = go(env, "ACT-12", delivery_id="DLV-000133", owner_id="EMP-10")
    assert q(env, "SELECT task_type, status, owner_id FROM task_task WHERE task_id=?", out["ref"]) == [("UNLOADING_RECEIPT", "OPEN", "EMP-10")]
    assert q(env, "SELECT COUNT(*) FROM task_outbox WHERE linked_ref=?", out["ref"]) == [(1,)]
    assert out["ref"] in refused(env, "ACT-12", Conflict, delivery_id="DLV-000133", owner_id="EMP-10").message
    err = refused(env, "ACT-12", delivery_id="DLV-000129", owner_id="EMP-01")          # EMP-01 has no RECEIVING
    assert "RECEIVING" in err.message and err.data["eligible"]
    assert "already received" in refused(env, "ACT-12", delivery_id="DLV-000001", owner_id="EMP-10").message


def test_act13_discrepancy_amounts_are_worked_out_by_code(env):
    card, out = go(env, "ACT-13", delivery_id="DLV-000005", sku_id="SKU-1017", disc_type="MISSING")
    assert q(env, "SELECT disc_type, qty, status FROM wms_discrepancy WHERE dsc_id=?", out["ref"]) == [("MISSING", 44, "OPEN")]   # expected 220, received 176
    assert out["ref"] in refused(env, "ACT-13", Conflict, delivery_id="DLV-000005", sku_id="SKU-1017", disc_type="MISSING").message
    assert "difference" in refused(env, "ACT-13", delivery_id="DLV-000036", sku_id="SKU-1001", disc_type="MISSING", quantity=99).message
    assert "Nothing is excess" in refused(env, "ACT-13", delivery_id="DLV-000036", sku_id="SKU-1001", disc_type="EXCESS").message
    assert "no receipt" in refused(env, "ACT-13", delivery_id="DLV-000129", sku_id="SKU-1023", disc_type="MISSING").message
    assert refused(env, "ACT-13", NeedsInput, delivery_id="DLV-000036", sku_id="SKU-1001", disc_type="DAMAGED").data["missing"]["quantity"]
    go(env, "ACT-13", delivery_id="DLV-000036", sku_id="SKU-1002", disc_type="DAMAGED", quantity=3, notes="crushed boxes")


def test_act14_inspection_needs_qc_and_blocks_duplicates(env):
    _, out = go(env, "ACT-14", batch_id="LOT-261209-03", owner_id="EMP-04", reason="supplier complaint")
    assert q(env, "SELECT task_type, work_units FROM task_task WHERE task_id=?", out["ref"]) == [("QUALITY_INSPECTION", 1.0)]
    assert out["ref"] in refused(env, "ACT-14", Conflict, batch_id="LOT-261209-03", owner_id="EMP-04", reason="again").message
    assert "QC" in refused(env, "ACT-14", batch_id="LOT-261209-04", owner_id="EMP-01", reason="x").message
    assert "not a received batch" in refused(env, "ACT-14", batch_id="LOT-NOPE", owner_id="EMP-04", reason="x").message


# ---------------------------------------------------------------- stock control
def stage(env, sku="SKU-1008", qty=50, bin_id="STG-01", batch="LOT-261212-01"):
    conn, clock = env
    conn.execute("INSERT OR IGNORE INTO wms_batch VALUES (?,?,?,NULL)", (batch, sku, clock.business_date()))
    conn.execute("INSERT INTO wms_stock VALUES (?,?,?)", (batch, bin_id, qty))
    conn.execute("INSERT INTO wms_movement VALUES (?,'RECEIPT',?,?,'EXT',?,?,'seed-test','COR-t',?)", (next_id(conn, "MOV"), sku, batch, bin_id, qty, clock.now_iso()))


def test_act15_putaway_proposes_home_bin_and_refuses_bad_destinations(env):
    stage(env)
    card, out = go(env, "ACT-15", sku_id="SKU-1008", owner_id="EMP-01")
    assert dict(card["lines"])["To"].startswith("PCK-A-08") and "home picking bin" in dict(card["lines"])["To"]
    assert q(env, "SELECT task_type, work_units FROM task_task WHERE task_id=?", out["ref"]) == [("PUTAWAY", 50.0)]
    assert q(env, "SELECT from_loc, to_loc, qty FROM task_line WHERE task_id=?", out["ref"]) == [("STG-01", "PCK-A-08", 50)]
    assert "staging" in refused(env, "ACT-15", sku_id="SKU-1008", owner_id="EMP-01").message          # all 50 already assigned
    stage(env, sku="SKU-1001", qty=40, bin_id="STG-02", batch="LOT-261212-02")
    assert "quarantine" in refused(env, "ACT-15", sku_id="SKU-1001", owner_id="EMP-01", destination_bin_id="QTN-04").message
    assert "picking bin for SKU-1002" in refused(env, "ACT-15", sku_id="SKU-1001", owner_id="EMP-01", destination_bin_id="PCK-A-02").message
    big = refused(env, "ACT-15", sku_id="SKU-1001", owner_id="EMP-01", destination_bin_id="PCK-A-01", quantity=40)
    assert "room" in big.message or "picking bin for" in big.message


def test_act17_zone_count_is_one_task_listing_its_bins(env):
    card, out = go(env, "ACT-17", scope_kind="ZONE", scope_id="PCK-B", owner_id="EMP-02")
    bins = q(env, "SELECT bin_id FROM wms_count WHERE task_id=?", out["ref"])
    assert len(bins) >= 2 and q(env, "SELECT COUNT(*) FROM task_task WHERE task_id=?", out["ref"]) == [(1,)]
    assert "already open" in refused(env, "ACT-17", Conflict, scope_kind="BIN", scope_id=bins[0][0], owner_id="EMP-02").message
    assert "WH-02" in refused(env, "ACT-17", scope_kind="ZONE", scope_id="WH-02", owner_id="EMP-02").message
    assert "COUNTING" in refused(env, "ACT-17", scope_kind="BIN", scope_id="PCK-A-01", owner_id="EMP-01").message


def test_act18_adjustment_change_is_calculated_and_duplicates_blocked(env):
    card, out = go(env, "ACT-18", sku_id="SKU-1002", bin_id="PCK-A-02", reason="count variance")
    assert q(env, "SELECT qty_change, status FROM wms_adjustment_request WHERE adj_id=?", out["ref"]) == [(-23, "PENDING")]   # counted 203, expected 226
    assert "Proposed change" in dict(card["lines"]) and dict(card["lines"])["Proposed change"].startswith("-23")
    assert out["ref"] in refused(env, "ACT-18", Conflict, sku_id="SKU-1002", bin_id="PCK-A-02", reason="again").message
    assert "matched" in refused(env, "ACT-18", sku_id="SKU-1001", bin_id="PCK-A-01", reason="x").message
    assert "no verified discrepancy" in refused(env, "ACT-18", sku_id="SKU-1010", bin_id="PCK-A-10", reason="x").message


def test_act19_disposal_rules(env):
    conn, clock = env
    conn.execute("UPDATE wms_batch SET expiry_date='2026-12-01' WHERE batch_id=(SELECT batch_id FROM v_stock_detail WHERE zone_type='RESERVE' AND sku_id='SKU-1016' LIMIT 1)")
    row = conn.execute("SELECT bin_id, batch_id, qty FROM v_stock_detail WHERE zone_type='RESERVE' AND sku_id='SKU-1016' AND expiry_date='2026-12-01'").fetchone()
    card, out = go(env, "ACT-19", request_type="DISPOSAL", bin_id=row[0], batch_id=row[1], quantity=10, reason="EXPIRED")
    assert q(env, "SELECT status, qty, target_bin_id FROM wms_disposal_request WHERE qdr_id=?", out["ref"])[0][:2] == ("PENDING", 10)
    assert q(env, "SELECT zone_code FROM wms_bin WHERE bin_id=(SELECT target_bin_id FROM wms_disposal_request)") == [("DMG",)]
    assert out["ref"] in refused(env, "ACT-19", Conflict, request_type="DISPOSAL", bin_id=row[0], batch_id=row[1], quantity=5, reason="EXPIRED").message
    other = conn.execute("SELECT bin_id, batch_id FROM v_stock_detail WHERE zone_type='RESERVE' AND expiry_date>'2027-01-01' LIMIT 1").fetchone()
    assert "not expired" in refused(env, "ACT-19", request_type="DISPOSAL", bin_id=other[0], batch_id=other[1], quantity=1, reason="EXPIRED").message
    assert refused(env, "ACT-19", NeedsInput, request_type="QUARANTINE", bin_id=other[0], batch_id=other[1], quantity=1, reason="DAMAGED").data["missing"]["note"]
    assert "room" in refused(env, "ACT-19", request_type="QUARANTINE", bin_id=other[0], batch_id=other[1], quantity=100, reason="QUALITY_FAIL").message
    assert "already in" in refused(env, "ACT-19", request_type="DISPOSAL", bin_id="QTN-01", batch_id="LOT-261209-03", reason="OTHER").message


def test_act20_three_transfer_types_and_refusals(env):
    conn, clock = env
    src = conn.execute("""SELECT bin_id, batch_id, sku_id, qty FROM v_stock_detail WHERE zone_type='RESERVE' AND stock_status='AVAILABLE' AND qty>=20
                          AND bin_id NOT IN (SELECT from_loc FROM wms_transfer_request) AND sku_id IN (SELECT sku_id FROM wms_sku WHERE is_perishable=0) ORDER BY bin_id LIMIT 1""").fetchone()
    empty = conn.execute("SELECT bin_id FROM v_bin_load WHERE zone_type='RESERVE' AND units=0 AND free_units>=20 LIMIT 1").fetchone()[0]
    _, a = go(env, "ACT-20", sku_id=src["sku_id"], quantity=10, from_loc=src["bin_id"], to_loc=empty)
    assert q(env, "SELECT transfer_type, status FROM wms_transfer_request WHERE trf_id=?", a["ref"]) == [("BIN_TO_BIN", "PENDING")]
    _, b = go(env, "ACT-20", sku_id=src["sku_id"], quantity=5, from_loc=src["bin_id"], to_loc="WH-02")
    assert q(env, "SELECT transfer_type FROM wms_transfer_request WHERE trf_id=?", b["ref"]) == [("TO_WH02",)]
    wh2 = conn.execute("SELECT sku_id, qty FROM wms_wh2_stock WHERE qty>0 AND sku_id IN (SELECT sku_id FROM wms_sku WHERE is_perishable=0) LIMIT 1").fetchone()
    bin_for = conn.execute("SELECT bin_id FROM v_bin_load WHERE zone_type='RESERVE' AND units=0 AND free_units>=? AND bin_id<>? LIMIT 1", (wh2[1], empty)).fetchone()
    if bin_for:
        _, c = go(env, "ACT-20", sku_id=wh2[0], quantity=min(wh2[1], 5), from_loc="WH-02", to_loc=bin_for[0])
        assert q(env, "SELECT transfer_type, batch_id FROM wms_transfer_request WHERE trf_id=?", c["ref"]) == [("FROM_WH02", None)]
    assert "another site" in refused(env, "ACT-20", sku_id=src["sku_id"], quantity=1, from_loc="WH-02", to_loc="WH-03").message
    assert "same" in refused(env, "ACT-20", sku_id=src["sku_id"], quantity=1, from_loc=src["bin_id"], to_loc=src["bin_id"]).message
    assert "ACT-19" in refused(env, "ACT-20", sku_id=src["sku_id"], quantity=1, from_loc=src["bin_id"], to_loc="QTN-04").message
    assert a["ref"] in refused(env, "ACT-20", Conflict, sku_id=src["sku_id"], quantity=2, from_loc=src["bin_id"], to_loc=empty).message


# ---------------------------------------------------------------- outbound
def test_act21_pick_task_sets_order_picking_and_blocks_duplicates(env):
    _, out = go(env, "ACT-21", order_id="SO-000002", owner_id="EMP-01")
    units = env[0].execute("SELECT SUM(qty) FROM erp_order_line WHERE order_id='SO-000002'").fetchone()[0]
    assert q(env, "SELECT task_type, work_units FROM task_task WHERE task_id=?", out["ref"]) == [("PICK", float(units))]
    assert q(env, "SELECT status FROM erp_order WHERE order_id='SO-000002'") == [("PICKING",)]
    assert "already has an open task" in refused(env, "ACT-21", Conflict, order_id="SO-000009", owner_id="EMP-01").message
    assert out["ref"] in refused(env, "ACT-21", Conflict, order_id="SO-000002", owner_id="EMP-03").message


def test_act21_short_stock_blocks_with_the_shortage_named(env):
    conn, clock = env
    conn.execute("UPDATE wms_stock SET qty=0 WHERE batch_id IN (SELECT batch_id FROM wms_batch WHERE sku_id='SKU-1013')")
    err = refused(env, "ACT-21", order_id="SO-000004", owner_id="EMP-01")
    assert "partial picks are not supported" in err.message and any(s["sku_id"] == "SKU-1013" for s in err.data["short"])


def test_act22_priority_change_and_no_change(env):
    _, out = go(env, "ACT-22", order_id="SO-000009", new_priority="URGENT", reason="customer escalation")
    assert q(env, "SELECT priority FROM erp_order WHERE order_id='SO-000009'") == [("URGENT",)]
    assert q(env, "SELECT old_priority, new_priority FROM erp_reprioritisation WHERE rpr_id=?", out["ref"]) == [("NORMAL", "URGENT")]
    assert q(env, "SELECT priority FROM task_task WHERE task_type='PICK' AND target_key='SO-000009'") == [("URGENT",)]
    assert q(env, "SELECT COUNT(*) FROM task_outbox WHERE purpose='PRIORITY'") == [(1,)]
    n = q(env, "SELECT COUNT(*) FROM erp_reprioritisation")
    assert "No change" in refused(env, "ACT-22", order_id="SO-000009", new_priority="URGENT", reason="again").message
    assert "PICKED" in refused(env, "ACT-22", order_id="SO-000015", new_priority="HIGH", reason="x").message
    assert q(env, "SELECT COUNT(*) FROM erp_reprioritisation") == n


def test_act23_pack_needs_a_picked_order(env):
    _, out = go(env, "ACT-23", order_id="SO-000015", owner_id="EMP-03")
    assert q(env, "SELECT status FROM erp_order WHERE order_id='SO-000015'") == [("PACKING",)]
    assert "PICKED" in refused(env, "ACT-23", order_id="SO-000002", owner_id="EMP-03").message
    assert "already has an open task" in refused(env, "ACT-23", Conflict, order_id="SO-000019", owner_id="EMP-03").message


def free_packed_order(env):
    return env[0].execute("""SELECT order_id FROM erp_order o WHERE status='PACKED' AND NOT EXISTS
                             (SELECT 1 FROM tms_dispatch_slot s WHERE s.order_id=o.order_id AND s.status='BOOKED') ORDER BY order_id""").fetchone()[0]


def test_act24_slot_and_loading_task_together(env):
    order = free_packed_order(env)
    card, out = go(env, "ACT-24", order_id=order, dock_id="DOCK-4", start=f"{TOMORROW} 15:00", carrier_id="CAR-03", owner_id="EMP-03")
    assert q(env, "SELECT task_type FROM task_task WHERE task_id=?", out["ref"]) == [("LOADING",)]
    assert q(env, "SELECT dock_id, carrier_id, status FROM tms_dispatch_slot WHERE order_id=? AND status='BOOKED'", order) == [("DOCK-4", "CAR-03", "BOOKED")]
    assert "already has a dispatch slot" in refused(env, "ACT-24", Conflict, order_id=order, dock_id="DOCK-4", start=f"{TOMORROW} 17:00", carrier_id="CAR-03", owner_id="EMP-03").message
    other = env[0].execute("SELECT order_id FROM erp_order WHERE status='PACKED' AND order_id<>? AND order_id NOT IN (SELECT order_id FROM tms_dispatch_slot WHERE status='BOOKED')", (order,)).fetchone()
    if other:
        assert "already booked" in refused(env, "ACT-24", Conflict, order_id=other[0], dock_id="DOCK-4", start=f"{TOMORROW} 15:30", carrier_id="CAR-03", owner_id="EMP-03").message
    assert "PACKED" in refused(env, "ACT-24", order_id="SO-000002", dock_id="DOCK-4", start=f"{TOMORROW} 11:00", carrier_id="CAR-03", owner_id="EMP-03").message


def test_act24_late_slot_warns_and_failed_second_write_rolls_back_the_first(env, monkeypatch):
    order = free_packed_order(env)
    cutoff = env[0].execute("SELECT cutoff_at FROM erp_order WHERE order_id=?", (order,)).fetchone()[0]
    card = engine.create_preview(env[0], env[1], CONV, CORR, "ACT-24", dict(order_id=order, dock_id="DOCK-4", start="2026-12-15 20:00", carrier_id="CAR-03", owner_id="EMP-03"))
    assert any("cutoff" in w for w in card["warnings"])
    spec = engine.ACTIONS["ACT-24"]

    def broken(conn, clock, d, corr):
        conn.execute("INSERT INTO tms_dispatch_slot VALUES ('DSP-999999',?,?,?,?,?,'BOOKED',?)", (d["order_id"], d["dock_id"], d["carrier_id"], d["start_at"], d["end_at"], clock.now_iso()))
        raise RuntimeError("task desk down")
    monkeypatch.setitem(engine.ACTIONS, "ACT-24", type(spec)(**{**spec.__dict__, "commit": broken}))
    out = engine.approve(env[0], env[1], card["preview_id"], card["content_hash"], CORR)
    assert out["outcome"] == "failed" and q(env, "SELECT COUNT(*) FROM tms_dispatch_slot WHERE dsp_id='DSP-999999'") == [(0,)]


def test_act25_handover_dispatches_and_stock_and_ledger_agree(env):
    conn, clock = env
    order = free_packed_order(env)
    units = conn.execute("SELECT SUM(qty) FROM erp_order_line WHERE order_id=?", (order,)).fetchone()[0]
    before, reserved = stock_total(env), conn.execute("SELECT COALESCE(SUM(reserved),0) FROM v_reserved").fetchone()[0]
    _, out = go(env, "ACT-25", order_id=order, carrier_id="CAR-02", reference_no="AWB-1001")
    assert q(env, "SELECT status FROM erp_order WHERE order_id=?", order) == [("DISPATCHED",)]
    assert stock_total(env) == before - units
    assert conn.execute("SELECT COALESCE(SUM(reserved),0) FROM v_reserved").fetchone()[0] == reserved - units
    assert q(env, "SELECT COUNT(*), SUM(qty) FROM wms_movement WHERE source_ref=?", out["ref"]) [0][1] == units
    ledger_ok(env)
    assert "already used" in refused(env, "ACT-25", Conflict, order_id="SO-000023", carrier_id="CAR-02", reference_no="AWB-1001").message
    assert "DISPATCHED" in refused(env, "ACT-25", order_id=order, carrier_id="CAR-02", reference_no="AWB-1002").message
    assert "PACKED or LOADED" in refused(env, "ACT-25", order_id="SO-000002", carrier_id="CAR-02", reference_no="AWB-1003").message
    assert refused(env, "ACT-25", NeedsInput, order_id="SO-000023", carrier_id="CAR-02").data["missing"]["reference_no"]


def test_act26_return_inspection(env):
    _, out = go(env, "ACT-26", return_id="RTN-000001", owner_id="EMP-04")
    assert q(env, "SELECT task_type, work_units FROM task_task WHERE task_id=?", out["ref"]) == [("RETURN_INSPECTION", 4.0)]
    assert out["ref"] in refused(env, "ACT-26", Conflict, return_id="RTN-000001", owner_id="EMP-04").message
    assert "came back with 6" in refused(env, "ACT-26", return_id="RTN-000002", owner_id="EMP-04", quantity=7).message


# ---------------------------------------------------------------- people
def test_act27_coverage_and_reassignment(env):
    _, cov = go(env, "ACT-27", mode="COVERAGE", shift_code="EVENING", skill="PICKING", headcount=1, reason="two pickers on leave")
    assert q(env, "SELECT status, headcount FROM hr_coverage_request WHERE cov_id=?", cov["ref"]) == [("PENDING", 1)]
    assert cov["ref"] in refused(env, "ACT-27", Conflict, mode="COVERAGE", shift_code="EVENING", skill="PICKING", headcount=2, reason="again").message
    assert refused(env, "ACT-27", NeedsInput).data["missing"]["mode"]                          # ambiguous: asks which mode
    task = q(env, "SELECT task_id, owner_id FROM task_task WHERE task_type='PICK' AND status='OPEN' AND owner_id<>'EMP-05' ORDER BY task_id")[0]
    err = refused(env, "ACT-27", mode="REASSIGN", task_ids=[task[0]], new_owner_id="EMP-06", reason="leave")    # EMP-06 is on leave
    assert "leave" in err.message
    _, r = go(env, "ACT-27", mode="REASSIGN", task_ids=[task[0]], new_owner_id="EMP-05", reason="rebalance")
    assert q(env, "SELECT owner_id FROM task_task WHERE task_id=?", task[0]) == [("EMP-05",)]
    assert q(env, "SELECT old_owner, new_owner FROM task_history WHERE entity_ref=? ORDER BY history_id DESC LIMIT 1", task[0]) == [(task[1], "EMP-05")]
    assert "no task" in refused(env, "ACT-27", mode="REASSIGN", task_ids=["TSK-999999"], new_owner_id="EMP-05", reason="x").message


def test_act28_ticket_defaults_to_supervisor_and_blocks_duplicates(env):
    card, out = go(env, "ACT-28", ticket_type="SAFETY", target_id="DOCK", description="oil spill at dock area", severity="HIGH")
    row = q(env, "SELECT target_kind, severity, status, owner_id FROM task_ticket WHERE tkt_id=?", out["ref"])[0]
    assert row[:3] == ("ZONE", "HIGH", "OPEN") and dict(card["lines"])["Owner"].endswith("(shift supervisor)")
    assert q(env, "SELECT COUNT(*) FROM task_outbox WHERE linked_ref=?", out["ref"]) == [(1,)]
    assert "TKT-000002" in refused(env, "ACT-28", Conflict, ticket_type="MAINTENANCE", target_id="FLT-2", description="again", severity="LOW").message
    assert "not a known" in refused(env, "ACT-28", ticket_type="SAFETY", target_id="NOPE-9", description="x", severity="LOW").message


def test_every_creation_approval_leaves_stock_and_ledger_untouched_except_handover(env):
    before = stock_total(env)
    go(env, "ACT-12", delivery_id="DLV-000133", owner_id="EMP-10")
    go(env, "ACT-21", order_id="SO-000002", owner_id="EMP-01")
    go(env, "ACT-18", sku_id="SKU-1002", bin_id="PCK-A-02", reason="count variance")
    assert stock_total(env) == before
    ledger_ok(env)