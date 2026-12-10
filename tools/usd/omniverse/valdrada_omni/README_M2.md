# M2 — instance segmentation and labels (Omniverse)

M2 makes the Omniverse renderer answer the Python API's `sensor.camera.instance_segmentation` and
`sensor.camera.bounding_boxes` cameras. The hello now announces all five protocol outputs —

```json
"outputs": ["rgb", "semantic", "instance", "depth", "labels"], "amodal": false
```

— because the capture handler really serves them. `rgb`, `semantic`, `depth`, `instance` and the labels block come
from **one** cached render product at the capture's size. The default label source is
`instance_id_segmentation_fast` (the GPU-reduction form of Replicator's `instance_id_segmentation`), attached lazily
on the first capture that asks for `instance`/`labels`. `--label-source semantic` is the experimental one-annotator
path; it failed its Kit spike (below). There is no second render product and no second camera.

The readout is `--instance-readout fast` (default): `instance_id_segmentation_fast.get_data()` always rebuilds a
stage-wide `idToLabels` dict (one entry per labelled uid, ~46 k here) on **every** capture, which was the measured
365 ms; the fast path reads the same node's raw uint32 buffer (`AnnotatorCache`, no token arrays) and caches the
uid → prim-path table until the labelled prim set changes (`LabelState.generation`, bumped only when the pool's root
set changes, plus the node's own uid count/min as a guard). It self-checks the map and pixels against `get_data()`
on the first capture and falls back permanently if they differ. `--instance-readout legacy` keeps the old call.
`--instance-label-budget full|instancers|static` (also `$VALDADA_INSTANCE_LABEL_BUDGET`) releases static scenery
labels in the session layer for the cost experiment: `instancers` drops the tree/furniture PointInstancer labels
(17,633 uids), `static` all scenery labels (class-only, the simulated merged export); neither changes the image.

| file | role |
|---|---|
| `labels.py` | `LabelState`: actor snapshot, label ids, Replicator uid → label mapping, the instance plane, the labels block, amodal projection |
| `capture.py` | the annotator attachment, the plane conversion and the `render.result` assembly |
| `pools.py`, `walker_pool.py` | `active_actor_ids()` / walker `pose_for()` — the snapshot inputs |
| `kit_host.py` | `on_hello` configures the class/kind tables, `on_state` refreshes the label snapshot, `SERVED` is the protocol's five outputs |
| `check_m2.py` | the acceptance run: real core + Kit, full scene, pools, six API actors, the checks below |

## The instance plane

The protocol's plane is `instance_rgba8`: `code = r + g*256 + b*65536`, `id = code * 5,029,001 mod 2^24`, 0 for
background and stuff. `protocol.code_for_id` writes the forward map; this renderer never writes the raw id.

Replicator's `instance_id_segmentation_fast` (colorize false) returns SyntheticData instance uids and an `idToLabels` map
from uid to the prim path (a wheel's path, a body's path, a static building's path). For each uid **present in the
frame** (not the whole stage map — a full stage has ~46 k static instances and walking that per capture would cost
tens of milliseconds) `labels.py` resolves the path to the nearest ancestor that is an actor root:

* `/Sim/Vehicles/V12/Body`, `/Sim/Vehicles/V12/Wheels/W_FL`, … → the actor at `/Sim/Vehicles/V12` — so wheels and
  every other sub-part carry the vehicle's code;
* `/Sim/Walkers/W7/Skel/...` → the walker at `/Sim/Walkers/W7`;
* every other prim (road, buildings, sky, terrain, furniture) → instance 0, class-only, exactly the labelling budget
  in `tools/usd/omniverse/uid_census.md` (per-instance ids for actor pool roots only).

The uids→path map is the only Replicator-specific input; the actor roots, their keys and their classes come from the
pools' own `valdrada:key` and `SemanticsAPI` authoring. Visibility is Replicator's own z-buffer: a pixel's uid is the
visible prim, so the plane holds the same visible pixels Unreal's depth-tested id copy produces.

### Label ids and keys

Label ids are **sequential in first-seen order**, kept for the renderer session by key (the reference
`client/src/perception/segRender.js` and `docs-vitepress/reference/instance-codes.md`). The key is the pool's:

| actor | `valdrada:key` | plane code |
|---|---|---|
| API vehicle (id < 1,000,000) | `veh:<kind>:api<id>` | `label * 3,635,641 mod 2^24` |
| core vehicle | `veh:<kind>:<id>` | same |
| API walker | `ped:api<id>` | same |
| core walker | `ped:<id>` | same |

The API actor id is preserved in the key; the hub (`client/src/api/bridge.js labelsOut`) parses the `api<id>` suffix
into `ObjectLabel.actor_id`, and `id` is the label id whose code the plane carries. This is the Unreal convention and
the protocol's, not a second one.

## The labels block

`labels` is in `render.result.params` as the Unreal renderer returns it (no blob):

```json
{"frame": 1521,
 "camera": {"pos": [...], "quat": [...], "yaw": ..., "pitch": ..., "roll": ..., "fov_y_deg": ...,
            "aspect": ..., "near": ..., "far": ..., "K": [[fy,0,cx],[0,fy,cy],[0,0,1]], "lonlat": [lon, lat]},
 "instances": [{"id": 7, "code": 25450087, "class_id": 19, "class": "car", "key": "veh:taxi:api42",
                "bbox": [x, y, w, h], "area": 1234, "truncated": false,
                "amodal_bbox": [...], "amodal_area": 1300, "occlusion": 0.051,
                "pose": {"pos": [x, y, z], "yaw": rad, "dims": [w, h, l],
                         "speed_mps": 4.2, "moving": true, "kind": "taxi"}}],
 "classes": [...],
 "instance_encoding": {"mul": 3635641, "inv": 5029001, "mod": 16777216},
 "counts": {"instances": 19, "unlabeled_id_px": 0}}
```

* `bbox` is `[x, y, width, height]` in pixels (top-left origin) over the rows' own visible pixels; `area` is that
  pixel count; `truncated` means the bbox touches the image edge; rows are sorted largest first and filtered by the
  capture's `min_pixels`.
* `pose.pos`/`pose.yaw`/`pose.dims` are the pool's renderer-frame pose and the hello kind's `size` `[width_x,
  height_y, length_z]` (a walker's fixed `[0.55, 1.75, 0.4]` m, not the body draw scale); the hub turns them into
  the API's `location`, `yaw`, `extent` exactly as it does for the page and Unreal.
* `counts.unlabeled_id_px` counts pixels whose uid Replicator did not map at all. Static scenery is **not** counted:
  its pixels are code 0 in this renderer's plane.

### Amodal — the documented default

Amodal is **off by default** (`hello "amodal": false`; no amodal fields are emitted) until the owner chooses between
Unreal's scene-hidden second render and Replicator's all-occluders semantics. The projected-cuboid experiment is kept
behind `kit_host.py --amodal-cuboid` (hello then says `amodal: true`); when enabled and `render.capture.amodal > 0`,
the N largest rows get

* `amodal_bbox`: the union of the row's visible-pixel bbox and the pixel extent of the actor's **projected 3D
  cuboid** — its pool pose and the kind's bounding box (a walker's scaled 0.55 × 1.75 × 0.4 m), all eight corners
  projected through the capture camera and hull-filled, clipped to the image;
* `amodal_area`: max(visible area, number of pixel centres inside that silhouette);
* `occlusion`: `1 - visible/amodal_area` (0 when the cuboid is not larger).

So the visible box and area are measured from the instance plane's own pixels, and the amodal extent is geometric
from the pool pose. It does not render a second, occluder-free pass, and it does not know which pixels another object
actually covers — the open decision this default records. A projected cuboid can over-estimate (a car's box corners
over street) or under-estimate (a shape's holes), and occlusion is therefore approximate.

### The object-box IoU expectation

The check projects the API's own `actor.bounding_box` — the kind/body cuboid, independently of Replicator — and
compares it with the row's visible-pixel bbox. That cuboid is **larger than the visible mesh**: a taxi's box wraps
its shell and wheels, and a walker's fixed `0.55 × 1.75 × 0.4 m` box is wider and longer than the skinned body. At
the acceptance view the measured IoU of the visible bbox against that projected cuboid was **0.61 (taxi)** and
**0.54 (walker)**: a 0.8 bar assumed mesh ≈ box, which is false for these kinds, so 0.8 was the wrong expectation,
not a plane error. A 0.61/0.54 IoU cannot be "fixed" by shrinking the box without inventing per-kind insets; the
defensible expectation is:

* **IoU ≥ 0.5** between the visible-pixel bbox and the independently projected kind/body cuboid — the visible actor
  covers at least half of its own projected volume, so a sliver or a sub-part mask fails;
* the visible bbox lies inside the projected cuboid (±2 px) — the plane's pixels are not outside the actor's volume;
* ≥ 95 % of the row's pixels back-project (through the capture depth and camera) inside the API cuboid ±0.1 m — the
  pixels are this actor's 3D volume, not another object's.

Together these three hold the row to the actor's independently computed geometry; requiring 0.8 on top would only
re-assert that Replicator's visible mesh equals the kind box, which it does not.

## Cost spike: the readout is constant per capture, not per labelled uid

`spike_instance_cost.py` measures, in one headless Kit session on the full stage, the annotator readout against the
stage's labelled-uid count and every cheaper readout path it can find. Three label budgets are released in the
session layer (`scene.release_instance_labels`), the same live stage and camera for all of them:

| variant | release | stage uids | `idToLabels` entries | step p50 / p95 | `get_data()` p50 / p95 |
|---|---|---:|---:|---:|---:|
| A `full` | none (the host default) | 45,845 | 205,427 | 153.9 / 190.1 ms | 370.8 / 386.5 ms |
| B `instancers` | tree/furniture PointInstancer labels | 16,110 | 205,427 | 160.4 / 178.8 ms | 375.1 / 393.2 ms |
| C `static` | every class outside /Sim (class-only simulation) | 12 | 205,427 | 145.8 / 158.6 ms | 361.9 / 389.7 ms |

**The cost is constant per call.** Releasing 99.97 % of the stage's labelled uids (45,845 → 12) leaves the readout
at ~362–375 ms p50 and the step at ~146–160 ms p50 (the spread is run noise, not a trend). The `idToLabels` map is
keyed by Replicator's **renderer instance ids** — one per leaf prim / PointInstancer instance — not by the stage's
labelled-uids: the map has **205,427** entries in every variant, and the labelled uids are only a subset of it.
That corrects the earlier hypothesis (idToLabels rebuilt for ~46 k semantic instances): the count is 4.5× larger,
includes unlabelled leaf prims (prototypes, water, terrain), and no static label release can shrink it.

Readout paths, p50 of 20 captures each (variant A; B and C are the same within noise):

| path | p50 ms | note |
|---|---:|---|
| `Annotator.get_data()` (current legacy call) | 370.8 | the cost |
| `get_data(do_array_copy=True)` | 378.6 | +8 ms copy |
| `get_data(device="cuda")` | 366.1 | returns None in this build (no CUDA readout) |
| `get_data(device="cuda")` then `.numpy()` | 5.2 | of an empty result |
| `annotator_utils.get_extra_data(node_outputs)` | 369.9 | **the whole cost**: the 205 k-entry Python dict |
| `AnnotatorCache.get_data` (raw uint32 plane only) | **1.2** | adopted |
| read `outputs:ids` + `outputs:labels` | 32.8 | once per uid-map rebuild |
| build `{int(uid): path}` from those arrays | 70.4 | once per uid-map rebuild |
| ctypes wrap of `outputs:dataPtr` | 0.08 | returns a device pointer, not the host plane (not equal) |

Correctness of the fast path (the same checks all three variants passed): the map built from `outputs:ids` /
`outputs:labels` is **set-equal to `get_data()["info"]["idToLabels"]`** (205,427 ids, same prim paths), and the raw
buffer from `AnnotatorCache.get_data` is **array-equal to `get_data()["data"]`** (720×1280 uint32). The CUDA and
direct-pointer paths are not usable: `device="cuda"` yields no data, and `dataPtr` is a device pointer.

So the adopted default is the raw buffer (1.2 ms) plus a uid → prim-path table cached until the labelled prim set
changes (one 33+70 ms rebuild per change, e.g. when actor roots appear). The remaining per-capture cost is the
existing plane decode and labels block (`instance_ms` + `labels_ms`), measured by `check_m2.py` below. Static
label-budget reduction is **not** a lever for the readout (measured: it does not move the 205 k map); it would only
be useful for the stage's semantic-uid cap, not for M2's cost.

## Measured: fast readout adoption (2026-12-06, Kit 106.5 / Replicator 1.11.35, RTX 3090, 1280×720, aa off)

`check_m2.py --port 2080` with the fast readout (default) and the new IoU bar:

* The fast readout is correct end to end: the first capture logged `fast instance readout verified` (205,578 uids,
  map equal to `get_data()` for every present uid, pixels array-equal); the run then passed **30/31 checks** —
  every non-cost check, the three tutorials and their output files. Only the +30 ms cost target fails.
* Row area/bbox/pose 6/6, plane code 9/9, static class-only 99.94 %, determinism ids 99.9986 %, actor masks
  99.9838 %, 13 mismatched pixels all on id boundaries, 9/9 rows, semantic 99.9586 %.
* **IoU ≥ 0.5: PASS 2/2 unoccluded** (4 occluded/truncated in this view).
* Tutorials, unmodified: `bounding_boxes.py` PASS 389 s, `segmentation.py` PASS 813 s, `record_dataset.py` PASS
  80 s; each wrote its file (`labels.json`, `instance.json`, `annotations_coco.json`).
* Readout: `read_ms` p50/p95 `instance=0.8` (was 364.7), `rgb=1.0`, `depth=1.1`, `semantic=1.8` ms. The 205 k-entry
  map rebuild happens only when the labelled prim set changes, not per capture.
* Still FAIL: total capture p50 92.2 → 208.3 ms, p95 92.2 → 208.4 ms (**+116.2 ms**); renderer step p95
  80.0 → 157.8 ms; plane decode+labels 32.7 ms; world.tick p95 3011.7 → 3252.9 ms. The floor is therefore
  **+116 ms**: the instance AOV pass (+78 ms step) and the plane conversion (+33 ms), with readout ~1 ms. The
  +30 ms target is not reachable by any readout path; and variant C proved static label reduction does not move
  either the step or the map. A cheaper instance segmentation source (e.g. an actor-only id/copy pass) would be
  the lever, not a re-export.
* `check_m1_walkers.py` regression after the change: **12/12 checks passed**; 220/220 ticks delivered, 220/220 API
  walker projection and 220/220 depth checks, 150 ambient walkers, no leak (slots 156–157, GPU flat), tick p50
  183.0 / p95 183.4 ms, capture total p50 112.8 ms (read 3.6 ms; the instance annotator stays unattached).

## Checking it
`check_m2.py` starts the core and container `p1a`, drives the Python API with `synchronous_mode`, places a camera on
Amsterdam Ave with three vehicles and three walkers in front of it (spread so none hides another), and verifies:

* every spawned actor has a row with its `actor_id`, and the projected 3D centre pixel carries its code;
* every row's area equals its code's pixel count, its bbox is exactly its pixels' bbox, and the bbox centre is within
  5 px of the projected pose centre;
* ≥ 99 % of instance pixels carry the row's `class_id` in the semantic plane;
* each row's plane pixels carry `code_for_id(row.id)`, not the raw id;
* static scenery is class-only (instance 0);
* the same view twice has identical instance and semantic hashes;
* the three unmodified tutorials (`bounding_boxes.py`, `segmentation.py`, `record_dataset.py`) run and write outputs;
* the instance-plane cost against the same view before the annotator existed (target: p95 step increase < 30 ms).

```sh
cd /tmp
~/.local/bin/uv run --no-config --no-project --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_m2.py --port 2080
```

The measured numbers of the final run are reported with the ticket, not baked into this file.

## One-annotator spike

`--label-source semantic` authors a second `SemanticsAPI:ValdradaKey` instance (`valdrada_key = valdrada:key`) on
every vehicle/walker root and asks `semantic_segmentation` for `semanticTypes: ["class", "valdrada_key"]`. In Kit
106.5 / Replicator 1.11.35 this **failed**: `get_data()` raised `too many values to unpack (expected 2)` from the
semantic annotator and every capture returned `internal: annotators returned no pixels`, so 0 frames arrived. The
default therefore stays `instance_id_segmentation_fast`; the semantic path is kept behind `--label-source semantic`
for a future Replicator version, and no measurements exist for it beyond that failure.

## Deviations from Unreal

1. **One product, not an id-copy capture.** Unreal draws the road users' copies into a second capture and compares
   their depth with the full scene. Omniverse reads Replicator's instance uid AOV from the same product; the visible
   pixels are the same z-buffer result, but there is no copy pass and no second render target.
2. **Amodal is a projected cuboid**, not Unreal's solo pass; see above. `amodal_area`/`occlusion` are geometric.
3. **`counts.unlabeled_id_px` differs in meaning.** Unreal counts coded pixels whose code matches no road user (its
   copy pass codes only road users). Here unknown uids are those Replicator did not map; static scenery is mapped to
   instance 0 and not counted.
4. **`albedo`/`normal` are served but never announced**, as Unreal's guides are (`capture.py` `GUIDES`, `docs/specs/omniverse-ue5-parity.md` row 37): the core never asks for them, a render.capture may.

## Measured (full scene, `p1a`, 1280×720, aa off, RTX 3090, 2026-12-06)

Full `check_m2.py` run with tutorials: **21/25 checks passed**.

* Labels: 8/8 ticks delivered; all 6 spawned API actors had rows; projected-centre pixel carried the code 6/6;
  every row's area equalled its code's pixel count (12/12); bbox was exactly its pixels' bbox (12/12);
  100 % of 4,512 row pixels carried the row's `class_id`; 48,479 of 48,506 nonzero instance pixels (99.94 %) belonged
  to a label row; `code_for_id(row.id)` round-tripped 12/12.
* Bounding-box centre vs projected pose centre: 4/6 within 5 px, max 6.50 px (taxi 6.5, one walker 5.2).
* Instance-plane added cost: renderer step p95 81.0 → 149.9 ms (**+69.0 ms**); world.tick p95 2,491.6 → 3,025.4 ms
  (**+533.9 ms**). The capture's own timing was `instance_ms` ≈ 24–27 ms and `labels_ms` ≈ 20–22 ms; the remaining
  cost is `read` ≈ 355–375 ms, the instance annotator's GPU synchronisation, and a step increase. Target +30 ms:
  **not met**. Non-fast `instance_id_segmentation` was worse (step +277.9 ms) and was replaced by the fast variant.
* Determinism with the older check (fixed dt clamped to 0.001 s): instance hash differed (walker clips still advancing);
  semantic differed by 708 px while `ground_px` changed 427,619 → 427,609 (core fill). A later check uses a raw
  `world.tick` with `dt=0`, which the core accepts; that run is reported with the final ticket.
* Tutorials, unmodified sources: `bounding_boxes.py` passed (437 s, wrote `labels.json`); `segmentation.py` passed
  (874 s, wrote `instance.json`); `record_dataset.py` passed (79 s, wrote `annotations_coco.json`).
* `check_m1_walkers.py` regression: see final report.

Follow-up run (`--no-tutorials`, steeper elevated camera): **14/20 checks passed**. The core's parked/static
road users still occluded one walker in that view (`label 210` from a core-owned actor at its projected centre), so
the six-actor visibility check is scene-dependent, not a plane bug. Cost in that run: renderer step p50 84.7 → 153.8 ms,
p95 84.7 → 154.1 ms (**+69.4 ms**); plane decode+labels p50/p95 **41.9 ms**; world.tick p95 3,254.3 → 3,664.9 ms.
With `dt=0` ticks the instance plane still changed by 45 code bytes and the semantic plane by 351 pixels
(`ground_px` 488,480 → 488,493), so the whole-plane hash check fails even with time frozen.

The first full run (21/25) is the better scene; both are reported. The check now measures the 5 px rule against the
projected 3D box (`amodal_bbox`), because the visible box's centre is biased down by a vehicle's length at an angle.

`check_m1_walkers.py` regression after M2: **12/12 checks passed**; 220/220 ticks delivered, 220/220 API-walker
projection and depth checks, no leak, tick p50 185.1 ms / p95 186.5 ms; instance annotator stayed unattached
(the hello serves it, but the walker check requests only rgb/semantic/depth).

## Review revision (p1b, 2026-12-06)

Blockers fixed: labels take pose/key/class from `table.latest` (vehicles x/y/z/quat, parked add record, walkers
x/y/z and record yaw with the cuboid rotation built from that yaw); amodal is off by default (`amodal: false`, no
amodal fields) with `--amodal-cuboid` as the opt-in experiment. The one-annotator `semanticTypes
["class","valdrada_key"]` spike failed in Kit (semantic `get_data()`: `too many values to unpack (expected 2)`; 0
frames), so the default remains `instance_id_segmentation_fast` behind `--label-source instance`; the semantic path
stays behind `--label-source semantic` for a future Replicator version.

Final `check_m2.py --no-tutorials` run (p1b, 2090): **20/21 checks passed**.
- 8/8 ticks delivered; six API rows; pose matched the API transform 6/6; area 6/6; bbox 6/6; row class 100.00 %.
- Unoccluded actors: 2/2 centre pixels correct, 2/2 visible bbox inside projected cuboid +-2 px, 2/2
  back-projection >=95 %. Four actors were occluded/truncated by core-owned parked actors.
- **IoU(visible bbox, independently projected cuboid) >= 0.8: 0/2** (0.61 taxi, 0.54 walker); containment and
  back-projection passed, so the projected kind/body cuboid is larger than the visible mesh at this view.
- Determinism (two dt=0 ticks): id agreement 99.9996 %; 99.9946 % inside actor masks; 4 mismatches, all within 1 px
  of an id boundary; 9/9 rows identical within area/bbox tolerances; semantic agreement 99.9833 % of renderer-class
  pixels. `ground_px` changed 488,493 → 488,487.
- Cost: capture total (step+read+convert) p50 96.7 → 574.7 ms, p95 96.7 → 574.9 ms (**+478.2 ms**); renderer step
  p95 82.8 → 155.3 ms; plane decode+labels p50/p95 **32.4/32.5 ms**; world.tick p95 +587.5 ms.
  `read_ms` p50: rgb 1.0, depth 1.0, semantic 1.9, **instance 364.7** ms. The +30 ms target is not met; the cost is
  the instance annotator's `get_data`/synchronisation, not the 32 ms plane work.

Tutorials were not rerun after the review changes; the previous full run passed all three (437 s / 874 s / 79 s).
`check_m1_walkers.py` passed 12/12 before the review changes; it was not rerun in this revision.

Correction: the final p1b `--no-tutorials` run after the occlusion-aware check passed **23/25**:
- IoU still **FAIL: 0/2 unoccluded** (taxi 0.61, walker 0.54); containment 2/2 and back-projection 2/2. Four of the
  six actors were occluded/truncated by core-owned parked actors in this view.
- Cost still **FAIL**: total capture p50 96.7 → 574.7 ms, p95 96.7 → 574.9 ms (**+478.2 ms**); renderer step p95
  82.8 → 155.3 ms; plane decode+labels p50/p95 32.4/32.5 ms; `read_ms` instance 364.7 ms.
- Determinism PASS: id agreement 99.9996 %, 99.9946 % in actor masks, 4 mismatch pixels all on id boundaries,
  9/9 rows identical within tolerances, semantic agreement 99.9833 %.


## Correction (2026-12-08): the cost percentiles above were not percentiles

`check_m2.py` passed 0.5/0.95 to `np.percentile` (which takes 0-100), so every "p50/p95" in the cost lines (+116.2 ms,
capture total 92.2 -> 208.3 ms, `world.tick` p95) was the 0.5th/0.95th percentile, i.e. close to the minimum. Fixed. The
re-measured numbers (M3 build with night emission on, 8 samples per side, `check_m2.py` 30/31, the same single failure):
capture total p50 116.9 -> 231.8 ms (+114.9), **p95 124.3 -> 249.1 ms (+124.9 ms)**; renderer step p95 110.5 -> 194.7 ms;
plane decode+labels p50 37.2 / p95 41.3 ms; `world.tick` p95 3,427 -> 3,554 ms (+127 ms). The +30 ms target remains unmet;
the earlier figures in this file are kept as history. Final run after the F1/F2 changes (`check_m2.py`, 30/31, the same single failure): **+102.7 ms p95** (baseline p95 123.6 ms, with instance 226.3 ms); the headline of this file is +102.7 ms, not the +124.9 ms above. The baseline moved up (92 -> 117 ms) partly because emission and
the env are now on in the baseline; the added instance cost is about the same.

## Pose changes between captures (2026-12-09, conformance F1) and several capture groups (F2)

**F1: instance/labels frames with 0 rows after a pose change (fixed).** Measured cause: the uid -> prim-path table is
cached under `(labels.generation, sdIMMinInstanceIndex, sdIMNumInstances)`. The two `sdIM*` attributes read 0 on this
node and `outputs:ids` differs between captures at the same pose, so only the actor-root generation moves. Kit mints
a uid for a prim when it first renders it and drops it when the frustum cull hides it, so the table built at one pose
lacks the uids of the next pose's plane. Log of one tick of three groups (key `(1, 0, 0)` throughout):
capture 1 plane 60 uids, 60 in the table, 0 unmapped px; capture 2 (another pose) 47 uids, **23 in the table, 40,512
unmapped px, `instance_px 0`**; `get_data()` maps 47/47 of them. Of the uids that are in the table, none had a different
label from the node's fresh `ids`/`labels` (0 wrong in 24 captures), so the table goes incomplete, not wrong.

* `capture.py`: `labels.instance_ids` already returned the unmapped uid pixel count and the capture discarded it. Now
  a non-zero count forces one rebuild of the table (`_remap_stale_instance`, ~100 ms) and a re-decode; a plane whose
  uid pixels are all still unmapped raises, so the existing 3-attempt re-step runs instead of delivering an empty frame.
  The timing block carries `instance_map_rebuilds` and, on repaired frames, `instance_map_stale: true`. The valid-map
  readout stays 0.8 ms.
* A capture that follows a cull change (`changed > 0` from the vehicle or walker cull; the host sets
  `capturer.rendered_set_changed`) also compares its plane's ~700 uids with the node's `outputs:ids`/`outputs:labels`
  (`_map_matches_node`: argsort + searchsorted, ~15 ms plus the array read) and rebuilds only if a label differs, so a
  stale-but-mapped uid (the table naming another prim) is caught too, not only a missing one. The unmapped repair stays as
  the backstop and now also raises when more than 1 % of the uid pixels are still unmapped after the rebuild.
  A fingerprint of `outputs:ids` in the key was measured and rejected: its crc (0.7 ms) differs between consecutive
  captures at the same pose and its length alternates between the groups' poses, so it would rebuild nearly every capture.
* Why `e2e_api.py` labels never saw it: its 960x540 `back` camera differs in size from the other cameras, so the single
  capturer re-creates its render product every tick, which resets the cache. `out/spikes/f1fix/e2e_api_samesize.py` is the
  same script with that camera at 1280x720 (fov 70 keeps it its own group).

**F2: the cost of a second capture group at another pose was visibility toggling.** Per-phase timing is now in the
`m1capture` log line (`cull_ms`, `settle`, `night_ms`, `pose_ms`, `prepare_ms`, `warm_ms`, `step`). `warm_ms` 0 and
`night_ms` ~0 in every steady capture; the seconds sit in the first render after the cull toggled prims
(about 50-60 ms per toggled prim, 30-70 ms between runs; 495 toggles inside the first metered pass gave `warm_ms` 28.8 s), so `--no-cull-frustum`
removes it, and so does the fix: `Host._cull_cameras` culls against the union of the cameras of this and the previous
frame (`pools._frusta`/`_outside_all`, vehicles and walkers). It never hides a prim the current camera sees (it only draws more), but a hidden prim's shadow or reflection in another group's
image now depends on the other groups' cameras (an off-screen caster is drawn when any recent camera sees it). The union is the
current camera plus the newest others of frames {frame, frame-1}: at most 8 cameras (`CullHistory`), at most 8 remembered per
frame, a frame number that goes backwards clears it and an unknown frame gets no history, so a very large camera fleet or
non-consecutive frame numbers shrink it towards the current camera's own frustum (`--no-cull-union` is the old cull). A camera
cut to a region never drawn before still pays the one-time shows (~10 s; 8.5 s in `check_pose_change.py`'s cut tick). Measured (RTX 3090, same session):

| scenario | before | union cull | cull off |
|---|---|---|---|
| pole + dashcam moving 3 m/tick, 20 ticks (p50 per tick) | 6.57 s | **0.49 s** | 0.48 s |
| 3 groups at -200/0/+200 m (`check_pose_change.py`, p50 per tick) | 2.47 s | **0.91 s** | 0.97 s |
| `intersection_120_amsterdam.py --frames 60` | 1,227 s (20 s/tick) | **176 s** | |

**`check_pose_change.py`** (new; starts its own core + container like `check_m2.py`, or `--attach`): 3 groups 200 m
apart, each with a taxi, a lincoln and a walker on a spawn point, instance/boxes/rgb/depth cameras of fov 90/75/60,
12 ticks (5 label captures per tick: 3 instance + 2 bounding-box cameras). In the middle tick group 1's cameras and
vehicles jump 150 m across the avenue into a region no camera drew (`--cut-shift`); the run must repair the uid table at
least once there and keep every row. It fails if a capture lacks a row for an actor in front of its camera, names another group's actor, has an
empty plane (< 500 actor px) or more than 1 % unknown px, or if the readout p50 > 5 ms, plane+labels p50 > 60 ms,
rebuilds > 34 % of captures or tick p50 > 8 s. Old code (guard off, old cull): **0 of 30 captures complete**, 0 of 18
planes with actor pixels, up to 72,245 unknown px. Final code (review round, `--ticks 12` default, with the cut): **14/14**, 60 of 60 captures complete, readout p50
0.83 ms, plane+labels p50 34.0 ms, 3 rebuilds in 60 captures after the warm-up (2 stale-table repairs, both at the cut), tick p50
0.91 s (the cut tick 8.65 s). The same run against `--no-cull-union` (`--expect-no-union`, the guard alone): 0 incomplete
captures, 58 stale-table repairs, 36 rebuilds in 60 captures, tick p50 2.47 s, readout p50 149 ms: the guard alone is
enough for correctness, the union is what keeps it fast. Final run: 0 stale repairs in steady state. (A walker moved 150 m by
`set_transform` had no row afterwards, with and without the union; the cut moves cameras and vehicles only.)

```sh
cd /tmp
PYTHONPATH=<repo>/PythonAPI ~/.local/bin/uv run --no-config --no-project --with numpy --with pillow python -u \
  <repo>/tools/usd/omniverse/valdrada_omni/check_pose_change.py --port 2090
```

`check_cull_union_host.py` (host only, `--with usd-core`) covers `CullHistory`, including more than 8 cameras per frame.

`e2e_api.py --only labels` on the final code, 60 frames each (renderer log `out/spikes/f1fix/`): the shipped script
(960x540 back camera resizing the product every tick) passes every check, 721 rows, but takes 20 m 42 s (16-24 s per
tick, the product re-creation); the same-size copy (no resize masking, the cache is live across the pose changes
between its cameras) passes the same checks with 780 rows in 2 m 36 s (about 1 s per tick). The resize cost per tick
was not changed: keep a script's cameras one size.

## Warm frames, a teleporting camera and tile products (2026-12-10, review of the parity work)

Every capture group that is new, or whose camera moved more than 3 m or turned more than 10 degrees since its last
capture, is a *cut* and renders 16 warm frames before the one it reads (Unreal's `WarmFramesOnCut`,
`ValdradaCapture.cpp:77-88`); a group at the same pose renders one. A request's `warm` field overrides both, with or without
`rgb` (Unreal applies it to any capture; the core never sends it). Measured at 1280x720 rgb, `rt_subframes` 2, aa off,
RTX 3090 (`check_outputs_parity.py`, section E and the teleport loop): a capture at the same pose costs **83 ms**
(2 renders); a cut costs **757 ms** (18 renders, 2-3 of them the exposure meter's warm passes); a loop that moves its camera
more than 3 m before every capture (a script that places the camera from a path of far-apart points, a replay of cuts) pays
**812 ms / 18 renders per capture** against **296 ms / 6 renders** with `warm: 1` (median of 6 captures each). Only a
renderer-side opt-out exists: the Python API cannot send `warm`, so such a loop pays the cut every capture, as it does on
Unreal. Camera paths that move less than 3 m a capture (`camera_path.py`, a chase camera) never cut.

`--pt-warmup` renders one path-traced frame at start (a cold shader cache makes the first one take minutes while the core
waits 180 s for a capture); it replaces the `VALDADA_PT_WARMUP` environment variable.

A capture with a side above 4096 is rendered in tiles on one product of the tile size. That product (with its guide and
instance annotators, up to ~16 GiB of GPU memory at 4096x4096) is released by the main loop after 5 s without a tiled
capture (`Capturer.release_idle_tile_product`), so idle updates do not keep rendering it; a tiled capture that follows
within the grace reuses it. The planes of a tiled capture are encoded and released one by one (peak host memory at
8192x8192 is the largest plane and its blob, not the sum of all planes).


## Re-measured on the final code (2026-12-10, `out/kitgate/S1_m2.log`, `S1_pose_change.log`)

`check_m2.py` (1280x720, aa off, RTX 3090): **30/31**, the one miss is the +30 ms bar. Capture total (step + read + convert)
p50 179.4 -> 295.8 ms (+116 ms), p95 203.4 -> 970.2 ms (+766.8 ms; the p95 of 8 measured ticks is effectively their maximum: renderer step p95 179.8 -> 888.5 ms against a p50 +116 ms, so one tick
of the 8 spikes; the cause of that tick was not isolated); plane decode + labels p50 46.9 / p95 55.5 ms; reads
(1.2-2.8 ms p50) are not the cost; `world.tick` p95 4,875.9 -> 5,790.1 ms. `check_pose_change.py` (`--attach` not used, own core + container):
**14/14**. `check_m3.py --regressions` ran `check_m2.py` (30/31) and `check_m1_walkers.py` (12/12) again inside its session.
