"""Manual, human-run smoke test — the one place a real Gemini call
happens in this milestone.

Every node's automated test suite fakes the LLM client (see
tests/agent/conftest.py); this script is deliberately NOT wired into
pytest/CI, same convention as eval/manual_adversarial_probe.py. It needs a
real GEMINI_API_KEY (picked up by google-genai's default client
construction) and hits Gemini three to four times for one question.

The key can come from a real shell environment variable, or from a
``.env`` file at the repo root (never committed -- see ``.gitignore`` and
``.env.example``) loaded automatically below via ``python-dotenv``.

Run: ``.venv/bin/python -m agent.manual_live_smoke "which vendors are in Taiwan?"``
"""

from __future__ import annotations

import os
import sys

from dotenv import load_dotenv

load_dotenv()

from agent.graph import run_agent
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

    # Idempotent (each build script upserts) -- always (re)build every index
    # rather than gating on DB_PATH's existence. A DB left over from an
    # earlier session/manual test can exist while one or more Chroma
    # collections don't (or are stale), which previously surfaced as a
    # hard failure deep in the graph rather than getting fixed up here.
    build_schema_index()
    build_value_index()
    build_few_shot_index()

    question = sys.argv[1] if len(sys.argv) > 1 else "which vendors are in Taiwan?"
    print(f"Question: {question}\n")

    result = run_agent(question, thread_id="manual-smoke")

    if "__interrupt__" in result:
        print("Agent paused for clarification:", result["__interrupt__"])
        return

    print("SQL:", result["sql"])
    print("guard_error:", result["guard_error"])
    print("rows:", result["rows"])
    print("chart_config:", result["chart_config"])


if __name__ == "__main__":
    main()
