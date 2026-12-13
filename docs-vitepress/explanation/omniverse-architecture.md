---
title: Architecture with Isaac Sim, Kit and Replicator
kind: explanation
---

# Architecture with Isaac Sim, Kit and Replicator

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

This is the architecture of the renderer that actually runs when the Python API is pointed at Omniverse: one Python
program inside a headless Kit process, one container, one GPU, and a socket back to the Node core. It is a different
kind of renderer from the browser client and the Unreal plugin this branch removed: the browser drew the city with
three.js in the same process that simulated it, and Unreal streamed cells and chunks into a game engine. Omniverse,
under `tools/usd/omniverse/valdrada_omni/`, opens a static OpenUSD block, writes the core's actors into that stage
through Fabric, and answers cameras with Replicator annotators.

The page is deliberately concrete. It names the versions in the image, the threads in the process, the messages on the
wire and the measured cost of each stage. The reasons behind the choices — why a standalone Kit app, why one render
product, why a pool instead of a prim per actor — are in
[Why the Omniverse backend is built this way](/explanation/omniverse-design). What has passed and what is still risky
is in [Omniverse status and open risks](/explanation/omniverse-status-and-risks). This page is the map between them:
what the thing is made of.

## The stack we ship

The image is `valdrada-omniverse:4.5.0`, built from `nvidia/cuda:12.4.1-runtime-ubuntu22.04`. Inside it are Ubuntu
22.04.4, a Python 3.10 virtual environment at `/opt/isaac`, and `isaacsim[all,extscache]==4.5.0.0` installed from
`pypi.nvidia.com`. That pip distribution brings Kit 106.5, the RTX real-time renderer, `omni.replicator.core` 1.11.35,
`omni.syntheticdata` 0.6.10, `usdrt` 7.5.1 and NVIDIA's USD 22.11 (`nv-usd`). The repository is mounted read-only at
`/workspace/valdrada`; the shader, texture and Kit caches live in the `omni-cache` volume at `/opt/ov`, because a cold
cache is the difference between a first frame in seconds and a first frame after several minutes of PSO and MDL
compilation.

The host provides the driver: the measured machine is an RTX 3090 24 GB on driver 555.42.06 with Vulkan. The image
supplies the CUDA 12.4.1 runtime; the NVIDIA Container Toolkit injects the driver and its Vulkan/GL libraries into the
container. The Node core is not in the container. It is a host process, `tools/core/serve.mjs`, on the measured host
Node 22.16.0 (the docs require Node 22.12 or newer), listening on `127.0.0.1:2000` by default; the checks use 2012–2090
so they can run beside a normal session. It owns the simulation, the actor table, the camera groups and the Python API.
The only thing that crosses the container boundary is the renderer protocol on a TCP socket.

![The Omniverse software stack: Node core on the host, then the container with Isaac Sim, Kit, Replicator, syntheticdata, USD, Fabric and our client, over the RTX driver and GPU](/diagrams/omni-stack.svg)

*What to notice: the wire crosses exactly one boundary, between the host core and the client inside Kit. Everything
else is a library call in one process. Our client is the top layer; Isaac Sim is a thin layer beneath it that only
bootstraps the app. The drawing happens in Kit's RTX renderer, the sampling in Replicator, and the scene in USD. The
versions in the boxes are the ones the repository pins, not a generic Omniverse release.*

Isaac Sim deserves its own sentence because its name suggests more than it does here. The client imports
`SimulationApp` from `isaacsim`, uses the `isaacsim.exp.base.python.kit` application profile, and calls one Isaac
helper while waiting for stage loads. It does not use PhysX, vehicle dynamics, sensors, the Isaac Sim robotics APIs or
any Isaac Sim simulation. The simulation remains in the core; Isaac Sim is the packaging and process bootstrap that
makes Kit 106.5 available as a Python application. Calling this "the Isaac Sim renderer" is convenient, but the
renderer is Kit's RTX plugin and the sampling API is Replicator.

There are two USDs in the story, and confusing them causes real bugs. Kit 106.5 ships USD 22.11. The host exporters run
against a newer `usd-core`, so every exported layer is plain text `.usda`; a `.usdc` written by the host may be a crate
version Kit cannot read. The client also learned that USD 22.11 has no `UsdGeom.Xformable.GetTranslateOp` or
`GetOrientOp`, which arrived after 22.11; the pool walks `GetOrderedXformOps()` instead. These are not incidental
details. They are the reason the code has a compatibility layer and the reason the host checks alone cannot certify a
Kit run.

## The process, its threads and its queues

Inside the container there is one Kit process. We own two Python threads in it. The first is the link reader, started
only after the stage is open and the warm-up render has returned. It connects to the core, retries every second, reads
the framing `[u32 big-endian length N][u8 kind][N-1 bytes]` (kind 1 JSON, kind 2 blob, with a JSON message's `blobs: n`
followed by n blobs), and puts whole messages on a `queue.Queue`. It never touches USD, Fabric, Replicator or the
stage. The second is the Kit main thread, which runs `pump(timeout=0.05)` in a loop, drains that queue, and calls the
handlers. Every USD edit, every Fabric Set, every Replicator step and every annotator read happens there. USD stages
are not safe for concurrent writes; the reader is the place where a well-meaning optimisation would corrupt the scene.

The container uses `network_mode: host`. This is not a stylistic choice. The core binds `127.0.0.1`, so a bridge
network would not reach it; the renderer service therefore shares the host's network namespace, as well as `ipc: host`
and an 8 GB shared-memory segment for Kit's native buffers. The repository and the `omni-cache` volume are the only
mounts.

![Process and thread map: the host core, the container on the host network, a link reader that only queues, and a Kit main thread that owns every stage call](/diagrams/omni-process-map.svg)

*What to notice: the reader thread has no arrow to the stage, by design. The queue is the only hand-off. The main
thread does the pools and the capture, and the pending-capture map is what lets shutdown answer every waiting core
request with `renderer_exiting` instead of leaving a tick hanging. Sends are serialised by a lock, so a result can leave
from any thread without interleaving frames.*

The message flow has one asymmetry worth knowing. The hub sends `render.state` from the post-step hook, before the
bridge increments the frame counter: the state labelled F carries step F+1's poses and precedes capture F+1 in the same
tick. The counter on the state is therefore one behind its poses. That is why the conformance log shows
`m1add frame=1619` immediately before `capture 1620`, and why the client's capture F+1 draws the state labelled F. A
renderer stamps its captures with the capture's frame, not the state's. The client keeps the latest state and never
waits for a state that "belongs" to a capture, because a step's state is always sent before that step's capture;
`check_step0` read the rendered pose back and found it equal to the state record to 0.001 m.

The main loop is deliberately boring. `pump` blocks on the queue for up to 50 ms when there is nothing to do, so a
capture's step runs as soon as its message arrives. When there is no message, the host calls `simulation_app.update()` at most every 200 ms
(`IDLE_UPDATE_S = 0.2`), because an active render product renders on every update and idle frames would compete with
the next capture's GPU time. During a synchronous tick — state, capture, result — no idle frame is rendered at all. A
60-second stat line reports message counts, states, loads and the first-capture time. On SIGINT or SIGTERM the client
stops, answers outstanding captures, closes the app, and arms a 15-second watchdog that calls `os._exit(0)` if Kit's
native teardown deadlocks.

One operational fact is architectural in practice: run one Kit process per GPU. Concurrent Kit runs distorted the
measurements, and the 24 GB card is shared. The repository's GPU checks use a lock for this reason. The architecture
does not require it, but the numbers do.

## One tick, measured

The tick is easiest to read as a sequence, but the sequence has a subtlety: the core steps, sends the state, and the
capture that follows is for the next frame. The renderer's job is to apply the state it has, draw one frame, and answer
with planes in the order the capture named. It does not step the simulation, choose an actor's pose, or invent a
class.

![One synchronous tick: core step, state and ATRK blob, reader queue, pool writes, capture request, one Replicator step, annotator reads, conversion and render.result, with measured milliseconds](/diagrams/omni-tick.svg)

*What to notice: one Replicator `step` produces all the planes; the read and convert stages are separate and cost
about 13 ms together; the core's ground fill happens after the renderer has answered, on the core side. The 100.5 ms
capture is only half of the 216 ms tick — the rest is the core, state build, transport and decode.*

On the measured M1 vehicle run — 634 live vehicles and 467 parked, one sensor group at 1280 × 720, `rt_subframes=1`,
AA off — the tick was p50 216 ms and p95 334 ms, of which the capture was 100.5 ms. The split by stage (step, cull,
annotator read, conversion, pool apply) is in [Measurements](/reference/measurements#where-an-m1-vehicle-tick-goes);
the shape is what matters here. Before the capture, the pools write the changed poses through Fabric. When a writer has
a pending attach, `on_capture` first runs one throw-away `settle` render and attaches Fabric outside the USD edit
context, so a spawn's first capture contains the new actor. The client returns `render.result` with blobs in the
capture's output order and the labels block in the params.

The vehicle and walker runs are not a contradiction. They are different scenes and cameras: the walker run, with 150 ambient walkers
and the vehicle pool also on, was p50 184.2 / p95 185.8 ms. The M1 vehicle run's 334 ms p95
is the number the owner accepted on 2026-12-04; the 250 ms bar was M0's, and the tail is the core and transport plus
the capture, not a rendering regression. The cheapest ghost-free capture is `rt_subframes=1` with AA off: S1 measured
`k=2` at p50 123.9 / p95 131.1 ms, and the M1 run chose `k=1` at 79.4 ms of step. TAA is the wrong default for moving
actors: its ghost ratio was 0.70 at `k=0` and still 0.25 at `k=4`; AA off fell to 0.022 at `k=2` and 0.006 at `k=4`.
DLSS is off (`execMode=0`) because it cost +28/+60 ms at modes 1/2 and perturbed depth.

The label path changes the arithmetic. M2 serves `instance` and `labels` from the same product, but the instance AOV
pass adds about 78 ms to the step and the plane decode plus labels block adds about 33 ms, measured capture p50
92.2 → 208.3 ms (+125, true p95) with the fast readout. The readout itself is 0.8 ms after the UID→path table is cached; the
legacy `get_data()` rebuilt a 205,427-entry `idToLabels` dict on every capture and cost 370.8 ms p50. The +30 ms target
is not reachable by any readout path; the cost is the AOV pass, not Python.

The core's ground fill is a separate charge. In the default split, the renderer releases its ground labels and the core
adds a depth plane to every semantic capture, then fills class-0 pixels from the simulation's surface. That fill cost
1,504 ms for 530,740 pixels on the first tick of the measured M0 run; `bench_ground_classes.mjs` measured 72.5 ms at a
3 m top-down view, 6,043 ms at 25 m and 8,305 ms at 80 m in the run the status page quotes (its `--reps 2` rerun the
same day reports 65.7, 5,934 and 8,511 ms), because the fill tracks distinct 5 cm cells rather than pixels. A
close semantic camera is fine; a high or far one cannot meet a synchronous budget with the fill on. `--renderer-ground-labels`
keeps the export's own classes and avoids the fill entirely. The source runs are `valdrada_omni/README_M1.md`,
`README_M1_walkers.md` and `README_M2.md`; the collected numbers are in [Measurements](/reference/measurements).

![Showcase view 3: the intersection of W 120th St and Amsterdam Ave from 25 m, rendered by the Omniverse client](/img/omni/showcase-view3-rgb.jpg)

*Showcase run 2026-12-05, view 3 ("25 m oblique"), frame 30, 1280 × 720, produced by `showcase.py` through the Python
API with 60 ambient vehicles and 120 walkers. What to look at: the four zebra crossings, the white box truck on the far
street, the dark cars on the left, the pedestrians on the near-right sidewalk, and the long building shadow across the
intersection. This is a live API frame, not a GUI screenshot.*

![The same showcase view's semantic plane: road, sidewalk, building, vegetation, vehicles and pedestrians as class colours](/img/omni/showcase-view3-semantic.png)

*The same capture's `semantic` plane, coloured by the 37-class table. What to notice: road is muted purple, sidewalk
magenta, buildings dark grey, trees olive, cars navy and pedestrians crimson; road markings are white and yellow
because curb and paint keep their own classes while the ground is released to the core. The report for this view
counted 21 classes present and 0.0001 % unlabelled pixels — a useful sanity check that the plane is not mostly class 0.*

## The write path: from ATRK to Fabric

The core sends an ATRK v1 frame block: a header plus fixed rows of 52 bytes per vehicle, 44 per walker, 72 per train,
with signals as bytes and 4-byte alignment. The client decodes it with `numpy.frombuffer` and structured dtypes, so a
634-vehicle block is a view, not a Python loop. `ActorTable` applies `actors.add` / `actors.remove`, resolves the
session's kind index to a prototype name, and produces an `ActorDiff` of adds, removes and moved ids. The pools turn
that diff into prim operations; the writers turn the tick's arrays into attribute Sets.

![The USD and Fabric write path: ATRK rows, ActorTable, vehicle buckets and FabricWriter, walker skeleton and FabricSkelWriter, build-then-attach, and the rejected paths](/diagrams/omni-usd-fabric-write.svg)

*What to notice: the vehicle body gets one `_localMatrix`; each wheel gets two world attributes; a walker gets a root
matrix and two 66-element arrays. The rejected box is as important as the accepted path: the fast-looking warp route
is unusable in a client loop, and an instanceable reference cannot take the per-actor overrides the actors need.*

The vehicle pool does not create a prim per actor per frame. It keeps a freelist per `(kind, rounded linear paint)`
bucket, pre-creates four hidden prims per bucket, and grows in batches; a freed slot is reused only inside its bucket,
so a prim never changes colour after its first draw. In the M1 run the pool held 816–832 slots, bounded by per-bucket
high-water marks, with `stale=0` and `repaints=0`. A slot's root carries its semantic class and `valdrada:key` before
its first composition; the key names the current actor even when the prim path still carries the first actor's id. The
prim tree and the prototype contract are in [USD scene layout](/reference/usd-scene-layout); the scene's primitives
and label conventions are explained in [OpenUSD scene, primitives and labels](/explanation/openusd-and-labels).

The body root is one Fabric `_localMatrix` Set, composed from the record's position and quaternion. The local matrix
matters because the body has children: the referenced Body, Glass and Detail meshes follow a local matrix, while a
root's `_worldPosition`/`_worldOrientation` do not propagate to descendants. The wheels are inline children of the
reference, and OmniHydra ignored both a `_localMatrix` and a USD `xformOp:rotateX` on that child in S3's one-frame
probe. The only path that moved a wheel was its world attributes, so the writer composes the wheel's world pose in
numpy — body position plus body rotation applied to the prototype's wheel pivot, with the wheel's own `Ry(steer) ·
Rx(spin)` — and writes `_worldPosition` and `_worldOrientation`. That is nine Sets for a changed four-wheel car: one
body plus two per wheel.

The pool writes only what can matter. A pose is skipped if it moved less than 1 mm and turned less than 0.01°, and a
hidden vehicle is not written at all; its pose is kept so a re-show writes the current value. In the measured run 24 of
the 33 drawn vehicles changed per tick, and the writer itself was 3.55 ms p50. The frustum cull is exact: a vehicle is
hidden only when its bounding sphere, expanded by its radius, lies entirely outside the capture camera's frustum, so a
hidden prim cannot project a pixel inside the image. Culling uses `visibility`, never deactivation; counts, semantics
and slot reuse are unaffected.

Walkers follow the same shape with a skeleton. Each walker root references one of the 49 Rocketbox `rb27` layers (the
37 CARLA peds24 variants are substituted, never referenced, because their MetaHuman-derived terms forbid dataset use).
The root is a `SkelRoot` with a 66-joint skeleton; the pool samples a walk or idle clip on a per-slot clip clock and
writes rotations and translations every tick. The clip clock, not the core's phase, is what keeps the feet planted:
the core's gait cycle is 1.43 m while the clips have their own stride, so the record's `phase` only seeds the clock.
The measured stride was 1.162 m against the clip's 1.162 m, 0.0 % over six cycles. `FabricSkelWriter` sends one root
`_localMatrix` with the record's scale folded in, plus `usdrt.UsdSkel.Animation` rotations (66 `quatf`) and
translations (66 `vec3f`); S4 measured 2.03 / 2.32 ms p50/p95 for 150 walkers, against 15.32 / 16.61 ms for plain
USD. Every Omniverse frame on this page that shows a walker uses a Rocketbox body; no peds24 body is exported or drawn.

Spike S3 is the reason the write path looks like this. On 2,650 written prims (500 vehicles × 5 plus 150 walkers), plain
USD with one `Sdf.ChangeBlock` cost 128.2 ms p50 / 138.0 p95, thirteen times the 10 ms bar. Fabric `_localMatrix` cost
13.57 / 14.43 ms; Fabric `_worldPosition` + `_worldOrientation` cost 14.13 / 15.99 ms. `XFormPrim.set_world_poses(usd=False)`
looked like the answer at 1.51 / 1.79 ms, but it is not usable in a client loop: a bare `simulation_app.update()` after
a warp write hangs at tick 2–3, a 1,000-tick warp run SIGSEGVs inside `rep.orchestrator.step`, and mixing the warp path
with PointInstancer array writes also SIGSEGVs. PointInstancers are cheap to write but invisible under the fast scene
delegate, and instanceable references are read-only for the per-actor overrides the actors need (about 58.6 prims per
vehicle against 1.02). The stable path is direct USDRT/Fabric Sets.

The last piece is ordering. `Usd.Stage.Attach(stage_id)` snapshots the prim tree; prims created after an attach are not
in Fabric, and a newly created reference needs one rendered frame before the attach is safe (S3's build-then-attach
rule). The host therefore creates or reactivates prims inside the USD edit context, and when a writer reports
`attach_pending()` it renders one throw-away `settle` frame before the capture, calls `sync()` outside the edit context,
and replays the newest pose of every active prim. Without the replay, a re-attach resets an unchanged parked car's body
matrix to the origin; with it, the capture of the spawn tick contains the new actor. A normal capture logs `settle=0.0`;
a spawn's settle is about 0.6 s. The session's first capture measured 5.5 s while its product's programs compiled; with
a cold PSO/MDL cache the very first frame takes minutes, so the "seconds" above is a warm-cache first update, not the
first capture.

![S4 walker rig: 150 Rocketbox walkers at one clip phase, rendered by Kit](/img/omni/s4-walkers-rgb.jpg)

*Spike S4, 2026-12-04, small in-memory stage, 150 walkers, 1280 × 720, AA off, `rt_subframes=2`;
`out/spikes/s4/phase_usdrt_0_0.38_0.62_rgb.png`. What to look at: the two crowd blocks and the foreground walker are the
same 66-joint Rocketbox rig written through Fabric, not a pre-baked impostor; the stage is deliberately bare, so the
image tests the pose, not the city.*

![The same S4 frame's pedestrian mask](/img/omni/s4-walkers-pedestrian.png)

*The pedestrian mask from the same rig (`out/spikes/s4/phase_usdrt_0_0.38_0.62_ped.png`). What to notice: every walker
is a separate white silhouette and the front walker's stride is visible; this is the pedestrian mask S4 derived from the
semantic plane to prove that the written pose is the pose that renders in the same frame. The depth annotator in that rig
appeared one capture late; the API-path `check_step0` later found depth same-frame at both `rt_subframes=1` and `2`.*

## The capture graph

A capture is one `render.capture` message with a camera block, a size, an output order, `min_pixels`, an optional
`amodal` count and an exposure block. The client poses one `UsdGeom.Camera` at `/Valdrada/Sensors/CaptureCam` on the
session layer. `camera.pos` and `camera.quat` are already in the stage's frame — metres, x east, y up, z south — and a
USD camera looks down local −Z with +Y up exactly like the protocol's three.js camera, so they are applied as they
arrive. `fov_y_deg` and `aspect` become a focal length over a fixed 20.955 mm horizontal aperture; `near` and `far`
become the clipping range. S1 verified the projection against the labels' `K` at 0.336 px RMS, 0.004 px bias and
0.605 px maximum.

![The capture graph: one render.capture, one camera, one cached render product, four annotators, plane conversions, the labels block and the core's ground fill](/diagrams/omni-capture-graph.svg)

*What to notice: there is one render product and one step, not one render per output. The instance annotator is
attached lazily, so an RGB-only run never pays for it. The labels block is computed from the instance plane and the
state snapshot; it is not a second render. The ground fill is on the core side and needs the depth plane, which is why
the core asks for depth even when the caller did not.*

The product is cached at the capture's size and recreated only when the size changes, with one warm-up step. Pausing an
idle product with `hydra_texture.set_updates_enabled(False)` permanently starves its annotators in Kit 106.5 — 100 ticks
of retries produced nothing, and the damage spread to a product that was never touched — so the client never pauses a
product. Two products in one `step()` cost +396 to +522 ms, far more than twice a single product because they do not
share the render, so a second full-rate sensor group is an open design problem and groups are served sequentially.

The annotators are `rgb` (uint8 RGBA), `distance_to_image_plane` (float32 metres along the view axis),
`semantic_segmentation` and `instance_id_segmentation_fast`. The first three attach to the product at creation; the
instance annotator attaches on first use, so an RGB-only run never pays for it. The instance readout reads the node's raw
uint32 buffer through `AnnotatorCache` and caches the UID→prim-path table until the labelled prim set changes; the old
`get_data()` path rebuilt a stage-wide dictionary on every capture. The initialisation parameters, the cache and its
fallback test are in [Omniverse client modules](/reference/omniverse-client#annotators-and-the-labels-block).

The conversions are small but not free. `rgba8` is a copy with alpha forced to 255. `depth_f32` keeps finite values
below `far` and writes `depth_max = far` otherwise. `class_u8` maps Replicator's per-frame semantic id to a label name
and then to the 37-class table id; `BACKGROUND` becomes sky (1), and `BACKGROUND` over geometry becomes 0. The
capturer starts from the local `semantic_classes.json` and `on_hello` replaces its class table with the hello's
`classes`; the label block takes its kind sizes from `hello.vehicle_kinds`, and an unknown label name falls back to 0.
`instance_rgba8` maps each UID to a prim path, walks to the nearest actor root, gets that actor's session label id and
writes `code = id × 3,635,641 mod 2^24`; the API decodes it with the inverse, 5,029,001. A wheel's UID resolves to
the vehicle root, so the wheel carries the vehicle's code; static scenery resolves to no actor and becomes 0,
class-only. The encoding and the class table are in
[Instance codes](/reference/instance-codes) and [Semantic classes](/reference/semantic-classes).

The labels block is arithmetic over that plane and a snapshot of `table.latest`, not a render: rows are sorted largest
first, filtered by `min_pixels`, and each row is one visible actor's extent with its class, key and pose; the block
carries the camera intrinsics, the class table, the instance encoding and the counts. The row fields and the key formats
(`veh:<kind>:api<id>`, `ped:api<id>`) are in
[Omniverse client modules](/reference/omniverse-client#annotators-and-the-labels-block). Amodal is off by default: the option
`--amodal-cuboid` projects the actor's kind or body cuboid from its pool pose and takes the union with the visible
pixels. That is a geometric extent, not an occluder-free second render, so it does not know which pixels another object
actually hides. Unreal's scene-hidden copy answers a different question; the owner has not chosen between them.

The semantic budget is the capture graph's hard ceiling. `omni.syntheticdata` numbers every semantic instance with a
uint16 UID and stops at 0xFFFD = 65,533. The 24-tile stage needed 137,774 instances, so the table overflowed, no label
map was produced, and every annotator returned empty buffers — including RGB and depth. Filtering the semantic query
does not help: UIDs are allocated before filters apply. The client's answer is to release labels in the session layer,
biggest class first, until the stage fits: `roof_structure` (314 carriers — 157 RoofClutter PointInstancers and 157 prototype groups — holding 90,092 instances,
90,406 uids in the M0 report) is released and renders as class 0, leaving 47,368 instances under the cap with 4,096 UIDs
reserved for actors. The exported layers are untouched. The same pass releases 1,523 ground prim labels (road 1,452, grass 24,
terrain 24, sidewalk 23) so the core can fill gutter, bus lane, plaza and footpath; curb and the white/yellow paint soups
stay labelled because the simulation's surface query has no curb or marking class.

![The tutorial's first frame: an 18 m oblique view of W 120th St and Amsterdam Ave, rendered by the Omniverse client through the Python API](/img/omni/tutorial-first-frame-rgb.jpg)

*`out/tutorial-frame/rgb.png`, produced by `tutorial_frame.py` against a core on port 2030 (the tutorial "Render a frame
in Omniverse"); the camera sits 18 m above the junction at pitch −20°. What to look at: the near double-yellow centre
line and left-turn arrow, the four crosswalks, the white truck beyond the intersection, the trees on both sidewalks, and
the low-detail pedestrians. This is the first frame the tutorial asks for; its semantic counterpart is written to
`semantic.png` beside it.*

## Who does what

The names in an Omniverse deployment overlap, so it helps to say what each component actually contributes and what it
does not.

![Responsibility map: core, valdrada_omni, Isaac Sim, Kit, Replicator, syntheticdata, USD, Fabric and RTX](/diagrams/omni-who-does-what.svg)

*What to notice: Isaac Sim is a delivery wrapper, not a simulator. Kit is the app, not the renderer API. Replicator owns
the product, the step and the annotator registry. `omni.syntheticdata` supplies the OmniGraph nodes behind the
annotators and the semantic mapping; its outputs are RTX render vars, not its own images. USD defines the scene and the
identity; Fabric moves attributes; RTX renders, as a hybrid ray-traced real-time renderer. Our code is the only component
that knows both the protocol and the stage.*

**The Node core** owns truth. It steps the simulation, maintains the actor table and ids, groups cameras by size, fov
and sensor tick, decides which renderer serves a group, converts label rows into API form and fills ground classes from
depth. It never draws.

**`valdrada_omni`** is the renderer client. It speaks the wire, decodes ATRK, maintains the actor table and the pools,
writes poses through Fabric, poses the camera, drives Replicator, converts planes, assembles labels and orders the
Fabric attach. It owns no simulation state and does not decide what is true.

**Isaac Sim 4.5.0** is the pip distribution and the `SimulationApp` bootstrap. It pins Kit 106.5 and its extensions,
provides the app profile and a stage-load helper, and otherwise stays out of the way. There is no PhysX, no vehicle
dynamics, no sensor simulation and no traffic manager in this client.

**Kit 106.5** is the application: the process, the main loop, the USD 22.11 stage, the settings registry, OmniHydra and
the RTX plugin. It also owns the renderer's native threads; the "two threads" above are the Python threads we own, not
the whole process.

**Replicator 1.11.35** is the sampling API: `create.render_product`, `AnnotatorRegistry`, `attach` and
`orchestrator.step`. It creates and steps the product; the client keeps one per size. Those are the only parts used:
no Writers, no `BasicWriter`, no randomizers and no triggers, so Replicator orchestrates a render rather than generating
a dataset. It does not draw, decide what is true or decide which actor owns a UID.

**`omni.syntheticdata` 0.6.10** is the layer behind the annotators: the OmniGraph nodes that read RTX render vars into
the RGB, depth, semantic and instance annotator outputs, and the semantic instance UID table with its 65,533 ceiling.
It supplies pixels and ids; it does not label actors by `valdrada:key`.

**USD 22.11** is the scene: `scene.usda`, the 24 tiles, vehicle prototypes, 49 Rocketbox SkelRoots, the camera, the
`SemanticsAPI` labels and the `valdrada:key`. The export is read-only; every live edit goes to the session layer.
**Fabric/USDRT 7.5.1** is the fast attribute layer: `_localMatrix`, `_worldPosition`, `_worldOrientation` and the
`usdrt.UsdSkel.Animation` arrays. **RTX** is the renderer: RTX Real-Time (`RaytracedLighting`), a hybrid ray-traced
renderer on Vulkan and one GPU. The client sets no `/rtx/rendermode`, so Kit's default applies; the settings it does set
are ACES tone mapping, ambient occlusion, DLSS off and the anti-aliasing mode of `--aa` (FXAA by default; the milestone measurements here were taken with AA off).

There are two things called "Fabric scene delegate", and the distinction matters. Kit 106.5 ships a legacy Fabric Scene
Delegate that is off by default (`/app/useFabricSceneDelegate false`). The path this client uses is OmniHydra's fast
scene delegate, enabled with `--/omnihydra/useFastSceneDelegate=true`; without it, the USD scene delegate renders from
USD and ignores every Fabric Set. The flag is passed whenever actors are drawn.

## Side by side with the removed Unreal client

The Unreal plugin and the Kit client occupied the same slot: either could attach to the core and answer the Python
API. The Unreal plugin is not part of this branch; the comparison is kept as reference, because the two clients are
not the same renderer and their differences are easier to reason about when they are laid out together. The
status vocabulary and the evidence come from `docs-vitepress/specs/omniverse-ue5-parity.md` (rev 2026-12-06b).

![Side-by-side comparison of the Unreal 5 plugin and the Omniverse Kit client, row by row, with parity status](/diagrams/omni-vs-ue5.svg)

*What to notice: the link, state decode and tick lifecycle are at parity; the capture model is deliberately different;
the large gaps are coverage (the whole city is opt-in and newer on Omniverse) and the environment residuals, not the transport. The status vocabulary is the parity spec's:
PARITY, PARTIAL, MISSING, DIFFERENT-BY-DESIGN, UNKNOWN.*

The protocol seam is genuinely shared. Both clients parse the same framing, answer `render.hello` with their served
outputs and size, echo `render.loaded`, apply `render.state`, and return planes in the capture's order. Both can be
attached to one core; the core routes each sensor group to the renderer serving the most of its outputs. Neither
renderer steps the simulation.

The capture model is the deepest difference. Unreal draws several scene captures and a separate id-material copy pass;
its amodal measurement hides the scene and draws the road users' copies. Omniverse attaches four annotators to one
Replicator product, so RGB, depth, semantic and instance UIDs are the same frame, and labels are arithmetic over the
instance plane. The visible pixels are the same z-buffer result, but there is no copy pass and no second render target.
The price is that amodal is a projected cuboid, not a rendered occluder-free pass.

The parity spec's largest functional gap — instance and labels — has closed with M2 since that revision. The client
now serves all five outputs, maps UIDs to actor roots, emits session-sequential label ids, preserves API ids in keys,
and builds the full labels block. It is still PARTIAL rather than PARITY: the measured capture cost rises by 124.9 ms (true p95), the visible box against
an independently projected kind cuboid is 0.61 for a taxi and 0.54 for a walker (a 0.8 bar assumed mesh ≈ box, which is
false for these kinds), four of six actors were occluded or truncated by core-owned parked actors in the review run's
view, and amodal is geometric.
A label-only group now works; the cost target does not.

Environment is PARTIAL since M3. Unreal has four time-of-day presets, a night MPC, exposure metering, fog, atmosphere
and a skylight; Omniverse now applies the same four presets from Unreal's sun table, one clamped sky EXR per preset, a
sun and a moon, ACES, Unreal's exposure meter per camera, and night emission from `env.night` (windows, 64 street lamps,
12 vehicle beams). It does not draw rain and it ignores the replay's `fog`/`aerial`/`atmosphere`; the dome scalar for
golden and dusk was fitted on one checked view, so the look is credible rather than a proven reproduction.
`world.set_weather(time_of_day=...)` changes the image and the capture's timing block reports the exposure state.

Coverage is DIFFERENT-BY-DESIGN at the product level. Unreal streams 128 m cells and L4–L6 chunks and can follow a
route across the five boroughs. Omniverse's default scene opens one static 24-tile block and a fixed far ring, and
answers `render.load` with `pending: 0`; a camera outside the block sees the far ring and nothing near. Since 2026-12-13
it also has an opt-in whole-city mode (`run_omniverse.py --stream`): it loads and unloads 512 m tile payloads of the
whole-city USD export around every camera, tiles rather than cells and chunks, and reports a real `pending`. It was
driven across seven places in all five boroughs; a fresh teleport takes about 1 to 1.5 minutes to the first drawn frame with actors (67 to 97 s over 14 teleports since `--park`; 124 to 214 s plus a 35 to 85 s first capture before it),
and static scenery has class labels only ([How the whole city loads in Omniverse](/explanation/omniverse-streaming)).
The block remains the scene the parity gates were measured on.

Walkers are DIFFERENT-BY-DESIGN for a legal reason. Unreal's default `--pedestrians photoreal` crowd is the peds24
bank, whose MetaHuman-derived terms forbid building or enhancing a dataset. The Omniverse client draws Rocketbox
`rb27` bodies (MIT) and substitutes them for every CARLA variant; the class and ids are unchanged, the body distribution
is not. The fair comparison is Unreal's `--pedestrians procedural` mode, not its default.

The tick numbers are not like-for-like. Unreal's 0.14–0.26 s per tick after a 2.4–2.5 s first tick was measured on an
RTX 6000 Ada 48 GB; Omniverse's 216 / 334 ms and 184.2 / 185.8 ms are on an RTX 3090 24 GB, with different scenes,
quality settings and cameras. The honest statement is that both are in the same order of magnitude for RGB and depth,
and that Omniverse's tail is acceptable for a close camera and not for a high or far semantic camera with the core fill
on.

::: warning
Two measured caveats are still open. S4's rig saw `distance_to_image_plane` return the previous capture while RGB and
semantic were current; the API-path `check_step0` later found depth same-frame at `rt_subframes=1` and `2`, with a
negative control that flipped the classifier when depth was deliberately served stale. The difference between the rig
and the API path is inferred, not fully explained. And the amodal cuboid is a geometric projection, not a render: it
can over-estimate a car's box over the street or under-estimate a shape with holes, so `occlusion` is approximate.
:::

## What this architecture is good for

It is a block-scale synthetic-data renderer, with an opt-in whole-city mode, and a clean protocol seam. It can draw the core's vehicles and walkers at
the poses the core sent, answer RGB, depth, semantic, instance and labels from one frame, keep a steady tick around
180–220 ms for a close camera, and run headless in a container with no display and no Unreal install. It gives the
project a second implementation of `valdrada.render/0` and a USD-native path into NVIDIA's renderer, Fabric and
synthetic-data tooling.

It is not yet a production city-scale renderer, a weather simulator, a path tracer or a multi-group production renderer. The
default scene is still the fixed block; the whole city is an opt-in mode that was measured at seven places but is newer and takes minutes per teleport; the environment is a fitted four-preset set with no rain or dynamic sky, two full-rate products do not share a render, the semantic UID table
caps labelled instances, and a cold PSO/MDL cache can cost minutes. Those are milestone and product decisions, not
mysteries: M4 is streaming (built, opt-in), M5 is hardening, M6 is options; the definitions are section 8.2 of
`docs-vitepress/specs/omniverse-renderer-proposal.md`. The design reasons are in
[Why the Omniverse backend is built this way](/explanation/omniverse-design); the measured status and the open risks
are in [Omniverse status and open risks](/explanation/omniverse-status-and-risks); the exact numbers are collected in
[Measurements](/reference/measurements), and the module map is in
[Omniverse client modules](/reference/omniverse-client).
