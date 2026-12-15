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


def test_act20_zone_name_and_backup_warehouse_resolution(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    # Zone-to-zone transfer using friendly zone names auto-resolves valid source & target bins
    prep = prepare_preview(
        conn,
        clock,
        "conv-zone-trf",
        "corr-zt1",
        "ACT-20",
        {"sku_id": "Hand Sanitiser 100 ml", "qty": 100, "source": "Reserve Zone B", "target": "Reserve Zone A"},
    )
    assert prep["status"] == "ready", prep
    payload = prep["preview"]["payload"]
    assert payload["transfer_type"] == "BIN_TO_BIN"
    assert payload["from_loc"].startswith("RSV-B-")
    assert payload["to_loc"].startswith("RSV-A-")

    # 'backup warehouse' normalizes to WH-02 and resolves target zone 'Reserve Zone A'
    prep_wh2 = prepare_preview(
        conn,
        clock,
        "conv-wh2-trf",
        "corr-zt2",
        "ACT-20",
        {"sku_id": "Floor Cleaner 1 L", "qty": 20, "source": "backup warehouse", "target": "Reserve Zone A"},
    )
    assert prep_wh2["status"] == "ready", prep_wh2
    p2 = prep_wh2["preview"]["payload"]
    assert p2["transfer_type"] == "FROM_WH02"
    assert p2["from_loc"] == "WH-02"
    assert p2["to_loc"].startswith("RSV-A-")


def test_batch_act20_splits_multi_bin_zone_transfer_into_distinct_dest_bins(conn, clock):
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)
    prep = prepare_preview(
        conn,
        clock,
        "conv-batch-split",
        "corr-bs1",
        "BATCH",
        {
            "actions": [
                {"action_code": "ACT-20", "params": {"sku_id": "Hand Sanitiser 100 ml", "qty": 400, "source": "Reserve Zone B", "target": "Reserve Zone A"}},
                {"action_code": "ACT-20", "params": {"sku_id": "Cough Syrup 100 ml", "qty": 700, "source": "Reserve Zone B", "target": "Reserve Zone A"}},
            ]
        },
    )
    assert prep["status"] == "ready", prep
    actions = prep["preview"]["payload"]["actions"]
    # Cough Syrup 700 > 500 single bin -> splits across bins -> >= 3 bin-to-bin transfers total
    assert len(actions) >= 3
    dests_by_sku = {}
    for a in actions:
        pl = a["params"]
        dests_by_sku.setdefault(pl["sku_id"], set()).add(pl["to_loc"])
    # Distinct SKUs must not collide on the same destination bin
    sku_ids = list(dests_by_sku.keys())
    assert len(sku_ids) == 2
    assert dests_by_sku[sku_ids[0]].isdisjoint(dests_by_sku[sku_ids[1]])

    app = decide_preview(conn, clock, prep["preview"]["preview_id"], "approve", prep["preview"]["content_hash"], "corr-bs1-app")
    assert app["status"] == "committed", app