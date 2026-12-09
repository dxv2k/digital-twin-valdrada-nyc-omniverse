---
title: "Python API: Sensors"
kind: reference
---

# Python API: Sensors

`spatialtwin.actors.Sensor` and `spatialtwin.sensor_data`: five camera blueprints, one callback per delivered frame, and a
`SensorData` subclass per output format. The server produces pixels; the client wraps each event and dispatches it on
the transport reader thread.

```python
bp = world.get_blueprint_library().find("sensor.camera.instance_segmentation")
bp.set_attribute("fov", 90)              # horizontal degrees
bp.set_attribute("image_size_x", 1280)   # label cameras; RGB always uses the server --res
bp.set_attribute("image_size_y", 720)
bp.set_attribute("sensor_tick", 0.0)     # seconds between frames; 0 = every tick
bp.set_attribute("amodal", 8)            # 8 largest objects, about 5 ms each

cam = world.spawn_actor(bp, relative_transform, attach_to=car)
cam.listen(lambda image: image.save_to_disk("out/%06d_instance.png" % image.frame))
world.tick()                             # the callback has run before this returns
cam.stop()
```

![Five camera blueprints, their outputs and data classes, and the callback path](/diagrams/apiref-sensors.svg)

*One event per due frame, wrapped in the class for the event's `format`. The callback runs on the transport reader
thread, before the producing tick returns.*

## Camera blueprints

| Blueprint id | `outputs` | Python class |
|---|---|---|
| `sensor.camera.rgb` | `rgb` | `Image` |
| `sensor.camera.semantic_segmentation` | `semantic` | `SemanticSegmentationImage` |
| `sensor.camera.instance_segmentation` | `instance`, `labels` | `InstanceSegmentationImage` |
| `sensor.camera.depth` | `depth` | `DepthImage` |
| `sensor.camera.bounding_boxes` | `labels` | `BoundingBoxes` |

### Camera attributes

| Attribute | Default | Meaning |
|---|---|---|
| `fov` | `90` | Horizontal field of view, degrees |
| `image_size_x`, `image_size_y` | server `--res` | Label-camera pixels; RGB cameras always render at the server `--res` |
| `sensor_tick` | `0.0` | Seconds between frames; 0 means every tick |
| `amodal` | `0` | How many of the largest objects also get an amodal box and occlusion value; about 5 ms each. **browser** measures with a second pass; **UE5** covers road users only; **Omniverse** is off unless the host runs `--amodal-cuboid` |
| `min_pixels` | `30` | Smallest visible area, in pixels, that receives a label |
| `exposure_mode` | `"auto"` | RGB only; `"manual"` uses the time of day's fixed exposure. Not served by the **browser**; served by **UE5** and **Omniverse** (M3) |
| `exposure_compensation` | `0.0` | RGB only, EV; added to the camera's exposure. Same backend support as `exposure_mode` |
| `render_mode` | `"raster"` | RGB only. Advertised as `"raster"` or `"pathtrace"`, but dropped at spawn on every backend; the Python API cannot select the path tracer |
| `samples_per_pixel` | `64` | RGB only. Advertised path-tracer sample count; dropped with `render_mode` on every backend |

Cameras with the same parent, relative transform, `fov` and image size share one capture per tick. The **primary**
camera is the first listening RGB camera, else the first listening camera, else the first RGB camera, else the
spectator; its image is the tick's own frame and every other pose is a camera switch.

### Image size and the backend limit

`image_size_x`/`image_size_y` are honoured by every non-RGB camera; RGB always renders at the server `--res`. The
declared ceilings differ, and Omniverse enforces its own per axis:

| Requested | Browser | UE5 | Omniverse |
|---|---|---|---|
| 640×360, 960×540, 1920×1080, 3840×2160 | render target of that size; no declared maximum | delivered | delivered |
| 3841×2160, 3840×2161, 4000×2200, 8192×8192 | no declared maximum; allocation is the only limit | clamped to 8192 per axis, no error | refused, transient `internal`, `renderer: capture N: WxH above max 3840x2160` |

The Omniverse ladder was observed on an RTX 3090 on 2026-12-08 with `conformance_sizes.py`; the 4K product is the
request that can exhaust GPU memory, so run the ladder last in a session. `internal` is transient: by default
`World.tick()` does not raise it; the row stays in `last_tick["timing"]["sensors"]`.

## `spatialtwin.Sensor`

| call | what it does |
|---|---|
| `listen(callback) -> None` | Registers the callback locally, then asks the server to start. The callback runs on the client transport's reader thread once per delivered frame, before the producing `tick()` returns. The first semantic-segmentation `listen` fills `SemanticSegmentationImage.classes` from `World.get_semantic_classes()` when empty. A user exception is printed and does not kill the connection. On the headless core with no attached renderer the server call raises `needs_renderer`; the local registration is not rolled back, so `is_listening` stays `True` and the callback stays registered until `stop()` or `destroy()`. |
| `stop() -> None` | Asks the server to stop and removes the local listener |
| `is_listening` | Read-only property: whether a callback is registered |
| `destroy() -> bool` | Removes the listener, then destroys the actor |

If the core loses its only renderer while sensors listen, the next tick reports `needs_renderer` for every listening
sensor, RGB-only cameras included.

### When the renderer cannot serve a sensor

One renderer serves a sensor group: the attached renderer that announces the most of the group's outputs. An output
it does not announce is missing for the group even when another attached renderer could produce it — the hub never
splits one capture. A sensor with a missing output receives no event; the served sensors of the same tick have already
delivered.

| Failure | Default `tick()` | `tick(raise_on_sensor_error=True)` |
|---|---|---|
| `needs_renderer` — the chosen renderer lacks an output | Raises after the served sensors delivered, naming the sensor, needed outputs and what the renderer serves | Raises |
| `renderer_timeout`, `renderer_exiting`, `renderer_gone`, `internal` | Does not raise; stays in `last_tick["timing"]["sensors"]`, one throttled core warning per 5 s | Raises with that code |
| Asynchronous mode | No `tick()`; the core logs every failure and the sensor stays silent until served, retrying after `sensor_tick` or 1 s when that is 0 | Same |

Only sensors this client listens to are checked, so another client's sensor cannot fail the tick. `last_tick` keeps one
row per failed sensor with `sensors` (`[id]`), `type_id`, `error`, `outputs`, `renderer` (or `null`) and `available`.

## `spatialtwin.SensorData`

`from_event(meta, blobs)` chooses the class from the event's `format` key (`rgba8`, `class_u8`, `instance_rgba8`,
`depth_f32`, `labels`, else the base `SensorData`).

| Field | Default | Meaning |
|---|---|---|
| `frame` | `0` | Frame counter |
| `timestamp` | `0.0` | Simulated seconds |
| `sensor_id` | `0` | Actor id of the sensor |
| `type_id` | `""` | Sensor blueprint id |
| `transform` | identity | Sensor's world pose at capture |
| `width`, `height` | `0` | Image size, pixels |
| `fov` | `90.0` | Horizontal field of view, degrees |
| `raw_data` | `b""` | First binary blob; layout depends on the subclass |

### Data classes

| Class | Format and source | Members |
|---|---|---|
| `Image` | `rgba8`, `rgb` | `raw_data` RGBA; `to_numpy() -> (H, W, 4) uint8`; `save_to_disk(path, alpha=False)` writes PNG, RGB or RGBA |
| `SemanticSegmentationImage` | `class_u8`, `semantic` | Class attribute `classes` (`[{id, name, rgb, isthing}]`); `to_numpy() -> (H, W) uint8`; `colorize(classes=None) -> bytes` in the palette; `save_to_disk(path, colorize=True)` palette PNG, or raw ids as an 8-bit gray PNG |
| `InstanceSegmentationImage` | `instance_rgba8`, `instance` | Inherits `BoundingBoxes` (`labels`, `camera`, `classes`, `filter`); `instance_ids() -> (H, W) uint32`, 0 for background and stuff; `mask(label_or_id) -> (H, W) bool`; `save_to_disk(path, labels=True)` writes the codes as an RGB PNG and the labels as JSON beside it |
| `DepthImage` | `depth_f32`, `depth` | `depth_max` (`1000.0` here; **Omniverse** reports its `far`, 20000 m by default); `to_numpy() -> (H, W) float32`; `to_array() -> array.array('f')`; `save_to_disk(path)`: `.pfm` and `.npy` exact, `.png` 16-bit millimetres saturating at 65.535 m; `.npy` and `.png` need numpy, and any other extension is written as the 16-bit PNG |
| `BoundingBoxes` | `labels`, `bounding_boxes` | `labels: List[ObjectLabel]`; `camera`; `classes`; `filter(classes=None, min_area=0, actors_only=False)`; `to_dict()`; `save_to_disk(path)` JSON |

Depths are float32 metres along the camera's view axis, rows top to bottom; sky is `depth_max`. `.pfm` is written with
a `Pf` header, scale `-1.0`, rows bottom-up; `.npy` and `.png` are top-down. `filter(classes=...)` matches
`ObjectLabel.class_name` strings, not ids; `min_area` applies after the renderer's `min_pixels`.

### `spatialtwin.ObjectLabel`

| Field | Default | Meaning |
|---|---|---|
| `id` | — | Instance id, decodable from the instance image |
| `class_id`, `class_name` | — | Semantic class id and name |
| `actor_id` | `0` | API actor id, or 0 for the background city |
| `bbox` | — | `[x, y, w, h]` in pixels from the top-left, around visible pixels only |
| `area`, `truncated` | `0`, `False` | Visible pixel count; the visible box touches an image border |
| `amodal_bbox`, `occlusion` | `None` | Whole-object box and `1 − visible / amodal area` when `amodal > 0` and the backend measures it |
| `location` | `None` | World point on the ground below the object's centre |
| `yaw`, `extent` | `None` | Heading in degrees; half sizes (x along the heading, y across, z up) |

Vehicles carry `location`, `yaw` and `extent`; pedestrians `location` and `extent`; trees and street furniture
`location` alone; buildings none of them. `to_dict()` returns a JSON-ready dict of the fields above.

### Label camera block

`BoundingBoxes.camera` and `BoundingBoxes.to_dict()["camera"]` hold the label pass's camera in the renderer frame
(**x east, y up, z south**). `to_dict()` also carries `frame`, `timestamp`, `width`, `height`, `fov` and
`sensor_transform` in the API frame.

| Keys | Meaning |
|---|---|
| `pos`, `quat` | Camera position `[x, y, z]` and rotation quaternion `[x, y, z, w]` |
| `yaw`, `pitch`, `roll` | Euler angles, radians |
| `fov_y_deg`, `aspect` | Vertical field of view in degrees; width / height |
| `near`, `far` | Clip planes, metres |
| `K` | 3×3 pinhole intrinsics computed from the vertical FOV |
| `lonlat` | Camera position as `[lon, lat]` in WGS84 |

## Backend behaviour

| Aspect | Browser | UE5 | Omniverse |
|---|---|---|---|
| Outputs advertised | The five fixed cameras; no handshake | `rgb` and `depth` always; `semantic` only if `M_client_semantic` is loaded, `instance` and `labels` only if `M_client_id` is | All five |
| `image_size_x/y` | Requested size; no declared maximum | Clamped to 1–8192 per axis | Declared `[3840, 2160]` and enforced per axis; above it a transient `internal` |
| `depth_max` | 1000 m | `min(far, 1000)` m | `far`, 20000 m by default |
| `amodal` | True measured amodal: occluders re-rendered away | Road users only; road users still occlude each other | Off by default; `--amodal-cuboid` unions visible pixels with the projected 3D cuboid |
| `exposure_mode`, `exposure_compensation` | Not served; fixed frame exposure | Served; meters median luma toward the time-of-day key | Served (M3); meters per group and writes the tonemap exposure |
| `instance` rows | Many static things; instanced thing pools inside 600 m | Road users only — vehicles, walkers and wheels | Actor-pool road users only; static scenery is code 0 |
| Core with no renderer | Not applicable: the page renders in-process | `listen` raises `needs_renderer`; a later tick reports it for every listening sensor | Same |

`render_mode` and `samples_per_pixel` are not applied on any backend: `blueprints()` advertises them, but
`spawnSensor()` does not copy either key, so the capture path never sends `mode`. See
[Render protocol](/reference/render-protocol) for the renderer plane formats.

## Saving files

`SensorData._path()` substitutes the frame number when the path contains `%` (`path % self.frame`), so `%06d` and `%d`
both work, and creates parent directories. `save_to_disk` returns the written path, except
`InstanceSegmentationImage.save_to_disk` returns the PNG path although it also writes the JSON. The dependency-free
`spatialtwin.png` writer is behind these methods.

## Errors

| Exception or code | Raised by | Meaning |
|---|---|---|
| `needs_renderer` | `Sensor.listen()`, `World.tick()` | No renderer serves the sensor group, or the chosen one lacks an output; `tick()` raises after served sensors delivered |
| `internal` | Capture above the Omniverse size ceiling | Transient; stays in `last_tick` unless `raise_on_sensor_error=True` |
| `renderer_timeout`, `renderer_exiting`, `renderer_gone` | `World.tick()` with `raise_on_sensor_error=True` | No answer in 180 s plus `spp × 1000` ms, shutdown, or disconnect |
| `ImportError` | `to_numpy()`, `instance_ids()`, `mask()`, `.npy`/`.png` depth | numpy is not installed: `"<method> needs numpy (pip install numpy)"` |
| `ModuleNotFoundError` | `draw_boxes_rgb` | Imports numpy directly, so the message is Python's own (`No module named 'numpy'`); it is an `ImportError` subclass |
| `ValueError` | `spatialtwin.png.encode_png` | Unsupported channel count, or data length not equal to `width·height·channels·bitdepth/8` |

Codes, backend routing and the full `last_tick` row are in [Errors](/reference/errors) and
[API behaviour per backend](/reference/api-per-backend#sensors-and-camera-attributes).
