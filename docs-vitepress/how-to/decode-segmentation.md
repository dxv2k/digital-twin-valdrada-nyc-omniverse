---
title: How to decode segmentation planes
kind: how-to
---

# How to decode segmentation planes

Goal: turn the `semantic_segmentation` and `instance_segmentation` camera data into boolean masks, one per class name
and one per object, and decode the same images from saved files without the Python package. The snippets use `sem` and
`inst` from a live capture at one pose ([How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth);
add `instance_segmentation` to its tuple of camera kinds).

```mermaid
flowchart LR
  A["semantic camera<br/>uint8 class id per pixel"] --> B["sem.to_numpy()<br/>(H, W) ids"]
  B --> C["ids == class id<br/>class mask"]
  D["instance camera<br/>RGBA: r, g, b = code"] --> E["code = r + g*256 + b*65536"]
  E --> F["id = code * 5029001 mod 2^24<br/>inst.instance_ids()"]
  F --> G["iid == label.id<br/>object mask"]
  D --> H["inst.labels<br/>class, actor_id, bbox, area"]
  H --> G
```

## Prerequisites

- A running core and renderer, and `numpy` (`to_numpy`, `instance_ids` and `mask` need it). Step 4 also needs `Pillow`
  (`pip install pillow`).
- Class ids are not constants. The core sends the class table from `tools/usd/omniverse/semantic_classes.json` (37
  classes, ids 0 to 36) and the Python API reads it with `world.get_semantic_classes()`. The fields are in
  [Semantic classes](/reference/semantic-classes).

## 1. Make a class mask by name

```python
import numpy as np

classes = world.get_semantic_classes()          # [{id, name, rgb, isthing}, ...]
by_name = {c["name"]: c for c in classes}
ids = sem.to_numpy()                            # (H, W) uint8 class ids
road = ids == by_name["road"]["id"]             # boolean mask
```

`sem.save_to_disk("semantic.png")` writes the palette image; `sem.save_to_disk("semantic_ids.png", colorize=False)`
writes the ids as an 8-bit grey PNG. Use the ids for training, not the palette colours.

![Six binary class masks from one semantic plane: road, building, sidewalk, road_marking, vegetation and gutter, each with its share](/img/howto/decode-class-masks.png)

*Class masks from `out/showcase/sem_3.png` (frame 30) and the class table in `view_3.json`; white is the class. The
crosswalk stripes are holes in the road mask, and tree canopies are holes in the building mask.*

## 2. Count what fills the frame

```python
counts = np.bincount(ids.ravel(), minlength=256)
for c in sorted(classes, key=lambda c: -counts[c["id"]])[:5]:
    print(f"{c['name']:20s} id {c['id']:2d} {100 * counts[c['id']] / ids.size:5.1f} %")
```

Expected output: five lines, largest class first (the frame below prints `road 29.9`, `building 24.2`,
`sidewalk 18.5`, `road_marking 11.1`). If every pixel is class 0 (`unlabeled`), the capture is empty and the decode is
fine: see [How to fix empty semantic captures](/how-to/fix-empty-semantic-captures).

![Bar chart of the 14 semantic classes at or above 0.2 percent in one frame, led by road 29.9, building 24.2, sidewalk 18.5 and road_marking 11.1 percent](/img/howto/decode-class-shares.png)

*The same count from `view_3.json` (frame 30, 1,280 x 720). Four classes cover about 84 % of the frame; cars,
pedestrians and street furniture are in the tail below 1 %.*

## 3. Make object masks from the instance plane

```python
iid = inst.instance_ids()                       # (H, W) uint32; 0 is background and stuff
for label in inst.filter(classes=("car", "pedestrian"), min_area=150):
    mask = inst.mask(label)                     # same as iid == label.id
    print(label.class_name, label.id, label.actor_id, int(mask.sum()), "pixels")
```

Expected output: one line per matching object, in the form `car 3 105 <n> pixels`: class name, instance id, actor id
(`0` for a city car), visible pixel count. No line means no car or pedestrian reached `min_area=150` in view.

Each pixel of the instance image holds a 24-bit code in its red, green and blue bytes. `instance_ids()` computes
`code * 5029001 mod 2^24` for every pixel ([Instance codes](/reference/instance-codes)). `inst.labels` is the list of
`ObjectLabel`, one per object in view:

| Field | Meaning |
|---|---|
| `id` | instance id; equals the decoded pixel value. Numbered 1, 2, 3 ... in order of first appearance in one renderer session; an object keeps its id for the session |
| `actor_id` | the id of the actor you spawned through the API; `0` for the city's own cars and pedestrians |
| `class_id`, `class_name` | semantic class |
| `bbox` | visible box `[x, y, w, h]` in pixels, top-left origin |
| `area` | visible pixels |
| `truncated` | cut by the image border |
| `occlusion`, `amodal_bbox` | only when the camera blueprint has `amodal > 0`; otherwise `None` |
| `location`, `yaw`, `extent` | world pose and half sizes, when known |

Use `actor_id`, not `id`, to find your own actor. `inst.save_to_disk("instance.png")` writes the code image and, beside
it, `instance.json` with all labels (`objects`, plus `frame`, `width`, `height`, `fov`, `sensor_transform`, `camera`).

On the Omniverse renderer only vehicles and pedestrians get instance ids (`tools/usd/omniverse/valdrada_omni/labels.py` maps an instance to
the vehicle or walker that contains it). Buildings, trees and other scenery read as id 0 in the instance plane and appear
in the semantic plane only.

![The RGB frame, the decoded instance colours, and magnified overlays for a truck and three pedestrians](/img/howto/decode-instance-masks.png)

*`record_dataset` run, frame 000114, decoded with the inverse multiplier. Cyan: truck, id 212, actor id 0 (a city
car). Yellow: car, id 3, actor id 105. Magenta: two pedestrians, ids 1200 and 1199, actor ids 122 and 120.*

## 4. Decode saved files without the package

Instance image: any RGB reader works. The constants are `3635641` (id to code) and `5029001` (code to id), modulo
`2**24`.

```python
import json
import numpy as np
from PIL import Image

rgb = np.asarray(Image.open("_out/capture/instance.png").convert("RGB")).astype(np.uint32)
code = rgb[..., 0] | (rgb[..., 1] << 8) | (rgb[..., 2] << 16)
iid = (code.astype(np.uint64) * 5029001 % (1 << 24)).astype(np.uint32)
objects = json.load(open("_out/capture/instance.json"))["objects"]    # id, class_name, actor_id, bbox, ...
car_masks = [iid == o["id"] for o in objects if o["class_name"] == "car"]
```

Nothing is printed: `car_masks` is a list of boolean `(H, W)` arrays, one per car in `instance.json`.

Semantic ids image: the grey value is the class id.

```python
ids = np.asarray(Image.open("_out/capture/semantic_ids.png"))         # (H, W) uint8
```

## 5. Check the decode against the labels

```python
for label in inst.filter(min_area=150):
    assert (iid == label.id).any(), label
```

The check fails if the codes were read as colours or decoded with the wrong multiplier. An id present in the image but
missing from `inst.labels` is normal: the object can be smaller than `min_pixels` (default 30).

## When it fails

| Symptom | Cause | Fix |
|---|---|---|
| Every value in `ids` is 0 | the capture is empty | [How to fix empty semantic captures](/how-to/fix-empty-semantic-captures) |
| `ImportError: ... needs numpy` | `to_numpy`, `instance_ids` and `mask` need numpy | `pip install numpy` |
| `AssertionError` in step 5 | the code was read as a colour, or decoded with a multiplier other than `5029001` | rebuild `code` from r, g, b as in step 4; read the instance PNG as RGB, not as a palette image |
| `inst.labels` lacks an object whose pixels are in `iid` | the object is smaller than `min_pixels` (default 30); labels are filtered, pixels are not | lower `min_pixels` on the camera blueprint |
| A building or tree has no instance id | only vehicles and pedestrians get instance ids on the Omniverse renderer | use the semantic plane for scenery |

## Variations

| Goal | How |
|---|---|
| Label objects smaller than 30 pixels | lower `min_pixels` on the camera blueprint; it filters labels, not pixels, so a small object can have instance pixels and no `ObjectLabel` |
| One class only | `[l for l in inst.labels if l.class_id == by_name["car"]["id"]]` |
| Stuff classes | classes with `isthing` false (sky, road, sidewalk, curb, markings, terrain, grass, water, bridge, rail_track and the others in the table) never get an instance id; use the semantic plane |
| Palette preview | `sem.colorize()` returns RGB bytes in the class palette; for one random colour per instance, index `np.random.default_rng(7).integers(48, 256, (len(uniq), 3))` with `np.unique(iid, return_inverse=True)` as `PythonAPI/examples/tutorials/segmentation.py` does |

The full runnable version is `PythonAPI/examples/tutorials/segmentation.py`.
