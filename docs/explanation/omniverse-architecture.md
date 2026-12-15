---
title: Architecture with Isaac Sim, Kit and Replicator
kind: explanation
---

# Architecture with Isaac Sim, Kit and Replicator

The Omniverse renderer is the Python package `renderer/valdrada_omni/`, run by `kit_host.py` inside one headless Kit process (Isaac Sim 4.5) in a Docker container. It connects to the core's TCP port, writes every actor pose the core sends into an open OpenUSD stage through Fabric, and answers each `render.capture` by stepping Replicator once and reading annotators.

```mermaid
flowchart LR
  C["core: node core/serve.mjs<br/>host process, 127.0.0.1:2000"]
  subgraph Docker["container valdrada-omniverse:4.5.0 (network_mode host)"]
    L["link reader thread<br/>link.py"]
    M["Kit main thread<br/>kit_host.py pump loop"]
    P["pools + Fabric writers<br/>pools.py, writers.py"]
    Q["Capturer<br/>capture.py, Replicator"]
    R["RTX renderer<br/>OmniHydra"]
  end
  U["out/usd/scene.usda<br/>(read-only mount)"]
  C -- "render.state, render.capture" --> L
  L -- "queue" --> M
  M --> P
  M --> Q
  P -- "poses" --> R
  Q -- "step, annotators" --> R
  U -- "opened at start" --> R
  M -- "render.loaded, render.result" --> C
```

The wire crosses one boundary: the TCP socket between the core on the host and the client inside Kit. Everything else is a library call inside the Kit process. [Rendering clients and the alternatives](/explanation/rendering-clients) and [Why the Omniverse backend is built this way](/explanation/omniverse-design) give the reasons; [Omniverse status and open risks](/explanation/omniverse-status-and-risks) gives what has passed.

## What is installed

| Item | Value | Source |
|---|---|---|
| Image | `valdrada-omniverse:4.5.0`, from `nvidia/cuda:12.4.1-runtime-ubuntu22.04` | `renderer/docker/Dockerfile` |
| Python | 3.10 virtual environment at `/opt/isaac` | Dockerfile |
| Isaac Sim | `isaacsim[all,extscache]==4.5.0.0` from `pypi.nvidia.com` | Dockerfile |
| Kit / USD | Kit 106.5, NVIDIA USD 22.11 (`nv-usd`) | measured container logs |
| Replicator, synthetic data, USDRT | `omni.replicator.core` 1.11.35, `omni.syntheticdata` 0.6.10, `usdrt` 7.5.1 | measured container logs |
| Mounts | repository at `/workspace/valdrada` (read-only), volume `omni-cache` at `/opt/ov` (shader, texture and Kit caches) | `docker-compose.yml` |
| Network | `network_mode: host`, `ipc: host`, `shm_size: 8gb` | `docker-compose.yml` |
| GPU driver | injected by the NVIDIA Container Toolkit; measured on an RTX 3090 24 GB, driver 555.42.06 | measured |

The core is not in the container. It listens on `127.0.0.1`, so the container shares the host network to reach it. A cold `omni-cache` makes the first frame take minutes (shader and MDL compilation); a warm cache gives a first frame in seconds.

```mermaid
flowchart TD
  C["Node core on the host<br/>core/serve.mjs"]
  subgraph IMG["container valdrada-omniverse:4.5.0"]
    V["valdrada_omni client<br/>kit_host.py"]
    SIM["Isaac Sim 4.5.0.0<br/>SimulationApp, Kit 106.5"]
    REP["Replicator 1.11.35<br/>omni.syntheticdata 0.6.10"]
    FAB["Fabric and USDRT 7.5.1<br/>per-tick pose writes"]
    USD["USD 22.11<br/>stage, SemanticsAPI labels"]
    RTX["RTX Real-Time<br/>OmniHydra on Vulkan"]
  end
  G["NVIDIA driver and GPU<br/>RTX 3090 24 GB, driver 555.42.06"]
  C -- "TCP 127.0.0.1:2000" --> V
  V -- "runs inside" --> SIM
  V --> REP
  V --> FAB
  FAB --> USD
  REP --> RTX
  USD --> RTX
  RTX --> G
```

### What each component does

| Component | Does | Used for |
|---|---|---|
| Node core | steps the simulation, keeps the actor table and ids, groups cameras, picks the renderer, converts label rows, fills ground classes from depth | everything except pixels |
| `valdrada_omni` | speaks the render protocol, decodes the actor block, keeps the pools, writes poses, poses the camera, drives Replicator, converts planes, builds the labels block, orders the Fabric attach | the renderer client |
| Isaac Sim 4.5 | `SimulationApp` bootstrap, the `isaacsim.exp.base.python.kit` app profile, one stage-load helper | starting Kit as a Python app; no PhysX, vehicle dynamics, robot sensors or traffic is used |
| Kit 106.5 | the process, main loop, USD stage, settings, OmniHydra and the RTX plugin | drawing |
| Replicator 1.11.35 | `create.render_product`, `AnnotatorRegistry`, `attach`, `orchestrator.step` | one render product per capture size; no writers, randomizers or triggers |
| `omni.syntheticdata` 0.6.10 | OmniGraph nodes that read RTX render variables into the annotator outputs; the semantic-instance UID table | pixels and ids |
| USD 22.11 | the exported scene, `SemanticsAPI` labels, `valdrada:key` | identity; the export is read-only, every live edit goes to the session layer |
| Fabric / USDRT 7.5.1 | per-tick attribute writes: `_localMatrix`, `_worldPosition`, `_worldOrientation`, `usdrt.UsdSkel.Animation` | poses |
| RTX Real-Time | hybrid ray-traced renderer on Vulkan, one GPU; the client sets ACES tone mapping, ambient occlusion, DLSS off and the `--aa` mode (FXAA by default) | the image |

Two USD facts have caused bugs. Kit's USD is 22.11, which has no `UsdGeom.Xformable.GetTranslateOp` or `GetOrientOp`; `rigid.py`, `writers.py` and `walker_writers.py` read `GetOrderedXformOps()` instead. The 24-tile export is written as text `.usda`; the whole-city export is `.usdc` crate version 0.8.0, which Kit 106.5 reads (`export/city_full_to_usd.py`).

There are two things called a Fabric scene delegate. Kit 106.5 has a legacy one, off by default (`/app/useFabricSceneDelegate`). This client uses OmniHydra's fast scene delegate, enabled with `--/omnihydra/useFastSceneDelegate=true` whenever actors are drawn; without it the USD delegate renders from USD and ignores every Fabric write.

## Threads and the main loop

```mermaid
flowchart TD
  S["TCP socket to the core"]
  R["reader thread valdrada-link<br/>reads frames, parses JSON + blobs"]
  Q["queue.Queue of messages"]
  M["Kit main thread<br/>client.pump(timeout=0.05)"]
  H["handlers: on_state, on_load, on_capture"]
  U["simulation_app.update()<br/>idle frame"]
  S --> R --> Q --> M --> H
  M -- "no message and 0.2 s since last update" --> U
  H -- "render.result under a send lock" --> S
```

1. The reader thread starts after the stage is open and the warm-up render has returned. It connects to the core (retrying every second), reads frames `[u32 BE length N][u8 kind][N-1 bytes]` (kind 1 JSON, kind 2 blob; a JSON message with `blobs: n` is followed by n blobs), and puts whole messages on a queue. It never touches USD, Fabric or Replicator.
2. The Kit main thread loops on `client.pump(timeout=0.05)`: it takes messages from the queue and calls the handlers. Every USD edit, Fabric write, Replicator step and annotator read happens on this thread. USD stages are not safe for concurrent writes.
3. When no message was dispatched and the last update is older than `IDLE_UPDATE_S = 0.2` s, the loop calls `simulation_app.update()`. An active render product renders on every update, so idle frames are limited to keep GPU time for the next capture. During a synchronous tick no idle frame is rendered.
4. Sends are serialised by a lock, so a result can leave from any thread without interleaving frames. The pending-capture map lets shutdown answer every waiting capture with `renderer_exiting`.
5. On SIGINT or SIGTERM the client stops, answers outstanding captures, closes the app and starts a 15 s timer that calls `os._exit(0)` if Kit's native teardown hangs.

Run one Kit process per GPU: concurrent Kit runs distorted the measurements, and `kit_session.py` takes a shared lock (`/tmp/valdrada-kit.lock`) for that reason.

## One tick

```mermaid
sequenceDiagram
  participant C as core
  participant L as link reader
  participant K as Kit main thread
  participant X as Replicator and RTX
  C->>L: render.state frame F, ATRK blob
  L->>K: queued
  K->>K: on_state: ActorTable diff, pools write poses
  C->>L: render.capture frame F+1, camera, outputs
  L->>K: queued
  K->>X: settle render if an attach is pending
  K->>X: pose CaptureCam, orchestrator.step
  X-->>K: annotator buffers
  K->>K: convert planes, build labels block
  K-->>C: render.result, planes in outputs order
  C->>C: fill ground classes from depth
```

The state is sent before the core's frame counter increments, so the state labelled F carries the poses of the step that produces frame F+1 and precedes `render.capture` F+1 in the same tick. The renderer applies the latest state it has and stamps the result with the capture's frame. `check_step0.py` read the rendered pose back and found it equal to the state record to 0.001 m.

![One synchronous tick: core step, state and ATRK blob, reader queue, pool writes, capture request, one Replicator step, annotator reads, conversion and render.result, with measured milliseconds](/diagrams/omni-tick.svg)

Measured on an RTX 3090, 1280 × 720, `rt_subframes=1`, AA off ([Measurements](/reference/measurements)):

| Run | Scene | Tick p50 / p95 | Capture p50 | Source |
|---|---|---|---|---|
| M1 vehicles | 634 live + 467 parked vehicles, one sensor group, 200 ticks | 216 / 334 ms | 100.5 ms | `docs/reports/README_M1.md` |
| M1 walkers | 150 ambient walkers + one API walker, vehicle pool on | 184.2 / 185.8 ms | | `docs/reports/README_M1_walkers.md` |
| M2 instance and labels | same scene, `instance` and `labels` also served | | capture total p50 116.9 → 231.8 ms (+114.9 ms); p95 +124.9 ms; +102.7 ms p95 in the final run. An earlier 92.2 → 208.3 ms was the 0.5th percentile, corrected 2026-12-08 | `docs/reports/README_M2.md` |

The 334 ms p95 was accepted by the owner on 2026-12-04; the 250 ms bar belonged to M0. What the extra cost in M2 is:

| Item | Cost | Source |
|---|---|---|
| Instance AOV pass | about +78 ms in the step | `docs/reports/README_M2.md` |
| Plane decode and labels block | about +33 ms | `docs/reports/README_M2.md` |
| Instance readout with the UID → path table cached | 0.8 ms | `docs/reports/README_M2.md` |
| Legacy `get_data()` readout (rebuilt a 205,427-entry `idToLabels` dict per capture) | 370.8 ms p50 | `docs/reports/README_M2.md` |

Settings that came out of spike S1 (`out/spikes`, summarised in [Measurements](/reference/measurements)): `rt_subframes=1` with AA off is the cheapest capture without ghosting; the ghosting table is in [Anti-aliasing and subframes](/explanation/omniverse-design#anti-aliasing-and-subframes). DLSS is off because modes 1 and 2 cost +28 and +60 ms and perturbed depth. The default `--quality high` tier uses `rt_subframes=2`.

The core's ground fill is charged separately. In the default split the renderer releases its ground labels, the core asks for a depth plane with every semantic capture, and then fills class-0 pixels from the simulation's surface. The fill cost 1,504 ms for 530,740 pixels on the first M0 tick, and `core/api/bench_ground_classes.mjs` measured 72.5 ms at a 3 m top-down view, 6,043 ms at 25 m and 8,305 ms at 80 m, because the cost follows distinct 5 cm cells. A high or far semantic camera cannot meet a synchronous budget with the fill on; `--renderer-ground-labels` keeps the export's classes and skips it ([Choose a ground class source](/how-to/choose-ground-class-source)).

![Showcase view 3: the intersection of W 120th St and Amsterdam Ave from 25 m, rendered by the Omniverse client](/img/omni/showcase-view3-rgb.jpg)

*`showcase.py` through the Python API, 2026-12-05, view 3 (25 m oblique), frame 30, 1280 × 720, 60 ambient vehicles and 120 walkers.*

![The same showcase view's semantic plane: road, sidewalk, building, vegetation, vehicles and pedestrians as class colours](/img/omni/showcase-view3-semantic.png)

*The same capture's `semantic` plane in the 37-class table: 21 classes present, 0.0001 % unlabelled pixels. Road markings keep their own classes because curb and paint labels stay on the stage while the ground is released to the core.*

## From the actor block to Fabric

```mermaid
flowchart LR
  B["render.state blob<br/>ATRK v1 frame block"]
  D["parse: numpy.frombuffer<br/>structured dtypes"]
  T["ActorTable<br/>adds, removes, moved ids"]
  V["VehiclePool<br/>buckets (kind, paint)"]
  W["WalkerPool<br/>one SkelRoot per slot"]
  F["FabricWriter<br/>FabricSkelWriter"]
  X["RTX"]
  B --> D --> T
  T --> V --> F
  T --> W --> F
  F --> X
```

The ATRK v1 block is a header plus fixed little-endian rows: 52 bytes per vehicle, 44 per walker, 72 per train car, one byte per signalised junction (`core/tracks/format.mjs frameBlock`, `valdrada_omni/actors.py`). Because the rows are fixed, a 634-vehicle block is decoded as an array view, not a Python loop. `ActorTable` applies `actors.add` and `actors.remove`, maps the session's kind index to a prototype name, and returns an `ActorDiff` of adds, removes and moved ids.

![The USD and Fabric write path: ATRK rows, ActorTable, vehicle buckets and FabricWriter, walker skeleton and FabricSkelWriter, build-then-attach, and the rejected paths](/diagrams/omni-usd-fabric-write.svg)

### Vehicles

| Step | Rule | Source |
|---|---|---|
| Slots | a free list per `(kind, rounded linear paint)` bucket; 4 hidden prims are created per bucket and the bucket grows in batches; a slot is reused only inside its bucket, so a prim never changes colour after its first draw | `pools.py` (`batch=4`) |
| Identity | the slot root carries its semantic class and `valdrada:key` before its first composition; the key names the current actor even when the prim path still carries the first actor's id | `pools.py` |
| Body | one Fabric `_localMatrix` Set per vehicle, composed from the record's position and quaternion. The local matrix is used because the Body, Glass and Detail meshes are children and follow it, while `_worldPosition` on a root does not propagate | `writers.py` |
| Wheels | two Sets each, `_worldPosition` and `_worldOrientation`, composed in numpy from the body pose, the prototype's wheel pivot and the wheel's `Ry(steer) · Rx(spin)`. OmniHydra ignored both `_localMatrix` and `xformOp:rotateX` on a wheel child in the S3 probe | `writers.py` (S3) |
| Write gate | a pose is skipped if it moved less than 1 mm and turned less than 0.01°; a hidden vehicle is not written | `pools.py` (`POSE_EPS_M`, `POSE_EPS_RAD`) |
| Cull | a vehicle is hidden only when its bounding sphere, expanded by its radius, is entirely outside the capture camera's frustum; the cull sets `visibility`, never deactivation | `pools.py` |
| Measured | pool of 816 to 832 slots, `stale=0`, `repaints=0`; 24 of 33 drawn vehicles changed per tick; writer 3.55 ms p50 | `docs/reports/README_M1.md` |

A four-wheel car that moved costs nine Sets: one body, two per wheel.

### Walkers

Each walker is a `SkelRoot` posed from a clip:

| Part | Rule |
|---|---|
| Body | the root references one of the 49 Rocketbox `rb27` layers (`out/usd/walkers/`), with a 66-joint skeleton. The CARLA `peds24` variants are mapped onto these bodies and never drawn, because the MetaHuman-derived terms of that set forbid dataset use |
| Per tick | the pool samples a walk or idle clip on a per-slot clip clock. `FabricSkelWriter` writes one root `_localMatrix` (with the record's scale folded in) plus `usdrt.UsdSkel.Animation` rotations (66 `quatf`) and translations (66 `vec3f`) |
| The core's `phase` | seeds the clip clock only. The core's gait cycle is 1.43 m and the clips have their own stride; the measured stride was 1.162 m against the clip's 1.162 m over six cycles (0.0 % off) |
| Cost (spike S4) | 2.03 / 2.32 ms p50 / p95 for 150 walkers through Fabric, against 15.32 / 16.61 ms for plain USD |

![S4 walker rig: 150 Rocketbox walkers at one clip phase, rendered by Kit](/img/omni/s4-walkers-rgb.jpg)

*Spike S4, 2026-12-04: 150 walkers, 1280 × 720, AA off, `rt_subframes=2`; `out/spikes/s4/phase_usdrt_0_0.38_0.62_rgb.png`. A bare stage, so the image tests the pose, not the city.*

### Why Fabric Sets

Spike S3 measured the write of 2,650 prims (500 vehicles × 5 plus 150 walkers), p50 / p95 ([Measurements](/reference/measurements)):

| Path | p50 / p95 | Result |
|---|---|---|
| Plain USD, one `Sdf.ChangeBlock` | 128.2 / 138.0 ms | 13 times the 10 ms bar |
| Fabric `_localMatrix` | 13.57 / 14.43 ms | stable, keeps hierarchy |
| Fabric `_worldPosition` + `_worldOrientation` | 14.13 / 15.99 ms | stable |
| `XFormPrim.set_world_poses(usd=False)` (warp) | 1.51 / 1.79 ms | unusable: a bare `app.update()` after a warp write hangs at tick 2 to 3, 1,000 ticks SIGSEGV in `rep.orchestrator.step` |
| PointInstancer array writes | cheap | invisible under the fast scene delegate; instanceable references cannot take per-actor overrides |

### Attach order

`Usd.Stage.Attach(stage_id)` snapshots the prim tree, so prims created after an attach are not in Fabric, and a new reference needs one rendered frame before attaching is safe. The order is:

1. The pools create or reactivate prims inside the USD edit context.
2. A writer reports `attach_pending()`.
3. `on_capture` renders one throw-away `settle` frame.
4. It calls `sync()` outside the edit context.
5. It replays the newest pose of every active prim. Without the replay, a re-attach resets an unchanged parked car's matrix to the origin.

A normal capture logs `settle=0.0`; a spawn's settle is about 0.6 s. The first capture of a session measured 5.5 s while the product's programs compiled.

## The capture

```mermaid
flowchart LR
  C["render.capture<br/>camera, size, outputs"]
  CAM["UsdGeom.Camera<br/>/Valdrada/Sensors/CaptureCam"]
  RP["cached render product<br/>one per size"]
  ST["orchestrator.step<br/>rt_subframes"]
  A["annotators<br/>rgb, distance_to_image_plane,<br/>semantic_segmentation,<br/>instance_id_segmentation_fast"]
  CV["conversions<br/>rgba8, depth_f32, class_u8, instance_rgba8"]
  LB["labels block<br/>from instance plane + ActorTable"]
  OUT["render.result"]
  C --> CAM --> RP --> ST --> A --> CV --> OUT
  A --> LB --> OUT
```

1. `camera.pos` and `camera.quat` are already in the stage's frame (metres, x east, y up, z south). A USD camera looks down local −Z with +Y up, like the protocol's camera, so they are applied as they arrive. `fov_y_deg` and `aspect` become a focal length over a fixed 20.955 mm horizontal aperture; `near` and `far` become the clipping range. Spike S1 checked the projection against the labels' `K`: 0.336 px RMS, 0.605 px maximum.
2. The render product is cached at the capture's size and recreated only when the size changes. A side above 4096 is rendered as tiles of at most 4096 and stitched; each side is clamped to 8192.
3. One `orchestrator.step` produces every plane of the capture. The `instance_id_segmentation_fast` annotator is attached on first use, so an RGB-only run never pays for it.
4. The product is never paused: `hydra_texture.set_updates_enabled(False)` starves the annotators permanently in Kit 106.5. Two products in one step cost +396 to +522 ms (S1), so groups are served one after another.

| Plane | Annotator | Conversion |
|---|---|---|
| `rgb` | `rgb` (uint8 RGBA) | `rgba8`: copy with alpha 255 |
| `depth` | `distance_to_image_plane` (float32 metres along the view axis) | `depth_f32`: finite values below `far` kept, `depth_max = far` otherwise |
| `semantic` | `semantic_segmentation` | `class_u8`: Replicator's per-frame id → label name → 37-class table id; background → sky (1), background over geometry → 0 |
| `instance` | `instance_id_segmentation_fast`, read from the node's raw uint32 buffer | `instance_rgba8`: UID → prim path → nearest actor root → the session's label id, written as `code = id × 3,635,641 mod 2^24` (the inverse multiplier is 5,029,001); a wheel resolves to its vehicle; static scenery resolves to no actor and becomes 0 |
| `labels` | arithmetic over the instance plane and `table.latest` | rows sorted largest first, filtered by `min_pixels`; each row has the class, key (`veh:<kind>:api<id>`, `ped:api<id>`), visible extent and pose |

The capturer starts from `renderer/semantic_classes.json` and replaces its class table with the hello's `classes`. The UID → path table is cached until the labelled prim set changes. [Instance codes](/reference/instance-codes), [Semantic classes](/reference/semantic-classes) and [Omniverse client modules](/reference/omniverse-client#annotators-and-the-labels-block) have the encodings and row fields. With `--amodal-cuboid`, the amodal box is the projection of the actor's kind or body cuboid from its pool pose, united with the visible pixels: a geometric extent that does not know which pixels another object hides.

![The tutorial's first frame: an 18 m oblique view of W 120th St and Amsterdam Ave, rendered by the Omniverse client through the Python API](/img/omni/tutorial-first-frame-rgb.jpg)

*`out/tutorial-frame/rgb.png` from `tutorial_frame.py` (camera 18 m above the junction, pitch −20°); its semantic plane is written beside it as `semantic.png`.*

### The semantic-instance limit

`omni.syntheticdata` numbers every semantic instance with a uint16 UID and stops at 0xFFFD = 65,533. UIDs are allocated before any filter applies, and each labelled PointInstancer counts all its instances. `fit_semantic_budget` in `scene.py` releases class labels in the session layer, biggest class first, until the stage fits within the limit minus 4,096 reserved for actors. The exported layers are not changed.

| For the 24-tile stage | Number |
|---|---|
| UIDs needed | 137,774. The table overflowed, no label map was produced, and every annotator returned empty buffers, RGB and depth included |
| Released first: `roof_structure` | 90,406 UIDs = 90,092 instances in 157 RoofClutter PointInstancers and 157 prototype groups, plus those 314 prims |
| Left | 47,368 UIDs (137,774 minus 90,406) |
| Also released | 1,523 ground prim labels (road 1,452, grass 24, terrain 24, sidewalk 23), so the core can fill gutter, bus lane, plaza and footpath. Curb and the white and yellow paint stay labelled because the simulation's surface query has no curb or marking class |
| Whole-city mode | each district stage stays within 60,000 UIDs (`districts.json`, `uidBudget`) |

`--instance-label-budget` (`full`, `instancers`, `static`) changes this for measurements. The failure story and the whole-city policy are in [OpenUSD scene, primitives and labels](/explanation/openusd-and-labels#the-uid-budget).

## Limits

| Limit | Fact |
|---|---|
| Scene | the default stage is the fixed 24-tile Harlem block plus a far ring; `run_omniverse.py --stream` opens `out/usd_full/scene_full.usda` and loads and unloads 512 m tile payloads around every camera ([How the whole city loads in Omniverse](/explanation/omniverse-streaming)) |
| Environment | four time-of-day presets (`day`, `golden`, `dusk`, `night`) with sun, moon, sky, ACES and per-camera exposure, plus night emission; no rain, and the replay's `fog`, `aerial`, `atmosphere` fields are ignored |
| Amodal boxes | a projected cuboid, so `occlusion` is approximate: it can over-estimate a car's box over the street or under-estimate a shape with holes |
| Depth timing | spike S4 saw `distance_to_image_plane` return the previous capture while RGB and semantic were current; `check_step0.py` through the API later found depth same-frame at `rt_subframes=1` and 2, with a negative control. The difference between the rig and the API path is inferred, not explained |
| Second sensor group | a second full-rate product costs +396 to +522 ms and the groups are served in sequence |
| Cold cache | with an empty PSO/MDL cache the first frame takes minutes |
| Lamps | a lamp change after a prim's first draw has no measured refresh path, so lamp state can stay at its spawn value (open M6 item); articulated buses do not bend |

Related: [Omniverse client modules](/reference/omniverse-client), [Measurements](/reference/measurements), [USD scene layout](/reference/usd-scene-layout), [OpenUSD scene, primitives and labels](/explanation/openusd-and-labels).
