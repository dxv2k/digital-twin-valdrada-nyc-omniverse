---
title: Bounding boxes
kind: feature
---

# Bounding boxes

`sensor.camera.bounding_boxes` returns one row per labelled object in view, with no image: the visible 2D box, pixel area, truncation flag, class, `actor_id`, a 3D pose and, when requested, an amodal box and an occlusion value. `sensor.camera.instance_segmentation` returns the same rows plus the instance plane. The renderer counts the pixels it drew for each object, the core converts the pose to the API frame and adds `actor_id`, and the Python client filters, projects, draws and exports the rows to COCO or KITTI.

```mermaid
flowchart LR
    A["renderer: instance plane of the capture"] --> B["per label id: pixel count and pixel extent"]
    B --> C["drop rows below min_pixels"]
    C --> D["sort by area, largest first"]
    D --> E["amodal box and occlusion for the first N rows<br/>only with --amodal-cuboid"]
    E --> F["render.result: labels.instances"]
    F --> G["core labelsOut: actor_id, location, yaw, extent"]
    G --> H["sensor event"]
    H --> I["Python BoundingBoxes.labels"]
```

![Nine real labels drawn on a frame from check_m2.py](/img/feat/bounding-boxes-visible.jpg)

*`check_m2.py`'s bounding-box tutorial run (`out/spikes/m2_labels/bounding_boxes`, frame 69, 1280 × 720, Omniverse Kit): nine rows, one truck, five cars and three pedestrians, drawn from that run's `labels.json`. The three cars at the right and the pedestrians beside the truck carry API actor ids 103–108; the truck and the other two cars belong to the city (`actor_id = 0`). The dark sedan in the foreground has no box: it is not an actor-pool instance, and the renderer labels only pool roots.*

## The two label cameras

| Blueprint | Returns | Use it when |
|---|---|---|
| `sensor.camera.bounding_boxes` | label rows only | you need boxes and no image |
| `sensor.camera.instance_segmentation` | instance plane and the same rows | you need masks and boxes from one capture |

Both use the same rows, the same `min_pixels` threshold and the same `amodal` attribute. Both need a renderer that announces `labels`.

## One row

| Field | Meaning |
|---|---|
| `bbox` | `[x, y, w, h]` pixels from the top-left corner: the smallest axis-aligned rectangle around the object's visible pixels |
| `area` | number of visible pixels of the object |
| `truncated` | `true` when the box touches the image border |
| `class_id`, `class_name` | semantic class |
| `id` | instance id, the one the instance plane encodes |
| `actor_id` | API actor id, or `0` for the city's own objects |
| `amodal_bbox`, `occlusion` | only when measured (below), otherwise `None` |
| `location` | world point on the ground under the object's centre (bottom centre of its box) |
| `yaw` | heading in degrees, counter-clockwise from east |
| `extent` | half sizes: `x` along the heading, `y` across, `z` up |

`location`, `yaw` and `extent` come from the actor's pose in the renderer's pool, converted to the API frame by `labelsOut` in `sim/api/bridge.js`. A pedestrian's extent is a fixed box of 0.55 × 1.75 × 0.4 m (`WALKER_DIMS` in `labels.py`), the same for every walker whatever its draw scale. The box is axis-aligned in the image, so a diagonal car's box includes background at the corners, and when a pole hides the middle of a car the box spans both visible ends while the mask has a hole.

The renderer drops rows with fewer than `min_pixels` visible pixels (default 30) and sorts the rest by area, largest first. Only actor-pool roots are labelled: vehicles and walkers drawn by the renderer's pools. Static scenery, trains and the sedan in the figure above get no row.

`BoundingBoxes.filter()` applies a second, client-side filter:

```python
users = boxes.filter(classes=("car", "bus", "truck", "pedestrian"), min_area=150, actors_only=True)
```

`classes` matches `class_name`; `actors_only=True` keeps rows with a non-zero `actor_id`, the actors your script spawned.

## Amodal box and occlusion

The amodal box is the object's full extent including hidden parts. The Omniverse renderer computes it only when started with `kit_host.py --amodal-cuboid` (`python renderer/run_omniverse.py -- --amodal-cuboid`), and only for the `amodal` largest rows of a capture (the camera attribute `amodal = N`; the group's largest value counts). For each of those rows it:

1. builds the object's 3D box from its pool pose and size,
2. projects the eight corners into the image and takes their convex hull,
3. sets `amodal_bbox` to the union of the visible box and the hull's box,
4. sets `amodal_area` to the pixel count of the hull, never less than `area`,
5. sets `occlusion = 1 - area / amodal_area`, `0` when the hull is not larger than the visible area.

This is geometry, not a second render, so it does not know which pixels another object hides: a hull that covers more than the true silhouette (a car's box corners over the street) reads as occlusion. `occlusion` lies in `[0, 1)`. Without the flag, or beyond the first N rows, `amodal_bbox` and `occlusion` are `None`, and the renderer announces `amodal: false` in `render.hello`.

```python
bp = lib.find("sensor.camera.bounding_boxes")
bp.set_attribute("fov", 65)
bp.set_attribute("amodal", 12)       # the 12 largest rows
bp.set_attribute("min_pixels", 40)
cam = world.spawn_actor(bp, pose)
cam.listen(lambda data: latest.update(boxes=data))

for _ in range(20):
    world.tick()
boxes = latest["boxes"]
for label in boxes.filter(classes=("car", "truck", "pedestrian"), min_area=150):
    if label.amodal_bbox is not None and (label.occlusion or 0.0) > 0.05:
        print(label.class_name, "visible", label.bbox, "whole", label.amodal_bbox,
              "hidden", round(label.occlusion * 100), "%")
```

## The 3D box in the image

`spatialtwin.util.label_vertices(label)` returns the eight world corners of a row's box, or `None` when the row has no `location` or `extent`. `project_point(point, camera_transform, width, height, fov)` returns `(u, v, depth)` in pixels, or `None` behind the camera. `project_bbox(actor_transform, bbox, camera, width, height, fov)` takes an actor's `bounding_box` and returns the 2D box around its eight projected corners, `None` if any corner is behind the camera. `draw_boxes_rgb(image, labels)` draws visible boxes on an RGB array.

```python
from spatialtwin.util import label_vertices, project_point

for label in boxes.labels:
    corners = label_vertices(label)
    if corners is None:
        continue
    pts = [project_point(p, boxes.transform, boxes.width, boxes.height, boxes.fov) for p in corners]
    if all(pts):
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        print(label.class_name, [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)])
```

The M1 acceptance check uses this projection: the projected box centre, looked up in the depth plane, matched the box's depth within 0.5 m on 158 of 168 not-occluded ticks (94.0 %, `docs/reports/README_M1.md`). If a projected box is offset from the visible box, check the camera pose and `fov` first.

![The 3D overlay of the same run](/img/feat/bounding-boxes-3d.jpg)

*The 3D overlay written by the tutorial `bounding_boxes.py`, run by `check_m2.py` on the same stage (frame 69): six projected boxes, one cyan around the white truck and five yellow around the cars, drawn at the tutorial's `min_area = 150` (the pedestrians are below it). A box's far face shows through the near face because the box is the object's extent, not its silhouette.*

![A 4× crop of the pedestrian cluster](/img/feat/bounding-boxes-zoom.jpg)

*The same frame cropped 4× around the truck and the pedestrians. The three pedestrian boxes are 5–7 pixels wide in the full frame.*

## The camera block

`BoundingBoxes.camera` holds the camera the labels were computed for:

| Key | Meaning |
|---|---|
| `pos`, `quat` | position and rotation in the renderer's frame (x east, y up, z south) |
| `yaw`, `pitch`, `roll` | Euler angles in radians |
| `fov_y_deg`, `aspect` | vertical field of view in degrees; width / height |
| `near`, `far` | clip planes in metres |
| `K` | 3 × 3 pinhole matrix computed from the vertical field of view |
| `lonlat` | camera position as longitude and latitude |

`SensorData.fov` is the horizontal field of view you set on the camera. `util.camera_intrinsics(width, height, fov)` computes the same `K` from it.

## Export to COCO or KITTI

```python
classes = [c for c in world.get_semantic_classes() if c["name"] in ("car", "bus", "truck", "pedestrian")]
coco = spatialtwin.util.CocoWriter(classes)
coco.add("rgb.png", users, boxes.width, boxes.height, frame=boxes.frame)
coco.save("annotations_coco.json")

for label in users:
    line = spatialtwin.util.kitti_object(label, boxes.transform)
    if line:
        print(line)
with open("kitti_calib.txt", "w", encoding="utf-8") as f:
    f.write(spatialtwin.util.kitti_calib(boxes.width, boxes.height, boxes.fov))
```

`CocoWriter` stores the visible box as `bbox`; `amodal_bbox`, `occlusion`, `instance_id`, `actor_id` and `truncated` are extra keys of each annotation. With the default `thing_only=True` it writes categories only for classes with `isthing`. `kitti_object` writes one line per object from its 3D pose. `occluded` is `3` (unknown) when `occlusion` is `None`, else `0` below 0.1, `1` below 0.5, `2` otherwise. KITTI assumes a level camera; under a pitched camera the heading is projected onto the camera's x–z plane.

## Other ways to reach the same feature

- Python: `BoundingBoxes.labels`, `.camera`, `.classes`, `.filter()`, `.to_dict()`, `.save_to_disk()`; `ObjectLabel`; `spatialtwin.util`. See [Python API: Sensors](/reference/python-api/sensors) and [Python API: Utilities](/reference/python-api/utilities).
- Render protocol: request `labels`; `render.result.params.labels` holds `instances`, `camera`, `classes`, `instance_encoding` and `counts`. A row is `{id, code, class_id, class, key, bbox, area, truncated, pose, amodal_bbox?, amodal_area?, occlusion?}`. See [Render protocol](/reference/render-protocol).
- There is no flag for labels. `amodal` and `min_pixels` are camera attributes; `--amodal-cuboid` is a renderer flag.

## Debugging

| Symptom | Read | Likely cause |
|---|---|---|
| `labels` is empty | `min_pixels`, the view | no pool actor in view, or all below the threshold |
| `needs_renderer` | `available` and `outputs` in the timing row | the renderer does not announce `labels` |
| boxes offset from the RGB | `boxes.transform` against the RGB camera's pose; `fov`; `width`, `height` | the cameras are in different groups, or differ in `fov` or size |
| a visible object has no row | its source | static scenery, a train or a non-pool object: not labelled |
| `amodal_bbox` is `None` | the camera's `amodal`, the renderer's `amodal` announcement | `amodal = 0`, renderer started without `--amodal-cuboid`, or the row is beyond the first N |
| `bbox` and `area` disagree | the mask | the box spans an occluder that splits the object |

A label group's timing row reports `render_ms`, and in `renderer` the `labels_ms` and `instance_ms` ([Diagnostics and timing](/features/diagnostics-and-timing)).

## Limits and availability

| Capability | Omniverse renderer |
|---|---|
| `sensor.camera.bounding_boxes` | yes (`docs/reports/README_M2.md`) |
| visible box, area, truncated | yes |
| amodal box and occlusion | only with `--amodal-cuboid`; projected cuboid |
| 3D pose fields | actor-pool poses |
| label scope | actor-pool roots; static scenery and trains have no rows |
| COCO and KITTI helpers | client side, `spatialtwin.util` |

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| `amodal` | `0` | group maximum |
| `min_pixels` | `30` | group minimum, applied by the renderer |
| `occlusion`, `amodal_bbox` | `None` | measured only with `amodal > 0` and `--amodal-cuboid` |
| `truncated` | `False` | `True` when the box touches a border |
| row order | largest area first | set by the renderer |
| `CocoWriter` categories | `isthing` classes | `thing_only=True` |
| KITTI `occluded` | `3` when unmeasured | `0`, `1`, `2` need `occlusion` |
| renderer `amodal` | `false` | `--amodal-cuboid` makes it `true` |

## Related

- [How to get bounding boxes](/how-to/get-bounding-boxes)
- [How to decode segmentation planes](/how-to/decode-segmentation)
- [Python API: Sensors](/reference/python-api/sensors) and [Utilities](/reference/python-api/utilities)
- [Instance segmentation and object labels](/features/instance-segmentation-and-labels)
- [Depth](/features/depth)
- [Ground truth](/explanation/ground-truth)
- [Measurements](/reference/measurements)
