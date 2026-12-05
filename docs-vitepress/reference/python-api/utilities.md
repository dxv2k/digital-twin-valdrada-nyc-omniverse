---
title: "Python API: Utilities"
kind: reference
---

# Python API: Utilities

`valdrada.geometry`, the `valdrada.util` module and the `valdrada.png` writer. Geometry values are plain Python
objects; `to_dict` / `from_dict` use the wire protocol's field names.

## `valdrada.Vector3D`

`Vector3D(x: float = 0.0, y: float = 0.0, z: float = 0.0)`

| Name | Type | Default | Meaning |
|---|---|---|---|
| `x`, `y`, `z` | `float` | `0.0` | Components in the enclosing frame |

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `length` | `()` | `float` | Euclidean length |
| `squared_length` | `()` | `float` | `x² + y² + z²` |
| `distance` | `(other: Vector3D)` | `float` | 3D distance |
| `distance_2d` | `(other: Vector3D)` | `float` | Distance in the x–y plane |
| `dot` | `(other: Vector3D)` | `float` | Dot product |
| `cross` | `(other: Vector3D)` | `Vector3D` | Cross product |
| `make_unit_vector` | `()` | `Vector3D` | Unit vector; `(0, 0, 0)` for a zero vector |
| `to_dict` | `()` | `{x, y, z}` | Plain dict |
| `from_dict` | `(d: dict)` (classmethod) | `Vector3D` | Missing keys default to 0 |

Operators: `+`, `-`, unary `-`, `*` by a scalar (both sides), `/` by a scalar, iteration over `(x, y, z)`, equality
by components.

```python
forward = valdrada.Vector3D(1, 0, 0)
print(forward.length())   # 1.0
```

## `valdrada.Location`

A `Vector3D` subclass with no added members, used to mark a world point in ENU metres.

## `valdrada.Rotation`

`Rotation(pitch: float = 0.0, yaw: float = 0.0, roll: float = 0.0)`

| Name | Type | Default | Meaning |
|---|---|---|---|
| `pitch` | `float` | `0.0` | Degrees, nose-up positive |
| `yaw` | `float` | `0.0` | Degrees, counter-clockwise from east |
| `roll` | `float` | `0.0` | Degrees, right-side-down positive |

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `matrix` | `()` | 3×3 `List[List[float]]` | Body-to-world rotation, `Rz(yaw) · Ry(−pitch) · Rx(roll)`; columns are forward, left, up |
| `get_forward_vector` | `()` | `Vector3D` | Body +x in the world |
| `get_left_vector` | `()` | `Vector3D` | Body +y in the world |
| `get_right_vector` | `()` | `Vector3D` | `−get_left_vector()` |
| `get_up_vector` | `()` | `Vector3D` | Body +z in the world |
| `to_dict` / `from_dict` | `(d: dict)` | `{pitch, yaw, roll}` / `Rotation` | Wire form |

## `valdrada.Transform`

`Transform(location: Optional[Location] = None, rotation: Optional[Rotation] = None)`; omitted parts become
`Location()` / `Rotation()`.

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `transform_point` | `(p: Vector3D)` | `Location` | Body-frame point (x forward, y left, z up) to world |
| `inverse_transform_point` | `(p: Vector3D)` | `Vector3D` | World point to this transform's body frame |
| `get_matrix` | `()` | 4×4 `List[List[float]]` | Homogeneous body-to-world |
| `get_inverse_matrix` | `()` | 4×4 `List[List[float]]` | Homogeneous world-to-body |
| `get_forward_vector` | `()` | `Vector3D` | Delegates to `rotation` |
| `get_right_vector` | `()` | `Vector3D` | Delegates to `rotation` |
| `get_up_vector` | `()` | `Vector3D` | Delegates to `rotation` |
| `to_dict` | `()` | `{location, rotation}` | Wire form |
| `from_dict` | `(d: dict)` (classmethod) | `Transform` | Missing parts default to identity |

## `valdrada.BoundingBox`

`BoundingBox(location: Optional[Location] = None, extent: Optional[Vector3D] = None, rotation: Optional[Rotation] = None)`.
`location` is the box centre in the actor's body frame; `extent` holds half sizes.

| Name | Type | Default | Meaning |
|---|---|---|---|
| `location` | `Location` | `Location()` | Centre in body frame |
| `extent` | `Vector3D` | `Vector3D()` | Half sizes along body x, y, z |
| `rotation` | `Rotation` | `Rotation()` | Box rotation |

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `get_local_vertices` | `()` | `List[Location]` (8) | Corners in body frame |
| `get_world_vertices` | `(actor_transform: Transform)` | `List[Location]` | Corners transformed to world |
| `from_dict` | `(d: dict)` (classmethod) | `BoundingBox` | Reads `location` and `extent`; `rotation` stays identity |

## `valdrada.GeoLocation`

`GeoLocation(latitude: float = 0.0, longitude: float = 0.0, altitude: float = 0.0)`

| Name | Type | Default | Meaning |
|---|---|---|---|
| `latitude` | `float` | `0.0` | Degrees |
| `longitude` | `float` | `0.0` | Degrees |
| `altitude` | `float` | `0.0` | Metres |

## `valdrada.util`

| Function | Signature | Returns | Meaning |
|---|---|---|---|
| `camera_intrinsics` | `(width: int, height: int, fov: float)` | 3×3 `List[List[float]]` | Pinhole `K` for a horizontal `fov` in degrees: `f = width / (2·tan(fov/2))`, principal point at the image centre |
| `project_point` | `(point: Location, camera: Transform, width: int, height: int, fov: float)` | `Optional[(u, v, depth)]` | World point to pixels; `None` when the point is behind the camera; camera looks along +x, image right is −y and down is −z |
| `project_bbox` | `(actor_transform: Transform, bbox: BoundingBox, camera: Transform, width: int, height: int, fov: float)` | `Optional[[x, y, w, h]]` | 2D box around the projected corners, clipped to the image; `None` if any corner is behind the camera or the clipped box is empty |
| `draw_boxes_rgb` | `(image: Image, labels, color_of=None, thickness: int = 2)` | `ndarray (H, W, 3)` | Copies the image's RGB and draws each `[x, y, w, h]`; needs numpy |
| `label_vertices` | `(label: ObjectLabel)` | `Optional[List[Location]]` | The 8 world corners of a label's 3D box; `None` without pose |
| `kitti_calib` | `(width: int, height: int, fov: float)` | `str` | KITTI calib text: `P0`–`P3`, identity `R0_rect`, identity `Tr_velo_to_cam`, identity `Tr_imu_to_velo` |
| `kitti_object` | `(label: ObjectLabel, camera: Transform, types: Optional[dict] = None)` | `Optional[str]` | One KITTI `label_2` line; `None` for an unknown class, no 3D pose, or a box centre behind the camera |

### `valdrada.util.CocoWriter`

`CocoWriter(classes: Sequence[dict], thing_only: bool = True)`

| Name | Type | Default | Meaning |
|---|---|---|---|
| `categories` | `List[dict]` | — | Classes with `id > 0`, filtered to `isthing` when `thing_only` is true |
| `images` | `List[dict]` | — | Added by `add` |
| `annotations` | `List[dict]` | — | Added by `add` |

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `add` | `(file_name: str, labels, width: int, height: int, frame: int = 0, min_area: int = 0)` | `int` | Appends an image and its annotations; returns the image id |
| `save` | `(path: str)` | `str` | Writes `{info, images, annotations, categories}` as JSON |

Each annotation has `id`, `image_id`, `category_id`, `bbox` (the visible box), `area`, `iscrowd: 0`,
`instance_id`, `truncated`, and when available `amodal_bbox`, `occlusion`, `actor_id`.

### KITTI helpers

`KITTI_TYPES = {"car": "Car", "truck": "Truck", "bus": "Bus", "pedestrian": "Pedestrian"}`.

`kitti_object` emits the fields `type`, `truncated` (0/1), `occluded` (0 visible, 1 partly, 2 largely, 3 unknown when
the camera did not measure amodal occlusion), `alpha`, the visible 2D box as `left top right bottom`, dimensions
`height width length`, the bottom centre in camera coordinates (`x` right, `y` down, `z` forward), and `rotation_y`.
A box centre with `z <= 0` produces `None`. Heading is projected onto the camera's x–z plane, so a pitched camera is
treated as approximately level.

## `valdrada.png`

| Function | Signature | Returns | Meaning |
|---|---|---|---|
| `encode_png` | `(width: int, height: int, data, channels: int = 4, bitdepth: int = 8, level: int = 6)` | `bytes` | PNG bytes; `channels` must be 1–4, `data` length must equal `width·height·channels·bitdepth/8` |
| `write_png` | `(path: str, width: int, height: int, data, channels: int = 4, bitdepth: int = 8)` | `str` | Writes the encoded bytes and returns `path` |

For `bitdepth=16`, samples must already be big-endian. `encode_png` raises `ValueError` for an unsupported channel
count or a data length that does not match the declared size. Rows are top-down, with filter type 0. The writer needs
only `zlib` and `struct`.

## Related

- [Sensors](/reference/python-api/sensors) for the data classes that consume these utilities.
- [Map](/reference/python-api/map) for `GeoLocation` conversions.
- [Explanation: Ground truth](/explanation/ground-truth) for why the API carries both 2D and 3D labels.
