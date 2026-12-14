#!/usr/bin/env bash
# Build (first run) and start the Omniverse container on the host's X display.
#
#   bash tools/usd/omniverse/docker/run.sh                    # opens out/usd/scene.usda
#   bash tools/usd/omniverse/docker/run.sh out/usd/other.usda # another stage inside the repository
#   bash tools/usd/omniverse/docker/run.sh --build            # rebuild the image first
#   bash tools/usd/omniverse/docker/run.sh --shell            # a shell in the container instead of Isaac Sim
#
# Needs Docker with the compose plugin, the NVIDIA Container Toolkit (`docker run --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04
# nvidia-smi` must work) and a desktop session (DISPLAY, default :0). The image is about 18 GB.
set -euo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd -- "$HERE/../../../.." && pwd)"
export DISPLAY="${DISPLAY:-:0}"

BUILD=0; SHELL_ONLY=0; SCENE=""
for a in "$@"; do
    case "$a" in
        --build) BUILD=1 ;;
        --shell) SHELL_ONLY=1 ;;
        *) SCENE="$a" ;;
    esac
done
if [[ -n "$SCENE" ]]; then
    ABS="$(readlink -f -- "$SCENE")"
    [[ "$ABS" == "$REPO"/* && -f "$ABS" ]] || { echo "run.sh: $SCENE must be a file inside $REPO" >&2; exit 1; }
    export VALDRADA_SCENE="/workspace/valdrada/${ABS#"$REPO"/}"
fi

# let local (container) clients use the host X server
command -v xhost >/dev/null && xhost +local:docker >/dev/null || echo "run.sh: xhost not found; if the window does not open, allow local X clients" >&2

export VALDRADA_KIT_DIR="${VALDRADA_KIT_DIR:-/tmp/valdrada-kit}"
mkdir -p "$VALDRADA_KIT_DIR"

cd "$HERE"
[[ "$BUILD" == 1 ]] && docker compose build renderer      # the image is built by the renderer service of the root docker-compose.yml
if [[ "$SHELL_ONLY" == 1 ]]; then
    exec docker compose run --rm omniverse bash
fi
exec docker compose run --rm omniverse
