"""Execution-grounded self-heal (spec §13.2, amended by M3c §5.5): fires off run_sql's captured guard_error / empty_result, or off verify_result's semantic_feedback (M3c exp 6) — never off evidence-free model self-review. Capped by
REPAIR_RETRY_CAP at the graph-routing layer (Task 8), not in this node.
"""

from __future__ import annotations

import time

from pydantic import BaseModel, Field

from agent.config import MODEL_TIERS
from agent.llm import StructuredLLM, get_structured_client, llm_call_entry
from agent.state import AgentState


class SqlRepair(BaseModel):
    sql: str = Field(description="A corrected single read-only SQLite SELECT or CTE-of-SELECT statement.")


def repair_sql(state: AgentState, *, llm: StructuredLLM | None = None) -> dict:
    llm = llm or get_structured_client(SqlRepair, model=MODEL_TIERS["repair_sql"])
    # M3c (spec §5.2): the error source is the guard's structured error OR
    # the verifier's semantic feedback -- guard evidence wins if both are
    # ever set (disjoint paths by construction). With verify_result OFF,
    # semantic_feedback is always None and this renders today's prompt
    # byte-for-byte. .get keeps minimal-state callers working.
    error = state["guard_error"] or state.get("semantic_feedback")
    prompt = (
        f"Question: {state['question']}\n"
        f"Previous SQL: {state['sql']}\n"
        f"Error: {error}\n"
        "Write a corrected single read-only SQLite SELECT (or CTE-of-SELECT) statement "
        "that fixes this error."
    )
    start = time.monotonic()
    draft = llm.invoke(prompt)
    latency_s = time.monotonic() - start
    return {
        "sql": draft.sql,
        "guard_error": None,
        "semantic_feedback": None,
        "repair_count": state["repair_count"] + 1,
        "llm_calls": [llm_call_entry("repair_sql", llm, latency_s)],
    }
