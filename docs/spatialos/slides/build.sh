#!/usr/bin/env bash
# Builds the deck and the report. TeX engine: tectonic, kept off the root disk (one static binary, no TeX installation).
set -euo pipefail
cd "$(dirname "$0")"
T=${TECTONIC_HOME:-/mnt/es3/Nvidia_Omniverse/tectonic}
export TECTONIC_CACHE_DIR=$T/cache
(cd ../../.. && uv run python docs/spatialos/slides/numbers.py)
if [ "${1:-}" = figs ]; then
  (cd ../../.. && uv run python docs/spatialos/slides/figs/plots.py > /dev/null)
  (cd figs && for f in *.tex; do [ "$f" = figstyle.tex ] || "$T/tectonic" "$f"; done)
fi
for f in deck report; do "$T/tectonic" "$f.tex"; done
mv deck.pdf spatialos-slides.pdf
mv report.pdf spatialos-report.pdf
(cd ../../.. && uv run python docs/spatialos/slides/terms.py)
