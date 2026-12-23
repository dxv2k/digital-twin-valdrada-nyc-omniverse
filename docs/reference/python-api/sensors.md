---
title: "Python API: Sensors"
kind: reference
---

# Python API: Sensors

`spatialtwin.actors.Sensor` and `spatialtwin.sensor_data`: five camera blueprints and one radar blueprint, one callback per delivered frame, and
a `SensorData` subclass per output format. The renderer produces the planes; the core groups the sensors, converts the
label rows to the API's form, and sends one `sensor` event per sensor; the client wraps the event and dispatches it on the
transport reader thread.

```mermaid
sequenceDiagram
  participant S as Script
  participant C as Core
  participant R as Renderer
  S->>C: sensor.listen (id)
  C-->>S: needs_renderer error when no attached renderer serves it, and listen stops here
  S->>C: world.tick()
  C->>C: group due sensors by parent, relative transform, fov, image size
  C->>R: render.capture (outputs, width, height, camera)
  R-->>C: render.result (+ rgba8, class_u8, instance_rgba8, depth_f32 planes, labels)
  C-->>S: sensor event (format, blob, labels)
  Note over S: the transport reader thread runs sensor_data.from_event, then your callback
```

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

![One capture at one pose: the RGB plane, the semantic plane and the depth plane, all from the same frame and sensor group](/img/howto/capture-planes.png)

## Camera blueprints

| Blueprint id | `outputs` | Python class |
|---|---|---|
| `sensor.camera.rgb` | `rgb` | `Image` |
| `sensor.camera.semantic_segmentation` | `semantic` | `SemanticSegmentationImage` |
| `sensor.camera.instance_segmentation` | `instance`, `labels` | `InstanceSegmentationImage` |
| `sensor.camera.depth` | `depth` | `DepthImage` |
| `sensor.camera.bounding_boxes` | `labels` | `BoundingBoxes` |

The radar blueprint:

| Blueprint id | `outputs` | Python class |
|---|---|---|
| `sensor.radar.uwb` | `cir` | `RadarCIR` ([UWB radar](/reference/uwb-radar)) |

### Camera attributes

| Attribute | Default | Meaning |
|---|---|---|
| `fov` | `90` | Horizontal field of view, degrees |
| `image_size_x`, `image_size_y` | server `--res` (`1280`, `720` on the headless core) | Integer pixels of a label or depth camera. An RGB camera is forced to the server `--res` at spawn whatever you set (`spawnSensor` in `sim/api/bridge.js`); the other cameras keep what you gave, and the renderer clamps it, see [Image size](#image-size-and-the-backend-limit) |
| `sensor_tick` | `0.0` | Seconds between frames; 0 means every tick |
| `amodal` | `0` | How many of the largest objects also get an amodal box and occlusion value; about 5 ms each. The Omniverse client measures them only when the renderer starts with `--amodal-cuboid` |
| `min_pixels` | `30` | Smallest visible area, in pixels, that receives a label |
| `role_name` | `""` | Stored on the actor, otherwise unused by a sensor |
| `exposure_mode` | `"auto"` | RGB only; `"manual"` uses the time of day's fixed exposure, any other value becomes `"auto"`. The Omniverse client applies it (`env.ExposureController`) |
| `exposure_compensation` | `0.0` | RGB only, EV; added to the camera's exposure. Same support as `exposure_mode` |
| `render_mode` | `"raster"` | RGB only: a depth, label or segmentation blueprint has no such attribute and ignores it. `"raster"` or `"pathtrace"`; any other value becomes `"raster"` at spawn, without an error. See [Path tracing](#path-tracing-render-mode-and-samples-per-pixel) |
| `samples_per_pixel` | `64` | RGB only. An integer clamped to 1–4096 at spawn (`0` becomes `1`, `99999` becomes `4096`); the path tracer's samples when `render_mode="pathtrace"`, unused otherwise. See [Path tracing](#path-tracing-render-mode-and-samples-per-pixel) |

Cameras with the same parent, relative transform, `fov` and image size share one capture per tick. The primary camera
is the first listening RGB camera, else the first listening camera, else the first RGB camera; when there is none, the
core's view is the spectator. The primary group is sent first with `primary: true`.

### Path tracing: `render_mode` and `samples_per_pixel`

`render_mode="pathtrace"` asks the renderer for a path-traced RGB plane. The mode and the samples come from the group's
RGB camera (a group is the cameras with the same parent, relative transform, `fov` and image size), and the core sends
them to the renderer as the capture's `mode` and `spp`; a `raster` camera sends neither. The other planes of that capture
(depth, semantic, instance) stay raster at the same pose. A path-traced capture waits 180 s plus `spp` seconds for its
answer before `renderer_timeout`.

| Backend | `render_mode="pathtrace"` | `samples_per_pixel` | Where you see it |
|---|---|---|---|
| Omniverse | Served: Kit switches to the RTX path tracer (`/rtx/rendermode = PathTracing`, 3 bounces, OptiX denoiser on the last sample, a fresh accumulation per capture) for the RGB step and back | Sent as `spp`, 1–4096. One Kit frame adds at most 32 samples and the total is rounded up to a whole number of frames (`pt_spp_split`), so `spp_rendered` can exceed `spp` | `last_tick["timing"]["sensors"][i]["renderer"]`: `spp` (requested), `spp_rendered`, `spp_per_frame`, `pt_frames`, `denoise`, `render_mode` |

```python
bp = world.get_blueprint_library().find("sensor.camera.rgb")
bp.set_attribute("render_mode", "pathtrace")
bp.set_attribute("samples_per_pixel", 128)
cam = world.spawn_actor(bp, relative_transform, attach_to=car)
cam.attributes["render_mode"], cam.attributes["samples_per_pixel"]    # ("pathtrace", 128)
cam.listen(lambda image: image.save_to_disk("out/%06d_pt.png" % image.frame))
world.tick()
world.last_tick["timing"]["sensors"][0]["renderer"].get("spp_rendered")   # Omniverse: 128
```

### Image size and the backend limit

The Python client and the core pass `image_size_x`/`image_size_y` on unchanged; the limit is the renderer's. An RGB camera
is not affected: it always renders at the core's view size. The renderer's `RendererInfo.max_size` is what it declares
(Omniverse: `(3840, 2160)`); the table is what it accepts: `Capturer._clamp_size` clamps each side to 1–8192.
`SensorData.width` and `height` are the size the renderer delivered, so they differ from the request only after a clamp.

| Requested | Omniverse |
|---|---|
| 640×360, 960×540, 1920×1080, 3840×2160 | delivered as one render product |
| 3841×2160, 3840×2161, 4000×2200 | delivered as one render product (no side above 4096) |
| 8192×8192 | a side above 4096: rendered as equal tiles of at most 4096 and stitched (non-RGB cameras) |
| a side above 8192 | clamped to 8192, then tiled as above |

On a 24 GB RTX 3090 one Omniverse render product of 4096×4096 used 15,976 MiB and 6144×6144 as one product ran the GPU
out of memory and killed Kit (a limit near 5120×5120 is an estimate from those two points, not a measurement). That is why
the renderer tiles every capture with a side above 4096 and refuses with a transient `internal` only when a single
4096×4096 tile cannot be allocated (`how-to/run-omniverse-renderer`). `internal` is transient: by default `World.tick()`
does not raise it; the row stays in `last_tick["timing"]["sensors"]`.

## `spatialtwin.Sensor`

| call | what it does |
|---|---|
| `listen(callback) -> None` | Registers the callback locally, then asks the server to start. The callback runs on the client transport's reader thread once per delivered frame, before the producing `tick()` returns. The first semantic-segmentation `listen` fills `SemanticSegmentationImage.classes` from `World.get_semantic_classes()` when empty. A user exception is printed (`traceback.print_exc`) and does not kill the connection. On the headless core with no attached renderer the server call raises `needs_renderer`; the local registration is not rolled back, so `is_listening` stays `True` and the callback stays registered until `stop()` or `destroy()`. |
| `stop() -> None` | Asks the server to stop and removes the local listener |
| `is_listening` | Read-only property: whether a callback is registered |
| `destroy() -> bool` | Removes the listener, then destroys the actor |

If the core loses its only renderer while a sensor listens, the next tick reports `needs_renderer` for every sensor
that was listening at the server, RGB-only cameras included. A `listen()` that failed because no renderer was attached
never reached the server, so a tick does not report it.

### When the renderer cannot serve a sensor

One renderer serves a sensor group: the attached renderer that announces the most of the group's outputs. An output
it does not announce is missing for the group even when another attached renderer could produce it — the core never
splits one capture. A sensor with a missing output receives no event; the served sensors of the same tick have already
delivered.

| Failure | Default `tick()` | `tick(raise_on_sensor_error=True)` |
|---|---|---|
| `needs_renderer` — the chosen renderer lacks an output | Raises after the served sensors delivered, naming the sensor, needed outputs and what the renderer serves | Raises |
| `renderer_timeout`, `renderer_exiting`, `renderer_gone`, `internal` | Does not raise; stays in `last_tick["timing"]["sensors"]`, one throttled core warning per 5 s | Raises with that code |
| Asynchronous mode | No `tick()`; the core logs every failure and the sensor stays silent until served, retrying after `max(sensor_tick, 1)` s (a `sensor_tick` of 0.2 waits 1 s) | Same |

Only sensors this client listens to are checked, so another client's sensor cannot fail the tick. `last_tick` keeps one
row per failed sensor with `sensors` (`[id]`), `type_id`, `error`, `outputs`, `renderer` (or `null`), `available` and `message`.

### Timing of a capture

A sensor's data object carries no timing: `SensorData` has no timing attribute and the event carries none. The
milliseconds of the capture that produced it are in `world.last_tick["timing"]["sensors"]`, one row per sensor group:

| Key of the row | Present | Meaning |
|---|---|---|
| `sensors`, `switch` | always | The group's sensor ids; `true` when the group is not the primary camera's |
| `render_ms`, `total_ms`, `renderer`, `unserved` | a renderer served the group | The core's wall clock around the capture request, the group's total, the renderer's own timing block (`spp_rendered` is in it), and the outputs the chosen renderer did not serve |
| `ground_ms`, `ground_px` (inside `renderer`) | the core filled ground classes | Added by the core to a semantic plane |

The keys of the `renderer` block are on [Client and World](/reference/python-api/client-and-world#tick-diagnostics);
the complete list is in [Diagnostics and timing](/features/diagnostics-and-timing#the-renderer-s-timing-block).

## `spatialtwin.SensorData`

`spatialtwin.sensor_data.from_event(meta, blobs) -> SensorData` chooses the class from the event's `format` key
(`rgba8`, `class_u8`, `instance_rgba8`, `depth_f32`, `labels`, else the base `SensorData`); `SensorData(meta, blobs)`
reads `meta` and takes the first blob as `raw_data`. `repr` is `Image(frame=3, 1280x720, sensor=104)`.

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
| `Image` | `rgba8`, `rgb` | `raw_data` RGBA; `to_numpy() -> (H, W, 4) uint8` (a read-only view of `raw_data`); `save_to_disk(path, alpha=False)` writes PNG, RGB or RGBA |
| `SemanticSegmentationImage` | `class_u8`, `semantic` | Class attribute `classes` (`[{id, name, rgb, isthing}]`); `to_numpy() -> (H, W) uint8`; `colorize(classes=None) -> bytes` in the palette; `save_to_disk(path, colorize=True)` palette PNG, or raw ids as an 8-bit gray PNG |
| `InstanceSegmentationImage` | `instance_rgba8`, `instance` | Inherits `BoundingBoxes` (`labels`, `camera`, `classes`, `filter`); `instance_ids() -> (H, W) uint32`, 0 for background and stuff; `mask(label_or_id) -> (H, W) bool`; `save_to_disk(path, labels=True)` writes the codes as an RGB PNG and the labels as JSON beside it |
| `DepthImage` | `depth_f32`, `depth` | `depth_max` (float, the sky value; the renderer reports `min(far, 1000)` m on Omniverse; `1000.0` when the event carries no `depth_max` key); `to_numpy() -> (H, W) float32` (read-only); `to_array() -> array.array('f')`; `save_to_disk(path)`: `.pfm` and `.npy` exact, `.png` 16-bit millimetres saturating at 65.535 m; `.npy` and `.png` need numpy, and any other extension is written as the 16-bit PNG |
| `BoundingBoxes` | `labels`, `bounding_boxes` | `labels: List[ObjectLabel]`; `camera`; `classes`; `filter(classes=None, min_area=0, actors_only=False)`; `to_dict()`; `save_to_disk(path)` JSON |
| `RadarCIR` | `cir_c64`, `cir` | `to_numpy()`, `range_bins()`, `tau0`, `fc`, `bw`, `rx_ant`, `tx_ant`, `taps`, `truth` ([UWB radar](/reference/uwb-radar#radarcir)) |

Depths are float32 metres along the camera's view axis, rows top to bottom; sky is `depth_max`. `.pfm` is written with
a `Pf` header, scale `-1.0`, rows bottom-up; `.npy` and `.png` are top-down. `filter(classes=...)` matches
`ObjectLabel.class_name` strings, not ids; `min_area` applies after the renderer's `min_pixels`.

Instance codes: a pixel's `(r, g, b)` is `code = r | g << 8 | b << 16`, and `id = code × ID_INV mod ID_MOD`; the encoder side is `code = id × ID_MUL mod ID_MOD`. `spatialtwin.sensor_data` exports `ID_MUL = 3635641`, `ID_INV = 5029001` and `ID_MOD = 1 << 24`; `instance_ids()` applies them.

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
| `to_dict() -> dict` | — | A JSON-ready dict of the fields above, with the key `class_name`, and `location` and `extent` only when set |

The Omniverse client emits rows for vehicles (`location`, `yaw`, `extent`) and walkers (`location`, `extent`); static
scenery has no label row and appears only in the semantic and instance planes. `ObjectLabel(d)` is built from an event's
label row (its class key is `class`);
`repr` is
`ObjectLabel(car id=7 actor=5 bbox=[10, 20, 30, 40] occl=None)`.

### Label camera block

`BoundingBoxes.camera` and `BoundingBoxes.to_dict()["camera"]` hold the label pass's camera in the renderer frame
(**x east, y up, z south**). `to_dict()` also carries `frame`, `timestamp`, `width`, `height`, `fov`,
`sensor_transform` in the API frame, and `objects` (the labels' `to_dict()` rows).

| Keys | Meaning |
|---|---|
| `pos`, `quat` | Camera position `[x, y, z]` and rotation quaternion `[x, y, z, w]` |
| `yaw`, `pitch`, `roll` | Euler angles, radians |
| `fov_y_deg`, `aspect` | Vertical field of view in degrees; width / height |
| `near`, `far` | Clip planes, metres |
| `K` | 3×3 pinhole intrinsics computed from the vertical FOV |
| `lonlat` | Camera position as `[lon, lat]` in WGS84 |

## Render mode and samples reach the renderer

`render_mode` and `samples_per_pixel` reach the renderer in the `render.capture` message (`mode`, `spp`) through
`spawnSensor()`. See [Render protocol](/reference/render-protocol) for the renderer plane formats, and
[API on the core and the Omniverse renderer](/reference/api-per-backend) for what each camera attribute does on the
Omniverse renderer.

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
| `renderer_timeout`, `renderer_exiting`, `renderer_gone` | `World.tick()` with `raise_on_sensor_error=True` | No answer in 180 s plus `spp` seconds, shutdown, or disconnect |
| `ImportError` | `to_numpy()`, `instance_ids()`, `mask()`, `.npy`/`.png` depth | numpy is not installed: `"<method> needs numpy (pip install numpy)"` |
| `ModuleNotFoundError` | `draw_boxes_rgb` ([Utilities](/reference/python-api/utilities)) | Imports numpy directly, so the message is Python's own (`No module named 'numpy'`); it is an `ImportError` subclass |
| `ValueError` | `spatialtwin.png.encode_png` | Unsupported channel count, or data length not equal to `width·height·channels·bitdepth/8` |

Codes, backend routing and the full `last_tick` row are in [Errors](/reference/errors) and
[API on the core and the Omniverse renderer](/reference/api-per-backend#sensors-and-camera-attributes).
