#!/usr/bin/env bash
# Container entrypoint: point Omniverse's caches at /opt/ov, then start Isaac Sim with the Valdrada start-up script.
#   no argument:  open $VALDRADA_SCENE (default /workspace/valdrada/out/usd/scene.usda)
#   other arguments are run as a command (for example `bash`, `/opt/isaac/bin/isaacsim --help`)
set -euo pipefail

mkdir -p /opt/ov/config /opt/ov/data /opt/ov/cache /opt/ov/logs
cat > /opt/ov/config/omniverse.toml <<TOML
[paths]
data_root = "/opt/ov/data"
cache_root = "/opt/ov/cache"
logs_root = "/opt/ov/logs"
TOML
export OMNI_CONFIG_PATH=/opt/ov/config
export HOME=/root

if [[ $# -gt 0 ]]; then
    exec "$@"
fi

export VALDRADA_SCENE="${VALDRADA_SCENE:-/workspace/valdrada/out/usd/scene.usda}"
export VALDRADA_SKY="${VALDRADA_SKY:-/workspace/valdrada/out/usd/sky/partly_cloudy_clamped.exr}"
export VALDRADA_CMD="${VALDRADA_CMD:-/tmp/valdrada-kit/cmd.py}"
mkdir -p "$(dirname "$VALDRADA_CMD")"

[[ -f "$VALDRADA_SCENE" ]] || { echo "entrypoint: scene not found: $VALDRADA_SCENE (mount the repository at /workspace/valdrada and build out/usd/scene.usda)" >&2; exit 1; }
[[ -n "${DISPLAY:-}" ]] || { echo "entrypoint: DISPLAY is not set (run through run.sh, which forwards the host X server)" >&2; exit 1; }

exec /opt/isaac/bin/isaacsim isaacsim.exp.full --exec /workspace/valdrada/tools/usd/omniverse/load_scene.py
