"""Shared helpers for the manual HITL scripts (design doc
2026-07-11-hitl-hard-sweep-design.md §2.2/§2.3): the interactive
pause/resume loop extracted from agent/manual_hitl_redo_smoke.py, plus a
formatting/reading-aid layer that makes confirm_answer's payload readable
for a non-technical human (the shipped redo loop's live trial showed raw
SQL text + a raw list of 300+ tuples was unjudgeable without help).

Script-level only, by design: nothing in this module is a graph node,
touches AgentState, or feeds the redo trigger. The gloss is a READING
aid -- the y/n verdict stays purely the human's own typed input.

Accepted cosmetic limitation: format_rows aligns with str.ljust, which is
visually imperfect for double-width CJK text (e.g. vendor names like
大阪金屬工業). Readable, not typeset-perfect; not worth a dependency.
"""

from __future__ import annotations

import sqlglot
from sqlglot.errors import SqlglotError

from langgraph.types import Command

from agent.config import MODEL_TIERS
from agent.llm import StructuredLLM, get_structured_client
from pydantic import BaseModel, Field


def format_sql(sql: str) -> str:
    """Pretty-print SQL for human reading. Degrades to the raw input on any
    sqlglot error -- every string reaching this already passed the guard's
    own sqlglot parse, so the fallback is near-unreachable, but a display
    helper must never be what crashes a live session (design doc §5)."""
    try:
        return sqlglot.parse_one(sql, dialect="sqlite").sql(dialect="sqlite", pretty=True)
    except SqlglotError:
        return sql


def format_rows(rows: list[tuple], *, limit: int = 20) -> str:
    """Hand-rolled aligned text table (no tabulate -- design doc §7). At
    most ``limit`` rows shown; the TRUE total is always the last line, so a
    truncated display can never hide a row-count surprise (g045's failure
    collapses 165 expected rows to 1 -- the honest count is itself a
    load-bearing reading aid). None renders as NULL: SQL semantics, and
    g062's whole failure mode is a NULL edge the human must be able to see.
    """
    total = len(rows)
    shown = rows[:limit]
    lines = []
    if shown:
        cells = [[("NULL" if v is None else str(v)) for v in row] for row in shown]
        n_cols = max(len(r) for r in cells)
        widths = [
            max((len(r[i]) for r in cells if i < len(r)), default=0) for i in range(n_cols)
        ]
        for r in cells:
            lines.append("  ".join(val.ljust(widths[i]) for i, val in enumerate(r)).rstrip())
    if total > limit:
        lines.append(f"... (+{total - limit} more rows)")
    lines.append(f"({total} rows total)")
    return "\n".join(lines)


class AnswerGloss(BaseModel):
    gloss: str = Field(
        description="A plain-English description of what the SQL query literally "
        "computes -- what it filters, joins, groups, ranks, and returns. Purely "
        "descriptive; never a verdict on the answer's quality."
    )


# The gloss DESCRIBES; the human DECIDES. No verdict vocabulary -- a test
# enforces a denylist mechanically (design doc §2.3). Unlike the paraphrase
# prompt (which must never see the SQL), this prompt exists to describe the
# SQL -- that inversion is deliberate and spec'd, not a leakage bug.
GLOSS_INSTRUCTIONS = (
    "Describe, in plain English a non-technical reader can follow, what the SQL "
    "query below literally computes: what data it looks at, how it filters, "
    "groups, ranks, or combines that data, and what each output column contains. "
    "Describe only -- do not evaluate or judge the query or its results, do not "
    "compare them against what the user may have wanted, and do not state or "
    "imply any opinion of their quality."
)


def _build_gloss_prompt(question: str, sql: str, rows: list[tuple]) -> str:
    return (
        f"{GLOSS_INSTRUCTIONS}\n\n"
        f"Question the user asked: {question}\n\n"
        f"SQL:\n{format_sql(sql)}\n\n"
        f"Result sample:\n{format_rows(rows, limit=5)}"
    )


def gloss_answer(
    question: str, sql: str, rows: list[tuple], *, llm: StructuredLLM | None = None
) -> str:
    """One small Gemini call restating what the SQL literally computes.
    Reading aid ONLY: the output is printed for the human and never feeds a
    resume value or any routing decision. No llm_call_entry telemetry --
    this runs outside the graph and AgentState; there is no llm_calls
    channel here and this call is on no measured path (design doc §2.3's
    explicit, justified decision)."""
    llm = llm or get_structured_client(AnswerGloss, model=MODEL_TIERS["gloss_answer"])
    return llm.invoke(_build_gloss_prompt(question, sql, rows)).gloss


def prompt_verdict() -> str:
    while True:
        answer = input("\nIs this correct? (y/n): ").strip().lower()
        if answer in ("y", "yes"):
            return "ok"
        if answer in ("n", "no"):
            return "wrong"
        print('Please type "y" or "n".')


def prompt_pick(paraphrases: list[str]) -> str:
    print("\nWhich did you mean?")
    for i, option in enumerate(paraphrases, start=1):
        print(f"  {i}. {option}")
    print("  4. (type my own restatement)")
    while True:
        choice = input("Pick 1-4: ").strip()
        if choice in ("1", "2", "3"):
            return paraphrases[int(choice) - 1]
        if choice == "4":
            restated = input("Type your restated question: ").strip()
            if restated:
                return restated
            print("Restatement cannot be empty.")
        else:
            print("Please type 1, 2, 3, or 4.")


def prompt_clarify(reason: str) -> str:
    print(f"\nAgent needs clarification (out of scope): {reason}")
    while True:
        restated = input("Rephrase your question: ").strip()
        if restated:
            return restated
        print("Cannot be empty.")


def print_answer(payload: dict, *, include_gloss: bool = True) -> None:
    """Formatted presentation of a confirm_answer payload (or a final
    state -- same keys). The gloss degrades, never crashes: a reading aid
    must not be the reason a live session dies (design doc §5)."""
    print("\nSQL:\n" + format_sql(payload.get("sql") or ""))
    print("\nRows:\n" + format_rows(payload.get("rows") or []))
    if include_gloss:
        try:
            gloss = gloss_answer(
                payload.get("question") or "", payload.get("sql") or "", payload.get("rows") or []
            )
            print("\nWhat this query computes (reading aid only -- YOU decide):\n" + gloss)
        except Exception as e:
            print(f"\n[gloss unavailable: {e}]")


def interactive_confirm(payload: dict) -> str:
    print_answer(payload)
    return prompt_verdict()


def interactive_pick(payload: dict) -> str:
    chosen = prompt_pick(payload["paraphrases"])
    print(f"\nRe-asking as: {chosen}\n")
    return chosen


def interactive_clarify(payload: dict) -> str:
    return prompt_clarify(payload["reason"])


def run_interactive_loop(
    graph, config: dict, initial_state: dict, *, on_confirm=None, on_pick=None, on_clarify=None
) -> dict:
    """The pause/resume loop extracted from agent/manual_hitl_redo_smoke.py
    (behavior-preserving). Three distinct payload shapes can appear --
    discriminate on each one's OWN distinguishing key, IN THIS ORDER, never
    by "sql"-vs-else (a real bug fix from a prior review). A regression test
    locks the 2-way collapse this actually caused (KeyError on a clarify
    payload); the three real shapes never share a key, so nothing today
    observably distinguishes this order from checking "sql" before
    "paraphrases" -- keep the order as written below regardless:
      pick_paraphrase -> {"paraphrases", "original_question"}   (check first)
      confirm_answer  -> {"question", "sql", "rows"}            (then "sql")
      clarify         -> {"reason", "original_question"}        (else)
    clarify can genuinely appear: an out-of-scope initial question, or a
    restatement scope_gate re-grades as out of scope (a redo re-enters at
    scope_gate) -- expected, not a bug. Handlers are injectable so tests
    can drive the loop without a terminal and the sweep can record the
    human's answers; the defaults reproduce the interactive session.
    Returns the final state (no "__interrupt__" key)."""
    on_confirm = on_confirm or interactive_confirm
    on_pick = on_pick or interactive_pick
    on_clarify = on_clarify or interactive_clarify
    state = graph.invoke(initial_state, config)
    while "__interrupt__" in state:
        payload = state["__interrupt__"][0].value
        if "paraphrases" in payload:
            resume_value = on_pick(payload)
        elif "sql" in payload:
            resume_value = on_confirm(payload)
        else:
            resume_value = on_clarify(payload)
        state = graph.invoke(Command(resume=resume_value), config)
    return state


def build_initial_state(question: str) -> dict:
    """The 26-key initial state -- byte-for-byte the shape run_agent
    (agent/graph.py) uses; both manual scripts share it from here so the
    sweep cannot drift from the smoke script (design doc §2.5 step 2)."""
    return {
        "question": question, "is_in_scope": None, "scope_reasoning": "",
        "schema_cards": [], "grounded_values": [], "sql": None, "guard_error": None,
        "repair_count": 0, "rows": None, "chart_config": None, "semantic_feedback": None,
        "semantic_flag_count": 0, "sql_b": None, "rows_b": None, "guard_error_b": None,
        "plan_b": None, "sql_tb": None, "rows_tb": None, "guard_error_tb": None,
        "candidate_agreement": None, "tiebreak_match": None, "selected_candidate": None,
        "redo_verdict": None, "redo_count": 0, "paraphrase_options": None, "llm_calls": [],
    }
