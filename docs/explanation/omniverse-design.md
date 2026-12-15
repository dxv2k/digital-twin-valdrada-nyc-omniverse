---
title: Why the Omniverse backend is built this way
kind: explanation
---

# Why the Omniverse backend is built this way

The renderer is one Python program, `renderer/valdrada_omni/kit_host.py`, running in a headless Isaac Sim 4.5
(Kit 106.5) process on one GPU. It opens a USD stage, receives the core's `render.state` messages, writes actor poses
onto USD prims, and answers `render.capture` requests with RGB, depth, semantic and instance planes. The simulation
stays in the core. Most design decisions below follow from something Kit does, measured on one RTX 3090 in Docker in
the spike reports (`docs/reports/s1_report.md` to `docs/reports/s4_report.md`) and the milestone READMEs in
`valdrada_omni/`; [Alternatives measured and dropped](#alternatives-measured-and-dropped) lists the ones that were
choices. The thread, capture and pose-write diagrams are on [Omniverse architecture](/explanation/omniverse-architecture).

| What Kit does (measured) | What the renderer does about it | Section |
|---|---|---|
| Plain USD pose writes: 128.2 ms for 2,650 prims | direct Fabric attribute sets: 13.57 ms | [Pose writes](#pose-writes-fabric-attribute-sets) |
| creating or deleting a prim makes Kit re-sync the scene | pools of prims that are hidden, shown and moved | [Actors](#actors-pools-not-one-prim-per-actor) |
| a second render product in one step: +396 and +522 ms | one sensor group per capture, in sequence | [Capture](#capture-one-render-product-one-step) |
| pausing a product starves its annotators for good | products are never paused | [Capture](#capture-one-render-product-one-step) |
| TAA leaves a ghost ratio of 0.70 at `rt_subframes = 0` | AA off in S1, FXAA by default since | [Anti-aliasing](#anti-aliasing-and-subframes) |
| the semantic table stops at 65,533 uids, the block needs 137,774 | release the `roof_structure` labels in the session layer | [uid budget](#the-semantic-uid-budget) |
| the export labels the ground, so no ground pixel is class 0 | release 1,523 ground labels and let the core fill | [Ground classes](#ground-classes-release-then-let-the-core-fill) |
| the default `create_new_stage=True` hangs without a display | `create_new_stage=False`, then an explicit `new_stage()` | [Process and threads](#process-and-threads) |

## Process and threads

The renderer is a standalone Kit application: it creates `SimulationApp({"headless": True, ...})` and runs its own main
loop. A capture is rendered exactly when the state for its frame is in, and no asyncio loop shares Kit's update cycle.
A Kit extension would be needed only to watch a live session in the interactive window. Driving Kit from outside
through live layers or a remote script channel was not tried. The in-process Fabric writes below already cost 13.57 ms
for 2,650 prims against a 10 ms bar, and a channel from outside would add its transport time to that.

Startup order (`kit_host.py`):

1. `SimulationApp` is created with `create_new_stage=False`, followed by an explicit `new_stage()`. The default
   `create_new_stage=True` hangs in Kit's viewport wait without a display, for twenty minutes or more and with no log
   line. `--/omnihydra/useFastSceneDelegate=true` is passed when actors are drawn (see pose writes below).
2. The stage opens, the semantic uid budget is fitted ([OpenUSD scene, primitives and
   labels](/explanation/openusd-and-labels)), the look and the pools are created, and one warm-up frame renders.
3. Only then does the link connect to the core, so `render.hello` and `render.loaded` can report `pending: 0` truthfully:
   the core never lists a renderer that cannot draw yet.

There are two threads. The reader thread (`link.py`) holds the socket and queues whole messages. The Kit main thread
drains the queue in `pump()` and performs every USD, Fabric and Replicator call, because USD stages are not safe for
concurrent writes. Idle updates, send locking and shutdown are in
[Omniverse architecture](/explanation/omniverse-architecture#threads-and-the-main-loop).

## Capture: one render product, one step

The step-by-step capture sequence, with the camera, product and annotator reads, is in
[Omniverse architecture](/explanation/omniverse-architecture#the-capture).

`capture.py` creates one camera prim and one Replicator render product per image size. Focal length comes from
`fov_y_deg` and `aspect` over a fixed horizontal aperture, and `near` and `far` become the clipping range. The
`rgb`, `distance_to_image_plane`, `semantic_segmentation` and `instance_id_segmentation_fast` annotators all read
render variables of one `rep.orchestrator.step(rt_subframes=k, pause_timeline=True, delta_time=0.0)`, so the planes are
from the same frame without a second render.

Spike S1 measured whether that frame is current. A marker teleported every tick and a yaw-jittering camera were compared
against nine lag hypotheses (camera lag 0 to 2 by object lag 0 to 2):

| Result (S1) | Value |
|---|---|
| semantic plane was no-lag | 98 to 100 of 100 ticks in every configuration |
| probe depth matched the depth written for that tick | 897 to 899 of 900 samples |
| projection against the protocol's pinhole model | 0.336 px RMS, 0.004 px bias, 0.605 px maximum |

Two behaviours of Kit constrain the design:

- Switching a product's camera relationship returns the previous camera's frame on the first step. The renderer keeps each
  product bound to one camera prim and pays one throw-away step when a group changes view.
- Disabling an idle product with `hydra_texture.set_updates_enabled(False)` starves its annotators for good in Kit 106.5,
  and the damage spreads to products that were not touched. Products are destroyed and re-created only when the image
  size changes, with one extra warm-up step.

Two products in one `step()` cost +396 ms in one run and +522 ms in another over a single product, because each pays its
own denoise and post-processing. The renderer therefore serves one sensor group per capture, sequentially.

### Anti-aliasing and subframes

| S1 setting | Ghosting (leftover marker pixels / marker area) |
|---|---:|
| TAA (Kit default), `rt_subframes = 0` | 0.70 |
| TAA, `rt_subframes = 4` | 0.25 |
| AA off, `rt_subframes = 2` | 0.022 |
| AA off, `rt_subframes = 4` | 0.006 |

TAA accumulates subframes into its own history, so more subframes do not remove the smear. S1 chose AA off with 2
subframes: total step p50 123.9 ms, p95 131.1 ms. The renderer's `--aa` default has since become `fxaa`
(spatial, no history), because a lamp colour change then shows on the next frame; `off`, `taa`, `dlss` and `dlaa` are
selectable, and the default `rt_subframes` is 2. DLSS stays off (`--dlss 0`): it cost +28 and +60 ms per step at modes 1 and
2 and perturbed depth. Anti-aliasing changes class labels on 0.38 % of pixels, so labels are compared with a silhouette
tolerance and depth is never compared bitwise.

## Content: tiles

The renderer opens a 512 m tile export of the city, the size of the compiled tiles ([The world model](/explanation/world-model)).
The default stage is the 24-tile block around W 120th St and Amsterdam Ave, which is also the reference for the parity
checks. `render.load` has no tile list, and its 128 m cell lists come from a cell cache that is not on this branch, so
the renderer answers `pending: 0` for the stage it already has.

A camera outside the block sees the far ring and nothing near. For the whole city there is a second mode, `--stream`,
with 3,532 near tiles and 261 far tiles (about 1.09 million buildings, 925.9 km²) exported once to `out/usd_full/`, one
payload per tile. A renderer that sends `load_cameras: true` in its hello receives the camera positions in
`render.load` and loads the tiles around them itself, using the core's simulation-ring radii; other renderers get the
unchanged message. Holding every tile at once would need roughly a terabyte of RAM (an extrapolation from the block, not
a measurement), which is why tiles stream. There are also 149 district stages of 10 to 36 tiles that fit the label
table. Details: [How the whole city loads in Omniverse](/explanation/omniverse-streaming).

## Actors: pools, not one prim per actor

Creating or deleting prims makes Kit re-sync the scene; hiding, showing and moving existing prims does not. The pools
create prototype-referencing prims in batches, show and bind one on `actors.add`, hide it on `actors.remove`, and give
each root its semantics and `valdrada:key` before its first draw. A vehicle slot is reused only inside its kind and paint
bucket and a walker slot only inside its body. The per-field behaviour is in [Actors](/explanation/conversion/actors).

An instanceable reference composes its subtree once, so per-actor overrides on `/Body` or a wheel have no effect; S3
confirmed that instance proxies are read-only and that a root `displayColor` write is shadowed by the prototype's own
colour. Editable wheels, paint and lamps need non-instanceable references, at roughly 58.6 prims per vehicle against 1.02.
The pool accepts that cost for actors that must animate.

### Pose writes: Fabric attribute sets

S3 timed every plausible per-tick write on 500 vehicles × 5 prims plus 150 walkers (2,650 written prims). Plain USD
with one `Sdf.ChangeBlock` took 128.2 ms p50, 13 times the 10 ms budget. Fabric `_localMatrix` sets took 13.57 ms and
`_worldPosition` plus `_worldOrientation` sets 14.13 ms. `XFormPrim.set_world_poses(usd=False)` took 1.51 ms but hangs
`app.update()` at tick 2 to 3 and segfaults a 1,000-tick run in `rep.orchestrator.step`. The whole table is under
[Why Fabric Sets](/explanation/omniverse-architecture#why-fabric-sets).

The renderer uses direct USDRT/Fabric attribute sets: its 1,000-tick run kept RSS within +0.44 % and GPU memory within
+0.65 %, with constant prim counts. `--/omnihydra/useFastSceneDelegate=true` is required for a Fabric-only write to be
rendered; without it the USD scene delegate draws from USD and ignores Fabric values.

The vehicle writer follows from this. The body root gets one `_localMatrix` set, because it has children and the local
matrix keeps the prototype's hierarchy. Each wheel gets `_worldPosition` and `_worldOrientation` sets (OmniHydra ignores
`_localMatrix` on the inline wheel child, and `xformOp:rotateX` did not move a marker in a one-frame probe), so a
four-wheel car that changed is nine sets. The writer composes each wheel's world pose in numpy over the batch: body
position plus body rotation applied to the wheel pivot, with the wheel's own `Ry(steer) · Rx(spin)`. Only prims that
moved by more than 1 mm or 0.01° are written. In the M1 run the pool apply took 7.65 ms p50 and 19.62 ms p95 for 634
live vehicles (33 drawn, 585 culled) against the 10 ms budget (`docs/reports/README_M1.md`).

### Paint buckets

S3 found that `displayColor` applied before a prim's first draw is visible, but a re-tint of a prim already drawn did not
refresh within one or two frames, and one attempt recoloured a neighbouring car. A pool that repainted reused slots would
show the previous actor's colour. A slot therefore belongs to a (kind, rounded linear paint colour) bucket, an actor
only gets a slot from its own bucket, and a paint is written once at creation. The cost is more prims, bounded by
per-bucket high-water marks and allocated four at a time.

### Walkers: Rocketbox bodies and Fabric joint arrays

The hello lists 86 walker variants: 37 CARLA `peds24` bodies, then 49 Rocketbox bodies. The CARLA bodies contain
MetaHuman-derived parts whose terms forbid building or enhancing a dataset, so the pool draws a Rocketbox body for every
CARLA request and never references a `peds24` layer.

Each walker root references a Rocketbox layer with a 66-joint skeleton, a skinned body, hair and an `/Anim` with
rest-pose arrays and no time samples. Each tick the writer samples a walk or idle clip and writes joint rotations and
translations. S4 timed the Fabric path (`usdrt.UsdSkel.Animation` array sets) for 150 walkers:

| Write path | p50 / p95 (ms) |
|---|---:|
| Fabric joint arrays | 2.03 / 2.32 |
| plain USD | 15.32 / 16.61 |

A 600-tick run kept RSS within +0.002 % with constant GPU memory and prim counts. The skinned pose is same-frame on the
semantic plane: after writing pose A the capture matched A with silhouette IoU 0.670 against 0.451 for pose B, and after
writing B it matched B at 0.705 against 0.452. S4's first run looked one frame late because it read
`distance_to_image_plane`: the depth annotator returned the previous capture in that rig, which matters for any test
that needs frame-exact depth.

The record's `phase` only seeds each walker's clip clock; see [Actors](/explanation/conversion/actors) for why and the
exact rule.

## The semantic uid budget

Kit numbers every semantic instance with a `uint16` uid up to 65,533, and a labelled `PointInstancer` spends one uid per
instance. The 24-tile stage needs 137,774, so the table overflowed and every frame's RGB, depth and semantic buffers came
back empty (the M0 failure, reproduced with a synthetic 70,000-instance stage). Setting the semantic filters to exclude
`roof_structure` did not help, because uids are allocated before filters apply. The only fix found is to release labels
in the session layer, largest class first, until the stage fits: `roof_structure` (314 prims, 90,406 uids = 90,092
instances + 314 prims) for the block, which leaves 47,368. The exported layers are not touched. The numbers are in
[Omniverse architecture](/explanation/omniverse-architecture#the-semantic-instance-limit) and the whole-city policy is in
[OpenUSD scene, primitives and labels](/explanation/openusd-and-labels#the-uid-budget).

## Ground classes: release, then let the core fill

The export labels its ground meshes, so those pixels are never class 0 and the core's ground fill, which only touches
class-0 pixels, could not run. The renderer removes the labels of `Ground/{Asphalt,Sidewalk,Grass,Terrain}` and
`Roads/R*` in the session layer (1,523 prims) and omits `ground_classes` from its hello, which selects the core's
default: fill. The same surface query that places actors then gives `gutter`, `bus_lane`, `plaza` and `footpath`.
`Curb`, `PaintWhite` and `PaintYellow` stay labelled because the surface query has no such class.

On the measured plane the shares were road 46.89 %, building 32.47 %, vegetation 8.14 %, sidewalk 7.57 %, gutter 2.03 %,
curb 1.15 %, plaza 0.84 % and footpath 0.01 %. `--renderer-ground-labels` keeps the export's classes and sends
`ground_classes: "renderer"`, so the core adds no depth plane and fills nothing. The fill costs 1,504 ms for 530,740
pixels in the M0 run and 6 to 8 s per capture for high or far views.

## Culling

Before each capture the pools hide an actor whose bounding sphere, expanded by its radius, lies entirely outside the
capture camera's view frustum (`CullPolicy`, default on). A prim outside the expanded frustum cannot project a pixel into
the image, so the rule changes no output. With `--cull-union` (default on) the test uses the cameras of this and the
previous capture, so capture groups at different poses do not toggle each other's prims. Culled prims are hidden with
`visibility`, not deactivated, and a prim's pose is written when it re-enters. Counts, semantics and prim reuse are
unaffected.

## Environment writes

`env.py` writes only what changed: a new preset rewrites the sun, moon, dome texture and intensity, base exposure and
night factor, and an unchanged state writes nothing. The preset switch costs about 133 ms because Kit re-syncs the 4,498
shader prims behind the night overlay. A stage rebuild would cost minutes. The 64 street-lamp spheres and 12 beam disks
are created once at zero intensity; later captures write only intensity and transform.

The first night version showed nothing because lamp intensities in candela had been used as Kit radiance. The gains `LAMP_GAIN = 500`
and `BEAM_GAIN = 2000` in `night.py` fix the units. Kit 106.5 does not register `OmniRtxCameraExposureAPI_1`, so
exposure is a global `/rtx/post/tonemap/exposureTime` written before each capture's step, with groups serialised
through one camera. Per-preset values and the meter are in [Environment, materials and
labels](/explanation/conversion/environment-and-labels).

## Alternatives measured and dropped

| Alternative | Why it was dropped |
|---|---|
| pre-skinned walker prototypes, 8 to 16 poses per body | fallback if live skinning missed 15 ms; Fabric landed at 2 ms |
| plain references for props | fallback if point-instancer labels failed; the exporter fix (rooftop prototypes written as `def` instead of `class` prims) made the labels reach 99 to 100 % for trees, lamps and hydrants, and roof geometry extrapolated at 91 to 95 % against depth ground truth (S2) |
| native USD instancing | geometry draws, but Replicator 4.5 segments `instanceable` prims labelled on the instance root at 0 to 1.5 % recall, and prototypes under their instancer drew nothing (S2) |
| Kit extension instead of standalone app | would couple to Kit's asyncio loop |

The findings are specific to Kit 106.5 and Isaac Sim 4.5: `XFormPrim` deadlocks, point-instancer invisibility, annotator
starvation, ignored inline-wheel matrices, the depth offset and the uid table. A move to Isaac Sim 5.x starts by
re-running the spikes. Measured numbers are in [Measurements](/reference/measurements), the module map in [Omniverse
client modules](/reference/omniverse-client), and milestone status in [Omniverse status and open
risks](/explanation/omniverse-status-and-risks).
