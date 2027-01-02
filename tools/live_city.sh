#!/usr/bin/env bash
# The live city of the film: the Valdrada core (cars, signals, walkers) on this host and its Omniverse renderer in a
# container, with the film's tiles and daylight look.
#   tools/live_city.sh start [--lat 40.7590 --lon -73.9845]   returns when the renderer is attached
#   tools/live_city.sh status
#   tools/live_city.sh stop
# Clients: spatialtwin.Client(port=2030). Settings from the environment: LIVE_PORT, LIVE_SUBFRAMES (frames rendered per
# picture, 2), LIVE_RADIUS (metres round the cameras within which actors are drawn, 1500), LIVE_WALKERS (most walkers
# drawn, 240), LIVE_GPU (1, the RTX 3090), LIVE_CPUS (8), LIVE_ARGS (more flags of kit_host.py), VALDRADA_DATA (the
# checkout that holds the tiles and the USD city, read-only), LIVE_LOGS.
set -euo pipefail
cd -P "$(dirname "$0")/.."
DATA="${VALDRADA_DATA:-$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")}"
LOGS="${LIVE_LOGS:-$PWD/out/film/live}"
PORT="${LIVE_PORT:-2030}"
NAME=spatialos-live
PID="$LOGS/core.pid"

core_runs() { [[ -f "$PID" ]] && grep -qz -- core/serve.py "/proc/$(<"$PID")/cmdline" 2>/dev/null; }
kit_runs() { [[ -n "$(docker ps -q -f "name=^$NAME$")" ]]; }
stop() {
    if kit_runs; then docker stop -t 30 "$NAME" >/dev/null; fi
    if core_runs; then
        kill "$(<"$PID")"
        for _ in {1..50}; do core_runs || break; sleep 0.2; done
    fi
    rm -f "$PID"
}

start() {
    local lat=40.7590 lon=-73.9845
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --lat) lat="$2"; shift 2 ;;
            --lon) lon="$2"; shift 2 ;;
            *) echo "live_city.sh: unknown option $1" >&2; exit 2 ;;
        esac
    done
    if pgrep -af '/isaac/bin/python|isaacsim'; then
        echo "live_city.sh: an Isaac Sim is already running" >&2
        exit 2
    fi
    if core_runs || (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; then
        echo "live_city.sh: port $PORT is in use" >&2
        exit 2
    fi
    # a semaphore left by a killed Kit makes the next one hang; nothing holds it when no Kit runs
    rm -f /dev/shm/sem.carbonite-sharedmemory 2>/dev/null || true
    mkdir -p "$LOGS"
    local begin=$SECONDS
    VALDRADA_RENDER_RADIUS="${LIVE_RADIUS:-1500}" VALDRADA_SPAWN_GUARD=cameras \
        VALDRADA_CAPTURE_TIMEOUT_MS=900000 PYTHONDONTWRITEBYTECODE=1 setsid nohup \
        uv run --no-project --python 3.12 --with-requirements core/requirements.txt python core/serve.py \
        --port "$PORT" --res 1920x1080 --time day --idle-fps 0 --start-lat "$lat" --start-lon "$lon" \
        >"$LOGS/core.log" 2>&1 </dev/null &
    echo $! >"$PID"
    rm -f "$LOGS/renderer.log"
    # Kit writes its compiled shaders into its own package folder: the volume spatialos-kit-cache keeps them (tools/isaac.sh)
    docker run -d --rm --name "$NAME" --runtime nvidia --network host --ipc host --shm-size 8g --cpus "${LIVE_CPUS:-8}" \
        -e NVIDIA_VISIBLE_DEVICES="${LIVE_GPU:-1}" -e NVIDIA_DRIVER_CAPABILITIES=all \
        -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONUNBUFFERED=1 \
        -e OMNI_CACHE=/opt/isaac/lib/python3.10/site-packages/omni/cache -e OPTIX_CACHE_PATH=/kitcache/optix \
        -v "$PWD":"$PWD":ro -v "$DATA":"$DATA":ro -w "$PWD" \
        -v valdrada-omniverse_omni-cache:/opt/ov -v spatialos-kit-cache:/kitcache \
        valdrada-omniverse:4.5.0 bash -c \
        'mkdir -p /kitcache/omni /kitcache/optix; ln -sfn /kitcache/omni "$OMNI_CACHE"; exec /opt/isaac/bin/python "$@"' - \
        renderer/valdrada_omni/kit_host.py --port "$PORT" --width 1920 --height 1080 \
        --stream --no-labels --stream-box -4000 -2000 6000 8000 --stream-far-radius 6000 \
        --stream-walker-slots "${LIVE_WALKERS:-240}" \
        --look tools/demo_video/day.yaml --subframes "${LIVE_SUBFRAMES:-2}" ${LIVE_ARGS:-} >/dev/null
    (docker logs -f "$NAME" >"$LOGS/renderer.log" 2>&1 &)
    until grep -q 'renderer: attached to the core' "$LOGS/renderer.log" 2>/dev/null; do
        if ! core_runs || ! kit_runs; then
            echo "live_city.sh: $(core_runs && echo the renderer || echo the core) ended; see $LOGS" >&2
            tail -n 15 "$LOGS/core.log" "$LOGS/renderer.log" >&2 || true
            stop
            exit 1
        fi
        sleep 1
    done
    echo "live city on port $PORT after $((SECONDS - begin)) s; logs in $LOGS"
}

case "${1:-}" in
    start) shift; start "$@" ;;
    stop) stop ;;
    status)
        core_runs && echo "core: runs, port $PORT" || echo "core: stopped"
        if kit_runs; then
            grep -q 'renderer: attached to the core' "$LOGS/renderer.log" && echo "renderer: attached" || echo "renderer: loading"
        else
            echo "renderer: stopped"
        fi ;;
    *) sed -n '2,9p' "$0" >&2; exit 2 ;;
esac
