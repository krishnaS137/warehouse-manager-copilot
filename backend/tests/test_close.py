"""ACT-29 completion approvals (the only place stock moves besides ACT-25), ACT-30 and EXT-01."""
import pytest

from app import engine
from app.actions import Conflict, NeedsInput
from app.db import apply_clock
from app.insights import run
from tests_support import demo_conn
from test_actions import CONV, CORR, go, ledger_ok, q, refused, stock_total


@pytest.fixture
def env():
    conn, clock = demo_conn()
    conn.execute("INSERT INTO sys_conversation VALUES (?,?)", (CONV, clock.now_iso()))
    apply_clock(conn, clock)
    return conn, clock


def close(env, ref, **kw):
    return go(env, "ACT-29", ref=ref, operation="CLOSE", **kw)


# ---------------------------------------------------------------- receiving -> staging -> putaway -> pick bin
def test_receipt_then_putaway_moves_stock_and_the_ledger_reconciles(env):
    conn, clock = env
    _, t = go(env, "ACT-12", delivery_id="DLV-000133", owner_id="EMP-10")
    before = stock_total(env)
    need = refused(env, "ACT-29", NeedsInput, ref=t["ref"], operation="CLOSE", note="unloaded")           # one question for everything missing
    assert need.data["missing"]["received"][0]["expected_qty"] == 280
    assert refused(env, "ACT-29", NeedsInput, ref=t["ref"], operation="CLOSE").data["missing"]["note"]
    card, out = close(env, t["ref"], note="unloaded", received=[{"sku_id": "SKU-1004", "received_qty": 280}])
    assert q(env, "SELECT status FROM tms_delivery WHERE delivery_id='DLV-000133'") == [("RECEIVED",)]
    assert q(env, "SELECT status FROM task_task WHERE task_id=?", t["ref"]) == [("DONE",)]
    assert stock_total(env) == before + 280
    assert q(env, "SELECT stock_status, SUM(qty) FROM v_stock_detail WHERE sku_id='SKU-1004' AND zone_type='STAGING' GROUP BY 1") == [("STAGED", 280)]
    assert q(env, "SELECT status FROM tms_appointment WHERE delivery_id='DLV-000133'") == [("COMPLETED",)]
    ledger_ok(env)
    again = refused(env, "ACT-29", ref=t["ref"], operation="CLOSE", note="again")                       # no double completion
    assert "already done" in again.message and "Nothing was changed" in again.message

    # putaway of what was staged, then close it
    card, p = go(env, "ACT-15", sku_id="SKU-1004", owner_id="EMP-01")
    dest = q(env, "SELECT to_loc FROM task_line WHERE task_id=?", p["ref"])[0][0]
    pick_before = conn.execute("SELECT COALESCE(SUM(qty),0) FROM wms_stock WHERE bin_id=?", (dest,)).fetchone()[0]
    assert stock_total(env) == before + 280                                                              # creating the task moved nothing
    close(env, p["ref"], note="put away")
    assert conn.execute("SELECT COALESCE(SUM(qty),0) FROM wms_stock WHERE bin_id=?", (dest,)).fetchone()[0] == pick_before + 280
    assert q(env, "SELECT COUNT(*) FROM v_stock_detail WHERE sku_id='SKU-1004' AND zone_type='STAGING'") == [(0,)]
    ledger_ok(env)


def test_short_receipt_makes_the_delivery_partial_and_warns_about_act13(env):
    _, t = go(env, "ACT-12", delivery_id="DLV-000133", owner_id="EMP-10")
    card, _ = close(env, t["ref"], note="short", received=[{"sku_id": "SKU-1004", "received_qty": 250}])
    assert q(env, "SELECT status FROM tms_delivery WHERE delivery_id='DLV-000133'") == [("PARTIAL",)]
    assert any("ACT-13" in w for w in card["warnings"])
    go(env, "ACT-13", delivery_id="DLV-000133", sku_id="SKU-1004", disc_type="MISSING")                  # the receipt now exists, so the discrepancy can be recorded
    assert q(env, "SELECT qty FROM wms_discrepancy WHERE delivery_id='DLV-000133'") == [(30,)]


def test_replenishment_close_moves_stock_and_leaves_the_low_list(env):
    conn, clock = env
    _, t = go(env, "ACT-16", pick_bin_id="PCK-A-08", owner_id="EMP-01")
    qty = q(env, "SELECT work_units FROM task_task WHERE task_id=?", t["ref"])[0][0]
    pick = lambda: conn.execute("SELECT COALESCE(SUM(qty),0) FROM wms_stock WHERE bin_id='PCK-A-08'").fetchone()[0]
    before, total = pick(), stock_total(env)
    close(env, t["ref"], note="done")
    assert pick() == before + qty and stock_total(env) == total
    assert not [i for i in run("INS-04", conn, clock, focus="pick_bins")["items"] if i["bin_id"] == "PCK-A-08" and i["needs_replenishment"]]
    ledger_ok(env)


def test_close_refused_and_fresh_preview_when_the_source_no_longer_holds_the_stock(env):
    conn, clock = env
    _, t = go(env, "ACT-16", pick_bin_id="PCK-A-08", owner_id="EMP-01")
    card = engine.create_preview(conn, clock, CONV, CORR, "ACT-29", dict(ref=t["ref"], operation="CLOSE", note="done"))
    src = q(env, "SELECT from_loc FROM task_line WHERE task_id=?", t["ref"])[0][0]
    conn.execute("UPDATE wms_stock SET qty=0 WHERE bin_id=?", (src,))
    total = stock_total(env)
    out = engine.approve(conn, clock, card["preview_id"], card["content_hash"], CORR)
    assert out["outcome"] == "stale" and stock_total(env) == total
    assert q(env, "SELECT status FROM task_task WHERE task_id=?", t["ref"]) == [("OPEN",)]            # the task stays open
    assert q(env, "SELECT status FROM sys_preview WHERE preview_id=?", card["preview_id"]) == [("REFUSED",)]


def test_rejecting_a_close_changes_nothing(env):
    conn, clock = env
    _, t = go(env, "ACT-16", pick_bin_id="PCK-A-08", owner_id="EMP-01")
    card = engine.create_preview(conn, clock, CONV, CORR, "ACT-29", dict(ref=t["ref"], operation="CLOSE", note="done"))
    total = stock_total(env)
    assert engine.reject(conn, clock, card["preview_id"], CORR)["outcome"] == "rejected"
    assert stock_total(env) == total and q(env, "SELECT status FROM task_task WHERE task_id=?", t["ref"]) == [("OPEN",)]


# ---------------------------------------------------------------- the other task types
def test_cycle_count_close_records_counts_without_changing_stock(env):
    _, t = go(env, "ACT-17", scope_kind="BIN", scope_id="PCK-A-05", owner_id="EMP-02")
    total = stock_total(env)
    assert refused(env, "ACT-29", NeedsInput, ref=t["ref"], operation="CLOSE", note="counted").data["missing"]["counted"][0]["bin_id"] == "PCK-A-05"
    close(env, t["ref"], note="counted", counted=[{"bin_id": "PCK-A-05", "counted_qty": 90}])
    assert q(env, "SELECT status, counted_qty FROM wms_count WHERE task_id=?", t["ref"]) == [("COMPLETED", 90)]
    assert stock_total(env) == total


def test_inspection_needs_a_result_and_moves_nothing(env):
    _, t = go(env, "ACT-14", batch_id="LOT-261209-03", owner_id="EMP-04", reason="complaint")
    assert refused(env, "ACT-29", NeedsInput, ref=t["ref"], operation="CLOSE", note="checked").data["missing"]["result"] == ["PASS", "FAIL"]
    card, _ = close(env, t["ref"], note="checked", result="FAIL")
    assert any("ACT-19" in w for w in card["warnings"]) and q(env, "SELECT outcome_json FROM task_task WHERE task_id=?", t["ref"]) == [('{"result": "FAIL"}',)]


def test_return_inspection_restock_makes_the_stock_usable_and_damaged_moves_nothing(env):
    conn, clock = env
    _, t = go(env, "ACT-26", return_id="RTN-000003", owner_id="EMP-04")
    options = refused(env, "ACT-29", NeedsInput, ref=t["ref"], operation="CLOSE", note="ok", result="RESTOCK").data["missing"]["restock_bin_id"]
    assert options                                                                                       # the code proposes bins that fit
    usable = lambda: conn.execute("SELECT COALESCE(SUM(usable),0) FROM v_sku_stock WHERE sku_id='SKU-1013'").fetchone()[0]
    before = usable()
    close(env, t["ref"], note="fine", result="RESTOCK", restock_bin_id=options[0]["bin_id"])
    assert usable() == before + 8 and q(env, "SELECT status FROM wms_return WHERE rtn_id='RTN-000003'") == [("CLOSED",)]
    ledger_ok(env)
    _, t2 = go(env, "ACT-26", return_id="RTN-000001", owner_id="EMP-04")
    total = stock_total(env)
    close(env, t2["ref"], note="broken", result="DAMAGED")
    assert stock_total(env) == total and q(env, "SELECT status FROM wms_return WHERE rtn_id='RTN-000001'") == [("CLOSED",)]


def test_order_flows_pick_pack_load_dispatch(env):
    conn, clock = env
    _, pick = go(env, "ACT-21", order_id="SO-000002", owner_id="EMP-01")
    total = stock_total(env)
    close(env, pick["ref"], note="picked")
    assert q(env, "SELECT status FROM erp_order WHERE order_id='SO-000002'") == [("PICKED",)] and stock_total(env) == total
    assert q(env, "SELECT COUNT(*) FROM wms_pick_line WHERE order_id='SO-000002' AND staff_id='EMP-01'")[0][0] == 4          # feeds INS-08
    _, pack = go(env, "ACT-23", order_id="SO-000002", owner_id="EMP-03")
    close(env, pack["ref"], note="packed")
    assert q(env, "SELECT status FROM erp_order WHERE order_id='SO-000002'") == [("PACKED",)]
    _, load = go(env, "ACT-24", order_id="SO-000002", dock_id="DOCK-4", start="2026-12-13 16:00", carrier_id="CAR-03", owner_id="EMP-03")
    close(env, load["ref"], note="loaded")
    assert q(env, "SELECT status FROM erp_order WHERE order_id='SO-000002'") == [("LOADED",)]
    go(env, "ACT-25", order_id="SO-000002", carrier_id="CAR-03", reference_no="AWB-7")
    assert q(env, "SELECT status FROM erp_order WHERE order_id='SO-000002'") == [("DISPATCHED",)]
    assert q(env, "SELECT status FROM tms_dispatch_slot WHERE order_id='SO-000002'") == [("COMPLETED",)]
    ledger_ok(env)


# ---------------------------------------------------------------- requests
def test_fulfilling_requests_applies_their_movements(env):
    conn, clock = env
    _, adj = go(env, "ACT-18", sku_id="SKU-1002", bin_id="PCK-A-02", reason="count variance")
    before = conn.execute("SELECT SUM(qty) FROM wms_stock WHERE bin_id='PCK-A-02'").fetchone()[0]
    close(env, adj["ref"], note="approved by controller")
    assert conn.execute("SELECT SUM(qty) FROM wms_stock WHERE bin_id='PCK-A-02'").fetchone()[0] == before - 23
    assert q(env, "SELECT status FROM wms_adjustment_request WHERE adj_id=?", adj["ref"]) == [("FULFILLED",)]
    ledger_ok(env)

    trf = q(env, "SELECT trf_id, from_loc, sku_id, qty FROM wms_transfer_request WHERE status='PENDING'")[0]          # the seeded pending WH-02 transfer
    wh2 = lambda: conn.execute("SELECT qty FROM wms_wh2_stock WHERE sku_id=?", (trf[2],)).fetchone()[0]
    w = wh2()
    close(env, trf[0], note="trucked over")
    assert wh2() == w + trf[3]
    ledger_ok(env)

    conn.execute("UPDATE wms_batch SET expiry_date='2026-12-01' WHERE batch_id=(SELECT batch_id FROM v_stock_detail WHERE zone_type='RESERVE' AND sku_id='SKU-1016' LIMIT 1)")
    row = conn.execute("SELECT bin_id, batch_id FROM v_stock_detail WHERE zone_type='RESERVE' AND expiry_date='2026-12-01'").fetchone()
    _, qdr = go(env, "ACT-19", request_type="DISPOSAL", bin_id=row[0], batch_id=row[1], quantity=10, reason="EXPIRED")
    close(env, qdr["ref"], note="moved")
    assert q(env, "SELECT SUM(qty) FROM v_stock_detail WHERE stock_status='DAMAGED' AND batch_id=?", row[1]) == [(10,)]
    ledger_ok(env)


def test_coverage_can_be_fulfilled_or_rejected_and_requests_cannot_be_escalated(env):
    _, cov = go(env, "ACT-27", mode="COVERAGE", shift_code="EVENING", skill="PICKING", headcount=1, reason="leave")
    assert "cannot be escalated" in refused(env, "ACT-29", ref=cov["ref"], operation="ESCALATE").message
    close(env, cov["ref"], note="no one available", result="REJECTED")
    assert q(env, "SELECT status FROM hr_coverage_request WHERE cov_id=?", cov["ref"]) == [("REJECTED",)]


# ---------------------------------------------------------------- update and escalate
def test_escalating_a_task_and_a_ticket_notifies_the_supervisor_and_the_owner(env):
    _, t = go(env, "ACT-21", order_id="SO-000002", owner_id="EMP-01")
    n = q(env, "SELECT COUNT(*) FROM task_outbox")[0][0]
    go(env, "ACT-29", ref=t["ref"], operation="ESCALATE", note="customer is waiting")
    assert q(env, "SELECT priority, owner_id FROM task_task WHERE task_id=?", t["ref"])[0][0] == "URGENT"
    assert q(env, "SELECT COUNT(*) FROM task_outbox")[0][0] == n + 2
    assert q(env, "SELECT old_owner, new_owner FROM task_history WHERE entity_ref=? ORDER BY history_id DESC LIMIT 1", t["ref"])[0][0] == "EMP-01"
    go(env, "ACT-29", ref="TKT-000002", operation="ESCALATE")
    assert q(env, "SELECT status FROM task_ticket WHERE tkt_id='TKT-000002'") == [("ESCALATED",)]
    assert "already escalated" in refused(env, "ACT-29", ref="TKT-000002", operation="ESCALATE").message


def test_update_status_note_and_owner_rules(env):
    _, t = go(env, "ACT-21", order_id="SO-000002", owner_id="EMP-01")
    go(env, "ACT-29", ref=t["ref"], operation="UPDATE", new_status="BLOCKED", note="waiting for stock")
    assert q(env, "SELECT status FROM task_task WHERE task_id=?", t["ref"]) == [("BLOCKED",)]
    assert "cannot go from" in refused(env, "ACT-29", ref=t["ref"], operation="UPDATE", new_status="RESOLVED").message
    assert "PICKING" in refused(env, "ACT-29", ref=t["ref"], operation="UPDATE", new_owner_id="EMP-04").message          # no PICKING skill
    go(env, "ACT-29", ref=t["ref"], operation="UPDATE", new_owner_id="EMP-05")
    assert q(env, "SELECT owner_id FROM task_task WHERE task_id=?", t["ref"]) == [("EMP-05",)]
    assert refused(env, "ACT-29", NeedsInput, ref=t["ref"], operation="UPDATE").data["missing"]
    go(env, "ACT-29", ref="TKT-000001", operation="CLOSE", note="rack secured")
    assert q(env, "SELECT status FROM task_ticket WHERE tkt_id='TKT-000001'") == [("CLOSED",)]
    assert "no record" in refused(env, "ACT-29", ref="TSK-999999", operation="CLOSE", note="x").message
    assert "not a task" in refused(env, "ACT-29", ref="ORD-1", operation="CLOSE", note="x").message


# ---------------------------------------------------------------- ACT-30, EXT-01
def test_daily_summary_figures_equal_the_insights_and_duplicates_need_resend(env):
    conn, clock = env
    card, out = go(env, "ACT-30")
    body = dict(card["lines"])["Message"]
    i2 = run("INS-02", conn, clock, date="2026-12-12")
    i4 = run("INS-04", conn, clock)
    assert f"{i4['metrics']['skus_low']} SKUs" in body and f"{i4['metrics']['pick_bins_low']} picking bins" in body
    for it in i2["items"]:
        assert f"actual {it['actual_units']}" in body
    row = q(env, "SELECT msg_kind, recipient_id, body FROM task_outbox WHERE msg_id=?", out["ref"])[0]
    assert row[:2] == ("DAILY_SUMMARY", "OPS-01") and row[2] == body                                    # exactly the approved text
    assert out["ref"] in refused(env, "ACT-30", Conflict).message
    go(env, "ACT-30", resend=True)
    assert q(env, "SELECT COUNT(*) FROM task_outbox WHERE msg_kind='DAILY_SUMMARY'") == [(2,)]
    assert "not a known" in refused(env, "ACT-30", recipient_id="NOBODY").message


def test_summary_counts_what_the_copilot_did_that_day(env):
    go(env, "ACT-21", order_id="SO-000002", owner_id="EMP-01")
    card, _ = go(env, "ACT-30")
    assert "created or closed through the copilot that day: 1 (TSK-" in dict(card["lines"])["Message"]


def test_ext01_message_text_comes_from_stored_data_and_is_never_sent(env):
    conn, clock = env
    card, out = go(env, "EXT-01", recipient_type="SUPPLIER", delivery_id="DLV-000131", purpose="LATE_DELIVERY_FOLLOWUP", note="Thank you for your help.")
    body = dict(card["lines"])["Message"]
    exp = conn.execute("SELECT expected_at FROM tms_delivery WHERE delivery_id='DLV-000131'").fetchone()[0]
    assert "DLV-000131" in body and clock.local(exp) in body and "Dear M. Pawar" in body and "Thank you for your help." in body
    assert q(env, "SELECT msg_kind, recipient_id, body FROM task_outbox WHERE msg_id=?", out["ref"]) == [("EXTERNAL", "SUP-02", body)]
    assert out["ref"] in refused(env, "EXT-01", Conflict, recipient_type="SUPPLIER", delivery_id="DLV-000131", purpose="LATE_DELIVERY_FOLLOWUP").message
    go(env, "EXT-01", recipient_type="SUPPLIER", delivery_id="DLV-000131", purpose="LATE_DELIVERY_FOLLOWUP", resend=True)
    go(env, "EXT-01", recipient_type="SUPPLIER", delivery_id="DLV-000131", purpose="RESCHEDULE_REQUEST")        # another purpose is a different message


def test_ext01_refusals(env):
    assert "numbers" in refused(env, "EXT-01", recipient_type="SUPPLIER", delivery_id="DLV-000131", purpose="LATE_DELIVERY_FOLLOWUP", note="It was due at 9").message
    assert "already received" in refused(env, "EXT-01", recipient_type="SUPPLIER", delivery_id="DLV-000001", purpose="LATE_DELIVERY_FOLLOWUP").message
    env[0].execute("UPDATE tms_delivery SET supplier_id='SUP-06' WHERE delivery_id='DLV-000131'")                # SUP-06 has no email
    assert "no email" in refused(env, "EXT-01", recipient_type="SUPPLIER", delivery_id="DLV-000131", purpose="RESCHEDULE_REQUEST").message
    assert "no booked dispatch slot" in refused(env, "EXT-01", recipient_type="CARRIER", order_id="SO-000002", purpose="RESCHEDULE_REQUEST").message
    assert refused(env, "EXT-01", NeedsInput).data["missing"]["recipient_type"]
    card, _ = go(env, "EXT-01", recipient_type="CARRIER", order_id="SO-000016", purpose="RESCHEDULE_REQUEST")
    assert "SO-000016" in dict(card["lines"])["Message"] and "DOCK-3" in dict(card["lines"])["Message"]