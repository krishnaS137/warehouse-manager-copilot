"""Shared deterministic warehouse rules used by both insights and actions."""
from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.clock import Clock
from app.db import next_id

IST = ZoneInfo("Asia/Kolkata")
PRIORITY_RANK = {"URGENT": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}

_WEEKDAYS = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}


class DateOnlyValueError(ValueError):
    """Raised when a datetime expression specifies a date without a clock time."""

    def __init__(self, resolved_date: date, message: str):
        super().__init__(message)
        self.resolved_date = resolved_date


def _clock_tz(clock: Clock) -> ZoneInfo:
    return getattr(clock, "tz", None) or getattr(clock, "_tz", IST)


def resolve_date_input(raw: str, clock: Clock) -> str:
    """Resolve an ISO date or relative/natural date phrase into YYYY-MM-DD in warehouse local tz."""
    if raw is None:
        raise ValueError("Date value cannot be empty.")
    text = " ".join(str(raw).strip().split())
    if not text:
        raise ValueError("Date value cannot be empty.")

    tz = _clock_tz(clock)
    today = clock.now().astimezone(tz).date()

    # Strip leading preposition like "on tomorrow"
    if text.lower().startswith("on "):
        text = text[3:].strip()
    low = text.lower()

    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text).isoformat()
    if re.fullmatch(r"\d{4}/\d{2}/\d{2}", text):
        return date.fromisoformat(text.replace("/", "-")).isoformat()
    if re.match(r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}", text):
        dt = resolve_datetime_input(text, clock, date_only_time=time(0, 0))
        return dt.astimezone(tz).date().isoformat()

    rel_map = {
        "today": 0,
        "now": 0,
        "tomorrow": 1,
        "tmrw": 1,
        "tmr": 1,
        "tommorow": 1,
        "next day": 1,
        "yesterday": -1,
        "prev day": -1,
        "previous day": -1,
        "day after tomorrow": 2,
        "day before yesterday": -2,
        "next week": 7,
    }
    if low in rel_map:
        return (today + timedelta(days=rel_map[low])).isoformat()

    m_rel = (
        re.fullmatch(r"in\s+(\d+)\s+days?", low)
        or re.fullmatch(r"(\d+)\s+days?\s+from\s+now", low)
        or re.fullmatch(r"\+(\d+)\s*d(?:ays?)?", low)
    )
    if m_rel:
        return (today + timedelta(days=int(m_rel.group(1)))).isoformat()

    m_ago = re.fullmatch(r"(\d+)\s+days?\s+ago", low)
    if m_ago:
        return (today - timedelta(days=int(m_ago.group(1)))).isoformat()

    wd_pat = "|".join(_WEEKDAYS)
    m_wd = re.fullmatch(rf"(?:(this|next)\s+)?({wd_pat})", low)
    if m_wd:
        mod = m_wd.group(1)
        target_wd = _WEEKDAYS[m_wd.group(2)]
        delta = (target_wd - today.weekday()) % 7
        if mod == "next" and delta == 0:
            delta = 7
        return (today + timedelta(days=delta)).isoformat()

    cleaned = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*,\s*", " ", cleaned).strip()
    for fmt in ("%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y", "%Y %b %d", "%Y %B %d"):
        try:
            return datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            pass
    for fmt in ("%d %b", "%d %B", "%b %d", "%B %d"):
        try:
            parsed = datetime.strptime(f"{cleaned} 2000", f"{fmt} %Y")
            return date(today.year, parsed.month, parsed.day).isoformat()
        except ValueError:
            pass

    raise ValueError(
        f"Unrecognized date '{raw}'. Use YYYY-MM-DD or a relative date like 'today', 'tomorrow', or 'yesterday'."
    )


def resolve_datetime_input(
    raw: str,
    clock: Clock,
    *,
    default_date: date | None = None,
    date_only_time: time | None = None,
) -> datetime:
    """Resolve ISO 8601 (UTC/offset/naive-local) or natural date/time phrases into UTC datetime."""
    if raw is None:
        raise ValueError("Date/time value cannot be empty.")
    text = " ".join(str(raw).strip().split())
    if not text:
        raise ValueError("Date/time value cannot be empty.")

    tz = _clock_tz(clock)
    now_utc = clock.now().astimezone(timezone.utc)
    today_local = now_utc.astimezone(tz).date()
    low = text.lower()

    if low == "now":
        return now_utc

    m_dur = re.fullmatch(
        r"(?:in\s+(\d+(?:\.\d+)?)\s*(min|mins|minute|minutes|h|hr|hrs|hour|hours)"
        r"|(\d+(?:\.\d+)?)\s*(min|mins|minute|minutes|h|hr|hrs|hour|hours)\s+from\s+now)",
        low,
    )
    if m_dur:
        val_s = m_dur.group(1) or m_dur.group(3)
        unit = m_dur.group(2) or m_dur.group(4)
        val = float(val_s)
        delta = timedelta(hours=val) if unit.startswith("h") else timedelta(minutes=val)
        return (now_utc + delta).replace(microsecond=0)

    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        d = date.fromisoformat(text)
        if date_only_time is not None:
            return datetime.combine(d, date_only_time, tzinfo=tz).astimezone(timezone.utc)
        raise DateOnlyValueError(d, f"No time specified in '{raw}'.")

    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[Zz]|[+-]\d{2}:?\d{2})?", text):
        iso_str = re.sub(r"[Zz]$", "+00:00", text)
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        return dt.astimezone(timezone.utc)

    # Normalize YYYY-MM-DDTHH:MM AM into space-separated form for natural parsing
    work = re.sub(r"(?<=\d{4}-\d{2}-\d{2})[Tt](?=\d)", " ", text)

    target_tz: ZoneInfo | timezone = tz
    m_tz = re.search(r"(?i)(?:^|\s)(utc|gmt|ist|asia/kolkata)(?=$|\s)", work)
    if m_tz:
        tz_tok = m_tz.group(1).lower()
        target_tz = timezone.utc if tz_tok in ("utc", "gmt") else IST
        work = (work[:m_tz.start()] + work[m_tz.end():]).strip()
    elif re.search(r"\s+[Zz]$", work):
        target_tz = timezone.utc
        work = re.sub(r"\s+[Zz]$", "", work).strip()

    implied_today = False
    period: str | None = None
    m_per = re.search(r"(?i)\b(?:this\s+)?(morning|afternoon|evening|tonight|night|noon|midday|midnight)\b", work)
    if m_per:
        period = m_per.group(1).lower()
        if m_per.group(0).lower().startswith("this ") or period == "tonight":
            implied_today = True
        work = (work[:m_per.start()] + " " + work[m_per.end():]).strip()

    resolved_time: time | None = None
    m12 = re.search(
        r"(?i)(?:^|[\s,@])(?:at\s+)?(\d{1,2})(?:[:.](\d{2}))?(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\b",
        work,
    )
    if m12:
        hr, mn, sc = int(m12.group(1)), int(m12.group(2) or 0), int(m12.group(3) or 0)
        ampm = m12.group(4).replace(".", "").lower()
        if not (1 <= hr <= 12 and 0 <= mn <= 59 and 0 <= sc <= 59):
            raise ValueError(f"Invalid 12-hour time in '{raw}'.")
        if ampm == "am":
            hr = 0 if hr == 12 else hr
        elif hr != 12:
            hr += 12
        resolved_time = time(hr, mn, sc)
        work = (work[:m12.start()] + " " + work[m12.end():]).strip()
    else:
        m24 = re.search(r"(?:^|[\s,@])(?:at\s+)?(\d{1,2}):(\d{2})(?::(\d{2}))?(?=$|[\s,])", work)
        if m24:
            hr, mn, sc = int(m24.group(1)), int(m24.group(2)), int(m24.group(3) or 0)
            if not (0 <= hr <= 23 and 0 <= mn <= 59 and 0 <= sc <= 59):
                raise ValueError(f"Invalid 24-hour time in '{raw}'.")
            if period == "afternoon" and 1 <= hr <= 7:
                hr += 12
            elif period in ("evening", "tonight", "night") and 1 <= hr <= 11:
                hr += 12
            resolved_time = time(hr, mn, sc)
            work = (work[:m24.start()] + " " + work[m24.end():]).strip()
        else:
            mat = re.search(
                r"(?i)(?:^|[\s,])at\s+(\d{1,2})(?!\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec))\b(?=$|[\s,])",
                work,
            )
            if mat:
                hr = int(mat.group(1))
                if not (0 <= hr <= 23):
                    raise ValueError(f"Invalid hour in '{raw}'.")
                if period == "afternoon" and 1 <= hr <= 7:
                    hr += 12
                elif period in ("evening", "tonight", "night") and 1 <= hr <= 11:
                    hr += 12
                resolved_time = time(hr, 0)
                work = (work[:mat.start()] + " " + work[mat.end():]).strip()
            elif period in ("noon", "midday"):
                resolved_time = time(12, 0)
            elif period == "midnight":
                resolved_time = time(0, 0)
            elif period == "morning":
                resolved_time = time(9, 0)
            elif period == "afternoon":
                resolved_time = time(14, 0)
            elif period in ("evening", "tonight"):
                resolved_time = time(18, 0)

    date_str = re.sub(r"[\s,]+", " ", work).strip(" ,")
    date_str = re.sub(r"^(?:at|on|for|by)\s+|\s+(?:at|on|for|by)$", "", date_str, flags=re.IGNORECASE).strip()

    if date_str:
        resolved_date = date.fromisoformat(resolve_date_input(date_str, clock))
    elif implied_today:
        resolved_date = today_local
    elif resolved_time is not None:
        resolved_date = default_date or today_local
    else:
        raise ValueError(f"Unrecognized date/time '{raw}'.")

    if resolved_time is None:
        if date_only_time is not None:
            resolved_time = date_only_time
        else:
            raise DateOnlyValueError(resolved_date, f"No time specified in '{raw}'.")

    return datetime.combine(resolved_date, resolved_time, tzinfo=target_tz).astimezone(timezone.utc)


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


def summarize_qualified_staff(
    conn: sqlite3.Connection,
    clock: Clock,
    query: str | None = None,
    required_skill: str | None = None,
) -> list[dict]:
    """Return active staff matching query/skill with shift, today/tomorrow roster, and today's workload."""
    tz = _clock_tz(clock)
    today_date = clock.now().astimezone(tz).date()
    today_str = today_date.isoformat()
    tomorrow_str = (today_date + timedelta(days=1)).isoformat()

    shift_caps = {
        r["shift_code"]: float(r["productive_hours"])
        for r in conn.execute("SELECT shift_code, productive_hours FROM hr_shift")
    }
    skills_by_staff: dict[str, set[str]] = {}
    for r in conn.execute("SELECT staff_id, skill FROM hr_staff_skill"):
        skills_by_staff.setdefault(r["staff_id"], set()).add(r["skill"])
    roster_map = {
        (r["work_date"], r["staff_id"], r["shift_code"]): r["status"]
        for r in conn.execute(
            "SELECT work_date, staff_id, shift_code, status FROM hr_roster WHERE work_date IN (?,?)",
            (today_str, tomorrow_str),
        )
    }

    q = query.strip().lower() if query else None
    out: list[dict] = []
    for row in conn.execute("SELECT staff_id, full_name, shift_code FROM hr_staff WHERE active=1 ORDER BY staff_id"):
        sid = row["staff_id"]
        sks = skills_by_staff.get(sid, set())
        if required_skill and required_skill not in sks:
            continue
        if q and q != sid.lower() and q not in row["full_name"].lower():
            continue
        sc = row["shift_code"]
        out.append({
            "staff_id": sid,
            "full_name": row["full_name"],
            "default_shift": sc,
            "skills": sorted(sks),
            "today_date": today_str,
            "today_status": roster_map.get((today_str, sid, sc), "NOT_SCHEDULED"),
            "tomorrow_date": tomorrow_str,
            "tomorrow_status": roster_map.get((tomorrow_str, sid, sc), "NOT_SCHEDULED"),
            "committed_hours_today": staff_committed_hours(conn, sid, today_str, sc),
            "capacity_hours": shift_caps.get(sc, 7.0),
        })
    return out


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


def resolve_sku_row(conn: sqlite3.Connection, sku_query: str | None) -> sqlite3.Row | None:
    """Resolve an SKU deterministically by exact ID, exact name, substring, or unique token match."""
    if not sku_query:
        return None
    q = sku_query.strip()
    if not q:
        return None
    row = conn.execute("SELECT * FROM wms_sku WHERE UPPER(sku_id)=UPPER(?)", (q,)).fetchone()
    if row:
        return row
    low = q.lower()
    exact_name = conn.execute("SELECT * FROM wms_sku WHERE LOWER(name)=?", (low,)).fetchone()
    if exact_name:
        return exact_name
    rows = conn.execute("SELECT * FROM wms_sku WHERE LOWER(name) LIKE ?", (f"%{low}%",)).fetchall()
    if len(rows) == 1:
        return rows[0]
    tokens = [tok for tok in low.replace(",", " ").split() if tok]
    if len(tokens) >= 1:
        all_rows = conn.execute("SELECT * FROM wms_sku ORDER BY sku_id").fetchall()
        tok_matches = [r for r in all_rows if all(tok in r["name"].lower() for tok in tokens)]
        if len(tok_matches) == 1:
            return tok_matches[0]
    return None


def resolve_zone_code(conn: sqlite3.Connection, zone_query: str | None) -> str | None:
    """Resolve a WH-01 zone_code by exact code, zone name, or unique token match."""
    if not zone_query:
        return None
    q = zone_query.strip()
    if not q:
        return None
    row = conn.execute("SELECT zone_code FROM wms_zone WHERE wh_id='WH-01' AND UPPER(zone_code)=UPPER(?)", (q,)).fetchone()
    if row:
        return row["zone_code"]
    low = q.lower()
    rows = conn.execute("SELECT zone_code FROM wms_zone WHERE wh_id='WH-01' AND LOWER(name) LIKE ?", (f"%{low}%",)).fetchall()
    if len(rows) == 1:
        return rows[0]["zone_code"]
    tokens = [tok for tok in low.split() if tok]
    if tokens:
        all_z = conn.execute("SELECT zone_code, name FROM wms_zone WHERE wh_id='WH-01'").fetchall()
        tok_matches = [z for z in all_z if all(tok in z["name"].lower() or tok in z["zone_code"].lower() for tok in tokens)]
        if len(tok_matches) == 1:
            return tok_matches[0]["zone_code"]
    return None


def get_committed_incoming_skus(conn: sqlite3.Connection, exclude_ref: str | None = None) -> dict[str, set[str]]:
    """Return SKU IDs already committed into each destination bin_id via open tasks/transfers/disposals."""
    by_bin: dict[str, set[str]] = {}
    for r in conn.execute("SELECT ref, sku_id, to_loc FROM v_commitment"):
        if exclude_ref and r["ref"] == exclude_ref:
            continue
        if r["to_loc"] and r["to_loc"] != "WH-02" and r["sku_id"]:
            by_bin.setdefault(r["to_loc"], set()).add(r["sku_id"])
    return by_bin


def allocate_sellable_dest_bins(
    conn: sqlite3.Connection,
    sku_id: str,
    qty: int,
    preferred_zone: str | None = None,
    exclude_bin: str | None = None,
    extra_incoming: dict[str, int] | None = None,
    extra_bin_skus: dict[str, set[str]] | None = None,
    allow_split: bool = True,
) -> tuple[list[tuple[str, int]], int]:
    """D19 slotting allocator: home pick bin -> same-SKU reserve -> empty reserve (emptiest zone first)."""
    zone_filter = preferred_zone.upper() if preferred_zone else None
    candidates: list[str] = []

    home = conn.execute(
        "SELECT b.bin_id, b.zone_code FROM wms_bin b WHERE b.home_sku_id=? AND b.active=1",
        (sku_id,),
    ).fetchone()
    if home and (not zone_filter or home["zone_code"] == zone_filter):
        candidates.append(home["bin_id"])

    same_sql = (
        "SELECT DISTINCT b.bin_id FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code "
        "JOIN wms_stock s ON s.bin_id=b.bin_id JOIN wms_batch bt ON bt.batch_id=s.batch_id "
        "WHERE z.zone_type='RESERVE' AND b.active=1 AND s.qty>0 AND bt.sku_id=?"
    )
    same_params: list = [sku_id]
    if zone_filter:
        same_sql += " AND b.zone_code=?"
        same_params.append(zone_filter)
    same_sql += " ORDER BY b.bin_id"
    for r in conn.execute(same_sql, same_params):
        if r["bin_id"] not in candidates:
            candidates.append(r["bin_id"])

    empty_sql = (
        "SELECT l.bin_id FROM v_bin_load l JOIN v_zone_fill zf ON zf.zone_code=l.zone_code "
        "WHERE l.zone_type='RESERVE' AND l.units=0"
    )
    empty_params: list = []
    if zone_filter:
        empty_sql += " AND l.zone_code=?"
        empty_params.append(zone_filter)
    empty_sql += " ORDER BY zf.fill_pct ASC, l.bin_id ASC"
    for r in conn.execute(empty_sql, empty_params):
        if r["bin_id"] not in candidates:
            candidates.append(r["bin_id"])

    extra = extra_incoming or {}
    committed_skus = get_committed_incoming_skus(conn)
    extra_skus = extra_bin_skus or {}

    def _d12_ok(bid: str) -> bool:
        other_skus = (committed_skus.get(bid, set()) | extra_skus.get(bid, set())) - {sku_id}
        return not other_skus

    if not allow_split:
        for cb in candidates:
            if (exclude_bin and cb == exclude_bin) or not _d12_ok(cb):
                continue
            room = max(0, bin_free_room(conn, cb) - extra.get(cb, 0))
            if room >= qty:
                return [(cb, qty)], 0
        return [], qty

    rem = qty
    allocs: list[tuple[str, int]] = []
    for cb in candidates:
        if (exclude_bin and cb == exclude_bin) or not _d12_ok(cb):
            continue
        room = max(0, bin_free_room(conn, cb) - extra.get(cb, 0))
        if room > 0:
            take = min(rem, room)
            allocs.append((cb, take))
            rem -= take
        if rem == 0:
            break
    return allocs, rem


def resolve_held_dest_bin(
    conn: sqlite3.Connection,
    sku_id: str,
    zone_type: str,
    qty: int,
    extra_incoming: dict[str, int] | None = None,
    extra_bin_skus: dict[str, set[str]] | None = None,
) -> str | None:
    """Pick an active QUARANTINE or DAMAGED bin obeying D12 (one SKU per bin) and free capacity."""
    extra = extra_incoming or {}
    committed_skus = get_committed_incoming_skus(conn)
    extra_skus = extra_bin_skus or {}
    cands = conn.execute(
        "SELECT b.bin_id, MAX(bt.sku_id) AS held_sku FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code "
        "LEFT JOIN wms_stock s ON s.bin_id=b.bin_id AND s.qty>0 LEFT JOIN wms_batch bt ON bt.batch_id=s.batch_id "
        "WHERE z.zone_type=? AND b.active=1 GROUP BY b.bin_id "
        "HAVING COUNT(DISTINCT bt.sku_id)=0 OR MAX(bt.sku_id)=? "
        "ORDER BY CASE WHEN MAX(bt.sku_id)=? THEN 0 ELSE 1 END, b.bin_id",
        (zone_type, sku_id, sku_id),
    ).fetchall()
    for c in cands:
        bid = c["bin_id"]
        other_skus = (committed_skus.get(bid, set()) | extra_skus.get(bid, set())) - {sku_id}
        if other_skus:
            continue
        room = max(0, bin_free_room(conn, bid) - extra.get(bid, 0))
        if room >= qty:
            return bid
    return None
