from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.agents.prompts import coordinator_prompt


class Route(BaseModel):
    route: Literal["insights", "execution", "both", "clarify", "refuse"]
    reason: str = Field(description="At most 20 words on why")
    insights_request: str | None = Field(None, description="Self-contained restatement of the question part (insights or both)")
    execution_request: str | None = Field(None, description="Self-contained restatement of the action part (execution or both)")
    question: str | None = Field(None, description="The one clarifying question (clarify)")
    refusal: str | None = Field(None, description="Short, polite reason (refuse)")


def decide(deps, message: str, context: str) -> Route:
    """One structured model call; then code checks it. A bad answer degrades to a clarification, never to an action."""
    r = deps.llm.structured(Route, [SystemMessage(coordinator_prompt()),
                                    HumanMessage(f"{context}\n\nMANAGER'S LATEST MESSAGE:\n{message}")])
    if r.route in ("insights", "both") and not r.insights_request:
        r.insights_request = message
    if r.route in ("execution", "both") and not r.execution_request:
        r.execution_request = message
    if r.route == "clarify" and not r.question:
        r.question = "Could you tell me a bit more about what you need?"
    if r.route == "refuse" and not r.refusal:
        r.refusal = "I can only help with this warehouse's operations, and every change needs your approval on a preview."
    return r