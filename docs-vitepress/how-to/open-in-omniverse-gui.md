---
title: How to open the city in the Omniverse GUI
kind: how-to
---

# How to open the city in the Omniverse GUI

Goal: open `out/usd/scene.usda` in a local Isaac Sim 4.5 window and fly around the textured 24-tile Harlem block while
the recorded 60 s traffic take loops. This window does not connect to the core and takes no API calls; for frames that
your Python script requests, use [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer).

```mermaid
flowchart LR
  A["run.sh (container)<br/>or launch.sh (host)"] --> B["isaacsim isaacsim.exp.full<br/>--exec load_scene.py"]
  B --> C["opens VALDRADA_SCENE<br/>out/usd/scene.usda"]
  B --> D["sets sky, sun, exposure,<br/>camera /Cam2; plays /Sim"]
  B --> E["polls VALDRADA_CMD every 0.5 s"]
  F["cp script.py cmd.py"] --> E
  E --> G["runs async def run() in Kit"]
```

## Prerequisites

- `out/usd/scene.usda` exists. Download it with `uv run --with huggingface_hub python tools/usd/fetch_usd.py` or build it
  with [Export the city to USD](/how-to/export-usd).
- A desktop session on the machine that has the GPU (the window opens on its X display), and one of:

| Path | Needs | Disk |
|---|---|---|
| Container (`run.sh`) | Docker with the compose plugin and the NVIDIA Container Toolkit; `docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi` must print the GPU | 17.8 GB image |
| Host (`launch.sh`) | Ubuntu 22.04-class Linux, Python 3.10 at `/usr/bin/python3.10` (or `OMNI_PYTHON`), `uv` | about 15 GB in `OMNI_DIR` (default `~/omniverse`) |

Both run Kit 106.5 / Isaac Sim 4.5. Starting either accepts NVIDIA's licence: `OMNI_KIT_ACCEPT_EULA=YES` is set for you.
The sky texture `out/usd/sky/partly_cloudy_clamped.exr` is optional: without it `load_scene.py` prints a message and
lights the scene with a flat dome (intensity 2.0).

## 1. Install or build once

Container path (about 13 minutes, produces `valdrada-omniverse:4.5.0`):

```bash
docker compose -f tools/usd/omniverse/docker/docker-compose.yml build
```

The build downloads packages from `https://mirrors.edge.kernel.org/ubuntu`; set another mirror with
`APT_MIRROR=https://<mirror>/ubuntu docker compose -f ... build`.

Host path:

```bash
OMNI_DIR=~/omniverse bash tools/usd/omniverse/install.sh
```

It installs `isaacsim[all,extscache]==4.5.0.0` into `$OMNI_DIR/.venv` and writes `omniverse-config/omniverse.toml` so
that Kit's caches stay inside `OMNI_DIR`. Expected last line: `installed in <OMNI_DIR>; next: bash tools/usd/omniverse/launch.sh`.

## 2. Open the scene

From a terminal inside the desktop session, in the repository root.

Container:

```bash
bash tools/usd/omniverse/docker/run.sh
```

`run.sh` runs `xhost +local:docker`, then `docker compose run --rm omniverse`. The container mounts the X socket, the
repository read-only at `/workspace/valdrada`, a Docker volume with the shader cache, and `/tmp/valdrada-kit`.
`DISPLAY` defaults to `:0`; set it if your session uses another. Options:

| Command | Effect |
|---|---|
| `run.sh --build` | rebuild the image first |
| `run.sh --shell` | a bash shell in the container instead of Isaac Sim |
| `run.sh out/usd/other.usda` | open another stage; it must be a file inside the repository |

Host:

```bash
bash tools/usd/omniverse/launch.sh                  # DISPLAY defaults to :1
bash tools/usd/omniverse/launch.sh /abs/other.usda  # any stage; the sky, sun and cameras are still applied
```

`launch.sh` reads `OMNI_DIR`, sets `OMNI_CONFIG_PATH`, `VALDRADA_SCENE`, `VALDRADA_SKY` and `VALDRADA_CMD` itself, and
starts `$OMNI_DIR/.venv/bin/isaacsim isaacsim.exp.full --exec tools/usd/omniverse/load_scene.py`.

## 3. Wait for the first frame

The window appears before the scene. With a cold shader cache the first frame takes 5 to 10 minutes; later starts reuse
the cache. `Isaac Sim Full App is loaded.` in the terminal means the app is up; `load_scene.py` then opens the stage and
waits 300 updates before it sets the look. A viewport at 0 FPS with high CPU and an idle GPU is shader compilation: wait
([Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes)).

![The Isaac Sim window with the city in the viewport, the Stage tree at right and the Content browser below](/img/howto/hb-gui-loaded.jpg)

*A warm start: the composed block, textured, at 54 FPS in the viewport overlay, with `/World/Tiles` in the Stage panel.
The orange outlines are seven prims left selected in the Stage panel.*

## 4. Move around

| Input | Effect |
|---|---|
| right mouse button held, plus `W A S D` | fly |
| `F` | frame the selected prim |
| camera menu in the viewport | the viewport starts on `/Cam` (aerial, written by `tools/usd/compose_scene.py`); switch to `/Cam2` (street level along Amsterdam Ave, created by `load_scene.py`) |
| timeline | `load_scene.py` starts it looping from frame 0; the stage plays the 1,200-frame (60 s at 20 Hz) `/Sim` take |

![The same window with numbered callouts: the viewport, the Cam camera menu, the Stage panel and the FPS overlay](/img/howto/hb-gui-annotated.jpg)

*1 viewport, 2 camera menu, 3 Stage panel, 4 FPS and frame-time overlay.*

## 5. Run Python inside the open Kit

`load_scene.py` checks the modification time of one file every 0.5 s. When it changes, Kit executes the file, awaits its
`async def run()`, and appends `ok <mtime>` or the traceback to the same path plus `.log`.

| Where Kit runs | The file |
|---|---|
| container | `/tmp/valdrada-kit/cmd.py` on the host (the directory is mounted; set `VALDRADA_KIT_DIR` to move it) |
| host install | `/tmp/valdrada_kit_cmd.py` (set `VALDRADA_CMD` to move it) |

Two scripts are in the repository:

```bash
cp tools/usd/omniverse/highlight_roofs.py /tmp/valdrada-kit/cmd.py   # roofs orange, rooftop equipment cyan; run again to switch off
cp tools/usd/omniverse/semantic_mask.py   /tmp/valdrada-kit/cmd.py   # writes /tmp/valdrada-kit/semantic_rgb.png, _mask.png, _labels.txt for /Cam
cat /tmp/valdrada-kit/cmd.py.log                                      # ok <mtime>, or the error
```

![Aerial view of the block with every flat rooftop in orange-yellow and small cyan blocks for rooftop equipment](/img/howto/hb-roof-highlight.jpg)

*After `highlight_roofs.py`: prims whose `semantic:Roof` value is `rooftop` get an orange emissive material and
`rooftop_equipment` prims get cyan. The material is bound in the session layer, so nothing is saved.*

Both scripts read the labels that `tools/usd/label_semantics.py` writes into the stage. If the roofs stay grey or the
mask is empty, run `label_semantics.py` and restart Kit. To save the viewport:

```python
from omni.kit.viewport.utility import get_active_viewport, capture_viewport_to_file

async def run():
    for _ in range(120):
        await app.next_update_async()
    cap = capture_viewport_to_file(get_active_viewport(), "/tmp/valdrada-kit/shot.png")
    await cap.wait_for_result()
```

(`app` is provided by `load_scene.py`; in the container write to `/tmp/valdrada-kit/` so the file appears on the host.)

## 6. Stop it

`Ctrl-C` in the terminal that runs `run.sh` or `launch.sh`; `docker compose run --rm` removes the container. A run
started in the background needs `docker stop <container>` (find it with `docker ps`) or `kill <pid>`.

## When it fails

| Symptom | Cause | Fix |
|---|---|---|
| `entrypoint: DISPLAY is not set` | the container has no X display | run `run.sh` from the desktop session, or `DISPLAY=:0 bash ...run.sh` |
| `run.sh: ... must be a file inside` | the scene argument is outside the repository | copy the stage under the repository |
| `entrypoint: scene not found` | `out/usd/scene.usda` is missing | `fetch_usd.py` or the export guide |
| `launch.sh: .../isaacsim missing` | the host install was not done | `bash tools/usd/omniverse/install.sh` |
| no window | `DISPLAY` or X access | set `DISPLAY` to the session's display; `run.sh` needs `xhost` |
| black viewport, sky missing | `VALDRADA_SKY` file missing | `uv run --with "opencv-python-headless<5" --with numpy python tools/usd/hdr_to_exr.py` |
| `run_omniverse.py` refuses to start | another Kit is running; only one fits | close this window first |

::: warning The window plays the recording, not your API session
The recorded `/Sim` take references the CARLA peds24 pedestrian bodies (`out/usd/models/peds`). The live renderer draws
Rocketbox bodies only. Do not build, enhance or test datasets from frames taken in this window; see
[Licensing and data](/reference/licensing-and-data).
:::

For the design of the renderer see [Omniverse design](/explanation/omniverse-design); for its limits see
[Omniverse status and risks](/explanation/omniverse-status-and-risks).
