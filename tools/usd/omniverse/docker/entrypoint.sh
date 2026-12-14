#!/usr/bin/env bash
# Container entrypoint: point Omniverse's caches at /opt/ov, then start Isaac Sim with the Valdrada start-up script.
#   no argument:  open $VALDRADA_SCENE (default /workspace/valdrada/out/usd/scene.usda)
#   renderer ...: the headless renderer (below); shm-check: the stale-semaphore check (below)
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
# service (no arguments) below is unchanged. This is the mode of the compose `renderer` service, which sets:
#   STREAM=1        whole-city mode: kit_host.py --stream, opening out/usd_full/scene_full.usda
#   RENDERER_ARGS   more kit_host.py flags, split on spaces (for example "--subframes 1 --scene out/usd/other.usda")
# It refuses, with the fix, before Kit starts when the stage is missing (Kit would spend minutes before saying so).
if [[ "${1:-}" == "renderer" ]]; then
    shift
    repo=/workspace/valdrada
    extra=()
    read -r -a extra <<< "${RENDERER_ARGS:-}"
    stream=()
    default_scene="$repo/out/usd/scene.usda"
    if [[ "${STREAM:-0}" =~ ^(1|true|yes|on)$ ]]; then
        stream=(--stream)
        default_scene="$repo/out/usd_full/scene_full.usda"
    fi
    scene="${VALDRADA_SCENE:-$default_scene}"
    custom=0
    [[ -n "${VALDRADA_SCENE:-}" ]] && custom=1
    for ((i = 0; i < ${#extra[@]}; i++)); do
        case "${extra[i]}" in
            --scene) scene="${extra[i+1]:-}"; custom=1 ;;
            --scene=*) scene="${extra[i]#--scene=}"; custom=1 ;;
        esac
    done
    [[ "$scene" == /* ]] || scene="$repo/$scene"
    if [[ ! -f "$scene" ]]; then
        echo "renderer: the stage ${scene#"$repo"/} does not exist in the repository mounted at $repo." >&2
        if [[ $custom == 1 ]]; then
            echo "renderer: put the stage inside the repository (a path relative to it), then run: docker compose up -d" >&2
            exit 2
        elif [[ ${#stream[@]} -gt 0 ]]; then
            echo "renderer: STREAM=1 opens the whole-city master stage: fetch it with" >&2
            echo "renderer:   uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full" >&2
        else
            echo "renderer: get the Harlem block (out/usd/, 1.49 GB) with" >&2
            echo "renderer:   uv run --with huggingface_hub python tools/usd/fetch_usd.py" >&2
        fi
        echo "renderer: or build it (docs-vitepress/how-to/export-usd.md), then run: docker compose up -d" >&2
        exit 2
    fi
    exec /opt/isaac/bin/python $repo/tools/usd/omniverse/valdrada_omni/kit_host.py \
        --host "${VALDADA_CORE_HOST:-127.0.0.1}" --port "${VALDADA_CORE_PORT:-2000}" "${stream[@]}" "${extra[@]}" "$@"
fi

# Stale-semaphore check: `entrypoint.sh shm-check`, run by the compose `preflight` service (pid host, SYS_PTRACE) before the
# renderer starts. Kit hangs at start-up on a /dev/shm/sem.carbonite-sharedmemory left by a Kit that was killed. It is removed
# only when no process on the host maps it (every process's /proc/<pid>/maps is read: a live Kit maps its semaphore).
# CLEAN_SHM=1 says "no Kit is running, delete it" when the scan cannot be completed.
if [[ "${1:-}" == "shm-check" ]]; then
    sem=/dev/shm/sem.carbonite-sharedmemory
    if [[ ! -e "$sem" ]]; then
        echo "preflight: no $sem: nothing to clean"
        exit 0
    fi
    held=() unreadable=0
    for p in /proc/[0-9]*; do
        if ! maps="$(cat "$p/maps" 2>/dev/null)"; then
            [[ -e "$p" ]] && unreadable=$((unreadable + 1))
            continue
        fi
        [[ "$maps" == *"${sem##*/}"* ]] && held+=("${p#/proc/}")
    done
    if [[ ${#held[@]} -gt 0 ]]; then
        echo "preflight: $sem is held by pid ${held[*]:0:5}: a Kit is already running (docker ps; nvidia-smi). Only one Kit at a time: stop it first, not removing the semaphore." >&2
        exit 1
    fi
    if [[ $unreadable -gt 0 && "${CLEAN_SHM:-0}" != "1" ]]; then
        echo "preflight: $sem exists and $unreadable processes could not be read, so no Kit holding it cannot be ruled out. If no Kit is running: CLEAN_SHM=1 docker compose up -d" >&2
        exit 1
    fi
    echo "preflight: removing stale $sem (no process holds it)"
    rm -f "$sem"
    exit 0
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
