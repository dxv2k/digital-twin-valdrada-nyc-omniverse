---
title: Connect Python to the Omniverse renderer
kind: how-to
---

# Connect Python to the Omniverse renderer

Goal: a Python script that imports `spatialtwin` and receives RGB, depth and semantic frames drawn by Isaac Sim (Omniverse
Kit) from the live vehicles and walkers. `docker compose up -d` starts the core and the renderer; the script connects with
`spatialtwin.Client("127.0.0.1", 2000)`. `tools/usd/omniverse/run_omniverse.py` (`./start`) is the alternative that runs the
core on the host.

```mermaid
flowchart LR
  S["your script on the host<br/>import spatialtwin"] -->|"API, 127.0.0.1:2000"| C
  subgraph DC["docker compose up -d (both containers on the host network)"]
    C["core<br/>node:22-slim<br/>tools/core/serve.mjs<br/>simulates, draws nothing"]
    K["renderer<br/>valdrada-omniverse:4.5.0<br/>kit_host.py in Isaac Sim 4.5"]
    P["preflight<br/>runs once: stale /dev/shm semaphore"]
  end
  K -->|"render.hello, then render.state and render.capture, same port"| C
  P -.->|"before the renderer starts"| K
  D[("data/<br/>tiles, models, textures")] -->|"read-only"| C
  U[("out/usd/scene.usda<br/>(OpenUSD export)")] -->|"read-only, read at start"| K
```

The core listens on the port. Your script and the renderer are both clients of it: the script asks for a camera, the core
sends the renderer the camera pose and every actor's pose each tick, and the renderer sends the pixels back. The renderer
attaches last, because Kit opens the whole stage first; until it attaches, the core answers everything except sensor
captures, which fail with `needs_renderer`.

## 0. One-time setup

Needs: Linux x86-64, an NVIDIA GPU (measured on a 24 GB RTX 3090), Docker with the compose plugin and the NVIDIA runtime,
`uv` (or `pip`; `node` 20 or newer only for the launcher or a core run by hand) and enough RAM for Kit (its resident memory was 18.1 to 18.7 GB on the 24-tile stage,
[measured](/how-to/iterate-with-the-dev-kit-session#measured)). Run everything from the root of
the checkout:

```bash
cd /path/to/valdrada
export REPO="$PWD"
```

**a. Get the USD export.** Download the finished export with
`uv run --with huggingface_hub python tools/usd/fetch_usd.py` (no account; it downloads and verifies `out/usd/`), or use
the Google Drive zip of the same files ([Get the prebuilt USD assets](/how-to/get-the-usd-assets)). To build it
yourself, run the steps below: about 15 minutes and 1 to 2 GB under `out/usd/`, from the compiled tiles of
[Build the city from source](/how-to/build-from-source), no GPU. Each line is one step of
[Export the city to USD](/how-to/export-usd):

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

When they are done, these three files exist (they are the ones the launcher checks for):

```bash
ls out/usd/scene.usda out/usd/vehicles/vehicles.json out/usd/walkers/manifest.json
```

**b. Get the compiled city for the core** (`data/tiles`, `data/models`, `data/textures`, about 4.8 GB): README step 2
(`hf download mehmetkeremturkcan/valdrada ...`).

**c. Build the renderer image** (once; `docker compose up -d` does it too when the image is missing). About 13 minutes; it
produces `valdrada-omniverse:4.5.0` (17.8 GB):

```bash
docker compose build renderer
```

**d. Install the Python package.** Nothing to install if you run scripts with `uv run --with-editable` as in step 3. For
plain `python`, install it once: `pip install -e "$REPO/PythonAPI" numpy`. `numpy` is needed only for the depth PNG.

## 1. Start the core and the renderer

```bash
docker compose up -d
docker compose logs -f renderer          # optional: follow Kit; Ctrl-C leaves it running
```

Compose starts three services, in this order (`docker-compose.yml` in the repository root):

1. `core` (image `valdrada-core:node22`, built from `tools/core/Dockerfile`): `node tools/core/serve.mjs --port 2000 --host
   127.0.0.1 --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0`, repository mounted read-only at
   `/workspace/valdrada`, host network. The image holds Node 22 and the three npm packages, installed from
   `package-lock.json` at build time, so the host needs no Node and no `npm install`; a `node_modules` folder in the checkout,
   if there is one, is used first. The core exits with the fix when `data/tiles` is missing. Its healthcheck passes when it
   answers `server.status` with `ready`.
2. `preflight` (the Omniverse image, one-shot): removes a stale `/dev/shm/sem.carbonite-sharedmemory` when no process on the
   host holds it, and fails, so that the renderer does not start, when one does (a Kit is running). When the scan cannot
   be completed, `CLEAN_SHM=1 docker compose up -d` says "no Kit is running, delete it".
3. `renderer` (image `valdrada-omniverse:4.5.0`, host network, `--runtime nvidia`, `--ipc host`, `--shm-size 8g`, the
   repository read-only and the volume `valdrada-omniverse_omni-cache` at `/opt/ov`, the same as the launcher's `docker run`):
   starts when the core is healthy and `preflight` succeeded, refuses at once with the fix when `out/usd/scene.usda` is
   missing, and runs `kit_host.py`.

`docker compose up -d` returns after about 10 s. The renderer attaches 9 to 13 minutes later, after Kit has opened the stage;
the log is silent for most of that and a restart does not help. Wait for it from your script (step 2), or until
`docker compose logs renderer` prints `renderer   : ready, attaching to`. Settings are environment variables or a `.env` file
next to `docker-compose.yml`:

| Variable | Default | Effect |
|---|---|---|
| `PORT` | `2000` | the one port both programs use on `127.0.0.1` |
| `START_LAT`, `START_LON` | `40.80955`, `-73.95905` | the core's start position |
| `SEED` | `1` | the core's random seed |
| `STREAM` | `0` | `1`: `kit_host.py --stream` and `out/usd_full/scene_full.usda` ([the whole city run](#the-whole-city-run)) |
| `RENDERER_ARGS` | empty | more `kit_host.py` flags, split on spaces: `RENDERER_ARGS="--subframes 1 --no-actors"` |
| `CLEAN_SHM` | `0` | `1`: delete the semaphore even when the process scan could not be completed |

`docker compose up -d core` starts the core alone. What the launcher does that compose does not: it refuses when another Kit
is running (compose: `preflight` fails on a held semaphore only), when the GPU has under 8 GiB free, or when the port is taken
(compose: the core exits with `cannot listen`; see `docker compose logs core`); it prints Kit's progress and the container's
last log lines when it dies; and it takes `--start-lat`, `--start-lon`, `--scene` and `--stream` as flags. Run one or the
other, not both: only one Kit runs at a time and both use the port.

### The launcher (the core runs on the host)

```bash
./start                      # or: npm start, or: tools/usd/omniverse/run_omniverse.py
```

Needs `node` 20 or newer and `npm install`. The launcher does these things in order:

1. Checks that Docker and the image exist, the three export files exist, no other Kit or Isaac Sim is running, the GPU
   has at least 8 GiB free and the port is free. A failed check exits with code 2 and prints the fix.
2. Starts `node tools/core/serve.mjs --port 2000 --host 127.0.0.1 --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0`
   and waits until the core reports ready.
3. Starts the container `valdrada-omni-renderer` (image `valdrada-omniverse:4.5.0`, host network, repository mounted
   read-only at `/workspace/valdrada`) running `kit_host.py`.
4. Follows the container's log until `kit_host.py` prints `renderer   : ready, attaching to` (the line it prints as it
   connects to the core and sends `render.hello`), then waits until the core lists the renderer, and exits 0.

The first run takes 9 to 13 minutes, nearly all of it Kit opening the stage; the silent stretch in the middle is normal,
so do not restart it. Output, trimmed:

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

Both processes keep running in the background after the command returns. Running it again while they run only prints the
address. `max image 3840x2160` is the size the renderer declares; a capture can ask for up to 8192 per axis.

## 2. Connect from your script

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

`PythonAPI/examples/omniverse_quickstart.py`
is 79 lines. It does these things:

1. Connects and waits for the renderer.
2. Sets synchronous mode with a 0.05 s step.
3. Puts the spectator 18 m above and 42 m south-west of the junction at W 120th St & Amsterdam Ave.
4. Spawns an RGB, a semantic and a depth camera at that pose.
5. Calls `world.tick()` up to ten times until all three frames arrive (Kit's first capture compiles its materials).
6. Calls `world.wait_until_loaded(timeout=60)`, ticks once more and saves the frames.

```bash
uv run --with-editable "$REPO/PythonAPI" --with numpy python "$REPO/PythonAPI/examples/omniverse_quickstart.py" --port 2000
```

The same line runs a script of your own. With the editable pip install, plain `python your_script.py` does it too.

```text
omniverse valdrada_omni 0.1.0 on NVIDIA GeForce RTX 3090 at 127.0.0.1:2000: serves rgb, semantic, instance, depth, labels, up to 3840x2160
rendering the first frame (the slowest one)...
loaded: {'loaded': True, 'seconds': …, 'tiles': …, 'macro': …}
wrote rgb.png, depth.png, semantic.png (1280x720) to /path/to/valdrada/_out/omniverse
```

The first frame takes 47 s to 3 min 6 s (three measured runs). Later frames take about 0.2 s. `rgb.png`, `depth.png`
(16-bit millimetres) and `semantic.png` (class colours) are written to `_out/omniverse/` under the directory you ran
it from. For another camera, swap the blueprint for another `sensor.camera.*`; see
[Capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth).

![The same intersection as an RGB render above and its semantic segmentation below, with a colour legend](/img/howto/hb-render-rgb-semantic.jpg)

*One pose, two of the saved planes. The semantic image is one class colour per pixel: building grey, road purple,
sidewalk magenta, vegetation olive, sky blue, road markings white. Compare the crosswalk, the `ONLY` arrow and the
traffic lights with the RGB.*

## 4. Stop everything

```bash
docker compose down                   # started with docker compose
./start --stop                        # started with the launcher (npm run stop)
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
| Command to renderer attached | 9 to 13 min (`READY in 9:31`, `9:36` and `12:45` in three runs) |
| First frame after that | once, 47 s, 59 s and 3 min 6 s in three runs; then about 0.2 s per frame |
| `--stop` | up to 20 s, plus the log copy |

The stage open dominates and shrinks little with a warm shader cache; a new cache volume adds shader compilation on top
([Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes)). The launcher gives up after 30 minutes (`--timeout 1800`);
`wait_for_renderer(timeout=900)` gives up after 15. Raise either on a slower machine.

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
| `wait_until_loaded()` returns a dict whose `['loaded']` is `False` | file loads are still in flight | wait and call again; the renderer log line `load : pending N` says how many |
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
| `--stream` | whole city: open `out/usd_full/scene_full.usda` with no tile loaded; the renderer loads and unloads 512 m tile payloads round the cameras. Needs the whole-city export ([Get the whole-city USD export](/how-to/get-the-whole-city-usd)); see [the whole-city run](#the-whole-city-run) |
| `--start-lat`, `--start-lon` | where the core starts (default W 120th St & Amsterdam Ave); with `--stream` anywhere in the city |
| `--timeout S` | seconds to wait for the renderer (default 1800); the processes keep running |
| `--force` | skip the GPU-memory check |
| `--clean-shm` | delete a leftover `/dev/shm/sem.carbonite-sharedmemory` when you know no Kit is running |
| `--status`, `--stop` | what is running; stop what the launcher started |

Everything after `--` goes to the renderer (`kit_host.py`); for example `run_omniverse.py -- --quality low`:

| `kit_host.py` flag | Effect |
| --- | --- |
| `--quality low\|medium\|high\|cinematic` | ambient occlusion, global illumination, reflection and texture settings (default `high`); the launcher output shows it as `tier` |
| `--subframes N` | extra render passes per capture so the lighting settles; default 1 for `low`, 2 for `medium` and `high`, 4 for `cinematic` |
| `--no-walkers` | draw the vehicles but not the walkers |
| `--cull-distance D` | also drop vehicles farther than `D` metres from the camera (default 0, off); use it only when the camera cannot resolve them |
| `--writer fabric\|usd` | how actor poses are written into the stage; default `fabric` (Kit's fast scene-data layer); try `usd` if actors look wrong |
| `--aa off\|taa\|fxaa\|dlss\|dlaa` | anti-aliasing, default `fxaa` (spatial, no history, so a moving actor leaves no temporal ghost) |
| `--dlss 0\|1\|2` | DLSS mode, default 0 (off); modes 1 and 2 cost about 28 and 60 ms more per step |

Where the ground classes come from: [Choose where ground classes come from](/how-to/choose-ground-class-source). What each
milestone of the renderer added: [Omniverse status and risks](/explanation/omniverse-status-and-risks).

Starting the container accepts NVIDIA's Omniverse licence agreement for you (`OMNI_KIT_ACCEPT_EULA=YES`). The launcher
refuses to start when the GPU has under 8 GiB free; a capture needs more: on the 24 GiB RTX 3090 the render product alone
used 10.3 GiB at 1920×1080 and 12.4 GiB at 3840×2160, and a 6144×6144 one ran the GPU out of memory.

## The whole city run

The default run opens the 24-tile Harlem block. `--stream` opens the whole city instead. It needs the complete
whole-city export (`--set full`, checked with `--set full --check`) and, for building lookups outside the block, the
city-wide building metadata ([Get the whole-city USD export](/how-to/get-the-whole-city-usd)):

```bash
STREAM=1 START_LAT=40.758 START_LON=-73.9855 docker compose up -d         # core at Times Square
./start --stream --start-lat 40.758 --start-lon -73.9855                   # the same with the launcher
```

`--start-lat` and `--start-lon` are refused when the core is already running (it cannot be moved), and a running
renderer container started with the other `--stream` setting is refused as well; `--stop` first. In stream mode the
script is the one of step 2, with these differences:

| Aspect | In stream mode |
| --- | --- |
| Stage open | opens in seconds because nothing is loaded; cold start to `renderer: ready` is about 8 minutes (the owner's measurement; the 9 to 13 minutes above is the block scene) |
| Moving the spectator | call `world.wait_until_loaded(timeout=300.0)`. Measured over 14 teleports between seven places (log `e2e_fix2.log`, `--park` on, the default): the first place took 137.6 s; after that `wait_until_loaded` returned in 17 to 45 s and the first capture took 38 to 62 s more |
| Captures | a capture waits up to 60 s (`-- --stream-gate-s`) for the 3 × 3 tiles round its camera; `-- --stream-ready-block` makes `wait_until_loaded` return once those 3 × 3 tiles are in |
| Pedestrians | on, through a fixed pool of 240 slots (`-- --stream-walker-slots`; 0 is unbounded, which filled the GPU after about six teleports). A walker spawned through the API is always drawn; `-- --no-walkers` turns them off |
| Scenery | static scenery has class labels only; ask `get_building_at` or `get_buildings` for a building's identity |
| Memory | renderer RAM 14 to 15 GiB and GPU 10 to 15.5 GiB over 14 teleports at 1280 × 720, with pedestrians on |

How the tiles are chosen and loaded, and how this was measured: [How the whole city loads in Omniverse](/explanation/omniverse-streaming).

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
Stop with `docker stop valdrada-omni-renderer` (`docker rm -f valdrada-omni-renderer` if it does not exit) and Ctrl-C in
the core's terminal.
