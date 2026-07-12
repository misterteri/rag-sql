"""Single source of truth for every Phase-2 tunable (spec §13.5)."""

from __future__ import annotations

from dataclasses import dataclass

# Hard step cap (LangGraph's own recursion_limit) -- spec §13.5 point 1.
# Budget: the repair-exhausted trajectory (scope_gate -> search_schema ->
# lookup_column_values -> generate_sql -> [run_sql -> repair_sql] x3 ->
# run_sql) is 11 supersteps on its own; a clarify round-trip before it adds
# a few more via the Command(resume=...) resume. 20 covers that worst case
# plus margin while still acting as a real ceiling.
RECURSION_LIMIT = 20

# M3c (spec §5.4): recursion_limit for verify-ON invocations ONLY. The
# verify-ON worst-case trajectory (scope_gate -> search_schema ->
# lookup_column_values -> generate_sql -> [run_sql -> verify_result ->
# repair_sql] x3 -> run_sql -> verify_result -> make_chart) is 16
# supersteps -- it still fits under RECURSION_LIMIT's 20, but with only
# ~4 supersteps of clarify-round-trip margin where the M2 derivation
# reserved ~9. The shipped default above stays untouched (anti-auto-flip,
# M3c spec §6.3); run_agent selects this constant iff
# toggles.verify_result is true.
VERIFY_RECURSION_LIMIT = 25

# M4 (spec §5.7): recursion_limit for dual-candidate invocations ONLY. The
# dual-ON worst-case trajectory (scope_gate -> search_schema ->
# lookup_column_values -> generate_sql -> [run_sql -> repair_sql] x3 ->
# run_sql -> plan_first_sql -> run_sql_b -> compare_candidates ->
# tiebreak_sql -> run_sql_tb -> resolve_candidates -> make_chart) is 18
# supersteps -- it fits under RECURSION_LIMIT's 20 with almost no
# clarify-round-trip margin. The shipped default stays untouched
# (anti-auto-flip, M4 spec §7.4); run_agent selects this constant iff
# toggles.dual_candidate is true. Dual wins over VERIFY_RECURSION_LIMIT
# if both toggles are ever set -- an unsanctioned combination in which
# routing makes verify_result unreachable anyway (M4 spec §5.7).
DUAL_RECURSION_LIMIT = 30

# Human-confirmed redo loop (design doc 2026-07-09-hitl-redo-loop-design.md
# §5): recursion_limit is a per-invoke() budget that RESETS on every
# Command(resume=...) call (verified directly against the installed
# LangGraph version -- a pause/resume does not accumulate against one
# running total across the whole session). So this constant only needs
# to cover the longest SINGLE un-paused segment, not the whole redo
# session's total step count: pick_paraphrase's resume -> a full
# repair-exhausted attempt -> confirm_answer's pause is ~14 supersteps,
# comfortably under even the baseline RECURSION_LIMIT=20. 50 is
# deliberately generous headroom, not a tightly-derived worst case --
# this constant is NOT what bounds the outer redo loop. REDO_RETRY_CAP
# is the SOLE termination guard for how many times a session can redo;
# do not rely on this limit for that job. The shipped default stays
# untouched (anti-auto-flip); run_agent selects this constant iff
# toggles.hitl_redo is true.
REDO_RECURSION_LIMIT = 50

# Bounded outer-loop retry counter for the redo mechanism -- separate
# budget from REPAIR_RETRY_CAP (which governs SQL-level self-correction
# WITHIN one question attempt, and resets on every redo -- design doc
# §2.4). Generous enough for a real back-and-forth; bounded so a confused
# session can't loop forever spending real API calls on every "wrong."
REDO_RETRY_CAP = 2

# Bounded self-heal retry counter -- spec §13.5 point 1.
REPAIR_RETRY_CAP = 3

# Wall-clock safety net around the whole graph invocation -- spec §13.5
# point 2. A step cap alone doesn't bound latency; this does, independent
# of LangGraph's own recursion_limit.
# M3b re-derivation (M3b spec §2.3): at GEMINI_RATE_LIMIT_RPM = 100 the
# throttle floor on the worst-case 6-call trajectory is only 3.6s (it was
# 45s at 8 RPM, which forced M3a's 45->90 bump). 90.0 STAYS anyway,
# because the quota BACKOFF still needs the headroom: one 429-shaped call
# can legitimately spend 5+10+20 = 35s in backoff sleeps plus up to 4
# attempts of model time, putting the worst case at ~50-70s. Reverting to
# 45.0 would re-introduce a by-construction timeout on a legitimate
# quota-recovery trajectory -- the exact bug class the M3a bump fixed.
# M3c re-check (M3c spec §5.4): the verify-ON worst case is 10 LLM calls
# (scope, generate, 4x verify, 3x repair, chart) -> 6s throttle floor at
# 100 RPM + ~15-30s model time + one fully-backed-off 429 call (35s)
# ~= 60-75s. Still under 90.0; no change.
# M4 re-check (M4 spec §5.7): the dual-ON worst case is 8 LLM calls
# (scope, generate, 3x repair, plan_first, tiebreak, chart) -> 4.8s
# throttle floor at 100 RPM + ~12-25s model time + one fully-backed-off
# 429 call (35s) ~= 55-70s. Still under 90.0; no change.
# Retry-schedule re-check (agent/llm.py's _RETRY_BACKOFF_S bumped from 3
# tiers/4 attempts to 9 tiers/10 attempts, to ride out real Gemini
# backend flakiness observed 2026-07-11 instead of failing on the first
# transient error): a single fully-exhausted call's backoff is now up to
# 215s, which exceeds even EVAL_MAX_EXECUTION_TIME (eval/run_eval.py,
# 180.0) on its own. 90.0 STAYS UNCHANGED anyway -- AgentTimeoutError
# remains the outer safety net regardless of how many retry tiers sit
# beneath it: a persistently-failing call was always eventually going to
# surface as a failure, either by exhausting retries or by hitting this
# timeout first (the same accepted orphan-thread trade-off as the
# GEMINI_RATE_LIMIT_RPM comment's M3a §6.2 note, not a new one). The
# extra tiers exist for callers with no such wrapper: the manual
# interactive scripts (agent/manual_live_smoke.py,
# agent/manual_hitl_redo_smoke.py) call graph.invoke() directly rather
# than through run_agent(), so they get the full, uncapped benefit of all
# 10 attempts riding out a busy period instead of dying on the first one.
MAX_EXECUTION_TIME = 90.0

# M4 exp 8 (spec §6): thinking budget applied to plan_first_sql AND
# tiebreak_sql (they share the generation path) iff toggles.plan_thinking.
# A judgment call inside the research memo's "small-to-moderate" guidance
# (no SQL-specific evidence exists; adjacent function-calling evidence says
# LARGE budgets on structured calls actively hurt; Flash's ceiling ~24k).
# Every other node stays at thinking budget 0 -- including generate_sql,
# so the direct candidate remains byte-for-byte today's path in every arm.
PLAN_THINKING_BUDGET = 512

# Dense-retrieval top-k for the two grounding tools.
SEARCH_SCHEMA_TOP_K = 5
VALUE_LOOKUP_TOP_K = 5

# Per-node Gemini model tiering -- spec §13.5 point 3. search_schema and
# lookup_column_values are non-LLM dense retrieval (§13.7) and have no
# entry here; avoid Pro (~5 RPM / 50 RPD free) everywhere.
MODEL_TIERS = {
    "scope_gate": "gemini-2.5-flash-lite",
    "generate_sql": "gemini-2.5-flash",
    "repair_sql": "gemini-2.5-flash",
    "make_chart": "gemini-2.5-flash",
    # M3c exp 6 (M3c spec §5.1): judging SQL-vs-question alignment is
    # generation-difficulty reasoning, not scope_gate-style topic triage
    # -- Flash, not Flash-Lite.
    "verify_result": "gemini-2.5-flash",
    # M4 exp 7 (M4 spec §4.1): plan derivation + SQL is generation-difficulty
    # work -- Flash, same tier as generate_sql. tiebreak_sql is the same
    # generator, fresh-sampled (spec §5.4).
    "plan_first_sql": "gemini-2.5-flash",
    "tiebreak_sql": "gemini-2.5-flash",
    # Human-confirmed redo loop (design doc §2.3): restating a question in
    # plain English is scope_gate-tier triage work, not generate_sql-tier
    # SQL authoring -- Flash-Lite, same tier as scope_gate.
    "generate_paraphrases": "gemini-2.5-flash-lite",
    # HITL hard sweep (design doc 2026-07-11-hitl-hard-sweep-design.md
    # §2.3): gloss_answer restates what a query literally computes, in
    # plain English -- triage-tier work, same reasoning as scope_gate and
    # generate_paraphrases. NOT a graph node: it lives in
    # agent/manual_hitl_shared.py, outside AgentState, and records no
    # llm_calls telemetry (see that module) -- this entry exists so the
    # model CHOICE stays in the single source of truth.
    "gloss_answer": "gemini-2.5-flash-lite",
}

# M3b re-derivation (M3b spec §2.2) -- replaces M3a's blind 8-RPM guess.
# REAL account limits, confirmed from the AI Studio dashboard 2026-07-09:
# Gemini 2.5 Flash 1000 RPM, Flash-Lite 4000 RPM. Flash binds (3 of the 4
# calling nodes use it), so the shared constant is derived from Flash:
# 100 RPM = a full order of magnitude of headroom under the 1000-RPM
# ceiling. The eval is single-process and sequential, so 100 RPM is a hard
# upper bound on sustained rate (observed effective rate ~25-30 RPM once
# ~1.5s/call real model latency is added); the known orphan-thread overlap
# after an AgentTimeoutError (M3a spec §6.2, accepted) at worst briefly
# doubles the instantaneous rate to ~200 RPM -- still 5x under. Still ONE
# shared constant across both tiers: a separate Flash-Lite constant would
# save ~0.45s per question (~50s per full run) at the cost of a per-model
# throttle map -- rejected, same simplicity call as M3a's rejection of a
# token bucket.
GEMINI_RATE_LIMIT_RPM = 100


# M3b (spec §5.1) + M3c (spec §4/§5) + M4 (spec §4-§6) + human-confirmed
# redo (design doc 2026-07-09-hitl-redo-loop-design.md): gated-experiment
# variant switches. EVERY default is the shipped baseline behavior -- a
# caller that never mentions toggles gets a byte-for-byte identical graph
# (the whole pre-existing test suite is the executable proof). One toggle
# per experiment run; the ONLY sanctioned combinations are
# output_contract + verify_result (M3c spec §6.1) and
# dual_candidate + plan_thinking (M4 spec §6.1), each run only on explicit
# human decision after the single-lever verdict exists.
# dual_candidate + verify_result is unsanctioned: routing sends clean
# results to the dual tail first, making verify_result unreachable.
# hitl_redo is not sanctioned in combination with anything else this trial
# (design doc §1) -- not tested, not run, not claimed to work combined.
@dataclass(frozen=True)
class ExperimentToggles:
    full_schema_context: bool = False  # exp 1: bypass retrieval, inject all 8 enriched cards
    repair_enabled: bool = True        # exp 2: False = any guard error / empty result is terminal
    raw_schema_cards: bool = False     # exp 3: retrieve from the schema_cards_raw collection
    repair_on_empty: bool = True       # exp 4: False = clean empty result is terminal
                                       #        (a REAL guard error still repairs)
    output_contract: bool = False      # exp 5: append OUTPUT_CONTRACT to generate_sql's prompt
    verify_result: bool = False        # exp 6: post-execution semantic-alignment check node
    dual_candidate: bool = False       # exp 7: plan-first second candidate + execution-agreement
                                       #        selection (M4 spec §4-§5)
    plan_thinking: bool = False        # exp 8: PLAN_THINKING_BUDGET on plan_first/tiebreak calls
                                       #        (meaningful only with dual_candidate=True)
    hitl_redo: bool = False            # exp 9: human-confirmed redo loop -- pause after the
                                       #        answer, paraphrase + re-ask on "wrong"
                                       #        (design doc 2026-07-09-hitl-redo-loop-design.md)


DEFAULT_TOGGLES = ExperimentToggles()
