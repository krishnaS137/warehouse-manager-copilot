"""ACT-27 shift coverage or reassignment, ACT-28 maintenance or safety ticket."""
from typing import Literal

from pydantic import BaseModel, Field

from app.actions.base import Conflict, Draft, Invalid, Result, action, many, one
from app.actions.common import history, insert, keep, need, notify, notify_person, owner_warnings, staff_with, supervisor, why_not
from app.db import next_id


# ------------------------------------------------------------------ ACT-27
class Act27Args(BaseModel):
    mode: Literal["COVERAGE", "REASSIGN"] | None = None
    reason: str | None = Field(None, description="Why")
    work_date: str | None = Field(None, description="COVERAGE: IST date YYYY-MM-DD (default today)")
    shift_code: Literal["MORNING", "EVENING"] | None = Field(None, description="COVERAGE: the shift that needs people")
    skill: str | None = Field(None, description="COVERAGE: the skill needed, e.g. PICKING")
    headcount: int | None = Field(None, description="COVERAGE: how many extra people")
    task_ids: list[str] | None = Field(None, description="REASSIGN: task ids to move, e.g. TSK-000012")
    new_owner_id: str | None = Field(None, description="REASSIGN: staff id taking the tasks")


def commit_people(conn, clock, d, corr):
    if d["mode"] == "COVERAGE":
        cov = next_id(conn, "COV")
        insert(conn, "hr_coverage_request", dict(cov_id=cov, work_date=d["work_date"], shift_code=d["shift_code"], skill=d["skill"], headcount=d["headcount"],
                                                 reason=d["reason"], status="PENDING", created_at=clock.now_iso()))
        notify_person(conn, clock, corr, supervisor(conn, clock), f"Coverage request {cov}", d["summary"], cov)
        return Result(cov, f"I've raised {d['summary']}")
    for t in d["tasks"]:
        if conn.execute("UPDATE task_task SET owner_id=? WHERE task_id=? AND owner_id=? AND status IN ('OPEN','IN_PROGRESS','BLOCKED')",
                        (d["new_owner_id"], t["task_id"], t["owner_id"])).rowcount != 1:
            raise Conflict(f"{t['task_id']} was changed or closed in the meantime")
        history(conn, clock, corr, t["task_id"], f"Reassigned: {d['reason']}", old_owner=t["owner_id"], new_owner=d["new_owner_id"])
        notify(conn, clock, corr, d["new_owner_id"], f"Task {t['task_id']} is now yours", f"{t['title']}. {d['reason']}", t["task_id"], "REASSIGNMENT")
    return Result(",".join(t["task_id"] for t in d["tasks"]), d["summary"])


def read_people(conn, ref):
    if ref.startswith("COV"):
        return one(conn, "SELECT * FROM hr_coverage_request WHERE cov_id=?", ref)
    ids = ref.split(",")
    rows = many(conn, f"SELECT task_id, owner_id, status FROM task_task WHERE task_id IN ({','.join('?' * len(ids))})", *ids)
    return {"tasks": rows} if len(rows) == len(ids) else None


@action("ACT-27", "Request shift coverage (extra people for a shift and skill) or reassign open tasks to another person", Act27Args, commit=commit_people, read_back=read_people)
def prepare_people(conn, clock, a: Act27Args) -> Draft:
    if not a.mode:
        need({"mode": ["COVERAGE (ask for extra people on a shift)", "REASSIGN (move open tasks to someone else)"]})
    missing = {}
    if not a.reason:
        missing["reason"] = "why"
    if a.mode == "COVERAGE":
        day = a.work_date or clock.business_date()
        for k in ("shift_code", "skill", "headcount"):
            if getattr(a, k) is None:
                missing[k] = {"shift_code": ["MORNING", "EVENING"], "skill": [r["skill"] for r in many(conn, "SELECT skill FROM hr_skill")]}.get(k, "how many people")
        need(missing)
        if day < clock.business_date():
            raise Invalid(f"{day} is in the past")
        if not one(conn, "SELECT 1 AS x FROM hr_skill WHERE skill=?", a.skill.upper()) or a.headcount < 1:
            raise Invalid(f"{a.skill} is not a known skill, or the headcount is below 1")
        skill = a.skill.upper()
        dup = one(conn, "SELECT cov_id FROM hr_coverage_request WHERE work_date=? AND shift_code=? AND skill=? AND status='PENDING'", day, a.shift_code, skill)
        if dup:
            raise Conflict(f"A coverage request for that shift and skill is already pending: {dup['cov_id']}", existing_ref=dup["cov_id"])
        summary = f"a coverage request for {a.headcount} extra {skill} on the {a.shift_code.lower()} shift of {day}."
        card = [("Mode", "Shift coverage"), ("Date / shift", f"{day} / {a.shift_code}"), ("Skill and headcount", f"{skill} x {a.headcount}"), ("Reason", a.reason),
                ("Effect", "A pending request; it is fulfilled or rejected later"), ("Notice", "The shift supervisor is notified")]
        data = {"mode": "COVERAGE", "work_date": day, "shift_code": a.shift_code, "skill": skill, "headcount": a.headcount, "reason": a.reason, "summary": summary}
        return Draft(keep(mode="COVERAGE", work_date=day, shift_code=a.shift_code, skill=skill, headcount=a.headcount, reason=a.reason), data,
                     f"Request {a.headcount} {skill} cover on {a.shift_code.lower()} shift", card)
    # REASSIGN
    if not a.task_ids:
        missing["task_ids"] = many(conn, """SELECT t.task_id, t.title, s.full_name AS owner FROM task_task t JOIN hr_staff s ON s.staff_id=t.owner_id
                                            WHERE t.status IN ('OPEN','IN_PROGRESS','BLOCKED') ORDER BY t.due_at LIMIT 10""")
    if not a.new_owner_id:
        missing["new_owner_id"] = "the staff id of the person taking the work (use find_staff)"
    need(missing)
    tasks = []
    for tid in dict.fromkeys(x.upper() for x in a.task_ids):
        t = one(conn, "SELECT task_id, task_type, title, owner_id, status, work_units FROM task_task WHERE task_id=?", tid)
        if not t:
            raise Invalid(f"There is no task {tid}")
        if t["status"] not in ("OPEN", "IN_PROGRESS", "BLOCKED"):
            raise Invalid(f"{tid} is {t['status']}; only open tasks can be reassigned")
        if t["owner_id"] == a.new_owner_id:
            raise Invalid(f"{tid} already belongs to {a.new_owner_id}")
        tasks.append(t)
    skills = {conn.execute("SELECT skill FROM task_type_ref WHERE task_type=?", (t["task_type"],)).fetchone()[0] for t in tasks}
    person = None
    for skill in skills:
        eligible = staff_with(conn, clock, skill)
        person = next((e for e in eligible if e["staff_id"] == a.new_owner_id), None)
        if not person:
            raise Invalid(f"{why_not(conn, clock, a.new_owner_id, skill)}, so cannot take {skill} work", eligible=eligible)
    hours = sum(t["work_units"] / conn.execute("SELECT rate_per_hour FROM task_type_ref WHERE task_type=?", (t["task_type"],)).fetchone()[0] for t in tasks)
    warnings = owner_warnings(conn, clock, person, tasks[0]["task_type"], 0)
    open_h = conn.execute("""SELECT COALESCE(SUM(t.work_units/f.rate_per_hour),0) FROM task_task t JOIN task_type_ref f USING(task_type)
                             WHERE t.owner_id=? AND t.status IN ('OPEN','IN_PROGRESS','BLOCKED')""", (a.new_owner_id,)).fetchone()[0]
    cap = conn.execute("SELECT productive_hours FROM hr_shift WHERE shift_code=?", (person["shift_code"],)).fetchone()[0]
    if open_h + hours > cap and not any("productive hours" in w for w in warnings):
        warnings.append(f"{person['name']} would have {open_h + hours:.1f} h of open work against {cap:g} productive hours on shift.")
    summary = f"the reassignment of {len(tasks)} task(s) ({', '.join(t['task_id'] for t in tasks)}) to {person['name']}."
    card = [("Mode", "Reassign work"), ("Tasks", "; ".join(f"{t['task_id']} {t['title']}" for t in tasks)), ("New owner", person["name"]), ("Reason", a.reason),
            ("Effect", "Each task changes owner and gets a history entry"), ("Notice", f"{person['name']} is notified")]
    data = {"mode": "REASSIGN", "tasks": tasks, "new_owner_id": a.new_owner_id, "reason": a.reason, "summary": f"I've moved {summary}"}
    return Draft(keep(mode="REASSIGN", task_ids=[t["task_id"] for t in tasks], new_owner_id=a.new_owner_id, reason=a.reason), data, f"Reassign to {person['name']}", card, warnings)


# ------------------------------------------------------------------ ACT-28
class Act28Args(BaseModel):
    ticket_type: Literal["MAINTENANCE", "SAFETY"] | None = None
    target_kind: Literal["EQUIPMENT", "ZONE"] | None = None
    target_id: str | None = Field(None, description="Equipment id like FLT-2, or zone code like RSV-B")
    description: str | None = None
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] | None = None
    owner_id: str | None = Field(None, description="Staff id of the owner. Default: the shift supervisor")


def commit_ticket(conn, clock, d, corr):
    tkt = next_id(conn, "TKT")
    insert(conn, "task_ticket", dict(tkt_id=tkt, ticket_type=d["ticket_type"], target_kind=d["target_kind"], target_id=d["target_id"], severity=d["severity"],
                                     status="OPEN", owner_id=d["owner_id"], description=d["description"], created_at=clock.now_iso()))
    history(conn, clock, corr, tkt, "Raised by the copilot after manager approval", new="OPEN", new_owner=d["owner_id"])
    notify(conn, clock, corr, d["owner_id"], f"New {d['severity']} {d['ticket_type'].lower()} ticket {tkt}", f"{d['target_id']}: {d['description']}", tkt, "TICKET")
    return Result(tkt, f"I've raised a {d['severity']} {d['ticket_type'].lower()} ticket for {d['target_id']} and assigned it to {d['owner_name']}.")


@action("ACT-28", "Raise a maintenance or safety ticket for a piece of equipment or a zone", Act28Args, commit=commit_ticket,
        read_back=lambda conn, ref: one(conn, "SELECT * FROM task_ticket WHERE tkt_id=?", ref))
def prepare_ticket(conn, clock, a: Act28Args) -> Draft:
    missing = {k: v for k, v in {"ticket_type": ["MAINTENANCE", "SAFETY"], "target_id": "the equipment id or zone code", "description": "what is wrong",
                                 "severity": ["LOW", "MEDIUM", "HIGH", "CRITICAL"]}.items() if getattr(a, k) is None}
    need(missing)
    tid = a.target_id.upper()
    kind = a.target_kind or ("EQUIPMENT" if one(conn, "SELECT 1 AS x FROM wms_equipment WHERE equipment_id=?", tid) else "ZONE")
    ok = one(conn, "SELECT 1 AS x FROM wms_equipment WHERE equipment_id=? AND active=1", tid) if kind == "EQUIPMENT" else \
        one(conn, "SELECT 1 AS x FROM wms_zone WHERE zone_code=? AND wh_id='WH-01'", tid)
    if not ok:
        raise Invalid(f"{tid} is not a known {kind.lower()} in this warehouse")
    dup = one(conn, "SELECT tkt_id FROM task_ticket WHERE ticket_type=? AND target_id=? AND status IN ('OPEN','IN_PROGRESS','ESCALATED')", a.ticket_type, tid)
    if dup:
        raise Conflict(f"An open {a.ticket_type.lower()} ticket for {tid} already exists: {dup['tkt_id']}", existing_ref=dup["tkt_id"])
    if a.owner_id:
        owner = one(conn, "SELECT staff_id, full_name AS name FROM hr_staff WHERE staff_id=? AND active=1", a.owner_id)
        if not owner:
            raise Invalid(f"{a.owner_id} is not an active member of staff")
    else:
        owner = supervisor(conn, clock)
        if not owner:
            need({"owner_id": "no supervisor is on shift; name an owner"})
    data = {"ticket_type": a.ticket_type, "target_kind": kind, "target_id": tid, "severity": a.severity, "description": a.description,
            "owner_id": owner["staff_id"], "owner_name": owner["name"]}
    card = [("Type", a.ticket_type), ("Target", f"{kind.lower()} {tid}"), ("Severity", a.severity), ("Issue", a.description),
            ("Owner", owner["name"] + ("" if a.owner_id else " (shift supervisor)")), ("Notice", f"{owner['name']} is notified")]
    return Draft(keep(ticket_type=a.ticket_type, target_kind=kind, target_id=tid, description=a.description, severity=a.severity, owner_id=owner["staff_id"]), data,
                 f"{a.severity} {a.ticket_type.lower()} ticket for {tid}", card, proposed=[] if a.owner_id else ["owner_id"])