"""The web API. Thin: every route calls the Copilot (agents + approval) or a read-only query. Nothing here writes business data except through
Copilot.decide, which only the Approve button reaches. Local demo: no login, bind to 127.0.0.1."""
import json
import re
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import engine, memory, recommend
from app.config import Settings, load_settings
from app.db import apply_clock, connect
from app.records import get_record
from app.service import Copilot

STATIC = Path(__file__).parent / "static"
CID = re.compile(r"^CNV-[A-Za-z0-9_-]{1,40}$")


class ChatIn(BaseModel):
    conversation_id: str
    message: str = Field(min_length=1, max_length=2000)


class DecideIn(BaseModel):
    conversation_id: str
    preview_id: str
    decision: str = Field(pattern="^(approve|reject|edit)$")
    content_hash: str | None = None
    changes: dict | None = None


class RecIn(BaseModel):
    conversation_id: str
    action_code: str
    inputs: dict = {}
    extra: dict = {}          # what the manager filled in for the missing fields


def create_app(settings: Settings, copilot: Copilot) -> FastAPI:
    app = FastAPI(title="Warehouse Manager Copilot")
    lock = threading.Lock()   # one run at a time: the demo shares one SQLite file and one checkpoint file

    @contextmanager
    def db():
        conn = connect(settings.db_path)
        apply_clock(conn, copilot.clock)
        try:
            yield conn
        finally:
            conn.close()

    def cid(value: str) -> str:
        if not CID.match(value):
            raise HTTPException(400, "Bad conversation id")
        return value

    def with_inputs(conn, out: dict) -> dict:
        """Attach the editable inputs of the pending preview so the UI can offer Edit."""
        card = out.get("preview")
        if card:
            row = conn.execute("SELECT payload_json FROM sys_preview WHERE preview_id=?", (card["preview_id"],)).fetchone()
            inputs = json.loads(row[0])["inputs"] if row else {}
            card["inputs"] = {k: v for k, v in inputs.items() if isinstance(v, (str, int, float))}
        return out

    @app.get("/api/health")
    def health():
        return {"ok": True, "now": copilot.clock.local(copilot.clock.now_iso()) + " IST"}

    @app.post("/api/chat")
    def chat(body: ChatIn):
        with lock:
            out = copilot.message(cid(body.conversation_id), body.message.strip())
        with db() as conn:
            return with_inputs(conn, out)

    @app.post("/api/decide")
    def decide(body: DecideIn):
        with lock:
            out = copilot.decide(cid(body.conversation_id), body.preview_id, body.decision, body.content_hash, body.changes)
        with db() as conn:
            return with_inputs(conn, out)

    @app.get("/api/state")
    def state(conversation_id: str):
        cid(conversation_id)
        with db() as conn:
            turns = [{"role": r["role"], "text": r["text"], "at": r["created_at"]} for r in
                     conn.execute("SELECT role, text, created_at FROM sys_turn WHERE conversation_id=? ORDER BY turn_no", (conversation_id,))]
            return with_inputs(conn, {"turns": turns, "preview": engine.pending(conn, conversation_id)})

    @app.get("/api/recommendations")
    def recommendations():
        with db() as conn:
            return {"as_of": copilot.clock.local(copilot.clock.now_iso()) + " IST", "items": recommend.recommendations(conn, copilot.clock)}

    @app.post("/api/recommendations/preview")
    def recommendation_preview(body: RecIn):
        with lock, db() as conn:
            memory.ensure_conversation(conn, copilot.clock, cid(body.conversation_id))
            out = recommend.prepare(conn, copilot.clock, body.conversation_id, "COR-" + uuid.uuid4().hex[:10], body.action_code, body.inputs, body.extra)
            if out["state"] == "waiting_approval":
                memory.add_turn(conn, copilot.clock, body.conversation_id, "COPILOT", f"[Prepared a preview from a recommendation: {out['preview']['title']}]")
            return with_inputs(conn, out)

    @app.get("/api/records/{ref}")
    def record(ref: str):
        with db() as conn:
            return get_record(conn, ref)

    @app.get("/api/created")
    def created(limit: int = Query(50, ge=1, le=200)):
        with db() as conn:
            return {"items": [dict(r) for r in conn.execute(
                "SELECT result_ref AS ref, action_code, decided_at FROM sys_preview WHERE status='APPROVED' ORDER BY decided_at DESC, preview_id DESC LIMIT ?", (limit,))]}

    @app.get("/api/outbox")
    def outbox(limit: int = Query(50, ge=1, le=200)):
        with db() as conn:
            return {"items": [dict(r) for r in conn.execute(
                """SELECT msg_id, msg_kind, recipient_id, subject, body, linked_ref, created_at FROM task_outbox ORDER BY created_at DESC, msg_id DESC LIMIT ?""", (limit,))]}

    @app.get("/api/audit")
    def audit_log(limit: int = Query(100, ge=1, le=500)):
        with db() as conn:
            return {"items": [dict(r) for r in conn.execute(
                "SELECT audit_id, ts, actor, event_type, entity_ref, detail_json FROM sys_audit ORDER BY ts DESC, audit_id DESC LIMIT ?", (limit,))]}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def app_from_env() -> FastAPI:
    """uvicorn app.api:app_from_env --factory"""
    from app.clock import Clock
    from app.llm import build_llm
    from app.service import make_checkpointer
    s = load_settings()
    return create_app(s, Copilot(s, build_llm(s), Clock.from_override(s.clock_override, s.timezone), make_checkpointer(s.checkpoint_path)))