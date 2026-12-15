#!/bin/sh
# Entry point of the compose `core` service: refuse with the fix when the data is missing, then run the core.
# The settings come from the environment (docker-compose.yml): PORT, START_LAT, START_LON, SEED.
set -eu
cd /workspace/valdrada

missing=""
[ -n "$(ls -A data/tiles 2>/dev/null)" ] || missing="$missing data/tiles"
[ -d data/data/buildings_meta ] || missing="$missing data/data/buildings_meta"
if [ -n "$missing" ]; then
    echo "core: missing:$missing" >&2
    echo "core: the compiled city is not in this checkout. Download it into data/ (README, quick start): ./fetch core for the tiles," >&2
    echo "core: ./fetch buildings for the building records," >&2
    echo "core: then run: docker compose up -d" >&2
    exit 2
fi

exec python3 core/serve.py --port "${PORT:-2000}" --host 127.0.0.1 \
    --start-lat "${START_LAT:-40.80955}" --start-lon "${START_LON:--73.95905}" --seed "${SEED:-1}" --idle-fps 0
