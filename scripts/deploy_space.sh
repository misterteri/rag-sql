#!/usr/bin/env bash
# Public repo clone -> HF Space misterteri/rag-sql (design doc
# docs/superpowers/specs/2026-07-11-hf-space-deployment-design.md §8).
#
# Run this from a clone of the PUBLIC repo (github.com/misterteri/rag-sql),
# never from rag-sql-dev: "the public repository is the only thing the
# hosted demo deploys from." Mechanism: manual huggingface_hub upload --
# the same mechanism rag-epub's Space history shows ("Upload ... with
# huggingface_hub"), formalized into one repeatable command.
#
# One-time setup:
#   pip install "huggingface_hub[cli]" && hf auth login
#   pip install -r requirements.txt   # wiring_check.py imports agent.graph -- PYBIN
#                                      # needs the full dev dependency set, not just
#                                      # huggingface_hub, or the pre-upload gate below
#                                      # fails on an ImportError before it even runs
#   create the Space misterteri/rag-sql (SDK: Gradio) in the HF UI -- hardware
#   tier (CPU Basic or a paid tier) is a Space Settings choice, independent of
#   this script; see CLAUDE.md's release/deploy runbook for the free-CPU-Basic
#   single-slot contention note if running more than one Gradio Space on the
#   free tier
#   set the Space secret GEMINI_API_KEY in the HF UI
set -euo pipefail
cd "$(dirname "$0")/.."

SPACE_ID="${SPACE_ID:-misterteri/rag-sql}"
PYBIN="${PYBIN:-python3}"
STAGING="$(mktemp -d)"
trap 'rm -rf "$STAGING"' EXIT

echo "== assemble staging tree (space/ flattened to root + runtime import closure) =="
cp space/README.md space/app.py space/demo_guard.py space/build_space_index.py \
   space/wiring_check.py space/requirements.txt "$STAGING/"
cp -r agent guard pipeline "$STAGING/"
# The manual HITL/live-smoke scripts are supervised-session tooling: never imported at
# Space runtime, and they reference eval/run_eval + golden.jsonl, which don't ship here.
rm -f "$STAGING"/agent/manual_*.py
mkdir -p "$STAGING/index" "$STAGING/data" "$STAGING/eval"
cp index/*.py "$STAGING/index/"
cp eval/__init__.py eval/exec_accuracy.py "$STAGING/eval/"   # compare_candidates imports it
cp data/__init__.py data/db.sqlite data/schema_enrichment.yaml \
   data/few_shot_examples.yaml "$STAGING/data/"
find "$STAGING" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true

echo "== wiring check (no LLM, no key) =="
( cd "$STAGING" && "$PYBIN" wiring_check.py ) || { echo "ABORT: wiring check failed — nothing uploaded"; exit 1; }
rm -rf "$STAGING/index/chroma_db"   # built by the check; the Space rebuilds at startup

echo "== upload to $SPACE_ID =="
hf upload "$SPACE_ID" "$STAGING" . --repo-type=space --commit-message "deploy: $(date +%Y-%m-%d)"
echo "deployed — watch the Space build logs, then run the live smoke (plan Task 9)."
