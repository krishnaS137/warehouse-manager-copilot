"""The agent graph (LangGraph):  coordinator -> insights and/or execution -> approval (human in the loop) -> reply.
approval is the only node that calls interrupt(): the run pauses there, saved in the checkpoint, until the manager's
Approve / Reject / Edit event resumes it. No model runs after the pause. Each node does its side effects only after
interrupt() returns, because a resumed node restarts from its first line."""
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app import engine
from app.agents import coordinator, execution_agent, insights_agent
from app.db import audit


class State(TypedDict, total=False):
    conversation_id: str
    correlation_id: str
    message: str
    context: str
    route: str
    insights_request: str
    execution_request: str
    question: str
    refusal: str
    answer: str            # the Insights agent's written answer
    results: list          # the full result envelopes behind that answer
    exec_text: str         # a question or explanation from the Execution agent
    preview_id: str
    notice: str            # shown on the preview card (an edit result, "things changed", ...)
    outcome: dict          # the approval outcome
    again: bool            # loop back to approval with a (new) preview
    status: str            # success | waiting_input | waiting_approval | refused | failed
    reply: str


def compose(state: State) -> str:
    """The text for the manager. Deterministic for anything that touches data: the outcome sentence comes from the engine."""
    if state.get("outcome"):                      # after a decision, the answer shown earlier is not repeated
        return state["outcome"]["message"]
    parts = [state.get("question") or state.get("refusal") or "", state.get("answer", ""), state.get("exec_text", "")]
    return "\n\n".join(p for p in parts if p)


def build_graph(deps, checkpointer):
    conn, clock, cid, corr = deps.conn, deps.clock, deps.conversation_id, deps.correlation_id

    def coordinator_node(state: State):
        r = coordinator.decide(deps, state["message"], state["context"])
        audit(conn, clock, corr, "AGENT", "AGENT_CALL", "coordinator", {"route": r.route, "reason": r.reason})
        status = {"clarify": "waiting_input", "refuse": "refused"}.get(r.route, "success")
        return {"route": r.route, "insights_request": r.insights_request or "", "execution_request": r.execution_request or "",
                "question": r.question or "", "refusal": r.refusal or "", "status": status}

    def insights_node(state: State):
        out = insights_agent.answer(deps, state["message"], state["context"], state["insights_request"])
        audit(conn, clock, corr, "AGENT", "AGENT_CALL", "insights", {"results": [r["capability"] for r in out["results"]]})
        return {"answer": out["text"], "results": out["results"]}

    def execution_node(state: State):
        out = execution_agent.act(deps, state["message"], state["context"], state["execution_request"])
        audit(conn, clock, corr, "AGENT", "AGENT_CALL", "execution", {"status": out["status"], "preview": out["preview_id"]})
        return {"exec_text": out["text"], "preview_id": out["preview_id"] or "", "status": out["status"]}

    def approval_node(state: State):
        card = engine.card(conn, state["preview_id"])
        decision = interrupt({**card, "notice": state.get("notice", "")})          # <- the run pauses here
        kind, pid = decision["decision"], state["preview_id"]
        if kind == "approve":
            out = engine.approve(conn, clock, pid, decision["expected_hash"], corr)
            if out["outcome"] == "stale":                                          # D4: refused, then a fresh preview if still feasible
                fresh = engine.refresh(conn, clock, pid, corr)
                if fresh:
                    return {"preview_id": fresh["preview_id"], "notice": out["message"] + " Here is an updated preview.", "again": True}
            return {"outcome": out, "again": False, "status": "success" if out["outcome"] == "committed" else "failed"}
        if kind == "reject":
            return {"outcome": engine.reject(conn, clock, pid, corr), "again": False, "status": "success"}
        if kind == "edit":
            out = engine.edit(conn, clock, pid, decision.get("changes") or {}, corr)
            if out["outcome"] == "edited":
                return {"preview_id": out["card"]["preview_id"], "notice": "Updated as you asked.", "again": True}
            return {"notice": out["message"], "again": out["outcome"] == "edit_failed", "outcome": None if out["outcome"] == "edit_failed" else out}
        return {"notice": "I did not understand that decision.", "again": True}

    def reply_node(state: State):
        return {"reply": compose(state)}

    after_coordinator = lambda s: {"insights": "insights", "both": "insights", "execution": "execution"}.get(s["route"], "reply")
    after_insights = lambda s: "execution" if s["route"] == "both" else "reply"
    after_execution = lambda s: "approval" if s.get("preview_id") else "reply"
    after_approval = lambda s: "approval" if s.get("again") else "reply"

    g = StateGraph(State)
    for name, fn in [("coordinator", coordinator_node), ("insights", insights_node), ("execution", execution_node),
                     ("approval", approval_node), ("reply", reply_node)]:
        g.add_node(name, fn)
    g.add_edge(START, "coordinator")
    g.add_conditional_edges("coordinator", after_coordinator, ["insights", "execution", "reply"])
    g.add_conditional_edges("insights", after_insights, ["execution", "reply"])
    g.add_conditional_edges("execution", after_execution, ["approval", "reply"])
    g.add_conditional_edges("approval", after_approval, ["approval", "reply"])
    g.add_edge("reply", END)
    return g.compile(checkpointer=checkpointer)