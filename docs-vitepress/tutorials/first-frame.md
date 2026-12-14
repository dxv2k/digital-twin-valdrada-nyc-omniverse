---
title: Your first Omniverse frame
kind: tutorial
---

# Your first Omniverse frame

You start the core and the Omniverse renderer with `docker compose up -d`, then run two Python scripts
that save PNGs of W 120th St & Amsterdam Ave: `tutorial_first_frame.py` saves one rgb frame, `tutorial_frame.py` saves an
rgb and a semantic frame taken at one pose. Both scripts import only `spatialtwin`.

```mermaid
flowchart LR
  S["your script on the host<br/>import spatialtwin"] -->|"API, 127.0.0.1:2000"| C
  subgraph DC["docker compose up -d (both containers on the host network)"]
    C["core<br/>node tools/core/serve.mjs<br/>simulates, draws nothing"]
    K["renderer<br/>Isaac Sim 4.5, draws, returns pixels"]
  end
  K -->|"render protocol, same port"| C
  D[("data/")] -->|"read-only"| C
  U[("out/usd/")] -->|"read-only"| K
```

`docker compose up -d` starts the core and the Kit container, and returns when Kit has started (step 2). Your script is the
third program. It asks the core for a camera; the core sends the camera's pose to the renderer and hands the returned image
to your script. The reference version of the start-up, with all settings and the launcher that runs the core on the host,
is [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer).

## Prerequisites

- Linux x86-64, an NVIDIA GPU, Docker with the compose plugin and the NVIDIA runtime, `uv`, about 32 GB of RAM. Node is not
  needed: the core runs in a container.
- The compiled city in `data/tiles`, `data/models` and `data/textures` (README step 2) and the USD export in `out/usd/`
  (`uv run --with huggingface_hub python tools/usd/fetch_usd.py`, or build it with
  [step 0 of Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer#_0-one-time-setup), about 15 minutes).
  `docker compose up -d` builds the images it needs the first time (the Omniverse one takes about 13 minutes).

## 1. Check the files

From the top of the checkout:

```bash
cd /path/to/valdrada
export REPO="$PWD"
ls out/usd/scene.usda out/usd/vehicles/vehicles.json out/usd/walkers/manifest.json
ls data/tiles | head -3
```

```text
out/usd/scene.usda
out/usd/vehicles/vehicles.json
out/usd/walkers/manifest.json
```

`docker compose up -d` checks the two it needs again: the core exits with the fix when `data/tiles` is missing, and the
renderer exits with the fix when `out/usd/scene.usda` is missing (`docker compose logs core renderer`).

## 2. Start the core and the renderer

```bash
docker compose up -d
docker compose logs -f renderer      # optional: follow Kit; Ctrl-C leaves it running
```

Compose does these things in order:

```mermaid
sequenceDiagram
  participant U as docker compose up -d
  participant C as core (node:22-slim)
  participant P as preflight
  participant K as renderer (Kit)
  U->>C: start tools/core/serve.mjs --port 2000
  C-->>U: healthy (answers server.status, about 10 s)
  U->>P: remove a stale /dev/shm/sem.carbonite-sharedmemory, if no Kit holds it
  P-->>U: done
  U->>K: start kit_host.py, container valdrada-renderer-1
  K->>K: open out/usd/scene.usda
  K->>C: render.hello
  U-->>U: returns when Kit has started; the renderer attaches 9 to 13 minutes later
```

`docker compose up -d` returns after about 10 s, long before the renderer is attached. Wait for it from Python; this is also
the first thing your own scripts do (the same call as in step 3):

```bash
uv run --with-editable "$REPO/PythonAPI" --with numpy python -c \
  'import spatialtwin; print(spatialtwin.Client("127.0.0.1", 2000).wait_for_renderer(timeout=1200, progress=print))'
```

`docker compose logs -f renderer` shows how far Kit is; trimmed:

```text
renderer-1  | [m0] starting SimulationApp (headless 1280x720, create_new_stage=False, …)
renderer-1  | [m0] stage      : opening /workspace/valdrada/out/usd/scene.usda (0.0 MB)
renderer-1  | [m0] stage      : open after 535.7 s (loader waited at least 5 s, 2 quiet updates; 516.7 s)
renderer-1  | [m0] renderer   : ready, attaching to 127.0.0.1:2000 (outputs rgb, semantic, instance, depth, labels)
```

Opening the stage takes 9 to 12 minutes (measured on an RTX 3090); do not restart it during the silent stretch. Kit writes
deprecation warnings to the log; they are harmless. Only one Kit runs at a time. `docker compose down` stops both.

The launcher is the alternative that runs the core as a process on the host (it needs Node 20 and `npm install`):
`./start` (also `npm start`) prints `READY in 9:31` and the address when the renderer is attached; `./start --status` and
`./start --stop` check and stop it. It also refuses to start when another Kit is running or the GPU is busy.

## 3. Run the first script

```bash
uv run --with-editable "$REPO/PythonAPI" --with numpy python \
    "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_first_frame.py"
```

`--with-editable` puts `PythonAPI/spatialtwin` from your checkout on the path for this run. The script:

1. connects to `127.0.0.1:2000` and calls `client.wait_for_renderer()`, which returns at once because Kit has attached;
2. converts latitude 40.80955, longitude -73.95905 to a map location and finds the nearest junction within 60 m
   (`world.get_map().get_junctions`);
3. moves the spectator 30 m south and 30 m west of the junction centre, 18 m up, pitch -20°, yaw 45°. The core loads the
   city tiles around the spectator;
4. spawns `sensor.camera.rgb` at that pose and calls `camera.listen(images.append)`;
5. calls `world.tick()` up to 10 times until the camera's image carries the frame number the tick returned;
6. calls `world.wait_until_loaded(timeout=60)`, ticks once more and saves the latest image with `image.save_to_disk`.

```text
connected  : core 0.1.0; renderer omniverse (rgb, semantic, instance, depth, labels)
loaded     : True around junction 1022_-2910
frame      : 4; 1280x720
wrote      : /path/to/valdrada/out/tutorial-first-frame/rgb.png
done       : in 11.4 s
```

The first capture of a fresh renderer takes 1 to 3 minutes once, because Kit compiles its materials (47 s in one
recorded session, 3 minutes in an earlier one). The 11.4 s above is a warm renderer. The script ticks before it calls
`wait_until_loaded` because a renderer that has not captured yet reports itself busy and the wait would run its whole
timeout. Do not stop the script while it waits.

Your own scripts start with these lines. Run them with the same `uv run --with-editable` command, or install once with
`pip install -e "$REPO/PythonAPI" numpy` and use plain `python`:

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
client.wait_for_renderer()     # blocks until Kit has attached; returns what the renderer serves
```

`PythonAPI/examples/omniverse_quickstart.py` is a commented 79-line script that saves an rgb, a depth and a semantic
frame.

## 4. Look at the frame

Open `out/tutorial-first-frame/rgb.png` (1280 × 720). The frame from the run above:

![The tutorial's first frame: an elevated view along Amsterdam Avenue with crosswalks on all four legs, a left-turn arrow and the word ONLY on the near lane](/img/howto/install-first-frame.jpg)

The camera is 18 m up and about 42 m south-west of the junction, looking north-east. The near lane carries the white
left-turn arrow and `ONLY`; crosswalks cross all four legs; two pedestrians walk on the near-left sidewalk.

## 5. Add the semantic plane

```bash
uv run --with-editable "$REPO/PythonAPI" --with numpy python \
    "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_frame.py"
```

The script does steps 1 to 3 as above, sets synchronous mode with a 0.05 s step, and spawns `sensor.camera.rgb` and
`sensor.camera.semantic_segmentation` at the same pose, 1280 × 720, field of view 75°. Two sensors at one pose form one
group: the core asks the renderer for one draw and both images carry the same frame number. The script ticks until both
images have the frame number `world.tick()` returned, then saves them and prints the five most frequent classes.

```text
connected  : core 0.1.0 / client 0.3.0; renderers ['omniverse']
loaded     : True around junction 1022_-2910 at (1011.7, 2910.3, 3.4)
cameras    : rgb=104 semantic=105 at one pose (1280x720, fov 75)
tick 1     : frame 5; rgb frame 5, semantic frame 5
classes    : building 46.6%, road 19.7%, sidewalk 13.0%, vegetation 9.6%, road_marking 5.1%
wrote      : /path/to/valdrada/out/tutorial-frame/rgb.png (1280x720)
wrote      : /path/to/valdrada/out/tutorial-frame/semantic.png (1280x720)
done       : frame 5 in 8.9 s
```

Actor ids and the frame number depend on what ran before; the shape of the output stays the same. `semantic.png` has
one palette colour per class id. The palette and the id table are in [Semantic classes](/reference/semantic-classes).
Large black regions would mean unlabelled ground; the renderer releases some ground classes and the core fills them in
from its own ground geometry ([Choose where ground classes come from](/how-to/choose-ground-class-source)).

## Timings

| Step | Time |
| --- | --- |
| Core ready | about 10 s |
| Kit attached (`docker compose up -d` returns after about 10 s; the launcher returns here) | 9 to 13 min |
| `tutorial_first_frame.py` on a warm renderer | 11 s |
| First capture of a fresh renderer, once | 1 to 3 min extra |
| Later frames | about 0.2 s each |
| `docker compose down` or `run_omniverse.py --stop` | up to 20 s |

## If it fails

| Symptom | Cause | Fix |
| --- | --- | --- |
| launcher exits 2: `another Kit / Isaac Sim is running` | one Kit at a time | `docker rm -f <name>` for the container it names |
| launcher exits 2: `the GPU is busy` | under 8 GiB of GPU memory free | stop what `nvidia-smi` lists, or pass `--force` |
| launcher exits 2: port taken | another process holds port 2000 | `run_omniverse.py --port 2021`, and `--port 2021` on each script |
| launcher exits 2: `missing exports` | `out/usd/` is not built | step 0 of [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer#_0-one-time-setup) |
| launcher exits 1 and prints log lines | the container died before it attached | [Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes) |
| script raises `needs_renderer` | your own script called `sensor.listen` or `world.tick()` with no usable renderer: Kit had not attached yet, or it detached (the tutorial scripts wait up to 900 s in `client.wait_for_renderer()` first) | wait for the launcher to return, or call `client.wait_for_renderer()` first |
| script cannot connect to `127.0.0.1:2000` | no core on that port, or `docker compose up -d` stopped it (missing `data/tiles`, port taken) | `docker compose ps` and `docker compose logs core`; with the launcher, `run_omniverse.py --status` |
| `docker compose up -d` fails: `dependency failed to start` | `preflight` found a running Kit (`docker compose logs preflight`), or the core exited | stop the other Kit, or fix what the log says |
| `ModuleNotFoundError: No module named 'spatialtwin'` | the package is not on that Python's path | run with `uv run --with-editable "$REPO/PythonAPI" --with numpy python your_script.py`, or `pip install -e "$REPO/PythonAPI"` |

## Next

Leave the core and the container running for [See labels and depth in Omniverse](/tutorials/labels-and-depth). To stop
now: `docker compose down` (or `tools/usd/omniverse/run_omniverse.py --stop` if you used the launcher).
