---
title: Connect Python to the Omniverse renderer
kind: how-to
---

# Connect Python to the Omniverse renderer

Goal: a Python script that imports `spatialtwin` and gets RGB, depth and semantic frames drawn by Isaac Sim (Omniverse
Kit) from the live vehicles and walkers. One command starts everything; the script uses one address,
`spatialtwin.Client("127.0.0.1", 2000)`.

## What runs where

```mermaid
flowchart LR
  S["<b>your script</b><br/>import spatialtwin"]
  C["<b>core</b> (node)<br/>simulates the city<br/>draws nothing"]
  K["<b>renderer</b> (Docker: Isaac Sim 4.5 / Kit)<br/>draws the frames"]
  S -- "Valdrada API · 127.0.0.1:2000" --> C
  K -- "valdrada.render/0 · the same port" --> C
```

Three processes, one TCP port (default 2000). The core listens on it. Your script and the renderer are both clients of
that port: the script asks for a camera, the core hands the renderer the camera pose and the live actors, the renderer
sends the pixels back. **Your script never talks to Omniverse, and the renderer needs no port of its own.** The renderer
attaches last, because Kit opens the whole stage first (the 24-tile block, or nothing with `--stream`); until then the core is up and a camera has nobody to
answer it.

## 0. One-time setup

You need Linux x86-64, an NVIDIA GPU (the measured one is a 24 GB RTX 3090), Docker with the NVIDIA runtime, `node` 20 or
newer, `uv` (or `pip`) and about 32 GB of RAM (Kit held about 24 GB in the measured session). Run everything from the
root of the checkout:

```bash
cd /path/to/valdrada
export REPO="$PWD"
```

**a. Get the USD export.** The finished export is public: skip the rest of this step and run
`uv run --with huggingface_hub python tools/usd/fetch_usd.py` instead (no account); it downloads and verifies
`out/usd/`. A Google Drive zip of the same files works too ([Get the prebuilt USD assets](/how-to/get-the-usd-assets)).
Otherwise **export the city to USD** (OpenUSD, the file format Kit opens) yourself. About 15 minutes and 1 to 2 GB under `out/usd/`; it
needs the compiled tiles from [Build the city from source](/how-to/build-from-source) and no GPU. Each line is one
step of [Export the city to USD](/how-to/export-usd), which explains them:

```bash
uv run --with "opencv-python-headless<5" --with numpy python tools/usd/hdr_to_exr.py
uv run --with usd-core --with numpy --with pillow python tools/usd/city_to_usd.py \
    --center-lat 40.80955 --center-lon -73.95905 --radius-tiles 2 --no-furniture          # about 12 min
uv run --with usd-core --with numpy --with pillow python tools/usd/trees_to_usd.py \
    --center-lat 40.80955 --center-lon -73.95905 --radius-tiles 2
uv run --with usd-core --with numpy --with pillow python tools/usd/furniture_to_usd.py
uv run --with usd-core --with numpy --with pillow python tools/usd/far_to_usd.py --radius-m 8000
uv run --with usd-core python tools/usd/label_semantics.py
```

Then the recorded traffic, the vehicle and walker models and the composed stage (steps 5 to 7 of that page). The recording
needs a headless core on port 2011 for about a minute; the rest runs from the recording:

```bash
env -u DISPLAY node tools/core/serve.mjs --port 2011 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0 &
uv run --with usd-core --with numpy --with pillow --with meshoptimizer python tools/usd/sim_to_usd.py
kill %1
uv run --with usd-core --with numpy --with pillow --with meshoptimizer python tools/usd/glb_to_usd.py --npz out/usd/sim/sim_recording.npz
uv run --with usd-core --with numpy --with pillow --with meshoptimizer python tools/usd/sim_to_usd.py --from-npz out/usd/sim/sim_recording.npz
uv run --with usd-core --with numpy --with pillow --with meshoptimizer python tools/usd/vehicles_to_usd.py
uv run --with usd-core --with numpy --with pillow --with meshoptimizer python tools/usd/walkers_to_usd.py
uv run --with usd-core python tools/usd/compose_scene.py
```

When they are done, these three files exist:

```bash
ls out/usd/scene.usda out/usd/vehicles/vehicles.json out/usd/walkers/manifest.json
```

**b. Build the renderer image** (once). About 13 minutes; it produces `valdrada-omniverse:4.5.0` (17.8 GB):

```bash
docker compose -f tools/usd/omniverse/docker/docker-compose.yml build
```

**c. Install the Python package.** Nothing to install if you run scripts with `uv run --with-editable` as below. For
plain `python`, install it once: `pip install -e "$REPO/PythonAPI" numpy`. `numpy` is needed only for the depth PNG.

## 1. Start the core and the renderer

```bash
tools/usd/omniverse/run_omniverse.py
```

It starts the core, starts the container, prints Kit's progress and exits 0 when the core lists the renderer. The first
run takes 9 to 13 minutes, nearly all of it Kit opening the stage; the silent stretch in the middle is normal, so do not
restart it. Output, trimmed:

```text
core: starting on 127.0.0.1:2000 (the world takes about 10 s)
[0:10] core: ready on 127.0.0.1:2000 (log /tmp/valdrada-omniverse-1000/core-2000-20261210-101530.log)
renderer: starting container valdrada-omni-renderer (shader cache warm)
[0:22] SimulationApp ready in 10.7 s
[0:22] stage      : opening /workspace/valdrada/out/usd/scene.usda (0.0 MB)
[1:12] still starting (Kit is loading the stage; no news is normal): …
[12:25] stage      : open after 723.1 s (…)
[12:43] renderer   : ready, attaching to 127.0.0.1:2000 (outputs rgb, semantic, instance, depth, labels)
renderer: omniverse valdrada_omni 0.1.0; outputs rgb, …; max image 3840x2160; GPU NVIDIA GeForce RTX 3090; tier high

READY in 12:45. Use this address in your script (the only one):
    client = spatialtwin.Client("127.0.0.1", 2000)
```

Both processes keep running in the background after the command returns. Run it again any time: while they run it only
prints the address. `max image 3840x2160` is the size the renderer declares; a capture can ask for up to 8192 per axis.

## 2. Connect from your script

The first lines of every script that uses the renderer:

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
print(client.wait_for_renderer(timeout=900))
```

```text
omniverse valdrada_omni 0.1.0 on NVIDIA GeForce RTX 3090 at 127.0.0.1:2000: serves rgb, semantic, instance, depth, labels, up to 3840x2160
```

After step 1 this returns at once. In a script that starts before the renderer is up (a notebook, a CI job) it blocks
until Kit attaches, or raises `SpatialTwinError('needs_renderer', …)` that says what to start. `progress=print` prints a
line at once and every 15 s while it waits. `client.get_renderer_info()` never waits; it returns `name`, `gpu`,
`outputs` and `max_size`.

## 3. Run the example

[`PythonAPI/examples/omniverse_quickstart.py`](https://github.com/mkturkcan/valdrada/blob/main/PythonAPI/examples/omniverse_quickstart.py)
is 79 commented lines. It connects, waits for the renderer, spawns an RGB, a semantic and a depth camera at one pose over
W 120th St & Amsterdam Ave, ticks the world up to ten times until all three frames arrive, waits for the city tiles round
the camera, ticks once more and saves the frames:

```bash
uv run --with-editable "$REPO/PythonAPI" --with numpy python "$REPO/PythonAPI/examples/omniverse_quickstart.py" --port 2000
```

The same line runs a script of your own. With the editable pip install, plain `python your_script.py` does it too.

```text
omniverse valdrada_omni 0.1.0 on NVIDIA GeForce RTX 3090 at 127.0.0.1:2000: serves rgb, semantic, instance, depth, labels, up to 3840x2160
rendering the first frame (the slowest one)...
loaded: True
wrote rgb.png, depth.png, semantic.png (1280x720) to /path/to/valdrada/_out/omniverse
```

The first frame takes about 1 to 3 minutes (47 s to 3 min 6 s measured): Kit compiles its materials on its first
capture. Later frames take about 0.2 s. `rgb.png`, `depth.png` (16-bit millimetres) and `semantic.png` (class colours)
are written to `_out/omniverse/` under the directory you ran it from. For another camera, swap the blueprint for another
`sensor.camera.*`; see [Capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth).

![The same intersection as an RGB render above and its semantic segmentation below, with a colour legend](/img/howto/hb-render-rgb-semantic.jpg)

*One pose, two of the saved planes. The semantic image is one class colour per pixel: building grey, road purple,
sidewalk magenta, vegetation olive, sky blue, road markings white. The geometry lines up with the RGB; compare the
crosswalk, the `ONLY` arrow and the traffic lights.*

## 4. Stop everything

```bash
tools/usd/omniverse/run_omniverse.py --stop
```

```text
stopping container valdrada-omni-renderer (Kit gets up to 20 s)
renderer log kept in /tmp/valdrada-omniverse-1000/renderer-20261210-113012.log
stopping the core on port 2000 (pid 1250084)
stopped.
```

It stops the container and the core it started; a core you started yourself is left alone.

## Check it worked

- `tools/usd/omniverse/run_omniverse.py --status` ends with `result    : ATTACHED, exit 0`.
- `client.get_renderer_info().name` is `omniverse`, and `client.wait_for_renderer()` returns at once.
- `_out/omniverse/rgb.png` shows the intersection, and the building, road and sidewalk colours in `semantic.png` line up
  with it.

## Expected timings

| Phase | Time |
| --- | --- |
| Core ready | about 10 s |
| Kit starts (`SimulationApp ready`) | 10 to 12 s |
| Stage parsed | 17 to 20 s |
| Stage open (the silent phase) | 9 to 12 min (536, 539, 579 and 723 s in four runs) |
| Warm-up render, then `renderer: ready` | 10 to 15 s |
| **Command to renderer attached** | **9 to 13 min** (`READY in 9:31`, `9:36` and `12:45` in three runs) |
| First frame after that | once, about 1 to 3 min (47 s, 59 s and 3 min 6 s in three runs); then about 0.2 s per frame |
| `--stop` | up to 20 s, plus the log copy |

The stage open dominates and shrinks little with a warm shader cache; a new cache volume adds shader compilation on top
([Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes)). The launcher gives up after 30 minutes (`--timeout`);
`wait_for_renderer(timeout=900)` after 15. Raise either on a slower machine.

![Startup sequence in three lanes: Node core, Isaac Sim container and Python API, ending in render.hello and the first capture](/diagrams/howto-hb-renderer-startup.svg)

*What the two background processes do before the first frame, from a cold cache: `SimulationApp` 12.0 s, stage parse
17.5 s, `stage open after 579.0 s`, then the semantic table and a 13.4 s warm-up render before `render.hello`.*

## If it does not work

| Symptom | Cause | Fix |
| --- | --- | --- |
| launcher exit 2: `another Kit / Isaac Sim is running` | one Kit at a time | `docker rm -f <name>` for the container it names |
| exit 2: `the GPU is busy` | under 8 GiB of GPU memory free | stop the processes it lists, or `--force` |
| exit 2: `port 2000 is taken` | another process holds the port | `--port 2010`, and the same port in the script |
| exit 2: `a Valdrada core already listens` | you started a core by hand | `--attach` starts only the renderer against it |
| exit 2: `missing exports` | step 0a is not done | run 0a, or `--no-actors` |
| exit 2: the image does not exist | step 0b is not done | run 0b |
| exit 2: a stale `/dev/shm/sem.carbonite-sharedmemory` | a killed Kit left it | if no Kit is running, `--clean-shm` |
| exit 1 | the container died, or `--timeout` ran out | the launcher prints the cause; [Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes) |
| `ConnectionError: no Valdrada server on 127.0.0.1:2000` | the core is not running, or the script uses another port | `--status`; use the port the launcher printed |
| `needs_renderer` and `No renderer is attached` | the script ran before Kit attached | `client.wait_for_renderer()` first, or wait for the launcher |
| `needs_renderer` and `serves … but not …` | the renderer does not draw that plane | `client.get_renderer_info().outputs` |
| `wait_for_renderer` times out | Kit is still opening the stage, or the container died | `docker logs -f valdrada-omni-renderer` |
| the first `world.tick()` takes minutes | Kit builds its materials on the first capture | normal, once; `client.set_timeout(900)` (the default 120 s can run out) |
| `wait_until_loaded()` returns `loaded: False` | file loads are still in flight | wait and call again; the renderer log line `load : pending N` says how many |
| Ctrl-C on the launcher | it stops following, nothing is stopped | `--status`, then `--stop` |

Logs: the core's is `core-<port>-<time>.log` and a stopped container's is `renderer-<time>.log`, both in
`$TMPDIR/valdrada-omniverse-<uid>/` (`/tmp/valdrada-omniverse-1000/` for user 1000); the running renderer's is
`docker logs -f valdrada-omni-renderer`.

## Adapt the run

Flags of `run_omniverse.py`:

| Flag | Effect |
| --- | --- |
| `--port N` | the core's port, the one address your script uses (default 2000) |
| `--scene PATH` | another stage, a file inside the repository (default `out/usd/scene.usda`) |
| `--no-actors` | no vehicles or walkers; needs only the scene export |
| `--attach` | start only the renderer, against a core already running on the port |
| `--seed N` | the core's random seed (default 1) |
| `--stream` | whole city, opt-in and newer than the block scene, which stays the default and the parity reference: open `out/usd_full/scene_full.usda` with no tile loaded; the renderer loads and unloads tiles round the cameras. Needs the complete whole-city export ([Get the whole-city USD export](/how-to/get-the-whole-city-usd)); see [the whole-city run](#the-whole-city-run) |
| `--start-lat`, `--start-lon` | where the core starts (default W 120th St & Amsterdam Ave); with `--stream` anywhere in the city |
| `--timeout S` | seconds to wait for the renderer (default 1800); the processes keep running |
| `--force` | skip the GPU-memory check |
| `--clean-shm` | delete a leftover `/dev/shm/sem.carbonite-sharedmemory` when you know no Kit is running |
| `--status`, `--stop` | what is running; stop what the launcher started |

Everything after `--` goes to the renderer (`kit_host.py`); for example `run_omniverse.py -- --quality low`:

- `--quality low|medium|high|cinematic` (default `high`): the renderer's effects and sampling table; the launcher output
  shows it as `tier`.
- `--subframes N`: extra render passes per capture so the lighting settles. The default follows the quality (1 for `low`,
  2 for `medium` and `high`, 4 for `cinematic`); `1` makes captures cheaper.
- `--no-walkers`: draw the vehicles but not the walkers.
- `--cull-distance D`: also drop vehicles farther than `D` metres from the camera; use it only when the camera cannot
  resolve them.
- `--writer usd`: write actor poses through USD instead of the default path (Fabric, Kit's fast scene-data layer); try
  it if actors look wrong.
- `--aa off|taa|fxaa|dlss|dlaa` picks the anti-aliasing and defaults to `fxaa` (spatial, no history, so a moving actor leaves no temporal ghost). `--dlss 0|1|2` sets the DLSS mode and defaults to `0` (off); modes 1 and 2 cost about +28 and +60 ms per step.
- Ground classes from the core or the renderer: [Choose where ground classes come from](/how-to/choose-ground-class-source).

The Unreal renderer attaches to the same port, and the same script runs unchanged
([Rendering clients](/explanation/rendering-clients)). What each milestone adds is in
[Omniverse status and risks](/explanation/omniverse-status-and-risks).

Starting the container accepts NVIDIA's Omniverse licence agreement for you (`OMNI_KIT_ACCEPT_EULA=YES`). The launcher
refuses to start when the GPU has under 8 GiB free; a capture needs more: on the 24 GiB RTX 3090 the render product alone
used 10.3 GiB at 1920×1080 and 12.4 GiB at 3840×2160, and a 6144×6144 one ran the GPU out of memory.

## The whole city run

The default run opens the 24-tile Harlem block. To cover the rest of the city, start the stack in stream mode, with the
complete whole-city export (`--set full`, checked with `--set full --check`) and, for building lookups outside the block,
the city-wide building metadata ([Get the whole-city USD export](/how-to/get-the-whole-city-usd)):

```bash
python3 tools/usd/omniverse/run_omniverse.py --stream --start-lat 40.758 --start-lon -73.9855   # core at Times Square
```

`--start-lat` and `--start-lon` are refused when the core is already running (it cannot be moved), and a running
renderer container started with the other `--stream` setting is refused as well; `--stop` first. In stream mode the
script is the one of step 2, with these differences:

- The stage opens in seconds because nothing is loaded, and the cold start to `renderer: ready` is about 8 minutes
  (the owner's measurement on Kit; the block scene's 9 to 13 minutes in the table above is a different stage).
- Move the spectator and call `world.wait_until_loaded(timeout=300.0)`: a fresh teleport took 17 to 45 s to load and 38 to 62 s more to the first capture with actors drawn
  (67 to 97 s in all; 124 to 214 s plus 35 to 85 s before `--park`) and 65 to 75 s to load without actors in the measured runs, and a nearby move about 30 s; `-- --stream-ready-block` returns once the 3 × 3 tiles round
  each camera are in. A capture also waits, up to 60 s (`--stream-gate-s`), for the 3 × 3 tiles
  round its camera.
- Pedestrians are on, through a fixed pool of 240 slots (`--stream-walker-slots`; 0 is unbounded, which filled the GPU
  after about six teleports). At the cap a new walker takes a free slot or waits until one frees up or it is clearly nearer the
  view than the farthest drawn one; an API-spawned walker is always drawn. `-- --no-walkers` turns them off.
- Static scenery has class labels only; ask `get_building_at` or `get_buildings` for a building's identity.
- Renderer RAM is 14 to 15 GiB and the GPU 10 to 15.5 GiB over 14 teleports at 1280 × 720, with pedestrians on.

What it does and how it was measured: [How the whole city loads in Omniverse](/explanation/omniverse-streaming).

## Without the launcher

The launcher runs exactly these two commands; use them when you need different Docker flags. The core, in one terminal:

```bash
env -u DISPLAY node tools/core/serve.mjs --port 2000 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
```

Wait for `[core-api] world ready in … s`. Then the renderer, from the repository root (host network, because the core
listens on `127.0.0.1`):

```bash
docker run -d --name valdrada-omni-renderer --network host --runtime nvidia --ipc host --shm-size 8g \
  -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
  -v "$PWD":/workspace/valdrada:ro -v valdrada-omniverse_omni-cache:/opt/ov \
  --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
  /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py \
  --host 127.0.0.1 --port 2000
```

`docker logs -f valdrada-omni-renderer` shows these lines in order; the last one is the one to wait for:

```text
[m0] starting SimulationApp (headless 1280x720, create_new_stage=False, …)
[m0] SimulationApp ready in … s
[m0] stage      : opening /workspace/valdrada/out/usd/scene.usda (… MB)
[m0] stage      : open after … s (loader waited at least 5 s, …)
[m0] semantic   : releasing roof_structure labels (…) to fit the 65,533-uid table
[m0] ground     : released grass …, road …, sidewalk …, terrain … on … ground prims …
[m0] look       : sun=… sky=… tonemap=6
[m0] capture    : warm-up step … ms
[m0] renderer   : ready, attaching to 127.0.0.1:2000 (outputs rgb, semantic, instance, depth, labels)
```

On the core side the attach appears as `renderer #<id>: omniverse … (rgb, semantic, instance, depth, labels; tier high)`.
Stop with `docker stop valdrada-omni-renderer` (the renderer answers waiting captures with `renderer_exiting`, gives Kit
15 s and then exits; `docker rm -f` if it survives) and Ctrl-C in the core's terminal.
