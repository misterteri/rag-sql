"""Draft the SQL: question + top-k schema cards + top-FEW_SHOT_TOP_K
few-shot examples + grounded values -> a single read-only SQL statement
(spec §13.7). The static/read-only shape is enforced downstream by
run_sql's guard call, not here -- this node only drafts. M3c (spec §4):
`output_contract=True` appends the `OUTPUT_CONTRACT` conventions block
between the few-shot examples and the question; OFF renders today's prompt
byte-for-byte.
"""

from __future__ import annotations

import time

from pydantic import BaseModel, Field

from agent.config import MODEL_TIERS
from agent.llm import StructuredLLM, get_structured_client, llm_call_entry
from agent.state import AgentState
from index.chroma_client import get_chroma_client, get_embedding_function
from index.few_shot import FEW_SHOT_TOP_K


class SqlDraft(BaseModel):
    sql: str = Field(description="A single read-only SQLite SELECT or CTE-of-SELECT statement.")


# M3c exp 5 (M3c spec §4): generic output-shape conventions, derivable
# from question text alone. Leakage discipline: NO schema table/column
# names, NO golden-question phrases, NO id-vs-code rule (the gold set is
# internally inconsistent on that -- spec §2). Tests enforce the table-name
# part mechanically.
OUTPUT_CONTRACT = (
    "Output contract — the result table must match what the question asks for, exactly:\n"
    "- Project exactly the columns the question asks for: no extra columns, and no\n"
    "  id-only shortcuts when the question explicitly names other attributes.\n"
    "- When the question selects or ranks rows by a computed value (a count, sum,\n"
    "  average, percentage, gap, or rank), include that computed value as a column\n"
    "  next to the entity it describes — show the number the answer is based on.\n"
    "- When the question says \"along with\", \"how many\", \"including\", or asks to\n"
    "  rank, the count/measure/rank column is required output, not optional.\n"
    "- Round a computed value only if the question asks for rounding; if it asks\n"
    "  for a percentage, return it as a percentage.\n"
    "- For \"top N\" / \"highest\" / \"lowest\" picks, return exactly one row per rank\n"
    "  position (ROW_NUMBER-style deterministic pick), not RANK with ties, unless\n"
    "  the question asks for ties.\n"
    "- Never invent placeholder values: if a windowed comparison (e.g. previous\n"
    "  row) has no prior row, return NULL for that cell, not 0."
)


def _build_prompt(
    state: AgentState, few_shot_docs: list[str], *, output_contract: bool = False
) -> str:
    cards_text = "\n\n".join(c["card_text"] for c in state["schema_cards"])
    values_text = "\n".join(
        f"{v['table']}.{v['column']} = {v['value']!r}" for v in state["grounded_values"]
    )
    examples_text = "\n\n".join(few_shot_docs)
    contract_block = f"{OUTPUT_CONTRACT}\n\n" if output_contract else ""
    return (
        f"Schema cards:\n{cards_text}\n\n"
        f"Known real column values:\n{values_text}\n\n"
        f"Few-shot examples:\n{examples_text}\n\n"
        f"{contract_block}"
        f"Question: {state['question']}\n"
        "Write a single read-only SQLite SELECT (or CTE-of-SELECT) statement that answers it."
    )


def generate_sql(
    state: AgentState,
    *,
    llm: StructuredLLM | None = None,
    few_shot_collection=None,
    output_contract: bool = False,
) -> dict:
    llm = llm or get_structured_client(SqlDraft, model=MODEL_TIERS["generate_sql"])
    if few_shot_collection is None:
        few_shot_collection = get_chroma_client().get_collection(
            "few_shot_examples", embedding_function=get_embedding_function()
        )
    examples = few_shot_collection.query(query_texts=[state["question"]], n_results=FEW_SHOT_TOP_K)
    few_shot_docs = [f"Q: {m['input']}\nSQL: {m['output']}" for m in examples["metadatas"][0]]

    prompt = _build_prompt(state, few_shot_docs, output_contract=output_contract)
    start = time.monotonic()
    draft = llm.invoke(prompt)
    latency_s = time.monotonic() - start
    return {
        "sql": draft.sql,
        "llm_calls": [llm_call_entry("generate_sql", llm, latency_s)],
    }
