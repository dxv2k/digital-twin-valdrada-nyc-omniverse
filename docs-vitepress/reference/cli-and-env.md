---
title: Command lines and environment
kind: reference
---

# Command lines and environment

Every flag and environment variable read by the server, the headless core, the Omniverse client tools, the Unreal
launcher and the container scripts. Defaults are the values in the source. Options accept `--name value` and
`--name=value`; a URL uses the `=` form.

## Electron server — `server/main.js`

The packaged application is `Valdrada.exe`; from the repository it is started by Electron's normal host entry point.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2000` | TCP port for API clients; a failed listen exits with code 2 |
| `--host` | `str` | `127.0.0.1` | Interface the TCP server binds to |
| `--res` | `WxH` | `1280x720` | Window content size and default image size: RGB cameras render at this size, label cameras default to it. The window is not resizable and the device scale factor is forced to 1 |
| `--headless` | flag | off | Creates the window with `show: false`; rendering still happens |
| `--verbose` | flag | off | Logs every API method and more page console output |
| `--dev-url` | URL | none | Loads the Vite dev server instead of `boundless://app/`; use `--dev-url=http://127.0.0.1:5219` |
| `--content` | path | search below | Folder containing `index.html`, `tiles/`, `models/`; the search order is this flag, `<exe dir>/Content`, `<resources>/Content`, `<repo>/dist-package`. With no folder and no `--dev-url` the process exits with code 1 |
| `--start-lat` | `float` | `40.80955` | Start latitude, converted to the page's x/z query (W 120th St & Amsterdam Ave) |
| `--start-lon` | `float` | `-73.95905` | Start longitude |
| `--time` | `str` | `day` | Time of day passed as the page's `time` query; `serve.mjs` also accepts `golden`, `dusk`, `night` |
| `--quality` | `str` | `high` | `medium` adds `crowdlod=15,45` to the page query; any other value is high |
| `--pedestrians` | `str` | `photoreal` | `procedural` adds `crowd=0` to the page query (one built-in mannequin); `photoreal` uses the walker bank |
| `--log` | path | none | Appends timestamped log lines to this file; useful on Windows where a GUI app has no console |

There is no map flag: the server always loads NYC.

### Environment for the server

Every option has an environment fallback:

- `VALDRADA_<NAME>`, with dashes replaced by underscores: `--port` → `VALDRADA_PORT`, `--start-lat` →
  `VALDRADA_START_LAT`, `--dev-url` → `VALDRADA_DEV_URL`.
- `BOUNDLESS_<NAME>` is read as a legacy fallback when the `VALDRADA_` variable is absent.
- Boolean flags are enabled only by the exact value `"1"` in the environment; command-line presence also enables them.
- Command-line values win over the environment.

Chromium is started with the high-performance GPU, GPU blocklist ignored, vsync and frame-rate limit disabled,
device scale factor 1, renderer backgrounding and background timer throttling disabled, an 8 GB JS heap, and D3D11
ANGLE on Windows.

## Core + Omniverse launcher — `tools/usd/omniverse/run_omniverse.py`

One command that starts the headless core and the Omniverse container, follows Kit's start-up and exits when the renderer
has attached; see [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer). Standard library only.
Flags after `--` go to `kit_host.py`. `--status` and `--stop` cannot be combined.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2000` (`--status`/`--stop`: the port it last started) | The core's API port; the one address a script uses |
| `--status` | flag | off | Shows core, container, renderer, other Kit processes and GPU; exit 0 when a renderer is attached, else 1 |
| `--stop` | flag | off | Stops the container (log kept as `renderer-<time>.log`, see below) and the core it started |
| `--attach` | flag | off | Starts only the renderer, against a Valdrada core already running on `--port` |
| `--scene` | path | `out/usd/scene.usda` | Stage to open, inside the repository |
| `--no-actors` | flag | off | Passes `--no-actors` to `kit_host.py`; needs only the scene export |
| `--seed` | `int` | `1` | The core's random seed |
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

## Headless core — `tools/core/serve.mjs`

`node tools/core/serve.mjs [options]`. The core runs the page's API module against the headless simulation; it has no
GPU and no window. Sensor data is answered with `needs_renderer` until a renderer client attaches.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2000` | TCP port; a failed listen exits with code 2 |
| `--host` | `str` | `127.0.0.1` | Bind interface |
| `--start-lat` | `float` | `40.80955` | Start latitude |
| `--start-lon` | `float` | `-73.95905` | Start longitude |
| `--time` | `str` | `day` | Time of day: `day`, `golden`, `dusk`, `night` |
| `--res` | `WxH` | `1280x720` | Reported draw size and page query; `image_size_x`/`image_size_y` defaults |
| `--quality` | `str` | `high` | `medium` adds `crowdlod=15,45` |
| `--pedestrians` | `str` | `photoreal` | `procedural` sets `crowd=0` and one procedural walker blueprint |
| `--seed` | `int` | `1` | Seed of the simulation's random stream: the same requests give the same world |
| `--idle-fps` | `float` | `0` | Frames of `dt = 0` per second between ticks, keeping streaming going; 0 means the world moves only when a request steps it |
| `--verbose` | flag | off | Logs every API method at the core server |
| `--log` | path | none | Appends timestamped `[core-api]` lines to this file |

`serve.mjs` reads no `VALDRADA_*`/`VALDADA_*` variables itself; the core modules it loads read the variables listed
under [Core environment](#core-environment). `SIGINT` and `SIGTERM` close the session and the server.

## Omniverse renderer — `kit_host.py`

Runs inside Isaac Sim/Kit, normally through the container entrypoint. It creates a headless `SimulationApp`, opens the
stage, attaches to the core as a renderer client and serves captures.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--host` | `str` | `127.0.0.1` | Core host |
| `--port` | `int` | `2000` | Core renderer port |
| `--quality` | `low`\|`medium`\|`high`\|`cinematic` | `high` | RTX tier and the `tier` sent in `render.hello`; `high` is Kit 106.5's defaults |
| `--gpu` | `int` | unset | Render GPU index, passed to `SimulationApp` as `active_gpu` (Kit `/renderer/activeGpu`); unset = the first GPU |
| `--quality-flag` | path | none | A/B file whose text names a tier, re-applied when it changes; changes the RTX settings, not the hello's `tier` |
| `--scene` | path | `$VALDADA_SCENE` or `out/usd/scene.usda` | Stage to open |
| `--repo` | path | `$VALDADA_REPO` or the file's repository | Repository root |
| `--width` | `int` | `1280` | SimulationApp window width (warm-up product size) |
| `--height` | `int` | `720` | SimulationApp window height |
| `--subframes` | `int` | the tier's: 1/2/2/4 | Replicator `rt_subframes` per capture; S1 used 2 with AA off |
| `--aa` | `default`\|`off`\|`taa` | `default` | `/rtx/post/aa/op`: leave Kit's value, 0 (no temporal ghost), or 3 (TAA) |
| `--dlss` | `0`\|`1`\|`2` | `0` | `/rtx/post/dlss/execMode`; 1/2 cost about +28/+60 ms per step |
| `--state-every` | `int` | `100` | Log every Nth `render.state` when counts hold |
| `--load-timeout` | `float` | `300.0` | Seconds to wait for the stage's file loads |
| `--no-scene` | flag | off | Debug: skip the stage (empty world, no tiles) |
| `--no-actors` | flag | off | M0 behaviour: draw no vehicles or walkers, no pools or Fabric writes |
| `--no-walkers` | flag | off | Draw vehicles but not walkers; skips the walker pool |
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

The host logs `sim` state and exits non-zero if the core or stage cannot be reached. It never writes to the
repository; the stage and assets are read-only.

## Unreal launcher — `ValdradaUE.sh`

The packaged UE client's launcher starts the core and the renderer together; `ValdradaUE.bat` is the Windows form.
Options are `--name value` only; anything after `--` goes to Unreal unchanged.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--port` | `int` | `2000` | API port; the renderer connects to the same port |
| `--host` | `str` | `127.0.0.1` | Core bind address; `0.0.0.0` accepts other machines |
| `--core-host` | `str` | `127.0.0.1` | With `--renderer-only`: the core to connect to |
| `--res` | `WxH` | `1280x720` | Window size and default RGB camera size |
| `--quality` | `low`\|`medium`\|`high`\|`cinematic` | `high` | Renderer graphics tier and core crowd detail |
| `--offscreen` | flag | off | Render without a window (Unreal's `-RenderOffScreen`) |
| `--fullscreen` | flag | off | Full-screen window instead of a framed one |
| `--gpu` | `int` | unset | GPU index for the renderer (`-graphicsadapter=N`, 0 = first) |
| `--time` | `str` | `day` | `day`, `golden`, `dusk` or `night` |
| `--start-lat`, `--start-lon` | `float` | `40.80955`, `-73.95905` | Where the city streams in first |
| `--seed` | `int` | `1` | Simulation random seed |
| `--pedestrians` | `str` | `photoreal` | `procedural` for the built-in variants |
| `--core-only` | flag | off | Start only the core |
| `--renderer-only` | flag | off | Start only the renderer; use `--core-host` to name the core |
| `--log-dir` | path | `logs/` beside the script | Where `core.log`, `renderer.out` and (Development builds) `renderer.log` go |
| `--verbose` | flag | off | Log every API request in `core.log` |
| `-- <arguments>` | — | none | Passed to Unreal unchanged |

There is no environment fallback for these flags.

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

The scripts start `tools/core/serve.mjs` and the renderer container themselves, refuse to start when the port is already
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
| `--aa` | `default`\|`off`\|`taa` | `off` | Anti-aliasing mode passed to `kit_host.py` |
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
| `--aa` | `default`\|`off`\|`taa` | `off` | Anti-aliasing |
| `--dlss` | `0`\|`1`\|`2` | `0` | DLSS |
| `--scene` | path | `out/usd/scene.usda` | Stage |
| `--renderer-arg` | str, repeatable | `[]` | Extra `kit_host.py` argument |
| `--render-radius` | `float` | `0.0` | Core render radius in metres (0 = the core's 300 m default) |

The run always passes `--renderer-ground-labels` and `VALDADA_RENDERER_GROUND_LABELS=1`.

### `check_m2.py`

The M2 acceptance run: instance and label sensors on the real Kit client, a baseline without them, and the three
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
| `--aa` | `default`\|`off`\|`taa` | `off` | Anti-aliasing |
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
| `--subframes` / `--aa` / `--dlss` | `int` / choice / `int` | `2` / `off` / `0` | Replicator and RTX settings |
| `--scene` | path | renderer default | Stage; must be inside the repository |
| `--renderer-arg` | str, repeatable | `[]` | Extra `kit_host.py` argument |
| `--regressions` / `--no-regressions` | flag | on | Run `check_m2.py` and `check_m1_walkers.py` afterwards |
| `--regression-timeout` | `float` | `3600.0` | Seconds per nested regression |

`check_env_host.py` has no arguments. It runs on the host with `usd-core` and a stub `carb`, in 24 checks: Unreal-unit
sun, direction kept when omitted, look precedence on a preset change, `film.Expo`, omitted fields keeping previous
values, no-op detection, moon at 45°, the dome scalar, edit-target restoration after an exception, stable lamp slots,
lights-off writing nothing, and the beam origin from the bbox.

### `conformance_api.py`

The 37-surface API conformance harness (Annex A.2, M3 exposure and API semantics) against a core with a renderer
attached. It prints one `PASS`/`FAIL`/`UNSUPPORTED(expected)` line per surface, exits non-zero only on a real `FAIL`,
and writes PNGs, take/timing JSON and `matrix.json` to `--out`.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--host` | `str` | `127.0.0.1` | Core host |
| `--port` | `int` | `2050` | Core (and renderer) port |
| `--no-renderer-port` | `int` | `0` | Port of a second core with **no** renderer, for the `needs_renderer` row; `0` skips it |
| `--out` | path | `out/spikes/conformance2/matrix` | Evidence directory: PNGs, `take.json`, `tick_timing.json`, `multi_group_labels.json`, `matrix.json` |
| `--settle` | `int` | `30` | Ticks after a preset or exposure change before sampling |
| `--hello-out` | path | none | Write the renderer's `render.hello` row to this JSON file |

### `conformance_sizes.py`

The `image_size` ladder (640×360, 960×540, 1920×1080, 3840×2160, 3841×2160, 3840×2161, 4000×2200, 8192×8192). Run it
**last** in a session: a new product's allocation is what can exhaust GPU memory. Since the tiling work a side above
4096 is rendered as tiles, so 8192 × 8192 is attempted rather than refused; the run is unverified until it is repeated
on Kit. It prints one JSON row per size and writes `sizes.json`.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--host` | `str` | `127.0.0.1` | Core host |
| `--port` | `int` | `2050` | Core (and renderer) port |
| `--out` | path | `out/spikes/conformance2/sizes` | Output directory for `sizes.json` |

The host-only checks — `check_against_core.py`, `check_ground_classes.py`, `check_unsupported_outputs.py`,
`check_pools_host.py`, `check_walkers_pool_host.py` — start their own core on their own `--port` and need no Kit.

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

The script sets the client timeout to 900 s internally; there is no flag for it. Before starting the core it copies the
environment, removes `DISPLAY`, and removes `VALDADA_RENDERER_GROUND_LABELS` and `VALDRADA_GROUND_CLASSES`.



## `scene.py`

A library module, not a command: `scene.py` has no argument parser. It reads:

| Variable | Default | Effect |
|---|---|---|
| `VALDADA_REPO` | the file's repository | Repository root when no explicit `--repo` is passed |
| `VALDADA_SCENE` | `<repo>/out/usd/scene.usda` | Stage when no explicit `--scene` is passed |
| `VALDADA_RENDERER_GROUND_LABELS` | unset | `1`/`true`/`yes`/`on` keeps the renderer's ground classes and tells the core not to fill |
| `VALDADA_INSTANCE_LABEL_BUDGET` | `full` | `full`, `instancers` or `static`; the host's `--instance-label-budget` wins when both are set |

`capture.py` also reads `VALDADA_DEBUG_STALE_DEPTH` (`1`/`true`/`yes`/`on`): it serves the previous capture's depth
buffer, for `check_step0.py --negative-control`. `env.py` reads `VALDRADA_EXPOSURE_API` (note the two R): `1` tries the
unregistered `OmniRtxCameraExposureAPI_1` schema; anything else keeps the global `/rtx/post/tonemap/exposureTime` path,
which is the default and the only path the checks exercise. `--label-source` and `--instance-readout` have no
environment variables.

## Docker helper scripts

### `tools/usd/omniverse/docker/run.sh`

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

### `tools/usd/omniverse/docker/entrypoint.sh`

Three modes:

| Invocation | Effect |
|---|---|
| `entrypoint.sh renderer [args...]` | Runs `kit_host.py --host $VALDADA_CORE_HOST --port $VALDADA_CORE_PORT`, forwarding extra arguments; no `DISPLAY` needed |
| `entrypoint.sh <command> [args...]` | Executes the command |
| `entrypoint.sh` | Requires `DISPLAY` and `VALDRADA_SCENE`; starts Isaac Sim with `load_scene.py` |

It writes `/opt/ov/config/omniverse.toml` and sets `OMNI_CONFIG_PATH=/opt/ov/config`, `HOME=/root`.

| Variable | Default | Effect |
|---|---|---|
| `VALDADA_CORE_HOST` | `127.0.0.1` | Core host for renderer mode |
| `VALDADA_CORE_PORT` | `2000` | Core port for renderer mode |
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

::: info Renderer repository path
The renderer service sets `VALDADA_REPO=/workspace/valdrada`, the name `scene.py` reads. Fixed on 2026-12-06: before
that the file set `VALDRADA_REPO`, which `scene.py` ignored; it then fell back to its own repository path, identical in
the container, so the shipped stage opened anyway.
:::

## Core environment

These are read by modules under `core/` and by core tools. Most take effect when the module is imported.

| Variable | Default | Effect | Owner |
|---|---|---|---|
| `VALDRADA_TILES` | `<repo>/client/public/tiles` | Compiled tile set used by the core and tools | `core/world/streamer.mjs`, `tools/core/tile_cache.mjs`, `client/src/city/hhp.js` |
| `VALDRADA_TILE_CACHE` | unset | Folder of cached laid tiles (`<key>.v8z`); a miss falls back to laying the tile | `core/world/simTile.mjs` |
| `VALDRADA_TILE_CACHE_WRITE` | unset | `1` writes each laid tile into `VALDRADA_TILE_CACHE`; has no effect unless that folder is set | `core/world/simTile.mjs` |
| `VALDRADA_RENDER_RADIUS` | `300` | Metres around each camera for the actors a renderer draws | `core/api/render.mjs` |
| `VALDRADA_CAPTURE_TIMEOUT_MS` | `180000` | Milliseconds to wait for a `render.result` before `renderer_timeout`; path-trace captures add `spp × 1000` ms | `core/api/render.mjs` |
| `VALDRADA_CELLCACHE` | `/data0/projectnyc_aux/cellcache` | Cell-cache folder for the render hub and replay tool | `core/api/render.mjs`, `tools/core/replay.mjs` |
| `VALDRADA_GROUND_CLASSES` | unset (on) | `0` disables the core's ground-class fill | `core/api/render.mjs` |
| `VALDRADA_PYOIDN` | `/data0/projectnyc_aux/dev/v2/speed/pyoidn` | `pyoidn` package path for the OIDN denoise worker | `tools/core/oidn_worker.py` |
| `VALDRADA_TEST_PORT` | unset | Port of a running server for the live API tests; tests skip without it | `PythonAPI/tests/test_live_autopilot.py` |
| `VALDRADA_TEST_HOST` | `127.0.0.1` | Host for the live API tests | `PythonAPI/tests/test_live_autopilot.py` |
| `TERRAIN_P1_CELLS` | unset | File whose SHA-1 enters the tile-cache signature | `core/world/simTile.mjs` |

`BOUNDLESS_TEST_PORT` and `BOUNDLESS_TEST_HOST` are legacy fallbacks for the two test variables. `VALDRADA_TILES_BASE`
and `window.__VALDRADA_NOLIVE` are JavaScript globals, not environment variables.

::: warning Two spellings
The Omniverse tools use `VALDADA_` (one `R` after the first `A`); the Node core and server use `VALDRADA_` (two `R`s).
They are different prefixes and are not aliases.
:::

## Related

- [Errors](/reference/errors) for the codes a failed command line produces.
- [Configuration: flags and environment](/features/configuration) for precedence, the two prefixes and where each
  component reads its settings.
- [Install and start the simulator](/how-to/install-and-start) for the supported startup path.
- [Run the Omniverse checks](/how-to/run-omniverse-checks) for the check scripts in context.
