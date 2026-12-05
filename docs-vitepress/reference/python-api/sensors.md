---
title: "Python API: Sensors"
kind: reference
---

# Python API: Sensors

`valdrada.actors.Sensor` and `valdrada.sensor_data`. A sensor is an `Actor` subclass created from one of the five
camera blueprints. The server produces pixels; the Python client receives one event per delivered frame and wraps it
in a `SensorData` subclass.

## Camera blueprints

| Blueprint id | `outputs` | Python class |
|---|---|---|
| `sensor.camera.rgb` | `rgb` | `Image` |
| `sensor.camera.semantic_segmentation` | `semantic` | `SemanticSegmentationImage` |
| `sensor.camera.instance_segmentation` | `instance`, `labels` | `InstanceSegmentationImage` |
| `sensor.camera.depth` | `depth` | `DepthImage` |
| `sensor.camera.bounding_boxes` | `labels` | `BoundingBoxes` |

### Camera attributes

| Name | Type | Default | Meaning |
|---|---|---|---|
| `fov` | `float` | `90` | Horizontal field of view, degrees |
| `image_size_x` | `int` | server `--res` width | Label image width; RGB cameras always render at the server resolution |
| `image_size_y` | `int` | server `--res` height | Label image height; RGB cameras always render at the server resolution |
| `sensor_tick` | `float` | `0.0` | Seconds between frames; 0 means every tick |
| `amodal` | `int` | `0` | How many of the largest objects also get an amodal box and an occlusion value; each costs about 5 ms |
| `min_pixels` | `int` | `30` | Smallest visible area, in pixels, that receives a label |
| `exposure_mode` | `str` | `"auto"` | RGB only: `"auto"` meters per frame, `"manual"` uses the time of day's fixed exposure |
| `exposure_compensation` | `float` | `0.0` | RGB only: exposure compensation in EV |
| `render_mode` | `str` | `"raster"` | Advertised as `"raster"` or `"pathtrace"`; see the warning below |
| `samples_per_pixel` | `int` | `64` | Advertised path-tracer sample count; see the warning below |

Cameras with the same parent, relative transform, `fov` and image size share one capture per tick. The **primary**
camera is the first listening RGB camera, else the first listening camera, else the first RGB camera, else the
spectator. Its image is the tick's own frame; every other pose is a camera switch.

::: warning `render_mode` is advertised but not applied
`blueprints()` in `client/src/api/bridge.js` puts `render_mode: "raster"` and `samples_per_pixel: 64` in the library,
but `spawnSensor()` does not copy either key onto the spawned sensor's attributes. The capture path (`runSensors`)
reads them from the sensor's attributes, so setting them through `ActorBlueprint.set_attribute` currently has no
effect. The render protocol itself supports `mode: "pathtrace"` (`core/api/render.mjs`).
:::

## `valdrada.Sensor`

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `listen` | `(callback: Callable[[SensorData], None])` | `None` | Starts delivery; the callback runs on the client transport's reader thread, once per delivered frame, before the `tick()` that produced it returns |
| `stop` | `()` | `None` | Asks the server to stop, removes the local listener |
| `is_listening` | `bool` (property) | — | Whether a callback is registered |
| `destroy` | `()` | `bool` | Removes the listener, then destroys the actor |

On the first `listen()` of a semantic-segmentation camera, the client fills `SemanticSegmentationImage.classes` from
`World.get_semantic_classes()` if it is still empty. A user exception in the callback is printed and does not kill the
connection.

`listen()` on the headless core without an attached renderer fails with `needs_renderer`; the core serves simulation
only. With a renderer client attached, the renderer produces the frame and the core relays it. If the core loses its
only renderer while sensors are listening, the next tick reports `needs_renderer` for every one of them, RGB-only
cameras included.

## When the renderer cannot serve a sensor

One renderer serves a sensor group: the attached renderer that announces the most of the group's outputs in
`render.hello` (for example `rgb`, `depth` and `semantic` before Omniverse's M2). An output that renderer does not
announce is missing for the group even when another attached renderer could produce it; the hub never splits a capture
across renderers. A sensor with a missing output gets no frame. Instead of returning a successful tick that never
delivers, `World.tick()` raises `ValdradaError` after the tick's served sensors have delivered:

```python
try:
    world.tick()
except valdrada.ValdradaError as e:
    # needs_renderer: sensor 109 (sensor.camera.instance_segmentation) needs instance, labels:
    # renderer 'omniverse' serves depth, rgb, semantic but not instance, labels
    print(e.code, e.message)
```

By default the exception's code is `needs_renderer`: the chosen renderer does not announce the sensor's outputs. A
transient failure (`renderer_timeout` when the renderer never answered, `renderer_exiting` on shutdown,
`renderer_gone` on a disconnect, `internal`) does **not** raise by default: it stays in `last_tick["timing"]["sensors"]`
and the core logs one throttled warning (one line per failure per 5 s). Pass `world.tick(raise_on_sensor_error=True)`
to raise for every capture failure of this client's sensors, with the failure's own code. Only sensors this client
listens to are checked, so another client's sensor cannot fail this tick. `World.last_tick` keeps the whole answer: its
`timing.sensors` carries one entry per failed sensor with `sensors` (the id), `type_id`, `error`, `outputs`,
`renderer` (the chosen renderer, or `null` when none serves any of the group), `available` (what that renderer serves)
and a message, alongside the normal group timings.

A mixed group — cameras at one pose sharing one capture — is still served in part: the sensors the renderer can serve
deliver their frames, and only the sensors whose outputs are missing are reported. Stop or destroy the unsupported
sensor to continue ticking without it; `sensor.stop()` removes its listener, so later ticks no longer report it. In
asynchronous mode there is no `tick()` to raise; the core logs every failure and the sensor delivers no frame until a
renderer that serves it attaches, retrying after its `sensor_tick` or 1 s when that is 0.

A renderer that serves every output of a group produces no error entry for it: those sensors deliver as before.

## `valdrada.SensorData`

Common fields of every delivered measurement. Constructor: `SensorData(meta: dict, blobs)`; normally created by
`valdrada.sensor_data.from_event(meta, blobs)`.

| Name | Type | Default | Meaning |
|---|---|---|---|
| `frame` | `int` | `0` | Frame counter |
| `timestamp` | `float` | `0.0` | Simulated seconds |
| `sensor_id` | `int` | `0` | Actor id of the sensor |
| `type_id` | `str` | `""` | Sensor blueprint id |
| `transform` | `Transform` | identity | Sensor's world pose at capture |
| `width` | `int` | `0` | Image width, pixels |
| `height` | `int` | `0` | Image height, pixels |
| `fov` | `float` | `90.0` | Horizontal field of view, degrees |
| `raw_data` | `bytes` | `b""` | The first binary blob; layout depends on the subclass |

`from_event` chooses the class from the event's `format` key:

| `format` | Class |
|---|---|
| `rgba8` | `Image` |
| `class_u8` | `SemanticSegmentationImage` |
| `instance_rgba8` | `InstanceSegmentationImage` |
| `depth_f32` | `DepthImage` |
| `labels` | `BoundingBoxes` |
| anything else | `SensorData` |

### `valdrada.Image`

`sensor.camera.rgb`: 8-bit RGBA, row-major, top to bottom.

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `to_numpy` | `()` | `ndarray (H, W, 4) uint8` | Needs numpy |
| `save_to_disk` | `(path: str, alpha: bool = False)` | `str` | Writes PNG; RGB by default, RGBA with `alpha=True`; returns `path` |

### `valdrada.SemanticSegmentationImage`

`sensor.camera.semantic_segmentation`: one class id (0–255) per pixel.

| Name | Type | Default | Meaning |
|---|---|---|---|
| `classes` | `List[dict]` (class attribute) | `[]` | `[{id, name, rgb, isthing}]`, filled on first `listen` |
| `to_numpy` | `()` | `ndarray (H, W) uint8` | Class ids; needs numpy |
| `colorize` | `(classes: Optional[List[dict]] = None)` | `bytes` | RGB bytes in the class palette; pure Python |
| `save_to_disk` | `(path: str, colorize: bool = True)` | `str` | Palette RGB PNG, or an 8-bit gray PNG of raw ids with `colorize=False` |

### `valdrada.InstanceSegmentationImage`

`sensor.camera.instance_segmentation`: RGBA where the low 24 bits of `(r, g, b)` are an object's instance code, plus
the labels of every object in view. Inherits `BoundingBoxes`, so `labels`, `camera`, `classes` and `filter()` are
available.

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `instance_ids` | `()` | `ndarray (H, W) uint32` | Decoded instance ids; 0 is background/stuff; needs numpy |
| `mask` | `(label_or_id)` | `ndarray (H, W) bool` | True where the pixel belongs to that `ObjectLabel` or id; needs numpy |
| `save_to_disk` | `(path: str, labels: bool = True)` | `str` | Writes the code image as an RGB PNG and, when `labels=True`, the labels as JSON beside it |

### `valdrada.DepthImage`

`sensor.camera.depth`: float32 metres along the camera's view axis, row-major, top to bottom. Sky is `depth_max`.

| Name | Type | Default | Meaning |
|---|---|---|---|
| `depth_max` | `float` | `1000.0` | Metres stored where there is no geometry (sky) |
| `to_numpy` | `()` | `ndarray (H, W) float32` | Needs numpy |
| `to_array` | `()` | `array.array('f')` | Native float array; byte-swapped on big-endian hosts |
| `save_to_disk` | `(path: str)` | `str` | Format by extension: `.pfm` exact, `.npy` (numpy) exact, `.png` 16-bit millimetres clipped at 65.535 m (numpy) |

`.pfm` is written with a `Pf` header, scale `-1.0`, and rows bottom-up; `.npy` and `.png` store top-down rows.

### `valdrada.BoundingBoxes`

`sensor.camera.bounding_boxes`: the labels alone, with no image.

| Name | Type | Default | Meaning |
|---|---|---|---|
| `labels` | `List[ObjectLabel]` | `[]` | One entry per object in view |
| `camera` | `dict` | `{}` | Camera intrinsics and the renderer's view of the camera |
| `classes` | `List[dict]` | `[]` | Class table carried by the label pass |
| `filter` | `(classes=None, min_area: int = 0, actors_only: bool = False)` | `List[ObjectLabel]` | Class-name set, minimum visible area, and API actors only |
| `to_dict` | `()` | `dict` | Frame, timestamp, size, FOV, sensor transform, camera, objects |
| `save_to_disk` | `(path: str)` | `str` | JSON with the `to_dict()` content |

`filter(classes=...)` matches `ObjectLabel.class_name` strings, not class ids. `min_area` is a local filter after the
renderer's `min_pixels`.

The `camera` dict is the label pass's camera block:

| Key | Type | Meaning |
|---|---|---|
| `pos` | `[x, y, z]` | Camera position in the renderer's frame |
| `quat` | `[x, y, z, w]` | Camera rotation quaternion |
| `yaw`, `pitch`, `roll` | `float` | Euler angles, radians |
| `fov_y_deg` | `float` | Vertical field of view, degrees |
| `aspect` | `float` | Width / height |
| `near`, `far` | `float` | Clip planes |
| `K` | 3×3 `List[List[float]]` | Pinhole intrinsics computed from the vertical FOV |
| `lonlat` | `[lon, lat]` | Camera position in WGS84 |

`to_dict()` keys: `frame`, `timestamp`, `width`, `height`, `fov`, `sensor_transform`, `camera`, `objects`.

### `valdrada.ObjectLabel`

One object in the instance or bounding-box pass.

| Name | Type | Default | Meaning |
|---|---|---|---|
| `id` | `int` | — | Instance id; decodable from the instance image |
| `class_id` | `int` | — | Semantic class id |
| `class_name` | `str` | — | Semantic class name |
| `actor_id` | `int` | `0` | API actor id, or 0 for the background city |
| `bbox` | `List[int]` | — | `[x, y, w, h]` of the visible pixels, top-left origin |
| `amodal_bbox` | `List[int]` or `None` | `None` | Whole-object box when `amodal > 0` |
| `occlusion` | `float` or `None` | `None` | `1 − visible_area / amodal_area` when measured |
| `truncated` | `bool` | `False` | The visible box touches an image border |
| `area` | `int` | `0` | Number of visible pixels |
| `location` | `Location` or `None` | `None` | World point on the ground below the object's centre |
| `yaw` | `float` or `None` | `None` | Heading in degrees |
| `extent` | `Vector3D` or `None` | `None` | Half sizes; x along the heading, y across, z up |

| Name | Signature | Returns |
|---|---|---|
| `to_dict` | `()` | A JSON-ready dict of the fields above |

## Saving files

`SensorData._path()` substitutes the frame number when the path contains `%` (`path % self.frame`), so `%06d` and
`%d` both work, and creates parent directories. `save_to_disk` returns the written path except on
`InstanceSegmentationImage`, which returns the PNG path although it also writes the JSON.
`valdrada.png` is the dependency-free writer behind these methods.

## Related

- [Instance codes](/reference/instance-codes) for the encoding arithmetic.
- [Semantic classes](/reference/semantic-classes) for the class table.
- [Render protocol](/reference/render-protocol) for the renderer-to-core plane formats.
- [Capture rgb, semantic and depth](/how-to/capture-rgb-semantic-depth) for the workflow.
