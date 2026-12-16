"""FastAPI server with server-enforced preview lock, deterministic approvals, and static UI."""
from __future__ import annotations

import json
import sqlite3
import uuid
import weakref
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel

from app.agent.gateway import ModelGateway
from app.agent.graph import run_chat_turn, run_preview_revision_turn
from app.agent.tools import load_working_memory
from app.clock import Clock
from app.config import Settings, load_settings
from app.db import apply_clock, connect, transaction
from app.insights import (
    ins_01_inbound_status,
    ins_02_daily_plan_comparison,
    ins_03_order_risk,
    ins_04_sku_and_pick_bin_stock,
    ins_05_zone_capacity,
    ins_06_stock_age_expiry,
    ins_07_count_discrepancies,
    ins_08_picking_performance,
    ins_09_staffing_workload,
    ins_10_operational_priorities,
    lookup_records,
)
from app.previews import append_turn, decide_preview, ensure_conversation, get_pending_preview, get_preview

INSIGHT_FUNCS = {
    "INS-01": ins_01_inbound_status,
    "INS-02": ins_02_daily_plan_comparison,
    "INS-03": ins_03_order_risk,
    "INS-04": ins_04_sku_and_pick_bin_stock,
    "INS-05": ins_05_zone_capacity,
    "INS-06": ins_06_stock_age_expiry,
    "INS-07": ins_07_count_discrepancies,
    "INS-08": ins_08_picking_performance,
    "INS-09": ins_09_staffing_workload,
    "INS-10": ins_10_operational_priorities,
}


class ChatMessageIn(BaseModel):
    message: str
    client_request_id: str | None = None


class PreviewApproveIn(BaseModel):
    expected_content_hash: str


class PreviewRejectIn(BaseModel):
    expected_content_hash: str
    reason: str | None = None


class PreviewEditIn(BaseModel):
    expected_content_hash: str
    edit_patch: dict[str, Any]


class PreviewReviseIn(BaseModel):
    expected_content_hash: str
    instruction: str


def create_app(
    settings: Settings | None = None,
    clock: Clock | None = None,
    gateway: ModelGateway | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    shared_gateway = gateway or ModelGateway(cfg)
    ckpt_state: dict[str, Any] = {"conn": None, "saver": None}

    def _close_ckpt() -> None:
        c = ckpt_state.get("conn")
        if c is not None:
            ckpt_state["conn"] = None
            ckpt_state["saver"] = None
            try:
                c.close()
            except Exception:
                pass

    def _get_saver() -> SqliteSaver:
        if ckpt_state["saver"] is None:
            ckpt_path = cfg.checkpoint_db_path
            if ckpt_path != ":memory:":
                Path(ckpt_path).parent.mkdir(parents=True, exist_ok=True)
            c = sqlite3.connect(ckpt_path, check_same_thread=False)
            ckpt_state["conn"] = c
            ckpt_state["saver"] = SqliteSaver(c)
        return ckpt_state["saver"]

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            _close_ckpt()

    app = FastAPI(title="Warehouse Manager Copilot", version="1.0.0", lifespan=lifespan)
    weakref.finalize(app, _close_ckpt)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.gateway = shared_gateway

    def _clock() -> Clock:
        return clock or Clock.from_override(cfg.clock_override, tz=cfg.timezone)

    def _gateway() -> ModelGateway:
        return shared_gateway

    def _conn():
        c = connect(cfg.db_path)
        apply_clock(c, _clock())
        return c

    @app.get("/api/health")
    def health():
        clk = _clock()
        return {"status": "ok", "as_of": clk.now_iso(), "business_date": clk.business_date()}

    @app.get("/api/conversations")
    def list_conversations():
        conn = _conn()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM sys_conversation ORDER BY created_at DESC LIMIT 30")]
            return {"conversations": rows}
        finally:
            conn.close()

    @app.post("/api/conversations")
    def create_conversation():
        clk = _clock()
        cid = f"conv-{uuid.uuid4().hex[:10]}"
        conn = _conn()
        try:
            with transaction(conn):
                ensure_conversation(conn, clk, cid)
            return {"conversation_id": cid, "created_at": clk.now_iso()}
        finally:
            conn.close()

    @app.get("/api/conversations/{conversation_id}")
    def get_conversation(conversation_id: str):
        conn = _conn()
        try:
            row = conn.execute("SELECT * FROM sys_conversation WHERE conversation_id=?", (conversation_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Conversation not found")
            turns = [dict(r) for r in conn.execute("SELECT turn_no, role, text, created_at FROM sys_turn WHERE conversation_id=? ORDER BY turn_no ASC", (conversation_id,))]
            pending = get_pending_preview(conn, conversation_id)
            mem = load_working_memory(conn, conversation_id)
            return {"conversation_id": conversation_id, "created_at": row["created_at"], "turns": turns, "pending_preview": pending, "working_memory": mem}
        finally:
            conn.close()

    @app.post("/api/conversations/{conversation_id}/messages")
    def post_message(conversation_id: str, body: ChatMessageIn):
        if not body.message.strip():
            raise HTTPException(status_code=400, detail="Message cannot be empty")
        clk = _clock()
        conn = _conn()
        try:
            pending = get_pending_preview(conn, conversation_id)
            if pending is not None:
                raise HTTPException(
                    status_code=409,
                    detail={"status": "waiting_approval", "reason": "Approve, edit, or reject the pending preview before sending new chat messages.", "preview": pending},
                )
            corr_id = body.client_request_id or f"corr-{uuid.uuid4().hex[:12]}"
            res = run_chat_turn(
                conn, clk, cfg, _gateway(), conversation_id, body.message.strip(),
                correlation_id=corr_id, checkpointer=_get_saver(),
            )
            return res
        finally:
            conn.close()

    @app.get("/api/conversations/{conversation_id}/preview")
    def fetch_pending_preview(conversation_id: str):
        conn = _conn()
        try:
            return {"preview": get_pending_preview(conn, conversation_id)}
        finally:
            conn.close()

    @app.post("/api/previews/{preview_id}/approve")
    def approve_preview(preview_id: str, body: PreviewApproveIn):
        clk = _clock()
        corr_id = f"corr-{uuid.uuid4().hex[:12]}"
        conn = _conn()
        try:
            prv = get_preview(conn, preview_id)
            res = decide_preview(conn, clk, preview_id, "approve", body.expected_content_hash, corr_id)
            if res["status"] == "invalid":
                raise HTTPException(status_code=400, detail=res)
            if prv:
                if res["status"] == "committed" and not res.get("replayed"):
                    append_turn(conn, clk, prv["conversation_id"], "COPILOT", f"Approved and completed: {prv['summary']}")
                elif res["status"] == "stale":
                    suffix = " An updated preview is ready for review." if res.get("fresh_preview") else ""
                    append_turn(conn, clk, prv["conversation_id"], "COPILOT", f"Could not apply the change because warehouse state changed: {res['reason']}{suffix}")
            return {**res, "correlation_id": corr_id}
        finally:
            conn.close()

    @app.post("/api/previews/{preview_id}/reject")
    def reject_preview(preview_id: str, body: PreviewRejectIn):
        clk = _clock()
        corr_id = f"corr-{uuid.uuid4().hex[:12]}"
        conn = _conn()
        try:
            prv = get_preview(conn, preview_id)
            res = decide_preview(conn, clk, preview_id, "reject", body.expected_content_hash, corr_id, reason=body.reason)
            if res["status"] == "invalid":
                raise HTTPException(status_code=400, detail=res)
            if prv and res["status"] == "rejected":
                append_turn(conn, clk, prv["conversation_id"], "COPILOT", "Proposal rejected. No warehouse records were changed.")
            return {**res, "correlation_id": corr_id}
        finally:
            conn.close()

    @app.post("/api/previews/{preview_id}/edit")
    def edit_preview(preview_id: str, body: PreviewEditIn):
        clk = _clock()
        corr_id = f"corr-{uuid.uuid4().hex[:12]}"
        conn = _conn()
        try:
            res = decide_preview(conn, clk, preview_id, "edit", body.expected_content_hash, corr_id, edit_patch=body.edit_patch)
            if res["status"] in ("invalid", "needs_input", "conflict"):
                raise HTTPException(status_code=400, detail=res)
            return {**res, "correlation_id": corr_id}
        finally:
            conn.close()

    @app.post("/api/previews/{preview_id}/revise")
    def revise_preview(preview_id: str, body: PreviewReviseIn):
        clk = _clock()
        corr_id = f"corr-{uuid.uuid4().hex[:12]}"
        instruction = body.instruction.strip()
        if not instruction:
            raise HTTPException(status_code=400, detail={"status": "invalid", "reason": "Please enter what you would like to change or ask."})
        conn = _conn()
        try:
            res = run_preview_revision_turn(conn, clk, cfg, _gateway(), preview_id, body.expected_content_hash, instruction, correlation_id=corr_id)
            if res["status"] == "invalid":
                raise HTTPException(status_code=400, detail=res)
            return {**res, "correlation_id": corr_id}
        finally:
            conn.close()

    @app.get("/api/records/{kind}")
    def get_records(kind: str, limit: int = Query(30, ge=1, le=100)):
        conn = _conn()
        try:
            res = lookup_records(conn, _clock(), kind, None, limit)
            if res["status"] == "error":
                raise HTTPException(status_code=400, detail=res["error"])
            return res
        finally:
            conn.close()

    @app.get("/api/records/{kind}/{ref_id}")
    def get_record_by_id(kind: str, ref_id: str):
        conn = _conn()
        try:
            res = lookup_records(conn, _clock(), kind, ref_id, 1)
            if res["status"] == "error":
                raise HTTPException(status_code=400, detail=res["error"])
            if res["count"] == 0:
                raise HTTPException(status_code=404, detail=f"{kind} {ref_id} not found")
            return res["records"][0]
        finally:
            conn.close()

    @app.get("/api/outbox")
    def get_outbox(limit: int = Query(50, ge=1, le=100)):
        conn = _conn()
        try:
            sql = (
                "SELECT o.*, "
                "COALESCE(st.full_name, c.name, o.recipient_id) AS recipient_name, "
                "COALESCE(c.contact_person, st.shift_code || ' shift', c.kind) AS recipient_role, "
                "c.email AS recipient_email "
                "FROM task_outbox o "
                "LEFT JOIN hr_staff st ON st.staff_id = o.recipient_id "
                "LEFT JOIN tms_contact c ON c.contact_id = o.recipient_id "
                "ORDER BY o.created_at DESC, o.msg_id DESC LIMIT ?"
            )
            rows = [dict(r) for r in conn.execute(sql, (limit,))]
            return {"messages": rows}
        finally:
            conn.close()

    @app.get("/api/audit")
    def get_audit(limit: int = Query(80, ge=1, le=200)):
        conn = _conn()
        try:
            entity_names: dict[str, str] = {}
            for r in conn.execute("SELECT staff_id, full_name FROM hr_staff"):
                entity_names[r["staff_id"]] = r["full_name"]
            for r in conn.execute("SELECT sku_id, name FROM wms_sku"):
                entity_names[r["sku_id"]] = r["name"]
            for r in conn.execute("SELECT contact_id, name FROM tms_contact"):
                entity_names[r["contact_id"]] = r["name"]
            for r in conn.execute(
                "SELECT o.order_id, c.name AS customer_name FROM erp_order o JOIN erp_customer c ON c.customer_id=o.customer_id"
            ):
                entity_names[r["order_id"]] = f"{r['customer_name']} order"
            for r in conn.execute(
                "SELECT d.delivery_id, c.name AS supplier_name FROM tms_delivery d JOIN tms_contact c ON c.contact_id=d.supplier_id"
            ):
                entity_names[r["delivery_id"]] = f"{r['supplier_name']} delivery"
            for r in conn.execute("SELECT zone_code, name FROM wms_zone"):
                entity_names[r["zone_code"]] = r["name"]

            rows = []
            for r in conn.execute("SELECT * FROM sys_audit ORDER BY ts DESC, audit_id DESC LIMIT ?", (limit,)):
                d = dict(r)
                if d.get("detail_json"):
                    d["detail"] = json.loads(d["detail_json"])
                rows.append(d)
            return {"events": rows, "entity_names": entity_names}
        finally:
            conn.close()

    @app.get("/api/pulse")
    def get_pulse():
        clk = _clock()
        conn = _conn()
        try:
            i10 = ins_10_operational_priorities(conn, clk)
            i1 = ins_01_inbound_status(conn, clk)
            i3 = ins_03_order_risk(conn, clk)
            i4 = ins_04_sku_and_pick_bin_stock(conn, clk)
            return {
                "priorities": len(i10.get("items", [])),
                "overdue": i1.get("metrics", {}).get("overdue", 0),
                "atRisk": i3.get("metrics", {}).get("at_risk_count", 0),
                "lowBins": i4.get("metrics", {}).get("low_pick_bins", 0),
            }
        finally:
            conn.close()

    @app.get("/api/insights/{code}")
    def direct_insight(code: str):
        fn = INSIGHT_FUNCS.get(code.upper())
        if not fn:
            raise HTTPException(status_code=404, detail=f"Unknown insight code {code}")
        conn = _conn()
        try:
            return fn(conn, _clock())
        finally:
            conn.close()

    dist_dir = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
    if dist_dir.exists():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="ui")

    return app


app = create_app()