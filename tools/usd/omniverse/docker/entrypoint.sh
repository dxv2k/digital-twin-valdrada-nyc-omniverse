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
# HOME: /root, unless a container that runs as a normal user (kit_session.py start) names another, writable one.
export HOME="${VALDRADA_HOME:-/root}"
mkdir -p "$HOME"

# Headless renderer mode (milestone M0): `entrypoint.sh renderer [args...]` runs the Omniverse renderer client against
# the core at $VALDADA_CORE_HOST:$VALDADA_CORE_PORT (127.0.0.1:2000 by default). It needs no DISPLAY; the viewing
# service (no arguments) below is unchanged.
if [[ "${1:-}" == "renderer" ]]; then
    shift
    exec /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py \
        --host "${VALDADA_CORE_HOST:-127.0.0.1}" --port "${VALDADA_CORE_PORT:-2000}" "$@"
fi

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
