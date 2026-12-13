---
title: The Omniverse renderer
kind: feature
---

# The Omniverse renderer

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

The Omniverse renderer is Valdrada's Kit client: a headless Isaac Sim 4.5 process that opens a static block of the
exported city as OpenUSD (or, with the opt-in `--stream`, the whole city, streamed), draws the core's live road users, and answers the same camera captures as Unreal. It is the
project's second implementation of `valdrada.render/0` and its route into the USD and Isaac Sim ecosystem. The process
is `tools/usd/omniverse/valdrada_omni/kit_host.py`; the capture loop is `capture.py`, the stage and base look are `scene.py`, the environment and exposure are `env.py` and
`night.py`, the actor pools are `pools.py` and `walker_pool.py`, and the label block is `labels.py`. `tools/usd/omniverse/run_omniverse.py` starts the core and this process with one command ([How to run the Omniverse
renderer](/how-to/run-omniverse-renderer)). It attaches to a headless core
on the core's API port, so a Python script changes nothing but the `spatialtwin.Client` host and port it connects to. It
is not the GUI viewing path: that path opens the same stage in a Kit window, plays the recorded take, and does not
attach to the core.

![A real Omniverse street-level frame from the showcase run](/img/feat/omniverse-renderer-street.jpg)

*A live capture from `valdrada_omni/showcase.py`, view 4, 2026-12-05, 1280 × 720. The camera is at street level on a
corner of the intersection, looking diagonally across it: a trash can in the near foreground, traffic signals, a box
truck, taxis, a pedestrian and the exported facades. The frame came through the Python API from the live Kit renderer,
not from Unreal or a MetaHuman crowd. Compare the treatment with [Renderer backends](/features/renderer-backends): the
geometry and class table are shared, the look is RTX raster with ACES.*

![The same showcase run's semantic plane](/img/feat/omniverse-renderer-semantic.png)

*The semantic plane of the same view (`out/showcase/sem_4.png`). Road, sidewalk, building, vegetation, sky, vehicles
and pedestrians are the shared class ids; the core's ground fill is on by default, so gutter, plaza and footpath can
appear where the export left ground unlabelled. The RoofClutter class is released at load to fit Kit's 65,533-instance
uid table, so those pixels arrive as class 0, not as `roof_structure`.*

## What you get

**The stage.** By default `out/usd/scene.usda`: a 24-tile block of the compiled city (24 × 512 m tiles) plus its far skyline, with
the exported materials and textures. The live client releases the recorded `/Sim` reference and the `roof_structure`
labels at open; the stage on disk is untouched. In that mode a camera outside the block sees only the far ring. With
`--stream` the stage is instead the whole-city master `out/usd_full/scene_full.usda`, opened with nothing loaded, and
tile payloads come and go round the cameras (below).

**The road users.** Vehicles are drawn from pooled prims by kind, with body pose, wheel spin, front-wheel steer, paint
colour and lamps; a kind without a prototype is drawn as a labelled box of the hello's size. Train cars are drawn as
rigid boxes with class 0 and no label rows, as Unreal draws them. Walkers are Rocketbox rb27 bodies (MIT) animated from
66-joint clips, scaled by Unreal's height rule, with a run clip above 2.6 m/s and a cylinder stand-in where a body
layer is missing; the measured run had a pool of 150+ live walkers. Signal bytes are decoded but no lens prim is driven;
articulated-bus bend, livery materials, per-slot metal/grime/roughness, bags, umbrellas and seated poses are missing or
approximated.

**The look.** M3 applies the core's environment: four presets from Unreal's sun table (`day`, `golden`, `dusk`,
`night`), one clamped sky EXR per preset, a sun and a moon, ACES, per-camera auto/manual exposure with Unreal's meter,
and night emission (lit windows, 64 street lamps, 12 vehicle beam lights). A replayed take's film grade, vignette,
grain, fog, aerial perspective and atmosphere are applied through the closest RTX equivalents, each with a per-key
status. Rain is parsed and not drawn. The preset switch costs about 133–186 ms depending on the run and the meter about
1.5 ms. The captures, the preset table, the replay-look table and the limits are on
[Weather and time of day](/features/weather-and-time-of-day#omniverse-m3-environment-what-is-applied).

**The capture loop.** One render product at the requested size, created once and reused; RGB, distance-to-image-plane
depth and semantic annotators are always attached, and the instance annotator is attached lazily the first time a
capture asks for `instance` or `labels`. The two denoiser guides (`albedo`, `normal`) are served without being
announced, as Unreal serves them: their Replicator AOVs are attached to the same product the first time a capture asks.
One capture at a time, one sensor group per capture, no second product for a group. A capture with a side above 4096 is
rendered in tiles and stitched (non-RGB outputs); `render_mode="pathtrace"` renders the RGB plane with the RTX path
tracer. The five announced outputs are `rgb`, `depth`, `semantic`, `instance` and `labels`.

**The GUI viewing path.** `run.sh` (container) or `launch.sh` (host) opens the same stage in a Kit window with
`load_scene.py`'s look: sun, a Kit-created sky dome with the Poly Haven EXR, ACES tonemapping, ambient occlusion, fog
off; cameras `/Cam` (aerial) and `/Cam2` (street). The timeline plays the recorded 60 s take. A live command channel
executes Python inside the running Kit when a file changes — `highlight_roofs.py`, `semantic_mask.py`, `load_drone.py`
and viewport captures are the shipped examples. The GUI does not attach to the core.

![Rooftop classes highlighted in the GUI session](/img/feat/omniverse-renderer-roof-highlight.jpg)

*An aerial viewport capture from the GUI session after `highlight_roofs.py` (`out/gui-drone/2_drone_far_aerial.png`).
The script binds emissive overrides to the `rooftop` (orange) and `rooftop_equipment` (cyan) classes from
`label_semantics.py`; it writes only to the session layer, so nothing is saved into the stage. The camera is the
`/CamTrack` aerial camera from `load_drone.py`. This is a viewing aid, not a semantic output.*

![The drone chase camera in the same GUI session](/img/feat/omniverse-renderer-drone-chase.jpg)

*`out/gui-drone/3_chase.png`, the `/CamDrone` chase camera from `load_drone.py`: an animated quadcopter flies a 120 m
circle around W 120th St & Amsterdam Ave while the highlighted roofs stay in view. The drone model is scaled 12× for
viewing; its file stays 0.95 m. This demonstrates the viewing path, not the API renderer.*

## General features

Every control below is a `kit_host.py` argument; `--help` prints the same list. Defaults are the values in the source.

**`--host`** — the core's host, default `127.0.0.1`.

**`--port`** — the core's API/renderer port, default `2000`. The container must share the core's network namespace
because the core listens on loopback.

**`--quality`** — `low`, `medium`, `high` or `cinematic`, default `high`. It is this renderer's RTX tier and the `tier`
it announces in the hello. `high` is Kit 106.5's own defaults, so a default run is unchanged; see
[Quality tiers and the GPU](#quality-tiers-and-the-gpu) for what each tier sets and what was measured.

**`--gpu`** — the render GPU index, passed to `SimulationApp` as `active_gpu` (Kit's `/renderer/activeGpu`). Default
`None` leaves Kit's choice, the first GPU on a single-GPU host.

**`--quality-flag`** — a file whose text names a tier, re-applied when it changes. It is an A/B control that lets one
Kit session measure two tiers; it changes the RTX settings but not the tier already announced in the hello.

**`--scene`** — the stage to open; default `$VALDADA_SCENE`, else `out/usd/scene.usda`. A missing stage exits while
opening it; the log says `(MISSING; run tools/usd/compose_scene.py first)`.

**`--repo`** — the repository root used to resolve assets; default `$VALDADA_REPO`, else this file's repository.

**`--width`, `--height`** — the headless `SimulationApp` window and warm-up product size, default 1280 × 720. They do
not force a capture size.

**`--subframes`** — Replicator `rt_subframes` per capture. Default is the tier's count: 1 at `low`, 2 at `medium` and
`high`, 4 at `cinematic`. S1 measured 2 with AA off as the shipping setting; 1 is cheaper but has more temporal ghost.

**`--aa`** — `fxaa`, `off`, `taa`, `dlss` or `dlaa`, default `fxaa`. It writes `/rtx/post/aa/op` (fxaa 2, off 0, taa 1,
dlss 3 with Kit's limited-ops profile, dlaa 4). FXAA is spatial and has no history, so a lamp change shows on the next
frame; Kit's own DLSS-family default smeared a lamp change over many frames. S1 used `off`. See
[Default conditions](#default-conditions) for the measured lag and noise of each mode.

**`--dlss`** — `0`, `1` or `2`, default `0` (off). Modes 1 and 2 cost about +28 and +60 ms per step in S1.

**`--state-every`** — log every Nth `render.state` when counts hold, default `100`.

**`--load-timeout`** — seconds to wait for the stage's file loads, default `300`. Textures may keep streaming after
the stage opens; MDL/shader compiles are not counted in `render.loaded`.

**`--no-scene`** — debug: skip the stage and run an empty world.

**`--no-actors`** — M0 behaviour: draw no vehicles and no walkers, no pools and no Fabric writes.

**`--no-walkers`** — draw vehicles but not walkers; skips the walker pool and its skeleton writes.

**`--writer`** — `fabric` (default) or `usd`: the pose writer when actors are drawn. `fabric` is the S3 crash-free
path; plain USD cost 15.32 ms for 150 walkers versus 2.03 ms on Fabric.

**`--renderer-ground-labels`** — keep the export's ground classes and send `ground_classes: "renderer"` in the hello,
so the core adds no depth plane and fills nothing. Also `VALDADA_RENDERER_GROUND_LABELS=1` (or `true`, `yes`, `on`).

**`--label-source`** — `instance` (default) or `semantic`. `instance` uses
`instance_id_segmentation_fast`; `semantic` is the experimental one-annotator path, which failed its Kit spike in
Replicator 1.11.35 (every capture returned `internal`). Keep the default.

**`--instance-readout`** — `fast` (default) or `legacy`. `fast` reads the raw uint32 uid plane and a cached uid→path
map (0.8 ms p50); `legacy` calls `get_data()`, which rebuilds a 205 k-entry dict every capture (~364.7 ms p50) and is
kept for comparison.

**`--instance-label-budget`** — `full` (default), `instancers` or `static`; also `$VALDADA_INSTANCE_LABEL_BUDGET`.
It releases static-scenery labels in the session layer for the cost experiment: `instancers` drops tree/furniture
PointInstancer labels (17,633 uids), `static` every scenery label outside `/Sim`. It does not change the image or the
205 k readout map, so it is a uid-budget experiment, not a latency lever.

**`--amodal-cuboid`** — opt in to the experimental projected-cuboid amodal fields; the hello then says `amodal: true`.
With `render.capture.amodal > 0`, the N largest rows get an amodal bbox, area and occlusion projected from the actor's
kind cuboid. It does not render an occluder-free pass, so the numbers are geometric estimates.

**`--cull-union` / `--no-cull-union`** — cull against the cameras of this and the previous frame; default on. With it,
capture groups at different poses do not toggle each other's prims; `--no-cull-union` is the old one-camera cull.

**`--cull-frustum` / `--no-cull-frustum`** — hide vehicles whose bounding sphere is outside the capture camera's
frustum; default on. A hidden prim has no projection in the image, so the cull is exact for the pixels it removes.

**`--cull-distance`** — additionally hide vehicles farther than this many metres from the capture camera; default `0`
(off). Only honest when the camera cannot resolve the vehicle.

**`--cull-margin`** — extra metres added to each frustum half-space; default `0` (conservative). A positive value is a
testing aid, not a shipping setting.

**`--glass` / `--no-glass`** — bind the vehicles' glass to Unreal's opaque dark glossy material; default on.
`--no-glass` keeps the prototypes' own translucent glass and is the A/B control for the exposure difference the glass
binding once caused.

**`--no-env`** — the M0–M2 static look: no preset, night or look application and no per-camera exposure.

**`--env-report`** — a JSON path; the effective environment is written after every change (latest plus a 200-entry
history).

**`--default-aerial` / `--no-default-aerial`** — Unreal's default aerial perspective (scale 0.25 from 100 m) as RTX
distance fog before a take sets a look; default on. `--no-default-aerial` is the A/B control.

**`--exposure-k`** — an additive EV calibration of Kit's exposure scale; default `0.0`.

**`--no-night-emission`** — no window emissive, street lamps or vehicle beams (the A/B control).

**`--night-lights-flag`** — a file for `check_m3` A/B runs: `0` no lights, `l` street lamps only, `b` beams only, any
other text both; windows always stay; read at every capture.

**`--pt-warmup`** — render one path-traced frame at start. Its shaders compile on the first one (minutes on a cold
cache) and the core waits 180 s for a capture, so use it on a host that serves path-traced cameras.

**`--dev-session DIR`** — the persistent dev renderer: poll `DIR` for `kit_session.py` requests (reload the
`valdrada_omni` code, re-attach to another core) between messages; off by default. See
[Iterate with the dev-kit session](/how-to/iterate-with-the-dev-kit-session).

**Debug environment.** `VALDADA_DEBUG_STALE_DEPTH=1` makes the capture serve the previous depth buffer instead of the
current one, so `check_step0.py` can prove its classifier reports a lag. It is a negative control, not a feature.

## Notable options

### Quality tiers and the GPU

`--quality` selects one of four RTX tiers and the `tier` the hello announces. The tiers follow the direction of
Unreal's `Data/tiers.json`: `low` switches the expensive lighting off, `cinematic` buys samples. `high` is Kit 106.5's
own state and **writes nothing** (Kit has ambient occlusion, indirect diffuse and reflections on and `maxMipCount` 15;
its sample, bounce and streaming-budget keys are unset there, and writing the table's numbers for them lowered the night
frame's raw median by 0.15 EV), so the default run leaves Kit's settings as they are.

| Tier | Ambient occlusion | Indirect diffuse (GI) | Reflections | Texture ceiling (`maxMipCount`) | Streaming budget | `rt_subframes` |
|---|---|---|---|---|---|---|
| `low` | off | off | off | 11 (1024 px) | 0.35 | 1 |
| `medium` | on, 2–6 samples | off | off | 12 (2048 px) | 0.50 | 2 |
| `high` | Kit's own (on) | Kit's own (on) | Kit's own (on) | Kit's own, 15 | Kit's own | 2 |
| `cinematic` | on, 6–18 samples | on, 3 bounces, 2 samples | on, 2 bounces, 2 spp | 16 (32768 px) | 0.80 | 4 |

Kit 106.5 exposes no global render-target resolution scale for a headless render product, so the tier's resolution
budget is the texture-resolution ceiling (`/rtx-transient/resourcemanager/maxMipCount`) and the streaming memory budget,
Kit's counterpart of Unreal's streaming pool. `apply_quality()` writes the values of a tier that is not `high`, reads
them back and logs one `tier : …` line with the settings and the subframe count, and `--quality-flag FILE` re-applies a
tier when the file changes (the hello's `tier` does not change with the flag).

**The effect of the tiers on the image and the tick time is unmeasured.** No artifact holds an A/B run: the settings
were checked by readback and `check_ops_host.py` (43/43, host), and the Kit sessions ran at `high`, which writes
nothing. `--gpu N` is passed to `SimulationApp` as `active_gpu`; on this host (one GPU) the device selection itself is
**untested**.

### Load status: `pending`, `resident` and `compiling`

The renderer answers `render.load` with `render.loaded`. The answer echoes the load set's `seq` (the core ignores an
answer to an older set), carries a `pending` integer and a `resident` object. The table is for the default block scene;
the stream mode's fields are in [the next section](#whole-city-mode-stream):

| Field | Meaning |
|---|---|
| `pending` | The number of work items Kit still reports; equal to `resident.compiling` |
| `resident.tiles` | `"static scene.usda"`: the stage is one static block, not a tile set |
| `resident.levels` | The static stage's map blocks: the tile prims under `/World/Tiles` (24 on the shipped block), Unreal's streamed levels |
| `resident.cells`, `resident.chunks` | The core's baked load set for the cameras, as received |
| `resident.levels_pending`, `resident.cells_pending` | Always `0`: the static stage has no cell tables and every level is open |
| `resident.compiling` | Files still loading plus a bounded streaming window (below) |
| `resident.status` | Kit's own status message, when it has one |

`compiling` counts two things and deliberately not a third. **Files still loading** (`get_stage_loading_status()`:
textures, MDL modules, sublayers) always count. **Texture/geometry streaming** (`get_stage_streaming_status()`) counts
only for 2 s after this renderer has received a capture, and only while no file load is in flight; a renderer that has
not captured yet reports the streaming flag busy forever, which would hold `world.wait_until_loaded()` before the first
tick. **PSO/shader compilation is not counted**: Kit 106.5 exposes no such counter.

`world.wait_until_loaded()` returns only when every attached renderer has the current load set in and reports
`pending: 0`. Measured in one Kit session (cold start, `--gpu 0 --quality high`): on attach, with the warm-up renders
finished and no tick, camera or capture yet, the renderer row read `pending 0 (compiling 0)` and
`wait_until_loaded()` returned `{'loaded': True, 'seconds': 0.4, 'tiles': 17, 'macro': 0}` in **0.37 s**; three captures
after that ran cleanly. On a stage with real file loads in flight the answer is not zero: the host check holds
`pending 2` while two files load, and a capture's streaming shows `1` for at most 2 s and then `0`.

### Whole-city mode: `--stream`

`--stream` (also a `run_omniverse.py` flag) opens the whole-city master `out/usd_full/scene_full.usda` with no tile
loaded and keeps a ring of tile payloads round every camera of the core's load set. It is opt-in and newer than the
block scene, which stays the default and the reference for the parity gates. The hello carries `load_cameras: true`, so
each `render.load` also carries the cameras' x and z; `valdrada_omni/stream.py` turns them into the tiles to hold and the
host toggles at most 2 payloads in and 4 out per `app.update()`. In this mode `render.loaded` is real:

| Field | Meaning in stream mode |
|---|---|
| `pending` | `resident.compiling` plus the tiles and far cells still to load or hide, plus one for a short settling window after a toggle |
| `resident.tiles`, `resident.far` | near tiles and far tiles in |
| `resident.levels` | near plus far payloads in |
| `resident.levels_pending`, `resident.cells_pending` | tiles still to load or hide; load-set cells whose tile is wanted but not in yet |
| `resident.night`, `resident.buildings`, `resident.uids` | tiles in their `_night` variant, buildings in the resident tiles, the semantic-table cost of the resident tiles |

A capture does not depend on `pending`: the host holds it until the 3 × 3 tiles round its camera are in (`--stream-gate-s`,
60 s). `world.wait_until_loaded()` takes minutes for a fresh teleport (124 to 214 s with actors drawn in the measured run), so give it a timeout of
minutes. Tuning flags, all in the [CLI and environment reference](/reference/cli-and-env): `--stream-max-tiles` (49),
`--stream-max-buildings` (8,000), `--stream-uid-budget` (36,000), `--stream-loads` (2), `--stream-unloads` (4),
`--stream-far-radius` (8,000 m), `--stream-far-hide-min-near` (1), `--stream-gate-s` (60), `--stream-texture-budget`
(0, Kit's own), `--stream-table-recycle` (44,000), `--stream-walker-slots` (240) and `--stream-ready-block` (off). The explanation, the measured numbers and
the limits are in [How the whole city loads in Omniverse](/explanation/omniverse-streaming).

### Capture size: one product, tiling above 4096

The hello declares `3840 × 2160`, as Unreal does, but the capture path clamps each side to 1–8192 (`Capturer._clamp_size`).
One render product is cached at the requested size and only recreated when the size changes; a recreation pays one
warm-up render.

Before creating a product the renderer checks free GPU memory (`gpu_headroom_error`). The estimate is 450 MiB per
megapixel plus 96 MiB per megapixel for the instance annotator and 48 for each guide, and a 1 GiB reserve, credited with
the memory of the product it replaces (the path tracer adds its own margin); a product that does not fit is refused with
`internal` instead of letting Kit die on `VK_ERROR_OUT_OF_DEVICE_MEMORY`. The estimate comes from measured products on
the 24 GiB RTX 3090: 1920 × 1080 used 10,271 MiB, 3840 × 2160 used 12,410 MiB and 4096 × 4096 used 15,976 MiB, and the
annotators measured 72.5 MiB per megapixel for instance and 42.2 for each guide. 6144 × 6144 as one product ran the GPU
out of memory and **killed Kit**, which is why the renderer tiles a side above 4096 instead of scaling the product. The
guard sees only the memory in use when it runs: under 15.7 GiB of other jobs' use it refused products that no longer
fit, and it cannot see another process allocating at the same time.

A capture with a side above 4096 is rendered as equal tiles of at most 4096 a side: 8192 × 8192 becomes 2 × 2 tiles of
4096 × 4096, 5120 × 5120 becomes 2 × 2 of 2560 × 2560. Every tile uses the same pose, near, far and focal length, a
film window of `tile / full` and the aperture offsets, so it is exactly that part of the frame; the last column or row
may reach past the image and only its valid part is kept. Depth, semantic, albedo, normal and instance planes are
produced per tile and pasted; the instance ids are stitched into one plane **before** the label block, so a vehicle
crossing a tile border is one row whose area and box cover all tiles. An `rgb` request on a tiled capture answers
`bad_request`, because RGB renders at the server's `--res`; the core never asks for it. A tiled capture adds `tiled`,
`tiles`, `tile_size` and `renders` to the timing block.

Tiled captures **ran on Kit** (cold start, quiet GPU, `check_outputs_parity.py` 97/97, `out/kitgate/P3_outputs_parity.log`).
1920 × 1080, 3840 × 2160, 4096², 5120² and 6144² all answered; 8192² answered in 4 tiles of 4096² in 15.9 s of capture
time (22.3 s wall) with 9.8 GiB of GPU memory in use. Against a direct 2048 × 2048 capture of the same view, the depth of
the 4 × 4 block means differs by 0.007 % at p99 and the semantic plane agrees on 99.993 %. The sign of the vertical
aperture offset is confirmed: a 1280 × 720 frame rendered as four 640 × 360 tiles equals the untiled frame (depth within
0.5 % on 99.7 % of pixels). There is no real tile seam: at 4096² the difference along the tile borders is as large
between two untiled captures as between tiled and untiled (normal band 1.795 against a render-to-render floor of 1.470;
depth within 0.5 % on 97.9 % of the band against 98.4 % untiled-against-untiled), because the band holds the image
centre's edges, whose pixels change between renders. The grid, the per-tile frustum and the stitch are also host-tested
(`check_outputs_host.py`, 126/126). The idle tile product is released after a short grace period (logged by the
renderer).

### Guides: `albedo` and `normal`

Like Unreal, this renderer serves the two denoiser guides without announcing them. A capture may ask for `albedo` and
`normal` in addition to the five outputs; both are `rgba8` planes at the capture's size.

| Guide | Encoding | Source and cost |
|---|---|---|
| `albedo` | RGB = the surface's diffuse albedo, alpha 255 | Replicator's `DiffuseAlbedo` AOV. Kit 106.5 delivers it at half the product's resolution and it is nearest-neighbour resampled, so every value is a colour a surface has. Measured 27,713 distinct colours at 1280 × 720 |
| `normal` | RGB = `round(255 × (0.5 + 0.5 n))`, alpha 255, `n` the **world** normal | Replicator's `normals` AOV, converted in row bands so an 8192² plane needs no float temporary. A straight-down camera reads 128,255,127 on the ground (measured at yaw 0° and 90°) |

Both AOVs are attached lazily to the same cached product the first time a capture asks for them, so a run that never
asks pays nothing. The readback and conversion cost in the measured 1280 × 720 four-plane capture was 17.3 ms for
albedo and 37.3 ms for normal (`check_outputs_parity.py`, cold start, quiet GPU, `out/spikes/outputs_parity/results.json`).

### Ground labels: core fill or the export's own

By default the host releases the ground labels of road, grass, sidewalk and terrain prims in the session layer and
leaves `Curb`, `PaintWhite` and `PaintYellow` labelled. The core then fills the released, class-0 ground pixels from
the frame's depth and its surface query, which adds gutter, bus lane, plaza and footpath. The renderer log says:

```text
[m0] ground : released grass 24, road 1452, sidewalk 23, terrain 24 on 1523/1523 ground prims (session layer);
              kept Curb, PaintWhite, PaintYellow labelled; the core fills the released pixels from the simulation's surface
```

With `--renderer-ground-labels`, nothing is released and the hello says `ground_classes: "renderer"`:

```text
[m0] ground : --renderer-ground-labels: keeping the renderer's ground classes (the core fills nothing)
```

The semantic plane then carries road, sidewalk, grass and terrain from the export plus curb and paint, and no depth
plane is requested. On the measured M0 view the fill cost 1,504 ms for 530,740 pixels on the first tick and pushed
that run's p95 over its 250 ms bar; the M1 vehicle check defaults to the renderer's own labels for that reason. The
full trade-off is on [Ground classes](/features/ground-classes) and in [How to choose where ground classes come
from](/how-to/choose-ground-class-source).

### Labels: instance plane and amodal

M2 makes `instance` and `labels` real. The instance plane is `instance_rgba8`; its code is
`r + g*256 + b*65536`, and the id is `code × 5,029,001 mod 2^24`. Only actor pool roots are labelled; static scenery
is code 0; wheels and other sub-parts resolve to the vehicle root, so a wheel carries the vehicle's code. Label ids are
sequential in first-seen order and kept per key for the session; keys are `veh:<kind>:api<id>`, `ped:api<id>`, or the
non-API `veh:<kind>:<id>` / `ped:<id>`. The row carries a visible bbox, area, truncation, pose, dimensions, speed,
moving flag and kind.

Amodal is off by default. `--amodal-cuboid` is the experimental opt-in; its bbox is the union of the visible pixels and
the projected kind cuboid, and `occlusion = 1 − visible/amodal_area`. It counts occluders only through the visible
plane, unlike Unreal's scene-hidden second pass. The measured IoU of the visible bbox against the independently
projected kind cuboid was 0.61 for a taxi and 0.54 for a walker at the acceptance view; the 0.8 bar was wrong for these
bodies, and the defensible bar is 0.5 plus containment and back-projection checks.

### One group per capture

A capture asking for a second render product at a different size pays a warm-up plus, in S1, +396 to +522 ms for a
second product in one step. The client therefore serves one group at a time and reuses one product. A script with
several full-rate camera groups will see higher tick times; a second group at another size triggers a product
recreation. There is no multi-product design in the shipping client.

### The GUI viewing path

Use `run.sh` or `launch.sh` when you want to look at the city, not when you want API frames. `load_scene.py` sets the
look, the timeline plays the recorded take, and the command channel runs Python inside Kit. Example commands from the
repository root:

```bash
# container, desktop session
bash tools/usd/omniverse/docker/run.sh
# host install
bash tools/usd/omniverse/launch.sh

# a command-channel action: orange roofs, cyan equipment; run again to toggle off
cp tools/usd/omniverse/highlight_roofs.py /tmp/valdrada-kit/cmd.py

# the drone demo: quadcopter, chase camera, tracked aerial camera
cp tools/usd/omniverse/load_drone.py /tmp/valdrada-kit/cmd.py
```

A viewport capture from inside the channel:

```python
from omni.kit.viewport.utility import get_active_viewport, capture_viewport_to_file

async def run():
    for _ in range(120):
        await app.next_update_async()
    cap = capture_viewport_to_file(get_active_viewport(), "/tmp/shot.png")
    await cap.wait_for_result()
```

The GUI runs the recorded `/Sim` take, whose pedestrians are peds24 bodies with MetaHuman-derived terms. Do not build
a dataset from a GUI frame. A live renderer releases that reference at open, so a live capture contains only the
Rocketbox pool.

## The other routes to the same feature

A Python script does not configure the renderer; it connects to the core the renderer attached to and asks for the
outputs it serves:

```python
import spatialtwin
from spatialtwin import Location, Rotation, Transform

client = spatialtwin.Client("127.0.0.1", 2000)
client.set_timeout(120)
world = client.get_world()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
print(client.get_server_info()["renderer"])      # the attached omniverse client and its outputs

m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)
lib = world.get_blueprint_library()
cam = world.spawn_actor(lib.find("sensor.camera.semantic_segmentation"),
                        Transform(Location(here.x, here.y, 8), Rotation(pitch=-10, yaw=90)))
cam.listen(lambda image: print(image.frame, image.width, image.height))
world.tick()
cam.destroy()
```

The wire route is the render protocol. A renderer opens with a hello that names its outputs, then receives
`render.load`, `render.state` and `render.capture`:

```json
{"method": "render.hello",
 "params": {"protocol": "valdrada.render/0", "renderer": "omniverse", "version": "valdrada_omni 0.1.0",
            "outputs": ["rgb", "semantic", "instance", "depth", "labels"], "max_size": [3840, 2160],
            "tier": "high", "amodal": false, "gpu": "NVIDIA GeForce RTX 3090"}}
```

The command-line route is the flag list above; the environment routes are `VALDADA_SCENE`, `VALDADA_REPO`,
`VALDADA_RENDERER_GROUND_LABELS`, `VALDADA_INSTANCE_LABEL_BUDGET`, the debug `VALDADA_DEBUG_STALE_DEPTH` and the opt-in
`VALDRADA_EXPOSURE_API=1` (the unregistered per-camera schema; the global tonemap path is the default).
[Command lines and environment](/reference/cli-and-env) has the full table. [Omniverse client modules](/reference/omniverse-client)
maps every file.

## Status

The measured milestones, on Kit 106.5 / Isaac Sim 4.5, RTX 3090, 1280 × 720:

| Milestone | Result | Numbers |
|---|---|---|
| **M0** link, load, three planes | 9/9 checks, 2026-12-03 | tick p50 176 ms / p95 221 ms; class shares road 49.8%, building 32.5%, vegetation 8.2%, sidewalk 7.2% |
| **M0 + core ground fill** | 8/9 checks, 2026-12-04 | tick p50 1,276 ms / p95 2,806 ms; fill 1,504 ms for 530,740 px; first tick 28,180 ms |
| **M1 vehicles** | 3 of 4 acceptance items, 9 of 11 checks, 2026-12-04 | tick p50 216 ms / p95 334 ms (owner accepted the p95); pool write 7.65 ms p50 / 19.62 ms p95; wheels 85.63 rad over 217 steps |
| **M1 walkers** | 12/12, 220 ticks | tick p50 184.2 ms / p95 185.8 ms; 150+ walkers; pedestrian share 0.567%; RSS flat at 16,414.72 MiB; 220/220 projection and depth checks |
| **M2 instance and labels** | 30/31 checks with the fast readout; all three tutorials | readout 0.8 ms p50 (was 364.7 ms); instance step +69.0 ms p95; the +30 ms cost bar fails on every run: +102.7 ms p95 after the pose-change work, and in the final cold run on a quiet GPU capture total p50 179.4 → 295.8 ms (+116 ms) and p95 203.4 → 970.2 ms (one spike among 8 ticks); 99.94% of nonzero instance pixels in a label row; IoU 0.61 taxi / 0.54 walker |
| **M3 environment** | 33 passed / 0 failed / 3 skipped, 2026-12-07; regressions run separately | preset medians 39.3 > 35.0 > 24.2 > 15.6; meter p50 1.5 / p95 2.1 ms; preset switch p50 133 / max 149 ms; emission switch 121 / 137 ms; night tick p50 1,006 ms |
| **Replay look and the final M3 runs** (parity rows 10, 42, 43, 46, 67) | 45 passed / 1 failed / 3 skipped (50 checks) on the run that added the four-view and replay-look checks; 44 passed / 2 failed / 3 skipped in the cold runs of 2026-12-10 with `sharp` available; **47 passed / 0 failed / 3 skipped (51 checks)** on the final code (dev session, 2026-12-11, `--no-regressions`) | `dome_k` golden 0.7 → 0.25, dusk 0.55 → 0.30 → 0.18; grade \|Kit − page\| 4.64 /255 against 8.41 ungraded; 26/26 keys recorded, 6 unsupported; preset switch p50 139 / max 186 ms. The two cold-run failures were the mean-luma ordering (day 59.1, golden 48.3, dusk 32.9, night 33.4) and the multiview no-pinned-EV bar; both are closed on the final code. The ordering is now the median ordering (39.4 / 33.6 / 22.8 / 16.3), a full-frame mean for day > golden > dusk, and dusk > night on the mean of the pixels below Y = 100 (30.2 against 24.1), because lit windows and lamps make night's full-frame mean equal to dusk's; the no-pin bar passes after the dusk `dome_k` refit 0.30 → 0.18 (closest metered EV 0.44 from a clamp). The 47 / 0 / 3 run used the first version of the narrowed bar; the shipped bar ran alone and passes (3 of 3). A first run read 46 / 1 / 3 (one `film.Grain` replay row, cause unknown, not reproduced) |
| **Outputs parity** | 97/97, cold start, quiet GPU | `bad_request` and `unsupported_output` paths, `depth_max`, warm frames, guides, path tracing, 8192² in 4 tiles in 15.9 s with no real seam |
| **Pose changes** | 14/14, cold start, quiet GPU | tick p50 0.91 s for three groups at three poses; 13/14 on the shared GPU, where only the 1.5 s tick bar failed at 1.55 s |
| **S4 live walker skinning** | Pass | Fabric joint arrays 2.03 ms p50 / 2.32 ms p95 for 150 walkers against a 15 ms bar; 600 ticks, no leak |
| **M4 whole-city streaming** (opt-in `--stream`, 2026-12-13) | Built; driven on Kit at seven places in all five boroughs; five of thirteen named probes marked failing against their bars | 14 consecutive teleports, every capture drawn; fresh teleport 124–214 s with actors drawn (65–75 s without); RAM 13.9–15.2 GiB, GPU 10.2 → 15.5 GiB; depth error 0.4–1.4 mm at 31 km; classes 98.9–100 % against the block at Harlem; pedestrians drawn and labelled at every place through a pool of 240 slots ([How the whole city loads in Omniverse](/explanation/omniverse-streaming)) |

The M2 row's first figures are the 2026-12-06 fast-readout run; an earlier full-scene run passed 21/25 before the readout
and IoU fixes. The M3 row is the 2026-12-07 run with the true percentiles; its nested regressions were run separately.
The cold-start runs of 2026-12-10 were on a quiet GPU. The GPU was shared with other work afterwards, so the owner skipped the final cold-start re-runs: the 2026-12-11 results on the final code (`check_m3.py`, `conformance_api.py`, Unreal's `e2e_api.py` and `e2e_check.py`, the 22 examples, the actor checks) are dev-session runs, functional evidence only (see [Omniverse status and open risks](/explanation/omniverse-status-and-risks#evidence-on-the-final-code)).
The parity table (`docs-vitepress/specs/omniverse-ue5-parity.md`) is the reference for what is still different from Unreal.

## Debugging

The renderer logs with a fixed `[m0]` prefix (a log prefix, not the milestone). Read, in order:

| Line | What it tells you |
|---|---|
| `[m0] starting SimulationApp` … `SimulationApp ready in … s` | Kit is up; a cold start can spend minutes compiling PSO/MDL |
| `[m0] stage : open after … s` | the 24-tile stage loaded; a missing file exits here |
| `[m0] semantic : releasing roof_structure labels …` | the uid budget was fitted; 137,774 → 47,368 instances |
| `[m0] ground : released …` or `--renderer-ground-labels: …` | which ground mode is active |
| `[m0] renderer : ready, attaching to …` | the hello is about to be sent; wait for this line |
| `[m0] m1capture … total_ms= … step= … read= … convert= …` | one capture's breakdown; `ground_ms` is added by the core |
| `[m0] capture : FIRST …` | a warm-up capture, not steady state |
| `[m0] env applied: preset=… night=… switch_ms=…` | one real environment change and its cost; repeated identical states log nothing |
| `[m0] env        : disabled (--no-env)` / `night      : disabled (--no-night-emission)` | the M3 A/B controls are active |
| `[m0] night      : N=… windows scale on …`, `lights lamps=… beams=…` | the night layer applied the factor and selected lights |
| `[m0] exposure   : global; base exposureTime …` | the exposure fallback in force |
| `[m0] capture : … failed (…); re-stepping (n/3)` | one failed capture and its retry |
| `[m0] signal 15: stopping` and `renderer : stopped` | shutdown; check the final error counter |

The core side prints `renderer #N: omniverse valdrada_omni 0.1.0 (rgb, semantic, instance, depth, labels; tier high)`.
If no such line appears, nothing is attached and every sensor fails `needs_renderer`.

| Symptom | Likely cause | What to do |
|---|---|---|
| Every capture empty, annotators return no pixels | Kit's semantic uid table overflowed (65,533); an earlier 24-tile stage needed 137,774 | Check the `semantic` line; do not remove the `roof_structure` release without a uid census |
| First frame takes minutes, CPU high and GPU idle | PSO/MDL compilation, not a hang | Wait; use a warm shader cache; run one Kit process at a time |
| Depth is one capture behind RGB/semantic | The S4 rig observed `distance_to_image_plane` returning the previous capture | Use the semantic plane for frame-exact tests; characterize depth before a dataset run; see [Depth](/features/depth) and [Omniverse status and open risks](/explanation/omniverse-status-and-risks) |
| A second camera group is much slower | One product; a size change recreates it | Keep groups at one size; expect +396–522 ms for a second product in a step |
| `unsupported_output` / `needs_renderer` | The capture asked for an output the renderer does not draw (anything beyond the five announced outputs and the `albedo`/`normal` guides) | Check the core's renderer line and the request's `outputs` |
| GUI shows the recording but the API sees nothing | The GUI path does not attach to the core | Use [How to run the Omniverse renderer](/how-to/run-omniverse-renderer) for API frames |

The checks are the fastest way to prove health: `check_m0.py`, `check_m1.py`, `check_m1_walkers.py`, `check_m2.py`,
`check_m3.py`, `check_outputs_parity.py`, `check_pose_change.py`, `check_actors_parity.py`, `check_env_host.py`,
`check_ground_classes.py`, `check_step0.py` and `check_pools_host.py`. The Kit checks start the core and the container;
the host checks need neither. Each prints `[PASS]`/`[FAIL]` per check, and the Kit runs write logs under
`out/spikes/<run>/`. [How to run the Omniverse checks](/how-to/run-omniverse-checks) has the commands.

## Limits and availability

| Area | What exists | What does not |
|---|---|---|
| Coverage | Default: static 24-tile block plus far skyline. Opt-in `--stream` (2026-12-13): the whole city, all 3,532 near tiles and 261 far tiles, loaded as tile payloads round every camera; measured on Kit at seven places in all five boroughs | In stream mode: a pedestrian pool beyond 240 slots, instance ids for static scenery (class labels only), fast teleports (minutes, not seconds), and parity-suite runs; in both modes: cells/chunks/landmarks |
| Environment | Four presets, per-preset dome, sun/moon, ACES, auto/manual exposure, night windows/lamps/beams (M3); a replay's film grade, vignette, grain, fog, aerial perspective, atmosphere and skylight, with per-key status | Rain (parsed, not drawn); six replay-look keys with no RTX counterpart; dynamic clouds and cloud shadows; AgX; a held-out view for `dome_k`; live-motion night coverage |
| Actors | Pooled vehicles with wheels, steer, paint, lamps (merged lens), boxes for kinds without a prototype, opaque glass; train cars as unlabelled boxes; Rocketbox walkers with the height rule, a run clip above 2.6 m/s and a cylinder stand-in | Train models; articulated bend; livery/metal/grime/roughness; bags/umbrellas/seated poses; a cold-start (acceptance) run of the lamp, box, run-clip and stand-in code: they were run in the dev session only |
| Signals | State bytes decoded and exposed | Lit lenses; signal heads driven by the cycle |
| Sensors | RGB, depth, semantic, instance, labels; path-traced RGB; the unannounced `albedo` and `normal` guides | More than one full-rate group; any output the hello does not announce |
| Labels | Visible boxes, area, truncation, pose, keys; opt-in projected-cuboid amodal | Unreal-style scene-hidden amodal; label rows for static scenery |
| Size | Declared 3840 × 2160, accepts up to 8192 per axis; non-RGB sides above 4096 are tiled (run on Kit: 8192² in 4 tiles) | RGB above the server's `--res`; a guaranteed capture on a GPU that other jobs fill (the guard refuses a product that does not fit) |
| Platforms | Kit 106.5 / Isaac Sim 4.5, one GPU, one process | Isaac Sim 5.x (needs S1/S3/S4 re-runs); multi-GPU routing |
| Viewing | GUI window, recordings, command channel | WebRTC viewing path; packaged release |

The uid table is the hard constraint behind the stage: the composed 24-tile stage needed 137,774 semantic instances,
and Kit's uint16 table stops at 65,533; releasing `roof_structure` (90,406 instances) leaves 47,368. The whole-city
export avoids the problem with class-only labels on static scenery, but an unload gives no entries back, so stream
mode budgets the resident tiles and recreates the render product at 44,000 entries
([How the whole city loads in Omniverse](/explanation/omniverse-streaming#what-the-renderer-does-with-the-set)).

## Default conditions

| Setting | Default | Notes |
|---|---|---|
| Host / port | `127.0.0.1` / `2000` | Container must share the core's network namespace |
| Quality tier | `high` | `--quality low`/`medium`/`high`/`cinematic`; the hello announces it; `high` writes nothing (Kit's own RTX state) |
| GPU | Kit's first | `--gpu N` passes `active_gpu` to `SimulationApp` |
| Stage | `$VALDADA_SCENE` or `out/usd/scene.usda`; with `--stream`, `out/usd_full/scene_full.usda` | 24 tiles plus far skyline; or the whole-city master with nothing loaded |
| Window / warm-up product | 1280 × 720 | `--width`, `--height` |
| Subframes | The tier's: 1 / 2 / 2 / 4 | `--subframes` overrides; S1's shipping setting is 2 with AA off |
| Anti-aliasing | FXAA (`--aa fxaa`, op 2) | Spatial only: a lamp change shows on the next frame. Lag in ticks to 50 % / 90 % of a lamp change, on / off, and still-frame noise: `fxaa` 0/0, 0/0, 0.418/255; `off` (0) 0/0, 0/0, 0.386; `taa` (1) 0/0, 2/1, 0.535; `dlss` (3, Kit's own former default) 2/never, 7/never, 0.720; `dlaa` (4) 1/never, 5/never, 0.443 (dev session, day, 3 police cars; “never” = not within 8 ticks) |
| DLSS | 0 (off) | Modes 1/2 cost +28/+60 ms per step |
| Actors | Vehicles, walkers and train cars drawn | `--no-actors` or `--no-walkers` disables |
| Vehicle glass | Opaque dark glossy override | `--no-glass` keeps the prototypes' own glass |
| Pose writer | `fabric` | `usd` is the slow, measured alternative |
| Ground classes | Core fill | `--renderer-ground-labels` opts out |
| Label source | `instance_id_segmentation_fast` | `semantic` is the failed experimental path |
| Instance readout | `fast` (raw plane + cached map) | `legacy` is ~364.7 ms per capture |
| Label budget | `full` | `instancers` / `static` for the uid experiment |
| Amodal | Off | `--amodal-cuboid` opts in |
| Frustum cull | On, union of this and the previous frame's cameras | `--no-cull-frustum`, `--no-cull-union`, `--cull-distance 0`, `--cull-margin 0` |
| Capture timeout | 180 s in the core | A slow Kit start is not a capture timeout |
| Outputs | rgb, depth, semantic, instance, labels; albedo and normal unannounced | More than one full-rate group |
| Environment | on, `day` from the core | `--no-env` restores the M0–M2 static look; the preset comes from the core's `env`, not a renderer flag |
| Night emission | on | `--no-night-emission` disables windows, lamps and beams for an A/B control |
| Exposure | auto, `base_ev + EV + compensation` | `--exposure-k` adds a calibration EV; `VALDRADA_EXPOSURE_API=1` opts into the unregistered per-camera schema |
| Env report | off | `--env-report PATH` writes the effective env after every change (latest + 200-entry history) |
| Default aerial | on | `--no-default-aerial` removes Unreal's default aerial-perspective fog (the A/B control) |
| Path-tracer warm-up | off | `--pt-warmup` renders one path-traced frame at start |
| Dev session | off | `--dev-session DIR` makes the renderer reloadable |
| Maximum size | Declared 3840 × 2160, accepted up to 8192 per axis | A capture that needs a 4096² tile the GPU cannot hold fails `internal` |

::: warning Two different products share one name
The live renderer (`kit_host.py`) and the GUI viewing path (`run.sh`/`launch.sh`) both open `scene.usda`, but only the
live renderer attaches to the core. The GUI plays the recorded `/Sim` take and draws peds24 bodies, whose licence
forbids dataset use. Live frames use the Rocketbox pool. Do not mix the two in a dataset.
:::

::: warning Gaps are reported, not hidden
`instance` and `labels` on this client come from the same render product as RGB and semantic, which is why the group
works end to end. The `albedo` and `normal` guides are served but not announced, as on Unreal; an output outside the
five announced ones and those two guides is refused, and the core turns that into `needs_renderer` for the sensor. A
camera asking for a second full-rate group is not refused, but it will not meet the tick budget — the cost is
measured, not a bug.
:::

## Related

- [Renderer backends](/features/renderer-backends) — the four routes and how to pick one.
- [Ground classes](/features/ground-classes) — the core fill versus the export's labels.
- [Instance segmentation and object labels](/features/instance-segmentation-and-labels) — the plane and row formats.
- [Cameras and sensors](/features/cameras-and-sensors) — the five outputs and group formation.
- [How to run the Omniverse renderer](/how-to/run-omniverse-renderer) — core, container and compose commands.
- [How to open the city in the Omniverse GUI](/how-to/open-in-omniverse-gui) — the viewing path, the command channel and the drone.
- [How to run the Omniverse checks](/how-to/run-omniverse-checks) — the acceptance scripts.
- [Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes) and [Fix empty semantic captures](/how-to/fix-empty-semantic-captures) — the two common failures.
- [Omniverse client modules](/reference/omniverse-client) — file-by-file map and settings.
- [Omniverse status and open risks](/explanation/omniverse-status-and-risks) — the measured status and the risks.
- [Why the Omniverse backend is built this way](/explanation/omniverse-design) — the design decisions.
- [How the whole city loads in Omniverse](/explanation/omniverse-streaming) — the `--stream` mode next to Unreal's loader.
