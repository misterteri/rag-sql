"""Execution-grounded semantic-alignment check (M3c spec §5): after a
clean, non-empty run_sql, re-read the question against the EXECUTED
result (SQL text + row count + a row sample) and flag results that
answer a different question than the one asked. The flag travels in
``semantic_feedback`` -- never ``guard_error`` (spec §5.2: an LLM opinion
must not impersonate the deterministic guard or corrupt valid_sql
scoring). Routing, caps, and accept-on-exhaustion live in agent/graph.py
(Task 5), not here. This is the master spec §13.2 amendment's third,
gated repair trigger: grounded in result evidence that did not exist at
generation time -- not introspection-only self-review.
"""

from __future__ import annotations

import time
from typing import Literal

from pydantic import BaseModel, Field

from agent.config import MODEL_TIERS
from agent.llm import StructuredLLM, get_structured_client, llm_call_entry
from agent.state import AgentState

_ROW_SAMPLE = 10  # mirrors make_chart's row-sample pattern, half its size


class ResultVerdict(BaseModel):
    verdict: Literal["aligned", "misaligned"] = Field(
        description="Whether the executed result actually answers the question as asked."
    )
    reason: str = Field(
        description="One sentence: what is wrong and what the corrected SQL must "
        "return (empty when aligned)."
    )


def verify_result(state: AgentState, *, llm: StructuredLLM | None = None) -> dict:
    llm = llm or get_structured_client(ResultVerdict, model=MODEL_TIERS["verify_result"])
    rows = state["rows"]
    prompt = (
        f"Question: {state['question']}\n"
        f"SQL that was executed: {state['sql']}\n"
        f"Result: {len(rows)} rows total. First rows: {rows[:_ROW_SAMPLE]}\n"
        "Decide whether this executed result actually answers the question as "
        "asked: right entities, right measures, every explicitly requested "
        "output column present, filters matching the question's conditions. "
        'Grade "misaligned" ONLY if the result clearly answers a different '
        "question or omits something the question explicitly asks for; row "
        "order and formatting differences are fine. If misaligned, say in one "
        "sentence what is wrong and what the corrected SQL must return."
    )
    start = time.monotonic()
    verdict = llm.invoke(prompt)
    latency_s = time.monotonic() - start
    update = {
        "semantic_feedback": None,
        "semantic_flag_count": state["semantic_flag_count"],
        "llm_calls": [llm_call_entry("verify_result", llm, latency_s)],
    }
    if verdict.verdict == "misaligned":
        update["semantic_feedback"] = f"semantic_mismatch: {verdict.reason}"
        update["semantic_flag_count"] = state["semantic_flag_count"] + 1
    return update
