"""Golden-vs-few-shot paraphrase-leakage gate (master spec §8.1 / reviewer
decision #4): fail if any pair's cosine >= 0.90. Unit tests use a stub
embedder; the integration test runs the real bge-small model against the
real committed files -- THAT test is the per-PR CI gate."""

import pytest

from eval.leakage_check import LEAKAGE_COSINE_THRESHOLD, find_leaks, load_golden_questions


def _stub_embed(mapping):
    def embed(texts):
        return [mapping[t] for t in texts]

    return embed


def test_identical_direction_vectors_are_flagged():
    embed = _stub_embed({"who supplies X?": [3.0, 4.0], "who supplies X!": [6.0, 8.0]})
    leaks = find_leaks(["who supplies X?"], ["who supplies X!"], embed)
    assert len(leaks) == 1
    assert leaks[0]["cosine"] == pytest.approx(1.0)
    assert leaks[0]["golden_question"] == "who supplies X?"


def test_dissimilar_vectors_are_not_flagged():
    embed = _stub_embed({"golden": [3.0, 4.0], "few-shot": [0.0, 1.0]})  # cos = 0.8
    assert find_leaks(["golden"], ["few-shot"], embed) == []


def test_threshold_is_inclusive():
    # cos([3,4],[0,1]) = 4/5 = 0.8 exactly (all values dyadic-exact here).
    embed = _stub_embed({"golden": [3.0, 4.0], "few-shot": [0.0, 1.0]})
    assert len(find_leaks(["golden"], ["few-shot"], embed, threshold=0.8)) == 1


def test_default_threshold_is_090():
    assert LEAKAGE_COSINE_THRESHOLD == 0.90


def test_no_leakage_between_committed_golden_and_few_shot_sets():
    """THE CI gate: real embedding model, real committed files."""
    from index.chroma_client import get_embedding_function
    from index.few_shot import load_few_shot

    embed = get_embedding_function()
    few_shot_inputs = [ex["input"] for ex in load_few_shot()]
    leaks = find_leaks(load_golden_questions(), few_shot_inputs, embed)
    assert leaks == [], f"golden<->few-shot paraphrase leakage: {leaks}"
