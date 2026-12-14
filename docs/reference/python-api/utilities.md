---
title: "Python API: Utilities"
kind: reference
---

# Python API: Utilities

`spatialtwin.geometry` holds the value classes (`Vector3D`, `Location`, `Rotation`, `Transform`, `BoundingBox`,
`GeoLocation`); `spatialtwin.util` turns world points and actor boxes into camera pixels and builds COCO and KITTI
output; `spatialtwin.png` encodes PNG bytes with `zlib` and `struct` only. All three run inside your Python process and
send no requests to the core.

```mermaid
flowchart LR
  T["actor Transform + BoundingBox"] --> V["get_world_vertices(): 8 world corners"]
  C["camera Transform"] --> P["project_point / project_bbox"]
  V --> P
  K["camera_intrinsics(w, h, fov)"] --> KC["kitti_calib: P0 to P3"]
  P --> B["[x, y, w, h] in pixels, or None"]
  L["ObjectLabel"] --> R["label_vertices: 8 world corners"]
  B --> W["CocoWriter.add"]
  W --> F["coco.json"]
  L --> Y["kitti_object"]
  C --> Y
  Y --> Q["label_2 line"]
  D["SensorData.raw_data"] --> Z["png.write_png"]
```

```python
import spatialtwin

p = spatialtwin.Location(10, 0, 5) + spatialtwin.Vector3D(1, 0, 0) * 2
t = spatialtwin.Transform(p, spatialtwin.Rotation(pitch=0, yaw=90, roll=0))
t.transform_point(spatialtwin.Vector3D(1, 0, 0))          # body -> world
t.inverse_transform_point(p)                            # world -> body

K = spatialtwin.util.camera_intrinsics(1280, 720, 90)      # 3x3 pinhole K
hit = spatialtwin.util.project_point(p, camera, 1280, 720, 90)
if hit is not None:                                     # None when the point is behind the camera
    u, v, depth = hit
box = spatialtwin.util.project_bbox(
    actor.get_transform(), actor.bounding_box, camera, 1280, 720, 90)

writer = spatialtwin.util.CocoWriter(world.get_semantic_classes(), thing_only=True)
writer.add("000000.png", image.labels, 1280, 720, frame=0)
writer.save("coco.json")

spatialtwin.png.write_png("out.png", 1280, 720, rgb_bytes, channels=3)
```

## Geometry

The world frame is ENU metres from the origin 40.7831 N, 73.9712 W: x east, y north, z up. An actor's or sensor's body
frame is x forward, y left, z up; a camera looks along its +x. Rotations are degrees: yaw counter-clockwise from east,
pitch nose-up positive, roll right-side-down positive. `Rotation.matrix()` returns `R = Rz(yaw)·Ry(−pitch)·Rx(roll)`
with the columns forward, left, up.

| Class | Fields | Methods |
|---|---|---|
| `Vector3D(x=0.0, y=0.0, z=0.0)` | `x`, `y`, `z`, stored with `float()` | `length()`, `squared_length()`, `distance(o)`, `distance_2d(o)` (xy only), `dot(o)`, `cross(o)`, `make_unit_vector()` (returns `(0, 0, 0)` for a zero vector), `to_dict()` (`{x, y, z}`), `from_dict(d)` (a missing key is `0.0`) |
| `Location(x=0.0, y=0.0, z=0.0)` | A `Vector3D` subclass with no added members; marks a world point in ENU metres | All vector methods |
| `Rotation(pitch=0.0, yaw=0.0, roll=0.0)` | `pitch`, `yaw`, `roll` in degrees | `matrix()` (3×3, columns forward/left/up), `get_forward_vector()`, `get_left_vector()`, `get_right_vector()`, `get_up_vector()`, `to_dict()`, `from_dict(d)` |
| `Transform(location=None, rotation=None)` | `location`, `rotation`; an omitted part becomes `Location()` / `Rotation()` | `transform_point(p)` body→world, `inverse_transform_point(p)` world→body, `get_matrix()` and `get_inverse_matrix()` (4×4), `get_forward_vector()`, `get_right_vector()`, `get_up_vector()`, `to_dict()`, `from_dict(d)` |
| `BoundingBox(location=None, extent=None, rotation=None)` | `location` is the box centre in the actor's body frame, `extent` the half sizes; `from_dict` does not read `rotation` | `get_local_vertices()` (8 corners), `get_world_vertices(actor_transform)`, `from_dict(d)` (reads `location` and `extent`; `rotation` stays identity) |
| `GeoLocation(latitude=0.0, longitude=0.0, altitude=0.0)` | `latitude`, `longitude` (degrees), `altitude` (metres), stored as given | No methods |

`Vector3D` supports `+`, `-`, unary `-`, `*` by a scalar on either side, `/` by a scalar, iteration over `(x, y, z)`
and equality by components, so `Location(1, 2, 3) == Vector3D(1, 2, 3)` is true. An operator returns the type of its
left operand: `Location + Vector3D` is a `Location`, `Vector3D + Location` a `Vector3D`. `Rotation` also compares by
components; `Transform`, `BoundingBox` and `GeoLocation` compare by identity. `repr` prints
`Vector3D(x=1.000, y=2.000, z=3.000)` (or `Location(...)`), `Rotation(pitch=0.000, yaw=90.000, roll=0.000)`,
`Transform(Location(...), Rotation(...))`, `BoundingBox(location=..., extent=...)` and
`GeoLocation(latitude=40.7831000, longitude=-73.9712000, altitude=0.00)`.

## Camera geometry and labels

| Function | Returns | Meaning |
|---|---|---|
| `camera_intrinsics(width, height, fov)` | 3×3 `List[List[float]]` | Pinhole `K` for a horizontal `fov` in degrees: `f = width / (2·tan(fov/2))`, principal point at the image centre |
| `project_point(point, camera, width, height, fov)` | `Optional[(u, v, depth)]` | World point to pixels with a top-left origin; `None` when the camera-space x is at most `1e-6` (the point is behind the camera). The camera looks along +x, image right is −y and image down is −z; `depth` is the camera-space x in metres |
| `project_bbox(actor_transform, bbox, camera, width, height, fov)` | `Optional[[x, y, w, h]]` | Box around the eight projected corners, clipped to the image; `None` if any corner is behind the camera or the clipped box is empty |
| `draw_boxes_rgb(image, labels, color_of=None, thickness=2)` | `(H, W, 3)` `ndarray` | Copies `image.to_numpy()[..., :3]` and draws each `[x, y, w, h]`; needs numpy, which it imports first, so without it Python raises its own `ModuleNotFoundError`; the default colour is `(255, 60, 60)` |
| `label_vertices(label)` | `Optional[List[Location]]` | The eight world corners of a label's 3D box, built around its bottom centre (`location` is on the ground, `extent` are half sizes, x along the heading); `None` without `location` or `extent` |
| `kitti_calib(width, height, fov)` | `str` | KITTI calib text: `P0`–`P3` are `K` with a zero fourth column, `R0_rect`, `Tr_velo_to_cam` and `Tr_imu_to_velo` are identity (the labels are already in the camera frame) |
| `kitti_object(label, camera, types=None)` | `Optional[str]` | One KITTI `label_2` line; `None` for a class missing from `types`, a label without a 3D pose, or a box centre with `z <= 0` |

### `spatialtwin.util.CocoWriter`

`CocoWriter(classes, thing_only=True)`.

| Attribute | Meaning |
|---|---|
| `categories` | Classes with `id > 0`, filtered to `isthing` when `thing_only` is true; each row is `{id, name, supercategory}`, where `supercategory` is `"thing"` or `"stuff"` |
| `images` | Rows filled by `add`: `{id, file_name, width, height, frame}` |
| `annotations` | Rows filled by `add`, described below |

| call | what it does |
|---|---|
| `add(file_name, labels, width, height, frame=0, min_area=0) -> int` | Appends an image and its annotations, skipping labels whose `class_id` is not a category or whose `area` is below `min_area`; returns the image id (1 for the first frame) |
| `save(path) -> str` | Writes `{info, images, annotations, categories}` as JSON and returns `path` |

Each annotation has `id`, `image_id`, `category_id`, `bbox` (the visible box), `area`, `iscrowd: 0`,
`instance_id`, `truncated`, and when the label has them `amodal_bbox`, `occlusion` and `actor_id`.

### KITTI helpers

`KITTI_TYPES = {"car": "Car", "truck": "Truck", "bus": "Bus", "pedestrian": "Pedestrian"}`.

`kitti_object` writes: `type`, `truncated` (0/1), `occluded` (0 below 0.1 occlusion, 1 below 0.5, 2 above, 3 when the
label has no amodal `occlusion`), `alpha`, the visible 2D box as `left top right bottom`, dimensions
`height width length` from twice the half extents, the bottom centre in camera coordinates (`x` right, `y` down,
`z` forward) and `rotation_y`. The heading is projected onto the camera's x–z plane, so a pitched camera is treated as
approximately level; `alpha` is `rotation_y` minus `atan2(x, z)`, wrapped to [−π, π).

## `spatialtwin.png`

| Function | Returns | Meaning |
|---|---|---|
| `encode_png(width, height, data, channels=4, bitdepth=8, level=6)` | `bytes` | PNG bytes; `channels` must be 1–4 (colour type 0, 4, 2 or 6) and `data` length must equal `width·height·channels·bitdepth/8` |
| `write_png(path, width, height, data, channels=4, bitdepth=8)` | `str` | Writes `encode_png`'s bytes and returns `path` |

For `bitdepth=16`, samples must already be big-endian. Rows are top-down, each with filter type 0; the IDAT chunk is
zlib-compressed at `level` (default 6). The writer needs only `zlib` and `struct`.

## Errors

| Exception | Raised by | Meaning |
|---|---|---|
| `ImportError` | `to_numpy()` and the other numpy-backed helpers | numpy is not installed: `"<method> needs numpy (pip install numpy)"` |
| `ModuleNotFoundError` | `draw_boxes_rgb` | numpy is not installed: Python's own `No module named 'numpy'`, because `draw_boxes_rgb` imports numpy before it reaches `to_numpy()` |
| `ValueError` | `encode_png`, `write_png` | A channel count outside 1–4, or a data length that does not match `width·height·channels·bitdepth/8` |
| `ValueError` | Any `Client` call whose params hold a NaN or infinity | Raised before sending, by `json.dumps(..., allow_nan=False)` in `PythonAPI/spatialtwin/transport.py`, with the method and the first non-finite path in the message |

For the data classes these helpers consume, see [Sensors](/reference/python-api/sensors); for the frame conventions,
see [Map](/reference/python-api/map#geo-frame).
