from app.agents.loop import run_loop
from app.agents.prompts import execution_prompt
from app.agents.tools import lookup_tools, prepare_tools
from app.db import audit


def act(deps, message: str, context: str, request: str) -> dict:
    """Intake, resolve, validate in code, store a preview. It has no way to write business data.
    Returns {"preview_id": ...} when a preview is ready, otherwise the question or explanation for the manager."""
    def on_tool(name, args, out):
        audit(deps.conn, deps.clock, deps.correlation_id, "TOOL", "TOOL_CALL", name, {"args": args, "status": out.get("status", out.get("error"))})

    loop = run_loop(deps.llm, execution_prompt(), f"{context}\n\nMANAGER'S MESSAGE:\n{message}\nWhat to do: {request}",
                    lookup_tools(deps) + prepare_tools(deps), on_tool=on_tool, stop=lambda out: out.get("status") == "ready")
    if loop.stopped:
        return {"preview_id": loop.outputs[-1][1]["preview"]["preview_id"], "text": "", "status": "waiting_approval"}
    if loop.exhausted or not loop.text:
        return {"preview_id": None, "text": "I could not get that to a preview within my limits. Please try again with the details.", "status": "failed"}
    prepared = [out["status"] for name, out in loop.outputs if name.startswith("prepare_")]
    last = prepared[-1] if prepared else None
    status = "refused" if last in ("conflict", "invalid") or (last is None and not loop.text.rstrip().endswith("?")) else "waiting_input"
    return {"preview_id": None, "text": loop.text, "status": status}