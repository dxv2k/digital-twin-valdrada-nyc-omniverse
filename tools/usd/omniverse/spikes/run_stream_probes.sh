#!/usr/bin/env bash
# The eight Kit probes of the whole-city tile stream (stream_probes.py), behind the Kit lock, in the Isaac Sim image.
#
#   tools/usd/omniverse/spikes/run_stream_probes.sh                  # M1-M5, M7, M8, the full-config A1/T1/M9/N1 and M6 (four Kit runs); 2-3 hours
#   tools/usd/omniverse/spikes/run_stream_probes.sh --quick          # few cycles/ticks: a smoke run of every code path
#   tools/usd/omniverse/spikes/run_stream_probes.sh --probes M3,M4   # some of them (M6 = M6a then M6b)
#
# Needs a FREE GPU and no other Kit/Isaac Sim process (only one may run): it waits for /tmp/valdrada-kit.lock, then
# refuses (exit 2) when a Kit process or under 8 GiB of GPU memory is found. Results: out/spikes/stream/stream_probes.json
# and a PASS/FAIL line per probe; exit 0 only when none FAILED. The container runs as root, so out/spikes/stream is root-owned.
set -euo pipefail

REPO="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../../.." && pwd)"
LOCK=/tmp/valdrada-kit.lock
IMAGE="${VALDRADA_OMNI_IMAGE:-valdrada-omniverse:4.5.0}"
VOLUME="${VALDRADA_OMNI_VOLUME:-valdrada-omniverse_omni-cache}"

if [[ -z "${VALDRADA_KIT_LOCKED:-}" ]]; then
  exec /usr/bin/flock "$LOCK" env VALDRADA_KIT_LOCKED=1 "$0" "$@"
fi

probes="M1,M2,M3,M4,M5,M7,M8,A1,T1,M9,N1,M6"
extra=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --probes) probes="$2"; shift 2 ;;
    --quick) extra+=(--quick); shift ;;
    --) shift; extra+=("$@"); break ;;
    *) extra+=("$1"); shift ;;
  esac
done

others="$(pgrep -af 'kit_host\.py|/isaac/bin/python|isaacsim|omni\.isaac\.sim|/kit/kit\b' || true)"
if [[ -n "$others" ]]; then
  echo "run_stream_probes: another Kit / Isaac Sim process is running (one at a time); stop it first" >&2
  echo "$others" | head -3 >&2
  exit 2
fi
free_mib=$(nvidia-smi --query-gpu=memory.total,memory.used --format=csv,noheader,nounits | head -1 | awk -F', ' '{print $1 - $2}')
if [[ "${free_mib:-0}" -lt 8192 ]]; then
  echo "run_stream_probes: only ${free_mib} MiB of GPU memory is free (8192 needed): something else holds the GPU" >&2
  exit 2
fi
for f in out/usd_full/scene_full.usda out/usd_full/meta out/usd/scene.usda; do
  [[ -e "$REPO/$f" ]] || { echo "run_stream_probes: missing $f (tools/usd/city_full_to_usd.py, docs-vitepress/how-to/export-usd.md)" >&2; exit 2; }
done

run() {
  docker run --rm --name valdrada-stream-probes --runtime nvidia --ipc host --shm-size 8g \
    -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
    -v "$REPO":/workspace/valdrada -v "$VOLUME":/opt/ov \
    --entrypoint /usr/local/bin/entrypoint.sh "$IMAGE" \
    /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/spikes/stream_probes.py "$@"
}

rc=0
streamed=()
full=()
want_m6=0
IFS=',' read -ra list <<<"$probes"
for p in "${list[@]}"; do
  case "$p" in
    M6) want_m6=1 ;;
    A1|N1|T1|M9) full+=("$p") ;;          # actors + night layer on: their own Kit process
    *) streamed+=("$p") ;;
  esac
done
if [[ ${#streamed[@]} -gt 0 ]]; then
  run --probes "$(IFS=,; echo "${streamed[*]}")" "${extra[@]}" || rc=1
fi
if [[ ${#full[@]} -gt 0 ]]; then
  run --probes "$(IFS=,; echo "${full[*]}")" "${extra[@]}" || rc=1
fi
if [[ $want_m6 -eq 1 ]]; then
  run --probes M6a "${extra[@]}" || rc=1
  run --probes M6b "${extra[@]}" || rc=1
fi
echo "run_stream_probes: results in $REPO/out/spikes/stream/stream_probes.json (exit $rc)"
exit $rc
