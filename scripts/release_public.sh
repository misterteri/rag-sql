#!/usr/bin/env bash
# Private rag-sql-dev main -> curated orphan `public` branch -> public repo
# github.com/misterteri/rag-sql (design doc
# docs/superpowers/specs/2026-07-11-hf-space-deployment-design.md §7).
# The public repo is a curated EXPORT (Copybara-in-miniature); this script is
# the only path content takes to public. Aborts on any scrub-gate hit.
#
# One-time setup:
#   1. create an EMPTY GitHub repo misterteri/rag-sql (no README/license)
#   2. git remote add public-origin git@github.com:misterteri/rag-sql.git
# Releasing is a manual, deliberate, occasional action -- never CI-wired.
# rag-sql-dev is the permanent private home; it is never retired.
set -euo pipefail
cd "$(dirname "$0")/.."

PYBIN="${PYBIN:-.venv/bin/python}"
EXPORT_DIR="$(mktemp -d)"
trap 'rm -rf "$EXPORT_DIR"' EXIT

echo "== preflight =="
[[ -z "$(git status --porcelain)" ]] || { echo "ABORT: working tree not clean"; exit 1; }
"$PYBIN" -m pytest tests/ -q || { echo "ABORT: tests failing"; exit 1; }

echo "== build curated tree (the private-content exclude list) =="
git archive HEAD | tar -x -C "$EXPORT_DIR"
(
  cd "$EXPORT_DIR"
  # git archive carries tracked files only, so several of these are
  # defensive no-ops (belt-and-suspenders, same as rag-epub's list).
  rm -rf CLAUDE.md docs/superpowers docs/research docs/reproduction-guide.md \
         .claude .remember .superpowers eval/logs logs tmp
)

echo "== build the committed DB artifact (deterministic, seeded) =="
"$PYBIN" -m data.generate_db "$EXPORT_DIR/data/db.sqlite"

echo "== scrub gates =="
# -I skips binaries everywhere: data/db.sqlite was just built into the export, and a
# synthetic-data byte coincidence must never abort a release with "Binary file matches"
# (nor can grepping a 3MB binary for usernames prove anything).
fail=0
grep -rniI "marce" "$EXPORT_DIR" --exclude=release_public.sh && { echo "GATE HIT: marce"; fail=1; }
grep -rniI "mgilbertt" "$EXPORT_DIR" --exclude=release_public.sh && { echo "GATE HIT: mgilbertt"; fail=1; }
grep -rniI "gilbert" "$EXPORT_DIR" --exclude=release_public.sh && { echo "GATE HIT: gilbert"; fail=1; }
grep -rniI "gemtek" "$EXPORT_DIR" --exclude=release_public.sh && { echo "GATE HIT: gemtek"; fail=1; }
grep -rnI "rag-sql-work" "$EXPORT_DIR" --exclude=release_public.sh && { echo "GATE HIT: rag-sql-work"; fail=1; }
grep -rnIE "/home/[a-zA-Z0-9_.-]+" "$EXPORT_DIR" --exclude=release_public.sh && { echo "GATE HIT: absolute /home/ path"; fail=1; }
grep -rnI "/mnt/c/Users" "$EXPORT_DIR" --exclude=release_public.sh && { echo "GATE HIT: /mnt/c/Users path"; fail=1; }
# [[:space:]] (POSIX), not \s (GNU-only): the exemption must not silently stop matching
# under a non-GNU grep and false-abort on the legitimate ubuntu-latest workflow line.
grep -rnI -e "-latest" "$EXPORT_DIR" \
  | grep -vE '^[^:]*/scripts/release_public\.sh:' \
  | grep -vE '^[^:]*/eval/RESULTS\.md:' \
  | grep -vE '^[^:]*/docs/METHODOLOGY\.md:' \
  | grep -vE '^[^:]*/\.github/workflows/[^:]*:[0-9]+:[[:space:]]*runs-on:[[:space:]]*ubuntu-latest[[:space:]]*$' \
  && { echo "GATE HIT: -latest model id"; fail=1; }
grep -rnIE "AIza[0-9A-Za-z_-]{30,}" "$EXPORT_DIR" --exclude=release_public.sh && { echo "GATE HIT: API key material"; fail=1; }
[[ "$fail" == 0 ]] || { echo "ABORT: scrub gate(s) hit — nothing pushed"; exit 1; }
echo "scrub clean"

echo "== commit to orphan public branch =="
git worktree remove --force /tmp/rag-sql-public 2>/dev/null || true
if git show-ref --verify --quiet refs/heads/public; then
  git worktree add /tmp/rag-sql-public public
else
  git worktree add --detach /tmp/rag-sql-public
  git -C /tmp/rag-sql-public checkout --orphan public
fi
(
  cd /tmp/rag-sql-public
  git rm -rfq . 2>/dev/null || true
  cp -a "$EXPORT_DIR"/. .
  git add -A
  # db.sqlite is gitignored in the dev repo; the public export ships it as a
  # committed artifact (rag-epub's `git add -f epub/` move).
  [ -f data/db.sqlite ] && git add -f data/db.sqlite
  if git diff --cached --quiet; then
    echo "nothing new to release"
  else
    git commit -m "release: curated public export $(date +%Y-%m-%d)"
    if git push public-origin public:main; then
      echo "pushed to public repo"
    else
      echo "PUSH FAILED: remote 'public-origin' not configured yet."
    fi
  fi
)
git worktree remove --force /tmp/rag-sql-public
