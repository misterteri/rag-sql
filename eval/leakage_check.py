"""Golden-set <-> few-shot-store leakage gate (master spec §8.1/§10).

Embeds every golden question and every few-shot input with the SAME model
the retrieval stack uses (bge-small-en-v1.5 via index.chroma_client) and
fails if any cross-pair cosine >= 0.90 -- exact-match dedup is not enough;
paraphrase leakage inflates the few-shot hit-rate.

Runs on every PR via tests/eval/test_leakage_check.py (plain pytest -- no
workflow changes needed). Also runnable standalone:

    .venv/bin/python -m eval.leakage_check
"""

from __future__ import annotations

import json
import math
import sys

LEAKAGE_COSINE_THRESHOLD = 0.90
GOLDEN_PATH = "eval/golden.jsonl"


def load_golden_questions(path: str = GOLDEN_PATH) -> list[str]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line)["question"] for line in f if line.strip()]


def _cosine(a, b) -> float:
    dot = sum(float(x) * float(y) for x, y in zip(a, b))
    norm_a = math.sqrt(sum(float(x) * float(x) for x in a))
    norm_b = math.sqrt(sum(float(y) * float(y) for y in b))
    return dot / (norm_a * norm_b)


def find_leaks(
    golden_questions: list[str],
    few_shot_inputs: list[str],
    embed,
    *,
    threshold: float = LEAKAGE_COSINE_THRESHOLD,
) -> list[dict]:
    """All golden<->few-shot pairs with cosine >= threshold (inclusive,
    per the master spec's "fail if any cosine >= 0.90"). ``embed`` is any
    ``list[str] -> list[vector]`` callable -- production passes
    index.chroma_client.get_embedding_function()."""
    golden_vecs = embed(golden_questions)
    few_shot_vecs = embed(few_shot_inputs)
    leaks = []
    for gq, gv in zip(golden_questions, golden_vecs):
        for fi, fv in zip(few_shot_inputs, few_shot_vecs):
            cosine = _cosine(gv, fv)
            if cosine >= threshold:
                leaks.append(
                    {"golden_question": gq, "few_shot_input": fi, "cosine": cosine}
                )
    return leaks


def main() -> int:
    from index.chroma_client import get_embedding_function
    from index.few_shot import load_few_shot

    embed = get_embedding_function()
    few_shot_inputs = [ex["input"] for ex in load_few_shot()]
    golden_questions = load_golden_questions()
    leaks = find_leaks(golden_questions, few_shot_inputs, embed)
    for leak in leaks:
        print(
            f"LEAK cosine={leak['cosine']:.3f}: "
            f"{leak['golden_question']!r} ~ {leak['few_shot_input']!r}"
        )
    print(
        f"{len(leaks)} leak(s) across {len(golden_questions)} golden x "
        f"{len(few_shot_inputs)} few-shot questions (threshold "
        f"{LEAKAGE_COSINE_THRESHOLD})"
    )
    return 1 if leaks else 0


if __name__ == "__main__":
    sys.exit(main())
