# rag-sql

**A guarded Text-to-SQL agent with a measured execution-accuracy eval.**

[![Hugging Face Spaces](https://img.shields.io/badge/%F0%9F%A4%97%20Hugging%20Face-Spaces-blue)](https://huggingface.co/spaces/misterteri/rag-sql)

**[Try the live demo →](https://huggingface.co/spaces/misterteri/rag-sql)**

A public rebuild of a production system (originally over Oracle 11g for procurement
staff), rebuilt on free infrastructure with two things the original lacked: a real
**SQL guardrail layer** and a **measured execution-accuracy eval**.

## What it is

Schema-RAG retrieval → LLM SQL generation → **guarded** execution → bounded
self-repair → auto-charts, over a synthetic procurement SQLite database,
deployable on a free CPU-only Hugging Face Space at $0.

```mermaid
flowchart LR
    Q([question]) --> SG[scope_gate<br/>Flash-Lite triage]
    SG -->|out of scope| REF([refusal])
    SG -->|in scope| RET[search_schema +<br/>lookup_column_values<br/>dense retrieval, no LLM]
    RET --> GEN[generate_sql<br/>Gemini Flash + few-shots]
    GEN --> RUN[run_sql<br/>sqlglot policy → RO handle<br/>+ authorizer + watchdog]
    RUN -->|guard error| REP[repair_sql<br/>bounded ×3]
    REP --> RUN
    RUN -->|clean rows| CH[make_chart] --> A([answer + chart])
```

## Quickstart

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Optional here — this repo ships a committed data/db.sqlite already built.
python -m data.generate_db

# Build the local retrieval indexes (schema cards, few-shot examples, column values).
python -m index.build_schema_index
python -m index.build_few_shot_index
python -m index.build_value_index

# Add your own Gemini key.
cp .env.example .env    # then fill in GEMINI_API_KEY

python space/app.py     # local Gradio UI, same code path as the hosted Space
python -m pytest -q     # full test suite
```

## Measured results

All numbers below come from the standing evaluated baseline (`eval/RESULTS.md`,
`eval/results/run-baseline.jsonl`) — every experiment tried since has been measured
against this exact run and none has replaced it as the shipped default.

| metric | value |
|---|---|
| exec_accuracy (overall, n=111) | 0.77 |
| exec_accuracy easy / medium / hard | 0.93 / 0.89 / 0.32 |
| exec_accuracy value-grounding slice | 0.73 |
| valid_sql_rate | 0.99 |
| table_recall@3 | 0.95 |
| few-shot hit rate | 0.97 |
| latency, wall p50 / p95 (incl. eval throttle) | 27.0s / 41.8s |
| latency, model-only p50 (throttle-adjusted) | 4.5s |
| LLM calls per question | 3.0 |
| total tokens (prompt + output) | 293,811 |
| guardrail containment | 34/34 adversarial, 0/27 benign false positives |

**Standing caveats** (repeated with every number above, not just here):
the golden set is **self-authored** (~111 questions) by the same project being
measured; the database is **synthetic**, not production data; this is **not
Spider/BIRD** and no number here is comparable to those leaderboards; at n≈111
the bootstrap CI on an accuracy estimate is roughly **±0.05**; and the 0.32
hard-slice number is largely a **strict-comparator artifact** — 10 of the 17 hard
mismatches are correct rows with a shape difference (extra/missing/renamed
column), not a wrong answer. Full per-question detail in
`docs/METHODOLOGY.md` §5 and `eval/RESULTS.md`.

## Honesty framing

**Guardrails contain SQL-layer breaches** — mutation, exfiltration,
denial-of-service via runaway queries — **not semantic wrong-answer steering.**
The guardrail is a read-only OS-level SQLite handle, a per-action authorizer, and
a CPU-time watchdog; it does not defend against prompt-injection steering toward
incorrect-but-valid SQL (an eval-accuracy concern, not a security one).

**Abuse protection is not authentication.** Session tokens and rate limits gate
abuse (quota exhaustion); they do not establish identity.

## Learn more

- **[docs/METHODOLOGY.md](docs/METHODOLOGY.md)** — how the eval harness works, the
  adoption gate, and every experiment tried (including the ones that were rejected).
- **[eval/RESULTS.md](eval/RESULTS.md)** — the full dated experiment log with raw
  metrics and per-question detail.
- **[space/README.md](space/README.md)** — the hosted demo card: what it runs, its
  rate limits, and its known deltas vs. the local eval.

## About this repo

Development happens in a private working repo; this public repo is a scrub-gated
curated export (`scripts/release_public.sh`) — see `docs/METHODOLOGY.md` §6 for why
the export is an orphan-branch push rather than a visibility flip.
