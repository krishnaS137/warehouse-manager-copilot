"""Tools the agents may call. Built from the two registries, so adding an insight or an action adds a tool automatically (DRY).
Insights agent: read tools only. Execution agent: lookups plus prepare_* tools. There is deliberately no tool that approves or writes."""
from dataclasses import dataclass
from typing import Callable, Literal

from pydantic import BaseModel, Field

from app import engine
from app.actions import ACTIONS
from app.actions.base import ActionError, many
from app.insights import REGISTRY, run
from app.records import get_record

KEEP = {"type", "description", "enum", "properties", "required", "items"}


def clean_schema(s: dict, defs: dict | None = None) -> dict:
    """Pydantic JSON schema -> the small subset every provider accepts (no anyOf, $ref, titles, defaults, bounds)."""
    defs = s.get("$defs", {}) if defs is None else defs
    if "$ref" in s:
        return clean_schema(defs[s["$ref"].split("/")[-1]], defs)
    if "anyOf" in s:
        options = [o for o in s["anyOf"] if o.get("type") != "null"]
        return clean_schema({**{k: v for k, v in s.items() if k != "anyOf"}, **(options[0] if options else {})}, defs)
    out = {}
    for k, v in s.items():
        if k == "properties":
            out[k] = {name: clean_schema(p, defs) for name, p in v.items()}
        elif k == "items":
            out[k] = clean_schema(v, defs)
        elif k in KEEP:
            out[k] = v
    return out


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: type[BaseModel]
    fn: Callable                       # (validated args) -> dict
    view: Callable | None = None       # what the model sees, when that should be shorter than the full result

    def spec(self) -> dict:
        return {"name": self.name, "description": self.description, "parameters": clean_schema(self.args.model_json_schema())}


def tool_name(code: str) -> str:
    return code.lower().replace("-", "_")


def shrink(envelope: dict, limit: int = 15) -> dict:
    items = envelope.get("items", [])
    if len(items) <= limit:
        return envelope
    return {**envelope, "items": items[:limit], "items_total": len(items), "note": f"only the first {limit} of {len(items)} items are shown here"}


def insight_tools(deps) -> list[Tool]:
    return [Tool(tool_name(code), f"{code}: {spec.description}", spec.args,
                 (lambda a, code=code: run(code, deps.conn, deps.clock, **a.model_dump())), shrink)
            for code, spec in REGISTRY.items()]


class FindStaff(BaseModel):
    name: str | None = Field(None, description="Part of the person's name, e.g. Ravi")
    skill: str | None = Field(None, description="Required skill, e.g. FORKLIFT, PICKING, RECEIVING")


class FindSku(BaseModel):
    query: str = Field(description="Part of a SKU name or its id, e.g. coffee or SKU-1008")


class GetRecord(BaseModel):
    ref: str = Field(description="A reference ID such as TSK-000123")


class FindContact(BaseModel):
    kind: Literal["SUPPLIER", "CARRIER"] | None = None
    name: str | None = Field(None, description="Part of the company name")


class FindDock(BaseModel):
    direction: Literal["INBOUND", "OUTBOUND"] | None = None


class FindPlace(BaseModel):
    query: str | None = Field(None, description="Part of an equipment or zone name, e.g. forklift or reserve")


def lookup_tools(deps) -> list[Tool]:
    def find_staff(a):
        rows = many(deps.conn, """SELECT s.staff_id, s.full_name AS name, r.shift_code, r.status AS today,
                                  (SELECT group_concat(skill) FROM hr_staff_skill k WHERE k.staff_id=s.staff_id) AS skills
                                  FROM hr_staff s LEFT JOIN hr_roster r ON r.staff_id=s.staff_id AND r.work_date=?
                                  WHERE s.active=1 AND (? IS NULL OR s.full_name LIKE '%'||?||'%')
                                    AND (? IS NULL OR EXISTS (SELECT 1 FROM hr_staff_skill k WHERE k.staff_id=s.staff_id AND k.skill=?))
                                  ORDER BY s.staff_id""", deps.clock.business_date(), a.name, a.name, a.skill and a.skill.upper(),
                    a.skill and a.skill.upper())
        return {"staff": rows}

    def find_sku(a):
        return {"skus": many(deps.conn, """SELECT sku_id, name, category, (SELECT bin_id FROM wms_bin WHERE home_sku_id=k.sku_id) AS picking_bin
                                           FROM wms_sku k WHERE sku_id=? OR name LIKE '%'||?||'%' ORDER BY sku_id LIMIT 10""", a.query.upper(), a.query)}

    def find_contact(a):
        return {"contacts": many(deps.conn, """SELECT contact_id, kind, name, contact_person, email IS NOT NULL AS has_email FROM tms_contact
                                               WHERE kind IN ('SUPPLIER','CARRIER') AND (? IS NULL OR kind=?) AND (? IS NULL OR name LIKE '%'||?||'%')
                                               ORDER BY contact_id""", a.kind, a.kind, a.name, a.name)}

    def find_dock(a):
        return {"docks": many(deps.conn, "SELECT dock_id, direction FROM tms_dock WHERE active=1 AND (? IS NULL OR direction=?) ORDER BY dock_id", a.direction, a.direction)}

    def find_place(a):
        return {"equipment": many(deps.conn, "SELECT equipment_id, name, equipment_type FROM wms_equipment WHERE active=1 AND (? IS NULL OR name LIKE '%'||?||'%') ORDER BY 1", a.query, a.query),
                "zones": many(deps.conn, "SELECT zone_code, name, zone_type FROM wms_zone WHERE wh_id='WH-01' AND (? IS NULL OR name LIKE '%'||?||'%') ORDER BY 1", a.query, a.query)}

    return [Tool("find_contact", "Look up suppliers and carriers (ids, contact person, whether an email exists).", FindContact, find_contact),
            Tool("find_dock", "List the active docks, inbound or outbound.", FindDock, find_dock),
            Tool("find_place", "Look up equipment ids and zone codes by name.", FindPlace, find_place),
            Tool("find_staff", "Look up staff by name and/or skill, with today's roster status. Use it to resolve first names like 'Ravi'.", FindStaff, find_staff),
            Tool("find_sku", "Look up SKUs by name or id, with their picking bin.", FindSku, find_sku),
            Tool("get_record", "Fetch a created record (task, ticket, message) by its reference ID.", GetRecord,
                 lambda a: get_record(deps.conn, a.ref))]


def prepare_tools(deps) -> list[Tool]:
    """One prepare_* tool per action. It can only store a PENDING preview: approving is a button the manager presses."""
    def make(code, spec):
        def prepare(a):
            try:
                card = engine.create_preview(deps.conn, deps.clock, deps.conversation_id, deps.correlation_id, code,
                                             a.model_dump(exclude_none=True))
            except ActionError as e:
                return {"status": e.status, "message": e.message, **e.data}
            return {"status": "ready", "preview": card, "note": "The preview is now shown to the manager for approval."}
        return Tool("prepare_" + tool_name(code), f"{code}: {spec.description}. Only prepares a preview.", spec.args, prepare)
    return [make(code, spec) for code, spec in ACTIONS.items()]