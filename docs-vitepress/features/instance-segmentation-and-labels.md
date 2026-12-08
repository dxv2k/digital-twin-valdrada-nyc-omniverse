---
title: Instance segmentation and object labels
kind: feature
---

# Instance segmentation and object labels

`sensor.camera.instance_segmentation` answers two questions about the same pixels: **which object** is here, and **what
are that object's fields**. The image plane is an `instance_rgba8` encoding: the low 24 bits of `(r, g, b)` are an
instance code, and a code of 0 means background or a stuff class. Beside the plane, the capture carries a `labels`
block: one row per labelled object with its id, class, `actor_id`, visible box, area, truncation flag and, when known,
3D pose. The plane and the rows are two views of the same object set; the id to join them is the row's `id`.

::: warning Known bug: empty instance/labels after a camera pose change (Omniverse)
On the Omniverse backend, a capture taken at a camera pose different from the previous capture's can return **0 label
rows and an all-zero instance plane**, with no error (`world.tick()` returns normally). It reproduces with one camera
group moving between captures and in a shipped example (`intersection_120_amsterdam.py`: 11 of 15 saved frames had no
objects and black instance PNGs); the renderer reports every pixel of the plane as unmapped. The cause is under
investigation (the uid-to-prim table cache goes stale when the frustum cull renumbers instances), tracked as F1 in
`tools/usd/omniverse/valdrada_omni/README_conformance.md`. Until the fix lands, keep one camera pose per tick and check
`instance_ids().max()` or `len(image.labels)` before trusting a frame.
:::

![The rgb frame and its decoded instance plane from the M2 tutorial dataset run](/img/feat/instance-segmentation-pair.jpg)

*Two real outputs of `PythonAPI/examples/tutorials/record_dataset.py`, run unmodified by `check_m2.py` against the
Omniverse M2 stage (frame 124, 1280 × 720). Left: the RGB capture. Right: the same frame's instance plane decoded and
coloured per id; black is background and every stuff class. Look at the truck at the top, the three cars around the
intersection and the pedestrians: each object has one colour, and the plane's silhouettes sit exactly on the RGB
objects. The colours are arbitrary labels, not a class palette.*

## General features

### The instance plane

| Property | Value |
|---|---|
| Format | `instance_rgba8`: `code = r + g·256 + b·65536`, alpha 255 |
| Code | `code = id × 3,635,641 mod 2^24` |
| Id | `id = code × 5,029,001 mod 2^24` |
| Zero | background or a stuff class; no object is assigned id 0 |
| Layout | Row-major, top to bottom; the capture's `width × height` |
| Python type | `InstanceSegmentationImage`; inherits `BoundingBoxes` |
| Methods | `instance_ids()` → `(H, W) uint32`; `mask(label_or_id)` → `(H, W) bool`; `save_to_disk(path, labels=True)` |

The two multipliers are inverses modulo 2²⁴ (`3,635,641 × 5,029,001 ≡ 1`), so every id below 16,777,216 round-trips.
Both multipliers are odd, and the scramble prevents neighbouring ids from differing in one channel only. The algebra
and the pixel packing are in [Instance codes](/reference/instance-codes).

`instance_ids()` decodes in uint64 because the product of a 24-bit code and a 24-bit inverse exceeds uint32 even
though it fits a JavaScript double. In a fixed-width language, decode in 64 bits.

![The instance code, its pixel packing, and the label join](/diagrams/feat-instance-segmentation.svg)

*The encode/decode pair and the two id spaces. The plane carries a scrambled label id; the label row carries that id
plus the API `actor_id` parsed from the key. Decode in 64 bits: the multiply overflows a uint32 even though it fits a
JavaScript double.*

### The label rows

| Field | Type | Meaning |
|---|---|---|
| **`id`** | int | The instance id whose code the plane carries. Session-sequential, starting at 1 |
| **`class_id`** | int | Semantic class id (0–36) |
| **`class_name`** | string | Semantic class name |
| **`actor_id`** | int | The API actor id, or 0 for the city's own actor. Parsed from the key's `api<id>` suffix |
| **`bbox`** | `[x, y, w, h]` | Visible-pixel box, top-left origin |
| **`area`** | int | Number of visible pixels in the box's object |
| **`truncated`** | bool | The visible box touches an image border |
| **`amodal_bbox`** | `[x, y, w, h]` or `None` | Whole-object box when the capture measured it |
| **`occlusion`** | float or `None` | `1 − visible_area / amodal_area` when measured |
| **`location`** | `Location` or `None` | Ground point under the object's centre |
| **`yaw`** | float or `None` | Heading, degrees counter-clockwise from east |
| **`extent`** | `Vector3D` or `None` | Half sizes; x along the heading, y across, z up |

Rows are sorted largest first by the renderer and filtered by the capture's `min_pixels` (default 30). The filter is a
threshold, not a deletion: the object still exists in the world and may appear in another frame. `BoundingBoxes.filter()`
adds a client-side `classes` set, `min_area` and `actors_only`; it matches class names, not ids.

### Session label ids and keys

Label ids are allocated sequentially in first-seen order and kept for the renderer session, keyed by a stable string.
A key that reappears keeps its id; a new key gets the next id.

| Actor | Key | Plane code |
|---|---|---|
| API vehicle (id &lt; 1,000,000) | `veh:<kind>:api<id>` | `label × 3,635,641 mod 2^24` |
| Core vehicle | `veh:<kind>:<id>` | same |
| API walker | `ped:api<id>` | same |
| Core walker | `ped:<id>` | same |

The API id is preserved in the key so a label can name the actor you spawned; `actor_id` is not the plane's id. A
label row for a city vehicle has `actor_id = 0` even though its `id` is a positive instance id. Do not index the plane
with `actor_id`.

The id space is 24 bits: at most 16,777,215 objects per renderer session. The browser's perception pass only assigns ids
to objects within its 600 m id radius; objects farther out are drawn but carry code 0. A dataset that needs an object
beyond that radius needs a closer camera, not a higher id.

### What is an instance

An instance is a thing the renderer labels, not every pixel of geometry:

| Backend | Instance scope |
|---|---|
| Browser three.js | every drawn thing within the 600 m radius: vehicles, walkers, furniture, signals, trees, buildings, rooftop clutter |
| Unreal 5 | road users (vehicles, buses, trucks, bicycles, pedestrians) that the id material draws; label rows carry the vehicle's or walker's key |
| Omniverse Kit | actor-pool roots: `/Sim/Vehicles/*` and `/Sim/Walkers/*`. Static scenery (roads, buildings, terrain, furniture) is class-only and arrives as code 0; trains are not drawn |

A `building` row and a `car` row are both possible on the browser because `building` is a thing in the class table; on
Omniverse, only the actor pools get instance ids. That difference is the main reason an instance dataset is not
portable between backends without checking the scope.

## Notable options

### Mask one object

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

`mask(label)` decodes the plane and compares it with the row's `id`. A pixel that belongs to another object in front of
this one is not in the mask, which is the point of a visible-pixel segmentation.

![A 4× crop of the rgb frame and the decoded ids](/img/feat/instance-segmentation-zoom.jpg)

*The same frame 124, cropped around the truck and the cars and enlarged 4×. The right panel is the decoded plane with
the ids printed at each object's centroid: 212 is the truck, 1/2/3 are the three cars, and 399/400/401 are pedestrians.
The masks sit on the RGB objects, and the thin dark gaps inside the car masks are pixels another object occludes, not
decode errors. Use this to check the mapping before trusting a mask count; small pedestrian masks are only a few pixels
wide even at 4×.*

### Decode the plane yourself

```python
import numpy as np

a = np.frombuffer(inst.raw_data, dtype=np.uint8).reshape(inst.height, inst.width, 4).astype(np.uint64)
code = a[..., 0] | (a[..., 1] << 8) | (a[..., 2] << 16)
ids = (code * 5029001) % (1 << 24)
print(ids.max(), np.unique(ids)[:10])
```

The shifts and the multiply must happen in 64 bits; uint32 wraps and produces plausible-looking wrong ids. The plane's
code is not the id and the raw PNG is not a segmentation image until it is decoded.

### Join labels to actors

```python
by_actor = {l.actor_id: l for l in inst.labels if l.actor_id}
for actor in world.get_actors().filter("vehicle.*"):
    label = by_actor.get(actor.id)
    if label:
        print("saw my actor", actor.id, "as label", label.id, "area", label.area)
```

A vehicle spawned after the capture is not in the capture; a vehicle destroyed before it is not either. The labels block
is a snapshot of the capture's frame, not a live query.

### Instance camera versus bounding-box camera

`sensor.camera.instance_segmentation` returns the plane plus labels and costs one capture at the pose. If you only need
the rows, `sensor.camera.bounding_boxes` returns the labels without a plane and without the instance readback. Both use
the same label rows, the same `min_pixels` and the same `amodal` semantics; the difference is the plane and the cost.
See [Bounding boxes](/features/bounding-boxes).

## Other ways to reach the same feature

- **Python API:** `sensor.camera.instance_segmentation`; `InstanceSegmentationImage.instance_ids()`, `mask()`,
  `labels`, `filter()`, `save_to_disk(path, labels=...)`; `ObjectLabel` fields. See
  [Python API: Sensors](/reference/python-api/sensors).
- **Render protocol:** request `instance` and/or `labels`. The result carries the `instance_rgba8` blob and a `labels`
  object with `instances`, `camera`, `classes`, `instance_encoding` and `counts` (`instances`, `unlabeled_id_px`). See
  [Render protocol](/reference/render-protocol).
- **Command line / environment:** there is no flag that changes the encoding. Omniverse's label source is a renderer
  option (`--label-source`, `--instance-readout`, `--instance-label-budget`), not an API attribute; see
  [Omniverse client](/reference/omniverse-client).

## Debugging

| Symptom | What to read | Likely cause |
|---|---|---|
| The plane is all 0 | the hello's `outputs`, the renderer log, `counts.unlabeled_id_px` | The renderer serves no instance plane, or the scene has no labelled actors in view |
| The plane decodes to nonsense ids | the raw bytes, the decode width | A 32-bit multiply overflowed, or the plane is RGBA with alpha included |
| A label's `bbox` has pixels outside its mask | `area`, `bbox`, `mask(label).sum()` | The box bounds visible pixels; the object's own pixels may be split by an occluder, and the box includes the gap |
| `actor_id` is 0 for a car you can see | the key in the renderer labels | It is the city's own vehicle, not an API actor |
| A spawned actor has no row | `min_pixels`, the capture frame, the actor's lifetime | The object is below the threshold, outside the view, or not in the pool the renderer labels |
| Instance readback is slow | timing `instance_ms`, `read_ms_by.instance` | Omniverse's `instance_id_segmentation_fast` readout; `--instance-readout legacy` is slower |
| `needs_renderer` | `outputs` and `available` in the timing | The chosen renderer does not announce `instance`/`labels` |

The Omniverse M2 log line `capture : instance_id_segmentation_fast attached to ...` confirms the label path. The
`counts.unlabeled_id_px` field counts pixels whose Replicator uid had no mapping at all; static scenery is not counted
there because this renderer writes code 0 for it.

## Limits and availability

| Capability | Browser three.js | Unreal 5 | Omniverse Kit |
|---|---|---|---|
| `instance` plane | yes | yes, with the id material | yes, since M2 |
| `labels` rows | yes | yes, with the id material | yes, since M2 |
| Scope | every drawn thing within 600 m | road users | actor-pool roots; static scenery code 0; no trains |
| Amodal / occlusion | full-silhouette pass; limited class set | scene hidden; other road users still occlude | off by default; projected-cuboid opt-in |
| 3D pose in rows | browser objects | road users | actor-pool poses |
| Encoding | code/id bijection | same constants | same constants |
| Max objects per session | 16,777,215 | 16,777,215 | 16,777,215 |

::: warning The code is not the id
A raw PNG is nearly black because the codes are small; it is not an empty plane. Decode with the inverse before
colouring or comparing with `id`. A 32-bit decode wraps.
:::

::: warning Label scope is not the image
Omniverse's instance plane holds actor-pool objects only. A parked car that belongs to the static export is drawn but
has code 0 and no row. Unreal's labels cover road users, not buildings or furniture. The browser is the only backend
that labels every drawn thing. Check scope before treating a missing row as a detector miss.
:::

::: warning Amodal is not on by default on Omniverse
The hello announces `amodal: false`; `amodal_bbox` and `occlusion` stay `None`. The projected-cuboid experiment behind
`--amodal-cuboid` is geometric and approximate, not a second occluder-free render.
:::

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| Encoding | `id × 3,635,641 mod 2^24` | decode `× 5,029,001 mod 2^24` |
| Pixel packing | `r + g·256 + b·65536` | alpha 255 |
| `min_pixels` | `30` | renderer-side threshold |
| First label id | `1` | session-sequential, first-seen |
| Id scope | one renderer session | key-stable |
| Id capacity | 16,777,215 | 24 bits |
| `actor_id` | `0` for city actors | parsed from `api<id>` |
| Browser id radius | 600 m | farther things have no id |
| Omniverse amodal | `false` | `--amodal-cuboid` opts in |
| Plane for stuff | code 0 | no row, no id |

## Related

- [How to decode segmentation planes](/how-to/decode-segmentation) — the code and mask workflow.
- [How to get bounding boxes](/how-to/get-bounding-boxes) — the label fields and exports.
- [Instance codes](/reference/instance-codes) — the arithmetic, packing and per-environment APIs.
- [Python API: Sensors](/reference/python-api/sensors) — `InstanceSegmentationImage` and `ObjectLabel`.
- [Semantic segmentation](/features/semantic-segmentation) — the class plane that shares the capture.
- [Bounding boxes](/features/bounding-boxes) — visible, amodal and 3D boxes in detail.
- [Explanation: ground truth](/explanation/ground-truth) — why the label rows are simulation state.
- [Measurements](/reference/measurements) — instance readback and M2 costs.
