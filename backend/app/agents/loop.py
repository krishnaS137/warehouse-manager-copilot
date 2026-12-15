"""The multi-step tool loop both agents use: ask the model, run the tools it picks, feed results back, repeat (bounded)."""
import json
import time
from dataclasses import dataclass, field

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError

MAX_STEPS = 8          # NFR-6: bounded reasoning steps per request
BUDGET_SECONDS = 90    # NFR-6: end-to-end active-run budget


@dataclass
class LoopResult:
    text: str = ""
    outputs: list = field(default_factory=list)     # [(tool name, full result)] in call order
    stopped: bool = False                           # a stop condition fired (a preview is ready)
    exhausted: bool = False                         # step or time budget ran out


def text_of(message) -> str:
    c = message.content
    return c if isinstance(c, str) else "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in c)


def run_loop(llm, system: str, user: str, tools: list, *, on_tool=None, stop=None, max_steps: int = MAX_STEPS) -> LoopResult:
    by_name = {t.name: t for t in tools}
    messages = [SystemMessage(system), HumanMessage(user)]
    result, deadline = LoopResult(), time.monotonic() + BUDGET_SECONDS
    for _ in range(max_steps):
        if time.monotonic() > deadline:
            break
        ai = llm.step(tools, messages)
        messages.append(ai)
        if not ai.tool_calls:
            result.text = text_of(ai).strip()
            return result
        for call in ai.tool_calls:
            tool = by_name.get(call["name"])
            if tool is None:                                                    # e.g. a model inventing "approve_preview"
                out = shown = {"error": f"There is no tool named {call['name']}. Use only the tools you were given."}
            else:
                try:
                    out = tool.fn(tool.args(**call["args"]))
                    shown = tool.view(out) if tool.view else out
                except ValidationError as e:
                    out = shown = {"error": "invalid arguments", "detail": [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()]}
            result.outputs.append((call["name"], out))
            if on_tool:
                on_tool(call["name"], call["args"], out)
            messages.append(ToolMessage(content=json.dumps(shown, default=str), tool_call_id=call["id"], name=call["name"]))
            if stop and stop(out):
                result.stopped = True
                return result
    result.exhausted = True
    return result