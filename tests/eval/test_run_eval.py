"""Runner logic under an injected fake run_fn -- no graph, no network.
Gold materialization uses the real deterministic DB fixture."""

import json
import sqlite3

import pytest

from eval.run_eval import evaluate_question, run, summarize, drop_error_rows

GOLDEN_ROWS = [
    {"id": "g001", "question": "how many vendors are there?",
     "gold_sql": "SELECT COUNT(*) FROM vendors", "gold_tables": ["vendors"],
     "difficulty": "easy", "category": "vendors"},
    {"id": "g002", "question": "three lowest vendor ids",
     "gold_sql": "SELECT vendor_id FROM vendors ORDER BY vendor_id LIMIT 3",
     "gold_tables": ["vendors"], "difficulty": "easy", "category": "vendors"},
]


@pytest.fixture()
def golden_path(tmp_path):
    p = tmp_path / "golden.jsonl"
    p.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in GOLDEN_ROWS) + "\n",
        encoding="utf-8",
    )
    return str(p)


def _gold_rows(db_path, sql):
    con = sqlite3.connect(db_path)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _state(sql, rows, *, guard_error=None, repair_count=0):
    return {
        "sql": sql,
        "rows": rows,
        "guard_error": guard_error,
        "repair_count": repair_count,
        "schema_cards": [{"table": "vendors", "card_text": "Table: vendors"}],
        "llm_calls": [
            {"node": "generate_sql", "model": "gemini-2.5-flash",
             "prompt_tokens": 100, "output_tokens": 10, "total_tokens": 110,
             "latency_s": 8.0, "throttle_s": 7.5},
        ],
    }


def _make_run_fn(answers):
    # Every run_fn -- real or fake -- must accept a db_path keyword (even if
    # it ignores it, as here): evaluate_question always passes db_path=...
    # so gold materialization and agent execution can never silently point
    # at two different databases (see Interfaces note above).
    def run_fn(question, *, thread_id, max_execution_time=None, db_path=None):
        run_fn.calls.append(thread_id)
        run_fn.db_paths.append(db_path)
        answer = answers[thread_id]
        if isinstance(answer, Exception):
            raise answer
        return answer

    run_fn.calls = []
    run_fn.db_paths = []
    return run_fn


def test_run_scores_and_writes_one_row_per_question(tmp_path, golden_path, db_path):
    answers = {
        "g001": _state("SELECT COUNT(*) FROM vendors",
                       _gold_rows(db_path, "SELECT COUNT(*) FROM vendors")),
        "g002": _state("SELECT 999", [(999,)]),  # wrong rows -> mismatch
    }
    out = str(tmp_path / "run-t.jsonl")
    run_fn = _make_run_fn(answers)
    run(label="t", golden_path=golden_path, db_path=db_path,
        out_path=out, run_fn=run_fn)

    rows = [json.loads(l) for l in open(out, encoding="utf-8")]
    assert [r["id"] for r in rows] == ["g001", "g002"]
    assert rows[0]["exec_match"] is True
    assert rows[0]["valid_sql"] is True
    assert rows[1]["exec_match"] is False
    assert rows[0]["schema_tables_retrieved"] == ["vendors"]
    assert rows[0]["llm_calls"][0]["node"] == "generate_sql"
    assert rows[0]["wall_latency_s"] >= 0.0
    # db_path must reach the agent call, not just gold materialization --
    # otherwise --db would silently only reroute gold rows (MAJOR-2).
    assert run_fn.db_paths == [db_path, db_path]


def test_restart_skips_already_completed_ids(tmp_path, golden_path, db_path):
    out = str(tmp_path / "run-t.jsonl")
    done = {"id": "g001", "difficulty": "easy", "category": "vendors",
            "gold_tables": ["vendors"], "predicted_sql": "x", "exec_match": True,
            "valid_sql": True, "error": None, "guard_error": None,
            "repair_count": 0, "schema_tables_retrieved": ["vendors"],
            "llm_calls": [], "wall_latency_s": 1.0, "timestamp": "t"}
    with open(out, "w", encoding="utf-8") as f:
        f.write(json.dumps(done) + "\n")

    run_fn = _make_run_fn({"g002": _state("SELECT 999", [(999,)])})
    run(label="t", golden_path=golden_path, db_path=db_path,
        out_path=out, run_fn=run_fn)

    assert run_fn.calls == ["g002"]  # g001 skipped
    rows = [json.loads(l) for l in open(out, encoding="utf-8")]
    assert [r["id"] for r in rows] == ["g001", "g002"]


def test_exception_becomes_failure_row_and_run_continues(tmp_path, golden_path, db_path):
    answers = {
        "g001": RuntimeError("429 RESOURCE_EXHAUSTED"),
        "g002": _state("SELECT 999", [(999,)]),
    }
    out = str(tmp_path / "run-t.jsonl")
    run(label="t", golden_path=golden_path, db_path=db_path,
        out_path=out, run_fn=_make_run_fn(answers))

    rows = [json.loads(l) for l in open(out, encoding="utf-8")]
    assert len(rows) == 2
    assert rows[0]["error"] == "RuntimeError: 429 RESOURCE_EXHAUSTED"
    assert rows[0]["exec_match"] is False
    assert rows[1]["id"] == "g002"


def test_interrupt_state_becomes_failure_row(golden_path, db_path):
    state = _state(None, None)
    state["__interrupt__"] = [object()]
    row = evaluate_question(
        GOLDEN_ROWS[0], db_path=db_path,
        run_fn=_make_run_fn({"g001": state}),
    )
    assert row["error"].startswith("out_of_scope_interrupt")
    assert row["exec_match"] is False


def test_empty_result_counts_as_valid_but_mismatched(golden_path, db_path):
    row = evaluate_question(
        GOLDEN_ROWS[0], db_path=db_path,
        run_fn=_make_run_fn(
            {"g001": _state("SELECT 1 WHERE 0", [], guard_error="empty_result",
                            repair_count=3)}
        ),
    )
    assert row["valid_sql"] is True   # executed cleanly, zero rows
    assert row["exec_match"] is False  # gold is never empty


class _FakeFewShotCollection:
    def query(self, query_texts, n_results):
        return {"metadatas": [[{"input": "q", "output": "SELECT vendor_id FROM vendors"}]]}


def test_summarize_computes_the_metric_block(tmp_path, golden_path, db_path):
    answers = {
        "g001": _state("SELECT COUNT(*) FROM vendors",
                       _gold_rows(db_path, "SELECT COUNT(*) FROM vendors")),
        "g002": _state("SELECT 999", [(999,)], repair_count=1),
    }
    out = str(tmp_path / "run-t.jsonl")
    run(label="t", golden_path=golden_path, db_path=db_path,
        out_path=out, run_fn=_make_run_fn(answers))

    s = summarize(out, golden_path, few_shot_collection=_FakeFewShotCollection())
    assert s["n"] == 2
    assert s["exec_accuracy"] == 0.5
    assert s["exec_accuracy_by_difficulty"]["easy"] == 0.5
    assert s["valid_sql_rate"] == 1.0
    assert s["table_recall_at_3"] == 1.0     # gold_tables={vendors}, retrieved top-3 has vendors
    assert s["few_shot_hit_rate"] == 1.0     # fake example shares the vendors table
    assert s["llm_calls_per_question_mean"] == 1.0
    assert s["total_tokens"] == 220
    assert s["retry_rate"] == 0.5
    assert s["retry_to_success_rate"] == 1.0
    assert s["first_attempt_valid_rate"] == 0.5
    assert s["latency_wall_p50_s"] >= 0.0
    assert s["error_rows"] == 0 and s["interrupt_rows"] == 0


def test_exception_with_partial_state_merges_llm_calls(golden_path, db_path):
    """M3b spec §3.3: the recovered llm_calls reach the error row; nothing
    else does -- the row must remain unambiguously an error row."""
    err = RuntimeError("503 UNAVAILABLE")
    err.partial_state = {
        "llm_calls": [
            {"node": "scope_gate", "model": "gemini-2.5-flash-lite",
             "prompt_tokens": 210, "output_tokens": 24, "total_tokens": 234,
             "latency_s": 1.0, "throttle_s": 0.6},
        ],
        "sql": "SELECT 1",  # recoverable, but deliberately NOT merged
    }
    row = evaluate_question(
        GOLDEN_ROWS[0], db_path=db_path, run_fn=_make_run_fn({"g001": err}),
    )
    assert row["error"] == "RuntimeError: 503 UNAVAILABLE"
    assert row["exec_match"] is False
    assert row["valid_sql"] is False
    assert row["predicted_sql"] is None
    assert [e["node"] for e in row["llm_calls"]] == ["scope_gate"]
    assert row["llm_calls"][0]["total_tokens"] == 234


def test_exception_without_partial_state_keeps_empty_llm_calls(golden_path, db_path):
    row = evaluate_question(
        GOLDEN_ROWS[0], db_path=db_path,
        run_fn=_make_run_fn({"g001": RuntimeError("boom")}),
    )
    assert row["error"] == "RuntimeError: boom"
    assert row["llm_calls"] == []


def test_drop_error_rows_removes_only_transient_failures(tmp_path):
    path = str(tmp_path / "run-x.jsonl")
    rows = [
        {"id": "g001", "error": None, "llm_calls": []},
        {"id": "g002", "error": "RuntimeError: 503 UNAVAILABLE",
         "llm_calls": [{"total_tokens": 200}, {"total_tokens": None}]},
        {"id": "g003",
         "error": "out_of_scope_interrupt: scope_gate rejected a golden question",
         "llm_calls": []},
    ]
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    n_dropped, tokens_dropped = drop_error_rows(path)

    assert (n_dropped, tokens_dropped) == (1, 200)
    remaining = [json.loads(line)["id"] for line in open(path, encoding="utf-8")]
    assert remaining == ["g001", "g003"]  # interrupt row KEPT (a real decision)


def test_retry_errors_flow_reruns_only_dropped_ids(tmp_path, golden_path, db_path):
    out = str(tmp_path / "run-t.jsonl")
    # First pass: g001 fails transiently, g002 completes (as a mismatch).
    run(label="t", golden_path=golden_path, db_path=db_path, out_path=out,
        run_fn=_make_run_fn({"g001": RuntimeError("503 UNAVAILABLE"),
                             "g002": _state("SELECT 999", [(999,)])}))
    n_dropped, _tokens = drop_error_rows(out)
    assert n_dropped == 1
    # Second pass: checkpoint-resume re-runs exactly the dropped id.
    fixed = _make_run_fn({
        "g001": _state("SELECT COUNT(*) FROM vendors",
                       _gold_rows(db_path, "SELECT COUNT(*) FROM vendors")),
    })
    run(label="t", golden_path=golden_path, db_path=db_path, out_path=out, run_fn=fixed)
    assert fixed.calls == ["g001"]
    by_id = {json.loads(line)["id"]: json.loads(line) for line in open(out, encoding="utf-8")}
    assert by_id["g001"]["exec_match"] is True
    assert by_id["g002"]["exec_match"] is False


def test_experiment_toggles_each_flip_exactly_one_field():
    import dataclasses

    from agent.config import DEFAULT_TOGGLES
    from eval.run_eval import EXPERIMENT_TOGGLES

    # M3b's four single-toggle keys (unchanged assertions).
    assert EXPERIMENT_TOGGLES["full-schema"].full_schema_context is True
    assert EXPERIMENT_TOGGLES["no-repair"].repair_enabled is False
    assert EXPERIMENT_TOGGLES["raw-cards"].raw_schema_cards is True
    assert EXPERIMENT_TOGGLES["skip-empty-repair"].repair_on_empty is False

    def _diff_fields(toggles):
        return [
            f.name
            for f in dataclasses.fields(toggles)
            if getattr(toggles, f.name) != getattr(DEFAULT_TOGGLES, f.name)
        ]

    single_toggle_keys = {"full-schema", "no-repair", "raw-cards", "skip-empty-repair",
                           "output-contract", "verify-result", "dual-candidate"}
    for name in single_toggle_keys:
        diffs = _diff_fields(EXPERIMENT_TOGGLES[name])
        assert len(diffs) == 1, f"{name} must differ from baseline in exactly one field"

    # The two sanctioned two-field combinations (M3c spec §6.1 / M4 spec
    # §6.1) -- each must flip EXACTLY its documented pair, nothing else.
    assert set(_diff_fields(EXPERIMENT_TOGGLES["contract-verify"])) == {
        "output_contract", "verify_result",
    }
    assert set(_diff_fields(EXPERIMENT_TOGGLES["dual-candidate-thinking"])) == {
        "dual_candidate", "plan_thinking",
    }

    # the full key set is exactly the four M3b + three M3c + two M4 keys --
    # no accidental extra or missing experiment.
    assert set(EXPERIMENT_TOGGLES) == {
        "full-schema", "no-repair", "raw-cards", "skip-empty-repair",
        "output-contract", "verify-result", "contract-verify",
        "dual-candidate", "dual-candidate-thinking",
    }


def test_run_agent_against_db_forwards_toggles_and_db_path(monkeypatch):
    import eval.run_eval as run_eval_module
    from eval.run_eval import EXPERIMENT_TOGGLES, _run_agent_against_db

    captured = {}

    def fake_run_agent(question, **kwargs):
        captured["question"] = question
        captured.update(kwargs)
        return {"llm_calls": []}

    monkeypatch.setattr(run_eval_module, "run_agent", fake_run_agent)
    toggles = EXPERIMENT_TOGGLES["no-repair"]

    _run_agent_against_db(
        "q", thread_id="g001", max_execution_time=180.0,
        db_path="somewhere.sqlite", toggles=toggles,
    )

    assert captured["question"] == "q"
    assert captured["thread_id"] == "g001"
    assert captured["max_execution_time"] == 180.0
    assert captured["toggles"] is toggles
    assert captured["initial_state_overrides"] == {"_db_path": "somewhere.sqlite"}


def test_experiment_toggles_include_the_m3c_keys():
    from agent.config import ExperimentToggles
    from eval.run_eval import EXPERIMENT_TOGGLES

    assert EXPERIMENT_TOGGLES["output-contract"] == ExperimentToggles(output_contract=True)
    assert EXPERIMENT_TOGGLES["verify-result"] == ExperimentToggles(verify_result=True)
    assert EXPERIMENT_TOGGLES["contract-verify"] == ExperimentToggles(
        output_contract=True, verify_result=True
    )


def test_result_row_records_semantic_fields_and_accept_on_exhaustion_scores_valid(db_path):
    from eval.run_eval import evaluate_question

    golden_row = {
        "id": "t001",
        "question": "which vendors are in Taiwan?",
        "gold_sql": "SELECT vendor_name FROM vendors LIMIT 1",
        "gold_tables": ["vendors"],
        "difficulty": "easy",
        "category": "vendors",
    }

    def fake_run_fn(question, *, thread_id, max_execution_time=None, db_path=None):
        # an accept-on-exhaustion final state: clean execution, flagged result
        return {
            "sql": "SELECT vendor_id FROM vendors LIMIT 1",
            "guard_error": None,
            "repair_count": 3,
            "rows": [(1,)],
            "schema_cards": [{"table": "vendors", "card_text": "..."}],
            "llm_calls": [],
            "semantic_feedback": "semantic_mismatch: still wrong",
            "semantic_flag_count": 4,
        }

    row = evaluate_question(golden_row, db_path=db_path, run_fn=fake_run_fn)

    assert row["semantic_feedback"] == "semantic_mismatch: still wrong"
    assert row["semantic_flag_count"] == 4
    assert row["valid_sql"] is True          # guard_error None -- flag never corrupts scoring
    assert row["exec_match"] is False        # wrong rows still score as a mismatch


def test_error_row_keeps_semantic_field_defaults(db_path):
    from eval.run_eval import evaluate_question

    golden_row = {
        "id": "t002",
        "question": "q?",
        "gold_sql": "SELECT vendor_name FROM vendors LIMIT 1",
        "gold_tables": ["vendors"],
        "difficulty": "easy",
        "category": "vendors",
    }

    def raising_run_fn(question, *, thread_id, max_execution_time=None, db_path=None):
        raise RuntimeError("503 UNAVAILABLE")

    row = evaluate_question(golden_row, db_path=db_path, run_fn=raising_run_fn)

    assert row["semantic_feedback"] is None
    assert row["semantic_flag_count"] == 0
    assert row["error"] == "RuntimeError: 503 UNAVAILABLE"


def test_experiment_toggles_include_the_m4_keys():
    from agent.config import ExperimentToggles
    from eval.run_eval import EXPERIMENT_TOGGLES

    assert EXPERIMENT_TOGGLES["dual-candidate"] == ExperimentToggles(dual_candidate=True)
    assert EXPERIMENT_TOGGLES["dual-candidate-thinking"] == ExperimentToggles(
        dual_candidate=True, plan_thinking=True
    )


def test_result_row_records_dual_candidate_fields(db_path):
    from eval.run_eval import evaluate_question

    golden_row = {
        "id": "t003",
        "question": "which vendors are in Taiwan?",
        "gold_sql": "SELECT vendor_name FROM vendors LIMIT 2",
        "gold_tables": ["vendors"],
        "difficulty": "easy",
        "category": "vendors",
    }

    def fake_run_fn(question, *, thread_id, max_execution_time=None, db_path=None):
        # a B-wins final state: candidate B shipped through the primary channels
        return {
            "sql": "SELECT vendor_name FROM vendors LIMIT 2",
            "guard_error": None,
            "repair_count": 0,
            "rows": [("Acme",), ("Globex",)],
            "schema_cards": [{"table": "vendors", "card_text": "..."}],
            "llm_calls": [],
            "semantic_feedback": None,
            "semantic_flag_count": 0,
            "candidate_agreement": "disagree",
            "tiebreak_match": "plan_first",
            "selected_candidate": "plan_first",
            "sql_b": "SELECT vendor_name FROM vendors LIMIT 2",
            "plan_b": {"tables": ["vendors"]},
            "sql_tb": "SELECT vendor_name FROM vendors ORDER BY vendor_id LIMIT 2",
        }

    row = evaluate_question(golden_row, db_path=db_path, run_fn=fake_run_fn)

    assert row["candidate_agreement"] == "disagree"
    assert row["tiebreak_match"] == "plan_first"
    assert row["selected_candidate"] == "plan_first"
    assert row["sql_b"] == "SELECT vendor_name FROM vendors LIMIT 2"
    assert row["plan_b"] == {"tables": ["vendors"]}
    assert row["sql_tb"] == "SELECT vendor_name FROM vendors ORDER BY vendor_id LIMIT 2"
    assert row["valid_sql"] is True  # a B-win never corrupts scoring (guard_error None)


def test_baseline_row_keeps_dual_field_defaults(db_path):
    from eval.run_eval import evaluate_question

    golden_row = {
        "id": "t004",
        "question": "q?",
        "gold_sql": "SELECT vendor_name FROM vendors LIMIT 1",
        "gold_tables": ["vendors"],
        "difficulty": "easy",
        "category": "vendors",
    }

    def baseline_run_fn(question, *, thread_id, max_execution_time=None, db_path=None):
        # a pre-M4-shaped final state: none of the dual keys present at all
        return {
            "sql": "SELECT vendor_name FROM vendors LIMIT 1",
            "guard_error": None,
            "repair_count": 0,
            "rows": [("Acme",)],
            "schema_cards": [],
            "llm_calls": [],
        }

    row = evaluate_question(golden_row, db_path=db_path, run_fn=baseline_run_fn)

    for field in ("candidate_agreement", "tiebreak_match", "selected_candidate",
                  "sql_b", "plan_b", "sql_tb"):
        assert row[field] is None


def test_experiment_toggles_does_not_gain_a_hitl_redo_key():
    """Deliberate design property, not an oversight (design doc's
    master-spec-amendments note): a batch eval run has no human present
    to resume an interrupt, so hitl_redo is not eval-harness-invocable at
    all. This locks the exact-set assertion in
    test_experiment_toggles_each_flip_exactly_one_field (unchanged by this
    plan) against a future accidental addition."""
    from eval.run_eval import EXPERIMENT_TOGGLES

    assert "hitl-redo" not in EXPERIMENT_TOGGLES
    assert "hitl_redo" not in EXPERIMENT_TOGGLES
