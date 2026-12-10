---
title: "Python API: Utilities"
kind: reference
---

# Python API: Utilities

`spatialtwin.geometry`, the `spatialtwin.util` module and the `spatialtwin.png` writer: plain Python value objects, camera
projection, dataset writers and a dependency-free PNG encoder. Everything here is client-side, so it behaves the same
on the browser, UE5 and Omniverse backends.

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

![Geometry values, camera projection, dataset writers and the PNG encoder](/diagrams/apiref-utilities.svg)

*All three stages are client-side. Body and world conversions use the same matrix as the server's transforms.*

## Geometry

The world frame is ENU metres: **x east, y north, z up**. The body frame of actors and sensors is **x forward, y left,
z up**; a camera looks along its +x. Rotations are degrees: yaw counter-clockwise from east, pitch nose-up positive,
roll right-side-down positive.

| Class | Fields | Methods |
|---|---|---|
| `Vector3D(x=0.0, y=0.0, z=0.0)` | `x`, `y`, `z`, cast with `float()` | `length()`, `squared_length()`, `distance(o)`, `distance_2d(o)`, `dot(o)`, `cross(o)`, `make_unit_vector()` (zero for a zero vector), `to_dict()` (`{x, y, z}`), `from_dict(d)` (a missing key is `0.0`) |
| `Location(x=0.0, y=0.0, z=0.0)` | A `Vector3D` subclass with no added members | All vector methods; marks a world point in ENU metres |
| `Rotation(pitch=0.0, yaw=0.0, roll=0.0)` | `pitch`, `yaw`, `roll` in degrees | `matrix()` 3×3 body-to-world `Rz(yaw)·Ry(−pitch)·Rx(roll)`, columns forward/left/up; `get_forward_vector()`, `get_left_vector()`, `get_right_vector()`, `get_up_vector()`; `to_dict()`, `from_dict(d)` |
| `Transform(location=None, rotation=None)` | `location`, `rotation`; omitted parts become `Location()` / `Rotation()` | `transform_point(p)` body→world, `inverse_transform_point(p)` world→body, `get_matrix()` and `get_inverse_matrix()` 4×4, the three vector getters, `to_dict()`, `from_dict(d)` |
| `BoundingBox(location=None, extent=None, rotation=None)` | `location` is the box centre in the actor's body frame; `extent` holds half sizes | `get_local_vertices()` (8 corners), `get_world_vertices(actor_transform)`, `from_dict(d)` (reads `location` and `extent`; `rotation` stays identity) |
| `GeoLocation(latitude=0.0, longitude=0.0, altitude=0.0)` | `latitude`, `longitude` (degrees), `altitude` (metres), stored as given | — |

`Vector3D` supports `+`, `-`, unary `-`, `*` by a scalar on either side, `/` by a scalar, iteration over `(x, y, z)`,
and equality by components: `Location(1, 2, 3) == Vector3D(1, 2, 3)`. An operator returns the type of its left operand,
so `Location + Vector3D` is a `Location` and `Vector3D + Location` a `Vector3D`. `Rotation` also compares by components;
`Transform`, `BoundingBox` and `GeoLocation` compare by identity. `repr` shows `Vector3D(x=1.000, y=2.000, z=3.000)`
(`Location(...)` for a location), `Rotation(pitch=0.000, yaw=90.000, roll=0.000)`, `Transform(Location(...), Rotation(...))`,
`BoundingBox(location=..., extent=...)` and `GeoLocation(latitude=40.7831000, longitude=-73.9712000, altitude=0.00)`.

## Projection and labels

| Function | Returns | Meaning |
|---|---|---|
| `camera_intrinsics(width, height, fov)` | 3×3 `List[List[float]]` | Pinhole `K` for a horizontal `fov` in degrees: `f = width / (2·tan(fov/2))`, principal point at the image centre |
| `project_point(point, camera, width, height, fov)` | `Optional[(u, v, depth)]` | World point to pixels with a top-left origin; `None` when the point is behind the camera. Camera looks along +x, image right is −y and down is −z; `depth` is the camera-space x |
| `project_bbox(actor_transform, bbox, camera, width, height, fov)` | `Optional[[x, y, w, h]]` | Box around the eight projected corners, clipped to the image; `None` if any corner is behind the camera or the clipped box is empty |
| `draw_boxes_rgb(image, labels, color_of=None, thickness=2)` | `(H, W, 3)` `ndarray` | Copies the image's RGB and draws each `[x, y, w, h]`; needs numpy; the default colour is `(255, 60, 60)` |
| `label_vertices(label)` | `Optional[List[Location]]` | The eight world corners of a label's 3D box, built around its bottom centre; `None` without `location` or `extent` |
| `kitti_calib(width, height, fov)` | `str` | KITTI calib text: `P0`–`P3`, identity `R0_rect`, identity `Tr_velo_to_cam`, identity `Tr_imu_to_velo` |
| `kitti_object(label, camera, types=None)` | `Optional[str]` | One KITTI `label_2` line; `None` for an unknown class, no 3D pose, or a box centre behind the camera |

### `spatialtwin.util.CocoWriter`

`CocoWriter(classes, thing_only=True)`.

| Attribute | Meaning |
|---|---|
| `categories` | Classes with `id > 0`, filtered to `isthing` when `thing_only` is true; each has `id`, `name`, `supercategory` |
| `images`, `annotations` | Filled by `add` |

| call | what it does |
|---|---|
| `add(file_name, labels, width, height, frame=0, min_area=0) -> int` | Appends an image and its annotations, skipping labels outside the category set or below `min_area`; returns the image id |
| `save(path) -> str` | Writes `{info, images, annotations, categories}` as JSON and returns `path` |

Each annotation has `id`, `image_id`, `category_id`, `bbox` (the visible box), `area`, `iscrowd: 0`,
`instance_id`, `truncated`, and when available `amodal_bbox`, `occlusion` and `actor_id`.

### KITTI helpers

`KITTI_TYPES = {"car": "Car", "truck": "Truck", "bus": "Bus", "pedestrian": "Pedestrian"}`.

`kitti_object` emits `type`, `truncated` (0/1), `occluded` (0 below 0.1 occlusion, 1 below 0.5, 2 above, 3 when the
camera did not measure amodal occlusion), `alpha`, the visible 2D box as `left top right bottom`, dimensions
`height width length` from twice the half extents, the bottom centre in camera coordinates (`x` right, `y` down,
`z` forward), and `rotation_y`. A box centre with `z <= 0` produces `None`; heading is projected onto the camera's
x–z plane, so a pitched camera is treated as approximately level.

## `spatialtwin.png`

| Function | Returns | Meaning |
|---|---|---|
| `encode_png(width, height, data, channels=4, bitdepth=8, level=6)` | `bytes` | PNG bytes; `channels` must be 1–4 and `data` length must equal `width·height·channels·bitdepth/8` |
| `write_png(path, width, height, data, channels=4, bitdepth=8)` | `str` | Writes the encoded bytes and returns `path` |

For `bitdepth=16`, samples must already be big-endian. Rows are top-down, with filter type 0. The writer needs only
`zlib` and `struct`.

## Errors

| Exception | Raised by | Meaning |
|---|---|---|
| `ImportError` | `to_numpy()` and the other numpy-backed helpers | numpy is not installed: `"<method> needs numpy (pip install numpy)"` |
| `ModuleNotFoundError` | `draw_boxes_rgb` | Imports numpy directly, so the message is Python's own (`No module named 'numpy'`); it is an `ImportError` subclass |
| `ValueError` | `encode_png`, `write_png` | Unsupported channel count, or a data length that does not match the declared size |
| `ValueError` | Any API call built from these objects | A non-finite float in a `Location`, `Transform`, `Vector3D` or plain float argument, named in the message before anything is sent |

Everything on this page is evaluated in Python, so no backend changes these results. For the data classes these
helpers consume, see [Sensors](/reference/python-api/sensors); for the frame conventions, see
[Map](/reference/python-api/map#geo-frame).
