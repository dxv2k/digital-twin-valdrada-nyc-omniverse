---
title: Bounding boxes
kind: feature
---

# Bounding boxes

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

`sensor.camera.bounding_boxes` returns a frame's object labels without an image: one row per object with a visible
2D box, its area, a truncation flag, the class, the `actor_id`, and — when the capture measures them — an amodal box and
an occlusion value. The same rows come with `sensor.camera.instance_segmentation`, which adds the instance plane. The
rows are simulation ground truth, not a detector output: the renderer measures the pixels it drew, and the 3D pose comes
from the actor's own record. The Python client can filter, draw, project and export the rows to COCO or KITTI.

![Nine real labels drawn on the M2 bounding-box frame](/img/feat/bounding-boxes-visible.jpg)

*A real frame from `check_m2.py`'s bounding-box tutorial run (`out/spikes/m2_labels/bounding_boxes`, frame 69, 1280 ×
720, Omniverse Kit). The boxes and the numbered legend were drawn from that run's `labels.json`; the image itself is
the run's own RGB capture. Nine rows: one truck, five cars and three pedestrians. Numbers 1–6 tag the six vehicles; the
three pedestrian boxes (7–9) are too small to tag at this scale and are numbered in the 4× crop below. Look at the
three cars at the right and the pedestrians beside the truck: those rows carry API actor ids (103–108), while the truck
and the other two cars are the city's own (`actor_id = 0`). The large dark sedan in
the foreground has no box: it is not an actor-pool instance in this run, and the Omniverse renderer labels only pool
roots.*

## General features

### The two label cameras

| Blueprint | Returns | When to use it |
|---|---|---|
| `sensor.camera.bounding_boxes` | The label rows only | You need boxes, not an image, or you already have the RGB frame |
| `sensor.camera.instance_segmentation` | The instance plane **and** the same label rows | You need masks and boxes from one capture |

Both use the same rows, the same `min_pixels` threshold and the same `amodal` semantics. A `bounding_boxes` camera has
no plane to read, so it is cheaper; it still needs a renderer that serves `labels`.

### The visible box

| Field | Meaning |
|---|---|
| `bbox` | `[x, y, w, h]` in pixels from the top-left, around the object's **visible** pixels |
| `area` | Count of visible pixels in the object |
| `truncated` | `true` when the visible box touches any image border |
| `class_id`, `class_name` | Semantic class of the object |
| `id` | Instance id, the same id the instance plane encodes |
| `actor_id` | API actor id, or 0 for the city's own objects |

The visible box is what survived occlusion, frustum culling and the object's own silhouette. It is not a tight
oriented box: it is axis-aligned in image space, so a diagonal car's box includes background at the corners. The box can
span an occluder that splits the object: if a pole covers the middle of a car, the visible box still spans both visible
ends, while the mask has a hole.

Rows are filtered by the capture's `min_pixels` (default 30) and sorted largest first by the renderer. `filter()` applies
a second, client-side filter:

```python
users = boxes.filter(classes=("car", "bus", "truck", "pedestrian"), min_area=150, actors_only=True)
```

`classes` matches `class_name`, not ids. `actors_only=True` keeps rows whose `actor_id` is non-zero, which is the
quickest way to see only the actors your script spawned.

### The amodal box and occlusion

An amodal box is the object's full extent including the part another object hides. It exists only when the capture
asked for it (`amodal = N`, N > 0) and the renderer measured it. Then:

```text
occlusion = 1 - visible_area / amodal_area
```

`amodal_bbox` is `[x, y, w, h]` in the same visible-pixel frame; `occlusion` is a float in `[0, 1)`, or `None` when the
field was not measured. `amodal` is a budget, not a flag: the renderer measures at most N of the largest eligible
objects. The browser build spends about 5 ms per measured object and limits the eligible classes; the group uses the
maximum `amodal` across its sensors.

![Visible box, amodal box, occlusion and the 3D fields](/diagrams/feat-bounding-boxes.svg)

*The box model. The pole hides the car's right end, so the solid visible box stops at the pole while the dashed amodal
box covers the whole extent. Occlusion is the area ratio; truncation is a border test; the 3D fields are the object's
own pose, not a second image measurement.*

### The 3D box

When the renderer knows the object's pose, the row also carries:

| Field | Meaning |
|---|---|
| `location` | World point on the ground under the object's centre (the bottom centre of the box) |
| `yaw` | Heading in degrees counter-clockwise from east |
| `extent` | Half sizes: `x` along the heading, `y` across, `z` up |

`spatialtwin.util.label_vertices(label)` returns the eight world corners, or `None` when the row has no location or
extent. `project_point` turns a corner into `(u, v, depth)`; `project_bbox` returns the 2D box around all eight corners
and `None` if any corner is behind the camera. `draw_boxes_rgb(image, labels)` draws the visible boxes on an RGB array.

A row can lack a pose or a yaw. Do not require a heading for pedestrians: some rows carry `yaw = None` and a fixed
walker extent. A 3D box is not an amodal box — the first is the object's geometric extent, the second is a measured
image extent that depends on the renderer's occlusion semantics.

### The camera block

`BoundingBoxes.camera` carries the label pass's camera:

| Key | Meaning |
|---|---|
| `pos`, `quat` | Camera position and rotation in the renderer's frame |
| `yaw`, `pitch`, `roll` | Euler angles, radians |
| `fov_y_deg`, `aspect` | Vertical field of view and width/height |
| `near`, `far` | Clip planes |
| `K` | 3 × 3 pinhole intrinsics computed from the vertical FOV |
| `lonlat` | Camera position in WGS84 |

`K` is the right matrix for back-projection; `SensorData.fov` is the horizontal FOV you passed to the camera. Both
describe the same image when the camera is square-pixel; keep them consistent when you build your own projection.

## Notable options

### Measure occlusion for the objects you need

```python
bp = lib.find("sensor.camera.bounding_boxes")
bp.set_attribute("fov", 65)
bp.set_attribute("amodal", 12)       # the 12 largest eligible objects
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

The browser's amodal pass renders each measured object alone and compares areas; it is the closest thing to a true
amodal extent, and it is why the value costs milliseconds rather than microseconds. Unreal draws the road users with
the scene hidden but other road users still occlude each other, so its occlusion is not the same quantity. Omniverse
leaves amodal off unless `--amodal-cuboid` is enabled, and then uses a projected 3D cuboid — an approximation, not a
second render.

### Project a 3D box into the image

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

This is the check used by the M1 acceptance run: the projected box centre is sampled in the depth plane within 0.5 m on
94.0 % of not-occluded ticks. If the projected box is offset from the visible box, check the camera pose and `fov`
before blaming the labels.

### Export COCO or KITTI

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

`CocoWriter` keeps the visible box as `bbox`; `amodal_bbox`, `occlusion`, `instance_id` and `actor_id` ride along as
extra annotation keys. Its default `thing_only=True` writes categories only for `isthing` classes. KITTI writes one
line per object from its 3D pose, with `occluded = 3` when occlusion was not measured, and assumes a level camera: under
a pitched camera the heading is projected onto the camera's x–z plane. Neither export infers an amodal box.

![The check's 3D-box overlay for the same run](/img/feat/bounding-boxes-3d.jpg)

*The 3D overlay written by the tutorial `bounding_boxes.py`, run by `check_m2.py` against the same M2 stage (frame 69).
Six projected cuboids are visible: one cyan around the white box truck and five yellow around the cars. That is the
tutorial's road-user filter at `min_area = 150` — the three pedestrians are below it. The colours are the tutorial's
own choice, not a class palette, and the render has no text labels. Look at how a cuboid's far face is drawn through
the near face: this is the geometric extent, not the visible silhouette. The foreground parked sedan is again unboxed
because it is not an actor-pool instance.*

![A 4× crop of the pedestrian cluster](/img/feat/bounding-boxes-zoom.jpg)

*The same frame cropped 4× around the truck and the pedestrians, with the real boxes redrawn. The three pedestrian
boxes (7–9) are only 5–7 pixels wide in the full frame; at 4× they are visible, but the bodies inside them are smeared.
This is the honest limit of the source resolution, not a rendering artifact. Use the crop to check that the numbers
belong to the boxes, not to judge the bodies.*

## Other ways to reach the same feature

- **Python API:** `sensor.camera.bounding_boxes`; `BoundingBoxes.labels`, `.camera`, `.classes`, `.filter()`,
  `.to_dict()`, `.save_to_disk()`; `ObjectLabel`; `spatialtwin.util.CocoWriter`, `kitti_object`, `kitti_calib`,
  `label_vertices`, `project_bbox`, `draw_boxes_rgb`. See [Python API: Sensors](/reference/python-api/sensors) and
  [Python API: Utilities](/reference/python-api/utilities).
- **Render protocol:** request `labels`; the result's `labels` object has `instances`, `camera`, `classes` and the
  instance encoding/counts. Each row is `{id, code?, class_id, class, key, bbox, area, truncated, amodal_bbox?,
  amodal_area?, occlusion?, pose?}`. See [Render protocol](/reference/render-protocol).
- **Command line / environment:** there is no flag for labels. `amodal` and `min_pixels` are camera attributes; the
  renderer's `amodal` capability is declared in `render.hello`. Omniverse's `--amodal-cuboid` is a renderer-side opt-in.

## Debugging

| Symptom | What to read | Likely cause |
|---|---|---|
| `labels` is empty | `min_pixels`, the view, the renderer's label scope | No labelled object in view; the renderer labels only road users or only actor pools; the objects are below the threshold |
| `needs_renderer` | `available` and `outputs` in the timing | The chosen renderer does not announce `labels` |
| Boxes are offset from the RGB | `boxes.transform` vs the RGB camera's pose; `fov`; `width/height` | The cameras are not at the same pose or do not share `fov`; RGB may be at `--res` while labels use the requested size |
| A visible object has no row | the backend's instance scope | Static scenery or a train; the browser would label it, Omniverse and Unreal may not |
| `amodal_bbox` is `None` | the camera's `amodal` and the renderer's capability | `amodal = 0`, the renderer has no amodal path, or the object's class is not eligible |
| `occlusion` differs from another backend | Browser measures the object alone; Unreal hides the scene but not other road users; Omniverse uses a projected cuboid |
| `bbox` and `area` disagree | The box is axis-aligned around visible pixels; an occluder can split the object inside its box |

The timing entry for a label group reports `render_ms`, the renderer's `labels_ms`/`instance_ms` where it has them, and
`total_ms`. A large `amodal` value shows up as a larger `labels_ms`, not as a larger `step_ms`.

## Limits and availability

| Capability | Omniverse Kit |
|---|---|
| `sensor.camera.bounding_boxes` | yes, since M2 |
| Visible box, area, truncated | yes |
| Amodal box and occlusion | off by default; `--amodal-cuboid` geometric approximation |
| 3D pose fields | actor-pool poses |
| Label scope | actor-pool roots; static scenery and trains are not rows |
| COCO / KITTI helpers | client-side |

::: warning Occlusion is not one number across backends
The browser renders the object alone, so any occluder is gone. Unreal hides the scene but leaves other road users, so a
pedestrian behind a car is more occluded there. Omniverse's projected cuboid can over-estimate (a car's box corners
over the street) or under-estimate (holes in a shape). A model trained on one backend's `occlusion` needs that backend
at inference; do not mix the values.
:::

::: warning A missing row is not always a miss
Omniverse labels actor-pool roots, not static scenery; Unreal labels road users, not buildings or furniture. The
foreground sedan in the figures above is drawn but is not a pool root, so it has no row. Check the scope before treating an
unlabelled object as a detection failure.
:::

::: warning Amodal is a budget
`amodal = N` measures at most N objects, largest first, and only classes the renderer can isolate. On the browser,
buildings and trees can consume the budget before road users. Set N to the number of road users you need, and expect
`None` for everything beyond it.
:::

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| `amodal` | `0` | off; group maximum |
| `min_pixels` | `30` | renderer-side threshold |
| `occlusion` | `None` | measured only with `amodal > 0` |
| `amodal_bbox` | `None` | same |
| `truncated` | `False` | true when the visible box touches a border |
| `bbox` | visible pixels | axis-aligned, top-left origin |
| Row order | largest area first | renderer-side |
| `CocoWriter` categories | `isthing` only | `thing_only=True` |
| KITTI `occluded` | `3` when unmeasured | `0/1/2` need the amodal pass |
| Browser amodal class set | car, bus, truck, bicycle, traffic_signal, pedestrian_signal, hydrant, street_sign, vegetation, building, pedestrian, street_light | at most two buildings on the API path |
| Omniverse amodal | `false` | `--amodal-cuboid` opts in |

## Related

- [How to get bounding boxes](/how-to/get-bounding-boxes) — the full label, amodal, projection and export workflow.
- [How to decode segmentation planes](/how-to/decode-segmentation) — masks from the instance camera.
- [Python API: Sensors](/reference/python-api/sensors) — `BoundingBoxes` and `ObjectLabel`.
- [Python API: Utilities](/reference/python-api/utilities) — `CocoWriter`, KITTI, projection and drawing.
- [Instance segmentation and object labels](/features/instance-segmentation-and-labels) — the plane and the rows together.
- [Depth](/features/depth) — sampling depth at a projected box centre.
- [Explanation: ground truth](/explanation/ground-truth) — visible versus amodal and why the renderer owns the measurement.
- [Measurements](/reference/measurements) — the M1 box-projection and depth checks.
