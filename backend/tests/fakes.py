"""A scripted stand-in for the model. It has the same two methods as ChatLLM, so the real graph, tools, engine and database run unchanged."""
from langchain_core.messages import AIMessage
from pydantic import BaseModel


class ScriptedLLM:
    def __init__(self, structured=(), steps=()):
        self.structured_script, self.step_script, self.calls = list(structured), list(steps), []

    def structured(self, schema, messages):
        self.calls.append(("structured", messages))
        item = self.structured_script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, BaseModel) else schema(**item)

    def step(self, tools, messages):
        self.calls.append(("step", messages, [t.name for t in tools]))
        item = self.step_script.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, str):
            return AIMessage(content=item)
        name, args = item
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{len(self.calls)}"}])

    def last_tool_result(self):
        """The most recent tool message the model was shown."""
        for kind, messages, *_ in reversed(self.calls):
            tool_msgs = [m for m in messages if m.type == "tool"]
            if tool_msgs:
                return tool_msgs[-1].content