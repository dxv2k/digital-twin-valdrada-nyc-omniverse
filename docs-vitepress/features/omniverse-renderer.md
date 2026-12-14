---
title: The Omniverse renderer
kind: feature
---

# The Omniverse renderer

The Omniverse renderer is `tools/usd/omniverse/valdrada_omni/kit_host.py`, a headless Isaac Sim 4.5 (Kit 106.5) process.
It connects to the core on the API port, opens an OpenUSD export of the city, moves pooled vehicle and walker prims to
the poses the core sends every tick, renders the cameras the core asks for, and returns RGB, depth, semantic and
instance planes plus label rows. `tools/usd/omniverse/run_omniverse.py` starts the core and the renderer with one
command ([How to run the Omniverse renderer](/how-to/run-omniverse-renderer)); your script only connects to the core.

```mermaid
flowchart LR
  S["your script: spatialtwin.Client"] -- "API calls (port 2000)" --> C["core: tools/core/serve.mjs"]
  C -- "render.load, render.state, render.capture" --> K["renderer: kit_host.py in Kit"]
  K -- "render.loaded, render.result (planes, labels)" --> C
  C -- "sensor events, tick reply" --> S
  U["out/usd/scene.usda (or out/usd_full/ with --stream)"] --> K
  D["data/ tiles and models"] --> C
```

![A live Omniverse frame at street level](/img/feat/omniverse-renderer-street.jpg)

*A capture from `valdrada_omni/showcase.py` (2026-12-05, 1280 × 720): a street-level camera at a corner of W 120th St &
Amsterdam Ave with signals, a box truck, taxis, a pedestrian and the exported facades.*

![The semantic plane of the same view](/img/feat/omniverse-renderer-semantic.png)

*The semantic plane of the same view (`out/showcase/sem_4.png`). The `roof_structure` class is released when the stage
opens (see [the semantic uid table](#the-semantic-uid-table)), so those pixels arrive as class 0.*

## What happens, in order

1. `kit_host.py` starts `SimulationApp` headless, opens the stage (`--scene`, default `out/usd/scene.usda`), applies the
   lighting setup of `load_scene.py` (sun, sky dome, ACES tone mapping; the GUI path below uses the same one) and renders one warm-up frame.
2. It connects to the core and sends `render.hello`: the five outputs, `max_size` 3840 × 2160, the quality tier, the GPU
   name, and `load_cameras` / `ground_classes` when those options are on.
3. The core answers with the class and vehicle-kind tables and a first `render.load`. The renderer answers
   `render.loaded` with `pending: 0` once Kit has no files left to load.
4. On every `world.tick()` the core sends `render.state`: the environment (`time_of_day`, `night`, `rain`, `clock`) and a
   binary table with the pose, kind, colour and lamp bits of every actor within 300 m of a camera. The renderer writes
   the poses into its prims.
5. For each sensor group the core sends `render.capture` (camera pose, size, outputs). The renderer steps Replicator once
   on a cached render product, reads the planes back and answers `render.result`. The core waits up to 180 s per
   capture.

```mermaid
sequenceDiagram
  participant P as script
  participant C as core
  participant R as renderer
  R->>C: render.hello
  C-->>R: render.load
  R->>C: render.loaded (pending 0)
  P->>C: world.tick()
  C-->>R: render.state (environment, actor poses)
  C-->>R: render.capture (camera, size, outputs)
  R->>C: render.result (planes, label rows)
  C-->>P: sensor events, then the tick reply
```

The messages are specified in [Render protocol](/reference/render-protocol); the modules are mapped in
[Omniverse client modules](/reference/omniverse-client).

## What is drawn

| Content | How | File |
|---|---|---|
| Stage | by default the 24-tile Harlem block (24 tiles of 512 m) plus its far skyline, with the exported materials and textures; with `--stream`, `out/usd_full/scene_full.usda` opened with nothing loaded and tile payloads toggled around the cameras | `scene.py`, `stream.py` |
| Vehicles | pooled prims per vehicle kind; body pose, wheel spin, front-wheel steer, paint colour and lamps are written each tick; a kind with no prototype is drawn as a labelled box of the size in the hello | `pools.py` |
| Train cars | rigid boxes with class 0 and no label rows | `trains.py` |
| Walkers | Rocketbox rb27 bodies (49 of them) animated from 66-joint clips, a run clip above 2.6 m/s, a capsule stand-in where a body is missing | `walker_pool.py` |
| Environment | four presets (`day`, `golden`, `dusk`, `night`), sky dome, sun and moon, ACES tone mapping, per-camera exposure, night lights | `env.py`, `night.py` |
| Labels | instance plane and per-actor label rows | `labels.py` |

Not drawn or not driven: rain, lit signal lenses (signal bytes are decoded but no lens prim is changed), articulated bus
bend, livery materials, bags, umbrellas, seated poses.

```mermaid
flowchart LR
  A["render.state: ATRK table"] --> B["VehiclePool / TrainPool"]
  A --> W["WalkerPool"]
  B --> F["pose writer: Fabric (default) or USD"]
  W --> F
  F --> X["frustum cull: hide vehicles outside the camera"]
  X --> Z["Kit renders the stage"]
```

The Fabric writer needed 2.03 ms for 150 walkers' joint arrays; plain USD writes needed 15.32 ms
(`--writer usd`; spikes S3 and S4, defined with the milestones under [Measured status](#measured-status)).

### The semantic uid table

Kit's semantic annotator holds at most 65,533 instance entries. The 24-tile stage has 137,774, so the renderer releases
the `roof_structure` labels (90,406 instances) in the session layer when it opens, which leaves 47,368; the file on
disk is not changed. If the table overflows, captures return no pixels
([Fix empty semantic captures](/how-to/fix-empty-semantic-captures)). In `--stream` mode, static scenery carries class
labels only, and the renderer recreates the render product when the table reaches 44,000 entries
([How the whole city loads in Omniverse](/explanation/omniverse-streaming#what-the-renderer-does-with-the-set)).

## The capture loop

```mermaid
flowchart TD
  R["render.capture"] --> Z["clamp each side to 1..8192"]
  Z --> T{"side above 4096?"}
  T -- "yes" --> G["split into tiles of at most 4096, same pose, shifted film window"]
  T -- "no" --> M["check free GPU memory"]
  G --> M
  M --> P["reuse the render product, or create one if the size changed"]
  P --> E["set camera; write exposure for this group"]
  E --> S["Replicator step with rt_subframes"]
  S --> RB["read RGB, depth, semantic, instance (and guides if asked)"]
  RB --> L["build label rows from the instance plane"]
  L --> O["render.result"]
```

| Output | Plane | Source |
|---|---|---|
| `rgb` | `rgba8` | the render product (RTX raster; `render_mode="pathtrace"` uses the RTX path tracer) |
| `depth` | `<f4` metres | `distance_to_image_plane`, clipped at `min(far, 1000 m)` |
| `semantic` | `class_u8` | semantic annotator; the core fills unlabelled ground (see below) |
| `instance` | `instance_rgba8` | `instance_id_segmentation_fast`, attached the first time a capture asks for `instance` or `labels` |
| `labels` | rows | built from the instance plane, `labels.py` |
| `albedo`, `normal` | `rgba8` | denoiser guides, accepted but not announced in the hello; Replicator `DiffuseAlbedo` and `normals` AOVs attached on first request |

The renderer runs one capture at a time and keeps one render product. A second group at another size recreates the
product (warm-up render, then +396 to +522 ms for the second product in one step, spike S1: the synchronous capture
loop), so several full-rate camera groups raise the tick time.

### Capture size and tiling

The hello declares 3840 × 2160; `Capturer._clamp_size` accepts 1 to 8192 per side. A side above 4096 is rendered as
equal tiles of at most 4096 (8192 × 8192 is 2 × 2 tiles of 4096; 5120 × 5120 is 2 × 2 of 2560). Every tile uses the
capture's pose, near, far and focal length with a film window of `tile / full`; depth, semantic, instance, albedo and
normal planes are pasted together, and the instance ids are stitched before labels are built, so a vehicle across a
tile border is one row. An `rgb` request on a tiled capture answers `bad_request` (RGB renders at the server's `--res`).
The timing block gains `tiled`, `tiles`, `tile_size` and `renders`.

Before creating a product the renderer estimates its GPU memory (450 MiB per megapixel, +96 per megapixel for the
instance annotator, +48 per guide, 1 GiB reserve) and refuses a product that does not fit with `internal`
(`gpu_headroom_error`). Measured on the 24 GiB RTX 3090:

| Product | GPU memory in use |
|---|---|
| 1920 × 1080 | 10,271 MiB |
| 3840 × 2160 | 12,410 MiB |
| 4096 × 4096 | 15,976 MiB |
| 6144 × 6144 as one product | ran out of memory and killed Kit, which is why larger sides are tiled |

`check_outputs_parity.py` (97/97, `out/kitgate/P3_outputs_parity.log`) ran 1920 × 1080 up to 6144² and 8192² (4 tiles of
4096² in 15.9 s of capture time, 9.8 GiB in use). A 1280 × 720 frame rendered as four 640 × 360 tiles equals the untiled
frame (depth within 0.5 % on 99.7 % of pixels). The guard sees only the memory in use when it runs; it cannot see another
process allocating at the same moment.

### Guides: `albedo` and `normal`

| Guide | Encoding | Cost at 1280 × 720 (`check_outputs_parity.py`) |
|---|---|---|
| `albedo` | RGB = surface diffuse albedo, alpha 255; Kit delivers it at half resolution and it is nearest-neighbour resampled | 17.3 ms |
| `normal` | RGB = `round(255 × (0.5 + 0.5 n))`, alpha 255, `n` the world normal; converted in row bands | 37.3 ms |

A run that never asks for a guide pays nothing.

### Ground labels: core fill or the export's own

By default the renderer releases the ground labels of road, grass, sidewalk and terrain prims in the session layer and
keeps `Curb`, `PaintWhite` and `PaintYellow`. The core then fills the class-0 ground pixels from the frame's depth and
its surface query, which adds gutter, bus lane, plaza and footpath. With `--renderer-ground-labels` nothing is released,
the hello says `ground_classes: "renderer"` and the core fills nothing. On the first measured view the fill cost
1,504 ms for 530,740 pixels on the first tick. See [Ground classes](/features/ground-classes) and
[How to choose where ground classes come from](/how-to/choose-ground-class-source).

### Labels

The instance plane is `instance_rgba8`. Decoding and what a row holds:

| Item | Rule |
|---|---|
| Plane code to id | code = `r + g*256 + b*65536`; id = `code × 5,029,001 mod 2^24` (the inverse of the encoder's `id × 3,635,641 mod 2^24`) |
| What is labelled | actor pool roots only; static scenery is code 0, wheels resolve to the vehicle root |
| Label id | sequential in first-seen order for the session |
| Row key | `veh:<kind>:api<id>` or `ped:api<id>` for API actors; `veh:<kind>:<id>` or `ped:<id>` for ambient actors |
| Row fields | visible bbox, area, truncation, pose, dimensions, speed, moving flag, kind |
| Amodal (`--amodal-cuboid`) | the N largest rows (`render.capture.amodal`) also get a bbox, area and occlusion projected from the actor's kind cuboid; occlusion = `1 − visible/amodal_area`. A geometric estimate: no occluder-free pass is rendered |
| Measured IoU, visible box against projected cuboid | 0.61 taxi, 0.54 walker |

Details: [Instance segmentation and object labels](/features/instance-segmentation-and-labels).

## Options

Every option is a `kit_host.py` argument (`--help` prints them); `run_omniverse.py` passes `--stream`, `--scene` and `--no-actors` on. The full tables (connection and scene, quality and anti-aliasing, actors and culling, labels, environment, `--stream`) are in [Command lines and environment](/reference/cli-and-env). The measured lamp-change lag and noise per `--aa` mode are in [Omniverse status and open risks](/explanation/omniverse-status-and-risks).

The options that change what a capture contains: `--quality` (tier, below), `--renderer-ground-labels` (who labels ground, above), `--amodal-cuboid` (labels, above), `--no-actors` and `--no-walkers` (what is drawn), `--stream` (whole city, below), `--no-env` (no presets, night layer or exposure).

## Quality tiers

`--quality` writes RTX settings through `apply_quality()` in `kit_host.py`, reads them back and logs one `tier : …` line.
`high` is Kit 106.5's own state and writes nothing: Kit has ambient occlusion, indirect diffuse and reflections on and
`maxMipCount` 15, and writing the table's sample counts for `high` lowered the night frame's raw median by 0.15 EV.

| Tier | Ambient occlusion | Indirect diffuse | Reflections | Texture ceiling (`maxMipCount`) | Streaming budget | `rt_subframes` |
|---|---|---|---|---|---|---|
| `low` | off | off | off | 11 (1024 px) | 0.35 | 1 |
| `medium` | on, 2–6 samples | off | off | 12 (2048 px) | 0.50 | 2 |
| `high` | Kit's own (on) | Kit's own (on) | Kit's own (on) | Kit's own, 15 | Kit's own | 2 |
| `cinematic` | on, 6–18 samples | on, 3 bounces, 2 samples | on, 2 bounces, 2 spp | 16 (32768 px) | 0.80 | 4 |

Kit 106.5 has no global resolution scale for a headless render product, so a tier limits texture resolution and the
texture streaming budget. The effect of the tiers on image and tick time is not measured; the settings were checked by
readback and `check_ops_host.py` (43/43, host), and the Kit sessions ran at `high`.

## Load status

`render.loaded` echoes the `seq` of the load set it answers (the core ignores an answer to an older set) and carries
`pending` and a `resident` object. `world.wait_until_loaded()` returns when every attached renderer has the current set
in and reports `pending: 0`.

| Field | Block scene (default) | `--stream` |
|---|---|---|
| `pending` | `resident.compiling` | `resident.compiling` plus tiles and far cells still to load or hide, plus one for 2 s after each tile toggle (the new payloads' files have not started loading yet) |
| `resident.tiles` | `"static scene.usda"` | near tiles in |
| `resident.far` | absent | far tiles in |
| `resident.levels` | the 24 tile prims under `/World/Tiles` | near plus far payloads in |
| `resident.levels_pending`, `resident.cells_pending` | always 0 | tiles still to load or hide; cells whose tile is wanted but not in |
| `resident.compiling` | files still loading, plus texture and geometry streaming for 2 s after a capture (below) | same |
| `resident.night`, `.buildings`, `.uids` | absent | tiles in `_night` variant, buildings and uid cost of resident tiles |

`compiling` counts files still loading (`get_stage_loading_status()`: textures, MDL modules, sublayers) and, for 2 s after
the renderer has received a capture and only while no file load is in flight, texture and geometry streaming
(`get_stage_streaming_status()`). A renderer that has not captured yet reports streaming busy forever, so it is not
counted before the first capture. PSO and shader compilation is not counted; Kit 106.5 has no counter for it. Measured
on a cold start in one Kit session, `wait_until_loaded()` returned in 0.37 s with `pending 0`.

## Whole-city mode

```mermaid
flowchart LR
  C["core: render.load with cameras' x, z"] --> S["stream.py: tiles to hold around each camera"]
  S --> T["host toggles payloads: at most 2 in, 4 out per app.update()"]
  T --> G["capture waits until the 3 x 3 tiles round its camera are in (60 s)"]
  G --> R["render and answer"]
```

`--stream` (also a `run_omniverse.py` flag) opens `out/usd_full/scene_full.usda` (3,532 near tiles, 261 far tiles, 149
district stages) with no tile loaded. The hello carries `load_cameras: true`, so each `render.load` includes every
camera's x and z. A fresh teleport took 17 to 45 s for `world.wait_until_loaded()` plus 38 to 62 s more for the first capture (14 teleports, actors drawn, `--park` on, the default); before `--park` it took 124 to 214 s. Give `world.wait_until_loaded()` a timeout of minutes. The explanation, measurements and limits are in
[How the whole city loads in Omniverse](/explanation/omniverse-streaming).

## The GUI viewing path

`tools/usd/omniverse/docker/run.sh` (container) or `launch.sh` (host) opens the same stage in a Kit window with
`load_scene.py`'s look: sun, a sky dome with a Poly Haven EXR, ACES, ambient occlusion, cameras `/Cam` (aerial) and `/Cam2`
(street). The timeline plays the recorded 60 s take. It does not attach to the core, so no API frame comes from it. A
command channel runs the Python in `cmd.py` inside the running Kit each time the file changes.

```bash
bash tools/usd/omniverse/docker/run.sh     # container, desktop session
bash tools/usd/omniverse/launch.sh         # host install

# command channel: orange roofs, cyan equipment; run again to toggle off
cp tools/usd/omniverse/highlight_roofs.py /tmp/valdrada-kit/cmd.py
# drone demo: quadcopter, chase camera, tracked aerial camera
cp tools/usd/omniverse/load_drone.py /tmp/valdrada-kit/cmd.py
```

![Rooftop classes highlighted in the GUI session](/img/feat/omniverse-renderer-roof-highlight.jpg)

*`out/gui-drone/2_drone_far_aerial.png`: after `highlight_roofs.py`, which binds emissive overrides to the `rooftop`
(orange) and `rooftop_equipment` (cyan) classes in the session layer only.*

![The drone chase camera](/img/feat/omniverse-renderer-drone-chase.jpg)

*`out/gui-drone/3_chase.png`: the `/CamDrone` chase camera from `load_drone.py`, a quadcopter on a 120 m circle round
W 120th St & Amsterdam Ave (the model is scaled 12× for viewing).*

The recorded take's pedestrians are peds24 bodies; a live capture draws only the Rocketbox pool. Do not build a dataset
from a GUI frame. [How to open the city in the Omniverse GUI](/how-to/open-in-omniverse-gui) has the steps.

## Connecting from a script

```python
import spatialtwin
from spatialtwin import Location, Rotation, Transform

client = spatialtwin.Client("127.0.0.1", 2000)
client.set_timeout(120)
world = client.get_world()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
print(client.get_server_info()["renderer"])      # the attached renderer and its outputs

m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)
lib = world.get_blueprint_library()
cam = world.spawn_actor(lib.find("sensor.camera.semantic_segmentation"),
                        Transform(Location(here.x, here.y, 8), Rotation(pitch=-10, yaw=90)))
cam.listen(lambda image: print(image.frame, image.width, image.height))
world.tick()
cam.destroy()
```

The hello a renderer sends:

```json
{"method": "render.hello",
 "params": {"protocol": "valdrada.render/0", "renderer": "omniverse", "version": "valdrada_omni 0.1.0",
            "outputs": ["rgb", "semantic", "instance", "depth", "labels"], "max_size": [3840, 2160],
            "tier": "high", "amodal": false, "gpu": "NVIDIA GeForce RTX 3090"}}
```

## Measured status

Kit 106.5 / Isaac Sim 4.5, RTX 3090, 1280 × 720. Milestones: M0 the link, stage load and three planes; M1 vehicles and walkers drawn from core poses; M2 instance plane and label rows; M3 environment (presets, exposure, night); M4 the whole city (`--stream`). S1, S3 and S4 are spikes: the synchronous capture loop, per-tick pose throughput, live walker skinning.

| Milestone | Result | Numbers |
|---|---|---|
| M0 link, load, three planes | 9/9 checks, 2026-12-03 | tick p50 176 ms / p95 221 ms; class shares road 49.8 %, building 32.5 %, vegetation 8.2 %, sidewalk 7.2 % |
| M0 with core ground fill | 8/9, 2026-12-04 | tick p50 1,276 ms / p95 2,806 ms; fill 1,504 ms for 530,740 px; first tick 28,180 ms |
| M1 vehicles | 9 of 11 checks, 2026-12-04 | tick p50 216 ms / p95 334 ms; pool write 7.65 ms p50 / 19.62 ms p95; wheels 85.63 rad over 217 steps |
| M1 walkers | 12/12, 220 ticks | tick p50 184.2 ms / p95 185.8 ms; 150+ walkers; RSS flat at 16,414.72 MiB |
| M2 instance and labels | 30/31 | readout 0.8 ms p50 (was 364.7 ms); instance step +69.0 ms p95; 99.94 % of nonzero instance pixels in a label row. The +30 ms cost bar fails on every run: +102.7 ms p95 |
| M3 environment | 33 passed / 0 failed / 3 skipped, 2026-12-07 | preset medians 39.3 > 35.0 > 24.2 > 15.6; meter p50 1.5 / p95 2.1 ms; preset switch p50 133 / max 149 ms; night tick p50 1,006 ms |
| M3 on the final code | 47 passed / 0 failed / 3 skipped (51 checks), dev session, 2026-12-11 | `dome_k` golden 0.7 → 0.25, dusk 0.55 → 0.18; preset switch p50 139 / max 186 ms |
| Outputs parity | 97/97, cold start | `bad_request` and `unsupported_output` paths, `depth_max`, guides, path tracing, 8192² in 4 tiles |
| Pose changes | 14/14, cold start | tick p50 0.91 s for three groups at three poses |
| Live walker skinning (S4) | pass | Fabric joint arrays 2.03 ms p50 / 2.32 ms p95 for 150 walkers; 600 ticks, no leak |
| M4 whole city (`--stream`, 2026-12-13) | built; five of thirteen named probes fail their bars | 14 consecutive teleports all drawn; RAM 13.9–15.2 GiB, GPU 10.2 → 15.5 GiB; depth error 0.4–1.4 mm at 31 km; classes 98.9–100 % against the block at Harlem; pedestrians through 240 slots |

Details and the open risks: [Omniverse status and open risks](/explanation/omniverse-status-and-risks). The 2026-12-11
results ran in a dev session on a shared GPU: they show the code path works, not cold-start timing.

## If it does not work

The renderer logs with the prefix `[m0]`. Read these lines in order:

| Line | Meaning |
|---|---|
| `[m0] starting SimulationApp` … `SimulationApp ready in … s` | Kit is up; a cold start can spend minutes compiling shaders |
| `[m0] stage : open after … s` | the stage loaded; a missing file exits here |
| `[m0] semantic : releasing roof_structure labels …` | the uid budget was fitted (137,774 → 47,368 instances) |
| `[m0] ground : released …` or `--renderer-ground-labels: …` | which ground mode is active |
| `[m0] renderer : ready, attaching to …` | the hello is about to be sent |
| `[m0] m1capture … total_ms= … step= … read= … convert= …` | one capture's timing |
| `[m0] capture    : FIRST …` | a warm-up capture (the space before the colon is padded in the real log; grep `capture *:`) |
| `[m0] env applied: preset=… night=… switch_ms=…` | a real environment change and its cost; identical states log nothing |
| `[m0] night : N=… windows scale on …`, `lights lamps=… beams=…` | the night layer's factor and selected lights |
| `[m0] capture    : … failed (…); re-stepping (n/3)` | a failed capture and its retry |

The core prints `renderer #N: omniverse valdrada_omni 0.1.0 (rgb, semantic, instance, depth, labels; tier high)` when the
renderer attaches. Without that line `listen()` on a camera fails with `needs_renderer`.

| Symptom | Cause | Action |
|---|---|---|
| Every capture empty | semantic uid table over 65,533 | check the `semantic` line; keep the `roof_structure` release |
| First frame takes minutes, CPU busy, GPU idle | shader compilation | wait; run one Kit process at a time |
| Depth is one capture behind RGB and semantic | `distance_to_image_plane` returned the previous capture in the spike S4 rig only | use the semantic plane for frame-exact tests; see [Depth](/features/depth) |
| A second camera group is much slower | one render product; a size change recreates it | keep groups at one size |
| `unsupported_output` / `needs_renderer` | the capture asked for an output beyond the five and the two guides | check the core's renderer line and the request's `outputs` |
| GUI shows the recording, the API sees nothing | the GUI does not attach to the core | use [How to run the Omniverse renderer](/how-to/run-omniverse-renderer) |

Health checks (`tools/usd/omniverse/valdrada_omni/`): `check_m0.py`, `check_m1.py`, `check_m1_walkers.py`, `check_m2.py`,
`check_m3.py`, `check_outputs_parity.py`, `check_pose_change.py`, `check_actors_parity.py`, `check_env_host.py`,
`check_ground_classes.py`, `check_step0.py`, `check_pools_host.py`. The Kit checks start the core and the container; the
host checks need neither. [How to run the Omniverse checks](/how-to/run-omniverse-checks) has the commands.

## Limits

| Area | Works | Does not |
|---|---|---|
| Coverage | the 24-tile block plus far skyline; with `--stream` all 3,532 near and 261 far tiles | in stream mode: more than 240 walkers, instance ids for static scenery, fast teleports; in both modes: cells, chunks, landmarks |
| Environment | four presets, sun and moon, ACES, auto and manual exposure, night windows, lamps and beams; a replay's film grade, fog, aerial perspective, atmosphere | rain, six replay-look keys, dynamic clouds and cloud shadows, AgX |
| Actors | pooled vehicles with wheels, steer, paint, lamps; Rocketbox walkers; train cars as boxes | train models, articulated bend, livery and metal/grime/roughness, bags, umbrellas, seated poses |
| Signals | state bytes decoded | lit lenses |
| Sensors | rgb, depth, semantic, instance, labels, path-traced RGB, `albedo`, `normal` | more than one full-rate group; any output the hello does not announce |
| Labels | visible boxes, area, truncation, pose; projected-cuboid amodal | scene-hidden amodal; rows for static scenery |
| Size | up to 8192 per side; non-RGB sides above 4096 tiled | RGB above the server's `--res`; a capture on a GPU other jobs fill |
| Platform | Kit 106.5 / Isaac Sim 4.5, one GPU, one process | Isaac Sim 5.x, multi-GPU routing, WebRTC viewing, a packaged release |

## Related

- [Renderer backends](/features/renderer-backends): the routes and how to pick one.
- [Weather and time of day](/features/weather-and-time-of-day): presets, exposure and the replay look.
- [Ground classes](/features/ground-classes): the core fill against the export's labels.
- [Instance segmentation and object labels](/features/instance-segmentation-and-labels): plane and row formats.
- [Cameras and sensors](/features/cameras-and-sensors): outputs and group formation.
- [How to run the Omniverse renderer](/how-to/run-omniverse-renderer), [open the city in the GUI](/how-to/open-in-omniverse-gui), [run the checks](/how-to/run-omniverse-checks).
- [Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes) and [Fix empty semantic captures](/how-to/fix-empty-semantic-captures).
- [Omniverse client modules](/reference/omniverse-client), [Omniverse status and open risks](/explanation/omniverse-status-and-risks), [Why the Omniverse backend is built this way](/explanation/omniverse-design), [How the whole city loads in Omniverse](/explanation/omniverse-streaming).
