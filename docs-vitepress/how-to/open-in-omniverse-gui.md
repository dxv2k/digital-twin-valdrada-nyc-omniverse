---
title: How to open the city in the Omniverse GUI
kind: how-to
---

# How to open the city in the Omniverse GUI

This opens `out/usd/scene.usda` in a local Isaac Sim 4.5 window for viewing: textured facades, trees, furniture and the
recorded 60 s traffic take. It does **not** attach to the core; for API-driven frames use [Run the Omniverse
renderer](/how-to/run-omniverse-renderer).

## Before you start

The stage must already exist and be labelled; [Export the city to USD](/how-to/export-usd) produces it. The sky EXR
is optional: without it the dome light falls back to a flat fill. You need one of:

- **Container path (recommended):** Docker with the compose plugin, the NVIDIA Container Toolkit, about 18 GB for the
  image, and a desktop session on the same machine. Check the GPU reaches a container with
  `docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi`.
- **Host path:** Ubuntu 22.04-class Linux, Python 3.10 and `uv`. `install.sh` installs Isaac Sim 4.5 into
  `OMNI_DIR` (default `~/omniverse`); about 15 GB.

Both give Kit 106.5 / Isaac Sim 4.5. Running it accepts NVIDIA's licence: the container sets
`OMNI_KIT_ACCEPT_EULA=YES`.

## 1. Build the image once (container path)

```bash
docker compose -f tools/usd/omniverse/docker/docker-compose.yml build
```

Takes about 13 minutes and produces `valdrada-omniverse:4.5.0` (17.8 GB). If the build cannot reach
`archive.ubuntu.com`, it already falls back to `mirrors.edge.kernel.org`; choose another mirror with
`APT_MIRROR=https://<mirror>/ubuntu docker compose ... build`.

The host path is a single command:

```bash
OMNI_DIR=~/omniverse bash tools/usd/omniverse/install.sh
```

## 2a. Open it in the container

Run this from a terminal **inside the desktop session**:

```bash
bash tools/usd/omniverse/docker/run.sh
```

`run.sh` grants the container X access, mounts the host X socket, the repository read-only at `/workspace/valdrada`,
a shader-cache volume, and `/tmp/valdrada-kit`. `DISPLAY` defaults to `:0`; if no window appears, set it to the
session's display. The container entrypoint exits when `DISPLAY` is unset.

```bash
bash tools/usd/omniverse/docker/run.sh --build              # rebuild the image first
bash tools/usd/omniverse/docker/run.sh --shell              # a bash shell in the container instead of Isaac Sim
bash tools/usd/omniverse/docker/run.sh out/usd/other.usda   # another stage inside the repository
```

The scene argument must be a file inside the repository; `run.sh` converts it to the container's mount path and
rejects anything else.

## 2b. Open it with a host install

```bash
bash tools/usd/omniverse/launch.sh                  # DISPLAY defaults to :1
bash tools/usd/omniverse/launch.sh /abs/other.usda  # any stage; the look is still applied
```

`OMNI_DIR` points at the install from step 1. `launch.sh` sets `OMNI_CONFIG_PATH` and `VALDRADA_SKY` itself.

## 3. Wait for the first frame

The window appears before the scene does. On a cold shader cache the first frame takes **5 to 10 minutes** (longer on
a slow disk); later starts reuse the cache. `Isaac Sim Full App is loaded.` in the Kit output means the app is up;
opening the full 24-tile stage takes a few more minutes. A viewport at 0 FPS with high CPU and an idle GPU is
compilation, not a hang; see [Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes).

## 4. Move around

Right-drag and `W A S D` flies, `F` frames the selected prim. The camera menu switches between `/Cam` (aerial) and
`/Cam2` (street level along Amsterdam Ave). The timeline plays the recorded 60 s take in a loop; camera `/Cam` is
written by `compose_scene.py`.

## 5. Run Python inside Kit without restarting it

Write a file to the live command channel. In the container it is `/tmp/valdrada-kit/cmd.py` on the host; a host
install uses `/tmp/valdrada_kit_cmd.py`. Kit executes the file when it changes, awaits its `async def run()`, and
writes errors and `ok <mtime>` to the same path with `.log` appended. Two examples ship with the repository:

```bash
cp tools/usd/omniverse/highlight_roofs.py /tmp/valdrada-kit/cmd.py   # orange roofs, cyan equipment; run again to toggle
cp tools/usd/omniverse/semantic_mask.py   /tmp/valdrada-kit/cmd.py   # semantic mask of /Cam to /tmp/valdrada-kit/semantic_*.png
```

Both depend on the labels written by `label_semantics.py`; without them the highlight finds nothing and the mask is
empty. A viewport capture is the other common one:

```python
from omni.kit.viewport.utility import get_active_viewport, capture_viewport_to_file

async def run():
    for _ in range(120):
        await app.next_update_async()
    cap = capture_viewport_to_file(get_active_viewport(), "/tmp/shot.png")
    await cap.wait_for_result()
```

## 6. Stop it

`Ctrl-C` in the terminal. `docker compose -f tools/usd/omniverse/docker/docker-compose.yml down` removes the container
and network. A run started with `nohup ... &` needs `docker stop <container>` or `kill <pid>`.

::: warning The GUI plays the recording, not your API session
The viewing path plays the recorded `/Sim` take, whose pedestrians are CARLA peds24 bodies. A live renderer releases
that reference, but this path does not. Do not build, enhance or test datasets from frames taken here; see
[Licensing and data](/reference/licensing-and-data).
:::

For what the client is and why it is built this way, see [Omniverse design](/explanation/omniverse-design). For the
per-process behaviour and current limits, see [Omniverse status and risks](/explanation/omniverse-status-and-risks).
