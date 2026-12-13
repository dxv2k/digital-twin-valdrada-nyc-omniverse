---
title: Why the Omniverse backend is built this way
kind: explanation
---

# Why the Omniverse backend is built this way

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

The Omniverse backend is a renderer client, not a second simulator. One Python program runs inside a headless Isaac
Sim 4.5 / Kit 106.5 process, opens a static USD block of the city, receives the Node core's state over
`valdrada.render/0`, writes the actors' poses and joints, and answers camera captures with RGB, depth and semantic
planes. The simulation, the actor table, `world.tick`, `spawn_actor` and the map stay in the core. Python scripts do
not change; the decisions below were forced by what Kit actually does, measured on one RTX 3090 in Docker, and several
proposal assumptions turned out to be wrong.

![Eight design decisions with the spike evidence behind them](/diagrams/exB-design-timeline.svg)

*The decision tree the client actually followed. Each card pairs the shipped choice (green) with the rejected
alternative (red) and the measurement (purple). Read the labels: S1 fixed the one-product capture and AA setting, S2
fixed the roof-prototype export, S3 fixed the Fabric pose and colour-bucket design, S4 fixed live UsdSkel and the
seeded clip clock, and M0 exposed the uid ceiling and fixed the release. The numbers are the ones in the reports;
they are not a general Kit benchmark.*

## One program inside Kit

Three placements were considered. The client could be a standalone Kit application that creates
`SimulationApp({"headless": True, ...})` and owns its main loop; it could be a Kit extension running on Kit's asyncio
loop; or it could be an external process driving Kit through live layers, the remote script channel or a file-watch
command channel.

The standalone application was chosen. Owning the loop means a capture is rendered exactly when the state for its frame
is in, with no asyncio coupling to Kit's own update cycle, and it runs headless in the container. The extension form
remains attractive for one case — an artist watching a live session in the interactive window — and would share every
module except the host loop. The external-driver form was rejected because Kit exposes no out-of-process scene API fast
enough for per-tick transforms; its latency is seconds.

Two startup details are part of the design. `SimulationApp` must be created with `create_new_stage=False` and followed
by an explicit `new_stage()`: the default `create_new_stage=True` hangs in Kit's viewport wait with no display, for
twenty minutes and more, without a log line. And the renderer connects only after the stage is open and a warm-up frame
has returned, so `render.hello` and every `render.loaded` can report `pending: 0` truthfully: the core never lists a
renderer that cannot draw yet.

Inside the process there are exactly two threads. A reader thread owns the socket: it connects, retries every second,
parses `[u32 big-endian length][u8 kind][payload]`, queues messages and serialises sends. The Kit main thread drains
that queue in `pump()` and performs every USD and Fabric call. USD stages are not safe for concurrent writes, so the
reader never touches the stage. On shutdown, pending captures are answered with `renderer_exiting`, and a 15 s watchdog
calls `os._exit(0)` if Kit's native teardown deadlocks. An active product renders on every update, so while idle the
host updates at most once per 100–200 ms and renders no idle frame during a synchronous tick.

## One render product, one step, annotators

The capture path serves five possible outputs from one Replicator render product. Its `rgb`,
`distance_to_image_plane`, `semantic_segmentation` and `instance_id_segmentation` annotators read render variables of
the same frame, so labels do not require a second render the way Unreal's several scene captures do. The client creates
one camera prim, poses it per capture, keeps one render product per size, calls
`rep.orchestrator.step(rt_subframes=k, pause_timeline=True, delta_time=0.0)` and reads the annotators afterwards.
Focal length comes from `fov_y_deg` and `aspect` over a fixed horizontal aperture; near and far become the clipping
range.

Spike S1 checked the premise that this is same-frame. With a teleporting marker and a moving, yaw-jittering camera, it
compared the marker's measured centroid with nine hypotheses (camera lag 0/1/2 by object lag 0/1/2). The semantic
plane was no-lag on 98–100 of 100 ticks in every configuration, and the depth of every probe matched the depth written
for that tick in 897–899 of 900 samples. There is no systematic one-frame lag for prim transforms or a camera pose on
the same prim. The projection matched the protocol's pinhole model with 0.336 px RMS, 0.004 px bias and 0.605 px
maximum error, which is the raster quantisation floor rather than a projection error.

The exceptions S1 found are design constraints. Switching a product's camera relationship returns the previous camera's
frame on the first step after the switch, at every subframe count tested, so the client keeps each product bound to one
camera prim and pays one throw-away step if a group must change view. Disabling an idle product with
`hydra_texture.set_updates_enabled(False)` permanently starves its annotators in Kit 106.5 — 100 ticks of retries
produced nothing, and the damage spread to a product that was never touched — so the proposal's pause plan was dropped.
A product is destroyed and re-created only when the size changes, with one extra warm-up step.

Two products in one `step()` cost +396 ms in one run and +522 ms in another over a single product, far more than twice
the single-product step, because they do not share the render and each pays its own denoise and post work. The client
therefore serves one sensor group per capture at full rate, sequentially; a second full-rate group per tick is an open
design problem.

## Anti-aliasing and subframes

Kit's default anti-aliasing in this profile is TAA, and TAA is the wrong choice for labels of moving actors. S1 measured
ghosting as the ratio of leftover marker pixels to the marker's own area: 0.70 at `rt_subframes = 0`, still 0.25 at
`k = 4` with TAA on. The subframes accumulate into the same TAA history, so adding subframes does not remove the smear.
With `/rtx/post/aa/op = 0`, ghosting falls to 0.022 at `k = 2` and 0.006 at `k = 4`. The chosen setting is AA off with
`rt_subframes = 2`: total p50 123.9 ms, p95 131.1 ms, invisible ghosting, and 99/100 no-lag ticks. `k = 4` is the
fallback if a future scene shows ghosting, at p95 171.7 ms.

DLSS is off (`execMode = 0`) and stays off: it rendered at 1 and 2 but cost +28 and +60 ms per step, perturbs the depth
plane and did not improve the class plane. Anti-aliasing is not label-neutral at the edges: 0.38 % of pixels changed
class between the AA-on and AA-off fixed-pose renders, and two consecutive fixed-pose renders differ on 0.22 % of
semantic pixels with TAA and 0.55 % with AA off, so labels are compared with a silhouette tolerance and depth is never
compared bitwise.

## Content: tiles before cells

The protocol's streaming units are 128 m cells and L4–L6 chunks, and Unreal uses them. The Omniverse client uses the
512 m tile export instead. Its first scene was the 24-tile Harlem block, a 5 × 5 ring around W 120th St and Amsterdam
Ave less the corner tile that is not in the compiled city, and that block is still the default scene and the reference
for the parity gates. The cell cache that feeds cells and chunks is absent on the build
machine, so every load set would be empty; a cell package is glTF with meshopt, per-vertex material ids and
`EXT_mesh_gpu_instancing`, so a glTF-to-USD converter would be a project of its own; and the hub's `render.load` does
not emit the `tiles` array the protocol describes, so the block client resolves the load set to the static stage it
already has and answers `pending: 0` honestly for that stage.

The block's trade-off was coverage, not correctness: a camera outside it sees the far ring and nothing near. The
owner later reversed the decision to leave the rest of the city out (2026-12-13), and the whole city is now an opt-in
second mode. It keeps the tile unit: 3,532 near tiles and 261 far tiles (about 1.09 million buildings, 925.9 km²) exported
once to `out/usd_full/`, one payload per tile, far tiles split into 512 m cells. The hub still does not emit `tiles`;
instead a renderer that asks for it (`load_cameras` in its hello) receives the cameras' positions in `render.load`
and rings tiles round them itself, with the core's own simulation-ring radii, so the hub's message for every other renderer is
unchanged. The earlier reason given for not attempting this, an estimate of ~38 GB of text, ~29 h of conversion and an
NVIDIA cap of 100 km², was wrong on its last point: 100 km² is the bounding-box limit of NVIDIA's Aerial Omniverse
Digital Twin GIS pipeline, not a Kit, RTX or USD limit. What forces streaming is residency: by a rough estimate
from the measured cost of the block, holding every tile at once would need on the order of a terabyte of host RAM.
Districts exist as well, as 149 stages of 10 to 36 tiles each, small enough for the label limit by design. The mechanism, the measurements and
the limits are in [How the whole city loads in Omniverse](/explanation/omniverse-streaming).

## State to USD: pools, not prims per actor

Creating and deleting prims makes Kit resync the scene; hiding, showing and moving existing prims is cheap. The client
builds pools of prototype-referencing prims, shows and binds a slot on `actors.add`, hides it on `actors.remove`, and
grows in batches. Each root carries its semantics and `valdrada:key` before first draw; a vehicle slot is reused only
within its kind and paint bucket, a walker slot only within its body, and the key always names the current actor.

An instanceable reference composes its subtree once, so per-actor overrides on `/Body` or a wheel have no effect; S3
confirmed instance proxies are read-only and a root `displayColor` write is shadowed by the prototype's own colour.
Editable wheels, paint and lamp state need non-instanceable references — roughly 58.6 prims per vehicle against 1.02 —
a cost the pool accepts for actors that must animate and paint.

## Pose writes: direct Fabric, not XFormPrim

S3 tested every plausible per-tick write path on 500 vehicles × 5 prims plus 150 walkers, 2,650 written prims. Plain USD
with one `Sdf.ChangeBlock` cost 128.2 ms p50 / 138.0 ms p95, thirteen times over the 10 ms bar. Fabric
`_localMatrix` Sets cost 13.57 / 14.43 ms; Fabric `_worldPosition` + `_worldOrientation` cost 14.13 / 15.99 ms. A batched
`isaacsim.core.prims.XFormPrim.set_world_poses(usd=False)` cost 1.51 / 1.79 ms and looked like the answer, but it is not
usable in a client loop: a bare `simulation_app.update()` after a warp write hangs at tick 2–3, and a 1,000-tick warp run
SIGSEGVs inside `rep.orchestrator.step`. Mixing the warp path with PointInstancer array writes also SIGSEGVs. The
stable path is direct USDRT/Fabric attribute Sets, and its 1,000-tick run was flat: RSS +0.44 %, GPU +0.65 %, prim counts
constant.

PointInstancers were rejected for the same reason. Their array writes are cheap (1.10 ms), but under the fast scene
delegate their instances are not drawn at all — only the prototype at the world origin appears — so they are not used
for anything that must move per tick or be labelled per object.

The vehicle writer follows from these findings. The body root gets one `_localMatrix` Set, because it has children and
the local matrix preserves the prototype's hierarchy. Each inline wheel child gets `_worldPosition` and
`_worldOrientation` Sets, two per wheel, because OmniHydra ignores `_localMatrix` on that child and USD
`xformOp:rotateX` did not move a marker in a one-frame probe. A changed four-wheel car is therefore nine Sets: one body,
two per wheel. The struct is the S3 completion recipe, and `--/omnihydra/useFastSceneDelegate=true` is required for a
Fabric-only write to be rendered at all; without it the USD scene delegate renders from USD and ignores the Fabric
values.

Only changed, visible poses are written, so the pool is cheaper than the raw benchmark: a 1 mm / 0.01° gate skips
parked vehicles and still wheels, and the frustum cull removes the rest. The M1 run applied 7.65 ms p50 / 19.62 ms p95
for 634 live vehicles with 33 drawn and 585 culled, inside the 10 ms bar on p50.

## Colour buckets and wheel attributes

Paint introduced a constraint the proposal did not anticipate. S3 found that a first application of `displayColor`
before an actor's first draw is visible, but a re-tint of an already drawn prim did not refresh in one or two frames,
even through the raw primvar; one attempt also changed a neighbouring car to an unexplained dark red. A vehicle pool that
repainted a reused slot would therefore show the previous actor's colour.

The pool avoids the problem structurally: a slot belongs to its kind and its rounded linear paint colour, and an actor
is only ever assigned a slot from its own bucket. A prim's Body paint is authored once at creation, before its first
composition, and a recycled slot shows its own paint with no repaint and no Fabric re-attach. `stale_paint` is zero by
construction; the cost is more slots, bounded by per-bucket high-water marks and allocated in batches of four. Livery
kinds are painted white and lose their unbound livery texture, a documented trade-off; `metal`, `grime` and `rough` are
kept as root attributes because one constant display colour cannot express them.

Wheels inherit the same lesson. The record's spin is an absolute wrapped angle and the steer is radians on the front
pair. Because the inline wheel needs world attributes, the writer composes each wheel's world pose in numpy over the
batch — body position plus body rotation applied to the prototype's wheel pivot, with the wheel's own
`Ry(steer) · Rx(spin)` — and writes two Sets per wheel. That is the only measured path that renders a spinning inline
wheel on this build.

Lamps use the same `displayColor` mechanism and work at first draw; a change after that has no measured refresh path,
so it is an open risk (see [Omniverse status and open risks](/explanation/omniverse-status-and-risks)).

## Walkers: Rocketbox and Fabric joint arrays

The walker decision starts with licensing. The hello lists 86 variants: 37 CARLA peds24 bodies then 49 Rocketbox
`rb27` bodies. The peds24 bodies are converted from CARLA and contain MetaHuman-derived parts whose terms forbid
building or enhancing a dataset, so the client substitutes a Rocketbox body for every CARLA request and never
references a peds24 layer; in procedural mode the record's skin maps uniformly over the 49 bodies. The class and ids are
unchanged.

The animation design is live UsdSkel, not pre-baked clips. Each walker root references a Rocketbox layer with a 66-joint
skeleton, a skinned body and hair, and an `/Anim` animation with rest-pose arrays and no time samples. Per tick the
writer samples a walk or idle clip and writes rotations and translations. S4 measured the Fabric path — direct
`usdrt.UsdSkel.Animation` array Sets — at 2.03 ms p50 / 2.32 ms p95 for 150 walkers, against 15.32 / 16.61 ms for plain
USD. The Fabric path is 7.5× cheaper and leaves no USD composition work in the tick; plain USD is at the bar before any
render work, so it is only the fallback. A 600-tick run showed RSS +0.002 %, flat GPU memory and constant prim counts.

The pose is same-frame on the semantic plane: after writing phase A the capture matched A with silhouette IoU 0.670
against 0.451 for B, and after writing B it matched B at 0.705 against 0.452, in both write orders and through both
write paths. The first run appeared one frame late because it measured `distance_to_image_plane`; the depth annotator,
not the skin, returned the previous capture in that rig. That finding is a general caveat for frame-exact depth tests,
not a walker bug.

One gait decision looks like a protocol violation: the record's `phase` only seeds a per-slot clip clock, which then
advances in frames with the clip's own fps and the actor's speed. Using the core's phase as clip time made feet slide,
because the core's 1.43 m gait cycle and the clips' own stride differ; with the clip clock the recorded stride was
1.162 m against the clip's 1.162 m expectation, 0.0 % over six cycles. The phase is a seed, not the timeline.

![S4 walker probe: green pedestrian-class masks over the RGB stage](/img/exB/s4-pose-probe.jpg)

*S4's extreme-pose probe, 2026-12-04 (`spikes/s4_walker_skinning.py`;
`out/spikes/s4/extreme_usdrt_lifted_annotated.png`): pedestrian-class pixels are tinted green over the RGB probe, and the near walker is the extreme lifted variant. It is also much closer to the
camera, so its size is not the measurement; between the normal and lifted probes the mask grew from 1,796 to 2,740 px and its centroid rose 44.7 px. This is a
diagnostic of the Fabric joint write, not a beauty frame: the lift is measurable even where a still does not read as a raised arm.*

## The semantic instance budget

Kit's semantic instance mapping numbers every semantic instance with a uint16 uid and stops at 0xFFFD = 65,533; a
labelled PointInstancer spends one uid per instance. The composed 24-tile stage needed 137,774 (18,796 labelled prims
plus 118,978 point instances), so the table overflowed, produced no label map, and every frame's RGB, depth and semantic
buffers came back empty — M0's empty-capture failure, reproduced with a synthetic 70,000-instance stage.

The filter API is not a workaround: with the instance mapping and both semantic filters set to exclude
`roof_structure`, the table still overflowed, because the uids are allocated before the filters apply. The only fix the
client found is to release labels in the session layer, biggest class first, until the stage fits. On this stage that
is `roof_structure`: 314 prims and 90,406 instances of rooftop AC and vent clutter, which then render as class 0. The
stage drops to 47,368 instances. The host reserves 4,096 uids for actors, so it fits to 61,437, and the vehicle and
walker roots add roughly 800 and 534 instances in the measured runs. The exported layers on disk are untouched; only
the session layer changes.

Whole-city labelling inherits the limit: a labelled instance per building and prop does not fit one stage's uid table.
The whole-city export took the merged answer: static scenery carries class labels only, one carrier per class per tile
(`--label-policy class`), and the stream mode budgets the resident tiles against the table and recreates the render
product, which empties it, at 44,000 entries (about 3 s), because unloading a tile returns no entries. The 24-tile
block still uses the release described above, with rooftop clutter unlabelled, stated rather than hidden. How the table
is handled while tiles come and go is in [How the whole city loads in Omniverse](/explanation/omniverse-streaming#what-the-renderer-does-with-the-set).

## Ground classes: release and let the core fill

The export labels its ground meshes (`road`, `sidewalk`, `grass`, `terrain`, the road meshes), which is exactly why the
core's finer ground fill cannot run: those pixels are no longer class 0. The proposal weighed labelling the tile ground
in the client against releasing it to the core and chose the core for parity with Unreal: the same surface query
produces gutter, bus lane, plaza and footpath, and the histogram comparison against Unreal becomes meaningful.

The client therefore removes the labels of `/World/Tiles/T*/Ground/{Asphalt,Sidewalk,Grass,Terrain}` and
`/World/Tiles/T*/Roads/R*` in the session layer — 1,523 prims in the measured stage — and omits `ground_classes` from
its hello, which opts it into the core default. Curb and the white and yellow paint soups stay labelled, because the
simulation's surface query has no curb or marking class. The measured plane carried road 46.89 %, building 32.47 %,
vegetation 8.14 %, sidewalk 7.57 %, gutter 2.03 %, curb 1.15 %, plaza 0.84 % and footpath 0.01 %.
`--renderer-ground-labels` keeps the export's classes instead and sends `ground_classes: "renderer"`, so the core adds
no depth plane and fills nothing; that is the mode used to isolate the vehicle budget. The fill's cost — 1,504 ms for
530,740 pixels in the M0 run, and 6–8 s per capture for high or far views — is an open risk, not a reason to change the
default.

## Culling

The vehicle and walker pools hide an actor only when its bounding sphere, expanded by the sphere's radius, lies entirely
outside the capture camera's frustum. That rule is exact: a sphere outside the expanded frustum cannot project a pixel
inside the image. The check runs before the step with the request's own camera, and prims and poses share the tile
frame, so no conversion is needed.

Culled prims are hidden with `visibility`, never deactivated, and their pose writes are skipped; the slot keeps the
latest pose and writes it back when the prim re-enters, so the first frame after re-entry is current. Culling is a
rendering decision inside a tick, not an actor lifecycle change: counts, semantics and prim reuse are unaffected.

## Environment as a change-only applier, not a rebuild

The environment is deliberately not a second look rig. `env.py` owns one numeric table and writes only what changed:
a new preset rewrites the sun's direction/lux/colour, the dome texture and intensity, the base exposure and the night
factor; an unchanged state writes nothing. The preset switch is logged with its cost because that write is not free —
Kit resyncs the 4,498 shader prims behind the night overlay, which is why the switch measures ~133 ms rather than the
sub-millisecond attribute writes. The alternative, a stage rebuild or a replay of the exporter, would cost minutes.

Night emission follows the same rule. The 64 `SphereLight` and 12 `DiskLight` prims are authored once at zero intensity
in the overlay layer; every later capture only writes intensity and transform, and a night value that turns a light off
writes zero. The probe that made this design possible is in `README_M3.md` §2c: the first version showed nothing because
browser candela were used as Kit radiance, not because the light list was stale. Units, not architecture, were the
problem; a measured gain (`LAMP_GAIN = 500`, `BEAM_GAIN = 2000`) is therefore part of the design, and the fallback
(emissive heads plus ground-pool decals) was not needed.

Exposure is a capture-time hook rather than a camera schema: Kit 106.5 does not register `OmniRtxCameraExposureAPI_1`,
so the global `/rtx/post/tonemap/exposureTime` is written immediately before each capture's step and groups are
serialised through one camera. That is why the meter is described as per-camera in effect, and why a second simultaneous
group would need a different design.

## What was rejected, and what would change the answer

Several fallbacks were designed and not needed. Phase-binned pre-skinned walker prototypes (8–16 poses per body) were
the fallback if live skinning missed 15 ms; Fabric landed at 2 ms. Plain references for props were the fallback if
point-instancer labels failed; the exporter fix — rooftop prototypes written as `def` instead of abstract `class` prims
— made the existing authoring label at 99–100 % for trees, lamps and hydrants, with the roof geometry extrapolated at
91–95 % against depth ground truth. Native instancing was measured and rejected: the geometry draws, but Replicator 4.5
does not segment `instanceable` prims labelled on the instance root (0–1.5 % recall), and prototypes under their
instancer drew nothing.

The client accepts that its findings are build-specific: `XFormPrim` deadlocks, point-instancer invisibility,
annotator starvation, ignored inline-wheel matrices, the depth offset and the uid table are Kit 106.5 / Isaac Sim 4.5
behaviours; a move to Isaac Sim 5.x starts with a spike re-run. The measured numbers are in
[Measurements](/reference/measurements), the module map in [Omniverse client modules](/reference/omniverse-client), and
the milestone status in [Omniverse status and open risks](/explanation/omniverse-status-and-risks).
