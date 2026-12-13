"""Insight plumbing. Every insight is plain code: SQL + arithmetic. The model never computes a figure (NFR-1)."""
from dataclasses import dataclass
from typing import Callable

from pydantic import BaseModel

from app.db import apply_clock

REGISTRY: dict[str, "Insight"] = {}


class NoArgs(BaseModel):
    pass


@dataclass(frozen=True)
class Insight:
    code: str
    description: str
    args: type[BaseModel]
    fn: Callable


def insight(code: str, description: str, args: type[BaseModel] = NoArgs):
    def register(fn):
        REGISTRY[code] = Insight(code, description, args, fn)
        return fn
    return register


def run(code: str, conn, clock, **kwargs) -> dict:
    """The one entry point: validate args, set the business date, call the insight."""
    spec = REGISTRY[code]
    apply_clock(conn, clock)
    return spec.fn(conn, clock, spec.args(**kwargs))


def rows(conn, sql: str, *params) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params)]


def setting(conn, key: str) -> int:
    return int(conn.execute("SELECT value FROM sys_setting WHERE key=?", (key,)).fetchone()[0])


def suggestion(ref: str, reason: str, **target) -> dict:
    """A non-binding recommendation pointing at an ACT-xx (or a follow-up insight). Never executed."""
    return {"ref": ref, "reason": reason, "target": target}


def envelope(code: str, clock, *, items, rule: str, metrics=None, missing=None, suggestions=None,
             period=None, status=None) -> dict:
    """Standard result (IC-1..IC-4): as-of time, rule used, missing data named, at most 3 suggestions."""
    return {
        "capability": code,
        "status": status or ("ok" if items else "empty"),
        "as_of": clock.local(clock.now_iso()) + " IST",
        "period": period,
        "rule": rule,
        "items": items,
        "metrics": metrics or {},
        "missing": missing or [],
        "suggestions": (suggestions or [])[:3],
    }