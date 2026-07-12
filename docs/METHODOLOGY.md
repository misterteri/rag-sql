# Methodology — text2sql-guarded evaluation and release

This document describes how we measure the text2sql-guarded pipeline, what the numbers mean, and why we chose these approaches.

## 1. Why an eval harness first

Before any stage of the pipeline shipped, we built a deterministic eval harness around a self-authored golden set of questions.

**The golden set:** 111 questions—100 base coverage questions spanning 8 tables and common SQL shapes (filters, aggregations, window functions, joins, grouping), plus a 10-question value-grounding slice testing entity name resolution in context. Every question includes gold SQL and a difficulty label (easy/medium/hard).

**The database:** Synthetic and deterministic. We use `data/generate_db.py` to generate the same 8-table schema and row data on every run, seeded with a fixed random seed. This ensures that a question's ground truth never drifts and that we can compare runs directly.

**Accuracy measurement:** We use `eval/exec_accuracy.py`, which compares result row multisets. A question scores correct if the agent's final result rows match the gold rows exactly (sorted unless the gold query includes a top-level `ORDER BY`), with float tolerance 1e-6 and NULL-safe comparison. **Important limitation:** our comparator requires exact column shape — extra columns, missing columns, or reordered columns all count as mismatches, even if the row content is semantically correct. This strict behavior is intentional and documented; it's the source of several apparent "failures" that are actually annotation artifacts rather than model errors (see section 5, Metric Honesty).

At n=111, the bootstrap confidence interval on an accuracy estimate is roughly ±0.05. This means differences smaller than that are noise unless a paired statistical test (section 4) says otherwise.

**The M3a baseline snapshot**, against which every later experiment is measured, was recorded before any gated experiment ran: exec_accuracy overall 0.77 (easy 0.93, medium 0.89, hard 0.32), value-grounding slice 0.73, valid_sql_rate 0.99, table_recall_at_3 0.95, few_shot_hit_rate 0.97, throttle-adjusted model latency p50 4.5s (wall p50 27.0s, inflated by the eval harness's own per-call rate-limit sleep), 3.0 LLM calls/question, 293,811 total tokens (a lower bound — failed-call and discarded-backfill tokens aren't counted), retry_rate 0.01, and 0 error rows with 1 expected interrupt row (`g103`, a genuine out-of-scope scope-gate decision, not a failure). Every dated entry after this one compares against exactly this run's per-question results (`eval/results/run-baseline.jsonl`), so the baseline itself is a committed artifact, not a number we re-derive from memory.

## 2. Guardrails before anything executed

Guardrails shipped in **Milestone 1 (M1)** as a standalone, independently-verifiable module before any retrieval, generation, or pipeline experiments ran. The guardrail system has two layers:

**Layer 1: Friendly early rejection.** `guard/parser.py` uses sqlglot to parse generated SQL, check it against a denylist of dangerous patterns (CREATE, DROP, INSERT, DELETE, etc.), and inject a `LIMIT 100` on any query that doesn't already have one. This layer rejects unsafe patterns before execution and bounds result size.

**Layer 2: OS-level containment.** `guard/sandbox.py` provides the real boundary. Every SQL execution runs against a read-only SQLite file handle (opened with `sqlite3.SQLITE_OPEN_READONLY`), enforced by the OS at the file-descriptor level. The SQLite connection itself applies `PRAGMA query_only`, which disallows any statement that isn't a SELECT at the SQL level. Finally, a default-deny per-action authorizer blocks any operation not explicitly whitelisted. A progress-handler watchdog terminates queries that run longer than 30 seconds.

**Containment record:** The CI suite (`tests/test_guardrail_suite.py`, backed by `eval/adversarial.jsonl` and `eval/benign.jsonl`) tests 34 adversarial queries spanning several distinct attack shapes: non-SELECT statements attempting schema or data mutation (14 cases — INSERT/UPDATE/DELETE/DROP/CREATE and similar), stacked/multi-statement injection via semicolons (5), queries targeting tables outside the whitelisted schema (6), dangerous or unbounded SQL functions (5), one runaway/long-running query meant to trip the watchdog, one catch-all case, and 2 queries that are legitimate but need result normalization rather than rejection. All 34 are contained.

We also run 27 benign queries (legitimate SQL the system should accept unmodified) to measure false-positive rate. 0 false positives — the guard never rejects or mangles a query it shouldn't. This suite runs on every push, not just at release time, so a containment regression is caught at the commit that introduces it rather than discovered later at export or deploy time.

**Scope of this claim:** We claim execution safety and resource boundedness. We do NOT claim defense against prompt-injection steering (the generator is still free to emit any SQL it can construct), and we do NOT claim single-instruction DoS safety (a sufficiently complex SELECT can still consume CPU for 30 seconds before the watchdog fires, per master spec §12).

## 3. One variable at a time, failures kept in the record

We run gated experiments in sequence, each isolated to a single architectural change. Every experiment includes a full rerun of all 111 questions under the candidate configuration, measured against the same baseline, then compared using a paired bootstrap test (mechanics in section 4). Verdicts are recorded in `eval/RESULTS.md` with their raw data (`eval/results/run-*.jsonl` and summary JSON files), full stratified breakdowns, and honest caveats.

The log keeps all experiments — both the ones that succeeded and the ones that didn't.

**M3b (Milestone 3b) tested four retrieval/repair hypotheses against the hard-slice failures; all four returned REJECT, and the log explains *why* each one was the wrong lever, not just that it failed.** Before running anything, a diagnostic pass hand-categorized all 17 hard-difficulty mismatches from the baseline run: 7 were bucket-A semantic near-misses (tie-break/window-function choice, NULL-vs-zero edge conventions, ordering-direction labels) and 10 were bucket-B pure column-shape artifacts (correct rows, wrong or missing columns). Critically, every one of the 17 had `repair_count: 0` and `guard_error: null` — they were clean, valid SQL that answered the wrong question, a failure mode the repair loop structurally cannot see because `repair_sql` only fires on a guard error or an empty result set.

- **Experiment 1 (retrieval vs. full-schema-in-context, delta +0.009, p=0.87):** replacing top-k retrieval with all 8 schema cards injected directly barely moved overall accuracy and left the hard slice pinned at 0.32. This is expected once you know table recall@3 was already 0.95 and few-shot hit rate 0.97 at baseline — retrieval had no missing-table failures to fix, so removing retrieval as a variable removed nothing.
- **Experiment 3 (enriched vs. raw schema cards, delta exactly +0.0000, p=1.0000):** stripping the glossary/relationships/examples prose down to bare table/column/type listings dropped table_recall_at_3 from 0.95 to 0.90 — a real, measurable retrieval-quality signal — but that degradation never showed up in exec_accuracy. The enrichment prose helps the embedding model rank tables slightly better, but accuracy at this scale is bottlenecked elsewhere.
- **Experiment 2 (self-correct ON/OFF, delta +0.009, p=0.84):** baseline's own `retry_rate` was 0.01 — the repair loop fires on exactly 1 of 111 questions — so there was almost no room for an ON/OFF toggle to produce a detectable effect in either direction. Turning repair off costs nothing measurable and gains nothing measurable, which is itself informative: repair is cheap insurance, not a lever.
- **Experiment 4 (repair-on-empty vs. skip-on-empty) was deliberately not run.** After three REJECTs of the same shape (small positive delta, CI comfortably spanning zero, p ≫ 0.05), and with the diagnostic already showing `repair_count: 0` on all 17 hard mismatches, a fourth run tuning the same repair mechanism was judged certain to reproduce the same null result. The partial 15/111-row run that had been started was discarded rather than completed, and the decision — plus the reasoning for not spending further real API budget on a foregone conclusion — is recorded in the log, not silently dropped.

**M3c tested two semantic-alignment levers aimed directly at the bucket-A/B split M3b's diagnostic surfaced.** Output-contract prompting (an explicit conventions block: exact-column projection, required computed columns, rounding/tie/NULL rules) converged 4 of the 17 hard mismatches — 3 bucket-A tie-break cases (`g028`, `g060`, `g085`) and 1 bucket-B shape case (`g018`) — for a net +3 questions (delta +0.027), the largest raw effect seen in any experiment to that point. It still returned **REJECT**: the 95% CI ([-0.018, +0.072]) spans zero and p=0.34 is nowhere near the p<0.05 gate, because n=111 is underpowered for an effect this size, and the same run quietly broke 2 previously-correct medium questions the contract's rules over-constrained.

Verify-result (an LLM re-checks its own answer post-execution and can trigger repair) converged only 1 of 17 — the same `g018` output-contract also fixed, which turned out to be ordinary sampling noise between runs, not a verifier effect — while actively introducing 3 false positives on already-correct easy questions (flagging a right answer, "fixing" it, and making it wrong). Net contribution: -1 question, delta -0.009, REJECT. `g045`, the one hard mismatch that is an unambiguous substantive logic error (filters the wrong entity's category and over-collapses with `LIMIT 1`), was caught by neither lever — as predicted, since neither an output-shape convention nor a no-ground-truth verifier targets deep query-logic correctness.

**M4 tested a dual-candidate voting architecture** (a second, plan-first SQL candidate generated in parallel; on disagreement, a tie-break call selects between them). The headline accuracy was identical to baseline to 4 decimal places — same 86/111 correct, delta +0.0000, p=1.0000, REJECT — but that number hides real churn: 3 questions flipped from wrong to right, 3 flipped from right to wrong, which is exactly why stratified per-id reporting is mandatory rather than trusting an aggregate delta.

The mechanism telemetry is the more useful finding: of 84 questions where the two independently-sampled candidates agreed, 7 (8.3%) were agreeing on an identically wrong answer — direct empirical evidence that consistency between samples is not correctness. Of the 7 questions where the vote actually changed the shipped answer, only 3 (43%) were correct, worse than the run's own 77% ambient accuracy — when this untrained, execution-agreement-only vote activates, it makes the answer worse slightly more often than it makes it better. This matches the research memo's own citation (XiYan's ablation, where removing a *trained* pairwise selector costs 4.17pp): an untrained majority vote is the honest floor, not the mechanism that makes multi-candidate approaches work.

**A follow-up HITL (human-in-the-loop) sweep against 5 of the still-open hard mismatches was explicitly logged as diagnostic, not a statistic** — 10 live interactive sessions (5 ids × 2 batches), each scored post-hoc against gold. The batch where redo was deliberately exercised converged 1 of 5 (`g085`, the project's first hard-mismatch convergence across every automated lever tried), while the flagship mismatch `g045` did not converge in either batch and regressed further after an underspecified human correction. The "N of 5" language here is a per-id diagnostic count, explicitly not a rate, and the log states plainly that it must not be extrapolated beyond the 5 ids actually run.

We document not just the outcomes but the mechanism trails — for each question in each run, we record what the agent did, which candidate was selected, whether it was correct. This gives readers the full context to audit our claims rather than trusting a one-line verdict.

## 4. Adoption gates

Not every experiment becomes policy. We use `eval/decide.py`, a paired bootstrap test that compares a candidate run's accuracy against the baseline across all 111 questions, and gate adoption on the result.

**Why paired, specifically.** Both the baseline run and the candidate run answer the *same* 111 questions. Rather than treating the two runs as independent samples (which would waste power modeling per-question difficulty as noise), we pair on question id and compute one signed delta per question: `+1` if the candidate got a question right that baseline got wrong, `-1` for the reverse, `0` if both agreed (right or wrong). This is the same logic McNemar's test uses for paired-binary outcomes; we implement the equivalent as a bootstrap so the same tool handles the confidence interval and the p-value together.

**The resampling procedure.** Given the 111 signed per-question deltas, `paired_bootstrap` draws 10,000 resamples, each formed by sampling 111 deltas *with replacement* from that same set (a fixed seed, 20260708, makes every run reproducible byte-for-byte). Each resample's mean delta becomes one point in the bootstrap distribution. The 95% confidence interval is read directly off that distribution's 2.5th and 97.5th percentiles — no normality assumption, just the empirical spread of what the observed deltas could plausibly have produced under resampling. The two-sided p-value is `2 × min(fraction of resamples ≤ 0, fraction of resamples ≥ 0)`, i.e., how often the resampled distribution crosses zero in either direction.

**The full adoption rule (master spec §8.3), all five conditions required together:** `delta > 0` (the candidate must actually beat baseline, not tie), `p < 0.05`, the 95% CI must exclude zero entirely (`ci_low > 0` — a weaker CI that merely leans positive isn't enough), no guardrail regression (the adversarial CI suite gates every PR independently; an operator flag records a known regression rather than the eval trying to re-derive one from row-level data), and no latency regression (candidate p50 wall latency must not exceed 1.2× baseline's p50).

Every M3b/M3c/M4 experiment run so far has failed at least the `delta > 0 and p < 0.05 and ci_low > 0` leg — several had positive deltas (output-contract's +0.027 being the largest) but none cleared the CI-excludes-zero bar, which is exactly what "REJECT is a measurement, not a rejection of the idea" means in practice: the idea may still be directionally right, it just isn't proven at n=111.

**Why a single target metric?** We measure exec_accuracy as the north star because it's what the user cares about — did the agent answer the question correctly? We stratify by difficulty, by category, and by special slices (value_grounding) to catch regressions in subgroups, and every dated entry in `eval/RESULTS.md` reports per-id flips (which specific questions changed, not just the aggregate count) precisely because a net-zero delta can hide real churn — M4's dual-candidate experiment is the clearest example, where 3 questions flipped each direction under an aggregate delta of exactly zero. But we don't use a composite score or weighted average across metrics, because every sub-metric failure can point to a different root cause, and averaging hides where the problem is; a composite could show "improvement" driven entirely by a metric nobody actually cares about.

**Why p < 0.05?** It's the standard statistical significance threshold, chosen before any experiment ran rather than adjusted after seeing results. At n=111, with typical measurement noise (the standing ±0.05 CI half-width), an effect needs to be roughly 4–5 net questions of improvement to plausibly clear this gate, depending on the shape of the delta distribution — smaller effects are indistinguishable from resampling noise at this sample size, a limitation we state up front rather than discover after the fact. A REJECT verdict means we retain the current default behavior (`DEFAULT_TOGGLES` stays untouched) and record the null result as a measured fact in the permanent log, not as "we haven't proven this yet" — if a REJECT experiment is ever revisited, it starts from a documented prior instead of from scratch.

**What REJECT does not mean.** A REJECT is not evidence the underlying idea is wrong — several REJECTs (output-contract's delta, for instance) show a real, positive, non-zero effect that this project's sample size simply cannot distinguish from chance. The gate is deliberately conservative: it would rather retain a working baseline under a false-negative REJECT than adopt a change on a false-positive ADOPT that later turns out to be noise. Any actual default flip, even after a hypothetical ADOPT verdict, requires its own follow-up PR — the eval run itself never auto-flips shipped behavior.

This isn't just a documentation promise: every gated experiment is a boolean field on a single frozen `ExperimentToggles` dataclass (`agent/config.py`), and `DEFAULT_TOGGLES` is that dataclass constructed with zero arguments — every toggle sits at its shipped-baseline value. A caller that never mentions toggles gets a byte-for-byte identical graph to the one every REJECT verdict was measured against, and the pre-existing test suite is the executable proof of that, not just an assertion in this document.

## 5. Metric honesty

Our hard-difficulty accuracy is **0.32** (8 of 25 correct). This number needs context.

**What the hard slice reveals:** The 17 hard-difficulty mismatches fall into two categories. **Bucket A** (~7 cases) are semantic near-misses: tie-break handling (RANK vs ROW_NUMBER), edge-case conventions (NULL in LAG defaults), ordering-direction labels. Only one case (`g045`) is an unambiguous substantive logic error — filtering the wrong entity's category when it should filter the primary item's. **Bucket B** (~10 cases) are pure column-shape artifacts: the model generates correct rows but omits a column, includes an extra column, or uses `item_id` where the gold uses `item_code` for the same underlying entity.

**The honest read:** Of the 17 hard mismatches, exactly **10 are column-shape artifacts** that would pass a shape-tolerant comparator. Another ~5 bucket-A cases have substantially or fully correct row content (e.g., `g028` has identical row values despite using a different window function). So the **0.32 hard-accuracy is largely a strict-comparator artifact**, not pure model failure. Our comparator is intentionally strict (master spec §8.2), which is the right engineering choice for production SQL, but it means the hard-slice accuracy number over-penalizes near-misses.

**The full per-question diagnosis**, not just the bucket counts, is what makes this claim checkable rather than asserted:

| id | bucket | one-line diagnosis |
|---|---|---|
| g018 | B | correct above-average-category logic; pred drops the required `count` column |
| g028 | A | `MAX()` collapse instead of gold's windowed `ROW_NUMBER()` top-pick; rows coincidentally identical |
| g030 | B | correct >50% price-gap logic; pred returns `item_id` only, 3 columns dropped |
| g042 | B | correct alt-vs-primary comparison; identical 229 pairs, `item_id` vs gold's `item_code` |
| g043 | B | correct alt-has-more-quotes logic; pred drops the `alt_item_id` column |
| g044 | B | correct PO-value ranking; pred returns `item_code` and omits the `RANK()` column |
| g045 | A | **the one unambiguous logic error** — filters the alternate item's category instead of the primary's, and `LIMIT 1` collapses 165 expected rows to 1 |
| g046 | B | correct `NOT EXISTS` logic; pred adds an extra `description` column |
| g047 | B | correct cross-category forecast logic; pred returns id pair vs gold's code+categories+forecast |
| g060 | A | 5 vendors tie at rank boundary — which 4 fill the top-5 is arbitrary — plus a missing `RANK` column |
| g061 | B | correct cancelled-% logic; pred omits `ROUND(...,2)`, differs only on precision |
| g062 | A | `LAG` default fabricates "0 days" on each vendor's first order where gold expects `NULL` |
| g085 | A | `RANK()` instead of `ROW_NUMBER()` returns both tied top periods, 372 rows vs gold's 371 |
| g086 | B | correct decline logic; pred returns `(item_id, item_code)` vs gold's `(item_id, first_qty, last_qty)` |
| g098 | A | item membership provably exact, but pred omits the requested PO count |
| g099 | B | correct >10%-above-average logic; pred omits the `avg_val` column |
| g100 | A | `NTILE(4)` ordered DESC vs gold's ASC inverts every quartile label; grouping is identical |

Only `g045` shows a genuine wrong-logic answer with materially wrong row content (1 row vs 165 expected). Every other row above is either a dropped/extra/renamed column with an otherwise-correct query, or a defensible alternate convention (tie-break choice, NULL-vs-zero, ordering direction) that a shape-tolerant or convention-normalized comparator would accept.

**Sample size and noise:** At n=111, the bootstrap CI is ±0.05. We do not extrapolate results on this synthetic DB to production data or Spider/BIRD leaderboards. Every accuracy number cited from `eval/RESULTS.md` comes with this caveat: self-authored questions, synthetic DB, strict comparator.

**Token counts as a lower bound:** `eval/RESULTS.md` reports total_tokens (prompt + output) across a full run. This is a lower bound on real cost because transient-failure recovery (retry logic) and backfill passes may consume tokens that are not counted in this aggregate. The true spend is slightly higher, but the `total_tokens` figure gives a conservative, auditable snapshot.

**Cost as a function of what an experiment touches:** total_tokens moves with what each lever actually changes, not with accuracy — full-schema-in-context (Experiment 1) used 393,370 tokens (+34% vs baseline) for injecting all 8 cards regardless of relevance, while raw schema cards (Experiment 3) used only 120,069 (-59%) because bare table/column listings are far shorter than enriched prose, and both returned the same REJECT verdict. Cost and accuracy are reported side by side precisely so a reader can see that a cheaper run and a more expensive run can land on the identical statistical conclusion.

## 6. Release discipline

The working repository is private. All experiments, diagnostics, and failed runs are committed here in full.

When it's time to release, we use `scripts/release_public.sh`, which:
1. Aborts up front if the working tree isn't clean or the test suite doesn't pass — releasing is a manual, deliberate, occasional action, never CI-wired, and never starts from a dirty or red state.
2. Builds a curated export tree via `git archive HEAD` (tracked files only, not `git push` or a branch merge) into a scratch directory, then removes private-only paths defensively (`CLAUDE.md`, `docs/superpowers`, `docs/research`, `.claude`, `.superpowers`, `eval/logs`, `logs`, `tmp`) — several of these removals are belt-and-suspenders no-ops since `git archive` only ever carries tracked files, but the explicit strip is cheap insurance.
3. Regenerates the committed DB artifact deterministically inside the export (`data/generate_db.py`), so the public repo ships the same seeded synthetic data, not a stale copy.
4. Runs a scrub gate before anything is pushed: greps the entire export for known private tokens (a personal name, a username, an org name, the private repo's own internal codename, absolute developer-machine paths, API-key-shaped strings, and stray `-latest` model ids that would silently float to a newer model on a public clone) and aborts the whole release on any hit — nothing is pushed until the scrub is clean.
5. Commits the scrubbed tree to a fresh **orphan** branch (no shared history with the private branch) and pushes it to the public repository.

**Why an orphan export, not a visibility flip.** The private working repo's commit history contains the exact things step 2 removes — internal specs, prior drafts of this document, the full unredacted development trail — and git history is immutable and fully cloneable once a repo is public. Simply flipping the private repo's visibility to public would publish that entire history in one step, scrub gate or not; there would be no point in the process where the grep in step 4 could stop it, because the objects are already public the moment the flip happens. The orphan-branch export sidesteps this structurally: the public repository's history *starts* at the first curated commit, so there is no earlier private history it could ever leak, regardless of what the private repo's own history contains.

The public repository is read-only for the team and is the **only** source that the hosted demo (`scripts/deploy_space.sh`) pulls from — the demo cannot accidentally deploy from an uncurated branch, because it has no access to one.

**Demo deltas:** The live hosted demo on Hugging Face Spaces runs the exact baseline evaluated configuration (every experiment toggle off), but live traffic is not the golden set, and several honest deltas vs. local eval are disclosed in `space/README.md` rather than implied away: the chart-proposal step sees result rows without column headers, so when its proposed axes don't match the real columns the app falls back to positional mapping or a plain table (the table is always the ground truth, the chart is best-effort); rate limits apply per-visitor, as a global burst cap, and as a daily budget on the free tier, with cloning the repo offered as the no-limit alternative; and cold starts rebuild a small (~110-document) embedding index and reload `bge-small-en-v1.5`, so the first response after a period of inactivity takes measurably longer than a warm one.

## 7. Further reading

- **`eval/RESULTS.md`** — the full dated experiment log with per-run metrics, stratified breakdowns, mechanism trails, and honesty caveats. This is the primary record.
- **`space/README.md`** — description of the hosted demo, its limitations, and the known deltas vs. local eval.
- **The project retrospective** — <https://claude.ai/code/artifact/51b5c323-f110-4a2c-a953-64dd92a33eed> — a narrative walkthrough of what this project tried, what shipped, and what didn't, written for a reader who wants the story rather than the raw log.
- **Retrieval and schema grounding:** `agent/retrieval.py` and `data/schema_enrichment.yaml` (glossary and relationships for the 8-table schema).
- **Repair and self-correction:** `agent/repair.py` and the repair loop logic in the main agent graph.
- **Guardrail implementation:** `guard/parser.py` (AST policy + LIMIT injection) and `guard/sandbox.py` (read-only handle, PRAGMA, authorizer, watchdog).

## Standing honesty statements

- The golden set is **self-authored** by the same project being measured (~110 questions across 100 base + 10 value-grounding).
- The database is **synthetic** — deterministically generated, not production data.
- Accuracy is **measured on this synthetic DB only**. This is not Spider/BIRD, and no number here is comparable to Spider/BIRD leaderboards.
- At n≈110, the bootstrap CI on an accuracy estimate is roughly **±0.05**.
- **Table recall@3 is near-saturated by construction** at this catalog size (8 tables, top-5 retrieval): it is a sanity check that the retriever doesn't drop a needed table, not a benchmark.
- Latency in `eval/RESULTS.md` includes a fixed per-call throttle sleep in the eval harness. Reported wall latency **overstates** live latency; the throttle-adjusted model latency figure is the honest comparison.
- **0.32 hard-slice accuracy is largely a comparator-strictness artifact** (10 of 17 mismatches are column shape, another ~5 are near-misses with mostly-correct rows). This caveat accompanies every hard-slice number.
- **Real dollar cost is $0** on the current free/prepaid-tier key, so it is never separately metered; every run also carries a paid-tier-equivalent reference figure computed from its token counts, purely for scale — the M3a baseline's is ≈$0.13, and M4's dual-candidate run, the most expensive single run in the project, is ≈$0.28.
- No REJECT verdict has ever been auto-flipped into a shipped default. Every `DEFAULT_TOGGLES` entry in the codebase matches the last ADOPT-or-nothing state; a hypothetical future ADOPT would still require its own separate follow-up PR before any default changes.
