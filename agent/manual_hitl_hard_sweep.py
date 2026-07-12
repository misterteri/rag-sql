"""Manual, human-run HITL hard-question sweep (design doc
2026-07-11-hitl-hard-sweep-design.md §2.5): runs the already-shipped
human-confirmed redo loop against REAL failing hard-difficulty golden ids
-- the first time the mechanism faces the questions it was built for.
Default batch: the five bucket-A ids agreed in the design doc §1.1
(g045 the mandatory flagship). Bucket-B ids are deliberately NOT swept
(shape artifacts want conventions, not human redirection -- §1.1).

Per id: the question is the golden text VERBATIM (never retyped), the
session is the same interactive loop as agent/manual_hitl_redo_smoke.py
(recording wrappers observe it without altering it), and the objective
ground truth (exec_match vs materialized gold rows) is computed ONLY
after the live session has fully ended -- never shown to the human
mid-judgment, and omitted from the per-id console line so an earlier
id's score cannot anchor later verdicts (only the artifact and the
end-of-batch summary carry it).

Deliberately NOT wired into pytest/CI (the pure scoring/record/summary
helpers ARE unit-tested in tests/agent/test_hitl_hard_sweep.py), and
deliberately NOT an eval/run_eval.py experiment: a batch eval has no
human present to resume an interrupt. Needs a real GEMINI_API_KEY and a
real human at a real terminal. Checkpointed like run_eval: rerunning
with the same --label skips ids already in the artifact.

Run: ``.venv/bin/python -m agent.manual_hitl_hard_sweep --label first-batch [id1 id2 ...]``
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from dotenv import load_dotenv

load_dotenv()

from agent.config import REDO_RECURSION_LIMIT, ExperimentToggles
from agent.graph import build_graph
from agent.manual_hitl_shared import (
    build_initial_state,
    interactive_clarify,
    interactive_confirm,
    interactive_pick,
    run_interactive_loop,
)
from data.generate_db import generate
from eval.exec_accuracy import exec_match, gold_has_order_by
from eval.run_eval import load_jsonl, materialize_gold_rows
from index.build_few_shot_index import build_few_shot_index
from index.build_schema_index import build_schema_index
from index.build_value_index import build_value_index

DB_PATH = "data/db.sqlite"
GOLDEN_PATH = "eval/golden.jsonl"
RESULTS_DIR = "eval/results"

# Design doc §1.1: the agreed first batch -- 5 bucket-A ids covering
# distinct failure sub-types; g045 (wrong filter target + over-collapse,
# the only unambiguous substantive semantic error) is the flagship.
DEFAULT_BATCH = ["g045", "g028", "g085", "g062", "g100"]

# M3b Task 9's classification of the 17 hard baseline mismatches
# (eval/RESULTS.md, "Hard-difficulty failure-mode analysis") -- recorded
# per row so later batches can mix buckets without ambiguity.
BUCKET_A = {"g028", "g045", "g060", "g062", "g085", "g098", "g100"}
BUCKET_B = {"g018", "g030", "g042", "g043", "g044", "g046", "g047", "g061", "g086", "g099"}

ROWS_SAMPLE_LIMIT = 20


def _append_jsonl_row(path: str, row: dict) -> None:
    # Open/write/close per row (a Ctrl-C loses at most the in-flight id) --
    # same convention as eval/run_eval.py's own private helper, restated
    # locally rather than imported (not a public API there).
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def derive_outcome(verdict_trail: list[dict]) -> str:
    """Session outcome from the trail's TAIL (design doc §2.5). A trail
    not ending in a confirm entry means the final attempt ended with no
    confirm pause (the redo spec §2.5's known repair-exhausted terminal
    gap) -> "ended_without_confirm". Ending in confirm+"wrong" can only
    happen at cap exhaustion -- any under-cap "wrong" is always followed
    by a pick pause that appends to the trail. Ending in confirm+"ok" ->
    "accepted"."""
    if not verdict_trail or verdict_trail[-1]["pause"] != "confirm":
        return "ended_without_confirm"
    return "accepted" if verdict_trail[-1]["verdict"] == "ok" else "cap_exhausted"


def score_session(final_state: dict, golden_row: dict, *, db_path: str) -> bool:
    """Objective ground truth, computed ONLY after the live session has
    ended (this takes the loop's FINAL state, which does not exist until
    the loop returns -- the never-bias-the-human rule is structural, not a
    promise). Full untruncated rows are compared; truncation happens later
    and only in the committed artifact."""
    gold_rows = materialize_gold_rows(golden_row["gold_sql"], db_path)
    return exec_match(
        final_state.get("rows"),
        gold_rows,
        order_sensitive=gold_has_order_by(golden_row["gold_sql"]),
    )


def build_record(
    *, golden_row: dict, final_state: dict, verdict_trail: list[dict], exec_match_result: bool
) -> dict:
    rows = final_state.get("rows")
    qid = golden_row["id"]
    return {
        "id": qid,
        "bucket": "A" if qid in BUCKET_A else ("B" if qid in BUCKET_B else None),
        "difficulty": golden_row["difficulty"],
        "question": golden_row["question"],
        "final_question": final_state.get("question"),
        "verdict_trail": verdict_trail,
        "redo_count": final_state.get("redo_count", 0),
        "outcome": derive_outcome(verdict_trail),
        "final_sql": final_state.get("sql"),
        "final_row_count": None if rows is None else len(rows),
        # Deliberate truncation (design doc §2.5): exec_match was computed
        # from the FULL rows above; the sample keeps the committed artifact
        # reviewable without a 165-row dump per id.
        "final_rows_sample": None if rows is None else [list(r) for r in rows[:ROWS_SAMPLE_LIMIT]],
        "exec_match": exec_match_result,
    }


def summarize_batch(records: list[dict]) -> str:
    """The end-of-batch summary. Headline: of the answers the human
    ACCEPTED, how many were actually right -- the verdict-vs-truth delta
    this milestone exists to measure (design doc §6)."""
    accepted = [r for r in records if r["outcome"] == "accepted"]
    accepted_true = [r for r in accepted if r["exec_match"]]
    lines = [
        f"ids run: {len(records)}",
        f"accepted by the human: {len(accepted)}",
        f"accepted AND exec_match=True (verdict-vs-truth): {len(accepted_true)} of {len(accepted)}",
        f"cap_exhausted: {sum(1 for r in records if r['outcome'] == 'cap_exhausted')}",
        f"ended_without_confirm: {sum(1 for r in records if r['outcome'] == 'ended_without_confirm')}",
        "",
        f"{'id':<6} {'outcome':<22} {'redo':<5} exec_match",
    ]
    for r in records:
        lines.append(f"{r['id']:<6} {r['outcome']:<22} {r['redo_count']:<5} {r['exec_match']}")
    return "\n".join(lines)


def pending_ids(requested: list[str], out_path: str) -> list[str]:
    """run_eval's checkpoint convention: rerunning the same label skips ids
    already in the artifact, so an interrupted sweep never burns the
    human's completed live sessions. Also dedupes the requested list
    (first occurrence wins) so a repeated CLI id cannot run a live session
    twice and append duplicate records."""
    requested = list(dict.fromkeys(requested))
    done = {r["id"] for r in load_jsonl(out_path)} if os.path.exists(out_path) else set()
    return [i for i in requested if i not in done]


def recording_handlers(
    verdict_trail: list[dict],
    *,
    confirm=interactive_confirm,
    pick=interactive_pick,
    clarify=interactive_clarify,
):
    """Thin recorders around the interactive handlers: the human's session
    is IDENTICAL to the smoke script's -- the wrappers only observe.
    Injectable inner handlers exist for the unit tests; the live sweep
    always uses the interactive defaults."""

    def on_confirm(payload: dict) -> str:
        verdict = confirm(payload)
        verdict_trail.append({"pause": "confirm", "verdict": verdict})
        return verdict

    def on_pick(payload: dict) -> str:
        chosen = pick(payload)
        verdict_trail.append({"pause": "pick", "question": chosen})
        return chosen

    def on_clarify(payload: dict) -> str:
        restated = clarify(payload)
        verdict_trail.append({"pause": "clarify", "question": restated})
        return restated

    return on_confirm, on_pick, on_clarify


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--label", required=True,
        help="names eval/results/hitl-hard-sweep-<label>.jsonl (run_eval's --label convention)",
    )
    parser.add_argument(
        "ids", nargs="*",
        help=f"golden ids to sweep; default: the agreed first batch {' '.join(DEFAULT_BATCH)}",
    )
    args = parser.parse_args()
    ids = args.ids or list(DEFAULT_BATCH)

    if not os.environ.get("GEMINI_API_KEY"):
        print("GEMINI_API_KEY is not set — this script makes real Gemini calls.")
        sys.exit(1)

    golden_by_id = {g["id"]: g for g in load_jsonl(GOLDEN_PATH)}
    unknown = [i for i in ids if i not in golden_by_id]
    if unknown:  # refuse up front, never mid-sweep (design doc §5)
        print(f"Unknown golden id(s): {', '.join(unknown)} — nothing was run.")
        sys.exit(1)

    out_path = os.path.join(RESULTS_DIR, f"hitl-hard-sweep-{args.label}.jsonl")
    os.makedirs(RESULTS_DIR, exist_ok=True)
    todo = pending_ids(ids, out_path)
    print(f"{len(ids) - len(todo)} already done, {len(todo)} to run -> {out_path}")

    if not os.path.exists(DB_PATH):
        generate(DB_PATH)
    build_schema_index()
    build_value_index()
    build_few_shot_index()

    graph = build_graph(toggles=ExperimentToggles(hitl_redo=True))
    for qid in todo:
        golden_row = golden_by_id[qid]
        print(f"\n=== {qid} ({golden_row['difficulty']}) ===")
        print(f"Question: {golden_row['question']}")
        config = {
            "configurable": {"thread_id": f"hitl-hard-sweep-{qid}"},
            "recursion_limit": REDO_RECURSION_LIMIT,
        }
        verdict_trail: list[dict] = []
        on_confirm, on_pick, on_clarify = recording_handlers(verdict_trail)
        final_state = run_interactive_loop(
            graph,
            config,
            build_initial_state(golden_row["question"]),  # golden text VERBATIM
            on_confirm=on_confirm,
            on_pick=on_pick,
            on_clarify=on_clarify,
        )
        # Ground truth: only now, AFTER the session ended (design doc §2.5
        # step 4) -- and not printed per-id, so it cannot anchor the
        # human's verdicts on the ids still to come.
        matched = score_session(final_state, golden_row, db_path=DB_PATH)
        record = build_record(
            golden_row=golden_row,
            final_state=final_state,
            verdict_trail=verdict_trail,
            exec_match_result=matched,
        )
        _append_jsonl_row(out_path, record)
        print(f"[{qid}] outcome={record['outcome']} redo_count={record['redo_count']} (scored -> {out_path})")

    print("\n=== batch summary (includes any previously-checkpointed ids) ===")
    print(summarize_batch(load_jsonl(out_path)))


if __name__ == "__main__":
    main()
