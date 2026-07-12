---
title: rag-sql — guarded Text-to-SQL
emoji: 🛡️
colorFrom: blue
colorTo: green
sdk: gradio
sdk_version: 5.50.0
python_version: "3.11"
app_file: app.py
license: mit
---

# rag-sql — hosted demo

Text-to-SQL agent over a **synthetic procurement database**: schema-card retrieval →
Gemini SQL generation → **defense-in-depth SQL guardrail** (OS-level read-only handle +
per-action SQLite authorizer + CPU watchdog) → bounded self-repair → auto-chart.

**Honest notes about this hosted demo:**

- It runs the exact **baseline evaluated configuration** (single-shot pipeline, every
  experiment toggle off) — but live traffic is not the golden set; the accuracy numbers
  cited in the app are the eval's, on a self-authored 111-question set over this
  synthetic DB (**not Spider/BIRD**; ±~0.05 CI at n=111).
- The chart is best-effort: the chart-proposal step sees result rows without headers, so
  when its proposed axes don't match the real columns the app falls back to positional
  mapping (2-column results) or a plain table. The table is always the answer.
- Rate limits apply (per-visitor, global burst, and a daily budget) — clone the
  [GitHub repo](https://github.com/misterteri/rag-sql) to run without limits.
- Cold starts rebuild a small embedding index (~110 documents) and load
  `bge-small-en-v1.5` — first response after a sleep takes extra seconds.
- Out-of-scope questions are refused by a scope gate; SQL-layer abuse is contained by
  the guard layer (34/34 adversarial containment, 0/27 benign false positives, CI-gated).

**The engineering:** eval-gated development against a golden set — methodology,
experiment log (including every rejected experiment), and all numbers in the
[GitHub repo](https://github.com/misterteri/rag-sql).
