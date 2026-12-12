#!/usr/bin/env bash
# End to end on Kit through the Python API (valdrada_omni/check_stream_e2e.py), behind the Kit lock.
#
#   tools/usd/omniverse/spikes/run_stream_e2e.sh                  # starts the core at Times Square + the renderer with --stream
#   tools/usd/omniverse/spikes/run_stream_e2e.sh --no-launch      # the stack is already up (run_omniverse.py --stream)
#   tools/usd/omniverse/spikes/run_stream_e2e.sh --places times,lower --keep
#
# Waits for /tmp/valdrada-kit.lock, then refuses (exit 2) when a Kit process or under 8 GiB of GPU memory is found
# (run_omniverse.py checks both again). Extra arguments go to check_stream_e2e.py.
set -euo pipefail

REPO="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../../.." && pwd)"
LOCK=/tmp/valdrada-kit.lock

if [[ -z "${VALDRADA_KIT_LOCKED:-}" ]]; then
  exec /usr/bin/flock "$LOCK" env VALDRADA_KIT_LOCKED=1 "$0" "$@"
fi
for f in out/usd_full/scene_full.usda out/usd_full/meta; do
  [[ -e "$REPO/$f" ]] || { echo "run_stream_e2e: missing $f (tools/usd/city_full_to_usd.py)" >&2; exit 2; }
done
cd /tmp
exec ~/.local/bin/uv run --no-config --no-project --with numpy --with pillow python -u \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_stream_e2e.py" "$@"
