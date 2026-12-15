"""The one entry point the UI and the CLI call: message() starts a run, decide() delivers the manager's Approve / Reject / Edit."""
import sqlite3
import uuid

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from app import engine, memory
from app.config import Settings
from app.db import apply_clock, connect
from app.deps import Deps
from app.graph import build_graph, compose
from app.llm import LLMUnavailable

BUSY = "There is a preview waiting for your decision. Please approve, reject or edit it first."
DOWN = "The AI service is not available right now, so I can't work on that. Nothing was changed. Please try again in a minute."
GONE = "That preview is no longer waiting for a decision. Nothing was changed."


def make_checkpointer(path: str) -> SqliteSaver:
    return SqliteSaver(sqlite3.connect(path, check_same_thread=False))


class Copilot:
    def __init__(self, settings: Settings, llm, clock, checkpointer):
        self.s, self.llm, self.clock, self.cp = settings, llm, clock, checkpointer

    def _open(self, conversation_id: str):
        conn = connect(self.s.db_path)
        apply_clock(conn, self.clock)
        memory.ensure_conversation(conn, self.clock, conversation_id)
        deps = Deps(conn, self.clock, self.llm, conversation_id, "COR-" + uuid.uuid4().hex[:10])
        return deps, build_graph(deps, self.cp), {"configurable": {"thread_id": conversation_id}}

    def message(self, conversation_id: str, text: str) -> dict:
        deps, graph, cfg = self._open(conversation_id)
        conn = deps.conn
        try:
            card = engine.pending(conn, conversation_id)
            if card:                                                    # one pending preview per conversation: no new work until decided
                return self._out("waiting_approval", BUSY, card, deps)
            context = f"NOW: {self.clock.local(self.clock.now_iso())} IST\n" + memory.context_block(conn, conversation_id)
            memory.add_turn(conn, self.clock, conversation_id, "MANAGER", text)
            fresh = {"conversation_id": conversation_id, "correlation_id": deps.correlation_id, "message": text, "context": context,
                     "answer": "", "results": [], "exec_text": "", "preview_id": "", "notice": "", "outcome": None, "again": False,
                     "question": "", "refusal": "", "reply": ""}      # reset every per-turn key: the thread keeps old state
            try:
                state = graph.invoke(fresh, cfg)
            except LLMUnavailable:
                return self._out("failed", DOWN, None, deps)
            return self._finish(graph, cfg, state, deps)
        finally:
            conn.close()

    def decide(self, conversation_id: str, preview_id: str, decision: str, expected_hash: str | None = None, changes: dict | None = None) -> dict:
        deps, graph, cfg = self._open(conversation_id)
        conn = deps.conn
        try:
            card = engine.pending(conn, conversation_id)
            if not card or card["preview_id"] != preview_id:
                return self._out("failed", GONE, card, deps)
            memory.add_turn(conn, self.clock, conversation_id, "MANAGER", f"[{decision.upper()} preview {preview_id}]")
            resume = {"decision": decision, "expected_hash": expected_hash or "", "changes": changes or {}}
            if graph.get_state(cfg).next:                               # normal path: resume the paused graph
                state = graph.invoke(Command(resume=resume), cfg)
                return self._finish(graph, cfg, state, deps)
            return self._decide_without_graph(deps, card, resume)       # checkpoint lost: approval is plain code and needs no model
        finally:
            conn.close()

    def pending(self, conversation_id: str) -> dict | None:
        conn = connect(self.s.db_path)
        try:
            return engine.pending(conn, conversation_id)
        finally:
            conn.close()

    # ---- helpers
    def _decide_without_graph(self, deps, card, resume):
        kind, c, corr = resume["decision"], deps.conn, deps.correlation_id
        if kind == "approve":
            out = engine.approve(c, self.clock, card["preview_id"], resume["expected_hash"], corr)
        elif kind == "reject":
            out = engine.reject(c, self.clock, card["preview_id"], corr)
        else:                                                            # edit: a new preview from the old inputs plus the changes
            out = engine.edit(c, self.clock, card["preview_id"], resume["changes"], corr)
            if out["outcome"] == "edited":
                return self._out("waiting_approval", "Updated as you asked. Please review the preview below.", out["card"], deps)
            return self._out("waiting_approval", out["message"], card, deps)
        if out["outcome"] == "stale":                                    # D4: refused, then a fresh preview if it is still feasible
            fresh = engine.refresh(c, self.clock, card["preview_id"], corr)
            if fresh:
                return self._out("waiting_approval", out["message"] + " Here is an updated preview.", fresh, deps)
        self._remember_created(deps, out)
        return self._out("success" if out["outcome"] in ("committed", "rejected") else "failed", out["message"], None, deps)

    def _finish(self, graph, cfg, state, deps) -> dict:
        snap = graph.get_state(cfg)
        values = snap.values
        if snap.next:                                                   # paused at the approval step
            card = engine.card(deps.conn, values["preview_id"])
            notice = values.get("notice")
            reply = compose(values) + ("\n\n" if compose(values) else "") + (notice + " " if notice else "") + "Please review the preview below."
            self._remember(deps, values)
            return self._out("waiting_approval", reply.strip(), card, deps, values.get("results"))
        self._remember(deps, values)
        self._remember_created(deps, values.get("outcome") or {})
        return self._out(values.get("status", "success"), values.get("reply", ""), None, deps, values.get("results"))

    def _remember(self, deps, values):
        mem = memory.remember_results(memory.load(deps.conn, deps.conversation_id), values.get("results") or [])
        memory.save(deps.conn, self.clock, deps.conversation_id, mem)

    def _remember_created(self, deps, outcome):
        if outcome.get("outcome") == "committed" and outcome.get("ref"):
            memory.save(deps.conn, self.clock, deps.conversation_id,
                        memory.remember_created(memory.load(deps.conn, deps.conversation_id), outcome["ref"]))

    def _out(self, state, reply, card, deps, results=None) -> dict:
        if reply != BUSY:
            memory.add_turn(deps.conn, self.clock, deps.conversation_id, "COPILOT", reply)
        return {"state": state, "reply": reply, "preview": card, "results": results or [], "correlation_id": deps.correlation_id}