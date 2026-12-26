#!/usr/bin/env bash
# Runs a Python module of this repository inside Isaac Sim 4.5 (image valdrada-omniverse:4.5.0, renderer/docker).
#   tools/isaac.sh -m spatialos.isaac.run_isaac --scenario nyc_small_high --condition E --out runs/m5/isaac_E_1
# One Isaac Sim at a time on this machine: it refuses to start beside another one. The USD city is mounted read-only at
# its own path (VALDRADA_OUT, default the main checkout's out/). ISAAC_GPU selects the card (default 1, the RTX 3090).
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="${VALDRADA_OUT:-/media/ubuntu_data/self-project/valdrada/out}"
NAME=spatialos-isaac
if pgrep -af '/isaac/bin/python|isaacsim' >/dev/null; then
    echo "isaac.sh: an Isaac Sim is already running:" >&2
    pgrep -af '/isaac/bin/python|isaacsim' >&2
    exit 2
fi
# a semaphore left by a killed Kit makes the next one hang; nothing holds it when no Kit runs
rm -f /dev/shm/sem.carbonite-sharedmemory 2>/dev/null || true
trap 'docker stop -t 20 "$NAME" >/dev/null 2>&1 || true' INT TERM
docker run --rm --name "$NAME" --runtime nvidia --network host --ipc host --shm-size 8g --cpus "${ISAAC_CPUS:-6}" \
    -e NVIDIA_VISIBLE_DEVICES="${ISAAC_GPU:-1}" -e NVIDIA_DRIVER_CAPABILITIES=all \
    -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 -e PYTHONPATH=/ws -e PYTHONDONTWRITEBYTECODE=1 -w /ws \
    -v "$PWD":/ws -v "$(realpath "$OUT")":"$(realpath "$OUT")":ro -v valdrada-omniverse_omni-cache:/opt/ov \
    valdrada-omniverse:4.5.0 bash -c '/opt/isaac/bin/python "$@"; s=$?; find /ws/out /ws/runs -user root -exec chown '"$(id -u):$(id -g)"' {} +; exit $s' - "$@" &
wait $!
