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
| `image_size_x`, `image_size_y` | server `--res` (`1280`, `720` on the headless core) | Integer pixels of a label or depth camera. An RGB camera is forced to the server `--res` at spawn whatever you set; the other cameras keep what you gave, and the renderer clamps it, see [Image size](#image-size-and-the-backend-limit) |
| `sensor_tick` | `0.0` | Seconds between frames; 0 means every tick |
| `amodal` | `0` | How many of the largest objects also get an amodal box and occlusion value; about 5 ms each. **browser** measures with a second pass; **UE5** covers road users only; **Omniverse** is off unless the host runs `--amodal-cuboid` |
| `min_pixels` | `30` | Smallest visible area, in pixels, that receives a label |
| `role_name` | `""` | Stored on the actor, otherwise unused by a sensor |
| `exposure_mode` | `"auto"` | RGB only; `"manual"` uses the time of day's fixed exposure, any other value becomes `"auto"`. Not served by the **browser**; served by **UE5** and **Omniverse** (M3) |
| `exposure_compensation` | `0.0` | RGB only, EV; added to the camera's exposure. Same backend support as `exposure_mode` |
| `render_mode` | `"raster"` | RGB only: a depth, label or segmentation blueprint has no such attribute and ignores it. `"raster"` or `"pathtrace"`; any other value becomes `"raster"` at spawn, without an error. See [Path tracing](#path-tracing-render-mode-and-samples-per-pixel) |
| `samples_per_pixel` | `64` | RGB only. An integer clamped to 1–4096 at spawn (`0` becomes `1`, `99999` becomes `4096`); the path tracer's samples when `render_mode="pathtrace"`, unused otherwise. See [Path tracing](#path-tracing-render-mode-and-samples-per-pixel) |

Cameras with the same parent, relative transform, `fov` and image size share one capture per tick. The **primary**
camera is the first listening RGB camera, else the first listening camera, else the first RGB camera, else the
spectator; its image is the tick's own frame and every other pose is a camera switch.

### Path tracing: `render_mode` and `samples_per_pixel`

`render_mode="pathtrace"` asks the renderer for a path-traced RGB plane. The mode and the samples come from the group's RGB camera (a group is the cameras with the same parent, relative transform, `fov` and image size), and the core sends them to the renderer as the capture's `mode` and `spp`; a `raster` camera sends neither. The other planes of that capture (depth, semantic, instance) stay raster at the same pose. A path-traced capture waits `180 s + spp × 1000 ms` for its answer before `renderer_timeout`.

| Backend | `render_mode="pathtrace"` | `samples_per_pixel` | Where you see it |
|---|---|---|---|
| **Browser** | Not served: the attribute is stored and listed, nothing is sent, and the frame is the page's usual one | Stored only | Nothing changes in the image or the timing |
| **UE5** | Served: the RGB plane is path-traced | Sent as `spp`, 1–4096 | The `renderer` block of the group row, with UE5's usual keys |
| **Omniverse** | Served: Kit switches to the RTX path tracer (`/rtx/rendermode = PathTracing`, 3 bounces, OptiX denoiser on the last sample, a fresh accumulation per capture) for the RGB step and back | Sent as `spp`, 1–4096; samples are rendered in Kit frames of at most 32, so the count rendered is `spp` rounded up to a multiple of 32 | `last_tick["timing"]["sensors"][i]["renderer"]`: `spp` (requested), `spp_rendered`, `spp_per_frame`, `pt_frames`, `denoise`, `render_mode` |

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
is not affected: it always renders at the server `--res`. The renderer's `RendererInfo.max_size` is what it declares
(Omniverse: `(3840, 2160)`); the table is what it accepts. `SensorData.width` and `height` are the size the renderer
delivered, so they differ from the request only after a clamp.

| Requested | Browser | UE5 | Omniverse |
|---|---|---|---|
| 640×360, 960×540, 1920×1080, 3840×2160 | render target of that size; no declared maximum | delivered | delivered |
| 3841×2160, 3840×2161, 4000×2200, 8192×8192 | no declared maximum; allocation is the only limit | clamped to 8192 per axis, no error | delivered (clamped to 8192 per axis); a side above 4096 is rendered as tiles of at most 4096 and stitched (non-RGB cameras) |

On an RTX 3090 one Omniverse render product fits up to about 5120×5120; 6144×6144 as one product ran the GPU out of
memory and killed Kit, which is why the renderer tiles every capture with a side above 4096 and refuses with a transient
`internal` only when a single 4096×4096 tile cannot be allocated. `internal` is transient: by default `World.tick()`
does not raise it; the row stays in `last_tick["timing"]["sensors"]`.

## `spatialtwin.Sensor`

| call | what it does |
|---|---|
| `listen(callback) -> None` | Registers the callback locally, then asks the server to start. The callback runs on the client transport's reader thread once per delivered frame, before the producing `tick()` returns. The first semantic-segmentation `listen` fills `SemanticSegmentationImage.classes` from `World.get_semantic_classes()` when empty. A user exception is printed and does not kill the connection. On the headless core with no attached renderer the server call raises `needs_renderer`; the local registration is not rolled back, so `is_listening` stays `True` and the callback stays registered until `stop()` or `destroy()`. |
| `stop() -> None` | Asks the server to stop and removes the local listener |
| `is_listening` | Read-only property: whether a callback is registered |
| `destroy() -> bool` | Removes the listener, then destroys the actor |

If the core loses its only renderer while a sensor listens, the next tick reports `needs_renderer` for every sensor
that was listening at the server, RGB-only cameras included. A `listen()` that failed because no renderer was attached
never reached the server, so a tick does not report it.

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

### Timing of a capture

A sensor's data object carries no timing: `SensorData` has no timing attribute and the event carries none. The
milliseconds of the capture that produced it are in `world.last_tick["timing"]["sensors"]`, one row per sensor group:

| Key of the row | Backend | Meaning |
|---|---|---|
| `sensors`, `switch` | all | The group's sensor ids; `true` when the group is not the primary camera's |
| `rgb_ms` or `switch_ms`, `labels_ms`, `encode_send_ms`, `labels` | browser | The beauty-frame grab (or the camera switch), the label/depth/semantic pass, plane packing and sending, and the label pass's own timing |
| `render_ms`, `total_ms`, `renderer`, `unserved` | UE5, Omniverse | The core's wall clock around the capture request, the group's total, the renderer's own timing block (keys differ per backend; `spp_rendered` is in it), and the outputs the chosen renderer did not serve |
| `ground_ms`, `ground_px` (inside `renderer`) | UE5, Omniverse | Added by the core when it fills the ground classes of a semantic plane |

The keys of the `renderer` block per backend are on [Client and World](/reference/python-api/client-and-world#tick-diagnostics);
the complete lists are in [Diagnostics and timing](/features/diagnostics-and-timing#the-renderer-s-timing-block-per-backend).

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
| `DepthImage` | `depth_f32`, `depth` | `depth_max` (float, the sky value; the renderer reports `min(far, 1000)` m on UE5 and Omniverse, the browser 1000 m; `1000.0` when the event carries no `depth_max` key); `to_numpy() -> (H, W) float32` (read-only); `to_array() -> array.array('f')`; `save_to_disk(path)`: `.pfm` and `.npy` exact, `.png` 16-bit millimetres saturating at 65.535 m; `.npy` and `.png` need numpy, and any other extension is written as the 16-bit PNG |
| `BoundingBoxes` | `labels`, `bounding_boxes` | `labels: List[ObjectLabel]`; `camera`; `classes`; `filter(classes=None, min_area=0, actors_only=False)`; `to_dict()`; `save_to_disk(path)` JSON |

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

Vehicles carry `location`, `yaw` and `extent`; pedestrians `location` and `extent`; trees and street furniture
`location` alone; buildings none of them. `ObjectLabel(d)` is built from an event's label row (its class key is `class`);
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

## Backend behaviour

| Aspect | Browser | UE5 | Omniverse |
|---|---|---|---|
| Outputs advertised | The five fixed cameras; no handshake | `rgb` and `depth` always; `semantic` only if `M_client_semantic` is loaded, `instance` and `labels` only if `M_client_id` is | All five |
| `image_size_x/y` | Requested size; no declared maximum | Clamped to 1–8192 per axis | Declared `[3840, 2160]`, accepted up to 8192 per axis (non-RGB sides above 4096 are tiled) |
| `depth_max` | 1000 m | `min(far, 1000)` m | `min(far, 1000)` m |
| `amodal` | True measured amodal: occluders re-rendered away | Road users only; road users still occlude each other | Off by default; `--amodal-cuboid` unions visible pixels with the projected 3D cuboid |
| `exposure_mode`, `exposure_compensation` | Not served; fixed frame exposure | Served; meters median luma toward the time-of-day key | Served (M3); meters per group and writes the tonemap exposure |
| `instance` rows | Many static things; instanced thing pools inside 600 m | Road users only — vehicles, walkers and wheels | Actor-pool road users only; static scenery is code 0 |
| Core with no renderer | Not applicable: the page renders in-process | `listen` raises `needs_renderer`; a sensor already listening when the renderer detaches fails every later tick | Same |

`render_mode` and `samples_per_pixel` reach the renderer in the `render.capture` message (`mode`, `spp`) through
`spawnSensor()`. See [Render protocol](/reference/render-protocol) for the renderer plane formats.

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
