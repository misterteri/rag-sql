"""Tests for the manual-script reading-aid layer (design doc
2026-07-11-hitl-hard-sweep-design.md §2.2/§2.3). Everything here is pure
or fake-LLM-injected -- no real API, no terminal, no LangGraph runtime
needed (the loop tests use a scripted stand-in graph).
"""

from agent.manual_hitl_shared import (
    build_initial_state,
    format_rows,
    format_sql,
    GLOSS_INSTRUCTIONS,
    AnswerGloss,
    gloss_answer,
    run_interactive_loop,
)


def test_format_sql_pretty_prints_a_real_multijoin_query():
    sql = (
        "SELECT i1.item_code, v.vendor_name, MIN(q.unit_price) AS alt_lowest_price "
        "FROM alternate_parts ap JOIN items i1 ON i1.item_id = ap.item_id "
        "JOIN price_quotations q ON q.item_id = ap.alt_item_id "
        "JOIN vendors v ON v.vendor_id = q.vendor_id "
        "WHERE i1.category = 'Semiconductors' GROUP BY i1.item_code, v.vendor_name"
    )
    pretty = format_sql(sql)
    assert pretty.startswith("SELECT")
    assert "\n" in pretty  # actually multi-line now
    assert "JOIN items AS i1" in pretty
    assert "GROUP BY" in pretty


def test_format_sql_parse_failure_returns_input_unchanged():
    # Display helpers never raise mid-session (design doc §2.3/§5).
    assert format_sql("NOT REALLY SQL AT ALL ((") == "NOT REALLY SQL AT ALL (("


def test_format_rows_aligns_columns_and_renders_null():
    assert format_rows([(1, "a"), (None, "bb")]) == "1     a\nNULL  bb\n(2 rows total)"


def test_format_rows_empty():
    assert format_rows([]) == "(0 rows total)"


def test_format_rows_truncates_but_always_reports_the_true_total():
    out = format_rows([(i,) for i in range(25)])  # default limit=20
    lines = out.splitlines()
    assert len(lines) == 22  # 20 data rows + truncation note + total line
    assert lines[20] == "... (+5 more rows)"
    assert lines[21] == "(25 rows total)"
    assert "24" not in out  # truncated rows are genuinely absent


def test_format_rows_custom_limit():
    assert format_rows([(1,), (2,), (3,)], limit=2) == "1\n2\n... (+1 more rows)\n(3 rows total)"


def test_gloss_answer_returns_the_gloss_and_prompts_with_question_sql_and_row_sample(make_fake_llm):
    fake = make_fake_llm(AnswerGloss(gloss="It lists each vendor's cheapest quote."))
    rows = [(f"v{i}", i) for i in range(7)]

    out = gloss_answer("which vendor is cheapest?", "SELECT vendor_name FROM vendors", rows, llm=fake)

    assert out == "It lists each vendor's cheapest quote."
    (prompt,) = fake.calls
    assert GLOSS_INSTRUCTIONS in prompt
    assert "which vendor is cheapest?" in prompt
    assert "SELECT" in prompt and "vendors" in prompt
    # row sample is truncated to 5 but the TRUE total is in the prompt
    assert "(7 rows total)" in prompt
    assert "... (+2 more rows)" in prompt
    assert "v6" not in prompt  # truncated rows genuinely absent from the prompt


def test_gloss_instructions_describe_and_never_judge():
    """The gloss is a reading aid, not a correctness signal (design doc
    §2.3): its instructions must contain no verdict vocabulary. Mechanical
    denylist, same spirit as the paraphrase node's leakage test."""
    lowered = GLOSS_INSTRUCTIONS.lower()
    for banned in ("correct", "incorrect", "right", "wrong"):
        assert banned not in lowered


def test_gloss_answer_model_tier_is_registered():
    from agent.config import MODEL_TIERS

    assert MODEL_TIERS["gloss_answer"] == "gemini-2.5-flash-lite"


class _FakeInterrupt:
    def __init__(self, value):
        self.value = value


def _paused(payload):
    return {"__interrupt__": [_FakeInterrupt(payload)]}


class _ScriptedGraph:
    """Stands in for a compiled LangGraph: invoke() returns pre-scripted
    states in order and records every value it was invoked with -- enough
    to prove the loop's dispatch and resume plumbing without a runtime."""

    def __init__(self, states):
        self._states = list(states)
        self.invocations = []

    def invoke(self, value, config):
        self.invocations.append(value)
        return self._states.pop(0)


def test_loop_discriminates_all_three_payload_shapes_and_resumes_with_handler_values():
    """The regression lock for the refactor (design doc §2.2): each of the
    three interrupt payload shapes dispatches to ITS handler, in the
    shipped discrimination order -- a clarify payload must reach
    on_clarify, never KeyError on a missing 'paraphrases'/'sql' key (the
    exact bug class a prior review caught in the pre-refactor script)."""
    clarify_payload = {"reason": "out of scope", "original_question": "q0"}
    confirm_payload = {"question": "q1", "sql": "SELECT 1", "rows": [(1,)]}
    pick_payload = {"paraphrases": ["p1", "p2", "p3"], "original_question": "q1"}
    final = {"question": "p1", "sql": "SELECT 2", "rows": [(2,)], "redo_count": 1}
    graph = _ScriptedGraph(
        [_paused(clarify_payload), _paused(confirm_payload), _paused(pick_payload), final]
    )

    seen = []
    state = run_interactive_loop(
        graph,
        {"configurable": {"thread_id": "t"}},
        {"question": "q0"},
        on_confirm=lambda p: (seen.append(("confirm", p)), "wrong")[1],
        on_pick=lambda p: (seen.append(("pick", p)), p["paraphrases"][0])[1],
        on_clarify=lambda p: (seen.append(("clarify", p)), "restated")[1],
    )

    assert [kind for kind, _ in seen] == ["clarify", "confirm", "pick"]
    assert seen[0][1] == clarify_payload
    assert seen[1][1] == confirm_payload
    assert seen[2][1] == pick_payload
    assert state == final
    # first invoke carries the initial state; every later one a Command
    # whose .resume is exactly what the handler returned
    assert graph.invocations[0] == {"question": "q0"}
    assert [c.resume for c in graph.invocations[1:]] == ["restated", "wrong", "p1"]


def test_loop_returns_immediately_when_no_interrupt_fires():
    final = {"question": "q", "sql": "SELECT 1", "rows": [(1,)]}
    graph = _ScriptedGraph([final])

    def _boom(payload):  # pragma: no cover - must never be called
        raise AssertionError("no handler should fire without an interrupt")

    state = run_interactive_loop(
        graph, {}, {"question": "q"}, on_confirm=_boom, on_pick=_boom, on_clarify=_boom
    )
    assert state == final
    assert len(graph.invocations) == 1


def test_build_initial_state_matches_the_26_key_run_agent_shape():
    state = build_initial_state("which vendors are in Taiwan?")
    assert state == {
        "question": "which vendors are in Taiwan?", "is_in_scope": None,
        "scope_reasoning": "", "schema_cards": [], "grounded_values": [],
        "sql": None, "guard_error": None, "repair_count": 0, "rows": None,
        "chart_config": None, "semantic_feedback": None, "semantic_flag_count": 0,
        "sql_b": None, "rows_b": None, "guard_error_b": None, "plan_b": None,
        "sql_tb": None, "rows_tb": None, "guard_error_tb": None,
        "candidate_agreement": None, "tiebreak_match": None,
        "selected_candidate": None, "redo_verdict": None, "redo_count": 0,
        "paraphrase_options": None, "llm_calls": [],
    }
    assert len(state) == 26
