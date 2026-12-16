"""Deterministic read-only insights (INS-01..INS-10), REC checks, and allowlisted record lookups."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

from app.clock import Clock
from app.db import apply_clock
from app.domain import (
    PRIORITY_RANK,
    eligible_stock_rows,
    get_committed_outgoing,
    get_settings_map,
    ist_day_bounds_utc,
    parse_iso,
    resolve_date_input,
    resolve_staff_candidates,
    setting_float,
    setting_int,
    shift_for_instant,
    to_ist,
)


def _envelope(
    capability: str,
    clock: Clock,
    period: dict,
    items: list[dict],
    metrics: dict,
    missing: list[str],
    rule_description: str,
    source_refs: list[str],
    recommendations: list[dict],
    status: str | None = None,
) -> dict:
    if status is None:
        if missing and not items and not metrics:
            status = "missing_data"
        elif missing:
            status = "missing_data"
        elif not items:
            status = "empty"
        else:
            status = "ok"
    return {
        "status": status,
        "capability": capability,
        "as_of": clock.now_iso(),
        "business_date": clock.business_date(),
        "period": period,
        "items": items,
        "metrics": metrics,
        "missing": missing,
        "rule_description": rule_description,
        "source_refs": source_refs,
        "recommendations": recommendations[:3],
    }


def ins_01_inbound_status(
    conn: sqlite3.Connection, clock: Clock, target_date: str | None = None, status_filter: str | None = None
) -> dict:
    apply_clock(conn, clock)
    now_utc = clock.now()
    if target_date:
        try:
            today_str = resolve_date_input(target_date, clock)
        except ValueError as exc:
            return _envelope(
                "INS-01", clock, {"date": str(target_date)}, [], {}, [str(exc)],
                "Due today = expected on target IST date and not RECEIVED/CANCELLED.",
                ["tms_delivery"], [], status="missing_data",
            )
    else:
        today_str = clock.business_date()
    day_start, day_end = ist_day_bounds_utc(today_str)

    rows = conn.execute(
        "SELECT d.delivery_id, d.po_id, d.supplier_id, c.name AS supplier_name, d.expected_at, d.status, "
        "d.arrived_at, d.received_at, a.apt_id, a.dock_id "
        "FROM tms_delivery d JOIN tms_contact c ON c.contact_id=d.supplier_id "
        "LEFT JOIN tms_appointment a ON a.delivery_id=d.delivery_id AND a.status='BOOKED' "
        "WHERE d.status NOT IN ('RECEIVED','CANCELLED') "
        "ORDER BY CASE WHEN d.expected_at IS NULL THEN 1 ELSE 0 END, d.expected_at ASC, d.delivery_id ASC"
    ).fetchall()

    lines_by_dlv: dict[str, list[dict]] = {}
    for l in conn.execute("SELECT delivery_id, line_no, sku_id, expected_qty, received_qty FROM tms_delivery_line"):
        lines_by_dlv.setdefault(l["delivery_id"], []).append({
            "line_no": l["line_no"],
            "sku_id": l["sku_id"],
            "expected_qty": l["expected_qty"],
            "received_qty": l["received_qty"],
        })
    open_unload_by_dlv = {
        t["target_key"]: t["task_id"]
        for t in conn.execute(
            "SELECT target_key, task_id FROM task_task WHERE task_type='UNLOADING_RECEIPT' AND status IN ('OPEN','IN_PROGRESS','BLOCKED')"
        )
        if t["target_key"]
    }

    items, missing_eta = [], []
    due_today_cnt = overdue_cnt = 0

    for r in rows:
        if status_filter and r["status"] != status_filter.upper():
            continue
        exp = r["expected_at"]
        if exp is None:
            missing_eta.append(f"{r['delivery_id']} ({r['supplier_name']}): missing expected_at")
            continue
        exp_dt = parse_iso(exp)
        is_overdue = exp_dt < now_utc
        is_due_today = day_start <= exp < day_end
        if not (is_overdue or is_due_today):
            continue
        if is_due_today:
            due_today_cnt += 1
        if is_overdue:
            overdue_cnt += 1
        hours_late = round(max(0.0, (now_utc - exp_dt).total_seconds() / 3600.0), 2) if is_overdue else 0.0
        if is_overdue:
            overdue_class = "ARRIVED_WAITING" if r["status"] in ("ARRIVED", "UNLOADING") else "NOT_ARRIVED"
        else:
            overdue_class = "DUE_TODAY"

        lines = lines_by_dlv.get(r["delivery_id"], [])
        items.append({
            "delivery_id": r["delivery_id"],
            "po_id": r["po_id"],
            "supplier_id": r["supplier_id"],
            "supplier_name": r["supplier_name"],
            "expected_at": exp,
            "status": r["status"],
            "overdue": is_overdue,
            "hours_late": hours_late,
            "overdue_class": overdue_class,
            "appointment_id": r["apt_id"],
            "dock_id": r["dock_id"],
            "open_unloading_task_id": open_unload_by_dlv.get(r["delivery_id"]),
            "lines": lines,
        })

    recs = []
    for it in items:
        if it["overdue_class"] == "ARRIVED_WAITING" and not it["open_unloading_task_id"]:
            recs.append({
                "action_code": "ACT-12",
                "target": it["delivery_id"],
                "reason": f"{it['delivery_id']} arrived and is waiting {it['hours_late']}h without an unloading task.",
            })
        elif it["overdue_class"] == "NOT_ARRIVED":
            recs.append({
                "action_code": "ACT-11 / EXT-01",
                "target": it["delivery_id"],
                "reason": f"{it['delivery_id']} ({it['supplier_name']}) is {it['hours_late']}h late and has not arrived; reschedule dock (ACT-11) or message contact (EXT-01).",
            })
        elif it["status"] == "PARTIAL":
            recs.append({
                "action_code": "ACT-13",
                "target": it["delivery_id"],
                "reason": f"{it['delivery_id']} is PARTIAL; verify/record receipt discrepancy if open lines remain.",
            })

    return _envelope(
        "INS-01",
        clock,
        {"date": today_str},
        items,
        {"due_today": due_today_cnt, "overdue": overdue_cnt, "total_listed": len(items), "missing_eta_count": len(missing_eta)},
        missing_eta,
        "Due today = expected on current IST date and not RECEIVED/CANCELLED; Overdue = expected_at < as_of (including earlier days); PARTIAL stays due; missing expected_at listed separately.",
        ["tms_delivery", "tms_appointment", "erp_purchase_order"],
        recs,
        status=("missing_data" if missing_eta and not items else ("empty" if not items else "ok")),
    )


def ins_02_daily_plan_comparison(conn: sqlite3.Connection, clock: Clock, target_date: str | None = None) -> dict:
    apply_clock(conn, clock)
    if target_date is None:
        target_date = (date.fromisoformat(clock.business_date()) - timedelta(days=1)).isoformat()
    else:
        try:
            target_date = resolve_date_input(target_date, clock)
        except ValueError as exc:
            return _envelope(
                "INS-02", clock, {"date": str(target_date)}, [], {}, [str(exc)],
                "Compares completed RECEIPT/DISPATCH actuals on IST business date vs erp_daily_plan.",
                ["erp_daily_plan", "wms_movement", "erp_order"], [], status="missing_data",
            )
    day_start, day_end = ist_day_bounds_utc(target_date)

    plans = {
        r["kind"]: int(r["planned_units"])
        for r in conn.execute("SELECT kind, planned_units FROM erp_daily_plan WHERE plan_date=?", (target_date,))
    }

    recv_actual = int(conn.execute(
        "SELECT COALESCE(SUM(qty),0) FROM wms_movement WHERE movement_type='RECEIPT' AND created_at>=? AND created_at<?",
        (day_start, day_end),
    ).fetchone()[0])

    disp_actual = int(conn.execute(
        "SELECT COALESCE(SUM(l.qty),0) FROM erp_order o JOIN erp_order_line l ON l.order_id=o.order_id "
        "WHERE o.status='DISPATCHED' AND o.dispatched_at>=? AND o.dispatched_at<?",
        (day_start, day_end),
    ).fetchone()[0])

    missing = []
    items = []
    for kind, actual in [("RECEIVING", recv_actual), ("DISPATCH", disp_actual)]:
        plan = plans.get(kind)
        if plan is None:
            missing.append(f"No {kind} daily plan row for {target_date}.")
            variance = None
            pct = None
        else:
            variance = actual - plan
            pct = round(100.0 * variance / plan, 1) if plan > 0 else None
            if plan == 0:
                missing.append(f"{kind} plan for {target_date} is 0; percentage variance omitted.")
        items.append({"kind": kind, "plan": plan, "actual": actual, "variance": variance, "variance_pct": pct})

    carried_orders = [
        dict(r)
        for r in conn.execute(
            "SELECT o.order_id, o.priority, o.status, o.cutoff_at, SUM(l.qty) AS units "
            "FROM erp_order o JOIN erp_order_line l ON l.order_id=o.order_id "
            "WHERE o.status NOT IN ('DISPATCHED','CANCELLED') AND o.cutoff_at IS NOT NULL AND o.cutoff_at<? "
            "GROUP BY o.order_id ORDER BY units DESC LIMIT 5",
            (day_end,),
        )
    ]
    open_dlvs = [
        dict(r)
        for r in conn.execute(
            "SELECT d.delivery_id, d.status, d.expected_at, SUM(l.expected_qty - COALESCE(l.received_qty,0)) AS pending_units "
            "FROM tms_delivery d JOIN tms_delivery_line l ON l.delivery_id=d.delivery_id "
            "WHERE d.status NOT IN ('RECEIVED','CANCELLED') AND d.expected_at IS NOT NULL AND d.expected_at<? "
            "GROUP BY d.delivery_id ORDER BY pending_units DESC LIMIT 5",
            (day_end,),
        )
    ]

    recs = []
    if carried_orders:
        recs.append({"action_code": "ACT-21 / ACT-22", "target": carried_orders[0]["order_id"], "reason": "Prioritise/pick carried-over orders contributing to dispatch miss."})
    if open_dlvs:
        recs.append({"action_code": "ACT-11 / ACT-13", "target": open_dlvs[0]["delivery_id"], "reason": "Follow up or record discrepancy on unreceived deliveries."})

    return _envelope(
        "INS-02",
        clock,
        {"date": target_date},
        items,
        {"receiving_actual": recv_actual, "dispatch_actual": disp_actual, "carried_over_orders": carried_orders, "pending_deliveries": open_dlvs},
        missing,
        "Compares actual RECEIPT movements and DISPATCHED order units on the IST calendar date against erp_daily_plan; missing plans and zero-plan percentages are never invented.",
        ["erp_daily_plan", "wms_movement", "erp_order"],
        recs,
        status=("missing_data" if missing else "ok"),
    )


def ins_03_order_risk(
    conn: sqlite3.Connection, clock: Clock, horizon_hours: float | None = None, at_risk_only: bool = True
) -> dict:
    apply_clock(conn, clock)
    settings = get_settings_map(conn)
    horizon = horizon_hours if horizon_hours is not None else setting_float(settings, "order_risk_hours", 4.0)
    now_utc = clock.now()
    horizon_end = now_utc + timedelta(hours=horizon)
    today_str = clock.business_date()

    # Pool usable stock per SKU, protecting ACTIVE pick commitments and excluding WH-02/disposal outgoing claims
    raw_usable = {r["sku_id"]: int(r["usable"]) for r in conn.execute("SELECT sku_id, usable FROM v_sku_stock")}
    picked_by_order_line: dict[tuple[str, int], int] = {}
    picked_by_sku: dict[str, int] = {}
    for r in conn.execute("SELECT order_id, line_no, sku_id, qty FROM wms_pick_commitment WHERE status='ACTIVE'"):
        key = (r["order_id"], int(r["line_no"]))
        picked_by_order_line[key] = picked_by_order_line.get(key, 0) + int(r["qty"])
        picked_by_sku[r["sku_id"]] = picked_by_sku.get(r["sku_id"], 0) + int(r["qty"])

    outgoing_wh2_disp: dict[str, int] = {}
    for r in conn.execute(
        "SELECT sku_id, qty FROM v_commitment WHERE kind IN ('TRANSFER','DISPOSAL') AND to_loc='WH-02' OR kind='DISPOSAL'"
    ):
        outgoing_wh2_disp[r["sku_id"]] = outgoing_wh2_disp.get(r["sku_id"], 0) + int(r["qty"])

    pool = {
        sku: max(0, raw_usable.get(sku, 0) - picked_by_sku.get(sku, 0) - outgoing_wh2_disp.get(sku, 0))
        for sku in raw_usable
    }

    orders = conn.execute(
        "SELECT o.order_id, o.customer_id, c.name AS customer_name, o.created_at, o.cutoff_at, o.priority, o.status "
        "FROM erp_order o JOIN erp_customer c ON c.customer_id=o.customer_id "
        "WHERE o.status NOT IN ('DISPATCHED','CANCELLED')"
    ).fetchall()

    # Deterministic priority -> earliest cutoff (nulls last) -> order_id
    sorted_orders = sorted(
        orders,
        key=lambda o: (
            PRIORITY_RANK.get(o["priority"], 9),
            0 if o["cutoff_at"] is not None else 1,
            o["cutoff_at"] or "",
            o["order_id"],
        ),
    )

    slots = {
        r["order_id"]: r["dsp_id"]
        for r in conn.execute("SELECT order_id, dsp_id FROM tms_dispatch_slot WHERE status='BOOKED'")
    }
    open_pick_tasks = {
        r["linked_ref"]: r["task_id"]
        for r in conn.execute("SELECT linked_ref, task_id FROM task_task WHERE task_type='PICK' AND status IN ('OPEN','IN_PROGRESS','BLOCKED')")
        if r["linked_ref"]
    }
    on_shift_today = {
        r["shift_code"]
        for r in conn.execute("SELECT DISTINCT shift_code FROM hr_roster WHERE work_date=? AND status='ON_SHIFT'", (today_str,))
    }

    order_lines_map: dict[str, list[sqlite3.Row]] = {}
    for l in conn.execute(
        "SELECT l.order_id, l.line_no, l.sku_id, s.name AS sku_name, l.qty "
        "FROM erp_order_line l LEFT JOIN wms_sku s ON s.sku_id=l.sku_id "
        "ORDER BY l.order_id, l.line_no"
    ):
        order_lines_map.setdefault(l["order_id"], []).append(l)

    items, missing = [], []
    for o in sorted_orders:
        oid = o["order_id"]
        lines = order_lines_map.get(oid, [])
        line_details = []
        short_reasons = []
        for l in lines:
            lno, sku, sname, qty = int(l["line_no"]), l["sku_id"], (l["sku_name"] or l["sku_id"]), int(l["qty"])
            picked = picked_by_order_line.get((oid, lno), 0)
            rem = max(0, qty - picked)
            take = min(rem, pool.get(sku, 0))
            pool[sku] = max(0, pool.get(sku, 0) - take)
            shortfall = rem - take
            line_details.append({"line_no": lno, "sku_id": sku, "sku_name": sname, "ordered_qty": qty, "picked_committed": picked, "provisional_alloc": take, "shortfall": shortfall})
            if shortfall > 0:
                short_reasons.append(f"{sname} short {shortfall} (needs {rem} unpicked, {take} provisionally available)")

        reasons = []
        hours_left = None
        if o["cutoff_at"] is None:
            missing.append(f"{oid}: cutoff_at missing (cutoff risk not assessed).")
        else:
            cdt = parse_iso(o["cutoff_at"])
            hours_left = round((cdt - now_utc).total_seconds() / 3600.0, 2)
            if cdt < now_utc:
                reasons.append("PAST_CUTOFF")
            elif cdt <= horizon_end and o["status"] not in ("PACKED", "LOADED"):
                reasons.append("DUE_SOON_NOT_PACKED")
            if cdt <= horizon_end and oid not in slots:
                reasons.append("NO_DISPATCH_SLOT")
            # Check staffed shift window remaining before cutoff for orders not yet LOADED
            if o["status"] not in ("LOADED",) and cdt >= now_utc:
                c_ist = to_ist(cdt)
                sh = shift_for_instant(cdt)
                if c_ist.date().isoformat() == today_str:
                    # If cutoff is after 22:00 or falls in a shift with no ON_SHIFT staff (and current shift is past/unstaffed)
                    if sh is None:
                        reasons.append("NO_STAFFED_SHIFT_BEFORE_CUTOFF")
                    else:
                        if sh[1] not in on_shift_today:
                            reasons.append("NO_STAFFED_SHIFT_BEFORE_CUTOFF")

        if short_reasons:
            reasons.append("SHORT_STOCK")

        if at_risk_only and not reasons:
            continue

        items.append({
            "order_id": oid,
            "customer_id": o["customer_id"],
            "customer_name": o["customer_name"],
            "priority": o["priority"],
            "status": o["status"],
            "cutoff_at": o["cutoff_at"],
            "hours_left": hours_left,
            "slot_id": slots.get(oid),
            "open_pick_task_id": open_pick_tasks.get(oid),
            "risk_reasons": reasons,
            "short_stock_details": short_reasons,
            "lines": line_details,
        })

    recs = []
    for it in items:
        if "SHORT_STOCK" in it["risk_reasons"]:
            recs.append({"action_code": "ACT-16 / ACT-20", "target": it["order_id"], "reason": f"{it['order_id']} has short stock ({'; '.join(it['short_stock_details'])})."})
        elif it["status"] == "OPEN" and not it["open_pick_task_id"]:
            recs.append({"action_code": "ACT-21", "target": it["order_id"], "reason": f"{it['order_id']} ({it['priority']}) needs a picking task."})
        elif it["status"] == "PICKED":
            recs.append({"action_code": "ACT-23", "target": it["order_id"], "reason": f"{it['order_id']} is PICKED and due in {it['hours_left']}h; assign packing."})
        elif it["status"] == "PACKED" and not it["slot_id"]:
            recs.append({"action_code": "ACT-24", "target": it["order_id"], "reason": f"{it['order_id']} is PACKED with no dispatch slot."})

    return _envelope(
        "INS-03",
        clock,
        {"horizon_hours": horizon},
        items,
        {"at_risk_count": len(items), "unassessed_cutoff_count": len(missing)},
        missing,
        "Ranks open orders by priority -> cutoff -> order_id protecting ACTIVE pick commitments first; flags past cutoff, <horizon not packed, short stock, no slot, and no staffed shift.",
        ["erp_order", "erp_order_line", "v_sku_stock", "wms_pick_commitment", "tms_dispatch_slot", "hr_roster"],
        recs,
        status=("missing_data" if missing and not items else ("empty" if not items else "ok")),
    )


def ins_04_sku_and_pick_bin_stock(
    conn: sqlite3.Connection, clock: Clock, sku_id: str | None = None, low_only: bool = True
) -> dict:
    apply_clock(conn, clock)
    sql = "SELECT * FROM v_sku_stock"
    params: tuple = ()
    if sku_id:
        sql += " WHERE sku_id=?"
        params = (sku_id,)
    sql += " ORDER BY available ASC, sku_id ASC"
    sku_rows = conn.execute(sql, params).fetchall()

    # Open replenishments & transfers (shown beside figures, not double-subtracted)
    open_replen_by_bin: dict[str, int] = {}
    open_replen_task: dict[str, str] = {}
    for r in conn.execute(
        "SELECT t.task_id, l.to_loc, SUM(l.qty) AS qty FROM task_task t JOIN task_line l ON l.task_id=t.task_id "
        "WHERE t.task_type='REPLENISH' AND t.status IN ('OPEN','IN_PROGRESS','BLOCKED') GROUP BY t.task_id, l.to_loc"
    ):
        open_replen_by_bin[r["to_loc"]] = open_replen_by_bin.get(r["to_loc"], 0) + int(r["qty"])
        open_replen_task[r["to_loc"]] = r["task_id"]

    open_trf_by_sku: dict[str, int] = {}
    for r in conn.execute("SELECT sku_id, SUM(qty) AS qty FROM wms_transfer_request WHERE status='PENDING' GROUP BY sku_id"):
        open_trf_by_sku[r["sku_id"]] = int(r["qty"])

    wh2_map = {r["sku_id"]: int(r["qty"]) for r in conn.execute("SELECT sku_id, qty FROM wms_wh2_stock")}
    pick_bins = {r["sku_id"]: dict(r) for r in conn.execute("SELECT * FROM v_pick_bin_status")}

    open_qc_by_sku: dict[str, list[dict]] = {}
    for q in conn.execute(
        "SELECT b.sku_id, t.task_id, t.status, s.full_name AS assigned_to "
        "FROM task_task t JOIN wms_batch b ON b.batch_id=t.linked_ref "
        "LEFT JOIN hr_staff s ON s.staff_id=t.owner_id "
        "WHERE t.task_type='QUALITY_INSPECTION' AND t.status IN ('OPEN','IN_PROGRESS','BLOCKED')"
    ):
        open_qc_by_sku.setdefault(q["sku_id"], []).append({
            "task_id": q["task_id"],
            "status": q["status"],
            "assigned_to": q["assigned_to"],
        })

    items, missing = [], []
    for r in sku_rows:
        sid = r["sku_id"]
        pb = pick_bins.get(sid)
        pb_low = bool(pb and pb["min_units"] is not None and pb["usable_qty"] < pb["min_units"])
        is_low_sku = bool(r["is_low"])
        if r["min_level"] is None:
            missing.append(f"{sid} ({r['name']}): min_level not set (checked for stock-out <= 0 only).")
        if low_only and not (is_low_sku or pb_low):
            continue

        shortfall = 0
        if r["available"] <= 0:
            shortfall = max(1, (r["min_level"] or 0) - r["available"]) if r["min_level"] is not None else abs(r["available"])
        elif r["min_level"] is not None and r["available"] < r["min_level"]:
            shortfall = r["min_level"] - r["available"]

        pb_info = None
        if pb:
            pb_id = pb["bin_id"]
            open_r = open_replen_by_bin.get(pb_id, 0)
            pb_info = {
                "bin_id": pb_id,
                "usable_qty": int(pb["usable_qty"]),
                "min_units": pb["min_units"],
                "capacity_units": int(pb["capacity_units"]),
                "usable_reserve_qty": int(pb["usable_reserve_qty"]),
                "open_replenishment_qty": open_r,
                "open_replenishment_task_id": open_replen_task.get(pb_id),
                "is_low": pb_low,
                "suggested_replenish_qty": max(0, min(int(pb["usable_reserve_qty"]), int(pb["capacity_units"]) - int(pb["usable_qty"]) - open_r)),
            }

        open_qc_info = open_qc_by_sku.get(sid, [])

        items.append({
            "sku_id": sid,
            "name": r["name"],
            "on_hand": int(r["on_hand"]),
            "usable": int(r["usable"]),
            "expired": int(r["expired"]),
            "quarantined": int(r["quarantined"]),
            "damaged": int(r["damaged"]),
            "return_pending": int(r["return_pending"]),
            "on_hold": int(r["on_hold"]),
            "staged": int(r["staged"]),
            "reserved": int(r["reserved"]),
            "available": int(r["available"]),
            "min_level": r["min_level"],
            "shortfall": shortfall,
            "is_low_sku": is_low_sku,
            "wh2_qty": wh2_map.get(sid, 0),
            "open_transfer_qty": open_trf_by_sku.get(sid, 0),
            "open_qc_tasks": open_qc_info,
            "pick_bin": pb_info,
        })

    # Build deterministic REC candidates (REC-1, REC-5, REC-6)
    recs = []
    forklift = resolve_staff_candidates(conn, clock, required_skill="FORKLIFT")
    best_op = forklift.get("staff")
    for it in items:
        pb = it.get("pick_bin")
        if not pb or not pb["is_low"]:
            continue
        if pb["open_replenishment_task_id"]:
            continue  # REC-5: skip if open replenishment already exists
        if pb["usable_reserve_qty"] > 0 and pb["suggested_replenish_qty"] > 0 and best_op:
            rsv_rows = eligible_stock_rows(conn, it["sku_id"], zone_types=("RESERVE",), prefer_pick_first=False)
            src_bin = rsv_rows[0]["bin_id"] if rsv_rows else "RESERVE"
            recs.append({
                "action_code": "ACT-16",
                "target": pb["bin_id"],
                "sku_id": it["sku_id"],
                "source_bin": src_bin,
                "suggested_qty": pb["suggested_replenish_qty"],
                "suggested_operator": best_op["full_name"],
                "reason": f"Pick bin {pb['bin_id']} ({it['name']}) is at {pb['usable_qty']}/{pb['min_units']} min; reserve {src_bin} has {pb['usable_reserve_qty']} usable and {best_op['full_name']} has {best_op['capacity_hours'] - best_op['committed_hours']:.1f}h free.",
            })
        elif it["wh2_qty"] > 0:
            recs.append({
                "action_code": "ACT-20",
                "target": it["sku_id"],
                "reason": f"No reserve stock in WH-01 for {it['name']}; WH-02 holds {it['wh2_qty']} units (transfer via ACT-20 if non-perishable).",
            })
        else:
            recs.append({
                "action_code": "SUPPLIER_DELIVERY",
                "target": it["sku_id"],
                "reason": f"No reserve or WH-02 stock for {it['name']}; requires supplier purchase/delivery.",
            })

    return _envelope(
        "INS-04",
        clock,
        {"date": clock.business_date()},
        items,
        {"flagged_count": len(items), "low_pick_bins": sum(1 for i in items if i["pick_bin"] and i["pick_bin"]["is_low"])},
        missing,
        "available = usable - open_order_demand; SKU flagged when available <= 0 or < min_level; pick bin flagged when usable_qty < min_units.",
        ["v_sku_stock", "v_pick_bin_status", "v_commitment", "wms_wh2_stock"],
        recs,
    )


def _zone_free_usable_by_sku(
    conn: sqlite3.Connection, zone_code: str, sku_ids: list[str]
) -> dict[str, tuple[int, list[dict]]]:
    """Return {sku_id: (total_free_usable_qty, per_bin_rows)} in zone_code via eligible_stock_rows."""
    out: dict[str, tuple[int, list[dict]]] = {}
    for sid in sku_ids:
        rows = [r for r in eligible_stock_rows(conn, sid) if r["zone_code"] == zone_code]
        out[sid] = (sum(int(r["free_qty"]) for r in rows), rows)
    return out


def ins_05_zone_capacity(conn: sqlite3.Connection, clock: Clock, zone_code: str | None = None, near_full_only: bool = True) -> dict:
    apply_clock(conn, clock)
    settings = get_settings_map(conn)
    threshold = setting_float(settings, "near_full_pct", 85.0)
    slow_days = setting_int(settings, "slow_days", 14)
    slow_cutoff_iso = (clock.now() - timedelta(days=slow_days)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    resolved_zone = _resolve_zone_code(conn, zone_code) if zone_code else None
    rows = conn.execute("SELECT * FROM v_zone_fill ORDER BY fill_pct DESC, zone_code ASC").fetchall()

    sellable_items, emptier_zones, held_zones, missing = [], [], [], []
    for r in rows:
        cap = int(r["capacity_units"] or 0)
        if cap <= 0:
            missing.append(f"Zone {r['zone_code']} has zero/unknown capacity.")
            continue
        entry = {
            "zone_code": r["zone_code"],
            "zone_type": r["zone_type"],
            "units": int(r["units"]),
            "capacity_units": cap,
            "fill_pct": float(r["fill_pct"]),
            "bins_occupied": int(r["bins_occupied"]),
            "bins_total": int(r["bins_total"]),
            "free_units": cap - int(r["units"]),
            "near_full": float(r["fill_pct"]) >= threshold,
        }
        if r["counts_in_fullness"] == 1:
            if resolved_zone and r["zone_code"] != resolved_zone:
                if not entry["near_full"]:
                    emptier_zones.append(entry)
                continue
            if not near_full_only or entry["near_full"]:
                sellable_items.append(entry)
            else:
                emptier_zones.append(entry)
        else:
            if not resolved_zone or r["zone_code"] == resolved_zone:
                held_zones.append(entry)

    last_picks = {
        r["sku_id"]: r["last_pick"]
        for r in conn.execute("SELECT sku_id, MAX(picked_at) AS last_pick FROM wms_pick_line GROUP BY sku_id")
    }
    picks_14d = {
        r["sku_id"]: int(r["picked_qty"] or 0)
        for r in conn.execute(
            "SELECT sku_id, SUM(qty) AS picked_qty FROM wms_pick_line WHERE picked_at >= ? GROUP BY sku_id",
            (slow_cutoff_iso,),
        )
    }

    emptier_reserve = [z for z in emptier_zones if z["zone_type"] == "RESERVE"]
    recs = []
    for z in sellable_items:
        if z["near_full"]:
            sku_rows = conn.execute(
                "SELECT d.sku_id, s.name AS sku_name, COUNT(DISTINCT d.bin_id) AS zone_bins, SUM(d.qty) AS zone_qty "
                "FROM v_stock_detail d JOIN wms_sku s ON s.sku_id=d.sku_id "
                "WHERE d.zone_code=? GROUP BY d.sku_id, s.name",
                (z["zone_code"],),
            ).fetchall()
            free_map = _zone_free_usable_by_sku(conn, z["zone_code"], [sr["sku_id"] for sr in sku_rows])
            zone_skus = []
            for sr in sku_rows:
                sid = sr["sku_id"]
                free_qty, free_rows = free_map.get(sid, (0, []))
                on_hand = int(sr["zone_qty"])
                zone_skus.append({
                    "sku_id": sid,
                    "sku_name": sr["sku_name"],
                    "zone_bins": int(sr["zone_bins"]),
                    "zone_qty": on_hand,
                    "free_usable_qty": free_qty,
                    "reserved_qty": max(0, on_hand - free_qty),
                    "free_by_bin": [
                        {"bin_id": r["bin_id"], "batch_id": r["batch_id"], "free_qty": int(r["free_qty"])}
                        for r in free_rows
                    ],
                    "picked_14d": picks_14d.get(sid, 0),
                    "last_pick": last_picks.get(sid),
                    "is_slow_moving": (last_picks.get(sid) is None or last_picks[sid] < slow_cutoff_iso),
                })
            zone_skus.sort(key=lambda x: (not x["is_slow_moving"], -x["free_usable_qty"], -x["zone_qty"], x["picked_14d"], x["sku_id"]))
            z["top_relocation_candidates"] = zone_skus[:5]
            slow_cands = [c for c in zone_skus if c["is_slow_moving"] and c["free_usable_qty"] > 0]
            movable_cands = [c for c in zone_skus if c["free_usable_qty"] > 0]

            if emptier_reserve:
                best = min(emptier_reserve, key=lambda x: x["fill_pct"])
                target_hint = f"{best['zone_code']} ({best['fill_pct']}% full, {best['free_units']} free units)"
            else:
                target_hint = "an emptier reserve bin or WH-02"

            def _fmt_cand(c: dict) -> str:
                if c["free_usable_qty"] < c["zone_qty"]:
                    return f"{c['sku_name']} ({c['free_usable_qty']} free usable of {c['zone_qty']} on-hand)"
                return f"{c['sku_name']} ({c['free_usable_qty']} units)"

            if slow_cands:
                cand_txt = ", ".join(_fmt_cand(c) for c in slow_cands[:3])
                reason = f"Zone {z['zone_code']} is at {z['fill_pct']}% ({z['units']}/{z['capacity_units']}); move slow-moving stock ({cand_txt}) to {target_hint}."
            elif movable_cands:
                cand_txt = ", ".join(_fmt_cand(c) for c in movable_cands[:3])
                reason = (
                    f"Zone {z['zone_code']} is at {z['fill_pct']}% ({z['units']}/{z['capacity_units']}); "
                    f"no items have been idle >{slow_days}d, so relocate highest-space/lowest-velocity stock ({cand_txt}) to {target_hint}."
                )
            else:
                reason = f"Zone {z['zone_code']} is at {z['fill_pct']}% ({z['units']}/{z['capacity_units']}); consider relieving space into {target_hint}."

            recs.append({
                "action_code": "ACT-20",
                "target": z["zone_code"],
                "reason": reason,
            })

    qtn_status = []
    for qr in conn.execute(
        "SELECT b.batch_id, s.name AS sku_name, SUM(st.qty) AS qty, "
        "t.task_id AS open_qc_task, hr.full_name AS assigned_to "
        "FROM wms_stock st "
        "JOIN wms_bin bn ON bn.bin_id=st.bin_id "
        "JOIN wms_zone z ON z.zone_code=bn.zone_code "
        "JOIN wms_batch b ON b.batch_id=st.batch_id "
        "JOIN wms_sku s ON s.sku_id=b.sku_id "
        "LEFT JOIN task_task t ON t.task_type='QUALITY_INSPECTION' AND t.linked_ref=b.batch_id AND t.status IN ('OPEN','IN_PROGRESS','BLOCKED') "
        "LEFT JOIN hr_staff hr ON hr.staff_id=t.owner_id "
        "WHERE z.zone_type='QUARANTINE' AND st.qty>0 "
        "GROUP BY b.batch_id, s.name, t.task_id, hr.full_name "
        "ORDER BY s.name"
    ):
        qtn_status.append({
            "sku_name": qr["sku_name"],
            "qty": int(qr["qty"]),
            "qc_already_assigned": bool(qr["open_qc_task"]),
            "assigned_to": qr["assigned_to"],
        })

    return _envelope(
        "INS-05",
        clock,
        {"threshold_pct": threshold},
        sellable_items,
        {"near_full_count": sum(1 for x in sellable_items if x["near_full"]), "emptier_zones": emptier_zones, "held_zones": held_zones, "quarantine_qc_status": qtn_status},
        missing,
        f"Only PICK and RESERVE zones count toward storage fullness (flagged >= {threshold}%); held/staging zones are listed separately.",
        ["v_zone_fill", "task_task"],
        recs,
    )


def ins_06_stock_age_expiry(
    conn: sqlite3.Connection,
    clock: Clock,
    sku_id: str | None = None,
    bin_id: str | None = None,
    zone_code: str | None = None,
) -> dict:
    apply_clock(conn, clock)
    settings = get_settings_map(conn)
    ageing_days = setting_int(settings, "ageing_days", 60)
    slow_days = setting_int(settings, "slow_days", 14)
    near_exp_days = setting_int(settings, "near_expiry_days", 30)

    today_d = date.fromisoformat(clock.business_date())
    slow_cutoff_iso = (clock.now() - timedelta(days=slow_days)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    resolved_sku = _resolve_sku_id_for_lookup(conn, sku_id) if sku_id else None
    resolved_zone = _resolve_zone_code(conn, zone_code) if zone_code else None
    resolved_bin = bin_id
    if bin_id and not resolved_zone:
        exact_bin = conn.execute("SELECT 1 FROM wms_bin WHERE bin_id=?", (bin_id,)).fetchone()
        if not exact_bin:
            maybe_zone = _resolve_zone_code(conn, bin_id)
            if maybe_zone:
                resolved_zone = maybe_zone
                resolved_bin = None

    last_picks = {
        r["sku_id"]: r["last_pick"]
        for r in conn.execute("SELECT sku_id, MAX(picked_at) AS last_pick FROM wms_pick_line GROUP BY sku_id")
    }
    picks_14d = {
        r["sku_id"]: int(r["picked_qty"] or 0)
        for r in conn.execute(
            "SELECT sku_id, SUM(qty) AS picked_qty FROM wms_pick_line WHERE picked_at >= ? GROUP BY sku_id",
            (slow_cutoff_iso,),
        )
    }

    sql = (
        "SELECT d.bin_id, d.batch_id, d.sku_id, k.name AS sku_name, k.is_perishable, "
        "d.qty, d.received_date, d.expiry_date, d.zone_code, d.zone_type, d.stock_status "
        "FROM v_stock_detail d JOIN wms_sku k ON k.sku_id=d.sku_id WHERE 1=1"
    )
    params: list = []
    if resolved_sku:
        sql += " AND d.sku_id=?"
        params.append(resolved_sku)
    if resolved_bin:
        sql += " AND d.bin_id=?"
        params.append(resolved_bin)
    if resolved_zone:
        sql += " AND d.zone_code=?"
        params.append(resolved_zone)
    sql += " ORDER BY d.expiry_date ASC NULLS LAST, d.received_date ASC NULLS FIRST, d.batch_id ASC"

    items, expired_list, missing = [], [], []
    scoped_rows = conn.execute(sql, params).fetchall()
    for r in scoped_rows:
        flags = []
        age_days = None
        if r["received_date"] is None:
            missing.append(f"{r['batch_id']} ({r['bin_id']}): missing received_date (ageing not assessed).")
        else:
            age_days = (today_d - date.fromisoformat(r["received_date"])).days
            if age_days > ageing_days:
                flags.append("AGEING")

        days_left = None
        if r["is_perishable"] == 1:
            if r["expiry_date"] is None:
                missing.append(f"{r['batch_id']} ({r['sku_id']}): perishable batch missing expiry_date (held).")
            else:
                days_left = (date.fromisoformat(r["expiry_date"]) - today_d).days
                if days_left < 0:
                    flags.append("EXPIRED")
                elif days_left <= near_exp_days:
                    flags.append("NEAR_EXPIRY")

        lp = last_picks.get(r["sku_id"])
        if lp is None or lp < slow_cutoff_iso:
            flags.append("SLOW_MOVING")

        if not flags:
            continue

        entry = {
            "sku_id": r["sku_id"],
            "sku_name": r["sku_name"],
            "batch_id": r["batch_id"],
            "bin_id": r["bin_id"],
            "zone_code": r["zone_code"],
            "qty": int(r["qty"]),
            "received_date": r["received_date"],
            "age_days": age_days,
            "expiry_date": r["expiry_date"],
            "days_left": days_left,
            "flags": flags,
            "stock_status": r["stock_status"],
        }
        if "EXPIRED" in flags and r["zone_type"] in ("PICK", "RESERVE"):
            expired_list.append(entry)
        elif "EXPIRED" in flags:
            expired_list.append(entry)
        else:
            items.append(entry)

    recs = []
    for e in expired_list:
        if e["zone_code"] not in ("QTN", "DMG"):
            recs.append({
                "action_code": "ACT-19",
                "target": e["batch_id"],
                "bin_id": e["bin_id"],
                "reason": f"Expired batch {e['batch_id']} ({e['sku_name']}, {e['qty']} units in {e['bin_id']}) should be moved via ACT-19 disposal/quarantine.",
            })
            break
    for it in items:
        if "NEAR_EXPIRY" in it["flags"]:
            recs.append({
                "action_code": "ACT-22 / ACT-20",
                "target": it["sku_id"],
                "reason": f"Batch {it['batch_id']} ({it['sku_name']}) expires in {it['days_left']} days; prioritize open orders (ACT-22) or relocate (ACT-20).",
            })
            break

    lowest_velocity_in_scope = []
    if resolved_zone or resolved_bin:
        outgoing_map, _ = get_committed_outgoing(conn)
        by_sku: dict[str, dict] = {}
        for r in scoped_rows:
            sid = r["sku_id"]
            if sid not in by_sku:
                by_sku[sid] = {
                    "sku_id": sid,
                    "sku_name": r["sku_name"],
                    "zone_code": r["zone_code"],
                    "bins": [],
                    "qty": 0,
                    "free_usable_qty": 0,
                    "picked_14d": picks_14d.get(sid, 0),
                    "last_pick": last_picks.get(sid),
                }
            by_sku[sid]["qty"] += int(r["qty"])
            if r["stock_status"] == "AVAILABLE":
                by_sku[sid]["free_usable_qty"] += max(0, int(r["qty"]) - outgoing_map.get((r["bin_id"], r["batch_id"]), 0))
            if r["bin_id"] not in by_sku[sid]["bins"]:
                by_sku[sid]["bins"].append(r["bin_id"])
        lowest_velocity_in_scope = sorted(
            by_sku.values(), key=lambda x: (-x["free_usable_qty"], -x["qty"], x["picked_14d"], x["sku_id"])
        )[:8]

    return _envelope(
        "INS-06",
        clock,
        {"ageing_days": ageing_days, "slow_days": slow_days, "near_expiry_days": near_exp_days, "zone_code": resolved_zone},
        items,
        {
            "expired_count": len(expired_list),
            "expired_items": expired_list,
            "flagged_active_count": len(items),
            "lowest_velocity_in_scope": lowest_velocity_in_scope,
        },
        missing,
        f"Ageing > {ageing_days}d; near-expiry 0..{near_exp_days}d; expired < {clock.business_date()} (separate list); slow-moving = no picks in {slow_days}d.",
        ["v_stock_detail", "wms_pick_line"],
        recs,
        status=("ok" if (items or expired_list or lowest_velocity_in_scope) else ("missing_data" if missing else "empty")),
    )


def ins_07_count_discrepancies(
    conn: sqlite3.Connection, clock: Clock, days: int = 14, sku_id: str | None = None, bin_id: str | None = None
) -> dict:
    apply_clock(conn, clock)
    settings = get_settings_map(conn)
    recount_pct = setting_float(settings, "recount_pct", 10.0)
    cutoff_iso = (clock.now() - timedelta(days=days)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    sql = (
        "SELECT c.cnt_id, c.bin_id, c.sku_id, k.name AS sku_name, c.expected_qty, c.counted_qty, "
        "c.counted_by, s.full_name AS counter_name, c.completed_at "
        "FROM wms_count c JOIN wms_sku k ON k.sku_id=c.sku_id "
        "LEFT JOIN hr_staff s ON s.staff_id=c.counted_by "
        "WHERE c.status='COMPLETED' AND c.completed_at >= ?"
    )
    params: list = [cutoff_iso]
    if sku_id:
        sql += " AND c.sku_id=?"
        params.append(sku_id)
    if bin_id:
        sql += " AND c.bin_id=?"
        params.append(bin_id)
    sql += " ORDER BY c.completed_at DESC, c.cnt_id DESC"

    latest_per_pair: dict[tuple[str, str], sqlite3.Row] = {}
    for r in conn.execute(sql, params):
        key = (r["sku_id"], r["bin_id"])
        if key not in latest_per_pair:
            latest_per_pair[key] = r

    open_adj = {
        r["cnt_id"]: r["adj_id"]
        for r in conn.execute("SELECT cnt_id, adj_id FROM wms_adjustment_request WHERE status='PENDING'")
    }

    items = []
    for (_sku, _bin), r in latest_per_pair.items():
        exp_q = int(r["expected_qty"])
        cnt_q = int(r["counted_qty"])
        if exp_q == cnt_q:
            continue
        var = cnt_q - exp_q
        var_pct = round(100.0 * var / exp_q, 1) if exp_q > 0 else None
        needs_recount = (var_pct is None) or (abs(var_pct) >= recount_pct)
        items.append({
            "cnt_id": r["cnt_id"],
            "sku_id": r["sku_id"],
            "sku_name": r["sku_name"],
            "bin_id": r["bin_id"],
            "completed_at": r["completed_at"],
            "counted_by": r["counted_by"],
            "counter_name": r["counter_name"],
            "expected_qty": exp_q,
            "counted_qty": cnt_q,
            "variance": var,
            "variance_pct": var_pct,
            "needs_recount": needs_recount,
            "open_adjustment_id": open_adj.get(r["cnt_id"]),
        })

    items.sort(key=lambda x: abs(x["variance"]), reverse=True)
    recs = []
    for it in items:
        if it["open_adjustment_id"]:
            continue  # REC-5
        if it["needs_recount"]:
            recs.append({"action_code": "ACT-17", "target": it["bin_id"], "reason": f"{it['bin_id']} ({it['sku_name']}) variance {it['variance']} ({it['variance_pct']}%) >= {recount_pct}%; recount first."})
        else:
            recs.append({"action_code": "ACT-18", "target": it["cnt_id"], "reason": f"{it['bin_id']} ({it['sku_name']}) verified variance {it['variance']}; raise adjustment request."})

    missing = []
    if not latest_per_pair:
        missing.append(f"No completed cycle counts found in the last {days} days.")
        recs.append({"action_code": "ACT-17", "target": "WH-01", "reason": "Assign a cycle count task."})

    return _envelope(
        "INS-07",
        clock,
        {"days": days, "recount_threshold_pct": recount_pct},
        items,
        {"discrepancy_count": len(items), "completed_pairs_checked": len(latest_per_pair)},
        missing,
        f"Checks latest COMPLETED count per (SKU, bin) in last {days} days; any non-zero difference is flagged (D20); >= {recount_pct}% recommends recount.",
        ["wms_count", "wms_adjustment_request"],
        recs,
    )


def ins_08_picking_performance(
    conn: sqlite3.Connection,
    clock: Clock,
    start_date: str | None = None,
    end_date: str | None = None,
    picker_query: str | None = None,
) -> dict:
    apply_clock(conn, clock)
    if start_date is None:
        start_date = (date.fromisoformat(clock.business_date()) - timedelta(days=1)).isoformat()
    else:
        try:
            start_date = resolve_date_input(start_date, clock)
        except ValueError as exc:
            return _envelope(
                "INS-08", clock, {"start_date": str(start_date), "end_date": str(end_date or start_date)},
                [], {}, [str(exc)],
                "Team and per-picker units/hr & line accuracy vs PICK standard and prior 7-day baseline.",
                ["wms_pick_line", "task_task"], [], status="missing_data",
            )
    if end_date is None:
        end_date = start_date
    else:
        try:
            end_date = resolve_date_input(end_date, clock)
        except ValueError as exc:
            return _envelope(
                "INS-08", clock, {"start_date": start_date, "end_date": str(end_date)},
                [], {}, [str(exc)],
                "Team and per-picker units/hr & line accuracy vs PICK standard and prior 7-day baseline.",
                ["wms_pick_line", "task_task"], [], status="missing_data",
            )

    s_utc, _ = ist_day_bounds_utc(start_date)
    _, e_utc = ist_day_bounds_utc(end_date)

    prior_end = (date.fromisoformat(start_date) - timedelta(days=1)).isoformat()
    prior_start = (date.fromisoformat(start_date) - timedelta(days=7)).isoformat()
    ps_utc, _ = ist_day_bounds_utc(prior_start)
    _, pe_utc = ist_day_bounds_utc(prior_end)

    std_row = conn.execute("SELECT rate_per_hour FROM task_type_ref WHERE task_type='PICK'").fetchone()
    std_rate = float(std_row["rate_per_hour"]) if std_row else 60.0

    def _agg(u0: str, u1: str, d0: str, d1: str) -> tuple[dict[str, dict], dict]:
        picks = {}
        for r in conn.execute(
            "SELECT p.staff_id, s.full_name, SUM(p.qty) AS units, COUNT(*) AS lines_total, "
            "SUM(CASE WHEN p.is_error=0 THEN 1 ELSE 0 END) AS lines_ok "
            "FROM wms_pick_line p JOIN hr_staff s ON s.staff_id=p.staff_id "
            "WHERE p.picked_at>=? AND p.picked_at<? GROUP BY p.staff_id",
            (u0, u1),
        ):
            picks[r["staff_id"]] = {
                "staff_id": r["staff_id"],
                "full_name": r["full_name"],
                "units": int(r["units"]),
                "lines_total": int(r["lines_total"]),
                "lines_ok": int(r["lines_ok"]),
            }
        hours = {
            r["staff_id"]: float(r["hrs"])
            for r in conn.execute(
                "SELECT staff_id, SUM(hours_logged) AS hrs FROM hr_labour_log "
                "WHERE activity='PICK' AND work_date>=? AND work_date<=? GROUP BY staff_id",
                (d0, d1),
            )
        }
        all_ids = sorted(set(picks.keys()) | set(hours.keys()))
        per_picker = {}
        tot_u = tot_lines = tot_ok = 0
        tot_hrs_with_picks = 0.0
        for sid in all_ids:
            p = picks.get(sid)
            h = hours.get(sid, 0.0)
            u = p["units"] if p else 0
            lt = p["lines_total"] if p else 0
            lo = p["lines_ok"] if p else 0
            name = p["full_name"] if p else conn.execute("SELECT full_name FROM hr_staff WHERE staff_id=?", (sid,)).fetchone()["full_name"]
            rate = round(u / h, 1) if h > 0 else None
            acc = round(100.0 * lo / lt, 1) if lt > 0 else None
            per_picker[sid] = {
                "staff_id": sid,
                "full_name": name,
                "units": u,
                "hours_logged": round(h, 2),
                "units_per_hour": rate,
                "lines_total": lt,
                "lines_ok": lo,
                "accuracy_pct": acc,
            }
            tot_u += u
            tot_lines += lt
            tot_ok += lo
            tot_hrs_with_picks += h
        team = {
            "units": tot_u,
            "hours_logged": round(tot_hrs_with_picks, 2),
            "units_per_hour": round(tot_u / tot_hrs_with_picks, 1) if tot_hrs_with_picks > 0 else None,
            "lines_total": tot_lines,
            "lines_ok": tot_ok,
            "accuracy_pct": round(100.0 * tot_ok / tot_lines, 1) if tot_lines > 0 else None,
        }
        return per_picker, team

    cur_pickers, cur_team = _agg(s_utc, e_utc, start_date, end_date)
    _prior_pickers, prior_team = _agg(ps_utc, pe_utc, prior_start, prior_end)

    items, missing = [], []
    for sid, row in cur_pickers.items():
        if picker_query and picker_query.strip().lower() not in row["full_name"].lower() and picker_query.strip().lower() != sid.lower():
            continue
        if row["hours_logged"] <= 0:
            missing.append(f"{row['full_name']} ({sid}): 0 picking hours logged (rate cannot calculate).")
        if row["lines_total"] == 0:
            missing.append(f"{row['full_name']} ({sid}): 0 lines picked (accuracy omitted).")
        items.append(row)

    recs = []
    for it in items:
        if it["units_per_hour"] is not None and it["units_per_hour"] < std_rate * 0.75:
            recs.append({
                "action_code": "ACT-27 / ACT-28",
                "target": it["staff_id"],
                "reason": f"{it['full_name']} picked at {it['units_per_hour']} u/h vs standard {std_rate} u/h; check equipment (ACT-28) or reassign (ACT-27).",
            })

    return _envelope(
        "INS-08",
        clock,
        {"start_date": start_date, "end_date": end_date, "prior_7d": f"{prior_start}..{prior_end}"},
        items,
        {"team": cur_team, "prior_7d_team": prior_team, "standard_rate_per_hour": std_rate, "note": "Order mix can affect per-shift picking rates."},
        missing,
        "Units/hour = picked units / logged PICK hours; Accuracy = error-free lines / total lines; zero hours reported as cannot calculate.",
        ["wms_pick_line", "hr_labour_log", "task_type_ref"],
        recs,
    )


def ins_09_staffing_workload(
    conn: sqlite3.Connection, clock: Clock, work_date: str | None = None, shift_filter: str | None = None
) -> dict:
    apply_clock(conn, clock)
    settings = get_settings_map(conn)
    warn_pct = setting_float(settings, "warn_util_pct", 85.0)
    if work_date:
        try:
            target_date = resolve_date_input(work_date, clock)
        except ValueError as exc:
            return _envelope(
                "INS-09", clock, {"date": str(work_date)}, [], {}, [str(exc)],
                "Checks shift headcount vs minimum and capacity hours vs open task workload.",
                ["hr_roster", "task_task"], [], status="missing_data",
            )
    else:
        target_date = clock.business_date()

    rates = {r["task_type"]: float(r["rate_per_hour"]) for r in conn.execute("SELECT task_type, rate_per_hour FROM task_type_ref")}
    task_skill = {r["task_type"]: r["skill"] for r in conn.execute("SELECT task_type, skill FROM task_type_ref")}
    mins = {(r["shift_code"], r["skill"]): int(r["min_count"]) for r in conn.execute("SELECT shift_code, skill, min_count FROM hr_min_headcount")}
    avail_map = {
        (r["shift_code"], r["skill"]): (int(r["available_headcount"]), float(r["primary_hours"]))
        for r in conn.execute("SELECT shift_code, skill, available_headcount, primary_hours FROM v_shift_skill_staff WHERE work_date=?", (target_date,))
    }

    on_leave = [
        dict(r)
        for r in conn.execute(
            "SELECT r.staff_id, s.full_name, r.shift_code FROM hr_roster r JOIN hr_staff s ON s.staff_id=r.staff_id "
            "WHERE r.work_date=? AND r.status='LEAVE' ORDER BY r.shift_code, s.full_name",
            (target_date,),
        )
    ]

    # Workload from open tasks due in shift (no double-subtraction from capacity)
    workload: dict[tuple[str, str], float] = {}
    missing = []
    open_tasks = conn.execute(
        "SELECT task_id, task_type, due_at, work_units, linked_ref FROM task_task WHERE status IN ('OPEN','IN_PROGRESS','BLOCKED')"
    ).fetchall()
    tasks_by_type_ref = {(t["task_type"], t["linked_ref"]) for t in open_tasks if t["linked_ref"]}

    for t in open_tasks:
        sh = shift_for_instant(parse_iso(t["due_at"]))
        if not sh or sh[0] != target_date:
            continue
        sk = task_skill.get(t["task_type"])
        rate = rates.get(t["task_type"])
        if not sk or not rate:
            missing.append(f"Task {t['task_id']} ({t['task_type']}): missing standard rate (unmeasured).")
            continue
        key = (sh[1], sk)
        workload[key] = workload.get(key, 0.0) + float(t["work_units"]) / rate

    # Add unstarted open orders due in shift (not already covered by an open PICK/PACK task)
    for o in conn.execute(
        "SELECT o.order_id, o.cutoff_at, o.status, SUM(l.qty) AS units "
        "FROM erp_order o JOIN erp_order_line l ON l.order_id=o.order_id "
        "WHERE o.status IN ('OPEN','PICKED') AND o.cutoff_at IS NOT NULL GROUP BY o.order_id"
    ):
        sh = shift_for_instant(parse_iso(o["cutoff_at"]))
        if not sh or sh[0] != target_date:
            continue
        if o["status"] == "OPEN" and ("PICK", o["order_id"]) not in tasks_by_type_ref:
            workload[(sh[1], "PICKING")] = workload.get((sh[1], "PICKING"), 0.0) + float(o["units"]) / rates["PICK"]
        elif o["status"] == "PICKED" and ("PACK_VERIFY", o["order_id"]) not in tasks_by_type_ref:
            workload[(sh[1], "PACKING")] = workload.get((sh[1], "PACKING"), 0.0) + 1.0 / rates["PACK_VERIFY"]

    skills = [r["skill"] for r in conn.execute("SELECT skill FROM hr_skill ORDER BY skill")]
    shifts = [r["shift_code"] for r in conn.execute("SELECT shift_code FROM hr_shift ORDER BY start_time")]

    items = []
    for sc in shifts:
        if shift_filter and sc != shift_filter.upper():
            continue
        for sk in skills:
            min_req = mins.get((sc, sk), 0)
            headcnt, cap_hrs = avail_map.get((sc, sk), (0, 0.0))
            wl_hrs = round(workload.get((sc, sk), 0.0), 2)
            if min_req == 0 and headcnt == 0 and wl_hrs == 0:
                continue
            util = round(100.0 * wl_hrs / cap_hrs, 1) if cap_hrs > 0 else None
            if headcnt < min_req:
                status = "UNDERSTAFFED"
            elif wl_hrs > cap_hrs:
                status = "OVERLOADED"
            elif util is not None and util >= warn_pct:
                status = "WARNING"
            else:
                status = "OK"
            items.append({
                "shift_code": sc,
                "skill": sk,
                "available_headcount": headcnt,
                "min_headcount": min_req,
                "capacity_hours": cap_hrs,
                "workload_hours": wl_hrs,
                "utilisation_pct": util,
                "status": status,
                "overloaded": wl_hrs > cap_hrs,
            })

    recs = []
    for it in items:
        if it["status"] in ("UNDERSTAFFED", "OVERLOADED", "WARNING"):
            recs.append({
                "action_code": "ACT-27",
                "target": f"{it['shift_code']}/{it['skill']}",
                "reason": f"{it['shift_code']} {it['skill']} is {it['status']} ({it['available_headcount']}/{it['min_headcount']} staff, {it['workload_hours']}h/{it['capacity_hours']}h).",
            })

    return _envelope(
        "INS-09",
        clock,
        {"date": target_date},
        items,
        {"on_leave": on_leave, "warn_util_pct": warn_pct},
        missing,
        f"Headcount checks eligibility vs minimum; capacity counts primary-skill hours once; workload = open tasks + unstarted due orders without double counting; warning >= {warn_pct}%.",
        ["v_shift_skill_staff", "hr_min_headcount", "hr_roster", "task_task", "erp_order"],
        recs,
    )


def ins_10_operational_priorities(conn: sqlite3.Connection, clock: Clock) -> dict:
    apply_clock(conn, clock)
    now_iso = clock.now_iso()
    candidates: list[dict] = []
    missing: list[str] = []

    def add(rank_tier: int, deadline: str | None, prio: str, source: str, target_id: str, title: str, reason: str, action_code: str):
        candidates.append({
            "rank_tier": rank_tier,
            "deadline": deadline or "9999-12-31T23:59:59Z",
            "display_deadline": deadline,
            "priority_rank": PRIORITY_RANK.get(prio, 9),
            "source_insight": source,
            "target_id": target_id,
            "title": title,
            "reason": reason,
            "recommended_action": action_code,
        })

    # (1) CRITICAL or HIGH open tickets
    for t in conn.execute(
        "SELECT tkt_id, ticket_type, target_kind, target_id, severity, description, created_at "
        "FROM task_ticket WHERE status IN ('OPEN','IN_PROGRESS','ESCALATED') AND severity IN ('CRITICAL','HIGH')"
    ):
        add(1, t["created_at"], "URGENT" if t["severity"] == "CRITICAL" else "HIGH", "TICKET", t["tkt_id"],
            f"{t['severity']} {t['ticket_type']} ticket on {t['target_id']}", t["description"], "ACT-29")

    # (2) Overdue tasks
    for t in conn.execute(
        "SELECT task_id, task_type, title, priority, due_at, owner_id FROM task_task "
        "WHERE status IN ('OPEN','IN_PROGRESS','BLOCKED') AND due_at < ?", (now_iso,)
    ):
        add(2, t["due_at"], t["priority"], "OVERDUE_TASK", t["task_id"],
            f"Overdue task {t['title']}", f"Due {t['due_at']} (assigned {t['owner_id']}).", "ACT-29")

    # Run INS-01..INS-09 safely
    for name, fn in [
        ("INS-01", lambda: ins_01_inbound_status(conn, clock)),
        ("INS-03", lambda: ins_03_order_risk(conn, clock)),
        ("INS-04", lambda: ins_04_sku_and_pick_bin_stock(conn, clock)),
        ("INS-06", lambda: ins_06_stock_age_expiry(conn, clock)),
        ("INS-07", lambda: ins_07_count_discrepancies(conn, clock)),
        ("INS-09", lambda: ins_09_staffing_workload(conn, clock)),
    ]:
        try:
            res = fn()
        except Exception as exc:
            missing.append(f"{name} could not be computed: {exc}")
            continue
        if name == "INS-01":
            for d in res["items"]:
                if d["overdue"]:
                    if d["overdue_class"] == "ARRIVED_WAITING":
                        if d.get("open_unloading_task_id"):
                            act = "ACT-29 / ACT-27"
                            reason = (
                                f"{d['hours_late']}h late (ARRIVED_WAITING; unloading task "
                                f"{d['open_unloading_task_id']} already open — complete or reassign)."
                            )
                        else:
                            act = "ACT-12"
                            reason = f"{d['hours_late']}h late ({d['overdue_class']})."
                    else:
                        act = "ACT-11 / EXT-01"
                        reason = f"{d['hours_late']}h late ({d['overdue_class']})."
                    add(2, d["expected_at"], "HIGH", "INS-01", d["delivery_id"],
                        f"Overdue delivery {d['delivery_id']} ({d['supplier_name']})", reason, act)
        elif name == "INS-03":
            for o in res["items"]:
                if "PAST_CUTOFF" in o["risk_reasons"]:
                    add(2, o["cutoff_at"], o["priority"], "INS-03", o["order_id"],
                        f"Order {o['order_id']} past cutoff", ", ".join(o["risk_reasons"]), "ACT-21 / ACT-22")
                elif "SHORT_STOCK" in o["risk_reasons"]:
                    add(4, o["cutoff_at"], o["priority"], "INS-03", o["order_id"],
                        f"Order {o['order_id']} short on stock", "; ".join(o["short_stock_details"]), "ACT-16 / ACT-20")
                else:
                    add(3, o["cutoff_at"], o["priority"], "INS-03", o["order_id"],
                        f"At-risk order {o['order_id']}", ", ".join(o["risk_reasons"]), "ACT-23 / ACT-24")
        elif name == "INS-04":
            for s in res["items"]:
                if s["is_low_sku"]:
                    add(5, None, "NORMAL", "INS-04", s["sku_id"],
                        f"Low SKU {s['name']}", f"Available {s['available']} (min {s['min_level']}).", "ACT-16 / ACT-20")
        elif name == "INS-06":
            for e in res["metrics"].get("expired_items", []):
                if e["zone_code"] not in ("QTN", "DMG"):
                    add(5, e["expiry_date"], "HIGH", "INS-06", e["batch_id"],
                        f"Expired batch {e['batch_id']} in {e['bin_id']}", f"{e['qty']} units expired {e['expiry_date']}.", "ACT-19")
        elif name == "INS-07":
            for c in res["items"]:
                if not c["open_adjustment_id"]:
                    add(5, None, "NORMAL", "INS-07", c["cnt_id"],
                        f"Count variance on {c['bin_id']}", f"{c['variance']} units ({c['variance_pct']}%).", "ACT-17" if c["needs_recount"] else "ACT-18")
        elif name == "INS-09":
            for st in res["items"]:
                if st["status"] in ("UNDERSTAFFED", "OVERLOADED"):
                    add(5, None, "HIGH", "INS-09", f"{st['shift_code']}/{st['skill']}",
                        f"{st['shift_code']} {st['skill']} {st['status']}", f"{st['available_headcount']}/{st['min_headcount']} staff, {st['workload_hours']}h/{st['capacity_hours']}h.", "ACT-27")

    candidates.sort(key=lambda x: (x["rank_tier"], x["deadline"], x["priority_rank"], x["target_id"]))
    top = candidates[:7]
    recs = [{"action_code": c["recommended_action"], "target": c["target_id"], "reason": f"{c['title']}: {c['reason']}"} for c in top[:3]]

    return _envelope(
        "INS-10",
        clock,
        {"date": clock.business_date()},
        top,
        {"total_candidates": len(candidates), "returned": len(top)},
        missing,
        "Ranks: (1) CRITICAL/HIGH tickets, (2) missed deadlines (overdue deliveries, past-cutoff orders, overdue tasks), (3) at-risk orders, (4) stock-outs affecting open orders, (5) other operational risks; ties by deadline then priority.",
        ["task_ticket", "task_task", "INS-01..INS-09"],
        recs,
    )


def _resolve_zone_code(conn: sqlite3.Connection, value: str) -> str | None:
    needle = value.strip()
    if not needle:
        return None
    row = conn.execute(
        "SELECT zone_code FROM wms_zone WHERE UPPER(zone_code)=UPPER(?) OR LOWER(name)=LOWER(?)",
        (needle, needle),
    ).fetchone()
    if row:
        return row["zone_code"]
    row = conn.execute(
        "SELECT zone_code FROM wms_zone WHERE LOWER(name) LIKE ? ORDER BY zone_code ASC LIMIT 1",
        (f"%{needle.lower()}%",),
    ).fetchone()
    return row["zone_code"] if row else None


def _resolve_sku_id_for_lookup(conn: sqlite3.Connection, value: str) -> str | None:
    needle = value.strip()
    if not needle:
        return None
    row = conn.execute(
        "SELECT sku_id FROM wms_sku WHERE UPPER(sku_id)=UPPER(?) OR LOWER(name)=LOWER(?)",
        (needle, needle),
    ).fetchone()
    if row:
        return row["sku_id"]
    row = conn.execute(
        "SELECT sku_id FROM wms_sku WHERE LOWER(name) LIKE ? ORDER BY sku_id ASC LIMIT 1",
        (f"%{needle.lower()}%",),
    ).fetchone()
    return row["sku_id"] if row else None


def lookup_records(
    conn: sqlite3.Connection,
    clock: Clock,
    entity_type: str,
    ref_id: str | None = None,
    limit: int = 25,
    filters: dict | None = None,
) -> dict:
    """Safe allowlisted read-only lookup for agents to inspect any business entity or log."""
    apply_clock(conn, clock)
    queries = {
        "staff": ("SELECT s.staff_id, s.full_name, s.shift_code, s.weekly_off_dow, s.active, r.status AS today_roster, "
                  "(SELECT GROUP_CONCAT(skill) FROM (SELECT sk.skill FROM hr_staff_skill sk WHERE sk.staff_id=s.staff_id ORDER BY sk.is_primary DESC, sk.skill)) AS skills "
                  "FROM hr_staff s LEFT JOIN hr_roster r ON r.staff_id=s.staff_id AND r.work_date=? ", "s.staff_id", True),
        "sku": ("SELECT * FROM v_sku_stock ", "sku_id", False),
        "bin": (
            "SELECT v.*, s.name AS home_sku_name, z.name AS zone_name "
            "FROM v_bin_load v "
            "LEFT JOIN wms_sku s ON s.sku_id=v.home_sku_id "
            "LEFT JOIN wms_zone z ON z.zone_code=v.zone_code ",
            "v.bin_id",
            False,
        ),
        "dock": ("SELECT * FROM tms_dock ", "dock_id", False),
        "equipment": ("SELECT * FROM wms_equipment ", "equipment_id", False),
        "contact": ("SELECT * FROM tms_contact ", "contact_id", False),
        "delivery": ("SELECT d.*, c.name AS supplier_name FROM tms_delivery d JOIN tms_contact c ON c.contact_id=d.supplier_id ", "d.delivery_id", False),
        "appointment": (
            "SELECT a.*, d.po_id, c.name AS supplier_name "
            "FROM tms_appointment a "
            "LEFT JOIN tms_delivery d ON d.delivery_id=a.delivery_id "
            "LEFT JOIN tms_contact c ON c.contact_id=d.supplier_id ",
            "a.apt_id",
            False,
        ),
        "order": ("SELECT o.*, c.name AS customer_name FROM erp_order o JOIN erp_customer c ON c.customer_id=o.customer_id ", "o.order_id", False),
        "dispatch_slot": (
            "SELECT s.*, cu.name AS customer_name, ca.name AS carrier_name "
            "FROM tms_dispatch_slot s "
            "LEFT JOIN erp_order o ON o.order_id=s.order_id "
            "LEFT JOIN erp_customer cu ON cu.customer_id=o.customer_id "
            "LEFT JOIN tms_contact ca ON ca.contact_id=s.carrier_id ",
            "s.dsp_id",
            False,
        ),
        "handover": (
            "SELECT h.*, cu.name AS customer_name, ca.name AS carrier_name "
            "FROM tms_handover h "
            "LEFT JOIN erp_order o ON o.order_id=h.order_id "
            "LEFT JOIN erp_customer cu ON cu.customer_id=o.customer_id "
            "LEFT JOIN tms_contact ca ON ca.contact_id=h.carrier_id ",
            "h.hov_id",
            False,
        ),
        "task": (
            "SELECT t.*, st.full_name AS owner_name "
            "FROM task_task t "
            "LEFT JOIN hr_staff st ON st.staff_id=t.owner_id ",
            "t.task_id",
            False,
        ),
        "ticket": (
            "SELECT tk.*, st.full_name AS owner_name "
            "FROM task_ticket tk "
            "LEFT JOIN hr_staff st ON st.staff_id=tk.owner_id ",
            "tk.tkt_id",
            False,
        ),
        "count": (
            "SELECT c.*, sk.name AS sku_name, st.full_name AS counter_name "
            "FROM wms_count c "
            "LEFT JOIN wms_sku sk ON sk.sku_id=c.sku_id "
            "LEFT JOIN hr_staff st ON st.staff_id=c.counted_by ",
            "c.cnt_id",
            False,
        ),
        "discrepancy": (
            "SELECT ds.*, d.po_id, c.name AS supplier_name "
            "FROM wms_discrepancy ds "
            "LEFT JOIN tms_delivery d ON d.delivery_id=ds.delivery_id "
            "LEFT JOIN tms_contact c ON c.contact_id=d.supplier_id ",
            "ds.dsc_id",
            False,
        ),
        "adjustment": (
            "SELECT adj.*, sk.name AS sku_name, z.name AS zone_name "
            "FROM wms_adjustment_request adj "
            "LEFT JOIN wms_sku sk ON sk.sku_id=adj.sku_id "
            "LEFT JOIN wms_bin b ON b.bin_id=adj.bin_id "
            "LEFT JOIN wms_zone z ON z.zone_code=b.zone_code ",
            "adj.adj_id",
            False,
        ),
        "disposal": (
            "SELECT q.*, sk.name AS sku_name, z.name AS zone_name "
            "FROM wms_disposal_request q "
            "LEFT JOIN wms_sku sk ON sk.sku_id=q.sku_id "
            "LEFT JOIN wms_bin b ON b.bin_id=q.bin_id "
            "LEFT JOIN wms_zone z ON z.zone_code=b.zone_code ",
            "q.qdr_id",
            False,
        ),
        "transfer": (
            "SELECT tr.*, sk.name AS sku_name "
            "FROM wms_transfer_request tr "
            "LEFT JOIN wms_sku sk ON sk.sku_id=tr.sku_id ",
            "tr.trf_id",
            False,
        ),
        "coverage": ("SELECT * FROM hr_coverage_request ", "cov_id", False),
        "return": (
            "SELECT r.*, sk.name AS sku_name, cu.name AS customer_name "
            "FROM wms_return r "
            "LEFT JOIN wms_sku sk ON sk.sku_id=r.sku_id "
            "LEFT JOIN erp_order o ON o.order_id=r.order_id "
            "LEFT JOIN erp_customer cu ON cu.customer_id=o.customer_id ",
            "r.rtn_id",
            False,
        ),
        "batch": ("SELECT * FROM wms_batch ", "batch_id", False),
        "history": ("SELECT * FROM task_history ", "entity_ref", False),
        "outbox": ("SELECT * FROM task_outbox ", "msg_id", False),
        "audit": ("SELECT * FROM sys_audit ", "correlation_id", False),
    }
    key = entity_type.strip().lower()
    if key not in queries:
        return {"status": "error", "error": f"Unsupported entity_type '{entity_type}'. Allowed: {sorted(queries)}"}

    base_sql, id_col, needs_date = queries[key]
    params: list = [clock.business_date()] if needs_date else []
    row_limit = max(1, min(int(limit), 100))
    where_clauses: list[str] = []
    flt = {k: v for k, v in (filters or {}).items() if v is not None and v != ""}

    if ref_id:
        where_clauses.append(f"{id_col}=?")
        params.append(ref_id)

    if key == "sku" and flt.get("zone_code"):
        z_code = _resolve_zone_code(conn, str(flt["zone_code"]))
        if not z_code:
            return {"status": "empty", "entity_type": key, "count": 0, "records": []}
        zone_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT s.*, z.zone_code, COUNT(DISTINCT z.bin_id) AS zone_bins, "
                "SUM(z.qty) AS zone_qty, MIN(z.received_date) AS oldest_received_date "
                "FROM v_stock_detail z "
                "JOIN v_sku_stock s ON s.sku_id = z.sku_id "
                "WHERE z.zone_code = ? "
                "GROUP BY z.sku_id "
                "ORDER BY zone_qty DESC, oldest_received_date ASC, s.sku_id ASC "
                "LIMIT ?",
                (z_code, max(row_limit, 50)),
            ).fetchall()
        ]
        free_map = _zone_free_usable_by_sku(conn, z_code, [r["sku_id"] for r in zone_rows])
        for r in zone_rows:
            free_qty, free_rows = free_map.get(r["sku_id"], (0, []))
            r["free_usable_qty"] = free_qty
            r["free_by_bin"] = [
                {"bin_id": fr["bin_id"], "batch_id": fr["batch_id"], "free_qty": int(fr["free_qty"])}
                for fr in free_rows
            ]
        return {"status": "ok" if zone_rows else "empty", "entity_type": key, "count": len(zone_rows), "records": zone_rows}

    if key == "bin":
        if flt.get("zone_code"):
            z_code = _resolve_zone_code(conn, str(flt["zone_code"]))
            if not z_code:
                return {"status": "empty", "entity_type": key, "count": 0, "records": []}
            where_clauses.append("l.zone_code=?")
            params.append(z_code)
            row_limit = max(row_limit, 50)
        if flt.get("sku_id"):
            s_id = _resolve_sku_id_for_lookup(conn, str(flt["sku_id"]))
            if not s_id:
                return {"status": "empty", "entity_type": key, "count": 0, "records": []}
            where_clauses.append(
                "(l.home_sku_id=? OR EXISTS ("
                "SELECT 1 FROM wms_stock st JOIN wms_batch bt ON bt.batch_id=st.batch_id "
                "WHERE st.bin_id=l.bin_id AND st.qty>0 AND bt.sku_id=?))"
            )
            params.extend([s_id, s_id])
            row_limit = max(row_limit, 50)
        if flt.get("empty_only") is True:
            where_clauses.append("l.units=0")
            row_limit = max(row_limit, 50)
    else:
        if flt.get("sku_id") and key in {"batch", "transfer", "adjustment", "disposal", "count", "return", "task"}:
            s_id = _resolve_sku_id_for_lookup(conn, str(flt["sku_id"]))
            if not s_id:
                return {"status": "empty", "entity_type": key, "count": 0, "records": []}
            if key == "task":
                where_clauses.append(
                    "(t.linked_ref IN (SELECT batch_id FROM wms_batch WHERE sku_id=?) "
                    "OR t.linked_ref IN (SELECT bin_id FROM wms_bin WHERE home_sku_id=?) "
                    "OR t.task_id IN (SELECT task_id FROM task_line WHERE sku_id=?) "
                    "OR t.linked_ref IN (SELECT order_id FROM erp_order_line WHERE sku_id=?))"
                )
                params.extend([s_id, s_id, s_id, s_id])
            else:
                where_clauses.append("sku_id=?")
                params.append(s_id)
        if flt.get("status") and key in {"order", "delivery", "task", "ticket", "transfer", "adjustment", "disposal", "count", "coverage"}:
            statuses = [tok.strip().upper() for tok in str(flt["status"]).split(",") if tok.strip()]
            col = "t.status" if key == "task" else "status"
            if len(statuses) == 1:
                where_clauses.append(f"{col}=?")
                params.append(statuses[0])
            elif statuses:
                ph = ",".join("?" * len(statuses))
                where_clauses.append(f"{col} IN ({ph})")
                params.extend(statuses)

    sql = base_sql
    if where_clauses:
        sql += "WHERE " + " AND ".join(where_clauses) + " "
    order_dir = "ASC" if key == "bin" and flt else "DESC"
    sql += f"ORDER BY {id_col} {order_dir} LIMIT ?"
    params.append(row_limit)
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

    # Fuzzy / cross-key fallback when exact ID match returns nothing for common search entities
    if ref_id and not rows and not flt:
        needle = ref_id.strip()
        like_pat = f"%{needle.lower()}%"
        if key == "bin":
            z_code = _resolve_zone_code(conn, needle)
            if z_code:
                rows = [
                    dict(r)
                    for r in conn.execute(
                        base_sql + "WHERE l.zone_code=? ORDER BY l.bin_id ASC LIMIT ?",
                        (z_code, max(row_limit, 50)),
                    ).fetchall()
                ]
        elif key == "sku":
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM v_sku_stock WHERE LOWER(name) LIKE ? ORDER BY sku_id ASC LIMIT ?",
                    (like_pat, row_limit),
                ).fetchall()
            ]
        elif key == "batch":
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT b.* FROM wms_batch b LEFT JOIN v_sku_stock s ON s.sku_id=b.sku_id "
                    "WHERE UPPER(b.sku_id)=UPPER(?) OR LOWER(s.name) LIKE ? "
                    "ORDER BY b.batch_id DESC LIMIT ?",
                    (needle, like_pat, row_limit),
                ).fetchall()
            ]
        elif key == "staff":
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT s.staff_id, s.full_name, s.shift_code, s.weekly_off_dow, s.active, r.status AS today_roster, "
                    "(SELECT GROUP_CONCAT(skill) FROM (SELECT sk.skill FROM hr_staff_skill sk WHERE sk.staff_id=s.staff_id ORDER BY sk.is_primary DESC, sk.skill)) AS skills "
                    "FROM hr_staff s LEFT JOIN hr_roster r ON r.staff_id=s.staff_id AND r.work_date=? "
                    "WHERE LOWER(s.full_name) LIKE ? ORDER BY s.staff_id ASC LIMIT ?",
                    (clock.business_date(), like_pat, row_limit),
                ).fetchall()
            ]
        elif key == "contact":
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM tms_contact WHERE LOWER(name) LIKE ? ORDER BY contact_id ASC LIMIT ?",
                    (like_pat, row_limit),
                ).fetchall()
            ]
        elif key == "delivery":
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT d.*, c.name AS supplier_name "
                    "FROM tms_delivery d JOIN tms_contact c ON c.contact_id=d.supplier_id "
                    "WHERE LOWER(c.name) LIKE ? OR UPPER(d.po_id)=UPPER(?) OR UPPER(d.supplier_id)=UPPER(?) "
                    "ORDER BY d.delivery_id DESC LIMIT ?",
                    (like_pat, needle, needle, row_limit),
                ).fetchall()
            ]
        elif key == "order":
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT o.*, c.name AS customer_name "
                    "FROM erp_order o JOIN erp_customer c ON c.customer_id=o.customer_id "
                    "WHERE LOWER(c.name) LIKE ? OR UPPER(o.customer_id)=UPPER(?) "
                    "ORDER BY o.order_id DESC LIMIT ?",
                    (like_pat, needle, row_limit),
                ).fetchall()
            ]
        elif key == "bin":
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT v.*, s.batch_id, bt.sku_id AS stock_sku_id, k.name AS sku_name, s.qty AS batch_qty "
                    "FROM v_bin_load v "
                    "LEFT JOIN wms_stock s ON s.bin_id=v.bin_id AND s.qty>0 "
                    "LEFT JOIN wms_batch bt ON bt.batch_id=s.batch_id "
                    "LEFT JOIN wms_sku k ON k.sku_id=COALESCE(bt.sku_id, v.home_sku_id) "
                    "WHERE UPPER(v.home_sku_id)=UPPER(?) OR UPPER(s.batch_id)=UPPER(?) "
                    "OR UPPER(bt.sku_id)=UPPER(?) OR LOWER(k.name) LIKE ? "
                    "ORDER BY v.bin_id ASC LIMIT ?",
                    (needle, needle, needle, like_pat, row_limit),
                ).fetchall()
            ]

    # Enrich child lines when looking up a single record
    if ref_id and len(rows) == 1:
        matched_id = rows[0][id_col.split(".")[-1]]
        if key == "order":
            rows[0]["lines"] = [dict(l) for l in conn.execute("SELECT * FROM erp_order_line WHERE order_id=?", (matched_id,))]
            rows[0]["commitments"] = [dict(c) for c in conn.execute("SELECT * FROM wms_pick_commitment WHERE order_id=?", (matched_id,))]
        elif key == "delivery":
            rows[0]["lines"] = [dict(l) for l in conn.execute("SELECT * FROM tms_delivery_line WHERE delivery_id=?", (matched_id,))]
        elif key == "task":
            rows[0]["lines"] = [dict(l) for l in conn.execute("SELECT * FROM task_line WHERE task_id=?", (matched_id,))]
        elif key == "adjustment":
            rows[0]["lines"] = [dict(l) for l in conn.execute("SELECT * FROM wms_adjustment_line WHERE adj_id=?", (matched_id,))]
        elif key == "audit" and rows[0].get("detail_json"):
            rows[0]["detail"] = json.loads(rows[0]["detail_json"])

    return {"status": "ok" if rows else "empty", "entity_type": key, "count": len(rows), "records": rows}