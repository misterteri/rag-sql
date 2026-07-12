"""Human-confirmation pause point after the answer is ready (design doc
2026-07-09-hitl-redo-loop-design.md §2.2). No LLM call -- this node only
interrupts and returns the caller's resume value as a transient routing
signal (agent/graph.py's _route_after_confirm decides where to go next).
Input validation (recognizing "ok"/"wrong") is the caller's
responsibility, same discipline as clarify's resume value.
"""

from __future__ import annotations

from langgraph.types import interrupt

from agent.state import AgentState


def confirm_answer(state: AgentState) -> dict:
    resume = interrupt(
        {
            "question": state["question"],
            "sql": state["sql"],
            "rows": state["rows"],
        }
    )
    return {"redo_verdict": resume}
