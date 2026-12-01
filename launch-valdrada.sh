#!/usr/bin/env bash
# Starts the Vite dev server if needed, then opens the client in a standalone Chrome app window.
set -e
cd "$(dirname "$(readlink -f "$0")")/client"
URL="http://127.0.0.1:5219/?pc26=0&spawn=harlem"
if ! curl -s -o /dev/null http://127.0.0.1:5219; then
  nohup npm run dev -- --host 127.0.0.1 > ../.cache/dev.log 2>&1 &
  for i in $(seq 30); do curl -s -o /dev/null http://127.0.0.1:5219 && break; sleep 1; done
fi
exec google-chrome --user-data-dir="$HOME/.cache/valdrada-chrome" --no-first-run --app="$URL" --enable-gpu-rasterization --ignore-gpu-blocklist --enable-features=Vulkan
