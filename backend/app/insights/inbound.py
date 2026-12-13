from datetime import date, timedelta

from pydantic import BaseModel

from app.insights.base import envelope, insight, rows, suggestion

OPEN = ("EXPECTED", "SCHEDULED", "ARRIVED", "UNLOADING")


@insight("INS-01", "Inbound deliveries due or overdue today, with expected time and status")
def inbound_today(conn, clock, a):
    now = clock.now_iso()
    start, end = clock.day_bounds(clock.business_date())
    found = rows(conn, f"""
        SELECT d.delivery_id, d.status, d.expected_at, d.arrived_at, c.name AS supplier, d.supplier_id, c.email IS NOT NULL AS supplier_has_email,
               ap.dock_id, ap.start_at AS appointment_at,
               EXISTS(SELECT 1 FROM task_task t WHERE t.task_type='UNLOADING_RECEIPT' AND t.target_key=d.delivery_id
                      AND t.status IN ('OPEN','IN_PROGRESS','BLOCKED')) AS has_task
        FROM tms_delivery d JOIN tms_contact c ON c.contact_id=d.supplier_id
        LEFT JOIN tms_appointment ap ON ap.delivery_id=d.delivery_id AND ap.status='BOOKED'
        WHERE d.status<>'CANCELLED' AND (
              (d.expected_at>=? AND d.expected_at<?)
           OR (d.status IN {OPEN} AND (d.expected_at<? OR d.expected_at IS NULL)))
        ORDER BY d.expected_at IS NULL, d.expected_at""", start, end, start)
    counts = {"OVERDUE": 0, "ARRIVED_WAITING": 0, "DUE_LATER": 0, "RECEIVED_TODAY": 0, "NO_EXPECTED_TIME": 0}
    items, missing, suggestions = [], [], []
    for r in found:
        if r["status"] in ("RECEIVED", "PARTIAL"):
            counts["RECEIVED_TODAY"] += 1
            continue
        if r["expected_at"] is None:
            counts["NO_EXPECTED_TIME"] += 1
            missing.append(f"{r['delivery_id']} ({r['supplier']}) has no expected time, so lateness cannot be assessed")
            continue
        if r["status"] in ("ARRIVED", "UNLOADING"):
            cls = "ARRIVED_WAITING"
        elif r["expected_at"] < now:
            cls = "OVERDUE"
        else:
            cls = "DUE_LATER"
        counts[cls] += 1
        mins_late = round((date_diff_minutes(now, r["expected_at"])))
        items.append({**r, "class": cls, "expected_local": clock.local(r["expected_at"]),
                      "appointment_local": clock.local(r["appointment_at"]),
                      "minutes_late": mins_late if cls == "OVERDUE" else None})
        if cls == "OVERDUE" and len(suggestions) < 3:
            suggestions.append(suggestion("ACT-11", f"Reschedule or confirm {r['supplier']}'s delivery, {mins_late} min late",
                                          delivery_id=r["delivery_id"]))
        if cls == "ARRIVED_WAITING" and not r["has_task"] and len(suggestions) < 3:
            suggestions.append(suggestion("ACT-12", f"{r['supplier']}'s delivery has arrived with no unloading task",
                                          delivery_id=r["delivery_id"]))
    order = {"OVERDUE": 0, "ARRIVED_WAITING": 1, "DUE_LATER": 2}
    items.sort(key=lambda i: (order[i["class"]], i["expected_at"]))
    counts["DUE_OR_OVERDUE"] = counts["OVERDUE"] + counts["ARRIVED_WAITING"] + counts["DUE_LATER"]
    return envelope("INS-01", clock, items=items, metrics=counts, missing=missing, suggestions=suggestions,
                    period=clock.business_date(),
                    rule="Due = expected today (IST) and not yet received. Overdue = past its expected time and not yet arrived "
                         "(EXPECTED or SCHEDULED), including carry-over from earlier days. Arrived-waiting = arrived, not yet received.")


def date_diff_minutes(now_iso: str, then_iso: str) -> float:
    from datetime import datetime
    f = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (f(now_iso) - f(then_iso)).total_seconds() / 60


class Ins02Args(BaseModel):
    date: str | None = None  # IST business date; default = yesterday


@insight("INS-02", "Receiving and dispatch volumes for a day compared with plan (default yesterday), with variance", Ins02Args)
def plan_vs_actual(conn, clock, a):
    day = a.date or (date.fromisoformat(clock.business_date()) - timedelta(days=1)).isoformat()
    start, end = clock.day_bounds(day)
    actual = {
        "RECEIVING": conn.execute("""SELECT COALESCE(SUM(l.received_qty),0) FROM tms_delivery d JOIN tms_delivery_line l USING(delivery_id)
                                     WHERE d.received_at>=? AND d.received_at<?""", (start, end)).fetchone()[0],
        "DISPATCH": conn.execute("""SELECT COALESCE(SUM(l.qty),0) FROM erp_order o JOIN erp_order_line l USING(order_id)
                                    WHERE o.dispatched_at>=? AND o.dispatched_at<?""", (start, end)).fetchone()[0],
    }
    plans = {r["kind"]: r["planned_units"] for r in rows(conn, "SELECT kind, planned_units FROM erp_daily_plan WHERE plan_date=?", day)}
    items, missing, suggestions = [], [], []
    for kind in ("RECEIVING", "DISPATCH"):
        plan, got = plans.get(kind), actual[kind]
        variance = None if plan is None else got - plan
        pct = None if not plan else round(100 * variance / plan, 1)
        if plan is None:
            missing.append(f"No {kind.lower()} plan exists for {day}: variance cannot be calculated")
        elif plan == 0:
            missing.append(f"The {kind.lower()} plan for {day} is zero: percentage variance cannot be calculated")
        items.append({"kind": kind, "plan_units": plan, "actual_units": got, "variance_units": variance, "variance_pct": pct})
        if pct is not None and pct <= -10:
            suggestions.append(suggestion("INS-03" if kind == "DISPATCH" else "INS-01",
                                          f"{kind.title()} was {abs(pct)}% under plan: check what is still outstanding"))
    return envelope("INS-02", clock, items=items, missing=missing, suggestions=suggestions, period=day,
                    status="missing_data" if missing else "ok",
                    rule="Actual receiving = received quantity on deliveries received that IST day. Actual dispatch = units on orders "
                         "dispatched that day. Variance = actual - plan; percentage = variance / plan.")