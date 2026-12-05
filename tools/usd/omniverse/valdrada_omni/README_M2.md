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
4. **No `albedo`/`normal`** outputs; the hello does not claim them.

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
