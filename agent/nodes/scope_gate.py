"""Scope-gate: is this question actually about the procurement data this
system knows? Rejects off-topic questions before spending a generation
call on them. Out-of-scope questions route to ``clarify`` (see
clarify.py) for a human-in-the-loop rephrase.
"""

from __future__ import annotations

import time
from typing import Literal

from pydantic import BaseModel, Field

from agent.config import MODEL_TIERS
from agent.llm import StructuredLLM, get_structured_client, llm_call_entry
from agent.state import AgentState

TOPIC = (
    "procurement data: vendors, items, alternate parts, price quotations, "
    "purchase orders and their line items, receipt history, and demand forecasts"
)


class ScopeFeedback(BaseModel):
    grade: Literal["in_scope", "out_of_scope"] = Field(
        description="Whether the question can be answered from the procurement data topic."
    )
    reasoning: str = Field(description="One sentence explaining the grade.")


def scope_gate(state: AgentState, *, llm: StructuredLLM | None = None) -> dict:
    llm = llm or get_structured_client(ScopeFeedback, model=MODEL_TIERS["scope_gate"])
    prompt = f"Topic: {TOPIC}\nQuestion: {state['question']}\nGrade this question."
    start = time.monotonic()
    feedback = llm.invoke(prompt)
    latency_s = time.monotonic() - start
    return {
        "is_in_scope": feedback.grade == "in_scope",
        "scope_reasoning": feedback.reasoning,
        "llm_calls": [llm_call_entry("scope_gate", llm, latency_s)],
    }
