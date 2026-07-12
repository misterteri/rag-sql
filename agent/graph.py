"""Wires every Phase-2 node into one StateGraph (spec §13.2) and adds the
two free-tier safety nets that don't belong inside any single node
(spec §13.5): LangGraph's own recursion_limit, and an explicit wall-clock
wrapper around the whole invocation (the same "write the deadline
yourself, don't assume the framework already enforces it" discipline
guard/sandbox.py's watchdog established).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from agent.config import (
    DEFAULT_TOGGLES,
    DUAL_RECURSION_LIMIT,
    MAX_EXECUTION_TIME,
    RECURSION_LIMIT,
    REDO_RECURSION_LIMIT,
    REDO_RETRY_CAP,
    REPAIR_RETRY_CAP,
    VERIFY_RECURSION_LIMIT,
    ExperimentToggles,
)
from agent.nodes.clarify import clarify
from agent.nodes.compare_candidates import compare_candidates, resolve_candidates
from agent.nodes.confirm_answer import confirm_answer
from agent.nodes.generate_sql import generate_sql
from agent.nodes.lookup_column_values import lookup_column_values
from agent.nodes.make_chart import make_chart
from agent.nodes.plan_first_sql import plan_first_sql, tiebreak_sql
from agent.nodes.redo_question import generate_paraphrases, pick_paraphrase
from agent.nodes.repair_sql import repair_sql
from agent.nodes.run_candidate import run_sql_b, run_sql_tb
from agent.nodes.run_sql import run_sql
from agent.nodes.scope_gate import scope_gate
from agent.nodes.search_schema import full_schema_cards, search_schema
from agent.nodes.verify_result import verify_result
from agent.state import AgentState


class AgentTimeoutError(Exception):
    """Raised when a graph invocation exceeds MAX_EXECUTION_TIME."""


def _route_after_scope_gate(state: AgentState) -> str:
    return "search_schema" if state["is_in_scope"] else "clarify"


def _route_after_run_sql(
    state: AgentState, *, toggles: ExperimentToggles = DEFAULT_TOGGLES
) -> str:
    """Toggle-aware exit routing (M3b spec §5.1 + M3c spec §5.3 + M4 §5.1). With
    DEFAULT_TOGGLES the conditionals reduce exactly to the shipped
    baseline's three."""
    if state["guard_error"] is None:
        if toggles.dual_candidate:
            # M4 exp 7: clean direct results detour through the dual tail.
            # Dual is checked BEFORE verify: dual+verify is unsanctioned and
            # verify_result is deliberately unreachable in it (config comment).
            return "plan_first_sql"
        # M3c exp 6: clean, non-empty results detour through the verifier.
        return "verify_result" if toggles.verify_result else "make_chart"
    if not toggles.repair_enabled:  # exp 2: self-correct OFF -- terminal
        return END
    if state["guard_error"] == "empty_result" and not toggles.repair_on_empty:
        # exp 4: a clean zero-row answer is terminal -- no repair, and no
        # make_chart on empty rows either.
        return END
    if state["repair_count"] >= REPAIR_RETRY_CAP:
        return END
    return "repair_sql"


def _route_after_compare(state: AgentState) -> str:
    """M4 spec §5.2: agreement or a failed candidate B ships the direct
    result; only a real disagreement spends a tie-breaker call."""
    if state["candidate_agreement"] == "disagree":
        return "tiebreak_sql"
    return "make_chart"


def _route_after_confirm(state: AgentState) -> str:
    """Human-confirmed redo loop (design doc 2026-07-09-hitl-redo-loop-design.md
    §2.5): only a real "wrong" verdict under the outer retry cap spends a
    redo cycle. Cap exhausted -> accept-on-exhaustion, same pattern
    _route_after_verify already uses for its own cap (M3c spec §5.3)."""
    if state["redo_verdict"] == "wrong" and state["redo_count"] < REDO_RETRY_CAP:
        return "generate_paraphrases"
    return END


def _route_after_verify(state: AgentState) -> str:
    """M3c spec §5.3. Aligned -> chart. Misaligned -> the existing repair
    loop, bounded by the SAME shared repair_count/REPAIR_RETRY_CAP as
    guard-error repairs (no second counter). Cap exhausted ->
    accept-on-exhaustion: ship the flagged result (semantic_feedback stays
    set as telemetry; guard_error is None so valid_sql scores correctly)."""
    if state["semantic_feedback"] is None:
        return "make_chart"
    if state["repair_count"] >= REPAIR_RETRY_CAP:
        return "make_chart"
    return "repair_sql"


def build_graph(
    *,
    checkpointer=None,
    toggles: ExperimentToggles | None = None,
    _bound: dict | None = None,
):
    """``_bound`` lets tests bind fake LLM clients / Chroma collections /
    a specific db_path into each node without threading them through
    every call site -- production callers never pass it. ``toggles``
    (M3b spec §5.1) selects a gated-experiment variant; None/defaults =
    the shipped baseline wiring, byte-for-byte.
    """
    bound = _bound or {}
    toggles = toggles or DEFAULT_TOGGLES
    llms = bound.get("_llms", {})
    collections = bound.get("_collections", {})
    db_path = bound.get("_db_path", "data/db.sqlite")

    builder = StateGraph(AgentState)
    builder.add_node("scope_gate", lambda s: scope_gate(s, llm=llms.get("scope_gate")))
    builder.add_node("clarify", clarify)
    if toggles.full_schema_context:
        # exp 1 (M3b spec §5.2): no retrieval -- all 8 enriched cards.
        builder.add_node("search_schema", full_schema_cards)
    else:
        builder.add_node(
            "search_schema",
            lambda s: search_schema(
                s,
                collection=collections.get("schema_cards"),
                # exp 3 (M3b spec §5.4): same dense retrieval, raw-card index.
                collection_name=(
                    "schema_cards_raw" if toggles.raw_schema_cards else "schema_cards"
                ),
            ),
        )
    builder.add_node(
        "lookup_column_values",
        lambda s: lookup_column_values(s, collection=collections.get("column_values")),
    )
    builder.add_node(
        "generate_sql",
        lambda s: generate_sql(
            s,
            llm=llms.get("generate_sql"),
            few_shot_collection=collections.get("few_shot_examples"),
            output_contract=toggles.output_contract,
        ),
    )
    builder.add_node("run_sql", lambda s: run_sql(s, db_path=db_path))
    builder.add_node("repair_sql", lambda s: repair_sql(s, llm=llms.get("repair_sql")))
    builder.add_node("make_chart", lambda s: make_chart(s, llm=llms.get("make_chart")))
    if toggles.verify_result:
        # M3c exp 6 (spec §5.3): registered only when the toggle is on so
        # the default graph's node set stays byte-identical to baseline.
        builder.add_node(
            "verify_result", lambda s: verify_result(s, llm=llms.get("verify_result"))
        )
    if toggles.dual_candidate:
        # M4 exp 7 (spec §5.1): registered only when the toggle is on so the
        # default graph's node set stays byte-identical to baseline.
        builder.add_node(
            "plan_first_sql",
            lambda s: plan_first_sql(
                s,
                llm=llms.get("plan_first_sql"),
                few_shot_collection=collections.get("few_shot_examples"),
                plan_thinking=toggles.plan_thinking,
            ),
        )
        builder.add_node("run_sql_b", lambda s: run_sql_b(s, db_path=db_path))
        builder.add_node("compare_candidates", compare_candidates)
        builder.add_node(
            "tiebreak_sql",
            lambda s: tiebreak_sql(
                s,
                llm=llms.get("tiebreak_sql"),
                few_shot_collection=collections.get("few_shot_examples"),
                plan_thinking=toggles.plan_thinking,
            ),
        )
        builder.add_node("run_sql_tb", lambda s: run_sql_tb(s, db_path=db_path))
        builder.add_node("resolve_candidates", resolve_candidates)
    if toggles.hitl_redo:
        # Human-confirmed redo loop (design doc §2.1): registered only when
        # the toggle is on so the default graph's node set stays
        # byte-identical to baseline. generate_paraphrases and
        # pick_paraphrase are deliberately separate nodes -- see
        # redo_question.py's module docstring for why they must never be
        # merged.
        builder.add_node("confirm_answer", confirm_answer)
        builder.add_node(
            "generate_paraphrases",
            lambda s: generate_paraphrases(s, llm=llms.get("generate_paraphrases")),
        )
        builder.add_node("pick_paraphrase", pick_paraphrase)

    builder.add_edge(START, "scope_gate")
    builder.add_conditional_edges(
        "scope_gate", _route_after_scope_gate, {"search_schema": "search_schema", "clarify": "clarify"}
    )
    builder.add_edge("clarify", "scope_gate")
    builder.add_edge("search_schema", "lookup_column_values")
    builder.add_edge("lookup_column_values", "generate_sql")
    builder.add_edge("generate_sql", "run_sql")
    run_sql_targets = {"make_chart": "make_chart", "repair_sql": "repair_sql", END: END}
    if toggles.verify_result:
        run_sql_targets["verify_result"] = "verify_result"
    if toggles.dual_candidate:
        run_sql_targets["plan_first_sql"] = "plan_first_sql"
    builder.add_conditional_edges(
        "run_sql",
        lambda s: _route_after_run_sql(s, toggles=toggles),
        run_sql_targets,
    )
    if toggles.verify_result:
        builder.add_conditional_edges(
            "verify_result",
            _route_after_verify,
            {"make_chart": "make_chart", "repair_sql": "repair_sql"},
        )
    if toggles.dual_candidate:
        builder.add_edge("plan_first_sql", "run_sql_b")
        builder.add_edge("run_sql_b", "compare_candidates")
        builder.add_conditional_edges(
            "compare_candidates",
            _route_after_compare,
            {"make_chart": "make_chart", "tiebreak_sql": "tiebreak_sql"},
        )
        builder.add_edge("tiebreak_sql", "run_sql_tb")
        builder.add_edge("run_sql_tb", "resolve_candidates")
        builder.add_edge("resolve_candidates", "make_chart")
    builder.add_edge("repair_sql", "run_sql")
    if toggles.hitl_redo:
        builder.add_edge("make_chart", "confirm_answer")
        builder.add_conditional_edges(
            "confirm_answer",
            _route_after_confirm,
            {"generate_paraphrases": "generate_paraphrases", END: END},
        )
        builder.add_edge("generate_paraphrases", "pick_paraphrase")
        builder.add_edge("pick_paraphrase", "scope_gate")
    else:
        builder.add_edge("make_chart", END)

    return builder.compile(checkpointer=checkpointer or InMemorySaver())


def _invoke_with_wall_clock_timeout(fn, /, *args, timeout: float, **kwargs):
    """Run ``fn(*args, **kwargs)`` on a worker thread and enforce a
    wall-clock ``timeout`` on the *caller's* side.

    Python's ``concurrent.futures`` (and threads in general) offer no safe
    way to forcibly kill already-running work, so this cannot "cancel" or
    "kill" ``fn`` on timeout -- it can only stop waiting for it. On timeout
    this function raises ``AgentTimeoutError`` and returns control to the
    caller immediately (at approximately ``timeout`` seconds), but the
    worker thread keeps running ``fn`` to completion in the background;
    its eventual result (or exception) is simply discarded.

    Deliberately does NOT use ``with ThreadPoolExecutor(...) as pool:``:
    the context manager's ``__exit__`` calls ``pool.shutdown(wait=True)``,
    which blocks until the submitted task finishes -- exactly the
    indefinite hang this wrapper exists to avoid. Calling
    ``shutdown(wait=False)`` instead lets the caller regain control at the
    deadline while the orphaned thread finishes (and is garbage collected)
    on its own.
    """
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(fn, *args, **kwargs)
    try:
        return future.result(timeout=timeout)
    except FutureTimeoutError as e:
        raise AgentTimeoutError(f"agent exceeded the {timeout}s wall-clock budget") from e
    finally:
        pool.shutdown(wait=False)


def _checkpointed_partial_state(graph, config) -> dict | None:
    """Best-effort snapshot of the last successfully checkpointed state
    (M3b spec §3.2). InMemorySaver persists channel values after each
    completed superstep, so after a mid-graph exception this holds
    everything up to and including the last node that finished (after a
    first-node failure: the initial input checkpoint). Never raises --
    recovery must not mask the original failure. On an AgentTimeoutError
    the orphaned worker may still be running; the snapshot is whatever had
    completed at read time (an undercount, never an overcount)."""
    try:
        values = graph.get_state(config).values
    except Exception:
        return None
    return dict(values) if values else None


def run_agent(
    question: str,
    *,
    thread_id: str = "default",
    graph=None,
    initial_state_overrides: dict | None = None,
    max_execution_time: float | None = None,
    toggles: ExperimentToggles | None = None,
) -> dict:
    # max_execution_time: M3a spec §6.2 -- the client throttle makes the
    # 45s production default unreachable for repair-heavy trajectories, so
    # run_eval passes its own budget. None = existing MAX_EXECUTION_TIME.
    # toggles: M3b spec §5.1 -- consumed ONLY when run_agent builds the
    # graph itself (same rule as _bound); a caller passing graph= has
    # already fixed its wiring.
    overrides = initial_state_overrides or {}
    graph = graph or build_graph(toggles=toggles, _bound=overrides)
    # M3c (spec §5.4) + M4 (spec §5.7) + human-confirmed redo (design doc
    # §5): the step cap is per-invocation config, not graph wiring, so the
    # toggles legitimately inform it even alongside a prebuilt graph=. The
    # shipped RECURSION_LIMIT default is untouched for every non-experiment
    # invocation (anti-auto-flip). Dual wins over verify; hitl_redo is
    # checked last -- order among the three is arbitrary since they are
    # never combined this trial (design doc §1), but must be deterministic.
    effective_toggles = toggles or DEFAULT_TOGGLES
    if effective_toggles.dual_candidate:
        limit = DUAL_RECURSION_LIMIT
    elif effective_toggles.verify_result:
        limit = VERIFY_RECURSION_LIMIT
    elif effective_toggles.hitl_redo:
        limit = REDO_RECURSION_LIMIT
    else:
        limit = RECURSION_LIMIT
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": limit}
    initial_state = {
        "question": question,
        "is_in_scope": None,
        "scope_reasoning": "",
        "schema_cards": [],
        "grounded_values": [],
        "sql": None,
        "guard_error": None,
        "repair_count": 0,
        "rows": None,
        "columns": None,
        "chart_config": None,
        "semantic_feedback": None,
        "semantic_flag_count": 0,
        "sql_b": None,
        "rows_b": None,
        "guard_error_b": None,
        "plan_b": None,
        "sql_tb": None,
        "rows_tb": None,
        "guard_error_tb": None,
        "candidate_agreement": None,
        "tiebreak_match": None,
        "selected_candidate": None,
        "redo_verdict": None,
        "redo_count": 0,
        "paraphrase_options": None,
        "llm_calls": [],
    }

    timeout = MAX_EXECUTION_TIME if max_execution_time is None else max_execution_time
    try:
        return _invoke_with_wall_clock_timeout(
            graph.invoke, initial_state, config, timeout=timeout
        )
    except Exception as e:
        # M3b spec §3.2: enrich, never replace -- the SAME exception object
        # propagates (callers' except clauses and recorded error strings are
        # unchanged), carrying the last checkpointed partial state so eval
        # error rows can recover billed llm_calls telemetry instead of
        # silently losing it.
        e.partial_state = _checkpointed_partial_state(graph, config)
        raise
