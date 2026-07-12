"""The plan-first candidate generator (M4 spec §4) and its tie-breaker
variant (spec §5.4). One structured call derives an explicit query plan --
tables, joins (grounded in the schema cards' documented "Joins to ..."
relationships), aggregations, filters, output columns -- and only then the
SQL implementing it. PlanFirstDraft's FIELD ORDER IS LOAD-BEARING:
google-genai 2.0.0 auto-populates the response schema's property_ordering
from pydantic field order, so the model must emit the plan before the sql
-- the autoregressive conditioning that makes this plan-first rather than
plan-flavored decoration.

Independence discipline (spec §5.4): neither entry point ever reads
state["sql"], state["sql_b"], or any result rows -- the candidates and the
tie-breaker are generated blind to each other, so agreement between them
is evidence, not anchoring. Outputs travel in the _b/_tb channels only
(spec §5.6): this module can never touch the primary sql/rows/guard_error.
"""

from __future__ import annotations

import time

from pydantic import BaseModel, Field

from agent.config import MODEL_TIERS, PLAN_THINKING_BUDGET
from agent.llm import StructuredLLM, get_structured_client, llm_call_entry
from agent.state import AgentState
from index.chroma_client import get_chroma_client, get_embedding_function
from index.few_shot import FEW_SHOT_TOP_K


class PlanFirstDraft(BaseModel):
    # FIELD ORDER IS LOAD-BEARING (module docstring): plan before sql.
    tables: list[str] = Field(description="Minimal set of tables the question needs.")
    joins: str = Field(
        description="The join path between those tables, using only the documented "
        "'Joins to ...' relationships stated in the schema cards."
    )
    aggregations: str = Field(
        description="What is grouped, aggregated, or windowed; name the function "
        "and, if windowed, the partition and ordering."
    )
    filters: str = Field(
        description="Every condition the question implies and which table.column "
        "each applies to."
    )
    output_columns: str = Field(description="Exactly the columns the question asks for.")
    sql: str = Field(
        description="A single read-only SQLite SELECT or CTE-of-SELECT statement "
        "implementing the plan above, exactly."
    )


# M4 spec §4.2: generic plan-derivation instructions. Leakage discipline
# (M3c OUTPUT_CONTRACT precedent): NO schema table/column names, NO golden-
# question phrases. Tests enforce the table-name part mechanically.
PLAN_INSTRUCTIONS = (
    "Before writing any SQL, derive a query plan for the question, grounded in the\n"
    "schema cards above:\n"
    "- tables: the minimal set of tables needed;\n"
    "- joins: the join path between them, using only the documented \"Joins to ...\"\n"
    "  relationships stated in the schema cards;\n"
    "- aggregations: what is grouped, aggregated, or windowed (name the function,\n"
    "  and the partition/ordering if windowed);\n"
    "- filters: every condition the question implies, stated against the exact\n"
    "  table.column it applies to (check which table's column the question is\n"
    "  really filtering);\n"
    "- output_columns: exactly the columns the question asks for.\n"
    "Then write a single read-only SQLite SELECT (or CTE-of-SELECT) statement that\n"
    "implements that plan exactly."
)


def _build_plan_prompt(state: AgentState, few_shot_docs: list[str]) -> str:
    cards_text = "\n\n".join(c["card_text"] for c in state["schema_cards"])
    values_text = "\n".join(
        f"{v['table']}.{v['column']} = {v['value']!r}" for v in state["grounded_values"]
    )
    examples_text = "\n\n".join(few_shot_docs)
    return (
        f"Schema cards:\n{cards_text}\n\n"
        f"Known real column values:\n{values_text}\n\n"
        f"Few-shot examples:\n{examples_text}\n\n"
        f"{PLAN_INSTRUCTIONS}\n"
        f"Question: {state['question']}"
    )


def _generate(
    state: AgentState,
    *,
    node: str,
    llm: StructuredLLM | None,
    few_shot_collection,
    plan_thinking: bool,
) -> tuple[PlanFirstDraft, dict]:
    llm = llm or get_structured_client(
        PlanFirstDraft,
        model=MODEL_TIERS[node],
        thinking_budget=PLAN_THINKING_BUDGET if plan_thinking else 0,
    )
    if few_shot_collection is None:
        few_shot_collection = get_chroma_client().get_collection(
            "few_shot_examples", embedding_function=get_embedding_function()
        )
    examples = few_shot_collection.query(
        query_texts=[state["question"]], n_results=FEW_SHOT_TOP_K
    )
    few_shot_docs = [
        f"Q: {m['input']}\nSQL: {m['output']}" for m in examples["metadatas"][0]
    ]
    prompt = _build_plan_prompt(state, few_shot_docs)
    start = time.monotonic()
    draft = llm.invoke(prompt)
    latency_s = time.monotonic() - start
    return draft, llm_call_entry(node, llm, latency_s)


def plan_first_sql(
    state: AgentState,
    *,
    llm: StructuredLLM | None = None,
    few_shot_collection=None,
    plan_thinking: bool = False,
) -> dict:
    draft, entry = _generate(
        state,
        node="plan_first_sql",
        llm=llm,
        few_shot_collection=few_shot_collection,
        plan_thinking=plan_thinking,
    )
    return {
        "sql_b": draft.sql,
        "plan_b": draft.model_dump(exclude={"sql"}),
        "llm_calls": [entry],
    }


def tiebreak_sql(
    state: AgentState,
    *,
    llm: StructuredLLM | None = None,
    few_shot_collection=None,
    plan_thinking: bool = False,
) -> dict:
    draft, entry = _generate(
        state,
        node="tiebreak_sql",
        llm=llm,
        few_shot_collection=few_shot_collection,
        plan_thinking=plan_thinking,
    )
    return {"sql_tb": draft.sql, "llm_calls": [entry]}
