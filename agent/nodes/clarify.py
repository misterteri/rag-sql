"""Human-in-the-loop pause point for out-of-scope questions (spec §13.7).

Calls the dynamic ``interrupt()`` (LangGraph 1.0's preferred HITL
mechanism over compile-time ``interrupt_before``) -- the graph pauses
here, the caller resumes with ``graph.invoke(Command(resume=<new
question>), config)``, and the returned value becomes the next
``question`` in state, looping back to ``scope_gate`` for re-grading.
"""

from __future__ import annotations

from langgraph.types import interrupt

from agent.state import AgentState


def clarify(state: AgentState) -> dict:
    new_question = interrupt(
        {"reason": state["scope_reasoning"], "original_question": state["question"]}
    )
    return {"question": new_question}
