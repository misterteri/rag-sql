"""Deterministic (non-LLM) agreement comparison and vote resolution
(M4 spec §5.2-§5.5). No LLM ever judges which candidate is right -- the
M3c verify_result lesson, applied structurally: every decision here is a
comparison of EXECUTED result sets, using the same comparator semantics
the eval grades with (eval/exec_accuracy.exec_match, imported read-only;
that module imports only sqlglot, so no import cycle).

compare_candidates -> candidate_agreement: "agree" / "b_failed" ship the
direct candidate; only a real "disagree" spends a tie-breaker call.
resolve_candidates -> the 2-of-3 executed-result-set vote: candidate B
ships ONLY when the independently-sampled tie-breaker reproduces B's
result set; every other outcome (matches direct / matches neither /
tie-breaker failed) ships the direct candidate -- on every downgrade path
the system's answer is exactly what baseline would have shipped. The
tie-breaker's own result is evidence, never a shippable candidate, and
guard_error is never written here (valid_sql integrity by construction).
"""

from __future__ import annotations

from agent.state import AgentState
from eval.exec_accuracy import exec_match


def _results_agree(a: list[tuple] | None, b: list[tuple] | None) -> bool:
    """Spec §5.3: the eval's own equivalence -- multiset row-tuples, float
    tolerance 1e-6, NULL-safe, column-shape-strict. order_sensitive=False
    always: candidates' relative row order carries no agreement signal."""
    if a is None or b is None:
        return False
    return exec_match(a, b, order_sensitive=False)


def compare_candidates(state: AgentState) -> dict:
    if state["guard_error_b"] is not None:
        # Guard block, runtime error, or empty_result: a failed candidate
        # corroborates nothing (gold answers are never empty in this suite
        # -- spec §5.2), so ship direct without spending a tie-breaker.
        return {"candidate_agreement": "b_failed", "selected_candidate": "direct"}
    if _results_agree(state["rows"], state["rows_b"]):
        return {"candidate_agreement": "agree", "selected_candidate": "direct"}
    return {"candidate_agreement": "disagree", "selected_candidate": None}


def resolve_candidates(state: AgentState) -> dict:
    if state["guard_error_tb"] is not None:
        return {"tiebreak_match": "tb_failed", "selected_candidate": "direct"}
    if _results_agree(state["rows_tb"], state["rows_b"]):
        # 2-of-3: two independently-sampled plan-first generations converged
        # on the same executed result set against the direct outlier. Ship B
        # through the primary channels so make_chart / the eval / the UI all
        # read the winner; guard_error stays None by construction (B executed
        # cleanly, or compare_candidates would have said b_failed).
        return {
            "tiebreak_match": "plan_first",
            "selected_candidate": "plan_first",
            "sql": state["sql_b"],
            "rows": state["rows_b"],
        }
    if _results_agree(state["rows_tb"], state["rows"]):
        return {"tiebreak_match": "direct", "selected_candidate": "direct"}
    return {"tiebreak_match": "neither", "selected_candidate": "direct"}
