"""Synthetic-paired-data tests for the §8.3 adoption gate -- no API calls."""

import json

import pytest

from eval.decide import (
    BootstrapResult,
    adopt,
    latency_regression,
    load_paired_exec_scores,
    paired_bootstrap,
)


def test_clear_improvement_is_significant_and_adoptable():
    baseline = [1] * 60 + [0] * 40
    candidate = [1] * 60 + [1] * 15 + [0] * 25  # +15 wins, no losses
    r = paired_bootstrap(baseline, candidate)
    assert r.delta == pytest.approx(0.15)
    assert r.ci_low > 0
    assert r.p_value < 0.05
    assert adopt(r, guardrail_regression=False, latency_regression=False)


def test_identical_runs_are_rejected():
    scores = [1, 0] * 50
    r = paired_bootstrap(scores, list(scores))
    assert r.delta == 0.0
    assert r.p_value == 1.0
    assert not adopt(r, guardrail_regression=False, latency_regression=False)


def test_one_question_lift_is_not_significant():
    baseline = [1] * 50 + [0] * 50
    candidate = list(baseline)
    candidate[50] = 1  # a single flipped question
    r = paired_bootstrap(baseline, candidate)
    assert r.p_value >= 0.05
    assert not adopt(r, guardrail_regression=False, latency_regression=False)


def test_same_seed_is_deterministic():
    baseline = [1, 0, 1, 0, 1, 0, 1, 0]
    candidate = [1, 1, 1, 0, 1, 0, 1, 1]
    assert paired_bootstrap(baseline, candidate) == paired_bootstrap(baseline, candidate)


def test_mismatched_lengths_raise():
    with pytest.raises(ValueError):
        paired_bootstrap([1, 0], [1])


def test_regression_flags_veto_adoption():
    r = BootstrapResult(delta=0.2, ci_low=0.1, ci_high=0.3, p_value=0.001)
    assert adopt(r, guardrail_regression=False, latency_regression=False)
    assert not adopt(r, guardrail_regression=True, latency_regression=False)
    assert not adopt(r, guardrail_regression=False, latency_regression=True)


def _write_run(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")


def test_load_paired_exec_scores_joins_on_id(tmp_path):
    a = tmp_path / "a.jsonl"
    b = tmp_path / "b.jsonl"
    _write_run(a, [{"id": "g002", "exec_match": False, "wall_latency_s": 1.0},
                   {"id": "g001", "exec_match": True, "wall_latency_s": 1.0}])
    _write_run(b, [{"id": "g001", "exec_match": True, "wall_latency_s": 1.0},
                   {"id": "g002", "exec_match": True, "wall_latency_s": 1.0}])
    baseline, candidate = load_paired_exec_scores(str(a), str(b))
    assert baseline == [1, 0]  # sorted by id: g001, g002
    assert candidate == [1, 1]


def test_load_paired_exec_scores_rejects_mismatched_id_sets(tmp_path):
    a = tmp_path / "a.jsonl"
    b = tmp_path / "b.jsonl"
    _write_run(a, [{"id": "g001", "exec_match": True, "wall_latency_s": 1.0}])
    _write_run(b, [{"id": "g002", "exec_match": True, "wall_latency_s": 1.0}])
    with pytest.raises(ValueError):
        load_paired_exec_scores(str(a), str(b))


def test_latency_regression_uses_p50_and_factor(tmp_path):
    a = tmp_path / "a.jsonl"
    b_slow = tmp_path / "b1.jsonl"
    b_ok = tmp_path / "b2.jsonl"
    _write_run(a, [{"id": "g001", "exec_match": True, "wall_latency_s": 10.0},
                   {"id": "g002", "exec_match": True, "wall_latency_s": 10.0}])
    _write_run(b_slow, [{"id": "g001", "exec_match": True, "wall_latency_s": 13.0},
                        {"id": "g002", "exec_match": True, "wall_latency_s": 13.0}])
    _write_run(b_ok, [{"id": "g001", "exec_match": True, "wall_latency_s": 11.0},
                      {"id": "g002", "exec_match": True, "wall_latency_s": 11.0}])
    assert latency_regression(str(a), str(b_slow))       # 13 > 1.2 * 10
    assert not latency_regression(str(a), str(b_ok))     # 11 <= 1.2 * 10
