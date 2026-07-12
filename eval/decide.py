"""Paired-bootstrap adoption gate (master spec §8.3 / M3a spec §7).

Every M3b experiment is baseline-vs-candidate on the full golden set:
10,000 bootstrap resamples over per-question exec-accuracy deltas give
delta, a 95% CI, and a two-sided p. Adopt iff delta > 0, p < 0.05, the CI
excludes 0, and there is no guardrail or latency regression. (McNemar's
test is the noted equivalent for the paired-binary case -- implemented
once, here, as the bootstrap.)

Guardrail regression is NOT recomputed from eval rows: the adversarial
suite gates every PR in CI independently; the --guardrail-regression flag
lets an operator record a known regression.

Pure stdlib (random.Random) -- deterministic given SEED, no numpy/scipy.

    .venv/bin/python -m eval.decide \
        --baseline eval/results/run-baseline.jsonl \
        --candidate eval/results/run-<experiment>.jsonl
"""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass

N_RESAMPLES = 10_000
SEED = 20260708
P_THRESHOLD = 0.05
LATENCY_REGRESSION_FACTOR = 1.2


@dataclass(frozen=True)
class BootstrapResult:
    delta: float
    ci_low: float
    ci_high: float
    p_value: float


def _load_jsonl(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_paired_exec_scores(
    baseline_path: str, candidate_path: str
) -> tuple[list[int], list[int]]:
    baseline = {r["id"]: r for r in _load_jsonl(baseline_path)}
    candidate = {r["id"]: r for r in _load_jsonl(candidate_path)}
    if set(baseline) != set(candidate):
        raise ValueError(
            "runs cover different question ids: "
            f"only-baseline={sorted(set(baseline) - set(candidate))} "
            f"only-candidate={sorted(set(candidate) - set(baseline))}"
        )
    ids = sorted(baseline)
    return (
        [int(bool(baseline[i]["exec_match"])) for i in ids],
        [int(bool(candidate[i]["exec_match"])) for i in ids],
    )


def _percentile_sorted(sorted_values: list[float], pct: float) -> float:
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = rank - lo
    return sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac


def paired_bootstrap(
    baseline: list[int],
    candidate: list[int],
    *,
    n_resamples: int = N_RESAMPLES,
    seed: int = SEED,
) -> BootstrapResult:
    if len(baseline) != len(candidate) or not baseline:
        raise ValueError("baseline and candidate must be equal-length, non-empty")
    deltas = [c - b for b, c in zip(baseline, candidate)]
    n = len(deltas)
    observed = sum(deltas) / n
    rng = random.Random(seed)
    resampled = []
    for _ in range(n_resamples):
        total = 0
        for _ in range(n):
            total += deltas[rng.randrange(n)]
        resampled.append(total / n)
    resampled.sort()
    ci_low = _percentile_sorted(resampled, 2.5)
    ci_high = _percentile_sorted(resampled, 97.5)
    le_zero = sum(m <= 0 for m in resampled) / n_resamples
    ge_zero = sum(m >= 0 for m in resampled) / n_resamples
    p_value = min(1.0, 2.0 * min(le_zero, ge_zero))
    return BootstrapResult(observed, ci_low, ci_high, p_value)


def latency_regression(
    baseline_path: str,
    candidate_path: str,
    *,
    factor: float = LATENCY_REGRESSION_FACTOR,
) -> bool:
    def p50(path: str) -> float:
        values = sorted(
            r["wall_latency_s"]
            for r in _load_jsonl(path)
            if r.get("wall_latency_s") is not None
        )
        return _percentile_sorted(values, 50)

    return p50(candidate_path) > factor * p50(baseline_path)


def adopt(
    result: BootstrapResult, *, guardrail_regression: bool, latency_regression: bool
) -> bool:
    """§8.3, verbatim: delta > 0, p < 0.05, CI excludes 0 (delta > 0 makes
    that ci_low > 0), no guardrail regression, no latency regression."""
    return (
        result.delta > 0
        and result.p_value < P_THRESHOLD
        and result.ci_low > 0
        and not guardrail_regression
        and not latency_regression
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument(
        "--guardrail-regression",
        action="store_true",
        help="operator-asserted: the CI adversarial suite regressed on the candidate",
    )
    args = parser.parse_args()

    baseline, candidate = load_paired_exec_scores(args.baseline, args.candidate)
    result = paired_bootstrap(baseline, candidate)
    lat_reg = latency_regression(args.baseline, args.candidate)
    verdict = adopt(
        result, guardrail_regression=args.guardrail_regression, latency_regression=lat_reg
    )
    print(f"n={len(baseline)} paired questions")
    print(f"delta={result.delta:+.4f}  95% CI [{result.ci_low:+.4f}, {result.ci_high:+.4f}]  p={result.p_value:.4f}")
    print(f"latency regression (candidate p50 > {LATENCY_REGRESSION_FACTOR}x baseline p50): {lat_reg}")
    print(f"guardrail regression (operator flag; CI suite gates every PR): {args.guardrail_regression}")
    print(f"VERDICT: {'ADOPT' if verdict else 'REJECT'}")


if __name__ == "__main__":
    main()
