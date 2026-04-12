#!/usr/bin/env bash
# Build docs/Phase2_TrackA_Report.pdf using pandoc (requires pdflatex or xelatex).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MD="$ROOT/docs/Phase2_TrackA_Report.md"
OUT="$ROOT/docs/Phase2_TrackA_Report.pdf"

if ! command -v pandoc >/dev/null 2>&1; then
  echo "pandoc not found. Install: brew install pandoc"
  echo "See docs/build_phase2_pdf.md for alternatives (VS Code Markdown PDF, print to PDF)."
  exit 1
fi

ENGINE=""
for e in pdflatex xelatex lualatex; do
  if command -v "$e" >/dev/null 2>&1; then
    ENGINE="$e"
    break
  fi
done

HTML_OUT="${OUT%.pdf}.html"

if [[ -z "$ENGINE" ]]; then
  echo "No LaTeX PDF engine (pdflatex/xelatex/lualatex) found — building standalone HTML instead."
  pandoc "$MD" -o "$HTML_OUT" --standalone --toc --metadata title="AeroMind Phase 2 (Track A)" -f markdown -t html5
  echo "Wrote $HTML_OUT"
  echo "Open in a browser → Print → Save as PDF. Or: brew install --cask basictex && re-run this script for direct PDF."
  exit 0
fi

pandoc "$MD" -o "$OUT" \
  --pdf-engine="$ENGINE" \
  -V geometry:margin=1in \
  -V fontsize=11pt \
  --toc \
  -f markdown \
  -t pdf

echo "Wrote $OUT"
