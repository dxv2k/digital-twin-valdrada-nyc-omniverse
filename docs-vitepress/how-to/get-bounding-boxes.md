---
title: How to get bounding boxes
kind: how-to
---

# How to get bounding boxes

Goal: a frame's labels — visible and amodal boxes, occlusion, 3D pose — filtered to the objects you care about, and
exported as JSON, COCO or KITTI.

![A real label run: nine boxes on a city frame, numbered 1 to 9, with a legend naming class, instance id, actor id and pixel area](/img/howto/boxes-2d-labels.jpg)

*Drawn for this page from the M2 label run's `labels.json` on its own `rgb.png`. The boxes are the visible extents; the
numbers are the legend rows. Five cars, one truck and three pedestrians. What to look for: boxes 2–4 are the spawned
API cars with actor ids 103–105, while boxes 1, 5 and 6 have actor id 0 and belong to the city. The foreground parked
car has no row in this file.*

## 1. Spawn the label camera beside the RGB camera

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
box_bp.set_attribute("amodal", 48)          # measure the 48 largest eligible objects
box_bp.set_attribute("min_pixels", 40)      # smallest visible area that gets a label

rgb_cam = world.spawn_actor(rgb_bp, pose)
box_cam = world.spawn_actor(box_bp, pose)
latest = {}
rgb_cam.listen(lambda data: latest.update(rgb=data))
box_cam.listen(lambda data: latest.update(boxes=data))
```

Same pose and field of view means one capture serves both cameras, so the boxes register with the RGB frame.

![The label pipeline: two cameras at one pose, label rows with visible and amodal boxes plus 3D pose, filters, then JSON, COCO, KITTI and a projected 3D box](/diagrams/howto-boxes-flow.svg)

*What each step hands to the next. The labels are simulation state, not image analysis: the visible box is the rendered
extent, `amodal` adds the measured whole object, and the 3D pose is projected only when you ask for it.*

## 2. Tick, then read the labels

```python
for _ in range(20):
    frame = world.tick()
rgb = latest["rgb"]
boxes = latest["boxes"]
users = boxes.filter(classes=("car", "bus", "truck", "bicycle", "pedestrian"), min_area=150)
print(len(boxes.labels), "labels,", len(users), "road users")
for label in sorted(users, key=lambda l: -l.area)[:5]:
    print(label.class_name, label.bbox, label.area, label.truncated,
          "actor", label.actor_id, "occlusion", label.occlusion)

os.makedirs(OUT, exist_ok=True)
rgb.save_to_disk(os.path.join(OUT, "rgb.png"))
boxes.save_to_disk(os.path.join(OUT, "labels.json"))
```

`bbox` is `[x, y, w, h]` in pixels from the top-left, around the visible pixels only. `actor_id` is your API actor id,
or `0` for the city's own objects. `truncated` means the visible box touches the image border. Every label field is
listed in [Python API: Sensors](/reference/python-api/sensors); why labels are simulation state rather than image
analysis is [Ground truth](/explanation/ground-truth).

## 3. Use the amodal box and occlusion

With `amodal = N`, the server re-renders up to N eligible objects alone. Those labels also get `amodal_bbox` (the
whole object, including the hidden part) and `occlusion = 1 - visible_area / amodal_area`.

```python
for label in users:
    if label.amodal_bbox and (label.occlusion or 0.0) > 0.05:
        print(label.class_name, "hidden extent:", label.amodal_bbox)
```

Without `amodal`, both fields are `None`. Each measured object costs about 5 ms, so measure only what you need.

![The original project's 2D box example: solid boxes on pedestrians and cars, and one dashed wider box around a partly hidden car at the left](/img/howto/boxes-original.jpg)

*The original project's box drawing (`docs-vitepress/assets/tutorials/boxes_2d.jpg`), not this run. The dashed box at the left is
wider than the solid box inside it; it reads as the visible-versus-amodal distinction that the API exposes as `bbox` and
`amodal_bbox`. Treat the figure as a convention, not as this run's measured values; the tutorial image has no legend.*

## 4. Project the 3D box into the image

```python
from spatialtwin.util import label_vertices, project_point

for label in users:
    corners = label_vertices(label)             # None when the label has no location or extent
    if corners is None:
        continue
    pts = [project_point(p, boxes.transform, boxes.width, boxes.height, boxes.fov) for p in corners]
    if all(pts):
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        print("3D box in pixels:", min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
```

`location` is the ground point under the object's centre, `extent` the half sizes (x along the heading, y across,
z up) and `yaw` the heading in degrees counter-clockwise from east. A label can lack a 3D pose or a yaw; do not
require a heading for pedestrians.

![Six 3D wireframe cuboids on the same M2 label frame: five yellow car boxes and one cyan truck box](/img/howto/boxes-3d-run.jpg)

*The M2 run's own `boxes_3d.png`, same frame as the labels above. Five yellow cuboids are cars and the cyan one is the
truck. What to look for: the cuboid edges follow each vehicle's yaw, and the distant boxes are small because the objects
are far away, not because the projection is wrong. The foreground car has no cuboid in this file.*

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

`CocoWriter` keeps the visible box as `bbox`; the amodal box, occlusion, instance id and actor id ride along as extra
annotation keys. KITTI writes `occluded = 3` when occlusion was not measured.

## 6. Clean up

```python
rgb_cam.destroy()
box_cam.destroy()
world.apply_settings(original)
client.close()
```

Put step 6 in a `finally` in a script: cameras stay in the world after the client disconnects.

## Adapt it

- **Skip the RGB camera.** `bounding_boxes` returns labels without an image; the RGB camera is only for drawing.
- **Cheaper labels.** Drop `amodal` and keep `min_pixels`; you lose occlusion and the amodal box, not the visible box.
- **Only your actors.** `boxes.filter(min_area=1, actors_only=True)` excludes the city's own objects.
- **Masks as well as boxes.** Use `sensor.camera.instance_segmentation`: it returns the same labels plus the instance
  codes. See [How to decode segmentation planes](/how-to/decode-segmentation).
- **Draw the boxes.** `spatialtwin.util.draw_boxes_rgb(rgb, users, color_of=lambda l: (255, 60, 60))` returns an
  `(H, W, 3)` array.

::: warning Label coverage depends on the renderer
The three.js/browser server labels every drawn thing; the Unreal client's labels cover road users; the Omniverse
client answers `needs_renderer` for `instance` and `bounding_boxes` until M2. Occlusion is measured differently across
backends, so do not compare values across renderers. See
[Rendering clients and the alternatives](/explanation/rendering-clients).
:::
