"""Shared state carried across every node in the Phase-2 agent graph.

One TypedDict, one meaning per field -- every node reads a subset and
returns a partial dict of the fields it updates (LangGraph merges partial
node returns into the running state).

``llm_calls`` (M3a) is the exception to plain merging: it carries an
``operator.add`` reducer so each Gemini-calling node's partial return of
``{"llm_calls": [entry]}`` ACCUMULATES across the run -- load-bearing
because repair_sql can fire up to REPAIR_RETRY_CAP times in the retry
loop, and a plain dict-merge would silently keep only the last entry.
Entry shape: see ``agent.llm.llm_call_entry``.
"""

from __future__ import annotations

from operator import add
from typing import Annotated, TypedDict


class AgentState(TypedDict):
    question: str
    is_in_scope: bool | None
    scope_reasoning: str
    schema_cards: list[dict]
    grounded_values: list[dict]
    sql: str | None
    guard_error: str | None
    repair_count: int
    rows: list[tuple] | None
    # UI/Space milestone (design doc 2026-07-11-hf-space-deployment-design.md
    # §6): the final executed SQL's real column headers, from
    # cursor.description -- None until run_sql executes cleanly (present on
    # empty_result too). Display-only: never read by routing, repair, or
    # scoring; exists so the Space's results table shows real headers
    # instead of positional ones.
    columns: list[str] | None
    chart_config: dict | None
    # M3c (spec §5.2): the verifier's misaligned reason -- deliberately a
    # separate channel from guard_error so a probabilistic LLM opinion can
    # never impersonate the deterministic guard or corrupt valid_sql
    # scoring. repair_sql clears it on every fix attempt.
    semantic_feedback: str | None
    # M3c (spec §5.2): telemetry-only counter of misaligned verdicts --
    # never read by routing or caps; without it a flagged-then-fixed
    # question leaves no trace in its eval row.
    semantic_flag_count: int
    # M4 (spec §5.6): candidate-B / tie-breaker traffic travels in its own
    # channels -- never sql/rows/guard_error -- so an experimental candidate
    # can never impersonate the primary path or corrupt valid_sql scoring
    # (the M3c semantic_feedback separate-channel discipline, reapplied).
    # resolve_candidates overwrites sql/rows ONLY when candidate B wins the
    # 2-of-3 executed-result-set vote (provenance in selected_candidate).
    sql_b: str | None
    rows_b: list[tuple] | None
    guard_error_b: str | None
    plan_b: dict | None
    sql_tb: str | None
    rows_tb: list[tuple] | None
    guard_error_tb: str | None
    # M4 (spec §5.2/§5.4): deterministic comparison telemetry. Values:
    # candidate_agreement in {None,"agree","disagree","b_failed"};
    # tiebreak_match in {None,"plan_first","direct","neither","tb_failed"};
    # selected_candidate in {None,"direct","plan_first"}.
    candidate_agreement: str | None
    tiebreak_match: str | None
    selected_candidate: str | None
    # Human-confirmed redo loop (design doc §2.2/§2.3/§2.5): transient
    # routing/handoff signals -- none scored or recorded as measurement
    # telemetry (this mechanism isn't measured that way -- design doc §1).
    # redo_verdict: from confirm_answer's interrupt resume, None until the
    # first pause, then "ok" or "wrong".
    redo_verdict: str | None
    # redo_count: outer-loop budget counter, starts 0, increments once per
    # generate_paraphrases/pick_paraphrase cycle, capped by REDO_RETRY_CAP.
    redo_count: int
    # paraphrase_options: generate_paraphrases' output, consumed by
    # pick_paraphrase in the SAME redo cycle -- the handoff channel that
    # lets the LLM call and the pause live in separate nodes (see
    # Global Constraints on why they must never be merged into one).
    paraphrase_options: list[str] | None
    llm_calls: Annotated[list[dict], add]
