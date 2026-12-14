---
title: Instance segmentation and object labels
kind: feature
---

# Instance segmentation and object labels

`sensor.camera.instance_segmentation` returns an RGBA image in which each vehicle and pedestrian has its own colour code,
plus a list of label rows (one per visible object: id, class, box, pixel count and pose). The Omniverse renderer
builds both from one capture; `sim/api/bridge.js` adds the `actor_id` of API-spawned actors; `InstanceSegmentationImage`
in `spatialtwin` decodes the codes and builds the masks.

```mermaid
flowchart LR
  ANN["Replicator annotator<br/>instance_id_segmentation_fast<br/>one uid per pixel"] --> MAP["valdrada_omni/labels.py<br/>uid to label id, by the actor<br/>root prim's valdrada:key"]
  MAP --> ENC["plane: code = id x 3,635,641 mod 2^24<br/>instance_rgba8"]
  MAP --> ROWS["rows: id, class, key, bbox,<br/>area, truncated, pose"]
  ENC --> RES["render.result"]
  ROWS --> RES
  RES --> BR["sim/api/bridge.js labelsOut()<br/>key api + id to actor_id<br/>pose to location, yaw, extent"]
  BR --> PY["InstanceSegmentationImage<br/>instance_ids(), mask(), labels"]
```

![The rgb frame and its decoded instance plane from the M2 tutorial dataset run](/img/feat/instance-segmentation-pair.jpg)

*`PythonAPI/examples/tutorials/record_dataset.py`, run unmodified by `check_m2.py` against the Omniverse M2 stage
(frame 124, 1280 × 720). Left: the RGB capture. Right: the instance plane decoded and coloured per id; black is code 0
(scenery and everything that has no instance id). The truck at the top, the three cars and the pedestrians each have one
colour. The colours are arbitrary.*

## The instance plane

| Property | Value |
|---|---|
| Format | `instance_rgba8`: `code = r + g·256 + b·65536`, alpha 255; row-major, top row first |
| Encode (renderer) | `code = id × 3,635,641 mod 2^24` |
| Decode (Python) | `id = code × 5,029,001 mod 2^24` |
| Zero | no instance: sky, static scenery, trains |
| Python type | `InstanceSegmentationImage`, a subclass of `BoundingBoxes` |
| Methods | `instance_ids()` returns `(H, W)` uint32; `mask(label_or_id)` returns `(H, W)` bool; `save_to_disk(path, labels=True)` writes the code image as PNG and the labels as JSON |

The two multipliers are inverses modulo 2²⁴ (`3,635,641 × 5,029,001 ≡ 1`), so every id below 16,777,216 round-trips. The
multiplication scatters consecutive ids across the colour channels. The constants are in
`PythonAPI/spatialtwin/sensor_data.py` (`ID_MUL`, `ID_INV`); the arithmetic is in [Instance codes](/reference/instance-codes).
The product of a 24-bit code and the 24-bit inverse does not fit in uint32, so `instance_ids()` multiplies in uint64.

## Label rows

| Field | Type | Meaning |
|---|---|---|
| `id` | int | the instance id; the plane holds its code. Allocated 1, 2, 3, … in first-seen order for the renderer session |
| `class_id`, `class_name` | int, str | semantic class (`car`, `bus`, `truck`, `pedestrian`, …) |
| `actor_id` | int | the actor id you got from `spawn_actor`; 0 for the core's own traffic and walkers |
| `bbox` | `[x, y, w, h]` | box around the visible pixels, top-left origin |
| `area` | int | number of visible pixels of the object |
| `truncated` | bool | the box touches an image border |
| `amodal_bbox`, `occlusion` | `[x, y, w, h]`, float, or `None` | only when the renderer was started with `--amodal-cuboid` |
| `location` | `Location` or `None` | the actor's position, in API coordinates |
| `yaw` | float or `None` | heading in degrees, same convention as `Rotation.yaw` |
| `extent` | `Vector3D` or `None` | half sizes: x along the heading, y across, z up |

The renderer sorts rows by `area`, largest first, and drops objects under the capture's `min_pixels` (default 30).
`BoundingBoxes.filter(classes, min_area, actors_only)` filters on the client; `classes` matches names, not ids.

## Ids, keys and actors

The renderer gives each actor root prim a key and allocates label ids by key for the whole session, so a key that
reappears keeps its id.

| Actor | Key | `actor_id` in the row |
|---|---|---|
| Vehicle you spawned (id below 1,000,000) | `veh:<kind>:api<id>` | the id you got |
| Vehicle the core spawned | `veh:<kind>:<id>` | 0 |
| Walker you spawned | `ped:api<id>` | the id you got |
| Walker the core spawned | `ped:<id>` | 0 |

`bridge.js` takes `actor_id` from the `api<id>` suffix and only if that actor still exists. Do not index the plane with
`actor_id`: the plane holds `id`.

## What has an instance id

On Omniverse an instance is an actor root: `/Sim/Vehicles/*` and `/Sim/Walkers/*`. A pixel on a wheel or any other
child prim carries its vehicle's id. `labels.py` writes code 0 for every other pixel: buildings, roads, trees,
furniture, sky and trains. Those have a class on the semantic plane
([Semantic segmentation](/features/semantic-segmentation)) and no row here. A parked car that belongs to the static
export is drawn and has class labels but code 0 and no row. A missing row is therefore not necessarily a missed detection.

## Mask one object

```python
latest = {}
cam = world.spawn_actor(lib.find("sensor.camera.instance_segmentation"), pose)
cam.listen(lambda data: latest.update(inst=data))
for _ in range(20):
    world.tick()

inst = latest["inst"]
users = inst.filter(classes=("car", "truck", "pedestrian"), min_area=200)
for label in sorted(users, key=lambda l: -l.area)[:3]:
    mask = inst.mask(label)                 # True on the object's visible pixels
    print(label.id, label.class_name, label.actor_id, int(mask.sum()), label.truncated)
```

`mask(label)` compares the decoded plane with the row's `id`. Pixels of another object in front are not in the mask.

![A 4× crop of the rgb frame and the decoded ids](/img/feat/instance-segmentation-zoom.jpg)

*Frame 124 cropped around the truck and the cars, enlarged 4×. The right panel prints each id at the object's centroid:
212 is the truck, 1, 2 and 3 are the cars, 399, 400 and 401 are pedestrians. The thin dark gaps in the car masks are
pixels that another object covers.*

## Decode the plane yourself

```python
import numpy as np

a = np.frombuffer(inst.raw_data, dtype=np.uint8).reshape(inst.height, inst.width, 4).astype(np.uint64)
code = a[..., 0] | (a[..., 1] << 8) | (a[..., 2] << 16)
ids = (code * 5029001) % (1 << 24)
print(ids.max(), np.unique(ids)[:10])
```

Do the shifts and the multiply in 64 bits: in uint32 the product wraps and gives plausible but wrong ids. A raw PNG of
the plane looks nearly black because the codes of small ids are small; it is not empty.

## Join labels to actors

```python
by_actor = {l.actor_id: l for l in inst.labels if l.actor_id}
for actor in world.get_actors().filter("vehicle.*"):
    label = by_actor.get(actor.id)
    if label:
        print("saw my actor", actor.id, "as label", label.id, "area", label.area)
```

The rows describe the captured frame: an actor spawned after it or destroyed before it has no row.

## Instance camera or bounding-box camera

`sensor.camera.instance_segmentation` returns the plane and the rows. `sensor.camera.bounding_boxes` returns the same
rows without the plane, so it skips the plane's conversion and transfer. Both use `min_pixels` and the same amodal
setting. See [Bounding boxes](/features/bounding-boxes).

## Other ways to reach the feature

- **Python API:** `sensor.camera.instance_segmentation`; `InstanceSegmentationImage` and `ObjectLabel`
  ([Python API: Sensors](/reference/python-api/sensors)).
- **Render protocol:** request `instance` and/or `labels`. The `render.result` carries the `instance_rgba8` blob and a
  `labels` object with `instances`, `camera`, `classes`, `instance_encoding` and `counts` (`instances`,
  `unlabeled_id_px`) ([Render protocol](/reference/render-protocol)).
- **Renderer options** (`kit_host.py`): `--label-source` (`instance` default, `semantic` experimental),
  `--instance-readout` (`fast` default, `legacy`), `--instance-label-budget` (`full` default, `instancers`, `static`),
  `--amodal-cuboid`. The encoding has no option ([Omniverse client](/reference/omniverse-client)).

## Debugging

| Symptom | Where to look | Cause |
|---|---|---|
| The plane is all 0 | `outputs` in the hello; renderer log; `counts.unlabeled_id_px` | no actor in view, or the renderer does not announce `instance` |
| The plane decodes to nonsense ids | the decode width | 32-bit multiply, or alpha included in the code |
| `actor_id` is 0 for a car you can see | the row's key | the car belongs to the core's own traffic |
| A spawned actor has no row | `min_pixels`, the capture frame, the actor's lifetime | fewer than `min_pixels` visible pixels, out of view, or not yet in the renderer's pool |
| The box includes pixels outside the mask | `area`, `bbox`, `mask(label).sum()` | the box covers the extent of the visible pixels; an occluder in the middle leaves a gap |
| Instance readback is slow | `instance_ms`, `read_ms_by.instance` in the timing | `--instance-readout legacy` rebuilds a stage-wide dictionary on every capture; the default `fast` does not |
| `needs_renderer` | `outputs` and `available` in the timing | no attached renderer announces `instance` or `labels` |

The renderer log line `capture : instance_id_segmentation_fast attached to ...` confirms the label path.
`counts.unlabeled_id_px` counts pixels whose Replicator uid has no entry in the uid table. Static scenery is not
counted: it is written as 0 on purpose. The renderer caches the uid table between captures. Kit assigns uids to prims as they come into view, so the cache can
lack a uid that appears in the plane. The renderer then logs `stale uid table`, rebuilds the table (about 100 ms), and
re-steps the frame if more than 1 % of the uid pixels are still unmapped, so this path does not deliver an empty frame.

## Limits

| Capability | Omniverse |
|---|---|
| `instance` plane and `labels` rows | yes |
| Scope | `/Sim/Vehicles/*` and `/Sim/Walkers/*`; no static scenery, no trains |
| Amodal box and occlusion | off; with `--amodal-cuboid` the box is the union of the visible box and the projected 3D cuboid, a geometric estimate and not a second render |
| Pose in rows | the actor's pose from the renderer's pool |
| Ids per session | 16,777,215 (24 bits) |

| Setting | Default |
|---|---|
| `min_pixels` | 30, applied in the renderer |
| First label id | 1 |
| `actor_id` for the core's own actors | 0 |
| Amodal | off (`amodal: false` in the hello) |

## Related

- [How to decode segmentation planes](/how-to/decode-segmentation): the code and mask workflow.
- [How to get bounding boxes](/how-to/get-bounding-boxes): the label fields and exports.
- [Instance codes](/reference/instance-codes): the arithmetic and the pixel packing.
- [Python API: Sensors](/reference/python-api/sensors): `InstanceSegmentationImage` and `ObjectLabel`.
- [Semantic segmentation](/features/semantic-segmentation): the class plane of the same capture.
- [Bounding boxes](/features/bounding-boxes): visible, amodal and 3D boxes.
- [Measurements](/reference/measurements): instance readback and M2 costs.
