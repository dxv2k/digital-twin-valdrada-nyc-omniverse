#!/usr/bin/env bash
# Install a local, sudo-free NVIDIA Omniverse Kit runtime (Isaac Sim 4.5, Kit 106.5) with uv.
#
#   OMNI_DIR=~/omniverse bash tools/usd/omniverse/install.sh
#
# Isaac Sim 4.5.0 is the newest release whose documented minimum Linux driver is 535 (5.x needs 570-580+, 6.x needs 595+),
# so it runs on drivers such as 555. It needs Python 3.10 (5.x: 3.11, 6.x: 3.12) and glibc >= 2.35 (Ubuntu 22.04).
# The launcher is deprecated and not used. About 15 GB of disk. Needs uv (https://docs.astral.sh/uv/).
set -euo pipefail

OMNI_DIR="${OMNI_DIR:-$HOME/omniverse}"
PY="${OMNI_PYTHON:-/usr/bin/python3.10}"
ISAACSIM_VERSION="${ISAACSIM_VERSION:-4.5.0.0}"

command -v uv >/dev/null || { echo "install.sh: uv not found (https://docs.astral.sh/uv/)" >&2; exit 1; }
[[ -x "$PY" ]] || { echo "install.sh: $PY not found; set OMNI_PYTHON to a Python 3.10 interpreter" >&2; exit 1; }

mkdir -p "$OMNI_DIR"
cd "$OMNI_DIR"
# UV_NO_CONFIG: ignore a global uv.toml (an unreadable one aborts uv)
export UV_NO_CONFIG=1 UV_CACHE_DIR="$OMNI_DIR/.uv-cache"
uv venv --python "$PY" .venv
uv pip install --python .venv/bin/python \
  "isaacsim[all,extscache]==$ISAACSIM_VERSION" \
  --index-url https://pypi.org/simple \
  --extra-index-url https://pypi.nvidia.com \
  --index-strategy unsafe-best-match

# Keep Omniverse caches, data and logs inside OMNI_DIR (a broken or full default cache_root otherwise leaves the viewport black).
mkdir -p omniverse-config .ov/data .ov/cache .ov/logs
cat > omniverse-config/omniverse.toml <<TOML
[paths]
data_root = "$OMNI_DIR/.ov/data"
cache_root = "$OMNI_DIR/.ov/cache"
logs_root = "$OMNI_DIR/.ov/logs"
TOML
echo "installed in $OMNI_DIR; next: bash tools/usd/omniverse/launch.sh"
