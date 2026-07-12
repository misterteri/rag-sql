"""Paraphrase generation for the human-confirmed redo loop (design doc
2026-07-09-hitl-redo-loop-design.md §2.1/§2.3). Split into two nodes
DELIBERATELY -- never merge them:

LangGraph re-executes a node's function from the top on every resume. A
single node that called an LLM and then interrupt()ed would fire that
LLM call TWICE per redo cycle (once on the pass that reaches the pause,
once again on the resumed pass) -- wasted real API spend, and a real
risk the user picks from a paraphrase set that then gets silently
discarded in favor of a second, different one. generate_paraphrases
calls the LLM and returns normally (no pause of its own -- runs exactly
once, checkpoints cleanly before the graph ever reaches a pause).
pick_paraphrase does nothing but read state and interrupt() -- safe to
re-run, same discipline agent/nodes/clarify.py and
agent/nodes/confirm_answer.py already follow.

The prompt sees the ORIGINAL question and the schema cards -- never the
SQL or rows from the answer the user just flagged wrong, so the model
reasons about what the question could mean, not why its own SQL failed
(which would require already knowing the right answer -- begging the
question). The caller resumes pick_paraphrase with either one of the
three paraphrases (verbatim) or free-typed text; both become the new
state["question"] identically. repair_count resets to 0: a redo is a
new question, and gets its own fresh SQL-repair budget, not a starved
remainder from the attempt just flagged wrong (design doc §2.4).
"""

from __future__ import annotations

import time

from langgraph.types import interrupt
from pydantic import BaseModel, Field

from agent.config import MODEL_TIERS
from agent.llm import StructuredLLM, get_structured_client, llm_call_entry
from agent.state import AgentState


class ParaphraseSet(BaseModel):
    options: list[str] = Field(
        min_length=3,
        max_length=3,
        description="Three distinct plausible readings of the question, each written "
        "as a complete restated question a user could have meant -- not a summary "
        "of any SQL and not a yes/no judgment.",
    )


# Leakage discipline (M3c OUTPUT_CONTRACT / M4 PLAN_INSTRUCTIONS precedent): generic
# instructions only, no schema table/column names. Tests enforce this mechanically.
PARAPHRASE_INSTRUCTIONS = (
    "The user says the answer to this question was wrong. Write three DIFFERENT "
    "plausible readings of the question below -- each a complete, standalone "
    "restatement of what the user could have meant, not a hint at what went wrong "
    "or a description of any SQL. Make the three readings meaningfully different "
    "from each other, not minor rewordings of the same idea."
)


def _build_paraphrase_prompt(state: AgentState) -> str:
    cards_text = "\n\n".join(c["card_text"] for c in state["schema_cards"])
    return (
        f"Schema cards:\n{cards_text}\n\n"
        f"{PARAPHRASE_INSTRUCTIONS}\n"
        f"Question: {state['question']}"
    )


def generate_paraphrases(state: AgentState, *, llm: StructuredLLM | None = None) -> dict:
    llm = llm or get_structured_client(ParaphraseSet, model=MODEL_TIERS["generate_paraphrases"])
    prompt = _build_paraphrase_prompt(state)
    start = time.monotonic()
    draft = llm.invoke(prompt)
    latency_s = time.monotonic() - start
    entry = llm_call_entry("generate_paraphrases", llm, latency_s)
    return {"paraphrase_options": draft.options, "llm_calls": [entry]}


def pick_paraphrase(state: AgentState) -> dict:
    chosen = interrupt(
        {"paraphrases": state["paraphrase_options"], "original_question": state["question"]}
    )
    return {
        "question": chosen,
        "redo_count": state["redo_count"] + 1,
        "repair_count": 0,
    }
