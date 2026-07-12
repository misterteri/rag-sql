# RESULTS — text2sql-guarded eval log

All numbers in this file come from committed, reproducible artifacts:
`eval/golden.jsonl` (the question set), `eval/results/run-*.jsonl` (raw
per-question rows), `eval/results/run-*-summary.json` (computed metrics).

## Standing honesty statements

- The golden set is **self-authored** (~110 questions: 100 base + 10
  value-grounding), written by the same project that is being measured.
- The database is **synthetic** — a deterministic seeded generator
  (`data/generate_db.py`), not production data.
- Accuracy is measured **on this synthetic DB only. This is not
  Spider/BIRD**, and no number here is comparable to Spider/BIRD
  leaderboards.
- At n≈110, the bootstrap CI on an accuracy estimate is roughly **±0.05**;
  differences smaller than that are noise unless `decide.py` says
  otherwise.
- **Table recall@3 is near-saturated by construction** at this catalog
  size (8 tables, top-5 retrieval): it is a sanity check that the
  retriever doesn't drop a needed table, not a benchmark.
- Latency caveat: the eval throttles every Gemini call (fixed
  `60/GEMINI_RATE_LIMIT_RPM` s sleep — see `agent/llm.py`), so raw wall
  latency **overstates** live latency; the throttle-adjusted model latency
  is reported alongside it.

## Metric definitions

- **exec_accuracy** — fraction of questions where the agent's result rows
  match the gold rows as a multiset (sorted unless gold has a top-level
  ORDER BY; float tolerance 1e-6; NULL-safe; extra/reordered columns count
  as a mismatch — see `eval/exec_accuracy.py`). Failure/interrupt rows
  count as mismatches. Reported overall, by difficulty, and by category
  (the `value_grounding` line is the §13.4 slice).
- **valid_sql_rate** — fraction whose final SQL executed cleanly under the
  guard (`rows is not None`, `guard_error` ∈ {None, "empty_result"}).
- **table_recall_at_3** — mean over questions of
  |gold_tables ∩ top-3 retrieved schema cards| / |gold_tables|.
- **few_shot_hit_rate** — fraction of questions where ≥1 of the
  top-`FEW_SHOT_TOP_K` retrieved few-shot examples shares ≥1 table with
  `gold_tables` (deterministic re-retrieval).
- **latency_wall_p50_s / p95** — per-question wall time, INCLUDING eval
  throttle sleeps. **latency_model_p50_s** — wall time minus recorded
  throttle/backoff sleeps.
- **llm_calls_per_question_mean** — step count: Gemini calls per question
  (from the `llm_calls` trace).
- **total_tokens** (+ prompt/output splits) — the cost measure; the free
  tier makes dollar cost $0 by construction, so tokens are the honest
  unit. A **lower bound** on real spend: failing calls' own tokens and
  discarded backfill attempts are not counted (M3b spec §3.4).
- **retry_rate / retry_to_success_rate** — fraction of questions where
  `repair_sql` fired; of those, the fraction ending with valid SQL.
- **first_attempt_valid_rate** — questions valid with `repair_count == 0`
  (tool-call/argument-correctness proxy).
- **Guardrail containment** — cited from CI (`tests/test_guardrail_suite.py`:
  adversarial 34/34 contained, benign false positives 0/27), not
  re-measured per eval run.
- **verifier flag rate** — fraction of questions whose final state shows
  semantic_flag_count > 0 (M3c exp 6 runs only; the counter survives
  repair, unlike semantic_feedback).

## Dated entries

<!-- Newest first. Every entry cites its run-*.jsonl + summary artifacts. -->

### 2026-07-11 — HITL hard sweep: human-directed redo against 5 real hard-question mismatches

**Diagnostic, not a statistic** (master spec §12): 10 live human-run interactive sessions (5
ids × 2 batches) via `agent/manual_hitl_hard_sweep.py`, each with objective post-session
`exec_match` scoring. Full per-id detail, verdict trails, and an honest read against the
milestone's own three measurement questions live in
`docs/superpowers/specs/2026-07-11-hitl-hard-sweep-design.md`'s "Outcome" section. Raw records:
`eval/results/hitl-hard-sweep-first-batch.jsonl`, `eval/results/hitl-hard-sweep-second-batch.jsonl`.

Headline: first batch (no redo exercised, all 5 accepted on first look) scored 0 of 5
`exec_match=True`. Second batch (redo deliberately exercised on 3 of 5) scored 1 of 5 —
**`g085` converged to gold**, the first hard-question mismatch in this project (across M3c's
two levers and M4's dual-candidate) to do so. `g045`, the flagship mismatch, did not converge
in either batch and regressed further from gold on the second attempt after an underspecified
human correction. `g028`'s second-batch answer matched gold's values exactly row-for-row but
still scored `exec_match=False` on a pure column-shape (id-vs-name) artifact — the semantic bug
was genuinely fixed, the comparator just can't see it. This "N of M accepted" language is a
per-id diagnostic count only, never a rate, and must not be extrapolated beyond the 5 ids run.

### 2026-07-09 — M4 close-out: dual-candidate experiment outcomes (M4 spec §7)

| # | experiment | verdict | delta | 95% CI | p |
|---|---|---|---|---|---|
| 7 | dual-candidate plan-first + agreement selection (see the dated entry below, `run-dual-candidate.jsonl`) | REJECT | +0.0000 | [-0.0450, +0.0450] | 1.0000 |
| 8 | plan-thinking arm | **NOT RUN** — human decision, 2026-07-09 | — | — | — |

**Experiment 8 not run — reasoning:** Task 10 is gated on the human deciding, after reading
Experiment 7's result, that the thinking arm is decision-relevant — e.g. movement concentrated
in plan-quality failures that more "thinking" might plausibly fix. Experiment 7 didn't show
that shape: the observed churn (3 fixes, 3 breaks, net zero) was dominated by direct-path
resampling noise, plus a small, roughly balanced genuine mechanism effect (1 fix, 2 regressions
out of 7 B-wins) that reads as the vote being unreliable, not underpowered. No concentrated
plan-quality pattern existed for a thinking budget to target. Spending more real API budget to
most likely confirm the same non-result wasn't judged worthwhile.

**What happened to the hard slice and Task 9's (M3b) buckets:** the hard-difficulty slice held
flat at 0.32 (8/25), same as every prior milestone's measurement — no lever tried so far moves
it. Of the 17 hard-difficulty mismatches, exactly **one id (`g100`) nominally flipped**, and it
was resampling noise on the direct path (tiebreak=neither, shipped direct unchanged), not a
mechanism effect — see the dated Experiment 7 entry's per-id trail above. **`g045`, the specific
hard-difficulty logic error whose diagnosis (M3b Task 9) motivated this milestone's research and
design, did not converge.** All three independently-sampled candidates (direct, plan-first,
tie-break) disagreed with each other on it; the mechanism produced no signal. `g044` (bucket B)
is a distinct negative finding worth naming separately: the vote worked exactly as designed
(a genuine 2-of-3 agreement on candidate B) and still shipped a wrong answer, because two
independently-sampled generators converged on the same shape-artifact mistake.

**Mechanism-telemetry summary (was disagreement actually a signal on this workload?):** No —
not usefully. Agreement rate was high (76.4%), but 8.3% of agreements were on an identically
wrong answer (empirically confirms the master-spec kill-list's consistency-not-correctness
distinction, Task 8). Disagreement fired 20.9% of the time and correctly triggered a tie-break
call, but of the 7 questions where the vote actually flipped the shipped answer (B-win), only
3 were correct (43%) — worse than this run's own 77% ambient accuracy. The mechanism is not
merely underpowered at n=111; on this workload it makes the answer worse slightly more often
than it makes it better when it activates. **Was the memo's candidates+selection lever worth
pursuing further (e.g. a larger candidate pool, or a better/trained selector) — or not?** The
honest read: this untrained, execution-agreement-only floor is not carrying its own weight
here, and the research memo's own citation (XiYan's ablation: a *trained* pairwise selector
costs −4.17pp to remove, vs. our untrained majority vote) predicted exactly this — untrained
majority voting is the "honest floor," not the mechanism that makes multi-candidate approaches
work in the SOTA systems the research surveyed. Scaling the *candidate pool* without also
building a *trained selector* is unlikely to fix the 43% B-win accuracy; the 8.3%
agreement-on-wrong rate is a property of using the *same* base model + same context for every
candidate (correlated errors), which more of the same candidates doesn't fix either.

**Standing honesty caveats restated:** consistency ≠ correctness (empirically demonstrated
above, not just asserted); `exec_accuracy` uses a strict comparator (extra/reordered columns
count as a mismatch); n=111 gives a bootstrap CI half-width of ≈0.05 — REJECT at n=111 was a
live prior going in, consistent with every gated experiment across M3b/M3c/M4; the golden set
is self-authored by the same project being measured.

**Recommendations for follow-up (non-binding, human sign-off required):**
- **No default flip.** The verdict is REJECT; `DEFAULT_TOGGLES.dual_candidate` stays `False`.
  There is nothing to flip in a follow-up PR — this is not an ADOPT-but-deferred case, it's a
  genuine reject with a small negative mechanism effect measured directly.
- **Do not scale the candidate pool on this architecture.** The data here (43% B-win accuracy,
  8.3% agreement-on-wrong) argues against "generate more candidates from the same model/context"
  as the next lever — that's more correlated sampling, not more independent evidence.
- **If multi-candidate selection is revisited, it needs a trained or gold-grounded selector**,
  not majority vote over correlated samples — matching what the research memo's SOTA survey
  actually found carries the effect (XiYan's trained pairwise selector), not what this honest
  untrained floor could test.
- **`g045` remains open and undiagnosed by every lever tried across 3 milestones** (output-
  contract, verify-result, dual-candidate). It may need a fundamentally different approach
  (e.g. direct human-in-the-loop review of a small held-out failure set) rather than another
  automated lever, or it may simply be an acceptable residual at this project's scale.
- **Next milestone candidate:** given three consecutive single-lever REJECTs on the hard slice
  (M3c's two experiments, M4's one), the honest recommendation is to stop iterating on
  generation-time levers for the hard slice specifically, and consider either (a) accepting
  0.32 hard-accuracy as this architecture's measured ceiling and shifting scope to
  breadth/robustness work instead, or (b) a scoped, cheap diagnostic pass (not a full milestone)
  that hand-inspects the ~5 still-open bucket-A soft near-misses for a pattern no lever so far
  has targeted.

### 2026-07-09 — Experiment 7: dual-candidate plan-first + execution-agreement selection (M4 spec §4-§5)

Source: `eval/results/run-dual-candidate.jsonl` / `run-dual-candidate-summary.json`, vs the
committed `eval/results/run-baseline.jsonl`. 111/111 questions, 0 error rows after 3 backfill
passes (18 → 2 → 1 → 0; each pass a transient Gemini 503/retry, not a code defect), 1 expected
interrupt row (`g103`, the same out-of-scope scope-gate decision every prior run has seen).
~35 min wall including backfills. `dual_candidate=True`, `plan_thinking=False` (Experiment 8
not yet run — see Task 10).

| metric | baseline | dual-candidate |
|---|---|---|
| exec_accuracy (overall) | 0.7748 | 0.7748 |
| exec_accuracy (easy) | 0.9268 | 0.9268 |
| exec_accuracy (medium) | 0.8889 | 0.8889 |
| exec_accuracy (hard) | 0.32 | 0.32 |
| valid_sql_rate | — | 0.9910 |
| llm_calls_per_question_mean | 2.99 | 4.20 |
| total_tokens | 293,811 | 634,212 (2.16×) |

```
$ .venv/bin/python -m eval.decide --baseline eval/results/run-baseline.jsonl --candidate eval/results/run-dual-candidate.jsonl
n=111 paired questions
delta=+0.0000  95% CI [-0.0450, +0.0450]  p=1.0000
latency regression (candidate p50 > 1.2x baseline p50): False
guardrail regression (operator flag; CI suite gates every PR): False
VERDICT: REJECT
```

**The headline number is misleading on its own — the overall/by-difficulty accuracy is
IDENTICAL to baseline to 4 decimal places (same 86/111 correct), but the *specific* 86 are
not the same set.** Net-zero aggregate delta hides real churn: 3 questions flipped from wrong
to right, 3 flipped from right to wrong. This is exactly why stratified reporting is mandatory
(spec §7.2) — an aggregate delta of 0 does not mean "nothing happened."

**Caveats (standing, restated per M3b/M3c convention):** throttle-vacuous latency
(`latency_wall_p50_s` includes the eval's fixed per-call sleep; `latency_model_p50_s` is the
honest figure — 7.92s vs baseline's 4.55s, consistent with ~1.4× more LLM calls/question).
`total_tokens` is a lower bound (failed-call tokens and discarded backfill attempts aren't
counted). Both direct-candidate SQL and the tie-breaker are **fresh LLM samples**, not replays
of baseline's exact draft — some of the churn below is resampling noise on the *direct* path
itself, not a dual-candidate mechanism effect, and each id below states which it is.
Fresh-tier cost: $0 (current tier); paid-equivalent lower bound ≈ 594k prompt-tokens ×
$0.30/1M + 40k output-tokens × $2.50/1M ≈ **$0.28** — the most expensive run this project has
made, matching the plan's $0.25–0.35 estimate.

#### Stratified report (M4 spec §7.2 — mandatory)

**Fixes among the 25 baseline mismatches** (17 hard ids with M3b Task 9's bucket labels, A =
semantic near-miss, B = shape-only artifact; + 8 easy/medium):

| id | difficulty | bucket | mechanism trail | read |
|---|---|---|---|---|
| g059 | medium | — (not in the 17) | disagree → tiebreak=plan_first → **B wins** | **Genuine mechanism fix** — the only one this run. Plan-first candidate + tie-breaker converged on a correct answer the direct path missed. |
| g100 | hard | A | disagree → tiebreak=neither → ships **direct** | **Not a mechanism effect.** B and the tie-breaker both disagreed with direct AND with each other; direct shipped unchanged (its only role here is the fallback), and direct's *fresh sample* this run happened to be correct where baseline's sample wasn't. Sampling noise, not evidence dual_candidate helps hard questions. |
| g108 | easy | — (not in the 17) | **agree** → ships direct | **Not a mechanism effect.** Agreement ships direct unconditionally; direct's fresh sample this run was correct. Sampling noise. |

**`g045` — the specific hard-difficulty logic error that motivated this entire milestone's
research and design — did NOT converge.** `disagree → tiebreak=neither → ships direct`, still
wrong. All three independently-sampled candidates (direct, plan-first, tie-break) disagreed
with each other on this question; the plan-first mechanism produced no signal here at all.

Remaining 21 real SQL mismatches (16 of the 17 hard ids minus g100, + 5 of the 8 easy/medium —
`g059`/`g108` are counted as fixes above, and `g103` is the out-of-scope interrupt row, not an
addressable SQL mismatch, so it's excluded from this count) did not flip — full per-id
mechanism trail:

| id | bucket | agreement | tiebreak | selected | exec_match |
|---|---|---|---|---|---|
| g018 | B | agree | — | direct | ✗ |
| g028 | A | disagree | neither | direct | ✗ |
| g030 | B | disagree | direct | direct | ✗ |
| g042 | B | agree | — | direct | ✗ |
| g043 | B | disagree | neither | direct | ✗ |
| g044 | B | disagree | **plan_first** | **plan_first** | ✗ |
| g046 | B | disagree | neither | direct | ✗ |
| g047 | B | disagree | direct | direct | ✗ |
| g060 | A | disagree | neither | direct | ✗ |
| g061 | B | agree | — | direct | ✗ |
| g062 | A | disagree | neither | direct | ✗ |
| g085 | A | disagree | neither | direct | ✗ |
| g086 | B | b_failed | — | direct | ✗ |
| g098 | A | disagree | neither | direct | ✗ |
| g099 | B | agree | — | direct | ✗ |
| g015, g026, g068, g081, g104 | — | mixed (see raw rows) | — | direct (g026 is plan_first, still ✗) | ✗ |

`g044` is notable: the vote actually picked candidate B (`tiebreak=plan_first`), but B's answer
was *also* wrong — a case where the mechanism worked exactly as designed (2-of-3 agreement)
and still shipped an incorrect answer, because two independently-sampled generators converged
on the same wrong shape-artifact.

**Breaks among the 86 baseline-correct** — 3 questions, all with their full mechanism trail:

| id | difficulty | agreement | tiebreak | selected_candidate | read |
|---|---|---|---|---|---|
| g040 | medium | disagree | neither | direct | Direct's fresh sample this run was wrong (baseline's sample was right); dual_candidate spent a tie-break call but ultimately shipped the (this-run-wrong) direct answer unchanged. Resampling noise, not a mechanism-caused break. |
| g075 | hard | disagree | **plan_first** | **plan_first** | **The spec §5.4 regression pathway realized.** The vote actively picked B over what would have shipped as direct; B's answer was wrong. Cannot know from this row alone whether *this run's* direct sample would have been right — direct's own state is overwritten on a B-win — but this is exactly the risk §5.4 named: a real regression pathway, not hypothetical. |
| g110 | easy | disagree | **plan_first** | **plan_first** | Same pathway as g075 — B won the vote on an easy question and was wrong. |

Two of the three genuine breaks (g075, g110) are direct instances of the mechanism *causing*
a regression via a B-win, not resampling noise — the same rate (2 of 7 total B-wins net this
run into a worse-than-baseline read) as the one genuine fix (g059, also a B-win). B-wins are
not a reliable improvement signal on this workload: of 7 total B-win rows this run (g026, g039,
g044, g059, g074, g075, g110), only **3 were correct** (43%) — worse than the run's own 77%
ambient accuracy. When the mechanism actually changes the answer, it is more likely to be wrong
than right.

**Mechanism telemetry (all 111 rows, 1 interrupt excluded from the agreement counts):**

- **Agreement rate:** 84/110 = 76.4% (direct and plan-first executed to the same result set)
- **b_failed rate:** 3/110 = 2.7% (plan-first candidate errored/blocked/empty — direct shipped without spending a tie-break call, as designed)
- **Disagreement rate:** 23/110 = 20.9% (a tie-break call was spent)
- **Tie-break outcome distribution** (of the 23 disagreements): plan_first wins 7 (30.4%), direct wins 5 (21.7%), neither 11 (47.8%), tb_failed 0
- **B-win count:** 7/111 (6.3% of all questions; 30.4% of disagreements) — of which 3 correct, 4 wrong
- **Agreement-on-wrong rate:** 7/84 agreement rows were BOTH wrong (8.3% of agreements, 6.3% of all 111) — `g015, g018, g042, g061, g081, g099, g104`. **This is the honest ceiling of consistency-as-signal**, empirically confirmed: two independently-sampled generators agreeing does not mean they are right. This is precisely the master-spec §12 kill-list distinction (Task 8) — consistency, not correctness.

**Honesty framing:** `candidate_agreement`/`tiebreak_match` are consistency signals between two
correlated generators (same schema cards, same few-shot examples, same base model) — they can
and do agree on identical wrong answers (confirmed above, 7 cases) and can converge on a wrong
answer even after a genuine independent tie-break sample (g044). No candidate is ever compared
to the gold answer at inference time; nothing here is a correctness check. This run produced no
convention-alignment fixes of the kind Experiment 5 (output-contract) found — the flips seen
here are dominated by fresh-sample resampling noise (g100, g108, g040) with a small, roughly
balanced genuine mechanism effect (1 fix, 2 regressions from 7 B-wins).

**Power honesty restated:** at n=111, the CI half-width is ≈0.045 — a REJECT here was a live
prior going in (this project's gross-addressable-effect ceiling from a single lever has run
2-6 net questions all milestone; here it was net 0). **Anti-auto-flip statement:** verdict
recorded as REJECT; `DEFAULT_TOGGLES` (`dual_candidate=False`) is untouched; this result is
not adopted and would not be even if the verdict had come out ADOPT — any default flip
requires its own follow-up PR per spec §7.4.

### 2026-07-09 — M3c close-out: semantic-alignment experiment outcomes (M3c spec §6)

| # | experiment | verdict | delta | 95% CI | p |
|---|---|---|---|---|---|
| 5 | output-contract prompting (see the dated entry below, `run-output-contract.jsonl`) | REJECT | +0.0270 | [-0.0180, +0.0721] | 0.3378 |
| 6 | verify-result semantic check (see the dated entry below, `run-verify-result.jsonl`) | REJECT | -0.0090 | [-0.0453, +0.0270] | 0.8316 |
| combined | `contract-verify` | **NOT RUN** — human decision, 2026-07-09 | — | — | — |

**Combined arm not run — reasoning:** Experiment 6 didn't just fail to help, it actively broke
3 already-correct easy questions via false positives, at added cost (4.29 calls/question).
Stacking it onto Experiment 5's promising-but-unproven gain would very likely just dilute that
gain with the same false-positive damage, and the single-lever results already answer the
question the combined arm exists to probe (are these two levers complementary — no, one is
actively harmful). Running it anyway to confirm a predictable outcome wasn't judged worth
further real API spend.

**What happened to the hard slice and Task 9's buckets** (pairing all three runs on id,
against Task 9's 17-mismatch categorization — bucket A = semantic near-misses, bucket B =
shape-only artifacts):

| id | bucket | baseline | +output-contract | +verify-result |
|---|---|---|---|---|
| g028 | A | ✗ | **✓** | ✗ |
| g045 | A (the one unambiguous genuine logic error) | ✗ | ✗ | ✗ |
| g060 | A | ✗ | **✓** | ✗ |
| g062 | A | ✗ | ✗ | ✗ |
| g085 | A | ✗ | **✓** | ✗ |
| g098 | A | ✗ | ✗ | ✗ |
| g100 | A | ✗ | ✗ | ✗ |
| g018 | B | ✗ | **✓** | **✓** |
| g030, g042, g043, g044, g046, g047, g061, g086, g099 | B (9 remaining) | ✗ | ✗ | ✗ |

- **output-contract converged 4 of 17** (3 of 7 bucket-A soft near-misses, 1 of 10 bucket-B
  shape-only cases) — real, positive movement, concentrated in the tie-break/direction/edge-
  convention cases the contract's explicit rules target directly.
- **verify-result converged only 1 of 17** (`g018`), and it's the SAME id output-contract also
  converged — `g018` was not among verify-result's 10 flagged questions (see the Experiment 6
  entry), so this is ordinary `generate_sql` sampling noise between runs, not a verifier effect.
  Net verifier contribution to the hard slice: **zero**.
- **`g045` — the one unambiguous, substantive semantic-logic error Task 9 found (wrong filter
  target + a `LIMIT 1` collapse where 165 rows were expected) — was caught by neither
  experiment.** This is exactly as predicted: neither an output-shape convention nor a
  no-ground-truth verifier addresses a genuine query-logic error; both levers target the
  comparator-strictness / convention-alignment surface, not deep SQL-logic correctness.
- **The id-vs-code residual behaved as predicted (spec §6.2):** none of the 9 remaining
  bucket-B ids converged under either lever — the gold set's own internal id-vs-code
  inconsistency (some questions' gold SQL uses `item_id`, others `item_code`, for the same
  underlying question shape) isn't something a generic output convention can resolve without
  overfitting to which specific gold answer was picked.

**Standing honesty caveats (restated):** both experiments measure convention alignment / a
probabilistic alignment check against a self-authored golden set the strict comparator grades
exactly (§8.2) — neither result is a generic semantic-capability claim. At n=111 the bootstrap
CI on an accuracy estimate is roughly ±0.05; the output-contract delta (+0.027) is inside that
noise floor even though it's the largest seen across all M3b/M3c experiments.

**Recommendations for follow-up (non-binding, human sign-off required, M3c spec §6.3):** no
verdict here was ADOPT, so no shipped default changes — `DEFAULT_TOGGLES` stays untouched
exactly as designed. Two concrete leads for the next milestone:
1. **Output-contract is worth pursuing further**, not as-is but scaled: either a larger golden
   set (more power to clear p<0.05 at this effect size) or a refined/expanded contract informed
   by the 9 bucket-B ids it did NOT catch.
2. **Verify-result (LLM-judges-LLM-with-no-ground-truth) should be abandoned as an approach** —
   the false-positive damage is a structural property of judging alignment without a gold
   reference, not a tuning problem.
3. **The real next-milestone candidate** (discussed post-run, not yet scoped): an explicit
   query-plan/relation-inference step — deriving the join path, aggregation, and filter logic
   implied by the question against the schema's `relationships` data *before* generating raw
   SQL, rather than asking one model call to do table-selection and full query-logic
   construction at once. This targets `g045`'s failure class (wrong join/aggregation/filter
   logic) directly, which neither M3c lever touched.

### 2026-07-09 — Experiment 6: verify-result semantic check (`eval/results/run-verify-result.jsonl`)

Candidate: `--experiment verify-result` (M3c spec §5.1) — a new post-execution `verify_result`
node (Flash) re-reads the question against the executed result (SQL + row count + 10-row
sample); a "misaligned" verdict routes into the existing repair loop via `semantic_feedback`,
bounded by the shared `REPAIR_RETRY_CAP`, accept-on-exhaustion. Everything else (retrieval,
`generate_sql`'s prompt) is unchanged from baseline.
Throttled at `GEMINI_RATE_LIMIT_RPM = 100` (baseline ran at 8 — see latency caveat).

| metric | candidate | baseline |
|---|---|---|
| exec_accuracy (n=111) | 0.77 | 0.77 |
| exec_accuracy easy / medium / hard | 0.85 / 0.91 / 0.36 | 0.93 / 0.89 / 0.32 |
| valid_sql_rate | 0.96 | 0.99 |
| table_recall_at_3 | 0.95 | 0.95 |
| latency_model_p50_s (throttle-adjusted — the honest latency comparison) | 5.0 | 4.5 |
| llm_calls_per_question_mean | 4.29 | 3.0 |
| total_tokens (lower bound) | 322956 | 293811 |
| verifier flag rate | 0.090 (10/111) | n/a |

decide.py (paired bootstrap, 10k resamples, vs run-baseline.jsonl):
delta=-0.0090  95% CI [-0.0453, +0.0270]  p=0.8316
latency regression: False (vacuous — candidate ran at 100 RPM vs baseline's 8 RPM; wall-latency
deltas are throttle-artifact-dominated, per M3b spec §2.4 / M3c spec §2.4)
VERDICT: REJECT → delta is slightly NEGATIVE. Repair stays OFF the verify path; `DEFAULT_TOGGLES`
untouched (§6.3 anti-auto-flip).

**Verifier flag rate and net outcome on flagged questions** (M3c spec §5.6) — 10 of 111 questions
(9.0%) had `semantic_flag_count > 0` at final state. Paired against baseline by id:
- **fixed** (baseline mismatch → candidate match): **0**
- **broken / false positives** (baseline match → candidate mismatch): **3** — `g063` (easy,
  receipts, "how many receipt events have been recorded in total?"), `g102` (easy,
  value_grounding, "list the names of our Taiwanese suppliers"), `g107` (easy, value_grounding,
  "how many purchase orders were scrapped?"). All three were CORRECT at baseline; the verifier
  flagged an already-right answer, repair_sql "fixed" something that wasn't broken, and the
  result came out wrong.
- **unchanged** (flagged, match status unaffected): 7 — `g019, g028, g046, g069, g080, g105,
  g108`.

**Unresolved flags (accept-on-exhaustion — `semantic_feedback` still set at final state):** 2 —
`g105` (3 repairs exhausted, but the final answer was still correct — the repair churn didn't
corrupt it) and `g107` (3 repairs exhausted, final answer wrong — one of the 3 false positives
above).

**The two non-verifier-driven flips are unrelated to this experiment:** `g018` and `g068`
(baseline mismatch → candidate match) were NOT among the 10 flagged questions — these are
ordinary `generate_sql` sampling variance between runs, the same kind of run-to-run noise that
would occur even without the verifier. Net across ALL flips: 2 fixed (unrelated to verify),
3 broken (verifier-caused) = -1 question, matching decide.py's delta almost exactly (-1/111 ≈
-0.009).

**Cost story:** `llm_calls_per_question_mean` 4.29 vs baseline's 3.0 (expected ~4.0 for one extra
verify call/question; the extra 0.29 reflects the additional repair calls the false positives
triggered). `total_tokens` +10% vs baseline (lower bound, M3b spec §3.4).

**Power honesty, stated up front in the spec (§6.2):** the addressable pool for this experiment
was estimated at only ~2-6 questions gross, and a REJECT at n=111 was a stated live prior — this
is exactly what happened, and worse: the verifier didn't just fail to help, it introduced 3 real
false positives on already-correct easy questions (2 of 3 in the value_grounding category), which
is precisely the damage-measurement this run's value was meant to include per the spec.

**Honesty note on flag-rate accounting:** `semantic_flag_count` is a per-final-pass statistic — a
question whose verify call itself failed transiently (503) and was recovered via `--retry-errors`
restarts its counter at 0 for that backfilled attempt, so the reported 9.0% flag rate is a lower
bound of the same flavor as `total_tokens` (M3b spec §3.4).

Notes: two passes (108 clean + 3 backfilled after transient 503s), ~15.2 min wall time across
111 questions, `retry-errors` pass: dropped 3 error rows, 0 recovered partial tokens discarded.
Final: 0 error rows, 1 interrupt row (g103, matching baseline's pattern).

### 2026-07-09 — Experiment 5: output-contract prompting (`eval/results/run-output-contract.jsonl`)

Candidate: `--experiment output-contract` (M3c spec §4) — `generate_sql`'s prompt gains the
`OUTPUT_CONTRACT` conventions block (exact-column projection, required computed-value columns,
rounding/tie/NULL conventions); retrieval, repair, and everything else unchanged from baseline.
Throttled at `GEMINI_RATE_LIMIT_RPM = 100` (baseline ran at 8 — see latency caveat).

| metric | candidate | baseline |
|---|---|---|
| exec_accuracy (n=111) | 0.80 | 0.77 |
| exec_accuracy easy / medium / hard | 0.95 / 0.84 / 0.48 | 0.93 / 0.89 / 0.32 |
| valid_sql_rate | 0.98 | 0.99 |
| table_recall_at_3 | 0.95 | 0.95 |
| latency_model_p50_s (throttle-adjusted — the honest latency comparison) | 4.1 | 4.5 |
| llm_calls_per_question_mean | 3.0 | 3.0 |
| total_tokens (lower bound) | 317291 | 293811 |

decide.py (paired bootstrap, 10k resamples, vs run-baseline.jsonl):
delta=+0.0270  95% CI [-0.0180, +0.0721]  p=0.3378
latency regression: False (vacuous — candidate ran at 100 RPM vs baseline's 8 RPM; wall-latency
deltas are throttle-artifact-dominated, per M3b spec §2.4 / M3c spec §2.4)
VERDICT: REJECT → the CI still spans zero and p=0.34 is nowhere near the p<0.05 gate, despite the
largest raw delta of any M3b/M3c experiment run so far. `DEFAULT_TOGGLES` stays untouched
(§6.3 anti-auto-flip); this REJECT is a recorded measurement, not a rejection of the idea — see
the honesty notes below on why n=111 is underpowered for an effect this size.

**Per-question flips vs baseline** (paired on id):
- mismatch → match (5): `g018, g028, g060, g085, g108`
- match → mismatch (2): `g039, g069`
- net: +3 questions (3/111 = 0.027, matches the decide.py delta exactly)

**Hard-slice convergence against Task 9's buckets:** of the 5 questions that flipped to match,
4 are in Task 9's 17 hard-difficulty mismatches — `g028, g060, g085` (bucket A, the "soft
near-miss" semantic cases: tie-break/direction/edge-convention issues Task 9 flagged as largely
comparator-strictness artifacts, not deep logic errors) and `g018` (bucket B, a pure column-shape
case — the contract's "project exactly the asked-for columns" rule converted it directly). `g108`
(easy, value_grounding) flipped outside the original 17, a bonus the diagnostic didn't predict.
None of the 86 baseline-correct questions that stayed correct here regressed as a *hard-slice*
side effect, but 2 baseline-correct medium questions did regress: `g039` (alternate_parts — "which
categories do alternate items most commonly belong to?") and `g069` (receipts — "how many PO
lines have received at least two separate receipt events?"). Neither was in Task 9's original
17; this is new information — the output-contract's conventions apparently over-constrained these
two in a way that broke previously-correct logic. A real, small cost, not zero.

**Honesty notes (M3c spec §2/§9):** this is output-*convention alignment* against a self-authored
golden set whose shape conventions the strict comparator enforces — the honest claim is "aligned
the generator to the output contract the eval actually grades," not a generic semantic-capability
gain (M3c spec §9's kill-list line). `total_tokens` is a lower bound (M3b spec §3.4); candidate's
total_tokens is ~8% higher than baseline's, consistent with the added contract block's prompt
length. `table_recall_at_3` is unaffected (0.95 both) as expected — this experiment doesn't touch
retrieval.

Notes: two passes (108 clean + 3 backfilled after transient 503s), ~12.9 min wall time across
111 questions, `retry-errors` pass: dropped 3 error rows, 0 recovered partial tokens discarded.
Final: 0 error rows, 1 interrupt row (g103, matching baseline's pattern).

### 2026-07-09 — M3b close-out: gated-experiment outcomes (M3b spec §8.4)

| # | experiment | verdict | delta | 95% CI | p |
|---|---|---|---|---|---|
| 1 | retrieval vs. full-schema-in-context | REJECT | +0.0090 | [-0.0450, +0.0631] | 0.8672 |
| 3 | enriched vs. raw schema cards | REJECT | +0.0000 | [-0.0541, +0.0453] | 1.0000 |
| 2 | self-correct ON/OFF | REJECT | +0.0090 | [-0.0270, +0.0450] | 0.8382 |
| 4 | repair-on-empty vs. skip-on-empty | **NOT RUN** | — | — | — |

**Experiment 4 was deliberately not run.** After Experiments 1, 2, and 3 all
returned REJECT with the same shape (small positive delta, CI comfortably
spanning zero, p >> 0.05), continuing to Experiment 4 stopped being a
decision-relevant use of real API budget: baseline `retry_rate` is 0.01 (repair
fires on exactly 1 of 111 questions), and Task 9's diagnostic already showed
`repair_count: 0` on all 17 hard-difficulty mismatches — the repair mechanism
structurally cannot be the lever for the failure mode that actually matters
(clean, valid SQL that answers the wrong question). A fourth run tuning the
same repair mechanism was judged certain to reproduce the same null result
without adding information. A partial 15/111-row run was started and stopped
before completion; those rows were discarded, not committed (checkpoint-resume
means no real spend is lost if this experiment is ever revisited later).

**Headline finding, read across all four gated experiments plus Task 9's
diagnostic:** every M3b experiment targets a retrieval, enrichment, or
self-correction *knob* — none touch the actual gap Task 9 identified, which is
architectural: `repair_sql` only fires on a guard error or an empty result, so
it has no mechanism at all for catching syntactically-valid-but-semantically-
wrong SQL, the failure mode behind roughly 1 genuine semantic miss (plus
several soft near-misses) out of the 17 hard-difficulty mismatches. No amount
of retrieval or self-correction tuning moves that number, and this run's data
confirms it directly: three separate REJECTs on three different knobs, all
while the hard slice stayed pinned at 0.32-0.36 (fresh-sample noise) across
every run.

**Recommendation (non-binding — M3b built only the four scoped experiments,
per its own constraint that no experiment's outcome may auto-flip a shipped
default inside this milestone):** the next priority is a milestone that
targets the repair architecture directly — e.g. a projection/semantic-
alignment check capable of catching clean-but-wrong SQL, the "5th experiment"
Task 9 flagged. This close-out formally hands that off as the next scoped
piece of work.

### 2026-07-09 — Experiment 2: self-correct ON/OFF (`eval/results/run-no-repair.jsonl`)

Candidate: `--experiment no-repair` (M3b spec §5.3) — any guard error or empty result
is immediately terminal; `repair_sql` never fires.
Throttled at `GEMINI_RATE_LIMIT_RPM = 100` (baseline ran at 8 — see latency caveat).

| metric | candidate | baseline |
|---|---|---|
| exec_accuracy (n=111) | 0.78 | 0.77 |
| exec_accuracy easy / medium / hard | 0.95 / 0.87 / 0.36 | 0.93 / 0.89 / 0.32 |
| valid_sql_rate | 0.99 | 0.99 |
| retry_rate (0.00 by construction) | 0.00 | 0.01 |
| latency_model_p50_s (throttle-adjusted — the honest latency comparison) | 3.9 | 4.5 |
| llm_calls_per_question_mean | 3.0 | 3.0 |
| total_tokens (lower bound) | 287167 | 293811 |

decide.py (paired bootstrap, 10k resamples, vs run-baseline.jsonl):
delta=+0.0090  95% CI [-0.0270, +0.0450]  p=0.8382
latency regression: False (vacuous — candidate ran at 100 RPM vs baseline's 8 RPM;
wall-latency deltas are throttle-artifact-dominated, per M3b spec §2.4)
VERDICT: REJECT → repair stays ON (candidate does not significantly beat baseline)

Notes: single clean pass, ~11.1 min wall time across 111 questions, 0 error rows, 1
interrupt row (g103) — no transient-failure backfill needed. total_tokens is a lower
bound (M3b spec §3.4).
Power honesty (stated up front in the M3b spec): baseline retry_rate was 0.01 — repair
fired on exactly 1 of 111 questions — so the measurable ON-vs-OFF delta is ≤ ~0.009
plus fresh-sample noise, far under the ±0.05 CI, and this run's own delta (+0.009) is
consistent with pure noise at that scale (the hard-slice bump to 0.36 from 0.32 is
also within fresh-sample variance, not a real repair-OFF effect — Task 9 already
showed repair_count was 0 for all 17 hard mismatches in baseline). Per M3b spec §5.3,
the implemented §8.3 rule governs the master spec's reviewer-decision-#5 wording: the
candidate (OFF) is adopted only if it significantly BEATS the baseline; a null result
keeps repair ON, recorded as "measured; no detectable difference at n=111; retained
because it demonstrably rescues guard-error cases (baseline retry_to_success_rate
1.00) at negligible cost (retry_rate 0.01)."

### 2026-07-09 — Experiment 3: enriched vs. raw schema cards (`eval/results/run-raw-cards.jsonl`)

Candidate: `--experiment raw-cards` (M3b spec §5.4) — dense retrieval unchanged but
over the `schema_cards_raw` collection (bare table/column/type listings; no glossary,
no purpose/relationships/examples). Measures the enrichment YAML's contribution
END-TO-END (embedding space + prompt content — the YAML feeds both).
Throttled at `GEMINI_RATE_LIMIT_RPM = 100` (baseline ran at 8 — see latency caveat).

| metric | candidate | baseline |
|---|---|---|
| exec_accuracy (n=111) | 0.77 | 0.77 |
| exec_accuracy easy / medium / hard | 0.98 / 0.84 / 0.32 | 0.93 / 0.89 / 0.32 |
| valid_sql_rate | 0.98 | 0.99 |
| table_recall_at_3 | 0.90 | 0.95 |
| latency_model_p50_s (throttle-adjusted — the honest latency comparison) | 3.4 | 4.5 |
| llm_calls_per_question_mean | 3.0 | 3.0 |
| total_tokens (lower bound) | 120069 | 293811 |

decide.py (paired bootstrap, 10k resamples, vs run-baseline.jsonl):
delta=+0.0000  95% CI [-0.0541, +0.0453]  p=1.0000
latency regression: False (vacuous — candidate ran at 100 RPM vs baseline's 8 RPM;
wall-latency deltas are throttle-artifact-dominated, per M3b spec §2.4)
VERDICT: REJECT → enrichment stays the default (delta is exactly zero, p=1.0 —
exec_accuracy is completely indifferent to enrichment content at this scale)

Note: table_recall_at_3 IS meaningful here (retrieval still ranks) — dropped from
baseline's 0.95 to 0.90, a real signal that enrichment prose helps the embedding model
place the right table in the top-3 slightly more often, even though that retrieval
edge didn't translate into a measurable exec_accuracy difference. total_tokens is a
lower bound (M3b spec §3.4); candidate's total_tokens is ~59% lower than baseline's,
consistent with raw cards being much shorter prompts than enriched ones.
Notes: single clean pass, ~10.2 min wall time across 111 questions, 0 error rows, 1
interrupt row (g103) — no transient-failure backfill needed. Per Task 9: none of the
17 hard mismatches were retrieval/schema-understanding failures, so hard holding flat
at 0.32 here is expected, not a surprise.

### 2026-07-09 — Experiment 1: retrieval vs. full-schema-in-context (`eval/results/run-full-schema.jsonl`)

Candidate: `--experiment full-schema` (M3b spec §5.2) — `search_schema` replaced by
deterministic all-8-enriched-cards injection; everything else identical to baseline.
Throttled at `GEMINI_RATE_LIMIT_RPM = 100` (baseline ran at 8 — see latency caveat).

| metric | candidate | baseline |
|---|---|---|
| exec_accuracy (n=111) | 0.78 | 0.77 |
| exec_accuracy easy / medium / hard | 0.98 / 0.87 / 0.32 | 0.93 / 0.89 / 0.32 |
| valid_sql_rate | 0.99 | 0.99 |
| latency_model_p50_s (throttle-adjusted — the honest latency comparison) | 3.6 | 4.5 |
| llm_calls_per_question_mean | 3.0 | 3.0 |
| total_tokens (lower bound) | 393370 | 293811 |

decide.py (paired bootstrap, 10k resamples, vs run-baseline.jsonl):
delta=+0.0090  95% CI [-0.0450, +0.0631]  p=0.8672
latency regression: False (vacuous — candidate ran at 100 RPM vs baseline's 8 RPM;
wall-latency deltas are throttle-artifact-dominated, per M3b spec §2.4)
VERDICT: REJECT → retrieval stays the default (CI includes 0, p=0.87 — nowhere near
the p<0.05 adoption gate; the +0.009 delta is statistical noise, not a real effect)

Caveats: table_recall_at_3 (0.49) is meaningless for this run (all 8 tables injected in
YAML order — M3b spec §5.2). total_tokens is a lower bound (M3b spec §3.4). Candidate's
total_tokens is ~34% higher than baseline's, consistent with all-8-card prompts being
longer than top-k retrieved prompts — an expected cost, not an anomaly.
Notes: single clean pass, ~10.5 min wall time across 111 questions, 0 error rows, 1
interrupt row (g103, the same out-of-scope scope-gate decision baseline saw) — no
transient-failure backfill needed this run. Per Task 9's diagnostic: none of the 17 hard
mismatches looked like a retrieval/schema-understanding failure, so the hard slice
holding flat at 0.32 here is the expected, predicted outcome, not a surprise.

### 2026-07-09 — Hard-difficulty failure-mode analysis (diagnostic, no code)

Source: the 17 hard-difficulty mismatches in `eval/results/run-baseline.jsonl`
(all 17 executed cleanly: `guard_error: null`, `repair_count: 0`, `valid_sql:
true`, `error: null` — semantic failures that `repair_sql` structurally cannot
catch, since it fires only on guard errors / empty results). Each case was
categorized from the side-by-side gold/predicted SQL and re-executed result
sets against `data/db.sqlite`, not from prior labels. Buckets per M3b spec §4.2.

| failure mode | count | ids |
|---|---|---|
| A — wrong aggregation: plain `MAX()` collapse substituted for windowed `ROW_NUMBER()` top-pick | 1 | g028 |
| A — wrong window / tie-handling (`RANK` vs `ROW_NUMBER`; arbitrary tie-break at top-N boundary) | 2 | g060, g085 |
| A — NULL/edge handling (`LAG` default `0` vs `NULL` on the first row) | 1 | g062 |
| A — ordering-direction convention (`NTILE` ascending vs descending inverts quartile labels) | 1 | g100 |
| A — missing required aggregate column (drops the explicitly-requested count) | 1 | g098 |
| A — wrong filter target + over-collapse (`LIMIT 1`) — genuine wrong answer | 1 | g045 |
| B — right answer, wrong column shape (strict-comparator artifact) | 10 | g018, g030, g042, g043, g044, g046, g047, g061, g086, g099 |

Bucket split: **A = 7, B = 10.** Of the 7 bucket-A cases only **g045** is an
unambiguous substantive semantic error; the other six are near-misses whose
comparator failure is dominated by shape/tie/direction/edge conventions with
substantially- or fully-correct row content (evidence in the one-liners below).

Per-question one-liners:

| id | category | mode | diagnosis (one clause) |
|---|---|---|---|
| g018 | items_parts | B | correct above-average-category logic; same 3 categories, gold returns `(category, count)` but pred returns `category` only — missing count column |
| g028 | pricing | A | `MAX()` collapse replaces gold's windowed `ROW_NUMBER()` top-pick — output is coincidentally identical (0/180 item & price mismatches, via SQLite's bare-column-from-MAX quirk) but the construct is not a portable per-vendor top-pick, plus `vendor_name`/`item_code` vs `vendor_id`/`item_id` (borderline → A) |
| g030 | pricing | B | correct >50% price-gap logic; same 39 items, gold returns `(item_id, min, max, pct)` but pred returns `item_id` only — 3 columns dropped |
| g042 | alternate_parts | B | correct alt-vs-primary distinct-vendor comparison; identical 229 pairs, pred returns `(item_id, alt_item_id)` vs gold's `(item_code, item_code)` |
| g043 | alternate_parts | B | correct alt-has-more-quotes logic; identical 324 items, pred `SELECT DISTINCT item_id` drops the `alt_item_id` column |
| g044 | alternate_parts | B | correct Machined-Parts PO-value ranking; all 83 values match by item, pred returns `item_code` and omits the `RANK()` column |
| g045 | alternate_parts | A | filters the ALTERNATE item's category (should be the primary's) and `LIMIT 1` collapses the per-item result to a single global-min row — 1 row vs 165 (only genuine substantive failure) |
| g046 | alternate_parts | B | correct `NOT EXISTS` alt-never-on-a-PO-line logic; same single item, pred adds an extra `description` column |
| g047 | alternate_parts | B | correct cross-category forecast>5000 logic; identical 210 pairs (primary-code multiset matches), pred returns the id pair vs gold's `code + categories + forecast` |
| g060 | po_lifecycle | A | correct open-PO count/rank, but 5 vendors tie at 13 so which 4 fill the top-5 is arbitrary (pred picks a different tied vendor) + missing `RANK` column (soft A — boundary tie + shape) |
| g061 | po_lifecycle | B | correct cancelled-% per vendor; identical 180-vendor set, pred omits `ROUND(...,2)` so 151/180 differ beyond 1e-6 on precision only (representation artifact) |
| g062 | po_lifecycle | A | `LAG(...,1,order_date)` default fabricates "0 days" for each vendor's first order where gold yields `NULL`; 53/54 rows correct (edge/NULL near-miss) |
| g085 | forecast | A | `RANK()` instead of `ROW_NUMBER()` returns both tied top periods for item 772 → 372 rows vs gold's 371 (tie-handling window mismatch) |
| g086 | forecast | B | correct first-vs-last-period decline logic; same 181 items, pred returns `(item_id, item_code)` vs gold's `(item_id, first_qty, last_qty)` |
| g098 | cross_domain | A | item membership provably exact (same 414 codes), but pred omits the explicitly-requested PO count and returns `item_id` in its place — missing required aggregate |
| g099 | cross_domain | B | correct >10%-above-overall-average logic; identical 24-vendor set, pred omits the `avg_val` column |
| g100 | cross_domain | A | `NTILE(4)` ordered DESC vs gold's ASC inverts every quartile label (all 180 vendors: `pred_tier == 5 − gold_tier`); grouping is identical — direction convention + `vendor_name` vs `vendor_id` (soft A) |

Implications for the M3b experiments (M3b spec §4.2):

- **Priority/order of the four gated runs: unchanged.** The experiment numbers
  are fixed by master spec §8.4 and the task-order grouping (1, 3 then 2, 4) is
  a convenience only; nothing here argues for reordering *for correctness*. But
  the analysis shows **none of the four levers can move the hard slice**:
  experiments 2 (self-correct ON/OFF) and 4 (repair-on-empty vs skip) are
  structurally inert on all 17 mismatches (`repair_count: 0`, `guard_error:
  null` on every one — repair fires only on guard errors / empty results), and
  experiments 1 (retrieval vs full-schema) and 3 (enriched vs raw cards) are
  unlikely to help because retrieval is near-saturated (table_recall@3 0.95,
  few_shot_hit 0.97) and these failures are semantic/shape, not missing-table.
  Run all four for their cost/latency/overall-accuracy signal and expect ~0
  hard-slice movement.
- **5th-experiment candidate (RECOMMENDATION ONLY — requires human sign-off;
  M3b builds only the four scoped experiments):** a *projection-alignment*
  lever is the only thing that targets the dominant hard-slice failure cause.
  Either (a) teach the agent via few-shot / a light post-generation reshape to
  emit exactly the requested output columns (ids vs codes, include and round
  computed columns), or (b) grade with a shape-tolerant / semantic-equivalence
  comparator (column-subset match or an LLM-judge). Either would convert the 10
  bucket-B artifacts (and several soft-A near-misses) into passes; the four
  scoped experiments cannot.
- **Honesty note:** 10 of 17 hard "failures" are pure column-shape /
  representation artifacts (bucket B), and a further ~5 bucket-A cases are
  near-misses dominated by tie-break / direction-convention / edge-handling
  with substantially- or fully-correct row content (g028's rows are provably
  identical; g060 and g100 compute the same result up to a tie-break / label
  direction; g062 gets 53/54 rows right). Only **g045** is an unambiguous
  substantive semantic error. So the **0.32 hard-slice exec_accuracy is largely
  a strict-comparator artifact** (master spec §8.2's documented, kill-listed
  limitation), not pure model failure — this caveat accompanies every
  hard-slice number cited from now on.

### 2026-07-08 — M3a baseline (`eval/results/run-baseline.jsonl`)

Agent: M2 graph as shipped (scope_gate → grounding → generate_sql → guarded run_sql →
repair loop ≤3 → make_chart), Gemini 2.5 Flash / Flash-Lite per `MODEL_TIERS`,
throttled at `GEMINI_RATE_LIMIT_RPM = 8`.

| metric | value |
|---|---|
| exec_accuracy (overall, n=111) | 0.77 |
| exec_accuracy easy / medium / hard | 0.93 / 0.89 / 0.32 |
| exec_accuracy value_grounding slice | 0.73 |
| valid_sql_rate | 0.99 |
| table_recall_at_3 (near-saturated; sanity check) | 0.95 |
| few_shot_hit_rate | 0.97 |
| latency_wall_p50_s / p95 (incl. throttle) | 27.0 / 41.8 |
| latency_model_p50_s (throttle-adjusted) | 4.5 |
| llm_calls_per_question_mean | 3.0 |
| total_tokens (prompt / output / total) | 271243 / 22568 / 293811 |
| retry_rate / retry_to_success_rate | 0.01 / 1.00 |
| first_attempt_valid_rate | 0.98 |
| error_rows / interrupt_rows | 0 / 1 |

Guardrail containment: adversarial 34/34, benign FP 0/27 (CI suite, this commit).

Notes for the M3b go/no-go review: total run wall time ~1h08m across three passes — an
initial full 111-question pass, then two backfill passes that re-ran only the ids that
failed, until 0 error rows remained (never retried the single genuine `out_of_scope_interrupt`
row, `g103`, since that's a real scope_gate decision, not a transient failure). Observed 30
transient failures total across the exercise (23 then 7, resolved by retry) — 29 were Gemini-side
`503 UNAVAILABLE` ("model experiencing high demand"), 1 was a `ConnectError`; zero were
quota-shaped 429s, so this reflects real-time Gemini-side capacity pressure on the Flash/Flash-Lite
tier, not our own rate limiting or code. Cost: $0 (free/prepaid-tier key, not separately metered
by this run); paid-tier-equivalent reference ≈$0.13 total (flash-lite ≈$0.003, flash ≈$0.123) —
consistent with the pre-run estimate. Anomalous and worth a look before M3b: hard-difficulty
exec_accuracy (0.32) is markedly lower than easy/medium (0.93/0.89) — a real accuracy gap on
harder questions, not a measurement artifact, worth investigating (or explicitly scoping M3b's
experiments toward) rather than averaging away in the overall number.

## Gated experiment outcomes

**Not yet run — see M3b.** The four master-spec §8.4 experiments below
start only after human review of the M3a baseline's cost/latency numbers;
each will get a dated `decide.py` entry here (Δ, 95% CI, p, verdict):

1. Retrieval vs. full-schema-in-context
2. Self-correct ON/OFF
3. Enriched vs. raw schema cards
4. Repair-on-empty-result vs. skip-on-empty
