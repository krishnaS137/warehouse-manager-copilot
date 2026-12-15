"""Action plumbing. An action is plain code in three steps:
prepare (resolve and check, proposing defaults) -> validate (re-check the stored preview) -> commit (the write).
The model can only ask for a preview. It can never commit (AC-4)."""
import json
from dataclasses import dataclass, field
from typing import Callable

from pydantic import BaseModel

ACTIONS: dict[str, "Action"] = {}


class ActionError(Exception):
    """A business-rule outcome the manager must hear about. status becomes the tool/engine result status."""
    status = "error"

    def __init__(self, message: str, **data):
        super().__init__(message)
        self.message, self.data = message, data


class NeedsInput(ActionError):
    status = "needs_input"


class Conflict(ActionError):
    status = "conflict"


class Invalid(ActionError):
    status = "invalid"


@dataclass
class Draft:
    inputs: dict          # the resolved arguments: what an Edit changes
    data: dict            # everything commit needs (stored with the preview and covered by its hash)
    title: str
    lines: list           # [(label, value)] shown on the preview card
    warnings: list = field(default_factory=list)
    proposed: list = field(default_factory=list)   # input keys that code chose, not the manager: re-proposed if the preview goes stale


@dataclass
class Result:
    ref: str              # the reference ID returned to the manager
    message: str          # plain-English sentence, without the ID


@dataclass(frozen=True)
class Action:
    code: str
    description: str
    args: type[BaseModel]
    prepare: Callable     # (conn, clock, args) -> Draft, or raises NeedsInput / Conflict / Invalid
    validate: Callable    # (conn, clock, data) -> None, or raises Conflict / Invalid
    commit: Callable      # (conn, clock, data, correlation_id) -> Result   (runs inside the engine's transaction)
    read_back: Callable   # (conn, ref) -> dict | None


VOLATILE = ("due_at",)     # derived from "now", so it may differ between preview and approval


def revalidate(prepare, args_model):
    """The default strict re-check at approval: prepare again from the same inputs against today's rows.
    Any business-rule failure, or any change in what would be written, makes the preview stale (D4)."""
    def stable(data):
        return json.dumps({k: v for k, v in data.items() if k not in VOLATILE}, sort_keys=True, default=str)

    def check(conn, clock, data):
        try:
            fresh = prepare(conn, clock, args_model(**data["_inputs"]))
        except ActionError as e:
            raise Conflict(e.message, **e.data)
        if stable(fresh.data) != stable(data):
            raise Conflict("The stock, bookings or statuses behind this preview changed, so it needs a fresh preview")
    return check


def action(code: str, description: str, args: type[BaseModel], *, commit, read_back, validate=None):
    """Register an action. validate is optional: by default approval re-runs prepare and compares (see revalidate)."""
    def register(prepare):
        def prep(conn, clock, a):
            draft = prepare(conn, clock, a)
            draft.data["_inputs"] = draft.inputs
            return draft
        ACTIONS[code] = Action(code, description, args, prep, validate or revalidate(prep, args), commit, read_back)
        return prepare
    return register


def one(conn, sql: str, *params) -> dict | None:
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


def many(conn, sql: str, *params) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params)]