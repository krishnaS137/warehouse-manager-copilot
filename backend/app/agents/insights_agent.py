from app.agents.loop import run_loop
from app.agents.prompts import insights_prompt
from app.agents.tools import insight_tools, lookup_tools
from app.db import audit


def answer(deps, message: str, context: str, request: str) -> dict:
    """Multi-step, read-only. Returns the model's written answer plus the full result envelopes the figures came from."""
    def on_tool(name, args, out):
        audit(deps.conn, deps.clock, deps.correlation_id, "TOOL", "TOOL_CALL", name, {"args": args, "status": out.get("status", out.get("error"))})

    loop = run_loop(deps.llm, insights_prompt(), f"{context}\n\nMANAGER'S MESSAGE:\n{message}\nWhat to answer: {request}",
                    insight_tools(deps) + lookup_tools(deps), on_tool=on_tool)
    envelopes = [out for _, out in loop.outputs if isinstance(out, dict) and "capability" in out]
    if loop.exhausted or not loop.text:
        return {"text": "I could not finish working that out within my limits. Please try a narrower question.", "results": envelopes}
    return {"text": loop.text, "results": envelopes}