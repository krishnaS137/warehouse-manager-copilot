import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from app.clock import Clock

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"
SQL_FILES = ("schema.sql", "guards.sql", "reference.sql")


def connect(path: str | Path) -> sqlite3.Connection:
    """One connection per request. Autocommit mode: we open transactions ourselves."""
    target = str(path)
    if target != ":memory:":
        Path(target).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    for name in SQL_FILES:
        conn.executescript((SQL_DIR / name).read_text(encoding="utf-8"))
    conn.execute("PRAGMA foreign_keys = ON")


def reset_db(path: str | Path, clock: Clock | None = None) -> sqlite3.Connection:
    """Drop an existing SQLite file (and WAL/SHM sidecars), then re-create schema + reference data."""
    target = str(path)
    if target != ":memory:":
        db_file = Path(target)
        for suffix in ("", "-wal", "-shm"):
            p = Path(f"{db_file}{suffix}")
            if p.exists():
                p.unlink()
    conn = connect(target)
    init_db(conn)
    apply_clock(conn, clock or Clock())
    return conn


def maybe_fail(point: str) -> None:
    """Test-only pre-commit failure hook controlled by FAIL_WRITE_AT (UJ-11)."""
    configured = os.environ.get("FAIL_WRITE_AT", "").strip()
    if configured and configured == point:
        raise RuntimeError(f"injected write failure at {point}")


@contextmanager
def transaction(conn: sqlite3.Connection):
    """All-or-nothing write block (D13). Any exception rolls everything back."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def next_id(conn: sqlite3.Connection, prefix: str) -> str:
    """TSK-000123 style IDs. Call inside the writing transaction."""
    row = conn.execute(
        "UPDATE sys_counter SET next_no = next_no + 1 WHERE prefix = ? RETURNING next_no - 1",
        (prefix,),
    ).fetchone()
    if row is None:
        raise KeyError(f"unknown id prefix: {prefix}")
    return f"{prefix}-{row[0]:06d}"


def apply_clock(conn: sqlite3.Connection, clock: Clock) -> None:
    """Views read the business date from sys_clock; call at the start of every request."""
    conn.execute(
        "INSERT INTO sys_clock(id, business_date) VALUES (1, ?) "
        "ON CONFLICT(id) DO UPDATE SET business_date = excluded.business_date",
        (clock.business_date(),),
    )


def audit(conn, clock: Clock, correlation_id: str, actor: str, event_type: str,
          entity_ref: str | None = None, detail: dict | None = None) -> str:
    audit_id = next_id(conn, "AUD")
    conn.execute(
        "INSERT INTO sys_audit(audit_id, correlation_id, ts, actor, event_type, entity_ref, detail_json) "
        "VALUES (?,?,?,?,?,?,?)",
        (audit_id, correlation_id, clock.now_iso(), actor, event_type, entity_ref,
         json.dumps(detail) if detail is not None else None),
    )
    return audit_id