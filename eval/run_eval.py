"""Checkpointed, rate-limited golden-set eval runner (M3a spec §6).

NEVER wired into CI -- needs a real GEMINI_API_KEY + quota. Run manually
from the repo root:

    .venv/bin/python -m eval.run_eval --label baseline

Safe to Ctrl-C at any time: one result row is appended (and the file
closed) per question, and a restart with the same label skips ids already
present in eval/results/run-<label>.jsonl. Rate limiting itself lives in
agent/llm.py (fixed per-call throttle + quota backoff) -- this runner only
adds checkpointing, scoring, and per-question error isolation.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os

from dotenv import load_dotenv

# Same convention as agent/manual_live_smoke.py: pick up GEMINI_API_KEY from
# a git-ignored .env if present, in addition to a real shell env var. Must
# run before agent.graph (and therefore agent.llm's genai.Client()) is ever
# invoked -- this module's real Gemini calls happen deep inside run(), not
# at import time, but loading here once keeps the behavior obvious and
# matches manual_live_smoke.py's placement.
load_dotenv()
import time

from functools import partial

from agent.config import ExperimentToggles
from agent.graph import run_agent
from eval.exec_accuracy import exec_match, gold_has_order_by, tables_in_sql
from guard.sandbox import open_ro
from index.few_shot import FEW_SHOT_TOP_K

GOLDEN_PATH = "eval/golden.jsonl"
RESULTS_DIR = "eval/results"
TABLE_RECALL_K = 3

# M3a spec §6.2: the client throttle now costs up to 6 x 7.5s = 45s of
# deliberate sleep alone on the worst-case call count, so the eval passes
# its own generous wall-clock budget rather than relying on
# agent.config.MAX_EXECUTION_TIME (bumped 45s->90s in Task 2, but still not
# generous enough for a slow multi-repair question plus real model time).
EVAL_MAX_EXECUTION_TIME = 180.0

# M3b spec §5.6 + M3c spec §6.1 + M4 spec §6.1: one CLI name per gated
# experiment. The M3b/M3c/M4 single-lever keys flip exactly ONE field; the
# `contract-verify` and `dual-candidate-thinking` keys are the two
# sanctioned combinations (each combination run only on explicit human
# decision after both single-lever verdicts exist).
# Result-file convention: eval/results/run-<key>.jsonl (same value to --label).
EXPERIMENT_TOGGLES: dict[str, ExperimentToggles] = {
    "full-schema": ExperimentToggles(full_schema_context=True),
    "no-repair": ExperimentToggles(repair_enabled=False),
    "raw-cards": ExperimentToggles(raw_schema_cards=True),
    "skip-empty-repair": ExperimentToggles(repair_on_empty=False),
    "output-contract": ExperimentToggles(output_contract=True),
    "verify-result": ExperimentToggles(verify_result=True),
    "contract-verify": ExperimentToggles(output_contract=True, verify_result=True),
    "dual-candidate": ExperimentToggles(dual_candidate=True),
    "dual-candidate-thinking": ExperimentToggles(dual_candidate=True, plan_thinking=True),
}


def load_jsonl(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _append_jsonl_row(path: str, row: dict) -> None:
    # Open/write/close per row: a Ctrl-C loses at most the in-flight question.
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def materialize_gold_rows(gold_sql: str, db_path: str) -> list[tuple]:
    """Gold SQL is trusted, committed, human-reviewed content: executed on
    the read-only handle (authorizer active) but NOT through guard_sql,
    whose LIMIT-500 injection would truncate legitimate gold results.
    tests/eval/test_golden_set.py separately asserts every gold_sql passes
    the guard and returns 1-500 rows. Predicted SQL always runs through the
    full guarded agent path instead."""
    con = open_ro(db_path)
    try:
        return con.execute(gold_sql).fetchall()
    finally:
        con.close()


def drop_error_rows(path: str) -> tuple[int, int]:
    """Remove non-interrupt error rows from a results file so the
    checkpoint-resume loop re-runs those ids -- the M3a baseline's manual
    backfill practice, formalized (M3b spec §3.3).

    out_of_scope_interrupt rows are KEPT: they are real scope_gate
    decisions, not transient failures. Returns (rows_dropped,
    partial_tokens_dropped); the token sum exists only thanks to the
    partial-state capture fix and must be recorded in the run's RESULTS.md
    notes, because the final artifact no longer contains it (accepted
    limitation, M3b spec §3.4 -- total_tokens is a lower bound).
    """
    rows = load_jsonl(path)
    kept, dropped = [], []
    for r in rows:
        error = r.get("error")
        if error is None or str(error).startswith("out_of_scope_interrupt"):
            kept.append(r)
        else:
            dropped.append(r)
    with open(path, "w", encoding="utf-8") as f:
        for r in kept:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tokens = sum(
        e.get("total_tokens") or 0 for r in dropped for e in r.get("llm_calls", [])
    )
    return len(dropped), tokens


def _run_agent_against_db(
    question: str, *, thread_id: str, max_execution_time: float | None = None,
    db_path: str = "data/db.sqlite", toggles: ExperimentToggles | None = None,
) -> dict:
    """The default run_fn: threads db_path into run_agent's
    initial_state_overrides so the SAME database gold rows were
    materialized from is what run_sql actually executes predicted SQL
    against. Without this, --db would silently reroute only gold
    materialization, leaving the agent on its hardcoded default -- every
    question would then score as a mismatch by comparing rows from two
    different databases whenever --db differs from the default.
    ``toggles`` (M3b spec §5.6) selects a gated-experiment variant; None =
    the shipped baseline graph."""
    return run_agent(
        question,
        thread_id=thread_id,
        max_execution_time=max_execution_time,
        initial_state_overrides={"_db_path": db_path},
        toggles=toggles,
    )


def evaluate_question(golden_row: dict, *, db_path: str, run_fn=_run_agent_against_db) -> dict:
    gold_rows = materialize_gold_rows(golden_row["gold_sql"], db_path)
    order_sensitive = gold_has_order_by(golden_row["gold_sql"])
    row = {
        "id": golden_row["id"],
        "difficulty": golden_row["difficulty"],
        "category": golden_row["category"],
        "gold_tables": golden_row["gold_tables"],
        "predicted_sql": None,
        "exec_match": False,
        "valid_sql": False,
        "error": None,
        "guard_error": None,
        "repair_count": 0,
        "schema_tables_retrieved": [],
        "semantic_feedback": None,
        "semantic_flag_count": 0,
        "candidate_agreement": None,
        "tiebreak_match": None,
        "selected_candidate": None,
        "sql_b": None,
        "plan_b": None,
        "sql_tb": None,
        "llm_calls": [],
        "wall_latency_s": None,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    started = time.monotonic()
    try:
        state = run_fn(
            golden_row["question"],
            thread_id=golden_row["id"],
            max_execution_time=EVAL_MAX_EXECUTION_TIME,
            db_path=db_path,
        )
    except Exception as e:  # quota exhaustion, AgentTimeoutError, StructuredOutputError...
        row["error"] = f"{type(e).__name__}: {e}"
        row["wall_latency_s"] = time.monotonic() - started
        # M3b spec §3.3: recover billed telemetry from the last checkpointed
        # partial state run_agent attached to the exception (spec §3.2).
        # ONLY llm_calls is merged -- predicted_sql/guard_error/repair_count
        # stay at error-row defaults so the row remains unambiguously an
        # error row (exec_match/valid_sql stay False).
        partial = getattr(e, "partial_state", None) or {}
        row["llm_calls"] = partial.get("llm_calls", [])
        return row
    row["wall_latency_s"] = time.monotonic() - started
    row["llm_calls"] = state.get("llm_calls", [])
    if "__interrupt__" in state:
        # scope_gate false-negatived an in-scope golden question; never
        # block waiting for a human mid-run.
        row["error"] = "out_of_scope_interrupt: scope_gate rejected a golden question"
        return row
    row["predicted_sql"] = state.get("sql")
    row["guard_error"] = state.get("guard_error")
    row["repair_count"] = state.get("repair_count", 0)
    row["schema_tables_retrieved"] = [c["table"] for c in state.get("schema_cards", [])]
    row["semantic_feedback"] = state.get("semantic_feedback")
    row["semantic_flag_count"] = state.get("semantic_flag_count", 0)
    row["candidate_agreement"] = state.get("candidate_agreement")
    row["tiebreak_match"] = state.get("tiebreak_match")
    row["selected_candidate"] = state.get("selected_candidate")
    row["sql_b"] = state.get("sql_b")
    row["plan_b"] = state.get("plan_b")
    row["sql_tb"] = state.get("sql_tb")
    rows = state.get("rows")
    # "empty_result" is run_sql's synthesized marker for clean-but-zero-rows
    # execution -- valid SQL that is simply wrong here (gold is never empty).
    row["valid_sql"] = rows is not None and row["guard_error"] in (None, "empty_result")
    if rows is not None:
        row["exec_match"] = exec_match(rows, gold_rows, order_sensitive=order_sensitive)
    return row


def run(
    *,
    label: str,
    golden_path: str = GOLDEN_PATH,
    db_path: str = "data/db.sqlite",
    out_path: str | None = None,
    run_fn=_run_agent_against_db,
) -> str:
    out_path = out_path or os.path.join(RESULTS_DIR, f"run-{label}.jsonl")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    golden = load_jsonl(golden_path)
    done_ids = {r["id"] for r in load_jsonl(out_path)} if os.path.exists(out_path) else set()
    todo = [g for g in golden if g["id"] not in done_ids]
    print(f"{len(done_ids)} already done, {len(todo)} to run -> {out_path}")
    for i, golden_row in enumerate(todo, 1):
        result_row = evaluate_question(golden_row, db_path=db_path, run_fn=run_fn)
        _append_jsonl_row(out_path, result_row)
        status = "OK  " if result_row["exec_match"] else ("ERR " if result_row["error"] else "MISS")
        print(f"[{i}/{len(todo)}] {result_row['id']} {status} {result_row['wall_latency_s']:.1f}s")
    return out_path


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = rank - lo
    return sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac


def _rate(rows: list[dict], key: str = "exec_match") -> float:
    return sum(bool(r[key]) for r in rows) / len(rows) if rows else 0.0


def _few_shot_hit_rate(results: list[dict], golden_by_id: dict, *, collection=None) -> float:
    """Deterministic re-retrieval: same collection, same query text, same
    FEW_SHOT_TOP_K as generate_sql saw during the run (retrieval is
    non-LLM and the index is unchanged within a run). A hit = at least one
    retrieved example whose SQL shares >=1 table with gold_tables."""
    if not results:
        return 0.0
    if collection is None:
        from index.chroma_client import get_chroma_client, get_embedding_function

        collection = get_chroma_client().get_collection(
            "few_shot_examples", embedding_function=get_embedding_function()
        )
    hits = 0
    for r in results:
        g = golden_by_id[r["id"]]
        res = collection.query(query_texts=[g["question"]], n_results=FEW_SHOT_TOP_K)
        hits += any(
            tables_in_sql(m["output"]) & set(g["gold_tables"])
            for m in res["metadatas"][0]
        )
    return hits / len(results)


def summarize(
    results_path: str, golden_path: str = GOLDEN_PATH, *, few_shot_collection=None
) -> dict:
    results = load_jsonl(results_path)
    golden_by_id = {g["id"]: g for g in load_jsonl(golden_path)}
    n = len(results)
    difficulties = ("easy", "medium", "hard")
    categories = sorted({r["category"] for r in results})
    latencies = sorted(r["wall_latency_s"] for r in results if r["wall_latency_s"] is not None)
    model_latencies = sorted(
        r["wall_latency_s"] - sum(e.get("throttle_s") or 0.0 for e in r["llm_calls"])
        for r in results
        if r["wall_latency_s"] is not None
    )
    recalls = [
        len(set(r["gold_tables"]) & set(r["schema_tables_retrieved"][:TABLE_RECALL_K]))
        / len(r["gold_tables"])
        for r in results
    ]
    retried = [r for r in results if r["repair_count"] > 0]
    return {
        "results_path": results_path,
        "n": n,
        "exec_accuracy": _rate(results),
        "exec_accuracy_by_difficulty": {
            d: _rate([r for r in results if r["difficulty"] == d]) for d in difficulties
        },
        "exec_accuracy_by_category": {
            c: _rate([r for r in results if r["category"] == c]) for c in categories
        },
        "valid_sql_rate": _rate(results, "valid_sql"),
        "table_recall_at_3": sum(recalls) / n if n else 0.0,
        "few_shot_hit_rate": _few_shot_hit_rate(
            results, golden_by_id, collection=few_shot_collection
        ),
        "latency_wall_p50_s": _percentile(latencies, 50),
        "latency_wall_p95_s": _percentile(latencies, 95),
        "latency_model_p50_s": _percentile(model_latencies, 50),
        "llm_calls_per_question_mean": (
            sum(len(r["llm_calls"]) for r in results) / n if n else 0.0
        ),
        "total_prompt_tokens": sum(
            e.get("prompt_tokens") or 0 for r in results for e in r["llm_calls"]
        ),
        "total_output_tokens": sum(
            e.get("output_tokens") or 0 for r in results for e in r["llm_calls"]
        ),
        "total_tokens": sum(
            e.get("total_tokens") or 0 for r in results for e in r["llm_calls"]
        ),
        "retry_rate": len(retried) / n if n else 0.0,
        "retry_to_success_rate": _rate(retried, "valid_sql"),
        "first_attempt_valid_rate": (
            sum(1 for r in results if r["repair_count"] == 0 and r["valid_sql"]) / n
            if n
            else 0.0
        ),
        "error_rows": sum(
            1
            for r in results
            if r["error"] is not None
            and not str(r["error"]).startswith("out_of_scope_interrupt")
        ),
        "interrupt_rows": sum(
            1 for r in results if str(r["error"] or "").startswith("out_of_scope_interrupt")
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", required=True)
    parser.add_argument("--golden", default=GOLDEN_PATH)
    parser.add_argument("--db", default="data/db.sqlite")
    parser.add_argument("--summarize-only", action="store_true")
    parser.add_argument(
        "--retry-errors",
        action="store_true",
        help="drop non-interrupt error rows first so the resume loop re-runs them",
    )
    parser.add_argument(
        "--experiment",
        choices=sorted(EXPERIMENT_TOGGLES),
        default=None,
        help="run a gated-experiment candidate variant (M3b spec §5); "
        "omit for the baseline graph",
    )
    args = parser.parse_args()

    out_path = os.path.join(RESULTS_DIR, f"run-{args.label}.jsonl")
    if not args.summarize_only:
        if args.retry_errors and os.path.exists(out_path):
            n_dropped, tokens_dropped = drop_error_rows(out_path)
            print(
                f"retry-errors: dropped {n_dropped} error row(s), discarding "
                f"{tokens_dropped} recovered partial tokens -- record this in "
                f"the run's RESULTS.md notes"
            )
        run_fn = _run_agent_against_db
        if args.experiment:
            run_fn = partial(
                _run_agent_against_db, toggles=EXPERIMENT_TOGGLES[args.experiment]
            )
        run(
            label=args.label,
            golden_path=args.golden,
            db_path=args.db,
            out_path=out_path,
            run_fn=run_fn,
        )
    summary = summarize(out_path, args.golden)
    summary_path = os.path.join(RESULTS_DIR, f"run-{args.label}-summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"summary -> {summary_path}")


if __name__ == "__main__":
    main()
