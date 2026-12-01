#!/usr/bin/env bash
# Open the Valdrada scene (out/usd/scene.usda, built by tools/usd/compose_scene.py) in a local Omniverse (Isaac Sim 4.5).
#
#   bash tools/usd/omniverse/launch.sh                  # opens out/usd/scene.usda
#   bash tools/usd/omniverse/launch.sh /abs/other.usda  # any other stage; the look is still applied
#
# Environment: OMNI_DIR (default ~/omniverse, from install.sh), DISPLAY (default :1), VALDRADA_SKY (sky EXR, default
# out/usd/sky/partly_cloudy_clamped.exr from tools/usd/hdr_to_exr.py), VALDRADA_CMD (live command file, default
# /tmp/valdrada_kit_cmd.py).
# First start compiles shaders for 5-10 minutes; "Isaac Sim Full App is loaded." in the log means it is up.
set -euo pipefail

REPO="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)"
OMNI_DIR="${OMNI_DIR:-$HOME/omniverse}"
ISAACSIM="$OMNI_DIR/.venv/bin/isaacsim"
[[ -x "$ISAACSIM" ]] || { echo "launch.sh: $ISAACSIM missing; run tools/usd/omniverse/install.sh" >&2; exit 1; }

SCENE="$(readlink -f -- "${1:-$REPO/out/usd/scene.usda}")"
[[ -f "$SCENE" ]] || { echo "launch.sh: not a file: $SCENE (build it with tools/usd/compose_scene.py)" >&2; exit 1; }

export DISPLAY="${DISPLAY:-:1}"
export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"
export OMNI_KIT_ACCEPT_EULA=YES          # NVIDIA's documented non-interactive EULA acceptance: you accept it by running this
export OMNI_CONFIG_PATH="$OMNI_DIR/omniverse-config"
export VALDRADA_SCENE="$SCENE"
export VALDRADA_SKY="${VALDRADA_SKY:-$REPO/out/usd/sky/partly_cloudy_clamped.exr}"
export VALDRADA_CMD="${VALDRADA_CMD:-/tmp/valdrada_kit_cmd.py}"

# Kit has no positional file argument: --exec runs a script after start-up (paths with spaces are not supported).
exec "$ISAACSIM" isaacsim.exp.full --exec "$REPO/tools/usd/omniverse/load_scene.py"
