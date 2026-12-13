from datetime import date, timedelta

from pydantic import BaseModel

from app.insights.base import envelope, insight, rows, setting, suggestion

LOW_RATE_RATIO, LOW_ACCURACY_PCT = 0.75, 95.0


class Ins08Args(BaseModel):
    days: int = 7  # window ending today (IST)
    staff_id: str | None = None


@insight("INS-08", "Picking efficiency: units per labour hour and pick accuracy, per picker and for the team", Ins08Args)
def picking_efficiency(conn, clock, a):
    end = date.fromisoformat(clock.business_date())
    start = (end - timedelta(days=a.days - 1)).isoformat()
    standard = conn.execute("SELECT rate_per_hour FROM task_type_ref WHERE task_type='PICK'").fetchone()[0]
    hours = {r["staff_id"]: r["h"] for r in rows(conn, """SELECT staff_id, SUM(hours_logged) AS h FROM hr_labour_log
                                                          WHERE activity='PICK' AND work_date BETWEEN ? AND ? GROUP BY staff_id""", start, end.isoformat())}
    items, missing, suggestions = [], [], []
    for r in rows(conn, """SELECT p.staff_id, s.full_name AS name, SUM(p.qty) AS units, COUNT(*) AS lines, SUM(p.is_error) AS error_lines
                           FROM wms_pick_line p JOIN hr_staff s USING(staff_id)
                           WHERE date(p.picked_at,'+330 minutes') BETWEEN ? AND ? AND (? IS NULL OR p.staff_id=?)
                           GROUP BY p.staff_id ORDER BY p.staff_id""", start, end.isoformat(), a.staff_id, a.staff_id):
        h = hours.get(r["staff_id"])
        rate = round(r["units"] / h, 1) if h else None
        acc = round(100 * (r["lines"] - r["error_lines"]) / r["lines"], 1)
        flags = []
        if rate is None:
            missing.append(f"No labour hours logged for {r['name']}: units per hour cannot be calculated")
        elif rate < LOW_RATE_RATIO * standard:
            flags.append("LOW_RATE")
            suggestions.append(suggestion("ACT-27", f"{r['name']} is picking {rate} units/h against a standard of {standard}: "
                                          "consider reassigning work or coaching", staff_id=r["staff_id"]))
        if acc < LOW_ACCURACY_PCT:
            flags.append("LOW_ACCURACY")
        items.append({**r, "hours_logged": h, "units_per_hour": rate, "accuracy_pct": acc, "flags": flags})
    timed = [i for i in items if i["hours_logged"]]
    team_h = sum(i["hours_logged"] for i in timed)
    all_lines = sum(i["lines"] for i in items)
    team = {"units": sum(i["units"] for i in items), "units_per_hour": round(sum(i["units"] for i in timed) / team_h, 1) if team_h else None,
            "accuracy_pct": round(100 * (all_lines - sum(i["error_lines"] for i in items)) / all_lines, 1) if all_lines else None,
            "standard_units_per_hour": standard}
    return envelope("INS-08", clock, items=items, missing=missing, suggestions=suggestions, metrics={"team": team},
                    period=f"{start} to {end.isoformat()}",
                    rule="Units per hour = units picked / picking hours logged (team rate uses only pickers with hours logged). Accuracy = picked lines "
                         f"without an error / lines picked. LOW_RATE below {int(LOW_RATE_RATIO * 100)}% of the standard rate; LOW_ACCURACY below {LOW_ACCURACY_PCT}%.")


class Ins09Args(BaseModel):
    date: str | None = None  # IST business date; default today


@insight("INS-09", "Understaffed or overloaded shifts: workload hours against available staff", Ins09Args)
def shift_load(conn, clock, a):
    day = a.date or clock.business_date()
    _, day_end = clock.day_bounds(day)
    warn = setting(conn, "warn_util_pct")
    work = rows(conn, """
        SELECT t.owner_id, s.full_name AS name, COALESCE(r.status,'NOT_SCHEDULED') AS owner_status, COALESCE(r.shift_code, s.shift_code) AS shift_code,
               SUM(t.work_units / ref.rate_per_hour) AS hours
        FROM task_task t JOIN hr_staff s ON s.staff_id=t.owner_id JOIN task_type_ref ref USING(task_type)
        LEFT JOIN hr_roster r ON r.staff_id=t.owner_id AND r.work_date=?
        WHERE t.status IN ('OPEN','IN_PROGRESS','BLOCKED') AND t.due_at<? GROUP BY t.owner_id""", day, day_end)
    away = rows(conn, """SELECT r.staff_id, s.full_name AS name, r.shift_code, r.status FROM hr_roster r JOIN hr_staff s USING(staff_id)
                         WHERE r.work_date=? AND r.status<>'ON_SHIFT' ORDER BY r.shift_code, s.full_name""", day)
    shifts, items, suggestions = [], [], []
    for sh in rows(conn, "SELECT shift_code, productive_hours FROM hr_shift ORDER BY start_time"):
        code, per_person = sh["shift_code"], sh["productive_hours"]
        crew = rows(conn, "SELECT staff_id FROM hr_roster WHERE work_date=? AND shift_code=? AND status='ON_SHIFT'", day, code)
        capacity = len(crew) * per_person
        short = []
        for m in rows(conn, "SELECT skill, min_count FROM hr_min_headcount WHERE shift_code=? AND min_count>0", code):
            have = conn.execute("SELECT COALESCE(SUM(available_headcount),0) FROM v_shift_skill_staff WHERE work_date=? AND shift_code=? AND skill=?",
                                (day, code, m["skill"])).fetchone()[0]
            if have < m["min_count"]:
                short.append({"skill": m["skill"], "available": have, "minimum": m["min_count"]})
        mine = [w for w in work if w["shift_code"] == code]
        load = round(sum(w["hours"] for w in mine), 2)
        stranded = round(sum(w["hours"] for w in mine if w["owner_status"] != "ON_SHIFT"), 2)
        util = round(100 * load / capacity, 1) if capacity else None
        flags = (["UNDERSTAFFED"] if short else []) + (["OVERLOADED"] if (util is not None and util > 100) or (capacity == 0 and load > 0) else [])
        if not flags and util is not None and util >= warn:
            flags.append("WARNING")
        row = {"shift": code, "date": day, "staff_on_shift": len(crew), "capacity_hours": capacity, "workload_hours": load,
               "stranded_hours": stranded, "utilisation_pct": util, "status": flags[0] if flags else "OK", "flags": flags,
               "skill_shortfalls": short, "overloaded_staff": [{"staff_id": w["owner_id"], "name": w["name"], "hours": round(w["hours"], 2)}
                                                               for w in mine if w["owner_status"] == "ON_SHIFT" and w["hours"] > per_person],
               "away": [x for x in away if x["shift_code"] == code]}
        shifts.append(row)
        if flags:
            items.append(row)
        for s in short:
            suggestions.append(suggestion("ACT-27", f"{code} shift on {day} has {s['available']} of {s['minimum']} {s['skill']} staff: request coverage",
                                          work_date=day, shift=code, skill=s["skill"]))
        if stranded:
            suggestions.append(suggestion("ACT-27", f"{stranded} h of work on the {code} shift belongs to people who are away: reassign it", work_date=day, shift=code))
    return envelope("INS-09", clock, items=items, suggestions=suggestions, period=day, metrics={"shifts": shifts},
                    missing=["Open orders that have no task yet are not counted as workload"],
                    rule=f"Workload = open tasks due by end of the day, in hours (work units / standard rate). Capacity = productive hours of people on shift, "
                         f"counted once. UNDERSTAFFED = fewer people holding a skill than the shift minimum. OVERLOADED above 100% utilisation, WARNING from {warn}%.")