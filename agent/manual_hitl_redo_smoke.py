"""Manual, human-run interactive trial of the human-confirmed redo loop
(design doc 2026-07-09-hitl-redo-loop-design.md §4). Sibling to
agent/manual_live_smoke.py, not a modification of it (separate concern:
that script proves the baseline pipeline works end-to-end; this one
proves a REAL HUMAN can navigate the confirm/redo interaction this
design exists to validate -- something no automated test or subagent
can stand in for, by the design's own explicit rejection of a
simulated-user alternative, design doc §7).

Deliberately NOT wired into pytest/CI, same convention as
agent/manual_live_smoke.py and eval/manual_adversarial_probe.py. Needs a
real GEMINI_API_KEY (via a real shell env var, or a git-ignored .env
loaded by python-dotenv) and makes real Gemini calls -- at least 3 per
question, more per redo cycle, plus one gloss call per confirm pause.

The interactive loop, prompts, and formatting live in
agent/manual_hitl_shared.py (2026-07-11-hitl-hard-sweep-design.md §2.2's
behavior-preserving extraction) so this script and the hard-sweep script
cannot drift apart.

Run: ``.venv/bin/python -m agent.manual_hitl_redo_smoke "your question"``
"""

from __future__ import annotations

import os
import sys

from dotenv import load_dotenv

load_dotenv()

from agent.config import REDO_RECURSION_LIMIT, ExperimentToggles
from agent.graph import build_graph
from agent.manual_hitl_shared import build_initial_state, print_answer, run_interactive_loop
from data.generate_db import generate
from index.build_few_shot_index import build_few_shot_index
from index.build_schema_index import build_schema_index
from index.build_value_index import build_value_index

DB_PATH = "data/db.sqlite"


def main() -> None:
    if not os.environ.get("GEMINI_API_KEY"):
        print("GEMINI_API_KEY is not set — this script makes real Gemini calls.")
        sys.exit(1)

    if not os.path.exists(DB_PATH):
        generate(DB_PATH)
    build_schema_index()
    build_value_index()
    build_few_shot_index()

    question = sys.argv[1] if len(sys.argv) > 1 else "which vendors are in Taiwan?"
    print(f"Question: {question}")

    graph = build_graph(toggles=ExperimentToggles(hitl_redo=True))
    config = {
        "configurable": {"thread_id": "manual-hitl-redo-smoke"},
        "recursion_limit": REDO_RECURSION_LIMIT,
    }

    state = run_interactive_loop(graph, config, build_initial_state(question))

    print("\nFinal answer:")
    # No re-gloss: the final answer was already glossed at its own confirm
    # pause; a second gloss would be a redundant real API call.
    print_answer(state, include_gloss=False)


if __name__ == "__main__":
    main()
