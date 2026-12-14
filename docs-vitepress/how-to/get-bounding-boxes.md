---
title: How to get bounding boxes
kind: how-to
---

# How to get bounding boxes

Goal: for one camera pose, the label rows of every vehicle and pedestrian in view (visible 2D box, 3D pose, optionally an
amodal box and occlusion), filtered in Python and written as JSON, COCO or KITTI. You use a `sensor.camera.bounding_boxes`
camera; the Omniverse renderer fills its rows from the instance-segmentation pass of the same capture.

```mermaid
flowchart LR
  P["your script<br/>bounding_boxes camera + rgb camera, same pose"] -->|"world.tick()"| C["core<br/>one render.capture for both cameras"]
  C -->|"render.capture"| R["Omniverse renderer<br/>draws rgb + instance ids"]
  R -->|"labels: one row per road user in view"| C
  C -->|"BoundingBoxes + Image"| P
  P --> F["boxes.filter(...)"]
  F --> J["labels.json"]
  F --> K["COCO / KITTI files"]
```

The core puts two cameras with the same parent, offset, `fov` and image size into one capture, so the RGB image and the
boxes are the same frame.

## Before you start

- The core and the renderer are running ([Install and start](/how-to/install-and-start)).
- Rows exist only for actors that the renderer draws from the core's vehicle and walker pools: the ones you spawn and the
  core's own traffic. `labels.py` writes every other instance id of the stage (buildings, trees, sky) as `0`, so those have no row.
- For `amodal_bbox` and `occlusion`, start the renderer with its amodal option: `tools/usd/omniverse/run_omniverse.py -- --amodal-cuboid`
  (flags after `--` go to `kit_host.py`). Without it the renderer announces `amodal: false` and no row has those two fields.

## 1. Spawn the label camera and an RGB camera at one pose

```python
import os

import spatialtwin
from spatialtwin import Location, Rotation, Transform

HOST, PORT = "127.0.0.1", 2000
OUT = "_out/boxes"

client = spatialtwin.Client(HOST, PORT)
client.set_timeout(120.0)
world = client.get_world()
original = world.get_settings()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)
world.get_spectator().set_transform(Transform(here + Location(0, 0, 30)))
world.wait_until_loaded()
junction = m.get_junctions(center=here, radius=60)[0]
pose = Transform(junction.location + Location(-30, -24, 7), Rotation(pitch=-14, yaw=40))

lib = world.get_blueprint_library()
rgb_bp = lib.find("sensor.camera.rgb")
rgb_bp.set_attribute("fov", 65)
box_bp = lib.find("sensor.camera.bounding_boxes")
box_bp.set_attribute("fov", 65)
box_bp.set_attribute("amodal", 48)          # the 48 largest rows get an amodal box; needs --amodal-cuboid on the renderer
box_bp.set_attribute("min_pixels", 40)      # a row needs at least 40 visible pixels (default 30)

rgb_cam = world.spawn_actor(rgb_bp, pose)
box_cam = world.spawn_actor(box_bp, pose)
latest = {}
rgb_cam.listen(lambda data: latest.update(rgb=data))
box_cam.listen(lambda data: latest.update(boxes=data))
```

![The label camera's rows drawn on the RGB frame: nine boxes numbered 1 to 9 with a legend of class, instance id, actor id and pixel area](/img/howto/boxes-2d-labels.jpg)

*Boxes drawn from the `labels.json` of the M2 label run on its own `rgb.png`: five cars, one truck, three pedestrians.
Boxes 2 to 4 are cars spawned through the API (actor ids 103 to 105); boxes 1, 5 and 6 have actor id 0, which marks the
core's own traffic.*

## 2. Tick, then read the rows

```python
for _ in range(20):
    frame = world.tick()
rgb = latest["rgb"]
boxes = latest["boxes"]
users = boxes.filter(classes=("car", "bus", "truck", "pedestrian"), min_area=150)
print(len(boxes.labels), "labels,", len(users), "road users")
for label in sorted(users, key=lambda l: -l.area)[:5]:
    print(label.class_name, label.bbox, label.area, label.truncated,
          "actor", label.actor_id, "occlusion", label.occlusion)

os.makedirs(OUT, exist_ok=True)
rgb.save_to_disk(os.path.join(OUT, "rgb.png"))
boxes.save_to_disk(os.path.join(OUT, "labels.json"))
```

Expected output, first line: `<n> labels, <m> road users`, with `m` at most `n`. Then up to five lines, largest area first, in the form
`car [x, y, w, h] <area> False actor 0 occlusion None`. `occlusion` prints `None` unless amodal is on (step 3). Files
written: `_out/boxes/rgb.png` and `_out/boxes/labels.json`.

`world.tick()` returns after both cameras have delivered the frame. Each `ObjectLabel` has these fields:

| Field | Meaning |
|---|---|
| `bbox` | `[x, y, w, h]` in pixels from the top-left corner, around the visible pixels of the object |
| `area` | number of visible pixels |
| `truncated` | `True` when the visible box touches an image border |
| `actor_id` | your API actor id; `0` for an actor the core created itself |
| `class_name`, `class_id` | entry of `world.get_semantic_classes()` |
| `location`, `extent`, `yaw` | 3D pose, see step 4 |
| `amodal_bbox`, `occlusion` | `None` unless amodal is on, see step 3 |

All fields are listed in [Python API: Sensors](/reference/python-api/sensors). Where a row comes from is explained in
[Ground truth](/explanation/ground-truth).

## 3. Read the amodal box and occlusion

With `amodal = N` on the camera and `--amodal-cuboid` on the renderer, the N rows with the most visible pixels get two
more fields. `amodal_bbox` is the union of the visible box and the 2D hull of the object's projected 3D cuboid.
`occlusion` is `1 - area / amodal_area`, where `amodal_area` is the number of pixels inside that hull. The renderer
computes both from the actor's pose and its kind's dimensions in one step; it does not render the object a second time,
so it does not know which other object hides the missing part.

```python
for label in users:
    if label.amodal_bbox and (label.occlusion or 0.0) > 0.05:
        print(label.class_name, "full extent:", label.amodal_bbox)
```

## 4. Project the 3D box into the image

```python
from spatialtwin.util import label_vertices, project_point

for label in users:
    corners = label_vertices(label)             # None when the row has no location or extent
    if corners is None:
        continue
    pts = [project_point(p, boxes.transform, boxes.width, boxes.height, boxes.fov) for p in corners]
    if all(pts):
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        print("3D box in pixels:", min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
```

Expected output: one line per road user with a 3D pose that is fully in front of the camera, in the form
`3D box in pixels: <x> <y> <w> <h>`.

`location` is the point on the ground under the centre of the object. `extent` holds the half sizes: `x` along the
heading, `y` across, `z` up. `yaw` is the heading in degrees. `label_vertices` returns the 8 world corners and
`project_point` maps one world point to `(u, v, depth)`, or `None` when it is behind the camera.

![Six 3D wireframe boxes on the same label frame: five yellow car boxes and one cyan truck box](/img/howto/boxes-3d-run.jpg)

*`boxes_3d.png` of the same M2 run. The box edges follow each vehicle's yaw. Distant boxes are small because the vehicles
are far away.*

## 5. Export COCO or KITTI

```python
classes = [c for c in world.get_semantic_classes() if c["name"] in ("car", "bus", "truck", "pedestrian")]
coco = spatialtwin.util.CocoWriter(classes)
coco.add("rgb.png", users, boxes.width, boxes.height, frame=boxes.frame)
coco.save(os.path.join(OUT, "annotations_coco.json"))

for label in users:
    line = spatialtwin.util.kitti_object(label, boxes.transform)   # None without a 3D pose
    if line:
        print(line)
calib = spatialtwin.util.kitti_calib(boxes.width, boxes.height, boxes.fov)
with open(os.path.join(OUT, "kitti_calib.txt"), "w", encoding="utf-8") as f:
    f.write(calib)
```

Expected output: one KITTI line per road user with a 3D pose, in the form `Car truncated occluded alpha left top right bottom height width length x y z rotation_y` (14 numbers after the type; no line for a pose behind
the camera). Files written: `_out/boxes/annotations_coco.json` and `_out/boxes/kitti_calib.txt`.

| Format | What the writer stores |
|---|---|
| COCO (`CocoWriter`) | `bbox` is the visible box. Each annotation also carries `instance_id`, `truncated`, and, when present, `amodal_bbox`, `occlusion` and `actor_id` |
| KITTI (`kitti_object`) | one `label_2` line per row with a 3D pose; `occluded` is `3` (unknown) when the row has no occlusion value |

## 6. Clean up

```python
rgb_cam.destroy()
box_cam.destroy()
world.apply_settings(original)
client.close()
```

In a script put this in a `finally` block: cameras stay in the world after the client disconnects.

## When it fails

| Symptom | Cause | Fix |
|---|---|---|
| `needs_renderer` from `world.tick()` | no renderer is attached, or the attached one does not serve `labels` | `client.wait_for_renderer()`; check `client.get_renderer_info().outputs` |
| `boxes.labels` is empty | no road user in view, or all of them have fewer than `min_pixels` visible pixels | aim at a junction with traffic, lower `min_pixels` |
| `amodal_bbox` and `occlusion` are `None` | the camera has `amodal = 0`, or the renderer was started without `--amodal-cuboid` | set the attribute and restart the renderer with `-- --amodal-cuboid` |
| a vehicle you see has no row | rows exist only for vehicles and walkers the renderer's pools draw (`tools/usd/omniverse/valdrada_omni/labels.py`); any other instance in the stage gets id `0` and no row | spawn a car through the API and look for its `actor_id` |

## Variations

- Labels without an image: skip the RGB camera; `bounding_boxes` returns rows only.
- Only your own actors: `boxes.filter(min_area=1, actors_only=True)`.
- Masks as well as boxes: use `sensor.camera.instance_segmentation`, which returns the same rows plus the instance plane
  ([How to decode segmentation planes](/how-to/decode-segmentation)).
- Draw the boxes: `spatialtwin.util.draw_boxes_rgb(rgb, users, color_of=lambda l: (255, 60, 60))` returns an `(H, W, 3)`
  array.
