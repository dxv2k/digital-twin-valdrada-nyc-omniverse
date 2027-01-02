---
title: Command lines and environment
kind: reference
---

# Command lines and environment

Each program in a Valdrada run parses its own flags and reads its own environment variables. This page lists them: the
dataset downloader `./fetch`, the launcher `renderer/run_omniverse.py`, the core `core/serve.mjs`, the Omniverse renderer
`valdrada_omni/kit_host.py`, the check scripts that start the two, the container entrypoints, and the variables the core
and renderer modules read. Defaults are the values in the source. Flags after `--` go to `kit_host.py` on the launcher
and on the checks that accept them.

```mermaid
flowchart LR
  L["run_omniverse.py<br/>--port, --stream, --start-lat"]
  C["core/serve.mjs<br/>--port, --start-lat, --seed, --res"]
  K["kit_host.py in the container<br/>--host, --port, --quality, --stream, --aa"]
  M["core modules<br/>VALDRADA_* (V-A-L-D-R-A-D-A)"]
  P["scene.py, capture.py, env.py, stream.py<br/>VALDADA_* (V-A-L-D-A-D-A, no R), plus VALDRADA_SCENE"]
  D["docker/run.sh, entrypoint.sh, docker-compose.yml"]
  L -- "spawns node" --> C
  L -- "docker run + flags" --> K
  C --> M
  K --> P
  D --> K
```

Two prefixes that differ by one letter are in use, and they are not aliases:

| Prefix | Read by | Examples |
|---|---|---|
| `VALDADA_` (no R) | The Omniverse renderer: `kit_host.py`, `scene.py`, `capture.py`, and `entrypoint.sh` in renderer mode | `VALDADA_SCENE`, `VALDADA_REPO`, `VALDADA_CORE_HOST`, `VALDADA_CORE_PORT`, `VALDADA_RENDERER_GROUND_LABELS` |
| `VALDRADA_` (with R) | The core modules (`core/`, `sim/`), the tools and the container scripts (`entrypoint.sh`, `run.sh`, `docker-compose.yml`) | `VALDRADA_TILES`, `VALDRADA_RENDER_RADIUS`, `VALDRADA_SCENE`, `VALDRADA_SKY`, `VALDRADA_CMD`, `VALDRADA_KIT_DIR`, `VALDRADA_HOME` |

`VALDADA_SCENE` and `VALDRADA_SCENE` are two different variables: the first is read by `kit_host.py`, the second by the GUI entrypoint and the viewing service.

## Dataset downloader — `./fetch`

`./fetch` (a shell script at the repository root) downloads one folder of the public dataset `visionq-anon-2026/valdrada-nyc` and verifies it
against that folder's `MANIFEST.json`. It runs the tool in the table under `uv run --with huggingface_hub` (or `python3` when `uv` is not
installed). Flags after the name go to the tool; downloads are resumable, anonymous (an optional `HF_TOKEN` only raises rate limits),
and end with `N/N files, ... bytes: OK`.

```mermaid
flowchart LR
  F["./fetch"] -->|"core"| A["core/fetch_data.py<br/>data/tiles, models, textures"]
  F -->|"scene"| B["export/fetch_usd.py<br/>out/usd/"]
  F -->|"city"| C["export/fetch_usd.py --set full<br/>out/usd_full/"]
  F -->|"buildings"| D["metadata/fetch_building_meta.py<br/>data/data/buildings_meta/"]
  F -->|"all"| E["the four, one after the other"]
```

| Command | Tool | Folder of the dataset | Into | Size |
|---|---|---|---|---|
| `./fetch core` | `core/fetch_data.py` | `core-data/` | `data/tiles`, `data/models`, `data/textures`, and `data/MANIFEST.json` | 4,980 files, 4.84 GB |
| `./fetch scene` | `export/fetch_usd.py` | `usd-block/` | `out/usd/` | 1,732 files, 1.49 GB |
| `./fetch city` | `export/fetch_usd.py --set full` | `usd-city/` | `out/usd_full/` | 31,068 files, 10.1 GB |
| `./fetch buildings` | `metadata/fetch_building_meta.py` | `building-meta/` | `data/data/buildings_meta/` | 275 files, 86 MB (3,532 shards, 295 MB installed) |
| `./fetch all` | the four above, no flags | all | all | about 17 GB |

| Flag | Tools | Meaning |
|---|---|---|
| `--check`, `--deep` | all | verify what is on disk against the manifest without downloading (`--deep`: sha256 of every file) |
| `--revision TAG` | all | a tag, branch or commit of the dataset (default `main`) |
| `--dest DIR` | all | another target folder (for `buildings`, also `--stage DIR` for the downloaded archives) |
| `--repo ID` | all | another dataset repo with the same folders |
| `--only a,b` | `core` (`tiles`, `models`, `textures`), `scene` and `city` (top-level folders such as `city,far`) | fetch a subset |
| `--district NAME[,NAME]`, `--night`, `--list-districts` | `city` | one or more of the 149 districts, with the night stage, or the list |
| `--tiles block` or `--tiles=KEY,KEY` | `buildings` | only the archives that hold those tiles (`block` is the 24 Harlem tiles) |

## Core + Omniverse launcher — `renderer/run_omniverse.py`

Starts the headless core and the Omniverse container, follows Kit's start-up, exits 0 once the renderer has attached
and leaves both running; see [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer). Standard
library only. `--status` and `--stop` are mutually exclusive.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | the running container's port, else `2000` | The core's API port; the one address a script uses. `--status`/`--stop`: the running container's port or the one last started |
| `--status` | flag | off | Shows core, container, renderer, other Kit processes and GPU; exit 0 when a renderer is attached, else 1 |
| `--stop` | flag | off | Stops the container (log kept as `renderer-<time>.log`, see below) and the core it started |
| `--attach` | flag | off | Starts only the renderer, against a Valdrada core already running on `--port` |
| `--scene` | path | `out/usd/scene.usda` | Stage to open, inside the repository |
| `--no-actors` | flag | off | Passes `--no-actors` to `kit_host.py`; needs only the scene export |
| `--seed` | `int` | `1` | The core's random seed |
| `--stream` | flag | off | Whole-city mode: opens `out/usd_full/scene_full.usda` (`--scene` overrides) with no tile loaded and passes `--stream` to `kit_host.py`, which loads and unloads 512 m tile payloads round every camera. Without it the 24-tile stage opens as before; the whole-city master is refused without it |
| `--start-lat`, `--start-lon` | `float` | `40.80955`, `-73.95905` | Where the core starts (W 120th St & Amsterdam Ave); with `--stream` any point of the city. Refused when the core is reused (running stack, `--attach`) because the position would be ignored; a running container started with the other `--stream` setting is refused too |
| `--timeout` | `float` | `1800` | Seconds to wait for the renderer before giving up (the processes keep running) |
| `--force` | flag | off | Skips the GPU-memory check (under 8 GiB free refuses) |
| `--clean-shm` | flag | off | Deletes `/dev/shm/sem.carbonite-sharedmemory` even when the launcher cannot prove no Kit holds it; you assert that no Kit is running, and a holder it can see still refuses |

Exit codes. Start: 0 ready (or already running), 1 started but no renderer (container died or timeout), 2 refused before
starting (another Kit, busy GPU, port taken, missing exports or image, `--scene` outside the repository), 128+N when
signal N interrupts it (130 Ctrl-C, 143 SIGTERM; the core and the container keep running). `--status`: 0 a renderer is
attached, 1 none is, 2 refused. `--stop`: 0 done (also when there was nothing to stop), 2 refused.

State and logs live in `$TMPDIR/valdrada-omniverse-<uid>/` (`/tmp/valdrada-omniverse-1000/` for user 1000; mode 0700):
`state.json`, `core-<port>-<time>.log` for each core the launcher starts, and `renderer-<time>.log`, saved from the
container before `--stop` or the next start removes it.

## Headless core — `core/serve.mjs`

`node core/serve.mjs [options]`. The core loads `sim/api/bridge.js` against the headless world of
`core/api/session.mjs`; it has no GPU and no window. Sensor data is answered with `needs_renderer` until a renderer
attaches.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2000` | TCP port; a failed listen exits with code 2 |
| `--host` | `str` | `127.0.0.1` | Bind interface |
| `--start-lat` | `float` | `40.80955` | Start latitude |
| `--start-lon` | `float` | `-73.95905` | Start longitude |
| `--time` | `str` | `day` | Time of day: `day`, `golden`, `dusk`, `night` |
| `--res` | `WxH` | `1280x720` | Draw size the simulation reports; the default camera `image_size_x`/`image_size_y` |
| `--quality` | `str` | `high` | `medium` sets `crowdlod=15,45` in the query it builds; no module under `sim/` or `core/` reads that key |
| `--pedestrians` | `str` | `photoreal` | `procedural` loads no walker variants (`core/api/session.mjs`), so `sim/api/bridge.js` offers one procedural walker blueprint |
| `--seed` | `int` | `1` | Seed of the simulation's random stream: the same requests give the same world |
| `--idle-fps` | `float` | `0` | Frames of `dt = 0` per second between ticks, keeping streaming going; 0 means the world moves only when a request steps it |
| `--verbose` | flag | off | Logs every API method at the core server |
| `--log` | path | none | Appends timestamped `[core-api]` lines to this file |

`serve.mjs` turns these options into one query string and installs it as `globalThis.location.search` before it imports
the simulation; that is how the modules under `sim/` receive the start position, the time of day, the draw size and the
ambient pedestrian target (`pedtarget=520`). It reads no `VALDRADA_*`/`VALDADA_*` variable
itself; the core modules it loads read the variables listed under [Core environment](#core-environment). `SIGINT` and
`SIGTERM` close the session and the server.

## Omniverse renderer — `kit_host.py`

Runs inside Isaac Sim 4.5/Kit 106.5, normally through the container entrypoint. It creates a headless
`SimulationApp`, opens the stage (`scene.py`), attaches to the core as the renderer named `omniverse` (`client.py`)
and serves captures (`capture.py`).

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--host` | `str` | `127.0.0.1` | Core host |
| `--port` | `int` | `2000` | Core renderer port |
| `--quality` | `low`\|`medium`\|`high`\|`cinematic` | `high` | RTX tier and the `tier` sent in `render.hello`; `high` is Kit 106.5's own state and writes nothing |
| `--gpu` | `int` | unset | Render GPU index, passed to `SimulationApp` as `active_gpu` (Kit `/renderer/activeGpu`); unset = the first GPU |
| `--quality-flag` | path | none | A/B file whose text names a tier, re-applied when it changes; changes the RTX settings, not the hello's `tier` |
| `--scene` | path | `$VALDADA_SCENE` or `out/usd/scene.usda` | Stage to open |
| `--repo` | path | `$VALDADA_REPO` or the file's repository | Repository root |
| `--width` | `int` | `1280` | SimulationApp window width (warm-up product size) |
| `--height` | `int` | `720` | SimulationApp window height |
| `--subframes` | `int` | the tier's: 1/2/2/4 | Replicator `rt_subframes` per capture; S1 used 2 with AA off |
| `--aa` | `fxaa`\|`off`\|`taa`\|`dlss`\|`dlaa` | `fxaa` | `/rtx/post/aa/op`: 2 (FXAA, spatial; a lamp change shows on the next frame), 0, 1 (TAA), 3 (Kit's own DLSS-family profile, which smears a lamp change over many frames) or 4 (DLAA) |
| `--dlss` | `0`\|`1`\|`2` | `0` | `/rtx/post/dlss/execMode`; 1/2 cost about +28/+60 ms per step |
| `--state-every` | `int` | `100` | Log every Nth `render.state` when counts hold |
| `--load-timeout` | `float` | `300.0` | Seconds to wait for the stage's file loads |
| `--no-scene` | flag | off | Debug: skip the stage (empty world, no tiles) |
| `--stream` | flag | off | Whole-city mode: open the master (`out/usd_full/scene_full.usda`) with nothing loaded, ask the core for the cameras (`load_cameras`) and load/unload tile payloads (`valdrada_omni/stream.py`): at most 2 in and 4 out per `app.update()`, load within 1,358 m and unload past 1,678 m of any camera, at most 49 tiles / 8,000 buildings, far cells (512 m pieces of the 2,048 m far tiles, `far_cells.json`) hidden exactly while their near tile is in; a capture waits for the 3x3 tiles round its camera |
| `--stream-max-tiles`, `--stream-max-buildings`, `--stream-uid-budget` | `int` | `49`, `8000`, `36000` | `--stream` caps on resident near tiles, their buildings and the entries they take in Kit's semantic uid table (a tile's `uids.total` + `trees` + `furniture` of its `meta/<key>.json`, a far tile 64); the 3x3 tiles round each camera are exempt from the building and uid caps (only `--stream-max-tiles` can cut them, and a cut counts as pending) |
| `--stream-table-recycle` | `int` | `44000` | `--stream`: Kit's semantic uid table (65,533 entries) is filled by every drawn tile and no unload empties it; at this fill the render product is recreated (about 3 s, the next capture builds it), which does. 0 never: after about 50 tile loads every plane (RGB, depth, semantic) then comes back empty for good |
| `--stream-loads`, `--stream-unloads` | `int` | `2`, `4` | `--stream` payloads in and out per chunk |
| `--stream-box` | 4 `float` | none | `--stream`: load every near tile that touches the box (X0 Z0 X1 Z1, metres, x east, z south) before the renderer is ready, and keep them; needs `--no-labels` |
| `--no-labels` | flag | off | Serve `rgb` and `depth` only: no uid table, no tile caps, depth to the far plane; parked cars are drawn as instancers |
| `--look` | path | none | Fixed daylight look: the `isaac.look` block of the YAML file; turns the environment presets, exposure control and night layer off |
| `--stream-far-radius` | `float` | `8000` | `--stream`: metres within which far cells are shown (0: none) |
| `--stream-far-hide-min-near` | `int` | `1` | `--stream`: with `far_cells.json` beside the master, a far cell (one 512 m piece of a 2,048 m far tile) is hidden exactly while its near tile is in (any value above 0); without it the whole far tile goes out once this many of its near tiles are in; 0 never hides anything (far shells overlap the near buildings) |
| `--stream-gate-s` | `float` | `60` | `--stream`: longest a capture waits for its camera's tiles |
| `--no-actors` | flag | off | M0 behaviour: draw no vehicles or walkers, no pools or Fabric writes |
| `--no-walkers` | flag | off | Draw vehicles but not walkers; skips the walker pool |
| `--stream-walker-slots` | `int` | `240` | `--stream`: the pedestrian pool's size, fixed (0: unbounded). Each slot is its own skinned mesh, about 11 MiB of GPU; an unbounded pool filled the 24 GiB card in six teleports. At the cap a new walker takes a free slot of any body (nothing is re-bound) and, with none free, waits: it is drawn when a slot frees up, or when it is nearer the view than the farthest drawn walker, which then waits in its place (nearest first). A walker spawned through the API (id below 1,000,000) is never left out: it takes the farthest background walker's slot |
| `--park` / `--no-park` | flag | on | `--stream`: hide a pooled vehicle or walker Fabric holds by moving it 5 km under the ground (one Fabric Set) instead of a USD visibility edit, which costs about 45 ms of the next `app.update` per prim: a teleport edited about 2,000 and stalled one update for 30 to 90 s. `--no-park` is the A/B control |
| `--stream-ready-block` | flag | off | `--stream`: `render.loaded` counts only the tiles within one tile of each camera (and the far cells), so `world.wait_until_loaded` returns when that block is in and the outer ring keeps loading behind it |
| `--stream-texture-budget` | `float` | `0` | `--stream`: share of GPU memory Kit's texture streaming may hold (`/rtx-transient/resourcemanager/texturestreaming/memoryBudget`); 0 leaves Kit's value. Measured with 0.3: no change in the GPU growth over teleports (22.2 against 21.8 GiB after four, from the flag's own help text) |
| `--glass` / `--no-glass` | flag | on | Bind the vehicles' glass to the opaque dark glossy material the live look uses; `--no-glass` keeps the prototypes' own translucent glass (the A/B control) |
| `--writer` | `fabric`\|`usd` | `fabric` | Pose writer when actors are drawn |
| `--renderer-ground-labels` | flag | off | Keep the renderer's own ground classes and tell the core not to fill; also `$VALDADA_RENDERER_GROUND_LABELS` |
| `--label-source` | `instance`\|`semantic` | `instance` | `instance` uses `instance_id_segmentation_fast`; `semantic` uses the experimental one-annotator class+`valdrada_key` path. No environment variable |
| `--instance-readout` | `fast`\|`legacy` | `fast` | `fast` reads the raw uint32 uid plane and a cached uid→path map; `legacy` calls Replicator's `get_data()`, which rebuilds the stage-wide `idToLabels` dict every capture |
| `--instance-label-budget` | `full`\|`instancers`\|`static` | `full` | Static-scenery label budget: `instancers` releases tree/furniture PointInstancer labels, `static` releases every class outside `/Sim` (simulates a merged class-only export); also `$VALDADA_INSTANCE_LABEL_BUDGET`, flag wins |
| `--amodal-cuboid` | flag | off | Opt in to the experimental projected-cuboid amodal fields |
| `--cull-union` / `--no-cull-union` | flag | on | Cull against this and the previous frame's cameras, so groups at different poses do not toggle each other's prims |
| `--cull-frustum` / `--no-cull-frustum` | flag | on | Hide vehicles outside the capture camera's frustum |
| `--cull-distance` | `float` | `0.0` | Also hide vehicles farther than this from the camera, metres; 0 off |
| `--cull-margin` | `float` | `0.0` | Extra metres added to each frustum half-space |
| `--no-env` | flag | off | M0–M2 behaviour: no preset/night/look application and no per-camera exposure |
| `--env-report` | path | none | Write the effective environment after every change (latest + 200-entry history) to this JSON path |
| `--exposure-k` | `float` | `0.0` | Additive EV calibration of Kit's exposure scale |
| `--no-night-emission` | flag | off | Disable the window emissive, the 64 street lamps and the 12 vehicle beams (the A/B control) |
| `--night-lights-flag` | path | none | Check-only A/B file: `0` none, `l` lamps only, `b` beams only, else both; windows always stay. Read at every capture |
| `--default-aerial` / `--no-default-aerial` | flag | on | The baseline look's aerial perspective (scale 0.25 from 100 m) as RTX distance fog until a take sets a look; `--no-default-aerial` is the A/B control |
| `--pt-warmup` | flag | off | Render one path-traced frame at start; its shaders compile on the first one (minutes on a cold cache) and the core waits 180 s for a capture |
| `--dev-session` | path | none | Persistent dev renderer: poll this directory for `kit_session.py` requests between messages; see [Iterate with the dev-kit session](/how-to/iterate-with-the-dev-kit-session) |

The host logs the state it receives and writes nothing into the repository: the stage and the assets are opened read-only.
A missing stage file ends the run; the link to the core (`link.py`) reconnects every second.

## Omniverse checks

### `check_m0.py`

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2012` | Port shared by the core and the renderer |
| `--ticks` | `int` | `100` | Measured ticks |
| `--container` | `str` | `m0host` | Docker container name used for the renderer |
| `--core-timeout` | `float` | `900.0` | Seconds allowed for the core's world build |
| `--renderer-timeout` | `float` | `3600.0` | Seconds allowed for Kit start, stage open and hello |
| `--load-timeout` | `float` | `300.0` | `world.wait_until_loaded` budget |
| `--scene` | path | `out/usd/scene.usda` | Stage the renderer opens; repository-relative or absolute inside the repository |

The scripts start `core/serve.mjs` and the renderer container themselves, refuse to start when the port is already
open, and run the core with `DISPLAY` removed. `check_m0.py` writes `out/spikes/m0/core.log` and `renderer.log`;
`check_m1.py` writes to `out/spikes/m1/`, and `check_m1_walkers.py` to `out/spikes/m1_walkers/`.

### `check_m1.py`

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2012` | Core/renderer port |
| `--ticks` | `int` | `200` | Measured ticks after warm-up |
| `--container` | `str` | `m1host` | Renderer container |
| `--core-timeout` | `float` | `900.0` | Core world-build budget |
| `--renderer-timeout` | `float` | `3600.0` | Kit start/open/hello budget |
| `--load-timeout` | `float` | `300.0` | `world.wait_until_loaded` budget |
| `--probe-attempts` | `int` | `6` | Paint-recycle probe spawns |
| `--warmup` | `int` | `20` | Unmeasured ticks after spawning; first-sight prim creation, Fabric attaches and shader compiles happen here |
| `--ground-labels` | `renderer`\|`core` | `renderer` | Who labels the ground: the renderer's stage (core fills nothing) or the core's ground fill |
| `--frustum-cull` / `--no-frustum-cull` | flag | on | Let the pool hide vehicles outside the capture frustum |
| `--cull-distance` | `float` | `0.0` | Extra distance cull, metres; 0 off |
| `--subframes` | `int` | `2` | Replicator subframes per capture |
| `--aa` | `off`\|`taa`\|`fxaa`\|`dlss`\|`dlaa` | `off` | Anti-aliasing mode passed to `kit_host.py` (the host's own default is `fxaa`) |
| `--dlss` | `0`\|`1`\|`2` | `0` | DLSS mode |
| `--write-budget-ms` | `float` | `10.0` | Pool-write p50 bar the run is judged against |
| `--render-radius` | `float` | `0.0` | Core render radius in metres, exported to the core as `VALDRADA_RENDER_RADIUS` (0 = the core's 300 m default) |
| `--renderer-arg` | str, repeatable | `[]` | Extra `kit_host.py` argument |
| `--scene` | path | `out/usd/scene.usda` | Stage |

### `check_m1_walkers.py`

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2013` | Core/renderer port |
| `--ticks` | `int` | `220` | Measured ticks |
| `--container` | `str` | `m1walkers` | Renderer container |
| `--walkers` | `int` | `150` | Ambient walkers set through `world.set_ambient_traffic` |
| `--warmup` | `int` | `20` | Unmeasured ticks after spawning |
| `--core-timeout` | `float` | `900.0` | Core build budget |
| `--renderer-timeout` | `float` | `3600.0` | Kit budget |
| `--load-timeout` | `float` | `300.0` | Load budget |
| `--subframes` | `int` | `2` | Replicator subframes |
| `--aa` | `off`\|`taa`\|`fxaa`\|`dlss`\|`dlaa` | `off` | Anti-aliasing |
| `--dlss` | `0`\|`1`\|`2` | `0` | DLSS |
| `--scene` | path | `out/usd/scene.usda` | Stage |
| `--renderer-arg` | str, repeatable | `[]` | Extra `kit_host.py` argument |
| `--render-radius` | `float` | `0.0` | Core render radius in metres (0 = the core's 300 m default) |

The run always passes `--renderer-ground-labels` and `VALDADA_RENDERER_GROUND_LABELS=1`.

### `check_m2.py`

The M2 acceptance run: instance and label sensors on the Omniverse renderer, a baseline without them, and the three
PythonAPI tutorials.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2080` | Core/renderer port |
| `--container` | `str` | `p1a` | Renderer container |
| `--ticks` | `int` | `8` | Measured ticks after the instance sensors are added |
| `--warmup` | `int` | `6` | Unmeasured ticks after the instance sensors are added |
| `--baseline` | `int` | `8` | Ticks of the same view without instance/label sensors |
| `--core-timeout` | `float` | `900.0` | Core build budget |
| `--renderer-timeout` | `float` | `3600.0` | Kit budget |
| `--load-timeout` | `float` | `300.0` | `world.wait_until_loaded` budget |
| `--subframes` | `int` | `2` | Replicator subframes |
| `--aa` | `off`\|`taa`\|`fxaa`\|`dlss`\|`dlaa` | `off` | Anti-aliasing |
| `--dlss` | `0`\|`1`\|`2` | `0` | DLSS |
| `--scene` | path | renderer default | Stage; must be inside the repository |
| `--renderer-arg` | str, repeatable | `[]` | Extra `kit_host.py` argument |
| `--no-tutorials` | flag | off | Skip the three PythonAPI tutorial runs |
| `--tutorial-timeout` | `float` | `900.0` | Seconds per tutorial run |

### `check_step0.py`

The first-capture and depth-identity check: six teleports, a vehicle and a walker spawned after the first capture, and
the optional stale-depth negative control.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2060` | Core/renderer port |
| `--container` | `str` | `step0` | Renderer container |
| `--subframes` | `int` | `2` | Replicator subframes |
| `--warmup` | `int` | `8` | Unmeasured ticks after the stage loads |
| `--teleports` | `int` | `6` | Teleport steps |
| `--core-timeout` | `float` | `900.0` | Core build budget |
| `--renderer-timeout` | `float` | `3600.0` | Kit budget |
| `--load-timeout` | `float` | `300.0` | Load budget |
| `--scene` | path | renderer default | Stage; must be inside the repository |
| `--renderer-arg` | str, repeatable | `[]` | Extra `kit_host.py` argument |
| `--env` | `KEY=VALUE`, repeatable | `[]` | Extra environment for the Kit host (for example `VALDADA_DEBUG_STALE_DEPTH=1`) |
| `--skip-first-capture` | flag | off | Do not run the first-capture case |
| `--negative-control` | flag | off | Run with `VALDADA_DEBUG_STALE_DEPTH=1` and pass only when `depth=LAGS` is reported; it also skips the first-capture case |

### `check_m3.py`

The M3 environment acceptance run: four presets on one fixed avenue view, exposure convergence and ±1 EV, rain
undrawn, four domes and the preset switch, window/lamp/beam A/B frames, meter and switch cost, night readability. It
mounts a writable `/m3out` for `--env-report`, passes `--night-lights-flag` and runs the two nested regressions unless
`--no-regressions`.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2220` | Core/renderer port |
| `--container` | `str` | `m3fin2` | Renderer container |
| `--ticks` | `int` | `12` | Measured captures per preset |
| `--warmup` | `int` | `10` | Unmeasured captures after each preset change |
| `--core-timeout` / `--renderer-timeout` / `--load-timeout` | `float` | `900` / `3600` / `300` s | Budgets |
| `--subframes` / `--aa` / `--dlss` | `int` / `off`\|`taa`\|`fxaa`\|`dlss`\|`dlaa` / `int` | `2` / `off` / `0` | Replicator and RTX settings |
| `--scene` | path | renderer default | Stage; must be inside the repository |
| `--renderer-arg` | str, repeatable | `[]` | Extra `kit_host.py` argument |
| `--code-overlay` | path | none | Bisect control: a directory of `valdrada_omni` (for example a `git archive` of an older commit) mounted over the repository's in the container, so Kit runs that code against this checkout's stage and exports |
| `--regressions` / `--no-regressions` | flag | on | Run `check_m2.py` and `check_m1_walkers.py` afterwards |
| `--regression-timeout` | `float` | `3600.0` | Seconds per nested regression |
| `--multiview` / `--no-multiview` | flag | on | Key, ordering and no-pinned-EV checks on three more views (parity row 42) |
| `--replay-look` / `--no-replay-look` | flag | on | Replay a synthetic take through `core/replay.mjs` (parity rows 10, 43, 46, 67) |
| `--node-path` | path | `$VALDRADA_NODE_PATH` | `NODE_PATH` for `replay.mjs` when the node module `sharp` is not installed under the repository; without `sharp` the replay stage is skipped with a reason instead of failing five runs |
| `--replay-timeout` | `float` | `900.0` | Seconds per `replay.mjs` run |
| `--replay-only` | flag | off | A/B mode: run only the replay-look stage |
| `--allow-skip` | flag | off | Accept a replay stage skipped for lack of `sharp` as exit 0; without it the skip fails the run |
| `--png-dir` | path | none | Write the frames here instead of `out/spikes/m3` |
| `--luma-only` | flag | off | A/B mode: only the four preset frames and the luma/key checks (`luma_only.json`) |
| `--lights` | str | `1` | Initial night-lights flag text: `0` none, `l` lamps, `b` beams, `1` both |
| `--night-ab` | flag | off | With `--luma-only`: night at auto exposure with the lamps and beams switched off, then on |

### `conformance_api.py`

The 37-call API conformance harness (Annex A.2; M3 exposure and API behaviour) against a core with a renderer
attached. It prints one `PASS`/`FAIL`/`UNSUPPORTED(expected)` line per call, exits non-zero only on a real `FAIL`,
and writes PNGs, take/timing JSON and `matrix.json` to `--out`.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--host` | `str` | `127.0.0.1` | Core host |
| `--port` | `int` | `2050` | Core (and renderer) port |
| `--no-renderer-port` | `int` | `0` | Port of a second core with no renderer, for the `needs_renderer` row; `0` skips it |
| `--out` | path | `out/spikes/conformance2/matrix` | Evidence directory: PNGs, `take.json`, `tick_timing.json`, `multi_group_labels.json`, `matrix.json` |
| `--settle` | `int` | `30` | Ticks after a preset or exposure change before sampling |
| `--no-large` | flag | off | Skip the large-capture row (4000×2200 and 8192×8192 tiled), for a GPU shared with other work |
| `--hello-out` | path | none | Write the renderer's `render.hello` row to this JSON file |

### `conformance_sizes.py`

The `image_size` ladder (640×360, 960×540, 1920×1080, 3840×2160, 3841×2160, 3840×2161, 4000×2200, 4096×4096, 5120×5120,
6144×6144 and 8192×8192; 11 sizes). Run it last in a session: each new render product's allocation is what can
exhaust GPU memory. A side above 4096 is rendered in tiles of at most 4096, so 8192 × 8192 is attempted rather than
refused. It prints one JSON row per size and writes `sizes.json`.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--host` | `str` | `127.0.0.1` | Core host |
| `--port` | `int` | `2050` | Core (and renderer) port |
| `--out` | path | `out/spikes/conformance2/sizes` | Output directory for `sizes.json` |

The host-only checks — `check_against_core.py`, `check_ground_classes.py`, `check_unsupported_outputs.py`,
`check_pools_host.py`, `check_walkers_pool_host.py`, `check_walkers_run_host.py`, `check_actors_parity_host.py`,
`check_outputs_host.py`, `check_ops_host.py`, `check_cull_union_host.py` — start their own core on their own `--port`
(where they need one) and need no Kit. `check_env_host.py` takes no arguments: it runs with `usd-core` and a stub
`carb` and checks the environment code — the sun intensity conversion, direction kept when omitted, look
precedence on a preset change, `film.Expo`, omitted fields keeping previous values, no-op detection, the moon at 45°,
the dome scalar, edit-target restoration after an exception, stable lamp slots, lights-off writing nothing, and the beam
origin from the bbox.

### `check_outputs_parity.py`

The outputs, protocol and operations check (parity rows 2, 9, 15, 31, 32, 37, 40, 41, 64, 65): a protocol proxy between
the core and Kit, the error codes, the guides, `depth_max`, warm frames, path tracing and the capture-size ladder up to
8192². It prints `N/N checks passed` and the failed checks again at the end, and exits 0 only if all pass.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2350` | The core's port; the renderer's proxy listens on `--port + 1` |
| `--container` | `str` | `paroutputs` | Renderer container |
| `--core-timeout` / `--renderer-timeout` / `--load-timeout` | `float` | `900` / `3600` / `300` s | Budgets |
| `--aa` | `off`\|`taa`\|`fxaa`\|`dlss`\|`dlaa` | `off` | Anti-aliasing |
| `--pt-size` | `WxH` | `640x360` | Path-traced test frame size |
| `--ref-spp` | `int` | `512` | The path tracer's reference sample count |
| `--sizes` | list | `1920x1080,3840x2160,4096x4096,5120x5120,6144x6144` | Non-RGB capture sizes to try, smallest first; the first failure ends the list |
| `--skip-sizes` | flag | off | Skip the size ladder and the 8192² tiled section |
| `--example-timeout` | `float` | `900.0` | Seconds per PythonAPI example run |
| `--no-pt-warmup` | flag | off | Do not start the renderer with `--pt-warmup` |
| `--renderer-arg` | str, repeatable | `[]` | Extra `kit_host.py` argument |

### `check_pose_change.py`

Labels after the camera pose changes and three capture groups at three poses (the F1/F2 conformance findings).

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2090` | Core/renderer port |
| `--container` | `str` | `pc1` | Renderer container |
| `--attach` | flag | off | Use the core and renderer already running on `--port` |
| `--warmup` / `--ticks` | `int` | `2` / `12` | Unmeasured and measured ticks (3 groups, 5 label captures each) |
| `--spacing` | `float` | `200.0` | Metres between the three poses along the avenue |
| `--max-unknown-share` | `float` | `0.01` | `instance_unknown_px` / plane pixels |
| `--max-read-p50-ms` / `--max-plane-p50-ms` | `float` | `5.0` / `60.0` | Read and plane-decode p50 bars |
| `--max-rebuild-share` | `float` | `0.34` | Captures that rebuilt the uid table / captures |
| `--max-tick-s` | `float` | `1.5` | p50 seconds of a tick with three groups at three poses |
| `--aa` | `off`\|`taa`\|`fxaa`\|`dlss`\|`dlaa` | `off` | Anti-aliasing |
| `--cut-shift` / `--cut-tick` | `float` / `int` | `150.0` / `-1` | Metres group 1 jumps at the cut (0 = no cut), and the measured tick of the cut (default the middle one) |
| `--expect-no-union` | flag | off | The renderer runs with `--no-cull-union`: the tick-time and rebuild-share bars are dropped |
| `--core-timeout` / `--renderer-timeout` / `--load-timeout` | `float` | `900` / `3600` / `300` s | Budgets |
| `--renderer-arg` | str, repeatable | `[]` | Extra `kit_host.py` argument |

### `check_actors_parity.py`

The actor checks of parity rows 16, 20, 21, 24, 27, 68 and 69, in sections: `lamps`, `trains`, `boxes`, `walkers`,
`glass`, `glassev` and `lampcost` (the default set), plus the diagnostic sections `lampaa` and `lampstick`.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2340` | Core/renderer port |
| `--container` | `str` | `paractors` | Renderer container |
| `--sections` | list | the default set | Comma list of sections to run |
| `--no-scene` | flag | off | Empty stage (fast start, for iterating) |
| `--lamp-cars` | list | `police,police,police` | Kinds of the lamp section's cars, side by side 5 m apart (at most 3) |
| `--lens-variant` | `baseline`\|`unique_offset`\|`attr_set` | none | The lamp-lens experiment of `writers.LENS_VARIANTS` written in every control write |
| `--aa-conditions` | list | empty (all) | `lampaa`: comma list of anti-aliasing conditions |
| `--stick-modes` | list | `merged,roles` | `lampstick`: the lamp modes to cycle |
| `--stick-cycles` | `int` | `8` | `lampstick`: spawn, brake and destroy cycles per mode |
| `--no-proto-kind` | `str` | `mercedes` | The vehicle kind treated as having no prototype |
| `--aa` | `fxaa`\|`off`\|`taa`\|`dlss`\|`dlaa` | `fxaa` | The renderer's anti-aliasing |
| `--keep` | flag | off | Leave the container and the core running |
| `--stub` | flag | off | No Kit: the pools on an in-memory stage with solid-colour captures (tests the script's own paths; the measurements are meaningless) |
| `--preflight` | flag | off | Start the core, check the blueprints the sections spawn, stop |
| `--control-dir` | path | `/tmp/paractors` | Directory of the renderer's control file (one per concurrent run) |
| `--core-timeout` / `--renderer-timeout` | `float` | `900` / `3600` s | Budgets |

### `showcase.py`

Runs the full showcase: core, renderer and `showcase_client.py`, then builds `out/showcase/index.html`.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2012` | Core/renderer port |
| `--container` | `str` | `showcase` | Renderer container |
| `--out` | path | `out/showcase` | Output folder: logs, manifest, images, HTML |
| `--width` / `--height` | `int` | `1280` / `720` | Capture size |
| `--fov` | `float` | `70.0` | Camera horizontal field of view, degrees |
| `--vehicles` | `int` | `60` | Ambient vehicles |
| `--walkers` | `int` | `120` | Ambient walkers |
| `--warmup` | `int` | `4` | Ticks after loading before the first view |
| `--between` | `int` | `10` | Ticks between views |
| `--taxi-ticks` | `int` | `40` | Ticks the spawned taxi drives before its view |
| `--core-timeout` | `float` | `900.0` | Core build budget |
| `--renderer-timeout` | `float` | `3600.0` | Kit budget |
| `--load-timeout` | `float` | `300.0` | `world.wait_until_loaded` budget |
| `--client-timeout` | `float` | `1800.0` | Seconds the showcase waits for the client process before killing it |
| `--scene` | path | `/workspace/valdrada/out/usd/scene.usda` | Stage in container coordinates |
| `--build-only` | flag | off | Rebuild `index.html` from an existing `manifest.json` and logs; starts nothing |

### `showcase_client.py`

The API script a showcase run uses; can also run against a core that is already up.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--host` | `str` | `127.0.0.1` | Core host |
| `--port` | `int` | `2012` | Core port |
| `--out` | path | `out/showcase` | Output folder |
| `--width` / `--height` | `int` | `1280` / `720` | Capture size |
| `--fov` | `float` | `70.0` | Horizontal field of view, degrees |
| `--vehicles` | `int` | `60` | Ambient vehicles |
| `--walkers` | `int` | `120` | Ambient walkers |
| `--warmup` | `int` | `4` | Ticks after loading before the first view |
| `--between` | `int` | `10` | Ticks between views |
| `--taxi-ticks` | `int` | `40` | Ticks the spawned taxi drives before its view |
| `--load-timeout` | `float` | `300.0` | `world.wait_until_loaded` budget |
| `--api-walkers` | `int` | `4` | API walkers on the sidewalk walking toward the camera |

`showcase_client.py` sets the client timeout to 900 s itself; there is no flag for it. `showcase.py` cleans the
environment of the core it starts: it copies it, then removes `DISPLAY`, `VALDADA_RENDERER_GROUND_LABELS` and
`VALDRADA_GROUND_CLASSES`.

## `scene.py`

A library module, not a command: `scene.py` has no argument parser. It reads:

| Variable | Default | Effect |
|---|---|---|
| `VALDADA_REPO` | the file's repository | Repository root when no explicit `--repo` is passed |
| `VALDADA_SCENE` | `<repo>/out/usd/scene.usda` | Stage when no explicit `--scene` is passed |
| `VALDADA_RENDERER_GROUND_LABELS` | unset | `1`/`true`/`yes`/`on` keeps the renderer's ground classes and tells the core not to fill |
| `VALDADA_INSTANCE_LABEL_BUDGET` | `full` | `full`, `instancers` or `static`; the host's `--instance-label-budget` wins when both are set |

`capture.py` also reads `VALDADA_DEBUG_STALE_DEPTH` (`1`/`true`/`yes`/`on`): it serves the previous capture's depth
buffer, for `check_step0.py --negative-control`. `env.py` reads `VALDRADA_EXPOSURE_API` (with the R): `1` tries the
unregistered `OmniRtxCameraExposureAPI_1` schema; anything else keeps the global `/rtx/post/tonemap/exposureTime` path,
which is the default and the only path the checks exercise. `--label-source` and `--instance-readout` have no
environment variables.

### Checks and the dev session

| Variable | Default | Effect |
|---|---|---|
| `VALDRADA_NODE_PATH` | unset | `NODE_PATH` for `check_m3.py`'s `replay.mjs` runs when `sharp` is not installed under the repository; `--node-path` wins |
| `VALDRADA_KIT_DEV` | unset | `1` makes the checks that call `kit_dev.install` use the persistent dev renderer instead of starting a container |
| `VALDRADA_KIT_PORT` | unset | The core port a `kit_session.py run` check talks to (set by `run`) |
| `VALDRADA_KIT_CTL` | `/tmp/valdrada-kit-dev-<uid>` | The dev session's control directory |
| `VALDRADA_KIT_ALLOW_DEGRADED` | unset | `1` lets the `kit_dev` helper of a check use a dev session whose health state is `degraded` (set by `kit_session.py run --allow-degraded`; for debugging the session only, a result measured so is not evidence) |
| `VALDRADA_KIT_LOCKED` | unset | `1` when the caller already holds the Kit lock (`/tmp/valdrada-kit.lock`), so the check does not take it again |

## Docker helper scripts

### `renderer/docker/run.sh`

| Argument / variable | Default | Effect |
|---|---|---|
| `--build` | off | Rebuilds the image with `docker compose build` first |
| `--shell` | off | Runs `bash` in the container instead of Isaac Sim |
| `<scene>` (positional) | `out/usd/scene.usda` | Stage file that must be inside the repository; exported as `VALDRADA_SCENE=/workspace/valdrada/<relative path>` |
| `DISPLAY` | `:0` | X display forwarded to the container |
| `VALDRADA_KIT_DIR` | `/tmp/valdrada-kit` | Host folder mounted as the live Kit command channel |

It runs `xhost +local:docker` when available, creates `VALDRADA_KIT_DIR`, and execs
`docker compose run --rm omniverse`. The image is `valdrada-omniverse:4.5.0` (about 18 GB); Docker with the compose
plugin, the NVIDIA Container Toolkit and a host driver 535 or newer are required.

### `renderer/docker/entrypoint.sh`

Three modes:

| Invocation | Effect |
|---|---|
| `entrypoint.sh renderer [args...]` | Runs `kit_host.py --host $VALDADA_CORE_HOST --port $VALDADA_CORE_PORT`, forwarding extra arguments; no `DISPLAY` needed |
| `entrypoint.sh <command> [args...]` | Executes the command |
| `entrypoint.sh` | Requires `DISPLAY` and `VALDRADA_SCENE`; starts Isaac Sim with `load_scene.py` |

It writes `/opt/ov/config/omniverse.toml` and sets `OMNI_CONFIG_PATH=/opt/ov/config` and `HOME` (see
`VALDRADA_HOME`).

| Variable | Default | Effect |
|---|---|---|
| `VALDADA_CORE_HOST` | `127.0.0.1` | Core host for renderer mode |
| `VALDADA_CORE_PORT` | `2000` | Core port for renderer mode |
| `VALDRADA_HOME` | `/root` | `HOME` inside the container; `kit_session.py start` names a writable directory for a container that runs as a normal user |
| `VALDRADA_SCENE` | `/workspace/valdrada/out/usd/scene.usda` | Stage opened by the GUI mode; missing file is fatal |
| `VALDRADA_SKY` | `/workspace/valdrada/out/usd/sky/partly_cloudy_clamped.exr` | Sky EXR used by `load_scene.py`; a missing file gives a plain dome light |
| `VALDRADA_CMD` | `/tmp/valdrada-kit/cmd.py` | Live command file polled by `load_scene.py`; its `.log` receives `ok <mtime>` or errors |
| `DISPLAY` | none in renderer mode | Required by GUI mode |

### `docker-compose.yml`

| Variable | Default | Effect |
|---|---|---|
| `APT_MIRROR` | `https://mirrors.edge.kernel.org/ubuntu` | Ubuntu mirror for the image build |
| `DISPLAY` | `:0` | X display for the viewing service |
| `VALDRADA_SCENE` | `/workspace/valdrada/out/usd/scene.usda` | Stage for the viewing service |
| `VALDADA_SCENE` | same | Stage read by `kit_host.py` in renderer mode |
| `VALDRADA_KIT_DIR` | `/tmp/valdrada-kit` | Live command-channel mount |
| `VALDADA_CORE_HOST` | `127.0.0.1` | Renderer's core host |
| `VALDADA_CORE_PORT` | `2000` | Renderer's core port |
| `VALDADA_REPO` | `/workspace/valdrada` (renderer service) | Repository root read by `scene.py` |
| `OMNI_KIT_ACCEPT_EULA` | `YES` | Accepts NVIDIA's Omniverse licence in the container |
| `OMNI_KIT_ALLOW_ROOT` | `1` | Lets Kit run as root |
| `NVIDIA_VISIBLE_DEVICES`, `NVIDIA_DRIVER_CAPABILITIES` | `all` | GPU access through the NVIDIA runtime |

The viewing service mounts the repository read-only at `/workspace/valdrada`, `/tmp/.X11-unix`, and the `omni-cache`
volume at `/opt/ov`. The renderer service uses `network_mode: host` so it can reach a core on `127.0.0.1`.

## Core environment

Read by modules under `core/`, by the core tools, and by the PythonAPI tests named in the owner column. Most are read
when the module is imported.

| Variable | Default | Effect | Owner |
|---|---|---|---|
| `VALDRADA_TILES` | `<repo>/data/tiles` | Compiled tile set used by the core and tools | `core/world/streamer.mjs`, `core/tile_cache.mjs`, `sim/city/hhp.js` |
| `VALDRADA_TILE_CACHE` | unset | Folder of cached laid tiles (`<key>.v8z`); a miss falls back to laying the tile | `core/world/simTile.mjs` |
| `VALDRADA_TILE_CACHE_WRITE` | unset | `1` writes each laid tile into `VALDRADA_TILE_CACHE`; has no effect unless that folder is set | `core/world/simTile.mjs` |
| `VALDRADA_RENDER_RADIUS` | `300` | Metres around each camera for the actors a renderer draws | `core/api/render.mjs` |
| `VALDRADA_SPAWN_GUARD` | unset | `cameras`: ambient cars and walkers may appear in view until a camera has been listening for 2 s; unset: never in view of the focus | `sim/api/bridge.py` |
| `VALDRADA_CAPTURE_TIMEOUT_MS` | `180000` | Milliseconds to wait for a `render.result` before `renderer_timeout`; path-trace captures add `spp × 1000` ms | `core/api/render.mjs` |
| `VALDRADA_CELLCACHE` | `/data0/projectnyc_aux/cellcache` | Cell-cache folder for the render hub and replay tool | `core/api/render.mjs`, `core/replay.mjs` |
| `VALDRADA_GROUND_CLASSES` | unset (on) | `0` disables the core's ground-class fill | `core/api/render.mjs` |
| `VALDRADA_PYOIDN` | `/data0/projectnyc_aux/dev/v2/speed/pyoidn` | `pyoidn` package path for the OIDN denoise worker | `core/oidn_worker.py` |
| `VALDRADA_TEST_PORT` | unset | Port of a running server for the live API tests; tests skip without it | `PythonAPI/tests/test_live_autopilot.py` |
| `VALDRADA_TEST_HOST` | `127.0.0.1` | Host for the live API tests | `PythonAPI/tests/test_live_autopilot.py` |
| `VALDRADA_TEST_NODE` | the `node` on `PATH` | Node binary the renderer-wait tests start a core with | `PythonAPI/tests/test_renderer_wait.py` |
| `VALDRADA_TEST_BUILDING_USD` | `out/spikes/building_metadata/usd/1_-5.usda` | Exported tile the building-USD test opens | `PythonAPI/tests/test_building_usd.py` |
| `TERRAIN_P1_CELLS` | unset | File whose SHA-1 enters the tile-cache signature | `core/world/simTile.mjs` |

`BOUNDLESS_TEST_PORT` and `BOUNDLESS_TEST_HOST` are legacy fallbacks for the two test variables. `VALDRADA_TILES_BASE`
is a JavaScript global, not an environment variable: `core/sim/world.mjs` sets it to the tile set in use and
`sim/shared/overlay.js` and `core/env/shim.mjs` read it.

## Related

- [Errors](/reference/errors) for the codes a failed command line produces.
- [Configuration: flags and environment](/features/configuration) for precedence, the two prefixes and where each
  component reads its settings.
- [Install and start the simulator](/how-to/install-and-start) for the supported startup path.
- [Run the Omniverse checks](/how-to/run-omniverse-checks) for the check scripts in context.
