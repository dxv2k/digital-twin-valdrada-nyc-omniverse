# M0 — headless Omniverse renderer client (rgb, depth, semantic)

Milestone M0 of the Omniverse renderer proposal (`docs-vitepress/specs/omniverse-renderer-proposal.md` section 8.2), **minus the
road users** (M1): a headless Isaac Sim 4.5 / Kit 106.5 process that attaches to the real core over
`valdrada.render/0`, opens the static 24-tile block once and answers `render.capture` with the protocol's `rgba8`,
`depth_f32` and `class_u8` planes at 1280x720. The transport and state half (`link.py`, `protocol.py`, `actors.py`,
`client.py`) is B1's and is used unchanged; this milestone adds the Kit side.

## What runs

```
core (tools/core/serve.mjs)                       renderer container (valdrada-omniverse:4.5.0)
  render.state  ────────────────────────────────► link.py reader thread (queue only)
  render.load   ────────────────────────────────► client.pump() on the Kit main thread
  render.capture ───────────────────────────────►   Host.on_capture → capture.Capturer
                                                   ├─ one cached UsdGeom.Camera, posed per capture
                                                   ├─ one cached 1280x720 render product
                                                   ├─ rep.orchestrator.step(rt_subframes=2)
                                                   ├─ rgb / distance_to_image_plane /
                                                   │  semantic_segmentation (semanticTypes ["class"])
                                                   └─ planes → render.result (blobs in outputs order)
  render.result ◄────────────────────────────────
```

| file | role |
|---|---|
| `kit_host.py` | the Kit process: `SimulationApp({"headless": True, ...}, create_new_stage=False)`, `new_stage()`, open the stage, look, warm-up, `RendererClient` in `pump()` mode, main loop, shutdown |
| `scene.py` | `out/usd/scene.usda` open + wait for file loads; `load_scene.py setup_look` (sun, Kit-created `/Env` dome with the sky EXR, ACES, AO, fog off; the AA / DLSS keys are `kit_host.configure_rtx`'s: `--aa` (default fxaa), `--dlss`) |
| `capture.py` | the camera/render-product/annotator half: pose from the protocol `camera` block, `fov_y_deg`+`aspect` → focal over a fixed horizontal aperture, one step per capture, conversions and the class LUT |
| `check_m0.py` | end-to-end acceptance on the host: real core, renderer container, Python API, 100 synchronous ticks, PNG samples |
| `README_M0.md` | this file |

The stage frame (metres, x east, y up, z south) is the protocol's camera frame; USD cameras look down -Z with +Y up
exactly like the protocol's three.js camera, so `camera.pos`/`camera.quat` are applied as they arrive (S1 measured the
projection this way to 0.34 px RMS).

## How to run

Build the image and start the core (as for the viewing service):

```sh
docker compose -f tools/usd/omniverse/docker/docker-compose.yml build omniverse
env -u DISPLAY node tools/core/serve.mjs --port 2000 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
```

Start the core and the renderer with compose from the repository root (host network, no DISPLAY, repository read-only):

```sh
docker compose up -d
# another port: PORT=2012 docker compose up -d      the whole city: STREAM=1 docker compose up -d
# the renderer alone, against a core you already run: docker compose up --no-deps -d renderer
```

The `renderer` service runs `entrypoint.sh renderer`, which executes `kit_host.py --host 127.0.0.1 --port 2000` (the
service sets `VALDADA_CORE_PORT` from `PORT`; `STREAM` and `RENDERER_ARGS` add `--stream` and more flags), after refusing
with the fix when the stage is missing. The viewing service (`omniverse`, no arguments) is unchanged.

Equivalent `docker run` (what `check_m0.py` uses):

```sh
docker run --rm --name m0host --network host --runtime nvidia --ipc host --shm-size 8g \
  -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
  -v "$PWD":/workspace/valdrada:ro -v valdrada-omniverse_omni-cache:/opt/ov \
  --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
  /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py \
  --host 127.0.0.1 --port 2000
```

Kit takes a while to start (SimulationApp ~10-20 s, then the stage's file loads and the first render). The first
render of the block can take **minutes** when Kit's RTX PSO / MDL cache is cold: the process spins at several hundred
percent CPU with the GPU idle while it compiles, and this is *not* a hang (measured ~13 min for a cold `omni-cache`
today; S1's warm runs made their first capture in 1.26 s). The warm-up frame is rendered from the scene's own `/Cam`
(the aerial view `compose_scene.py` writes), so the block's materials compile before a client capture arrives. The
renderer connects only when the stage is open and the warm-up render has returned, so `render.hello` (and every
`render.loaded`) reports `pending: 0` truthfully and the core does not list a renderer that cannot draw yet.

While idle the host renders one discarded frame per ~100 ms, not one per loop iteration: an active render product
renders on every `app.update()` (S1) and those frames would compete with the next capture's GPU time. During a
synchronous tick (`state → capture → result`) no idle frame is rendered at all.

### Acceptance (host)

```sh
~/.local/bin/uv run --no-config --no-project --with numpy \
  python tools/usd/omniverse/valdrada_omni/check_m0.py
```

It

1. waits while another Kit/Isaac container runs (the machine became unusably slow with three), starts the renderer
   container `m0host` (`--network host`) and the real core on port 2012 with `DISPLAY` removed, following
   `check_against_core.py`;
2. waits for the core's API, then for the renderer's `render.hello` at the core;
3. `world.apply_settings(synchronous_mode=True, fixed_delta_seconds=0.05)`, spectator at W 120th St & Amsterdam Ave
   (40.80955, -73.95905) 40 m up, pitch -45;
4. spawns `vehicle.taxi2` on autopilot with `sensor.camera.rgb`, `sensor.camera.semantic_segmentation` and
   `sensor.camera.depth` (1280x720, fov 90) at the same relative pose — one sensor group, one capture per tick;
5. `world.wait_until_loaded()`, then 100 `world.tick()` calls;
6. asserts: every tick delivered all three frames; RGB is not black/constant (std, mean, black fraction, unique
   values); the semantic plane carries `building`, `road` and `sidewalk`; depth is finite and in 0.3..1000 m for most
   pixels; p95 tick ≤ 250 ms (reported either way);
7. prints the class histogram with pixel shares, tick p50/p95 and the first tick/capture, and writes
   `out/spikes/m0/rgb.png`, `semantic.png` (class colours) and `depth.png` (turbo-ish ramp);
8. stops the container and the core.

## Capture details

* **Camera.** One `UsdGeom.Camera` on the session layer at `/Valdrada/Sensors/CaptureCam`, posed per capture with
  `xformOp:transform` = translate(pos) · rotate(quat). `fov_y_deg` and `aspect` give the horizontal field,
  `focal = (H_APERTURE/2) / (tan(fov_y/2) · aspect)` with `H_APERTURE = 20.955 mm` (S1's camera), so `fx = fy` and the
  projection matches the protocol's pinhole; `near`/`far` become the clipping range.
* **Render product.** One product at the requested size; it is destroyed and re-created only when the size changes
  (S1: never `set_updates_enabled(False)` — it starves the annotators permanently).
* **Step.** `rep.orchestrator.step(rt_subframes=2, pause_timeline=True, delta_time=0.0)`; S1 measured this at
  p50 124 ms / p95 131 ms with no frame lag and no ghosting at AA off. A new product gets one extra throw-away step
  (shader/first-frame warm-up); the first capture's time is reported separately in the log and in `timing.first`.
* **Planes.** `rgba8` rows top to bottom; `depth_f32` is `distance_to_image_plane` (metres along the view axis, `<f4`),
  no-hit or ≥ `far` → `depth_max` (= the camera's `far`) in params; `class_u8` maps Replicator's per-frame semantic
  id → label name (`info.idToLabels`) → the class id of `tools/usd/omniverse/semantic_classes.json` by name, with
  `BACKGROUND` over no geometry → 1 `sky` and `UNLABELLED`/unknown → 0. `semanticTypes: ["class"]` is passed so the
  second `Roof` semantics instance is not merged into the class label.
* **Semantic uid budget.** omni.syntheticdata 0.6.10's `SdStageSemanticInstanceMapping` numbers every semantic
  instance with a uint16 uid (the table stops at `0xfffd`), stage-wide. The 24-tile stage has 137,774 semantic
  instances (18,796 labelled prims plus 118,978 PointInstancer instances), so the table overflows; the node then logs
  `number of semantics is greater than the maximum number of uids`, produces no label map, and the render product's
  OGN graph writes *nothing* — rgb, depth and semantic all come back empty. That was M0's empty-capture failure, not
  a camera/product/step problem (S1's sequence of calls was right; a synthetic 70,000-prim stage reproduces it).
  `scene.fit_semantic_budget()` walks the stage, counts the instances per class and releases the labels of the classes
  that do not fit, biggest first, by removing `SemanticsAPI` in the session layer (the exported stage is untouched).
  On this stage it releases `roof_structure`: 1,006 rooftop AC/vent point instancers, 90,092 instances, which then
  render as class 0 (unlabelled); 47,368 instances remain, inside the 65,533-uid space. The semantic-filter API is not
  a workaround: with the instance-mapping *and* default predicates both set to `class: * & !roof_structure`, the table
  still overflowed (measured), because the uids are allocated before the filters apply.
* **Ground classes from the core** (proposal section 4.3). The export labels `/World/Tiles/T*/Ground/Asphalt`
  `road`, `Sidewalk` `sidewalk`, `Grass` `grass`, `Terrain` `terrain` and `/World/Tiles/T*/Roads/R####` `road`, so
  those pixels never reach class 0 and the core's ground fill (`core/api/render.mjs groundClasses`) cannot run; gutter,
  bus lane, plaza and footpath (ids 11, 10, 13, 14) never appear. `scene.release_ground_labels()` — called by
  `scene.fit_semantic_budget()`, which `kit_host.py` already runs — removes exactly those labels in the session layer:
  1,523 prims in `scene.usda` (road 1,452, grass 24, terrain 24, sidewalk 23); Curb and the PaintWhite/PaintYellow
  soups stay labelled because the simulation's surface query has no curb or marking class. The core then adds `depth`
  to every semantic capture and fills the released pixels from the simulation's surface (the Omniverse renderer opts
  in by default: `ground_classes` absent). `VALDADA_RENDERER_GROUND_LABELS=1` (or `--renderer-ground-labels`, once
  `kit_host.py` accepts it) keeps the renderer's own classes; the hello must then say `ground_classes: "renderer"`
  (`scene.hello_with_renderer_ground_labels(client)`), so the core adds no depth and fills nothing.
* **Unsupported outputs.** `instance`, `labels`, `albedo`, `normal` are answered with
  `{"error": {"code": "unsupported_output"}}` for that capture (the protocol's section 8); M0 lists only `rgb`, `depth`
  and `semantic` in the hello.

## State and load

`render.state` is decoded by B1's `ActorTable` and logged (counts, adds/removes, moved); **M0 draws no actors** — that is
M1. `render.load` is answered `pending: 0` because the whole 24-tile block is a static stage opened at start; the
`resident` block reports the load set's cell/chunk counts and `tiles: "static scene.usda"`. Tile streaming is M4.

## Known gaps

* **No road users** (vehicles, walkers, trains, signals): they arrive in the state but are not drawn (M1), so the
  semantic plane has no `car`/`pedestrian` and the instance/labels path is not implemented.
* **Outputs**: only rgb, depth, semantic. `instance`, `labels`, `albedo` and `normal` answer `unsupported_output`.
* **Ground classes** now come from the core for the four released ground mesh sets and the Roads/R* meshes (see the
  capture details above); Curb, PaintWhite and PaintYellow keep the export's classes, so the plane has no curb or
  marking class, and the far ring's terrain stays renderer-labelled.
* **Rooftop clutter is unlabelled** (`roof_structure` → class 0) because its 90k instances cannot share the uid table
  with the rest of the block (see the uid budget above). Labelling it needs a stage split, merged clutter meshes, or
  an Isaac Sim release that widens the table.
* **Coverage** is the 24-tile Harlem block of `out/usd/scene.usda`; a camera outside it sees the far ring only. No cell
  or chunk payload, no streaming.
* **`pending` is optimistic**: it reports 0 for every load set once the static stage is in. It does not wait for texture
  streaming to settle per view.
* **One sensor group per capture** at the requested size; a second group at another size re-creates the product (and
  pays the warm-up). Two products rendered in one `step` cost +400..500 ms (S1), so groups are served sequentially.
* **No path tracing**: `mode: pathtrace`/`spp` are ignored; RGB is the raster RaytracedLighting frame with AA off.
* **Kit teardown**: `SimulationApp.close()` and interpreter shutdown can deadlock in Kit's native teardown (the
  `NVBug 5948099` class of hangs). `kit_host.py` gives it 15 s and then `os._exit(0)`; a `docker stop` on a stalled
  process falls back to SIGKILL after the grace period.
* **First render / cold cache**: the first render after a cache invalidation can take minutes (see above); the
  `check_m0.py` renderer timeout is 3600 s and the first capture is reported separately. Kit's `SimulationApp.close()`
  and interpreter shutdown can also hang, which the 15 s hard-exit watchdog covers.
* **Measured results** are in the summary printed by `check_m0.py`; see below.

## Results

Measured on this machine (RTX 3090, `valdrada-omniverse:4.5.0`, `omni.replicator.core-1.11.35`,
`omni.syntheticdata-0.6.10`), 2026-12-03.

**Root cause of the empty captures.** `SdStageSemanticInstanceMapping` numbers every semantic instance of the stage
with a uint16 uid and stops at `0xfffd` (65533). The composed 24-tile stage needs **137,774** semantic instances, so
the node fails once (`SdStageSemanticInstanceMapping : number of semantics is greater than the maximum number of
uids`), has no label map, and from then on every step logs `OgnSdStageSemanticInstanceMapping missing filteredLabelMap`
and returns empty buffers for *all three* annotators (`step_ms` ~18, i.e. no rendered frame). It is a stage-size limit,
not the camera, the product, the step arguments or the session layer; S1's call sequence in `capture.py` was right.

Evidence (`out/spikes/m0/probe_*.log`, `probe_*` scripts removed after the measurements):

| measurement | result |
|---|---|
| synthetic stage, 70,000 prims all carrying class semantics | uid error (reproduces the M0 symptom) |
| synthetic stage, 70,000 prims of which 1,000 carry semantics | no uid error (the table counts semantic instances, not prims) |
| `set_instance_mapping_semantic_filter` + `set_default_semantic_filter` = `class: * & !roof_structure` | still overflows: the uids are allocated before the filters apply |
| `scene.semantic_instances(out/usd/scene.usda)` | 137,774 instances: roof_structure 90,406, building 14,728, vegetation 11,296, building_appurtenance 8,166, traffic_signal 3,056, street_light 2,774, ... (18,796 labelled prims + 118,978 PointInstancer instances) |
| `scene.fit_semantic_budget(stage)` on the composed stage (plain usd-core, no Kit) | releases roof_structure (314 prims, 90,406 instances, 0 deactivated): 137,774 → **47,368** instances, inside 65,533; `Buildings/B0000` keeps `building`, `RoofClutter/I_AC` stays active with no label; 11.6 s for the whole pass |

**Full-scene run with the core's ground classes (2026-12-04).** `check_m0.py`, real core (port 2017), renderer
container `g2host`, 100 synchronous ticks at 1280x720, the current `kit_host.py` (M1 vehicle pool active). The renderer
released `roof_structure` (90,406 instances; 47,368 remain) and `release_ground_labels()` released road 1,452, grass
24, terrain 24 and sidewalk 23 (1,523 prims), all in the session layer. The Python API's semantic plane still carries
building, road and sidewalk, and now gutter (11), plaza (13) and footpath (14); `bus_lane` (10) did not appear in this
view. Shares of the 921,600-pixel frame:

| class | this run | M0 baseline (renderer-labelled) |
|---|---|---|
| road | 46.89 % | 49.8 % |
| building | 32.47 % | 32.5 % |
| vegetation | 8.14 % | 8.2 % |
| sidewalk | 7.57 % | 7.2 % |
| gutter | 2.03 % | — |
| curb | 1.15 % | — |
| plaza | 0.84 % | — |
| terrain | 0.25 % | — |
| footpath | 0.01 % | — |
| grass | 0.00 % | — |

The fill costs `ground_ms` **1,504 ms** for **530,740** filled pixels on the first tick. Tick p50 **1,276 ms**, p95
**2,806 ms** (first tick 28,180 ms: the first capture's step was 14.5 s; after warm-up the renderer's capture is 157 ms,
step 140 ms). With the depth plane now requested with every semantic capture, `check_m0.py`'s `p95 tick <= 250 ms`
check therefore fails (8/9 checks pass; the class and depth assertions pass). The same single-tile command remains
useful for a shorter run:

```sh
~/.local/bin/uv run --no-config --no-project --with numpy \
  python tools/usd/omniverse/valdrada_omni/check_m0.py --scene out/spikes/m0/tile_2_-6.usda --ticks 20
```
