"""Shared deterministic warehouse rules used by both insights and actions."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.clock import Clock
from app.db import next_id

IST = ZoneInfo("Asia/Kolkata")
PRIORITY_RANK = {"URGENT": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}


def get_settings_map(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM sys_setting")}


def setting_float(settings: dict[str, str], key: str, default: float) -> float:
    raw = settings.get(key)
    return float(raw) if raw not in (None, "") else default


def setting_int(settings: dict[str, str], key: str, default: int) -> int:
    raw = settings.get(key)
    return int(float(raw)) if raw not in (None, "") else default


def parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def to_ist(dt: datetime) -> datetime:
    return dt.astimezone(IST)


def ist_day_bounds_utc(local_date: str) -> tuple[str, str]:
    d = date.fromisoformat(local_date)
    start = datetime(d.year, d.month, d.day, 0, 0, tzinfo=IST).astimezone(timezone.utc)
    end = start + timedelta(days=1)
    return start.strftime("%Y-%m-%dT%H:%M:%SZ"), end.strftime("%Y-%m-%dT%H:%M:%SZ")


def shift_for_instant(dt_utc: datetime) -> tuple[str, str] | None:
    """Return (work_date_ist, shift_code) if inside 06:00-22:00 IST, else None."""
    local = to_ist(dt_utc)
    t = local.time()
    if time(6, 0) <= t < time(14, 0):
        return local.date().isoformat(), "MORNING"
    if time(14, 0) <= t < time(22, 0):
        return local.date().isoformat(), "EVENING"
    return None


def validate_operating_slot(
    start_utc: datetime,
    end_utc: datetime,
    now_utc: datetime,
    settings: dict[str, str],
) -> str | None:
    """Return error message if slot violates future / operating-hours / step rules, else None."""
    if start_utc <= now_utc:
        return "Slot start time must be in the future."
    if end_utc <= start_utc:
        return "Slot end time must be after start time."
    mins = int((end_utc - start_utc).total_seconds() // 60)
    min_d = setting_int(settings, "slot_min_min", 30)
    max_d = setting_int(settings, "slot_max_min", 120)
    step_d = setting_int(settings, "slot_step_min", 30)
    if mins < min_d or mins > max_d or mins % step_d != 0:
        return f"Slot duration ({mins} min) must be between {min_d} and {max_d} minutes in {step_d}-minute steps."

    s_ist = to_ist(start_utc)
    e_ist = to_ist(end_utc)
    op_start = time.fromisoformat(settings.get("op_start", "06:00"))
    op_end = time.fromisoformat(settings.get("op_end", "22:00"))
    if s_ist.date() != e_ist.date() or s_ist.time() < op_start or e_ist.time() > op_end:
        return f"Slot must fall within warehouse operating hours ({op_start.strftime('%H:%M')}-{op_end.strftime('%H:%M')} IST)."
    return None


def get_committed_outgoing(
    conn: sqlite3.Connection, exclude_ref: str | None = None
) -> tuple[dict[tuple[str, str], int], dict[str, int]]:
    """Return outgoing commitments by (bin_id, batch_id) and WH-02 sku_id, excluding exclude_ref."""
    by_bin_batch: dict[tuple[str, str], int] = {}
    by_wh2_sku: dict[str, int] = {}

    for r in conn.execute("SELECT ref, sku_id, batch_id, from_loc, qty FROM v_commitment"):
        if exclude_ref and r["ref"] == exclude_ref:
            continue
        if r["from_loc"] == "WH-02":
            by_wh2_sku[r["sku_id"]] = by_wh2_sku.get(r["sku_id"], 0) + r["qty"]
        elif r["batch_id"]:
            key = (r["from_loc"], r["batch_id"])
            by_bin_batch[key] = by_bin_batch.get(key, 0) + r["qty"]

    for r in conn.execute(
        "SELECT source_bin_id, batch_id, qty FROM wms_pick_commitment WHERE status='ACTIVE'"
    ):
        key = (r["source_bin_id"], r["batch_id"])
        by_bin_batch[key] = by_bin_batch.get(key, 0) + r["qty"]

    return by_bin_batch, by_wh2_sku


def get_committed_incoming(conn: sqlite3.Connection, exclude_ref: str | None = None) -> dict[str, int]:
    """Return incoming committed units per destination bin_id, excluding exclude_ref."""
    incoming: dict[str, int] = {}
    for r in conn.execute("SELECT ref, to_loc, qty FROM v_commitment"):
        if exclude_ref and r["ref"] == exclude_ref:
            continue
        if r["to_loc"] != "WH-02":
            incoming[r["to_loc"]] = incoming.get(r["to_loc"], 0) + r["qty"]
    return incoming


def bin_free_room(conn: sqlite3.Connection, bin_id: str, exclude_ref: str | None = None) -> int:
    row = conn.execute("SELECT free_units FROM v_bin_load WHERE bin_id=?", (bin_id,)).fetchone()
    if not row:
        return 0
    incoming = get_committed_incoming(conn, exclude_ref=exclude_ref).get(bin_id, 0)
    return max(0, int(row["free_units"]) - incoming)


def eligible_stock_rows(
    conn: sqlite3.Connection,
    sku_id: str,
    zone_types: tuple[str, ...] = ("PICK", "RESERVE"),
    exclude_ref: str | None = None,
    prefer_pick_first: bool = False,
) -> list[dict]:
    """Return free eligible stock rows for sku_id ordered deterministically by FEFO/FIFO."""
    is_perish = conn.execute("SELECT is_perishable FROM wms_sku WHERE sku_id=?", (sku_id,)).fetchone()
    perishable = bool(is_perish and is_perish["is_perishable"] == 1)
    outgoing, _ = get_committed_outgoing(conn, exclude_ref=exclude_ref)
    today_str = conn.execute("SELECT business_date FROM sys_clock").fetchone()[0]
    allowed_statuses = ("AVAILABLE", "STAGED") if "STAGING" in zone_types else ("AVAILABLE",)
    z_ph = ",".join("?" * len(zone_types))
    s_ph = ",".join("?" * len(allowed_statuses))
    rows = conn.execute(
        f"SELECT d.bin_id, d.batch_id, d.sku_id, d.qty, d.received_date, d.expiry_date, d.zone_code, d.zone_type "
        f"FROM v_stock_detail d WHERE d.sku_id=? AND d.stock_status IN ({s_ph}) AND d.zone_type IN ({z_ph}) "
        f"AND NOT (? = 1 AND d.expiry_date IS NULL) "
        f"AND NOT (d.expiry_date IS NOT NULL AND d.expiry_date < ?) "
        f"AND COALESCE((SELECT json_extract(q.outcome_json, '$.result') FROM task_task q "
        f"              WHERE q.task_type='QUALITY_INSPECTION' AND q.linked_ref=d.batch_id AND q.status='DONE' "
        f"              ORDER BY q.closed_at DESC, q.task_id DESC LIMIT 1), 'UNASSESSED') <> 'FAIL'",
        (sku_id, *allowed_statuses, *zone_types, 1 if perishable else 0, today_str),
    ).fetchall()

    results = []
    for r in rows:
        free_qty = int(r["qty"]) - outgoing.get((r["bin_id"], r["batch_id"]), 0)
        if free_qty > 0:
            item = dict(r)
            item["free_qty"] = free_qty
            results.append(item)

    def sort_key(item: dict):
        zone_rank = (0 if item["zone_type"] == "PICK" else 1) if prefer_pick_first else 0
        rec = item["received_date"] or "9999-12-31"
        if perishable:
            exp = item["expiry_date"] or "9999-12-31"
            return (zone_rank, exp, rec, item["batch_id"], item["bin_id"])
        return (zone_rank, rec, item["batch_id"], item["bin_id"])

    results.sort(key=sort_key)
    return results


def staff_committed_hours(conn: sqlite3.Connection, staff_id: str, work_date: str, shift_code: str) -> float:
    """Sum estimated hours of open tasks assigned to staff_id on work_date's shift."""
    rows = conn.execute(
        "SELECT t.work_units, t.due_at, r.rate_per_hour "
        "FROM task_task t JOIN task_type_ref r ON r.task_type=t.task_type "
        "WHERE t.owner_id=? AND t.status IN ('OPEN','IN_PROGRESS','BLOCKED')",
        (staff_id,),
    ).fetchall()
    total = 0.0
    for r in rows:
        sh = shift_for_instant(parse_iso(r["due_at"]))
        if sh == (work_date, shift_code):
            total += float(r["work_units"]) / float(r["rate_per_hour"])
    return round(total, 2)


def resolve_staff_candidates(
    conn: sqlite3.Connection,
    clock: Clock,
    query: str | None = None,
    required_skill: str | None = None,
    at_utc: datetime | None = None,
) -> dict:
    """Resolve staff by ID/name and validate skill, roster, and workload (D9, UJ-05, UJ-09)."""
    target_dt = at_utc or clock.now()
    sh_info = shift_for_instant(target_dt)
    if sh_info is None:
        return {
            "status": "outside_hours",
            "reason": "Requested time is outside warehouse operating hours (06:00-22:00 IST).",
            "candidates": [],
            "alternatives": [],
        }
    work_date, shift_code = sh_info
    shift_hrs = conn.execute("SELECT productive_hours FROM hr_shift WHERE shift_code=?", (shift_code,)).fetchone()["productive_hours"]

    all_staff = conn.execute("SELECT staff_id, full_name, shift_code FROM hr_staff WHERE active=1 ORDER BY staff_id").fetchall()
    skills_by_staff: dict[str, set[str]] = {}
    for r in conn.execute("SELECT staff_id, skill FROM hr_staff_skill"):
        skills_by_staff.setdefault(r["staff_id"], set()).add(r["skill"])
    roster_map = {
        (r["staff_id"], r["shift_code"]): r["status"]
        for r in conn.execute("SELECT staff_id, shift_code, status FROM hr_roster WHERE work_date=?", (work_date,))
    }

    def enrich(row: sqlite3.Row) -> dict:
        sid = row["staff_id"]
        r_status = roster_map.get((sid, shift_code), "NOT_SCHEDULED")
        has_skill = (required_skill is None) or (required_skill in skills_by_staff.get(sid, set()))
        committed = staff_committed_hours(conn, sid, work_date, shift_code)
        eligible = has_skill and (r_status == "ON_SHIFT")
        return {
            "staff_id": sid,
            "full_name": row["full_name"],
            "default_shift": row["shift_code"],
            "target_date": work_date,
            "target_shift": shift_code,
            "roster_status": r_status,
            "skills": sorted(skills_by_staff.get(sid, set())),
            "has_required_skill": has_skill,
            "committed_hours": committed,
            "capacity_hours": float(shift_hrs),
            "overloaded": committed > float(shift_hrs),
            "eligible": eligible,
        }

    enriched = [enrich(r) for r in all_staff]
    eligible_pool = sorted([e for e in enriched if e["eligible"]], key=lambda e: (e["committed_hours"], e["staff_id"]))

    if query:
        q = query.strip().lower()
        exact = [e for e in enriched if e["staff_id"].lower() == q or e["full_name"].lower() == q]
        matches = exact or [e for e in enriched if q in e["full_name"].lower()]
        if not matches:
            return {"status": "not_found", "reason": f"No active staff member matching '{query}'.", "candidates": [], "alternatives": eligible_pool}
        eligible_matches = [m for m in matches if m["eligible"]]
        if len(matches) == 1 and not matches[0]["eligible"]:
            m = matches[0]
            why = f"lacks {required_skill} skill" if not m["has_required_skill"] else f"is {m['roster_status']} for {shift_code} on {work_date}"
            other_shifts = [
                e for e in enriched
                if e["has_required_skill"] and roster_map.get((e["staff_id"], e["default_shift"])) == "ON_SHIFT"
            ]
            return {
                "status": "ineligible",
                "reason": f"{m['full_name']} ({m['staff_id']}) {why}.",
                "candidates": matches,
                "alternatives": eligible_pool or other_shifts,
            }
        if len(eligible_matches) == 1:
            return {"status": "resolved", "staff": eligible_matches[0], "candidates": eligible_matches, "alternatives": eligible_pool}
        if len(eligible_matches) > 1:
            return {
                "status": "ambiguous",
                "reason": f"Multiple eligible staff match '{query}'. Please specify which person.",
                "candidates": eligible_matches,
                "alternatives": eligible_matches,
            }
        # Multiple matches, all ineligible on target shift
        return {
            "status": "ineligible",
            "reason": f"No matching staff for '{query}' is eligible for {required_skill or 'task'} on {shift_code} ({work_date}).",
            "candidates": matches,
            "alternatives": eligible_pool,
        }

    if not eligible_pool:
        other_shifts = [
            e for e in enriched
            if e["has_required_skill"] and roster_map.get((e["staff_id"], e["default_shift"])) == "ON_SHIFT"
        ]
        return {
            "status": "no_eligible_staff",
            "reason": f"No eligible staff on shift for {required_skill} on {work_date} ({shift_code}).",
            "candidates": [],
            "alternatives": other_shifts,
        }
    return {"status": "resolved", "staff": eligible_pool[0], "candidates": eligible_pool, "alternatives": eligible_pool}


def apply_stock_move(
    conn: sqlite3.Connection,
    clock: Clock,
    corr_id: str,
    movement_type: str,
    sku_id: str,
    batch_id: str | None,
    from_loc: str,
    to_loc: str,
    qty: int,
    source_ref: str,
) -> str:
    """Atomically write wms_movement and update wms_stock / wms_wh2_stock. Call inside transaction()."""
    if qty <= 0:
        raise ValueError("movement quantity must be positive")
    mov_id = next_id(conn, "MOV")
    conn.execute(
        "INSERT INTO wms_movement VALUES (?,?,?,?,?,?,?,?,?,?)",
        (mov_id, movement_type, sku_id, batch_id, from_loc, to_loc, qty, source_ref, corr_id, clock.now_iso()),
    )

    if from_loc == "WH-02":
        row = conn.execute("SELECT qty FROM wms_wh2_stock WHERE sku_id=?", (sku_id,)).fetchone()
        if not row or row["qty"] < qty:
            raise ValueError(f"insufficient WH-02 stock for {sku_id}")
        conn.execute("UPDATE wms_wh2_stock SET qty=qty-? WHERE sku_id=?", (qty, sku_id))
    elif from_loc != "EXT":
        if not batch_id:
            raise ValueError("batch_id required for bin movement")
        row = conn.execute("SELECT qty FROM wms_stock WHERE batch_id=? AND bin_id=?", (batch_id, from_loc)).fetchone()
        if not row or row["qty"] < qty:
            raise ValueError(f"insufficient stock in {from_loc} for batch {batch_id}")
        new_qty = row["qty"] - qty
        if new_qty == 0:
            conn.execute("DELETE FROM wms_stock WHERE batch_id=? AND bin_id=?", (batch_id, from_loc))
        else:
            conn.execute("UPDATE wms_stock SET qty=? WHERE batch_id=? AND bin_id=?", (new_qty, batch_id, from_loc))

    if to_loc == "WH-02":
        conn.execute(
            "INSERT INTO wms_wh2_stock VALUES (?,?) ON CONFLICT(sku_id) DO UPDATE SET qty=qty+excluded.qty",
            (sku_id, qty),
        )
    elif to_loc != "EXT":
        if not batch_id:
            raise ValueError("batch_id required for bin movement")
        row = conn.execute("SELECT qty FROM wms_stock WHERE batch_id=? AND bin_id=?", (batch_id, to_loc)).fetchone()
        if row:
            conn.execute("UPDATE wms_stock SET qty=qty+? WHERE batch_id=? AND bin_id=?", (qty, batch_id, to_loc))
        else:
            conn.execute("INSERT INTO wms_stock VALUES (?,?,?)", (batch_id, to_loc, qty))

    return mov_id