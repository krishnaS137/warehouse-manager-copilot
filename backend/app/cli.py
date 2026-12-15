"""CLI for seed, reset, and worldsim external warehouse events."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.clock import Clock
from app.config import load_settings
from app.db import apply_clock, connect, next_id, reset_db, transaction
from app.seed import seed_database, verify_seed

IST = ZoneInfo("Asia/Kolkata")


def _clock_for_date(date_text: str | None, settings_override: str, tz: str) -> Clock:
    if date_text:
        d = datetime.strptime(date_text, "%Y-%m-%d").date()
        dt_utc = datetime(d.year, d.month, d.day, 15, 0, tzinfo=ZoneInfo(tz)).astimezone(timezone.utc)
        return Clock(dt_utc, tz=tz)
    return Clock.from_override(settings_override, tz=tz)


def cmd_seed(args: argparse.Namespace) -> None:
    settings = load_settings()
    clock = _clock_for_date(args.date, settings.clock_override, settings.timezone)
    conn = reset_db(settings.db_path, clock=clock)
    try:
        summary = seed_database(conn, clock, days=args.days, profile=args.profile, rng_seed=args.rng_seed)
        checks = verify_seed(conn, profile=args.profile)
        print(f"Seeded {settings.db_path} ({args.profile}, {clock.business_date()}): {summary}")
        print(f"Self-checks passed: {checks}")
    finally:
        conn.close()


def cmd_reset(args: argparse.Namespace) -> None:
    cmd_seed(args)


def cmd_worldsim(args: argparse.Namespace) -> None:
    settings = load_settings()
    clock = _clock_for_date(args.date, settings.clock_override, settings.timezone)
    conn = connect(settings.db_path)
    apply_clock(conn, clock)
    now_iso = clock.now_iso()
    today = clock.business_date()
    try:
        with transaction(conn):
            ev = args.event
            if ev == "arrive-delivery":
                dlv = conn.execute(
                    "SELECT delivery_id FROM tms_delivery WHERE delivery_id=? OR (status IN ('EXPECTED','SCHEDULED') ORDER BY expected_at ASC LIMIT 1)",
                    (args.ref or "",),
                ).fetchone()
                target = args.ref or (dlv[0] if dlv else None)
                if not target:
                    raise ValueError("no pending delivery found")
                conn.execute("UPDATE tms_delivery SET status='ARRIVED', arrived_at=? WHERE delivery_id=?", (now_iso, target))
                print(f"worldsim: {target} ARRIVED at {now_iso}")

            elif ev == "new-order":
                oid = next_id(conn, "SO")
                cutoff = (clock.now() + timedelta(hours=args.hours)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                conn.execute("INSERT INTO erp_order VALUES (?,?,?,?,?,'OPEN',NULL)", (oid, args.customer, now_iso, cutoff, args.priority))
                conn.execute("INSERT INTO erp_order_line VALUES (?,1,?,?)", (oid, args.sku, args.qty))
                print(f"worldsim: created order {oid} ({args.sku} x{args.qty}, priority={args.priority})")

            elif ev == "receive-return":
                ord_row = conn.execute("SELECT order_id FROM erp_order WHERE status='DISPATCHED' ORDER BY created_at DESC LIMIT 1").fetchone()
                if not ord_row:
                    raise ValueError("no dispatched order to return against")
                batch_row = conn.execute("SELECT batch_id FROM wms_batch WHERE sku_id=? ORDER BY received_date DESC LIMIT 1", (args.sku,)).fetchone()
                if not batch_row:
                    raise ValueError(f"no batch for {args.sku}")
                bid = batch_row[0]
                rtn = next_id(conn, "RTN")
                conn.execute("INSERT INTO wms_return VALUES (?,?,?,?,?,?,'RECEIVED',?)", (rtn, ord_row[0], args.sku, bid, args.qty, args.reason, now_iso))
                ret_row = conn.execute(
                    "SELECT b.bin_id FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code "
                    "LEFT JOIN v_bin_load l ON l.bin_id=b.bin_id "
                    "WHERE z.zone_type='RETURNS' AND b.active=1 AND COALESCE(l.free_units, b.capacity_units) >= ? "
                    "AND (COALESCE(l.units, 0) = 0 OR EXISTS ("
                    "  SELECT 1 FROM wms_stock s JOIN wms_batch bt ON bt.batch_id=s.batch_id "
                    "  WHERE s.bin_id=b.bin_id AND s.qty>0 AND bt.sku_id=?)) "
                    "ORDER BY CASE WHEN COALESCE(l.units, 0) > 0 THEN 0 ELSE 1 END, b.bin_id LIMIT 1",
                    (args.qty, args.sku),
                ).fetchone()
                if not ret_row:
                    raise ValueError("no available RETURNS bin with capacity")
                ret_bin = ret_row[0]
                existing = conn.execute("SELECT qty FROM wms_stock WHERE batch_id=? AND bin_id=?", (bid, ret_bin)).fetchone()
                if existing:
                    conn.execute("UPDATE wms_stock SET qty=qty+? WHERE batch_id=? AND bin_id=?", (args.qty, bid, ret_bin))
                else:
                    conn.execute("INSERT INTO wms_stock VALUES (?,?,?)", (bid, ret_bin, args.qty))
                mov = next_id(conn, "MOV")
                conn.execute("INSERT INTO wms_movement VALUES (?,'RETURN_IN',?,?,'EXT',?,?,?,'worldsim',?)", (mov, args.sku, bid, ret_bin, args.qty, rtn, now_iso))
                print(f"worldsim: return {rtn} received in {ret_bin} ({args.sku} x{args.qty})")

            elif ev == "log-hours":
                conn.execute(
                    "INSERT INTO hr_labour_log VALUES (?,?,?,?) ON CONFLICT(staff_id, work_date, activity) DO UPDATE SET hours_logged=excluded.hours_logged",
                    (args.staff, today, args.activity, args.hours_logged),
                )
                print(f"worldsim: logged {args.hours_logged}h on {args.activity} for {args.staff} ({today})")

            elif ev == "set-leave":
                conn.execute("UPDATE hr_roster SET status='LEAVE' WHERE staff_id=? AND work_date=?", (args.staff, args.work_date or today))
                print(f"worldsim: set {args.staff} to LEAVE on {args.work_date or today}")

            elif ev == "complete-pick":
                row = conn.execute(
                    "SELECT task_id, owner_id, linked_ref FROM task_task WHERE task_type='PICK' AND status IN ('OPEN','IN_PROGRESS') LIMIT 1"
                ).fetchone()
                if not row:
                    raise ValueError("no open PICK task")
                conn.execute("UPDATE task_task SET status='DONE', closed_at=? WHERE task_id=?", (now_iso, row["task_id"]))
                if row["linked_ref"]:
                    conn.execute("UPDATE erp_order SET status='PICKED' WHERE order_id=?", (row["linked_ref"],))
                print(f"worldsim: completed pick task {row['task_id']}")
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="Warehouse Copilot seed & worldsim CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    for name in ("seed", "reset"):
        p = sub.add_parser(name)
        p.add_argument("--date", default=None, help="Business date YYYY-MM-DD (defaults to Clock)")
        p.add_argument("--days", type=int, default=21)
        p.add_argument("--profile", choices=["demo", "clean", "test"], default="demo")
        p.add_argument("--rng-seed", type=int, default=42)
        p.set_defaults(func=cmd_seed if name == "seed" else cmd_reset)

    w = sub.add_parser("worldsim")
    w.add_argument("event", choices=["arrive-delivery", "new-order", "receive-return", "log-hours", "set-leave", "complete-pick"])
    w.add_argument("--date", default=None)
    w.add_argument("--ref", default=None)
    w.add_argument("--customer", default="CUS-01")
    w.add_argument("--sku", default="SKU-1001")
    w.add_argument("--qty", type=int, default=10)
    w.add_argument("--priority", default="HIGH")
    w.add_argument("--hours", type=float, default=3.0)
    w.add_argument("--reason", default="DAMAGED")
    w.add_argument("--staff", default="EMP-01")
    w.add_argument("--activity", default="PICK")
    w.add_argument("--hours-logged", type=float, default=2.0)
    w.add_argument("--work-date", default=None)
    w.set_defaults(func=cmd_worldsim)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
