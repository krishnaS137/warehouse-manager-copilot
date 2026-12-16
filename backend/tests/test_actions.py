"""Tests for ACT-11..ACT-30, EXT-01, ACT-29 completions, preview lock, stale refusal, edit, reject, and UJ-11 rollback."""
from datetime import datetime, timedelta, timezone

from app.clock import Clock
from app.previews import decide_preview, get_pending_preview, prepare_preview
from app.seed import seed_database, verify_seed


def _approve(conn, clock, conv_id, action_code, params, corr="corr-t"):
    prep = prepare_preview(conn, clock, conv_id, corr, action_code, params)
    assert prep["status"] == "ready", prep
    prv = prep["preview"]
    res = decide_preview(conn, clock, prv["preview_id"], "approve", prv["content_hash"], corr)
    assert res["status"] == "committed", res
    return res


def test_preview_lock_reject_edit_idempotency_and_rollback(conn, clock, monkeypatch):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    # Reject leaves business data unchanged, writes audit only (UJ-04)
    p1 = prepare_preview(conn, clock, "c1", "corr-1", "ACT-16", {"sku_id": "SKU-1008", "operator": "Ravi Chauhan"})
    assert p1["status"] == "ready"
    # Server enforces 1 pending preview per conversation
    p_dup = prepare_preview(conn, clock, "c1", "corr-1", "ACT-28", {"ticket_type": "SAFETY", "target_kind": "ZONE", "target_id": "PCK-B", "severity": "LOW", "description": "Sign loose"})
    assert p_dup["status"] == "conflict"

    rej = decide_preview(conn, clock, p1["preview"]["preview_id"], "reject", p1["preview"]["content_hash"], "corr-1", reason="Not now")
    assert rej["status"] == "rejected"
    assert get_pending_preview(conn, "c1") is None
    assert conn.execute("SELECT COUNT(*) FROM task_task WHERE target_key='PCK-A-08'").fetchone()[0] == 0

    # Edit supersedes old preview (UJ-08)
    p2 = prepare_preview(conn, clock, "c1", "corr-2", "ACT-16", {"sku_id": "SKU-1008", "operator": "Ravi Chauhan", "qty": 20})
    ed = decide_preview(conn, clock, p2["preview"]["preview_id"], "edit", p2["preview"]["content_hash"], "corr-2", edit_patch={"qty": 30})
    assert ed["status"] == "superseded"
    assert ed["preview"]["payload"]["qty"] == 30

    # Approve + idempotent replay (UJ-10)
    app1 = decide_preview(conn, clock, ed["preview"]["preview_id"], "approve", ed["preview"]["content_hash"], "corr-2")
    assert app1["status"] == "committed"
    app2 = decide_preview(conn, clock, ed["preview"]["preview_id"], "approve", ed["preview"]["content_hash"], "corr-2")
    assert app2["replayed"] is True and app2["result_ref"] == app1["result_ref"]

    # UJ-11 write failure on ACT-24 rolls back slot + task completely
    packed_ord = conn.execute("SELECT order_id FROM erp_order WHERE status='PACKED' LIMIT 1").fetchone()[0]
    future_start = (clock.now() + timedelta(hours=1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    p_24 = prepare_preview(conn, clock, "c1", "corr-3", "ACT-24", {"order_id": packed_ord, "dock_id": "DOCK-3", "carrier_id": "CAR-01", "start_at": future_start, "duration_min": 60, "operator": "Pooja Desai"})
    assert p_24["status"] == "ready"
    monkeypatch.setenv("FAIL_WRITE_AT", "ACT-24:after_slot")
    fail_res = decide_preview(conn, clock, p_24["preview"]["preview_id"], "approve", p_24["preview"]["content_hash"], "corr-3")
    assert fail_res["status"] == "failed"
    assert conn.execute("SELECT COUNT(*) FROM tms_dispatch_slot WHERE order_id=?", (packed_ord,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM sys_audit WHERE event_type='WRITE_FAILED'").fetchone()[0] >= 1


def test_stale_state_refuses_approval_and_creates_no_write(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    p = prepare_preview(conn, clock, "c2", "corr-s", "ACT-16", {"sku_id": "SKU-1008", "operator": "Ravi Chauhan", "qty": 20})
    assert p["status"] == "ready"
    # Mutate roster between preview and approval (UJ-12)
    conn.execute("UPDATE hr_roster SET status='LEAVE' WHERE staff_id='EMP-09' AND work_date='2026-12-12'")
    res = decide_preview(conn, clock, p["preview"]["preview_id"], "approve", p["preview"]["content_hash"], "corr-s")
    assert res["status"] == "stale"
    assert conn.execute("SELECT status FROM sys_preview WHERE preview_id=?", (p["preview"]["preview_id"],)).fetchone()[0] == "REFUSED"


def test_inbound_chain_and_discrepancy_and_qc_fail(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    dlv = conn.execute("SELECT delivery_id FROM tms_delivery WHERE status='EXPECTED' AND expected_at IS NOT NULL LIMIT 1").fetchone()[0]
    future_start = (clock.now() + timedelta(hours=1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # ACT-11 + reschedule
    a1 = _approve(conn, clock, "inb", "ACT-11", {"delivery_id": dlv, "dock_id": "DOCK-1", "start_at": future_start, "duration_min": 60})
    a2 = _approve(conn, clock, "inb", "ACT-11", {"delivery_id": dlv, "dock_id": "DOCK-2", "start_at": future_start, "duration_min": 60, "reschedule": True})
    assert conn.execute("SELECT status FROM tms_appointment WHERE apt_id=?", (a1["result_ref"],)).fetchone()[0] == "RESCHEDULED"
    assert conn.execute("SELECT status FROM tms_appointment WHERE apt_id=?", (a2["result_ref"],)).fetchone()[0] == "BOOKED"

    # ACT-12 + ACT-29 CLOSE partial -> ACT-13 -> ACT-14 -> ACT-29 FAIL -> ACT-15 putaway blocked on QC FAIL? (or test ACT-15 on PASS batch)
    t_un = _approve(conn, clock, "inb", "ACT-12", {"delivery_id": dlv, "operator": "Meera Kulkarni"})
    _approve(conn, clock, "inb", "ACT-29", {"entity_ref": t_un["result_ref"], "operation": "CLOSE", "note": "Unloaded partial", "received_lines": [{"line_no": 1, "received_qty": 40}]})
    assert conn.execute("SELECT status FROM tms_delivery WHERE delivery_id=?", (dlv,)).fetchone()[0] == "PARTIAL"
    exp_q = conn.execute("SELECT expected_qty FROM tms_delivery_line WHERE delivery_id=? AND line_no=1", (dlv,)).fetchone()[0]
    _approve(conn, clock, "inb", "ACT-13", {"delivery_id": dlv, "sku_id": "SKU-1015", "disc_type": "MISSING", "qty": exp_q - 40, "notes": "Short 20"})

    new_batch = conn.execute("SELECT batch_id FROM tms_delivery_line WHERE delivery_id=? AND line_no=1", (dlv,)).fetchone()[0]
    t_qc = _approve(conn, clock, "inb", "ACT-14", {"batch_id": new_batch, "operator": "Pooja Desai", "reason": "Check short lot"})
    _approve(conn, clock, "inb", "ACT-29", {"entity_ref": t_qc["result_ref"], "operation": "CLOSE", "note": "Passed QC", "result": "PASS"})
    t_put = _approve(conn, clock, "inb", "ACT-15", {"sku_id": "SKU-1015", "qty": 40, "operator": "Ravi Chauhan"})
    _approve(conn, clock, "inb", "ACT-29", {"entity_ref": t_put["result_ref"], "operation": "CLOSE", "note": "Put away done"})
    assert verify_seed(conn, profile="demo")["T-RECON"]


def test_default_due_evening_clamping_and_batch_replenishment_ac12(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    # 15:52 UTC = 21:22 IST: previously +2h yielded 23:22 IST (outside_hours)
    evening_clock = Clock(fixed=datetime(2026, 12, 12, 15, 52, tzinfo=timezone.utc), tz="Asia/Kolkata")

    # Check strict_batch stale refusal if an open task appears before approval
    prep2 = prepare_preview(
        conn,
        evening_clock,
        "conv-batch-stale",
        "corr-b2",
        "ACT-16",
        {"operator": "Ravi Chauhan", "items": [{"sku_id": "SKU-1012", "qty": 10}, {"sku_id": "SKU-1008", "qty": 10}]},
    )
    assert prep2["status"] == "ready", prep2
    conn.execute(
        "INSERT INTO task_task VALUES ('TSK-999999','REPLENISH','Block','EMP-09','NORMAL','2026-12-12T16:20:00Z','OPEN',10,'PCK-A-12','PCK-A-12',NULL,'MANAGER','2026-12-12T15:52:00Z',NULL)"
    )
    stale = decide_preview(conn, evening_clock, prep2["preview"]["preview_id"], "approve", prep2["preview"]["content_hash"], "corr-b2")
    assert stale["status"] == "stale"
    assert stale["fresh_preview"] is not None
    assert len(stale["fresh_preview"]["payload"]["items"]) == 1
    decide_preview(conn, evening_clock, stale["fresh_preview"]["preview_id"], "reject", stale["fresh_preview"]["content_hash"], "corr-b2")
    conn.execute("DELETE FROM task_task WHERE task_id='TSK-999999'")

    # 4 free low pick SKUs + SKU-1022 (already has open TSK-000010) in ONE batch preview (AC-12)
    prep = prepare_preview(
        conn,
        evening_clock,
        "conv-batch",
        "corr-b1",
        "ACT-16",
        {
            "operator": "Ravi Chauhan",
            "items": [
                {"sku_id": "SKU-1012"},
                {"sku_id": "SKU-1008"},
                {"sku_id": "SKU-1015"},
                {"sku_id": "SKU-1016"},
                {"sku_id": "SKU-1022"},
            ],
        },
    )
    assert prep["status"] == "ready", prep
    prv = prep["preview"]
    assert len(prv["payload"]["items"]) == 4
    assert prv["payload"]["due_at"] == "2026-12-12T16:29:00Z"  # 21:59 IST inside EVENING shift
    assert any("TSK-000010" in w for w in prv["warnings"])

    res = decide_preview(conn, evening_clock, prv["preview_id"], "approve", prv["content_hash"], "corr-b1")
    assert res["status"] == "committed", res
    created_refs = res["result_ref"].split(",")
    assert len(created_refs) == 4
    assert res["record"]["count"] == 4
    # D17: one grouped assignee notice instead of 4 separate messages
    notices = conn.execute("SELECT * FROM task_outbox WHERE correlation_id='corr-b1' AND msg_kind='ASSIGNEE_NOTICE'").fetchall()
    assert len(notices) == 1
    assert "4 REPLENISH tasks" in notices[0]["subject"]


def test_outbound_partial_pick_pack_load_handover(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    ord_id = conn.execute("SELECT order_id FROM erp_order WHERE status='OPEN' AND cutoff_at IS NOT NULL ORDER BY cutoff_at DESC LIMIT 1").fetchone()[0]
    line = conn.execute("SELECT line_no, sku_id, qty FROM erp_order_line WHERE order_id=? LIMIT 1", (ord_id,)).fetchone()
    src = conn.execute("SELECT bin_id, batch_id FROM v_stock_detail WHERE sku_id=? AND stock_status='AVAILABLE' AND qty>=? LIMIT 1", (line["sku_id"], line["qty"])).fetchone()

    # ACT-22 reprioritise
    _approve(conn, clock, "out", "ACT-22", {"order_id": ord_id, "new_priority": "URGENT", "reason": "VIP customer"})
    # ACT-21 + partial pick CLOSE -> stays PICKING -> 2nd ACT-21 + remainder CLOSE -> PICKED
    t_p1 = _approve(conn, clock, "out", "ACT-21", {"order_id": ord_id, "operator": "Ravi Chauhan"})
    _approve(conn, clock, "out", "ACT-29", {"entity_ref": t_p1["result_ref"], "operation": "CLOSE", "note": "Partial pick", "picked_lines": [{"line_no": line["line_no"], "batch_id": src["batch_id"], "source_bin_id": src["bin_id"], "qty": 2}]})
    assert conn.execute("SELECT status FROM erp_order WHERE order_id=?", (ord_id,)).fetchone()[0] == "PICKING"
    # Packing blocked while partially picked
    assert prepare_preview(conn, clock, "out", "corr-x", "ACT-23", {"order_id": ord_id, "operator": "Pooja Desai"})["status"] == "invalid"

    t_p2 = _approve(conn, clock, "out", "ACT-21", {"order_id": ord_id, "operator": "Ravi Chauhan"})
    _approve(conn, clock, "out", "ACT-29", {"entity_ref": t_p2["result_ref"], "operation": "CLOSE", "note": "Completed pick", "picked_lines": [{"line_no": line["line_no"], "batch_id": src["batch_id"], "source_bin_id": src["bin_id"], "qty": line["qty"] - 2}]})
    assert conn.execute("SELECT status FROM erp_order WHERE order_id=?", (ord_id,)).fetchone()[0] == "PICKED"

    # ACT-23 -> CLOSE -> ACT-24 -> CLOSE -> ACT-25 handover
    t_pk = _approve(conn, clock, "out", "ACT-23", {"order_id": ord_id, "operator": "Pooja Desai"})
    _approve(conn, clock, "out", "ACT-29", {"entity_ref": t_pk["result_ref"], "operation": "CLOSE", "note": "Packed"})
    future_start = (clock.now() + timedelta(hours=1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t_ld = _approve(conn, clock, "out", "ACT-24", {"order_id": ord_id, "dock_id": "DOCK-3", "carrier_id": "CAR-01", "start_at": future_start, "duration_min": 60, "operator": "Pooja Desai"})
    _approve(conn, clock, "out", "ACT-29", {"entity_ref": t_ld["result_ref"], "operation": "CLOSE", "note": "Loaded"})
    _approve(conn, clock, "out", "ACT-25", {"order_id": ord_id, "carrier_id": "CAR-01", "reference_no": "LR-99901"})
    assert conn.execute("SELECT status FROM erp_order WHERE order_id=?", (ord_id,)).fetchone()[0] == "DISPATCHED"
    assert verify_seed(conn, profile="demo")["T-RECON"]


def test_default_due_evening_clamping_and_batch_replenishment_ac12(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    # 15:52 UTC = 21:22 IST: previously +2h yielded 23:22 IST (outside_hours)
    evening_clock = Clock(fixed=datetime(2026, 12, 12, 15, 52, tzinfo=timezone.utc), tz="Asia/Kolkata")

    # Check strict_batch stale refusal if an open task appears before approval
    prep2 = prepare_preview(
        conn,
        evening_clock,
        "conv-batch-stale",
        "corr-b2",
        "ACT-16",
        {"operator": "Ravi Chauhan", "items": [{"sku_id": "SKU-1012", "qty": 10}, {"sku_id": "SKU-1008", "qty": 10}]},
    )
    assert prep2["status"] == "ready", prep2
    conn.execute(
        "INSERT INTO task_task VALUES ('TSK-999999','REPLENISH','Block','EMP-09','NORMAL','2026-12-12T16:20:00Z','OPEN',10,'PCK-A-12','PCK-A-12',NULL,'MANAGER','2026-12-12T15:52:00Z',NULL)"
    )
    stale = decide_preview(conn, evening_clock, prep2["preview"]["preview_id"], "approve", prep2["preview"]["content_hash"], "corr-b2")
    assert stale["status"] == "stale"
    assert stale["fresh_preview"] is not None
    assert len(stale["fresh_preview"]["payload"]["items"]) == 1
    decide_preview(conn, evening_clock, stale["fresh_preview"]["preview_id"], "reject", stale["fresh_preview"]["content_hash"], "corr-b2")
    conn.execute("DELETE FROM task_task WHERE task_id='TSK-999999'")

    # 4 free low pick SKUs + SKU-1022 (already has open TSK-000010) in ONE batch preview (AC-12)
    prep = prepare_preview(
        conn,
        evening_clock,
        "conv-batch",
        "corr-b1",
        "ACT-16",
        {
            "operator": "Ravi Chauhan",
            "items": [
                {"sku_id": "SKU-1012"},
                {"sku_id": "SKU-1008"},
                {"sku_id": "SKU-1015"},
                {"sku_id": "SKU-1016"},
                {"sku_id": "SKU-1022"},
            ],
        },
    )
    assert prep["status"] == "ready", prep
    prv = prep["preview"]
    assert len(prv["payload"]["items"]) == 4
    assert prv["payload"]["due_at"] == "2026-12-12T16:29:00Z"  # 21:59 IST inside EVENING shift
    assert any("TSK-000010" in w for w in prv["warnings"])

    res = decide_preview(conn, evening_clock, prv["preview_id"], "approve", prv["content_hash"], "corr-b1")
    assert res["status"] == "committed", res
    created_refs = res["result_ref"].split(",")
    assert len(created_refs) == 4
    assert res["record"]["count"] == 4
    # D17: one grouped assignee notice instead of 4 separate messages
    notices = conn.execute("SELECT * FROM task_outbox WHERE correlation_id='corr-b1' AND msg_kind='ASSIGNEE_NOTICE'").fetchall()
    assert len(notices) == 1
    assert "4 REPLENISH tasks" in notices[0]["subject"]


def test_counts_adjust_quarantine_transfer_returns_tickets_summary_ext01(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    # ACT-17 (next morning shift when EMP-02 is ON_SHIFT, since EVENING counter EMP-07 is on leave) -> CLOSE -> ACT-18 -> CLOSE
    t_cnt = _approve(conn, clock, "misc", "ACT-17", {"target_kind": "BIN", "target_id": "PCK-A-06", "operator": "EMP-02", "due_at": "2026-12-13T04:00:00Z"})
    exp_q = conn.execute("SELECT expected_qty FROM wms_count WHERE task_id=?", (t_cnt["result_ref"],)).fetchone()[0]
    _approve(conn, clock, "misc", "ACT-29", {"entity_ref": t_cnt["result_ref"], "operation": "CLOSE", "note": "Counted", "counted_bins": [{"bin_id": "PCK-A-06", "counted_qty": exp_q - 2}]})
    cnt_id = conn.execute("SELECT cnt_id FROM wms_count WHERE task_id=?", (t_cnt["result_ref"],)).fetchone()[0]
    batches = conn.execute("SELECT batch_id FROM wms_stock WHERE bin_id='PCK-A-06' AND qty>=2 ORDER BY qty DESC").fetchall()
    adj = _approve(conn, clock, "misc", "ACT-18", {"cnt_id": cnt_id, "reason": "Shrinkage", "batch_changes": [{"batch_id": batches[0]["batch_id"], "qty_change": -2}]})
    _approve(conn, clock, "misc", "ACT-29", {"entity_ref": adj["result_ref"], "operation": "CLOSE", "note": "Adjusted"})

    # ACT-19 expired disposal + near-expiry EXPIRED refused
    exp_b = conn.execute("SELECT batch_id, bin_id FROM v_stock_detail WHERE stock_status='EXPIRED' LIMIT 1").fetchone()
    qdr = _approve(conn, clock, "misc", "ACT-19", {"request_type": "DISPOSAL", "batch_id": exp_b["batch_id"], "source_bin_id": exp_b["bin_id"], "qty": 5, "reason": "EXPIRED"})
    _approve(conn, clock, "misc", "ACT-29", {"entity_ref": qdr["result_ref"], "operation": "CLOSE", "note": "Disposed"})
    near_b = conn.execute("SELECT batch_id, bin_id FROM v_stock_detail WHERE expiry_date>=? AND stock_status='AVAILABLE' LIMIT 1", (clock.business_date(),)).fetchone()
    assert prepare_preview(conn, clock, "misc", "corr", "ACT-19", {"request_type": "DISPOSAL", "batch_id": near_b["batch_id"], "source_bin_id": near_b["bin_id"], "qty": 1, "reason": "EXPIRED"})["status"] == "invalid"

    # ACT-20 WH-02 -> WH-01 non-perishable + perishable blocked
    t_in = _approve(conn, clock, "misc", "ACT-20", {"sku_id": "SKU-1002", "qty": 10, "from_loc": "WH-02", "to_loc": "RSV-A-19"})
    _approve(conn, clock, "misc", "ACT-29", {"entity_ref": t_in["result_ref"], "operation": "CLOSE", "note": "Received from WH-02"})
    assert prepare_preview(conn, clock, "misc", "corr", "ACT-20", {"sku_id": "SKU-1016", "qty": 5, "from_loc": "WH-02", "to_loc": "RSV-A-20"})["status"] == "invalid"

    # ACT-26 return restock
    rtn = conn.execute("SELECT rtn_id FROM wms_return WHERE status='RECEIVED' LIMIT 1").fetchone()[0]
    t_ret = _approve(conn, clock, "misc", "ACT-26", {"return_id": rtn, "operator": "Pooja Desai"})
    _approve(conn, clock, "misc", "ACT-29", {"entity_ref": t_ret["result_ref"], "operation": "CLOSE", "note": "Restocked", "outcome": "RESTOCK", "destination_bin_id": "RSV-A-20"})

    # ACT-27 coverage + ACT-28 ticket + ACT-29 escalate/close + ACT-30 + EXT-01
    _approve(conn, clock, "misc", "ACT-27", {"mode": "COVERAGE", "shift_code": "EVENING", "skill": "PICKING", "headcount": 1, "reason": "Leave cover"})
    tkt = _approve(conn, clock, "misc", "ACT-28", {"ticket_type": "SAFETY", "target_kind": "ZONE", "target_id": "PCK-B", "severity": "HIGH", "description": "Wet floor"})
    _approve(conn, clock, "misc", "ACT-29", {"entity_ref": tkt["result_ref"], "operation": "ESCALATE", "note": "Urgent cleanup"})
    _approve(conn, clock, "misc", "ACT-29", {"entity_ref": tkt["result_ref"], "operation": "CLOSE", "note": "Cleaned"})
    _approve(conn, clock, "misc", "ACT-30", {})

    # EXT-01 valid supplier vs SUP-06 (no email) refused
    dlv_ok = conn.execute("SELECT delivery_id FROM tms_delivery WHERE supplier_id='SUP-01' AND status IN ('EXPECTED','SCHEDULED') LIMIT 1").fetchone()[0]
    _approve(conn, clock, "misc", "EXT-01", {"target_id": dlv_ok, "purpose": "LATE_DELIVERY_FOLLOWUP"})
    assert prepare_preview(conn, clock, "misc", "corr", "EXT-01", {"target_id": dlv_ok, "purpose": "LATE_DELIVERY_FOLLOWUP"})["status"] == "conflict"
    dlv_no_email = conn.execute("SELECT delivery_id FROM tms_delivery WHERE supplier_id='SUP-06' LIMIT 1").fetchone()[0]
    assert prepare_preview(conn, clock, "misc", "corr", "EXT-01", {"target_id": dlv_no_email, "purpose": "LATE_DELIVERY_FOLLOWUP"})["status"] == "invalid"

    assert verify_seed(conn, profile="demo")["T-RECON"]


def test_default_due_evening_clamping_and_batch_replenishment_ac12(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    # 15:52 UTC = 21:22 IST: previously +2h yielded 23:22 IST (outside_hours)
    evening_clock = Clock(fixed=datetime(2026, 12, 12, 15, 52, tzinfo=timezone.utc), tz="Asia/Kolkata")

    # Check strict_batch stale refusal if an open task appears before approval
    prep2 = prepare_preview(
        conn,
        evening_clock,
        "conv-batch-stale",
        "corr-b2",
        "ACT-16",
        {"operator": "Ravi Chauhan", "items": [{"sku_id": "SKU-1012", "qty": 10}, {"sku_id": "SKU-1008", "qty": 10}]},
    )
    assert prep2["status"] == "ready", prep2
    conn.execute(
        "INSERT INTO task_task VALUES ('TSK-999999','REPLENISH','Block','EMP-09','NORMAL','2026-12-12T16:20:00Z','OPEN',10,'PCK-A-12','PCK-A-12',NULL,'MANAGER','2026-12-12T15:52:00Z',NULL)"
    )
    stale = decide_preview(conn, evening_clock, prep2["preview"]["preview_id"], "approve", prep2["preview"]["content_hash"], "corr-b2")
    assert stale["status"] == "stale"
    assert stale["fresh_preview"] is not None
    assert len(stale["fresh_preview"]["payload"]["items"]) == 1
    decide_preview(conn, evening_clock, stale["fresh_preview"]["preview_id"], "reject", stale["fresh_preview"]["content_hash"], "corr-b2")
    conn.execute("DELETE FROM task_task WHERE task_id='TSK-999999'")

    # 4 free low pick SKUs + SKU-1022 (already has open TSK-000010) in ONE batch preview (AC-12)
    prep = prepare_preview(
        conn,
        evening_clock,
        "conv-batch",
        "corr-b1",
        "ACT-16",
        {
            "operator": "Ravi Chauhan",
            "items": [
                {"sku_id": "SKU-1012"},
                {"sku_id": "SKU-1008"},
                {"sku_id": "SKU-1015"},
                {"sku_id": "SKU-1016"},
                {"sku_id": "SKU-1022"},
            ],
        },
    )
    assert prep["status"] == "ready", prep
    prv = prep["preview"]
    assert len(prv["payload"]["items"]) == 4
    assert prv["payload"]["due_at"] == "2026-12-12T16:29:00Z"  # 21:59 IST inside EVENING shift
    assert any("TSK-000010" in w for w in prv["warnings"])

    res = decide_preview(conn, evening_clock, prv["preview_id"], "approve", prv["content_hash"], "corr-b1")
    assert res["status"] == "committed", res
    created_refs = res["result_ref"].split(",")
    assert len(created_refs) == 4
    assert res["record"]["count"] == 4
    # D17: one grouped assignee notice instead of 4 separate messages
    notices = conn.execute("SELECT * FROM task_outbox WHERE correlation_id='corr-b1' AND msg_kind='ASSIGNEE_NOTICE'").fetchall()
    assert len(notices) == 1
    assert "4 REPLENISH tasks" in notices[0]["subject"]


def test_autonomous_db_resolution_across_actions_and_batch_capacity(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    # 1a. Explicit QUARANTINE BATCH respects D12 when only QTN-10 is free (skips 2nd distinct SKU safely)
    strict_qtn = prepare_preview(
        conn, clock, "conv-auto", "corr-a0", "BATCH",
        {
            "actions": [
                {"action_code": "ACT-19", "params": {"request_type": "QUARANTINE", "sku_id": "ORS Electrolyte Sachet", "reason": "EXPIRED"}},
                {"action_code": "ACT-19", "params": {"request_type": "QUARANTINE", "sku_id": "Processed Cheese Slices 200 g", "reason": "EXPIRED"}},
            ]
        },
    )
    assert strict_qtn["status"] == "ready"
    assert len(strict_qtn["preview"]["payload"]["actions"]) == 1
    assert any("No QUARANTINE bin" in w for w in strict_qtn["preview"]["warnings"])
    decide_preview(conn, clock, strict_qtn["preview"]["preview_id"], "reject", strict_qtn["preview"]["content_hash"], "corr-a0")

    # 1b. ACT-19 BATCH by product names only + free-text reason (exact failure case from recent logs)
    batch_qdr = prepare_preview(
        conn, clock, "conv-auto", "corr-a1", "BATCH",
        {
            "actions": [
                {"action_code": "ACT-19", "params": {"sku_id": "ORS Electrolyte Sachet", "reason": "Expired - Quarantine for disposal"}},
                {"action_code": "ACT-19", "params": {"sku_id": "Processed Cheese Slices 200 g", "reason": "Expired - Quarantine for disposal"}},
            ]
        },
    )
    assert batch_qdr["status"] == "ready", batch_qdr
    acts = batch_qdr["preview"]["payload"]["actions"]
    assert len(acts) == 2
    assert all(a["params"]["reason"] == "EXPIRED" for a in acts)
    assert acts[0]["params"]["target_bin_id"] == "QTN-10"
    assert acts[1]["params"]["target_bin_id"].startswith("DMG-")
    assert acts[0]["params"]["target_bin_id"] != acts[1]["params"]["target_bin_id"]
    app_qdr = decide_preview(conn, clock, batch_qdr["preview"]["preview_id"], "approve", batch_qdr["preview"]["content_hash"], "corr-a1")
    assert app_qdr["status"] == "committed"

    # ACT-29 CLOSE both QDRs by SKU name without note -> auto-fills closing note and moves stock cleanly
    _approve(conn, clock, "conv-auto", "ACT-29", {"entity_ref": "ORS quarantine", "operation": "CLOSE"})
    _approve(conn, clock, "conv-auto", "ACT-29", {"entity_ref": "Processed Cheese disposal", "operation": "CLOSE"})

    # Strict validation preserved: explicit EXPIRED on future-dated batch must still fail
    near_b = conn.execute("SELECT batch_id, bin_id FROM v_stock_detail WHERE expiry_date>=? AND stock_status='AVAILABLE' LIMIT 1", (clock.business_date(),)).fetchone()
    assert prepare_preview(conn, clock, "conv-auto", "corr-x", "ACT-19", {"request_type": "DISPOSAL", "batch_id": near_b["batch_id"], "source_bin_id": near_b["bin_id"], "qty": 1, "reason": "EXPIRED"})["status"] == "invalid"

    # 2. ACT-11 zero-context multi-candidate asks cleanly; supplier name resolves immediately
    no_ctx_11 = prepare_preview(conn, clock, "conv-auto", "corr-a2", "ACT-11", {})
    assert no_ctx_11["status"] == "needs_input" and len(no_ctx_11["candidates"]) >= 2
    _approve(conn, clock, "conv-auto", "ACT-11", {"delivery_id": "Malabar Beverages"})

    # 3. ACT-12 by hint "arrived" + ACT-29 CLOSE with auto-proposed received_lines & note -> ACT-14 by delivery -> ACT-29 CLOSE auto-PASS -> ACT-15 auto-staged
    t_un = _approve(conn, clock, "conv-auto", "ACT-12", {"delivery_id": "arrived"})
    _approve(conn, clock, "conv-auto", "ACT-29", {"entity_ref": t_un["result_ref"], "operation": "CLOSE"})
    # Deccan Pharma already has an open MISSING DSC -> duplicate conflict preserved; DAMAGED auto-picks SKU & qty
    assert prepare_preview(conn, clock, "conv-auto", "corr-d13", "ACT-13", {"delivery_id": "Deccan Pharma"})["status"] == "conflict"
    _approve(conn, clock, "conv-auto", "ACT-13", {"delivery_id": "Deccan Pharma", "disc_type": "DAMAGED"})
    t_qc = _approve(conn, clock, "conv-auto", "ACT-14", {"sku_id": "Cow Ghee"})
    _approve(conn, clock, "conv-auto", "ACT-29", {"entity_ref": t_qc["result_ref"], "operation": "CLOSE"})
    _approve(conn, clock, "conv-auto", "ACT-15", {"sku_id": "all"})

    # 4. ACT-16 with empty params auto-replenishes all low picking bins
    p16 = prepare_preview(conn, clock, "conv-auto", "corr-a3", "ACT-16", {})
    assert p16["status"] == "ready" and len(p16["preview"]["payload"]["items"]) >= 3
    decide_preview(conn, clock, p16["preview"]["preview_id"], "reject", p16["preview"]["content_hash"], "corr-a3")

    # 5. ACT-17 by zone name + ACT-29 CLOSE auto-counted_bins; ACT-18 auto-split on multi-batch bin
    t_cnt = _approve(conn, clock, "conv-auto", "ACT-17", {"target_id": "Pick Zone B", "due_at": "2026-12-13T04:00:00Z"})
    _approve(conn, clock, "conv-auto", "ACT-29", {"entity_ref": t_cnt["result_ref"], "operation": "CLOSE"})
    p18 = prepare_preview(conn, clock, "conv-auto", "corr-a4", "ACT-18", {"bin_id": "PCK-A-04"})
    assert p18["status"] == "ready" and len(p18["preview"]["payload"]["batch_changes"]) >= 1
    decide_preview(conn, clock, p18["preview"]["preview_id"], "reject", p18["preview"]["content_hash"], "corr-a4")

    # 6. ACT-20 by product & zone names / WH-02 without qty; WH-03 & perishable WH-02 still blocked
    _approve(conn, clock, "conv-auto", "ACT-20", {"sku_id": "Basmati Rice 5 kg", "source": "Reserve Zone B", "target": "Reserve Zone A"})
    _approve(conn, clock, "conv-auto", "ACT-20", {"sku_id": "Whole Wheat Atta 5 kg", "source": "WH-02", "target": "WH-01"})
    assert prepare_preview(conn, clock, "conv-auto", "corr-x", "ACT-20", {"sku_id": "Basmati Rice 5 kg", "source": "WH-02", "target": "WH-03"})["status"] == "invalid"
    assert prepare_preview(conn, clock, "conv-auto", "corr-x", "ACT-20", {"sku_id": "UHT Toned Milk 1 L", "source": "WH-02", "target": "WH-01"})["status"] == "invalid"

    # 7. Outbound ACT-22..ACT-25 by customer/carrier name & auto-generated provisional handover reference_no
    _approve(conn, clock, "conv-auto", "ACT-22", {"order_id": "first"})
    t_pk = _approve(conn, clock, "conv-auto", "ACT-21", {"order_id": "first"})
    _approve(conn, clock, "conv-auto", "ACT-29", {"entity_ref": t_pk["result_ref"], "operation": "CLOSE"})
    # Handover on existing LOADED order with omitted carrier & reference_no
    hov_res = _approve(conn, clock, "conv-auto", "ACT-25", {"order_id": "Ganesh Kirana"})
    assert hov_res["record"]["reference_no"].startswith("HOV-REF-")

    # 8. ACT-26 & ACT-29 CLOSE return inspection auto-restock/damaged + ACT-27 + ACT-28 + EXT-01
    t_ret = _approve(conn, clock, "conv-auto", "ACT-26", {"sku_id": "first"})
    _approve(conn, clock, "conv-auto", "ACT-29", {"entity_ref": t_ret["result_ref"], "operation": "CLOSE"})
    _approve(conn, clock, "conv-auto", "ACT-27", {"mode": "COVERAGE"})
    open_title = conn.execute("SELECT title FROM task_task WHERE status='OPEN' ORDER BY task_id DESC LIMIT 1").fetchone()["title"]
    _approve(conn, clock, "conv-auto", "ACT-27", {"mode": "REASSIGN", "task_ids": [open_title]})
    assert prepare_preview(conn, clock, "conv-auto", "corr-d28", "ACT-28", {"target_id": "Forklift 2", "description": "Hydraulic leak"})["status"] == "conflict"
    _approve(conn, clock, "conv-auto", "ACT-28", {"target_id": "Forklift 1", "description": "Hydraulic leak"})
    _approve(conn, clock, "conv-auto", "ACT-29", {"entity_ref": "oil spill", "operation": "ESCALATE"})
    _approve(conn, clock, "conv-auto", "EXT-01", {"target_id": "Sahyadri Foods"})
    assert prepare_preview(conn, clock, "conv-auto", "corr-x", "EXT-01", {"target_id": "Aarav Personal Care"})["status"] == "invalid"

    assert verify_seed(conn, profile="test")["T-RECON"]


def test_natural_dates_times_dock_labels_and_delivery_names(conn):
    from datetime import time

    import pytest

    from app.domain import DateOnlyValueError, resolve_date_input, resolve_datetime_input

    # Exact timestamp from manager chat: 2026-12-15T16:12:44Z = 2026-12-15 21:42:44 IST
    chat_clock = Clock(fixed=datetime(2026, 12, 15, 16, 12, 44, tzinfo=timezone.utc), tz="Asia/Kolkata")
    seed_database(conn, chat_clock, days=21, profile="demo", rng_seed=42)

    # 1. Date/datetime resolver covers relative phrases, naive local ISO, and IST/UTC midnight rollover
    assert resolve_date_input("today", chat_clock) == "2026-12-15"
    assert resolve_date_input("tomorrow", chat_clock) == "2026-12-16"
    assert resolve_date_input("yesterday", chat_clock) == "2026-12-14"
    assert resolve_date_input("16 Dec 2026", chat_clock) == "2026-12-16"
    assert resolve_datetime_input("tomorrow at 10:00 AM", chat_clock).strftime("%Y-%m-%dT%H:%M:%SZ") == "2026-12-16T04:30:00Z"
    assert resolve_datetime_input("10:00 AM tomorrow", chat_clock).strftime("%Y-%m-%dT%H:%M:%SZ") == "2026-12-16T04:30:00Z"
    assert resolve_datetime_input("tomorrow 10am", chat_clock).strftime("%Y-%m-%dT%H:%M:%SZ") == "2026-12-16T04:30:00Z"
    assert resolve_datetime_input("tomorrow evening at 6:30", chat_clock).strftime("%Y-%m-%dT%H:%M:%SZ") == "2026-12-16T13:00:00Z"
    assert resolve_datetime_input("2026-12-16T10:00:00", chat_clock).strftime("%Y-%m-%dT%H:%M:%SZ") == "2026-12-16T04:30:00Z"
    assert resolve_datetime_input("2026-12-16T04:30:00Z", chat_clock).strftime("%Y-%m-%dT%H:%M:%SZ") == "2026-12-16T04:30:00Z"
    assert resolve_datetime_input("in 2 hours", chat_clock).strftime("%Y-%m-%dT%H:%M:%SZ") == "2026-12-15T18:12:44Z"
    with pytest.raises(DateOnlyValueError):
        resolve_datetime_input("tomorrow", chat_clock)
    assert resolve_datetime_input("tomorrow", chat_clock, date_only_time=time(9, 0)).strftime("%Y-%m-%dT%H:%M:%SZ") == "2026-12-16T03:30:00Z"
    with pytest.raises(ValueError):
        resolve_datetime_input("tomorrow at 25:00", chat_clock)

    # IST/UTC midnight rollover: 2026-12-15T20:00:00Z is already 2026-12-16 01:30 IST
    roll_clock = Clock(fixed=datetime(2026, 12, 15, 20, 0, 0, tzinfo=timezone.utc), tz="Asia/Kolkata")
    assert resolve_date_input("today", roll_clock) == "2026-12-16"
    assert resolve_date_input("tomorrow", roll_clock) == "2026-12-17"

    # 2. ACT-11 resolves "Malabar Beverages" / "Malabar Beverages delivery", "Dock 1", and "tomorrow at 10:00 AM"
    p11 = prepare_preview(
        conn, chat_clock, "conv-dt", "corr-dt1", "ACT-11",
        {"delivery_id": "Malabar Beverages", "dock_id": "DOCK-1", "start_at": "tomorrow at 10:00 AM", "duration_min": 60},
    )
    assert p11["status"] == "ready", p11
    assert p11["preview"]["payload"]["dock_id"] == "DOCK-1"
    assert p11["preview"]["payload"]["start_at"] == "2026-12-16T04:30:00Z"
    assert p11["preview"]["payload"]["end_at"] == "2026-12-16T05:30:00Z"
    decide_preview(conn, chat_clock, p11["preview"]["preview_id"], "reject", p11["preview"]["content_hash"], "corr-dt1")

    # Friendly dock label ("Dock 1"), noisy delivery query ("Malabar Beverages delivery"), and date-only ("tomorrow")
    p11_date_only = prepare_preview(
        conn, chat_clock, "conv-dt", "corr-dt2", "ACT-11",
        {"delivery_id": "Malabar Beverages delivery", "dock_id": "Dock 1", "start_at": "tomorrow", "duration_min": 60},
    )
    assert p11_date_only["status"] == "ready", p11_date_only
    assert p11_date_only["preview"]["payload"]["dock_id"] == "DOCK-1"
    assert p11_date_only["preview"]["payload"]["start_at"].startswith("2026-12-16T")
    decide_preview(conn, chat_clock, p11_date_only["preview"]["preview_id"], "reject", p11_date_only["preview"]["content_hash"], "corr-dt2")

    # Outside hours and unparseable times return clean invalid responses instead of exceptions
    bad_hours = prepare_preview(
        conn, chat_clock, "conv-dt", "corr-dt3", "ACT-11",
        {"delivery_id": "Malabar Beverages", "dock_id": "DOCK-1", "start_at": "tomorrow at 11:00 PM"},
    )
    assert bad_hours["status"] == "invalid" and "operating hours" in bad_hours["reason"]
    bad_fmt = prepare_preview(
        conn, chat_clock, "conv-dt", "corr-dt4", "ACT-11",
        {"delivery_id": "Malabar Beverages", "dock_id": "DOCK-1", "start_at": "whenever works"},
    )
    assert bad_fmt["status"] == "invalid"

    # 3. ACT-24, ACT-16 due_at, ACT-27 work_date, and ACT-30 report_date also resolve relative dates cleanly
    packed_ord = conn.execute("SELECT order_id FROM erp_order WHERE status='PACKED' LIMIT 1").fetchone()[0]
    p24 = prepare_preview(
        conn, chat_clock, "conv-dt", "corr-dt5", "ACT-24",
        {"order_id": packed_ord, "dock_id": "Outbound Dock 3", "start_at": "tomorrow at 2:30 PM", "duration_min": 30},
    )
    assert p24["status"] == "ready", p24
    assert p24["preview"]["payload"]["dock_id"] == "DOCK-3"
    assert p24["preview"]["payload"]["start_at"] == "2026-12-16T09:00:00Z"
    assert p24["preview"]["payload"]["end_at"] == "2026-12-16T09:30:00Z"
    decide_preview(conn, chat_clock, p24["preview"]["preview_id"], "reject", p24["preview"]["content_hash"], "corr-dt5")

    p16 = prepare_preview(conn, chat_clock, "conv-dt", "corr-dt6", "ACT-16", {"sku_id": "SKU-1008", "due_at": "tomorrow at 9:00 AM"})
    assert p16["status"] == "ready" and p16["preview"]["payload"]["due_at"] == "2026-12-16T03:30:00Z"
    decide_preview(conn, chat_clock, p16["preview"]["preview_id"], "reject", p16["preview"]["content_hash"], "corr-dt6")

    p27 = prepare_preview(conn, chat_clock, "conv-dt", "corr-dt7", "ACT-27", {"mode": "COVERAGE", "work_date": "tomorrow", "shift_code": "MORNING", "skill": "PICKING", "headcount": 1})
    assert p27["status"] == "ready" and p27["preview"]["payload"]["work_date"] == "2026-12-16"
    decide_preview(conn, chat_clock, p27["preview"]["preview_id"], "reject", p27["preview"]["content_hash"], "corr-dt7")

    p30 = prepare_preview(conn, chat_clock, "conv-dt", "corr-dt8", "ACT-30", {"report_date": "yesterday"})
    assert p30["status"] == "ready" and p30["preview"]["payload"]["report_date"] == "2026-12-14"
    decide_preview(conn, chat_clock, p30["preview"]["preview_id"], "reject", p30["preview"]["content_hash"], "corr-dt8")


def test_reassign_staff_discovery_generic_hints_and_customer_id_resolution(conn):
    tue_night = Clock(fixed=datetime(2026, 12, 15, 17, 46, tzinfo=timezone.utc), tz="Asia/Kolkata")
    seed_database(conn, tue_night, days=21, profile="demo", rng_seed=42)

    # 1. Reassigning TSK-000008 (Ravi Chauhan PUTAWAY) to off-shift Meera excludes current owner from alternatives
    #    and surfaces qualified FORKLIFT staff on other shifts/tomorrow instead of an empty list.
    p_meera = prepare_preview(
        conn, tue_night, "conv-r1", "corr-r1", "ACT-27",
        {"mode": "REASSIGN", "from_owner": "Ravi Chauhan", "new_owner": "Meera Kulkarni"},
    )
    assert p_meera["status"] == "invalid"
    assert p_meera["alternatives"] == []
    other_names = {s["full_name"] for s in p_meera["other_shift_staff"]}
    assert {"Karan Mehta", "Ravi Naik", "Meera Kulkarni"} <= other_names
    assert "Ravi Chauhan" not in other_names

    # 2. Generic staff hint ("someone") or omitted new_owner auto-resolves (and surfaces other_shift_staff when none on that shift)
    p_someone = prepare_preview(
        conn, tue_night, "conv-r1", "corr-r2", "ACT-27",
        {"mode": "REASSIGN", "from_owner": "Ravi Chauhan", "new_owner": "someone"},
    )
    assert p_someone["status"] == "invalid"
    assert "Karan Mehta" in p_someone["reason"]
    assert p_someone["other_shift_staff"]

    # 3. ACT-29 UPDATE rejects empty no-op updates and generic staff hints instead of silently keeping current owner
    p_noop = prepare_preview(conn, tue_night, "conv-r1", "corr-r3", "ACT-29", {"entity_ref": "TSK-000008", "operation": "UPDATE"})
    assert p_noop["status"] == "invalid"
    p_gen29 = prepare_preview(
        conn, tue_night, "conv-r1", "corr-r4", "ACT-29",
        {"entity_ref": "TSK-000008", "operation": "UPDATE", "new_owner": "anyone"},
    )
    assert p_gen29["status"] == "invalid"

    # 4. When another eligible FORKLIFT staff member IS on shift, ACT-27 with "anyone" or omitted new_owner auto-picks them
    conn.execute("UPDATE hr_roster SET status='ON_SHIFT' WHERE staff_id='EMP-10' AND work_date='2026-12-15'")
    p_auto = prepare_preview(
        conn, tue_night, "conv-r1", "corr-r5", "ACT-27",
        {"mode": "REASSIGN", "from_owner": "Ravi Chauhan", "new_owner": "anyone"},
    )
    assert p_auto["status"] == "ready", p_auto
    assert p_auto["preview"]["payload"]["new_owner"] == "EMP-10"
    decide_preview(conn, tue_night, p_auto["preview"]["preview_id"], "reject", p_auto["preview"]["content_hash"], "corr-r5")

    # 5. Customer IDs ("CUS-04", "CUS-09") resolve matching PACKED / LOADED orders cleanly in ACT-24 / ACT-25
    p24 = prepare_preview(
        conn, tue_night, "conv-r1", "corr-r6", "ACT-24",
        {"order_id": "CUS-04", "dock_id": "DOCK-3", "carrier_id": "Swift Haul Logistics", "start_at": "tomorrow at 10:00 AM"},
    )
    assert p24["status"] == "ready", p24
    decide_preview(conn, tue_night, p24["preview"]["preview_id"], "reject", p24["preview"]["content_hash"], "corr-r6")

    p25 = prepare_preview(
        conn, tue_night, "conv-r1", "corr-r7", "ACT-25",
        {"order_id": "CUS-09", "carrier_id": "Swift Haul Logistics", "reference_no": "HOV-REF-9001"},
    )
    assert p25["status"] == "ready", p25
    decide_preview(conn, tue_night, p25["preview"]["preview_id"], "reject", p25["preview"]["content_hash"], "corr-r7")


def test_act30_rejects_supplier_params_and_ext01_batch_handles_missing_email(conn):
    day_clock = Clock(fixed=datetime(2026, 12, 16, 8, 47, tzinfo=timezone.utc), tz="Asia/Kolkata")
    seed_database(conn, day_clock, days=21, profile="demo", rng_seed=42)

    # 1. ACT-30 must refuse external-comms / supplier params instead of defaulting to today's daily summary
    bad_30 = prepare_preview(
        conn, day_clock, "conv-ext", "corr-e1", "ACT-30",
        {"delivery_id": "Deccan Pharma Distributors", "note": "Contact supplier for updated ETA"},
    )
    assert bad_30["status"] == "invalid"
    assert bad_30.get("wrong_action") is True
    assert "EXT-01" in bad_30["reason"]

    bad_30_sup = prepare_preview(
        conn, day_clock, "conv-ext", "corr-e2", "ACT-30",
        {"recipient_id": "Deccan Pharma Distributors"},
    )
    assert bad_30_sup["status"] == "invalid"
    assert "EXT-01" in bad_30_sup["reason"]

    # 2. BATCH must reject misrouted ACT-30 alongside ACT-12 instead of dropping 3 supplier actions into warnings
    bad_batch = prepare_preview(
        conn, day_clock, "conv-ext", "corr-e3", "BATCH",
        {
            "actions": [
                {"action_code": "ACT-12", "params": {"delivery_id": "Konkan Dairy Co-op"}},
                {"action_code": "ACT-30", "params": {"delivery_id": "Deccan Pharma Distributors", "note": "Updated ETA"}},
            ]
        },
    )
    assert bad_batch["status"] == "invalid"
    assert "EXT-01" in bad_batch["reason"]

    # 3. EXT-01 token-matches "aarav care" -> SUP-06 missing-email error (not "not found") and supports delivery_id/note aliases
    no_email = prepare_preview(conn, day_clock, "conv-ext", "corr-e4", "EXT-01", {"target_id": "aarav care"})
    assert no_email["status"] == "invalid"
    assert "Aarav Personal Care" in no_email["reason"] and "no email" in no_email["reason"].lower()

    alias_ok = prepare_preview(
        conn, day_clock, "conv-ext", "corr-e5", "EXT-01",
        {"delivery_id": "pharma distributors", "note": "Please share updated arrival time."},
    )
    assert alias_ok["status"] == "ready", alias_ok
    assert alias_ok["preview"]["payload"]["recipient_id"] == "SUP-03"
    assert alias_ok["preview"]["payload"]["draft_note"] == "Please share updated arrival time."
    decide_preview(conn, day_clock, alias_ok["preview"]["preview_id"], "reject", alias_ok["preview"]["content_hash"], "corr-e5")

    # 4. Combined BATCH with ACT-12 + 3 supplier EXT-01s prepares valid messages and warns on SUP-06 (no email)
    good_batch = prepare_preview(
        conn, day_clock, "conv-ext", "corr-e6", "BATCH",
        {
            "actions": [
                {"action_code": "ACT-12", "params": {"delivery_id": "Konkan Dairy Co-op"}},
                {"action_code": "EXT-01", "params": {"target_id": "Deccan Pharma Distributors", "draft_note": "Updated ETA?"}},
                {"action_code": "EXT-01", "params": {"target_id": "Sahyadri Foods Pvt Ltd", "draft_note": "Updated ETA?"}},
                {"action_code": "EXT-01", "params": {"target_id": "aarav care", "draft_note": "Updated ETA?"}},
            ]
        },
    )
    assert good_batch["status"] == "ready", good_batch
    acts = good_batch["preview"]["payload"]["actions"]
    assert [a["action_code"] for a in acts] == ["ACT-12", "EXT-01", "EXT-01"]
    assert {a["params"]["recipient_id"] for a in acts[1:]} == {"SUP-03", "SUP-01"}
    assert any("Aarav Personal Care" in w and "no email" in w.lower() for w in good_batch["preview"]["warnings"])
    decide_preview(conn, day_clock, good_batch["preview"]["preview_id"], "reject", good_batch["preview"]["content_hash"], "corr-e6")

    # 5. Legitimate ACT-30 daily summary with empty params still works
    ok_30 = prepare_preview(conn, day_clock, "conv-ext", "corr-e7", "ACT-30", {})
    assert ok_30["status"] == "ready", ok_30
    decide_preview(conn, day_clock, ok_30["preview"]["preview_id"], "reject", ok_30["preview"]["content_hash"], "corr-e7")

    # 6. Chat-provided email overrides are refused across single and batch previews (DB stays unchanged)
    bad_ext_email = prepare_preview(
        conn, day_clock, "conv-ext", "corr-e8", "EXT-01",
        {"target_id": "Aarav Personal Care", "recipient_id": "krishna@123.com"},
    )
    assert bad_ext_email["status"] == "invalid"
    assert "chat-provided email" in bad_ext_email["reason"].lower()

    bad_act14_email = prepare_preview(
        conn, day_clock, "conv-ext", "corr-e9", "ACT-14",
        {"target_id": "Aarav Personal Care", "email": "krishna@123.com"},
    )
    assert bad_act14_email["status"] == "invalid"
    assert "chat-provided email" in bad_act14_email["reason"].lower()

    bad_batch_email = prepare_preview(
        conn, day_clock, "conv-ext", "corr-e10", "BATCH",
        {
            "actions": [
                {"action_code": "EXT-01", "params": {"target_id": "Deccan Pharma Distributors"}},
                {"action_code": "EXT-01", "params": {"target_id": "Aarav Personal Care", "recipient_id": "krishna@123.com"}},
            ]
        },
    )
    assert bad_batch_email["status"] == "invalid"
    assert "chat-provided email" in bad_batch_email["reason"].lower()

    # Email mentioned inside prose draft_note is still permitted for contacts with verified DB email
    ok_note_email = prepare_preview(
        conn, day_clock, "conv-ext", "corr-e11", "EXT-01",
        {"target_id": "Deccan Pharma Distributors", "draft_note": "Reply to dockdesk@example.com with ETA."},
    )
    assert ok_note_email["status"] == "ready", ok_note_email
    decide_preview(conn, day_clock, ok_note_email["preview"]["preview_id"], "reject", ok_note_email["preview"]["content_hash"], "corr-e11")
    assert conn.execute("SELECT email FROM tms_contact WHERE contact_id='SUP-06'").fetchone()[0] is None


def test_act11_rejects_arrived_delivery_and_act12_conflict_guides_reassignment(conn):
    day_clock = Clock(fixed=datetime(2026, 12, 16, 11, 0, tzinfo=timezone.utc), tz="Asia/Kolkata")
    seed_database(conn, day_clock, days=21, profile="demo", rng_seed=42)

    arrived = conn.execute("SELECT delivery_id FROM tms_delivery WHERE status='ARRIVED' LIMIT 1").fetchone()[0]
    p11_arr = prepare_preview(conn, day_clock, "conv-arr", "corr-arr1", "ACT-11", {"delivery_id": arrived, "reschedule": True})
    assert p11_arr["status"] == "invalid"
    assert "ARRIVED" in p11_arr["reason"]

    # When supplier has both ARRIVED and SCHEDULED deliveries, ACT-11 (reschedule=True) picks the SCHEDULED one
    p11_sup = prepare_preview(conn, day_clock, "conv-arr", "corr-arr2", "ACT-11", {"delivery_id": "Konkan Dairy Co-op", "reschedule": True})
    assert p11_sup["status"] == "ready"
    assert p11_sup["preview"]["payload"]["delivery_id"] != arrived
    decide_preview(conn, day_clock, p11_sup["preview"]["preview_id"], "reject", p11_sup["preview"]["content_hash"], "corr-arr2")

    # Open unloading task conflict explains existing assignee and ACT-27/ACT-29 next steps
    if not conn.execute("SELECT 1 FROM task_task WHERE task_type='UNLOADING_RECEIPT' AND target_key=? AND status='OPEN'", (arrived,)).fetchone():
        conn.execute(
            "INSERT INTO task_task VALUES ('TSK-000888','UNLOADING_RECEIPT','Unload','EMP-09','NORMAL','2026-12-16T12:00:00Z','OPEN',40,?,?,NULL,'MANAGER','2026-12-16T08:00:00Z',NULL)",
            (arrived, arrived),
        )
    p12_dup = prepare_preview(conn, day_clock, "conv-arr", "corr-arr3", "ACT-12", {"delivery_id": arrived})
    assert p12_dup["status"] == "conflict"
    assert "ACT-27" in p12_dup["reason"] and "ACT-29" in p12_dup["reason"]
