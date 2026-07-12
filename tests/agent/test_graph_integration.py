"""Drives the compiled graph through fakes end-to-end -- no real Gemini
call, no real embedding query (the retrieval collections are faked too,
same as their own unit tests): happy path, guard-block -> repair ->
success, repair-exhausted -> error state, out-of-scope -> interrupt ->
clarify -> resume.
"""

import time
from unittest.mock import MagicMock

import pytest
from langgraph.graph import END
from langgraph.types import Command

from agent.config import ExperimentToggles
from agent.graph import (
    AgentTimeoutError,
    _invoke_with_wall_clock_timeout,
    _route_after_compare,
    _route_after_confirm,
    _route_after_run_sql,
    _route_after_verify,
    build_graph,
    run_agent,
)
from agent.nodes.generate_sql import SqlDraft
from agent.nodes.repair_sql import SqlRepair
from agent.nodes.scope_gate import ScopeFeedback
from agent.nodes.make_chart import ChartConfig
from agent.nodes.plan_first_sql import PlanFirstDraft
from agent.nodes.redo_question import ParaphraseSet
from agent.nodes.verify_result import ResultVerdict


def _fake_schema_collection():
    fake = MagicMock()
    fake.query.return_value = {"metadatas": [[{"table": "vendors", "card_text": "Table: vendors..."}]]}
    return fake


def _fake_value_collection():
    fake = MagicMock()
    fake.query.return_value = {"metadatas": [[{"table": "vendors", "column": "country", "value": "Taiwan"}]]}
    return fake


def _fake_few_shot_collection():
    fake = MagicMock()
    fake.query.return_value = {
        "metadatas": [
            [{"input": "which vendors are active?", "output": "SELECT * FROM vendors WHERE active = 1"}]
        ]
    }
    return fake


def test_happy_path_reaches_make_chart(make_fake_llm, db_path):
    scope_llm = make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors"))
    sql_llm = make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3"))
    chart_llm = make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors"))

    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="happy-path",
        initial_state_overrides={
            "_llms": {"scope_gate": scope_llm, "generate_sql": sql_llm, "make_chart": chart_llm},
            "_collections": {
                "schema_cards": _fake_schema_collection(),
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )

    assert result["chart_config"]["chart_type"] == "table"
    assert result["guard_error"] is None
    assert [e["node"] for e in result["llm_calls"]] == [
        "scope_gate",
        "generate_sql",
        "make_chart",
    ]


def test_guard_block_then_repair_then_success(make_fake_llm, db_path):
    scope_llm = make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors"))
    sql_llm = make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3; DROP TABLE vendors"))
    repair_llm = make_fake_llm(SqlRepair(sql="SELECT vendor_name FROM vendors LIMIT 3"))
    chart_llm = make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors"))

    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="repair-path",
        initial_state_overrides={
            "_llms": {
                "scope_gate": scope_llm,
                "generate_sql": sql_llm,
                "repair_sql": repair_llm,
                "make_chart": chart_llm,
            },
            "_collections": {
                "schema_cards": _fake_schema_collection(),
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )

    assert result["guard_error"] is None
    assert result["repair_count"] == 1
    assert result["chart_config"] is not None


def test_repair_exhausted_ends_in_error_state(make_fake_llm, db_path):
    scope_llm = make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors"))
    sql_llm = make_fake_llm(SqlDraft(sql="DROP TABLE vendors"))
    repair_llm = make_fake_llm([SqlRepair(sql="DROP TABLE vendors")] * 3)

    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="exhausted-path",
        initial_state_overrides={
            "_llms": {"scope_gate": scope_llm, "generate_sql": sql_llm, "repair_sql": repair_llm},
            "_collections": {
                "schema_cards": _fake_schema_collection(),
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )

    assert result["guard_error"] is not None
    assert result["repair_count"] == 3
    assert result["chart_config"] is None
    # The operator.add reducer must ACCUMULATE loop entries, not overwrite:
    # 1 scope_gate + 1 generate_sql + 3 repair_sql = 5.
    assert len(result["llm_calls"]) == 5
    assert sum(e["node"] == "repair_sql" for e in result["llm_calls"]) == 3


def test_out_of_scope_pauses_then_resumes_through_the_full_graph(make_fake_llm, db_path):
    scope_llm = make_fake_llm(
        [
            ScopeFeedback(grade="out_of_scope", reasoning="not procurement"),
            ScopeFeedback(grade="in_scope", reasoning="about vendors"),
        ]
    )
    sql_llm = make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3"))
    chart_llm = make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors"))

    overrides = {
        "_llms": {"scope_gate": scope_llm, "generate_sql": sql_llm, "make_chart": chart_llm},
        "_collections": {
            "schema_cards": _fake_schema_collection(),
            "column_values": _fake_value_collection(),
            "few_shot_examples": _fake_few_shot_collection(),
        },
        "_db_path": db_path,
    }
    # _bound must be baked in at build_graph() time -- once a graph object
    # exists its node closures are fixed, so passing overrides to run_agent
    # below (which only consumes them when it builds a graph itself) would
    # silently do nothing here.
    graph = build_graph(_bound=overrides)

    first = run_agent("what's the weather?", thread_id="clarify-path", graph=graph)
    assert "__interrupt__" in first

    config = {"configurable": {"thread_id": "clarify-path"}}
    resumed = graph.invoke(Command(resume="which vendors are in Taiwan?"), config)
    assert resumed["is_in_scope"] is True
    assert resumed["chart_config"] is not None


def test_wall_clock_timeout_returns_control_promptly_not_after_hang_completes():
    """Regression test for the finding on run_agent()'s timeout wrapper:
    a genuine hang must not block the caller until the hung call finishes
    (or forever) -- the caller must regain control at ~``timeout`` seconds.

    Exercises ``_invoke_with_wall_clock_timeout`` directly (rather than the
    full graph) with a small injected timeout so the suite doesn't have to
    wait anywhere near the real 90s MAX_EXECUTION_TIME default, and with a
    fake "hung call" that sleeps well past the timeout so a regression to
    the old ``with ThreadPoolExecutor(...) as pool:`` (whose ``__exit__``
    blocks on ``shutdown(wait=True)``) would make this test itself hang.
    """

    def hangs_forever_ish():
        time.sleep(5.0)  # much longer than the 0.2s timeout below
        return "should never be observed by the caller"

    timeout = 0.2
    started = time.monotonic()
    with pytest.raises(AgentTimeoutError):
        _invoke_with_wall_clock_timeout(hangs_forever_ish, timeout=timeout)
    elapsed = time.monotonic() - started

    # The caller must regain control at ~timeout, not at ~5s (when the
    # sleeping call would actually finish) and not never.
    assert elapsed < 2.0


class _RaisingLLM:
    """Fake StructuredLLM whose invoke always raises -- simulates a
    transient Gemini failure (e.g. 503 UNAVAILABLE) inside a node."""

    def __init__(self, error: Exception):
        self._error = error

    def invoke(self, prompt: str):
        raise self._error


def test_midgraph_failure_attaches_partial_state_with_prior_llm_calls(make_fake_llm, db_path):
    """M3b spec §3.2: scope_gate completes (a real, billed call), then
    generate_sql dies -- the SAME exception type must propagate, now
    carrying the checkpointed partial state with scope_gate's entry."""
    scope_llm = make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors"))
    sql_llm = _RaisingLLM(RuntimeError("503 UNAVAILABLE: model overloaded"))

    with pytest.raises(RuntimeError) as exc_info:
        run_agent(
            "which vendors are in Taiwan?",
            thread_id="partial-state-path",
            initial_state_overrides={
                "_llms": {"scope_gate": scope_llm, "generate_sql": sql_llm},
                "_collections": {
                    "schema_cards": _fake_schema_collection(),
                    "column_values": _fake_value_collection(),
                    "few_shot_examples": _fake_few_shot_collection(),
                },
                "_db_path": db_path,
            },
        )

    assert "503 UNAVAILABLE" in str(exc_info.value)  # same exception, same message
    partial = exc_info.value.partial_state
    assert partial is not None
    assert [e["node"] for e in partial["llm_calls"]] == ["scope_gate"]


def test_first_node_failure_partial_state_has_no_llm_calls(db_path):
    """LangGraph writes an INPUT checkpoint when invoke starts, so a
    failure in the very first node yields the initial state (llm_calls
    empty), not None -- verified against langgraph 1.2.8. Harmless to the
    consumer: an empty merge."""
    scope_llm = _RaisingLLM(RuntimeError("503 on the very first call"))

    with pytest.raises(RuntimeError) as exc_info:
        run_agent(
            "which vendors are in Taiwan?",
            thread_id="first-node-failure-path",
            initial_state_overrides={
                "_llms": {"scope_gate": scope_llm},
                "_collections": {
                    "schema_cards": _fake_schema_collection(),
                    "column_values": _fake_value_collection(),
                    "few_shot_examples": _fake_few_shot_collection(),
                },
                "_db_path": db_path,
            },
        )

    partial = exc_info.value.partial_state
    assert partial is not None
    assert partial["llm_calls"] == []


def test_route_defaults_reproduce_baseline_routing():
    assert _route_after_run_sql({"guard_error": None, "repair_count": 0}) == "make_chart"
    assert _route_after_run_sql({"guard_error": "policy: DML", "repair_count": 0}) == "repair_sql"
    assert _route_after_run_sql({"guard_error": "empty_result", "repair_count": 0}) == "repair_sql"
    assert _route_after_run_sql({"guard_error": "policy: DML", "repair_count": 3}) == END


def test_route_no_repair_toggle_ends_on_any_guard_error():
    t = ExperimentToggles(repair_enabled=False)
    assert _route_after_run_sql({"guard_error": "policy: DML", "repair_count": 0}, toggles=t) == END
    assert _route_after_run_sql({"guard_error": "empty_result", "repair_count": 0}, toggles=t) == END
    assert _route_after_run_sql({"guard_error": None, "repair_count": 0}, toggles=t) == "make_chart"


def test_route_skip_empty_repair_toggle_is_empty_specific():
    t = ExperimentToggles(repair_on_empty=False)
    assert _route_after_run_sql({"guard_error": "empty_result", "repair_count": 0}, toggles=t) == END
    # a REAL guard error still repairs under this toggle
    assert _route_after_run_sql({"guard_error": "policy: DML", "repair_count": 0}, toggles=t) == "repair_sql"


def test_no_repair_graph_ends_without_repair_calls(make_fake_llm, db_path):
    scope_llm = make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors"))
    sql_llm = make_fake_llm(SqlDraft(sql="DROP TABLE vendors"))  # guard-blocked

    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="no-repair-path",
        toggles=ExperimentToggles(repair_enabled=False),
        initial_state_overrides={
            "_llms": {"scope_gate": scope_llm, "generate_sql": sql_llm},
            "_collections": {
                "schema_cards": _fake_schema_collection(),
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )

    assert result["guard_error"] is not None
    assert result["repair_count"] == 0
    assert result["chart_config"] is None
    assert [e["node"] for e in result["llm_calls"]] == ["scope_gate", "generate_sql"]


def test_skip_empty_repair_graph_ends_on_clean_empty(make_fake_llm, db_path):
    scope_llm = make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors"))
    # Valid SQL, guard-passes, guaranteed zero rows (vendor_ids are positive).
    sql_llm = make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors WHERE vendor_id = -1"))

    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="skip-empty-path",
        toggles=ExperimentToggles(repair_on_empty=False),
        initial_state_overrides={
            "_llms": {"scope_gate": scope_llm, "generate_sql": sql_llm},
            "_collections": {
                "schema_cards": _fake_schema_collection(),
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )

    assert result["rows"] == []
    assert result["guard_error"] == "empty_result"
    assert result["repair_count"] == 0        # repair never fired
    assert result["chart_config"] is None     # and make_chart was skipped too
    assert [e["node"] for e in result["llm_calls"]] == ["scope_gate", "generate_sql"]


def test_full_schema_toggle_bypasses_schema_retrieval(make_fake_llm, db_path):
    scope_llm = make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors"))
    sql_llm = make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3"))
    chart_llm = make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors"))
    schema_collection = _fake_schema_collection()

    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="full-schema-path",
        toggles=ExperimentToggles(full_schema_context=True),
        initial_state_overrides={
            "_llms": {"scope_gate": scope_llm, "generate_sql": sql_llm, "make_chart": chart_llm},
            "_collections": {
                "schema_cards": schema_collection,
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )

    assert len(result["schema_cards"]) == 8
    schema_collection.query.assert_not_called()  # retrieval genuinely bypassed
    assert result["chart_config"] is not None    # rest of the graph unaffected


def test_raw_cards_toggle_routes_retrieval_to_the_raw_collection(
    make_fake_llm, db_path, monkeypatch
):
    import agent.nodes.search_schema as search_schema_module

    requested = {}

    class _FakeClient:
        def get_collection(self, name, embedding_function=None):
            requested["name"] = name
            fake = MagicMock()
            fake.query.return_value = {
                "metadatas": [[{"table": "vendors", "card_text": "Table: vendors\nColumns:..."}]]
            }
            return fake

    monkeypatch.setattr(search_schema_module, "get_chroma_client", lambda: _FakeClient())
    monkeypatch.setattr(search_schema_module, "get_embedding_function", lambda: None)

    scope_llm = make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors"))
    sql_llm = make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3"))
    chart_llm = make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors"))

    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="raw-cards-path",
        toggles=ExperimentToggles(raw_schema_cards=True),
        initial_state_overrides={
            "_llms": {"scope_gate": scope_llm, "generate_sql": sql_llm, "make_chart": chart_llm},
            # deliberately NO "schema_cards" binding -> search_schema takes
            # its real-client path, which the monkeypatched client records.
            "_collections": {
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )

    assert requested["name"] == "schema_cards_raw"
    assert result["chart_config"] is not None


def test_m3c_config_toggles_default_off_and_verify_tier_present():
    from agent.config import (
        DEFAULT_TOGGLES,
        MODEL_TIERS,
        RECURSION_LIMIT,
        VERIFY_RECURSION_LIMIT,
    )

    assert DEFAULT_TOGGLES.output_contract is False
    assert DEFAULT_TOGGLES.verify_result is False
    # the four M3b fields keep their baseline defaults
    assert DEFAULT_TOGGLES.full_schema_context is False
    assert DEFAULT_TOGGLES.repair_enabled is True
    assert DEFAULT_TOGGLES.raw_schema_cards is False
    assert DEFAULT_TOGGLES.repair_on_empty is True
    # llm_call_entry reads MODEL_TIERS[node] -- a missing key would KeyError
    # the first time the verifier node ever records telemetry.
    assert MODEL_TIERS["verify_result"] == "gemini-2.5-flash"
    # the shipped default is untouched (anti-auto-flip, spec §6.3); the
    # verify-ON headroom lives in its own constant, selected per invocation.
    assert RECURSION_LIMIT == 20
    assert VERIFY_RECURSION_LIMIT == 25


def test_baseline_final_state_carries_semantic_channel_defaults(make_fake_llm, db_path):
    """The new channels exist on every run (so eval rows can read them
    unconditionally) but stay at their inert defaults on the baseline graph."""
    scope_llm = make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors"))
    sql_llm = make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3"))
    chart_llm = make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors"))

    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="semantic-defaults-path",
        initial_state_overrides={
            "_llms": {"scope_gate": scope_llm, "generate_sql": sql_llm, "make_chart": chart_llm},
            "_collections": {
                "schema_cards": _fake_schema_collection(),
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )

    assert result["semantic_feedback"] is None
    assert result["semantic_flag_count"] == 0


def test_route_after_run_sql_verify_toggle_sends_clean_results_to_verifier():
    t = ExperimentToggles(verify_result=True)
    assert _route_after_run_sql({"guard_error": None, "repair_count": 0}, toggles=t) == "verify_result"
    # guard-error paths are untouched by the toggle
    assert _route_after_run_sql({"guard_error": "policy: DML", "repair_count": 0}, toggles=t) == "repair_sql"
    assert _route_after_run_sql({"guard_error": "empty_result", "repair_count": 0}, toggles=t) == "repair_sql"
    assert _route_after_run_sql({"guard_error": "policy: DML", "repair_count": 3}, toggles=t) == END


def test_output_contract_toggle_reaches_generate_sql_through_run_agent(make_fake_llm, db_path):
    """The MAJOR gap this test exists to close: Task 2 built and unit-
    tested generate_sql's output_contract parameter in total isolation
    (calling the function directly) -- nothing before this test ever
    proved ExperimentToggles.output_contract actually reaches the prompt
    when the graph is built and run for real. Without wiring it into
    build_graph's generate_sql add_node call, `--experiment
    output-contract` would silently render byte-identical prompts to
    baseline and Task 8's whole manual run would measure nothing."""
    from agent.nodes.generate_sql import OUTPUT_CONTRACT

    sql_llm = make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3"))
    scope_llm = make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors"))
    chart_llm = make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors"))

    run_agent(
        "which vendors are in Taiwan?",
        thread_id="output-contract-wiring-path",
        toggles=ExperimentToggles(output_contract=True),
        initial_state_overrides={
            "_llms": {"scope_gate": scope_llm, "generate_sql": sql_llm, "make_chart": chart_llm},
            "_collections": {
                "schema_cards": _fake_schema_collection(),
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )

    assert OUTPUT_CONTRACT in sql_llm.calls[0]

    # And the toggle OFF (default) path stays byte-identical -- no contract text.
    sql_llm_off = make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3"))
    run_agent(
        "which vendors are in Taiwan?",
        thread_id="output-contract-off-path",
        initial_state_overrides={
            "_llms": {"scope_gate": scope_llm, "generate_sql": sql_llm_off, "make_chart": chart_llm},
            "_collections": {
                "schema_cards": _fake_schema_collection(),
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )
    assert OUTPUT_CONTRACT not in sql_llm_off.calls[0]


def test_run_agent_selects_the_verify_recursion_limit_only_with_the_toggle():
    from agent.config import RECURSION_LIMIT, VERIFY_RECURSION_LIMIT

    captured = {}

    class _CapturingGraph:
        def invoke(self, state, config):
            captured["limit"] = config["recursion_limit"]
            return dict(state)

    run_agent("q?", graph=_CapturingGraph())
    assert captured["limit"] == RECURSION_LIMIT

    run_agent("q?", graph=_CapturingGraph(), toggles=ExperimentToggles(verify_result=True))
    assert captured["limit"] == VERIFY_RECURSION_LIMIT


def test_route_after_verify_covers_aligned_budget_and_exhaustion():
    assert _route_after_verify({"semantic_feedback": None, "repair_count": 0}) == "make_chart"
    assert _route_after_verify(
        {"semantic_feedback": "semantic_mismatch: x", "repair_count": 0}
    ) == "repair_sql"
    # accept-on-exhaustion (M3c spec §5.3)
    assert _route_after_verify(
        {"semantic_feedback": "semantic_mismatch: x", "repair_count": 3}
    ) == "make_chart"


def _verify_overrides(db_path, scope_llm, sql_llm, verify_llm, chart_llm, repair_llm=None):
    llms = {
        "scope_gate": scope_llm,
        "generate_sql": sql_llm,
        "verify_result": verify_llm,
        "make_chart": chart_llm,
    }
    if repair_llm is not None:
        llms["repair_sql"] = repair_llm
    return {
        "_llms": llms,
        "_collections": {
            "schema_cards": _fake_schema_collection(),
            "column_values": _fake_value_collection(),
            "few_shot_examples": _fake_few_shot_collection(),
        },
        "_db_path": db_path,
    }


def test_verify_on_aligned_happy_path(make_fake_llm, db_path):
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="verify-aligned-path",
        toggles=ExperimentToggles(verify_result=True),
        initial_state_overrides=_verify_overrides(
            db_path,
            make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
            make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3")),
            make_fake_llm(ResultVerdict(verdict="aligned", reason="")),
            make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
        ),
    )

    assert result["chart_config"] is not None
    assert result["semantic_feedback"] is None
    assert result["semantic_flag_count"] == 0
    assert [e["node"] for e in result["llm_calls"]] == [
        "scope_gate", "generate_sql", "verify_result", "make_chart",
    ]


def test_verify_flags_then_repair_fixes_then_second_verify_aligns(make_fake_llm, db_path):
    repair_llm = make_fake_llm(SqlRepair(sql="SELECT vendor_name FROM vendors LIMIT 3"))
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="verify-repair-path",
        toggles=ExperimentToggles(verify_result=True),
        initial_state_overrides=_verify_overrides(
            db_path,
            make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
            make_fake_llm(SqlDraft(sql="SELECT vendor_id FROM vendors LIMIT 3")),
            make_fake_llm([
                ResultVerdict(verdict="misaligned", reason="question asks for names, not ids"),
                ResultVerdict(verdict="aligned", reason=""),
            ]),
            make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
            repair_llm=repair_llm,
        ),
    )

    assert result["repair_count"] == 1
    assert result["semantic_flag_count"] == 1
    assert result["semantic_feedback"] is None  # second verdict cleared it
    assert result["guard_error"] is None
    assert result["chart_config"] is not None
    assert [e["node"] for e in result["llm_calls"]] == [
        "scope_gate", "generate_sql", "verify_result", "repair_sql",
        "verify_result", "make_chart",
    ]
    # the repair prompt actually carried the verifier's reason
    assert "semantic_mismatch: question asks for names, not ids" in repair_llm.calls[0]


def test_verify_flags_persistently_accepts_after_cap_with_flag_recorded(make_fake_llm, db_path):
    """Accept-on-exhaustion (M3c spec §5.3): 3 repairs, then the flagged
    result ships anyway -- guard_error None (valid_sql-safe), feedback and
    counter preserved as honest telemetry.

    Relies on conftest's FakeStructuredLLM repeat-last behavior: a single
    scripted ResultVerdict(misaligned) is returned on ALL four verify
    calls, and the single SqlRepair is reused across the 3 repairs (the
    3-item list form below is equivalent and kept for explicitness)."""
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="verify-exhausted-path",
        toggles=ExperimentToggles(verify_result=True),
        initial_state_overrides=_verify_overrides(
            db_path,
            make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
            make_fake_llm(SqlDraft(sql="SELECT vendor_id FROM vendors LIMIT 3")),
            make_fake_llm(ResultVerdict(verdict="misaligned", reason="still wrong")),
            make_fake_llm(ChartConfig(chart_type="table", x="vendor_id", y="", title="Vendors")),
            repair_llm=make_fake_llm([SqlRepair(sql="SELECT vendor_id FROM vendors LIMIT 3")] * 3),
        ),
    )

    assert result["repair_count"] == 3
    assert result["semantic_flag_count"] == 4          # flagged on every verify pass
    assert result["semantic_feedback"] == "semantic_mismatch: still wrong"
    assert result["guard_error"] is None               # never impersonates the guard
    assert result["chart_config"] is not None          # accepted, not an error state
    assert [e["node"] for e in result["llm_calls"]] == [
        "scope_gate", "generate_sql",
        "verify_result", "repair_sql",
        "verify_result", "repair_sql",
        "verify_result", "repair_sql",
        "verify_result", "make_chart",
    ]


def test_verify_on_empty_result_takes_the_existing_repair_path_not_the_verifier(make_fake_llm, db_path):
    verify_llm = make_fake_llm(ResultVerdict(verdict="aligned", reason=""))
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="verify-empty-path",
        toggles=ExperimentToggles(verify_result=True),
        initial_state_overrides=_verify_overrides(
            db_path,
            make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
            make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors WHERE vendor_id = -1")),
            verify_llm,
            make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
            repair_llm=make_fake_llm(SqlRepair(sql="SELECT vendor_name FROM vendors LIMIT 3")),
        ),
    )

    # empty -> empty_result repair (existing path), fixed SQL -> clean ->
    # verifier fires exactly once, on the non-empty result only.
    assert result["repair_count"] == 1
    assert len(verify_llm.calls) == 1
    assert result["chart_config"] is not None


def test_m4_config_toggles_default_off_and_dual_tiers_present():
    from agent.config import (
        DEFAULT_TOGGLES,
        DUAL_RECURSION_LIMIT,
        MODEL_TIERS,
        PLAN_THINKING_BUDGET,
        RECURSION_LIMIT,
        VERIFY_RECURSION_LIMIT,
    )

    assert DEFAULT_TOGGLES.dual_candidate is False
    assert DEFAULT_TOGGLES.plan_thinking is False
    # the six pre-M4 fields keep their baseline defaults
    assert DEFAULT_TOGGLES.full_schema_context is False
    assert DEFAULT_TOGGLES.repair_enabled is True
    assert DEFAULT_TOGGLES.raw_schema_cards is False
    assert DEFAULT_TOGGLES.repair_on_empty is True
    assert DEFAULT_TOGGLES.output_contract is False
    assert DEFAULT_TOGGLES.verify_result is False
    # llm_call_entry reads MODEL_TIERS[node] -- a missing key would KeyError
    # the first time either new node records telemetry.
    assert MODEL_TIERS["plan_first_sql"] == "gemini-2.5-flash"
    assert MODEL_TIERS["tiebreak_sql"] == "gemini-2.5-flash"
    # shipped defaults untouched (anti-auto-flip, M4 spec §7.4); the dual-ON
    # headroom lives in its own constant, selected per invocation.
    assert RECURSION_LIMIT == 20
    assert VERIFY_RECURSION_LIMIT == 25
    assert DUAL_RECURSION_LIMIT == 30
    assert PLAN_THINKING_BUDGET == 512


def test_baseline_final_state_carries_dual_channel_defaults(make_fake_llm, db_path):
    """The ten M4 channels exist on every run (so eval rows can read them
    unconditionally) but stay at their inert defaults on the baseline graph."""
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="dual-defaults-path",
        initial_state_overrides={
            "_llms": {
                "scope_gate": make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
                "generate_sql": make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3")),
                "make_chart": make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
            },
            "_collections": {
                "schema_cards": _fake_schema_collection(),
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )

    for field in (
        "sql_b", "rows_b", "guard_error_b", "plan_b",
        "sql_tb", "rows_tb", "guard_error_tb",
        "candidate_agreement", "tiebreak_match", "selected_candidate",
    ):
        assert result[field] is None


def _plan_draft(sql):
    return PlanFirstDraft(
        tables=["vendors"], joins="none", aggregations="none",
        filters="none", output_columns="vendor_name", sql=sql,
    )


def _dual_overrides(db_path, scope_llm, sql_llm, plan_llm, chart_llm,
                    tb_llm=None, repair_llm=None):
    llms = {
        "scope_gate": scope_llm,
        "generate_sql": sql_llm,
        "plan_first_sql": plan_llm,
        "make_chart": chart_llm,
    }
    if tb_llm is not None:
        llms["tiebreak_sql"] = tb_llm
    if repair_llm is not None:
        llms["repair_sql"] = repair_llm
    return {
        "_llms": llms,
        "_collections": {
            "schema_cards": _fake_schema_collection(),
            "column_values": _fake_value_collection(),
            "few_shot_examples": _fake_few_shot_collection(),
        },
        "_db_path": db_path,
    }


def test_route_after_run_sql_dual_toggle_sends_clean_results_to_plan_first():
    t = ExperimentToggles(dual_candidate=True)
    assert _route_after_run_sql({"guard_error": None, "repair_count": 0}, toggles=t) == "plan_first_sql"
    # guard-error paths are untouched by the toggle
    assert _route_after_run_sql({"guard_error": "policy: DML", "repair_count": 0}, toggles=t) == "repair_sql"
    assert _route_after_run_sql({"guard_error": "empty_result", "repair_count": 0}, toggles=t) == "repair_sql"
    assert _route_after_run_sql({"guard_error": "policy: DML", "repair_count": 3}, toggles=t) == END
    # defaults regression: today's routing, exactly
    assert _route_after_run_sql({"guard_error": None, "repair_count": 0}) == "make_chart"


def test_route_after_compare_only_disagreement_spends_a_tiebreaker():
    assert _route_after_compare({"candidate_agreement": "agree"}) == "make_chart"
    assert _route_after_compare({"candidate_agreement": "b_failed"}) == "make_chart"
    assert _route_after_compare({"candidate_agreement": "disagree"}) == "tiebreak_sql"


def test_run_agent_selects_the_dual_recursion_limit_only_with_the_toggle():
    from agent.config import DUAL_RECURSION_LIMIT, RECURSION_LIMIT

    captured = {}

    class _CapturingGraph:
        def invoke(self, state, config):
            captured["limit"] = config["recursion_limit"]
            return dict(state)

    run_agent("q?", graph=_CapturingGraph())
    assert captured["limit"] == RECURSION_LIMIT

    run_agent("q?", graph=_CapturingGraph(), toggles=ExperimentToggles(dual_candidate=True))
    assert captured["limit"] == DUAL_RECURSION_LIMIT


def test_dual_agreement_path_ships_direct(make_fake_llm, db_path):
    direct_sql = "SELECT vendor_name FROM vendors ORDER BY vendor_id LIMIT 3"
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="dual-agree-path",
        toggles=ExperimentToggles(dual_candidate=True),
        initial_state_overrides=_dual_overrides(
            db_path,
            make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
            make_fake_llm(SqlDraft(sql=direct_sql)),
            # different SQL text, provably identical rows -> agreement
            make_fake_llm(_plan_draft("SELECT vendor_name FROM vendors ORDER BY vendor_id ASC LIMIT 3")),
            make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
        ),
    )

    assert result["candidate_agreement"] == "agree"
    assert result["selected_candidate"] == "direct"
    assert result["sql"] == direct_sql
    assert result["guard_error"] is None
    assert result["tiebreak_match"] is None
    assert result["chart_config"] is not None
    assert [e["node"] for e in result["llm_calls"]] == [
        "scope_gate", "generate_sql", "plan_first_sql", "make_chart",
    ]


def test_dual_disagreement_b_wins_the_vote_and_ships(make_fake_llm, db_path):
    b_sql = "SELECT vendor_name FROM vendors ORDER BY vendor_id LIMIT 2"
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="dual-b-wins-path",
        toggles=ExperimentToggles(dual_candidate=True),
        initial_state_overrides=_dual_overrides(
            db_path,
            make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
            make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors ORDER BY vendor_id LIMIT 3")),
            make_fake_llm(_plan_draft(b_sql)),  # 2 rows vs direct's 3 -> disagree
            make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
            tb_llm=make_fake_llm(
                _plan_draft("SELECT vendor_name FROM vendors ORDER BY vendor_id ASC LIMIT 2")
            ),  # tie-breaker reproduces B's rows -> B wins the vote
        ),
    )

    assert result["candidate_agreement"] == "disagree"
    assert result["tiebreak_match"] == "plan_first"
    assert result["selected_candidate"] == "plan_first"
    assert result["sql"] == b_sql          # the winner ships through the primary channels
    assert len(result["rows"]) == 2
    assert result["guard_error"] is None   # valid_sql integrity by construction
    assert result["chart_config"] is not None
    assert [e["node"] for e in result["llm_calls"]] == [
        "scope_gate", "generate_sql", "plan_first_sql", "tiebreak_sql", "make_chart",
    ]


def test_dual_three_way_disagreement_falls_back_to_direct(make_fake_llm, db_path):
    direct_sql = "SELECT vendor_name FROM vendors ORDER BY vendor_id LIMIT 3"
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="dual-neither-path",
        toggles=ExperimentToggles(dual_candidate=True),
        initial_state_overrides=_dual_overrides(
            db_path,
            make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
            make_fake_llm(SqlDraft(sql=direct_sql)),
            make_fake_llm(_plan_draft("SELECT vendor_name FROM vendors ORDER BY vendor_id LIMIT 2")),
            make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
            tb_llm=make_fake_llm(_plan_draft("SELECT vendor_name FROM vendors ORDER BY vendor_id LIMIT 4")),
        ),
    )

    assert result["candidate_agreement"] == "disagree"
    assert result["tiebreak_match"] == "neither"
    assert result["selected_candidate"] == "direct"
    assert result["sql"] == direct_sql
    assert result["chart_config"] is not None


def test_dual_b_failed_ships_direct_without_spending_a_tiebreaker(make_fake_llm, db_path):
    tb_llm = make_fake_llm(_plan_draft("SELECT 1"))
    direct_sql = "SELECT vendor_name FROM vendors ORDER BY vendor_id LIMIT 3"
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="dual-b-failed-path",
        toggles=ExperimentToggles(dual_candidate=True),
        initial_state_overrides=_dual_overrides(
            db_path,
            make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
            make_fake_llm(SqlDraft(sql=direct_sql)),
            # empty result -> guard_error_b == "empty_result" -> b_failed
            make_fake_llm(_plan_draft("SELECT vendor_name FROM vendors WHERE vendor_id = -1")),
            make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
            tb_llm=tb_llm,
        ),
    )

    assert result["candidate_agreement"] == "b_failed"
    assert result["selected_candidate"] == "direct"
    assert result["sql"] == direct_sql
    assert tb_llm.calls == []              # a failed candidate never spends a tie-breaker
    assert result["chart_config"] is not None


def test_dual_direct_guard_failure_never_generates_candidate_b(make_fake_llm, db_path):
    """Terminal direct failures end exactly as baseline ends -- no candidate-B
    cost is spent on a question baseline would have failed anyway (spec §5.1)."""
    plan_llm = make_fake_llm(_plan_draft("SELECT 1"))
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="dual-direct-fails-path",
        toggles=ExperimentToggles(dual_candidate=True),
        initial_state_overrides=_dual_overrides(
            db_path,
            make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
            make_fake_llm(SqlDraft(sql="DELETE FROM vendors")),
            plan_llm,
            make_fake_llm(ChartConfig(chart_type="table", x="v", y="", title="t")),
            repair_llm=make_fake_llm(SqlRepair(sql="DELETE FROM vendors")),
        ),
    )

    assert result["guard_error"] is not None
    assert result["repair_count"] == 3
    assert plan_llm.calls == []
    assert result["chart_config"] is None


def test_dual_off_default_graph_never_touches_the_new_nodes(make_fake_llm, db_path):
    plan_llm = make_fake_llm(_plan_draft("SELECT 1"))
    tb_llm = make_fake_llm(_plan_draft("SELECT 1"))
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="dual-off-path",
        initial_state_overrides=_dual_overrides(
            db_path,
            make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
            make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3")),
            plan_llm,
            make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
            tb_llm=tb_llm,
        ),
    )

    assert plan_llm.calls == []
    assert tb_llm.calls == []
    assert result["candidate_agreement"] is None
    assert result["selected_candidate"] is None
    assert [e["node"] for e in result["llm_calls"]] == ["scope_gate", "generate_sql", "make_chart"]


def test_hitl_redo_config_toggle_default_off_and_tier_present():
    from agent.config import (
        DEFAULT_TOGGLES,
        DUAL_RECURSION_LIMIT,
        MODEL_TIERS,
        RECURSION_LIMIT,
        REDO_RECURSION_LIMIT,
        REDO_RETRY_CAP,
        VERIFY_RECURSION_LIMIT,
    )

    assert DEFAULT_TOGGLES.hitl_redo is False
    # the eight pre-existing fields keep their baseline defaults
    assert DEFAULT_TOGGLES.full_schema_context is False
    assert DEFAULT_TOGGLES.repair_enabled is True
    assert DEFAULT_TOGGLES.raw_schema_cards is False
    assert DEFAULT_TOGGLES.repair_on_empty is True
    assert DEFAULT_TOGGLES.output_contract is False
    assert DEFAULT_TOGGLES.verify_result is False
    assert DEFAULT_TOGGLES.dual_candidate is False
    assert DEFAULT_TOGGLES.plan_thinking is False
    # llm_call_entry reads MODEL_TIERS[node] -- a missing key would KeyError
    # the first time generate_paraphrases records telemetry.
    assert MODEL_TIERS["generate_paraphrases"] == "gemini-2.5-flash-lite"
    # shipped defaults untouched (anti-auto-flip); the redo-ON headroom lives
    # in its own constant, selected per invocation.
    assert RECURSION_LIMIT == 20
    assert VERIFY_RECURSION_LIMIT == 25
    assert DUAL_RECURSION_LIMIT == 30
    assert REDO_RECURSION_LIMIT == 50
    assert REDO_RETRY_CAP == 2


def test_baseline_final_state_carries_redo_channel_defaults(make_fake_llm, db_path):
    """The three new channels exist on every run (so a future eval row
    could read them unconditionally) but stay at their inert defaults on
    the baseline graph."""
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="hitl-redo-defaults-path",
        initial_state_overrides={
            "_llms": {
                "scope_gate": make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
                "generate_sql": make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3")),
                "make_chart": make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
            },
            "_collections": {
                "schema_cards": _fake_schema_collection(),
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )

    assert result["redo_verdict"] is None
    assert result["redo_count"] == 0
    assert result["paraphrase_options"] is None


def _paraphrase_draft(options=None):
    return ParaphraseSet(
        options=options
        or [
            "reading one of the question",
            "reading two of the question",
            "reading three of the question",
        ]
    )


def test_route_after_confirm_only_wrong_under_the_cap_redoes():
    assert _route_after_confirm({"redo_verdict": "ok", "redo_count": 0}) == END
    assert _route_after_confirm({"redo_verdict": "wrong", "redo_count": 0}) == "generate_paraphrases"
    assert _route_after_confirm({"redo_verdict": "wrong", "redo_count": 1}) == "generate_paraphrases"
    # cap hit -- accept the latest answer rather than loop forever
    assert _route_after_confirm({"redo_verdict": "wrong", "redo_count": 2}) == END


def test_run_agent_selects_the_redo_recursion_limit_only_with_the_toggle():
    from agent.config import RECURSION_LIMIT, REDO_RECURSION_LIMIT

    captured = {}

    class _CapturingGraph:
        def invoke(self, state, config):
            captured["limit"] = config["recursion_limit"]
            return dict(state)

    run_agent("q?", graph=_CapturingGraph())
    assert captured["limit"] == RECURSION_LIMIT

    run_agent("q?", graph=_CapturingGraph(), toggles=ExperimentToggles(hitl_redo=True))
    assert captured["limit"] == REDO_RECURSION_LIMIT


def test_hitl_redo_off_default_graph_never_touches_the_new_nodes(make_fake_llm, db_path):
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="hitl-off-path",
        initial_state_overrides={
            "_llms": {
                "scope_gate": make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
                "generate_sql": make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3")),
                "make_chart": make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
            },
            "_collections": {
                "schema_cards": _fake_schema_collection(),
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )

    assert "__interrupt__" not in result
    assert result["redo_verdict"] is None
    assert result["redo_count"] == 0
    assert result["paraphrase_options"] is None
    assert [e["node"] for e in result["llm_calls"]] == ["scope_gate", "generate_sql", "make_chart"]


def _confirm_overrides(db_path, scope_llm, sql_llm, chart_llm, gen_paraphrase_llm=None):
    llms = {"scope_gate": scope_llm, "generate_sql": sql_llm, "make_chart": chart_llm}
    if gen_paraphrase_llm is not None:
        llms["generate_paraphrases"] = gen_paraphrase_llm
    return {
        "_llms": llms,
        "_collections": {
            "schema_cards": _fake_schema_collection(),
            "column_values": _fake_value_collection(),
            "few_shot_examples": _fake_few_shot_collection(),
        },
        "_db_path": db_path,
    }


def _hitl_initial_state(question):
    return {
        "question": question, "is_in_scope": None, "scope_reasoning": "",
        "schema_cards": [], "grounded_values": [], "sql": None, "guard_error": None,
        "repair_count": 0, "rows": None, "chart_config": None, "semantic_feedback": None,
        "semantic_flag_count": 0, "sql_b": None, "rows_b": None, "guard_error_b": None,
        "plan_b": None, "sql_tb": None, "rows_tb": None, "guard_error_tb": None,
        "candidate_agreement": None, "tiebreak_match": None, "selected_candidate": None,
        "redo_verdict": None, "redo_count": 0, "paraphrase_options": None, "llm_calls": [],
    }


def test_hitl_redo_on_confirming_ok_ends_cleanly(make_fake_llm, db_path):
    graph = build_graph(
        toggles=ExperimentToggles(hitl_redo=True),
        _bound=_confirm_overrides(
            db_path,
            make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
            make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3")),
            make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
        ),
    )
    config = {"configurable": {"thread_id": "hitl-ok-e2e"}, "recursion_limit": 50}

    paused = graph.invoke(_hitl_initial_state("which vendors are in Taiwan?"), config)
    assert "__interrupt__" in paused
    assert paused["__interrupt__"][0].value["question"] == "which vendors are in Taiwan?"

    resumed = graph.invoke(Command(resume="ok"), config)
    assert "__interrupt__" not in resumed
    assert resumed["redo_verdict"] == "ok"
    assert resumed["sql"] == "SELECT vendor_name FROM vendors LIMIT 3"


def test_hitl_redo_on_wrong_then_pick_reruns_and_ends(make_fake_llm, db_path):
    sql_calls = [
        SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3"),
        SqlDraft(sql="SELECT vendor_name FROM vendors ORDER BY vendor_id LIMIT 5"),
    ]
    graph = build_graph(
        toggles=ExperimentToggles(hitl_redo=True),
        _bound=_confirm_overrides(
            db_path,
            make_fake_llm([
                ScopeFeedback(grade="in_scope", reasoning="about vendors"),
                ScopeFeedback(grade="in_scope", reasoning="about vendors, second pass"),
            ]),
            make_fake_llm(sql_calls),
            make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
            gen_paraphrase_llm=make_fake_llm(_paraphrase_draft()),
        ),
    )
    config = {"configurable": {"thread_id": "hitl-wrong-e2e"}, "recursion_limit": 50}

    graph.invoke(_hitl_initial_state("which vendors are in Taiwan?"), config)  # pauses at confirm_answer
    paused_for_pick = graph.invoke(Command(resume="wrong"), config)  # runs generate_paraphrases, pauses at pick_paraphrase
    assert "__interrupt__" in paused_for_pick
    picked = paused_for_pick["__interrupt__"][0].value["paraphrases"][0]

    graph.invoke(Command(resume=picked), config)        # reruns the whole pipeline
    final = graph.invoke(Command(resume="ok"), config)  # confirms the second answer

    assert final["question"] == picked
    assert final["redo_count"] == 1
    assert final["sql"] == "SELECT vendor_name FROM vendors ORDER BY vendor_id LIMIT 5"
    assert [e["node"] for e in final["llm_calls"]] == [
        "scope_gate", "generate_sql", "make_chart",
        "generate_paraphrases",
        "scope_gate", "generate_sql", "make_chart",
    ]


def test_hitl_redo_cap_forces_end_on_the_third_wrong_verdict(make_fake_llm, db_path):
    """REDO_RETRY_CAP=2: a third "wrong" verdict (redo_count already at 2)
    ends the graph instead of spending a third redo cycle."""
    sql_calls = [
        SqlDraft(sql="SELECT 1 FROM vendors LIMIT 1"),
        SqlDraft(sql="SELECT 2 FROM vendors LIMIT 1"),
        SqlDraft(sql="SELECT 3 FROM vendors LIMIT 1"),
    ]
    graph = build_graph(
        toggles=ExperimentToggles(hitl_redo=True),
        _bound=_confirm_overrides(
            db_path,
            make_fake_llm([ScopeFeedback(grade="in_scope", reasoning="r")] * 3),
            make_fake_llm(sql_calls),
            make_fake_llm(ChartConfig(chart_type="table", x="v", y="", title="t")),
            gen_paraphrase_llm=make_fake_llm(
                [_paraphrase_draft(["a1", "a2", "a3"]), _paraphrase_draft(["b1", "b2", "b3"])]
            ),
        ),
    )
    config = {"configurable": {"thread_id": "hitl-cap-e2e"}, "recursion_limit": 50}

    graph.invoke(_hitl_initial_state("q?"), config)             # pauses at confirm_answer (attempt 1)
    p1 = graph.invoke(Command(resume="wrong"), config)          # pauses at pick_paraphrase (redo 1)
    graph.invoke(Command(resume=p1["__interrupt__"][0].value["paraphrases"][0]), config)  # attempt 2
    # attempt 2's answer confirmed "wrong": redo_count is now 1 (< REDO_RETRY_CAP=2),
    # so it redoes a second time and pauses again at pick_paraphrase (redo 2).
    p2 = graph.invoke(Command(resume="wrong"), config)
    assert "__interrupt__" in p2
    # pick a second paraphrase -> third answer (SELECT 3), pauses at confirm_answer (attempt 3).
    graph.invoke(Command(resume=p2["__interrupt__"][0].value["paraphrases"][0]), config)  # attempt 3
    # confirm attempt 3 "wrong" a THIRD time: redo_count is now 2, and 2 < 2 is False,
    # so _route_after_confirm returns END -- the third, uncorrected attempt is accepted.
    final = graph.invoke(Command(resume="wrong"), config)

    assert "__interrupt__" not in final
    assert final["redo_count"] == 2
    assert final["sql"] == "SELECT 3 FROM vendors LIMIT 1"


def test_hitl_redo_toggle_returns_promptly_with_interrupt_when_never_resumed(make_fake_llm, db_path):
    """Safety property (design doc's master-spec-amendments note): a
    batch-style invocation with hitl_redo=True and no resume call does
    NOT hang -- it returns immediately with __interrupt__ present, same
    as the existing unresumed-clarify-in-a-batch-context behavior this
    project's eval harness already relies on for out-of-scope golden
    questions (e.g. g103)."""
    result = run_agent(
        "which vendors are in Taiwan?",
        thread_id="hitl-redo-safety-path",
        toggles=ExperimentToggles(hitl_redo=True),
        initial_state_overrides={
            "_llms": {
                "scope_gate": make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors")),
                "generate_sql": make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 3")),
                "make_chart": make_fake_llm(ChartConfig(chart_type="table", x="vendor_name", y="", title="Vendors")),
            },
            "_collections": {
                "schema_cards": _fake_schema_collection(),
                "column_values": _fake_value_collection(),
                "few_shot_examples": _fake_few_shot_collection(),
            },
            "_db_path": db_path,
        },
    )
    assert "__interrupt__" in result
