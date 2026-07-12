"""Unit tests for the sweep's post-hoc scoring/record/summary/checkpoint
logic (design doc 2026-07-11-hitl-hard-sweep-design.md §2.5/§4) -- pure
functions driven with fake final states and the session-scoped db_path
fixture. The interactive session itself is Task 3's loop (tested there);
the LIVE sweep is Task 6, manual and gated, never run here.
"""

import json

from agent.manual_hitl_hard_sweep import (
    BUCKET_A,
    BUCKET_B,
    DEFAULT_BATCH,
    ROWS_SAMPLE_LIMIT,
    build_record,
    derive_outcome,
    pending_ids,
    recording_handlers,
    score_session,
    summarize_batch,
)
from eval.run_eval import materialize_gold_rows


def test_default_batch_is_the_agreed_five_bucket_a_ids_in_order():
    assert DEFAULT_BATCH == ["g045", "g028", "g085", "g062", "g100"]
    assert set(DEFAULT_BATCH) <= BUCKET_A


def test_bucket_sets_match_m3b_task9_exactly():
    assert BUCKET_A == {"g028", "g045", "g060", "g062", "g085", "g098", "g100"}
    assert BUCKET_B == {
        "g018", "g030", "g042", "g043", "g044", "g046", "g047", "g061", "g086", "g099",
    }


def test_derive_outcome_accepted_first_try():
    assert derive_outcome([{"pause": "confirm", "verdict": "ok"}]) == "accepted"


def test_derive_outcome_accepted_after_redo():
    trail = [
        {"pause": "confirm", "verdict": "wrong"},
        {"pause": "pick", "question": "reading two"},
        {"pause": "confirm", "verdict": "ok"},
    ]
    assert derive_outcome(trail) == "accepted"


def test_derive_outcome_cap_exhausted():
    # A trail can only END on confirm+wrong when the cap is spent: any
    # under-cap "wrong" is always followed by a pick pause appending to
    # the trail (REDO_RETRY_CAP=2 -> third wrong ends the graph).
    trail = [
        {"pause": "confirm", "verdict": "wrong"},
        {"pause": "pick", "question": "a"},
        {"pause": "confirm", "verdict": "wrong"},
        {"pause": "pick", "question": "b"},
        {"pause": "confirm", "verdict": "wrong"},
    ]
    assert derive_outcome(trail) == "cap_exhausted"


def test_derive_outcome_ended_without_confirm_after_a_pick():
    # The redo spec §2.5 known gap: a repair-exhausted redo attempt ends
    # the graph with no confirm pause -- the trail's tail is the pick.
    trail = [{"pause": "confirm", "verdict": "wrong"}, {"pause": "pick", "question": "a"}]
    assert derive_outcome(trail) == "ended_without_confirm"


def test_derive_outcome_empty_trail_is_ended_without_confirm():
    assert derive_outcome([]) == "ended_without_confirm"


def test_score_session_matches_mismatches_and_handles_missing_rows(db_path):
    golden_row = {"gold_sql": "SELECT COUNT(*) FROM vendors"}
    gold_rows = materialize_gold_rows(golden_row["gold_sql"], db_path)

    assert score_session({"rows": gold_rows}, golden_row, db_path=db_path) is True
    assert score_session({"rows": [(-1,)]}, golden_row, db_path=db_path) is False
    assert score_session({"rows": None}, golden_row, db_path=db_path) is False
    assert score_session({}, golden_row, db_path=db_path) is False


def test_score_session_respects_gold_order_by(db_path):
    golden_row = {"gold_sql": "SELECT vendor_id FROM vendors ORDER BY vendor_id DESC LIMIT 3"}
    gold_rows = materialize_gold_rows(golden_row["gold_sql"], db_path)
    assert len(gold_rows) == 3

    assert score_session({"rows": gold_rows}, golden_row, db_path=db_path) is True
    # same multiset, wrong order -> False, because the gold's top-level
    # ORDER BY makes the comparison order-sensitive
    assert score_session({"rows": list(reversed(gold_rows))}, golden_row, db_path=db_path) is False


def test_build_record_shape_truncation_and_bucket_lookup():
    rows = [(i, f"v{i}") for i in range(25)]
    golden_row = {"id": "g045", "difficulty": "hard", "question": "orig?"}
    final_state = {"question": "picked reading", "rows": rows, "sql": "SELECT 1", "redo_count": 1}

    rec = build_record(
        golden_row=golden_row,
        final_state=final_state,
        verdict_trail=[{"pause": "confirm", "verdict": "ok"}],
        exec_match_result=False,
    )

    assert set(rec) == {
        "id", "bucket", "difficulty", "question", "final_question", "verdict_trail",
        "redo_count", "outcome", "final_sql", "final_row_count", "final_rows_sample",
        "exec_match",
    }
    assert rec["bucket"] == "A"
    assert rec["question"] == "orig?"
    assert rec["final_question"] == "picked reading"
    assert rec["outcome"] == "accepted"
    assert rec["final_row_count"] == 25  # TRUE count, not the sample's
    assert len(rec["final_rows_sample"]) == ROWS_SAMPLE_LIMIT
    # exec_match comes from full-rows scoring BEFORE truncation -- the
    # sample never feeds the metric
    assert rec["exec_match"] is False
    json.dumps(rec)  # appended verbatim to the JSONL artifact


def test_build_record_bucket_b_and_unknown_ids():
    base = dict(final_state={"rows": None, "sql": None}, verdict_trail=[], exec_match_result=False)
    rec_b = build_record(golden_row={"id": "g018", "difficulty": "hard", "question": "q"}, **base)
    assert rec_b["bucket"] == "B"
    rec_none = build_record(golden_row={"id": "g001", "difficulty": "easy", "question": "q"}, **base)
    assert rec_none["bucket"] is None
    assert rec_none["final_row_count"] is None
    assert rec_none["final_rows_sample"] is None
    assert rec_none["outcome"] == "ended_without_confirm"


def test_recording_handlers_record_without_altering_the_resume_values():
    trail = []
    on_confirm, on_pick, on_clarify = recording_handlers(
        trail,
        confirm=lambda p: "wrong",
        pick=lambda p: p["paraphrases"][1],
        clarify=lambda p: "restated",
    )

    assert on_confirm({"question": "q", "sql": "SELECT 1", "rows": []}) == "wrong"
    assert on_pick({"paraphrases": ["a", "b", "c"], "original_question": "q"}) == "b"
    assert on_clarify({"reason": "r", "original_question": "q"}) == "restated"
    assert trail == [
        {"pause": "confirm", "verdict": "wrong"},
        {"pause": "pick", "question": "b"},
        {"pause": "clarify", "question": "restated"},
    ]


def test_summarize_batch_headline_is_the_verdict_vs_truth_delta():
    records = [
        {"id": "g045", "outcome": "accepted", "redo_count": 1, "exec_match": True},
        {"id": "g028", "outcome": "accepted", "redo_count": 0, "exec_match": False},
        {"id": "g085", "outcome": "cap_exhausted", "redo_count": 2, "exec_match": False},
        {"id": "g062", "outcome": "ended_without_confirm", "redo_count": 1, "exec_match": False},
    ]
    out = summarize_batch(records)
    assert "accepted AND exec_match=True (verdict-vs-truth): 1 of 2" in out
    assert "cap_exhausted: 1" in out
    assert "ended_without_confirm: 1" in out
    assert "g085" in out and "g062" in out


def test_pending_ids_skips_done_ids_and_dedupes_the_request(tmp_path):
    out = tmp_path / "hitl-hard-sweep-x.jsonl"
    out.write_text('{"id": "g045"}\n', encoding="utf-8")
    assert pending_ids(["g045", "g028"], str(out)) == ["g028"]
    missing = str(tmp_path / "hitl-hard-sweep-missing.jsonl")
    assert pending_ids(["g045", "g028"], missing) == ["g045", "g028"]
    # a repeated CLI id must not run a live session twice
    assert pending_ids(["g045", "g045", "g028"], missing) == ["g045", "g028"]
