#!/usr/bin/env bash
# Builds the deck and the report; `build.sh os`, `build.sh aios` or `build.sh design` builds only spatialos-os.pdf, spatialos-aios.pdf or spatialos-design.pdf. TeX engine: tectonic, kept off the root disk (one static binary, no TeX installation).
set -euo pipefail
cd "$(dirname "$0")"
T=${TECTONIC_HOME:-/mnt/es3/Nvidia_Omniverse/tectonic}
export TECTONIC_CACHE_DIR=$T/cache
if [ "${1:-}" = os ]; then   # only the deck os.tex and its figures
  (cd figs && for f in os-*.tex; do "$T/tectonic" "$f"; done)
  "$T/tectonic" os.tex
  mv os.pdf spatialos-os.pdf
  exit
fi
if [ "${1:-}" = aios ]; then   # only the deck aios.tex and its figures
  (cd figs && for f in aios-*.tex; do "$T/tectonic" "$f"; done)
  "$T/tectonic" aios.tex
  mv aios.pdf spatialos-aios.pdf
  exit
fi
if [ "${1:-}" = design ]; then   # only the deck design.tex and its figures
  (cd figs && for f in design-*.tex; do "$T/tectonic" "$f"; done)
  "$T/tectonic" design.tex
  mv design.pdf spatialos-design.pdf
  exit
fi
(cd ../../.. && uv run python docs/spatialos/slides/numbers.py)
if [ "${1:-}" = figs ]; then
  (cd ../../.. && uv run python docs/spatialos/slides/figs/plots.py > /dev/null)
  (cd figs && for f in *.tex; do [ "$f" = figstyle.tex ] || "$T/tectonic" "$f"; done)
fi
for f in deck report; do "$T/tectonic" "$f.tex"; done
mv deck.pdf spatialos-slides.pdf
mv report.pdf spatialos-report.pdf
(cd ../../.. && uv run python docs/spatialos/slides/terms.py)
