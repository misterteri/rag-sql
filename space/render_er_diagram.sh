#!/usr/bin/env bash
# Dev-time only: re-render space/assets/schema_er.svg from schema_er.mmd.
# The SVG is COMMITTED — neither the Space nor CI ever runs this script
# (design doc 2026-07-12-space-ux-polish-design.md §6: no runtime Mermaid,
# no CDN, no Node on the Space). Re-run only when the schema changes.
#
# Plain path: `npx` downloads mermaid-cli and puppeteer fetches its own
# Chromium. On machines where that download is blocked (true on this dev
# machine), set MERMAID_CHROME to any local Chromium binary, e.g.:
#   MERMAID_CHROME="$(ls -d ~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome | head -1)" \
#     bash space/render_er_diagram.sh
set -euo pipefail
cd "$(dirname "$0")"

MMDC_PKG="@mermaid-js/mermaid-cli@11"
RENDER_ARGS=(-i assets/schema_er.mmd -o assets/schema_er.svg -t neutral -b white)

if [[ -n "${MERMAID_CHROME:-}" ]]; then
  [[ -x "$MERMAID_CHROME" ]] || { echo "MERMAID_CHROME is not executable: $MERMAID_CHROME" >&2; exit 1; }
  WORK="$(mktemp -d)"
  trap 'rm -rf "$WORK"' EXIT
  (cd "$WORK" && PUPPETEER_SKIP_DOWNLOAD=1 \
    npm install --no-fund --no-audit --loglevel=error "$MMDC_PKG")
  printf '{"executablePath": "%s", "args": ["--no-sandbox"]}\n' \
    "$MERMAID_CHROME" > "$WORK/puppeteer.json"
  "$WORK/node_modules/.bin/mmdc" -p "$WORK/puppeteer.json" "${RENDER_ARGS[@]}"
else
  npx -y "$MMDC_PKG" "${RENDER_ARGS[@]}"
fi
echo "rendered space/assets/schema_er.svg"
