---
title: Cameras and sensors
kind: feature
---

# Cameras and sensors

A camera is an actor spawned from one of five `sensor.camera.*` blueprints, with a pose (free, or attached to a vehicle or walker) and attributes such as `fov` and `sensor_tick`. After `listen(callback)`, the core groups the due cameras, sends the renderer one `render.capture` per group each tick, and calls the callback with one `SensorData` object per camera; the renderer draws.

```mermaid
flowchart LR
    A["spawn_actor(blueprint, pose)<br/>Python"] --> B["sensor.listen"]
    B --> C["world.tick: sensors due at this time"]
    C --> D["group by parent, relative transform, fov, image size"]
    D --> E["one render.capture per group, primary group first"]
    E --> F["renderer draws the planes"]
    F --> G["render.result"]
    G --> H["one sensor event per camera of the group"]
    H --> I["listen callback in your script"]
```

![Four views of one camera pose: rgb, semantic, depth and a class overlay](/img/feat/cameras-and-sensors-planes.jpg)

*One capture from the 2026-12-05 showcase run (`renderer/tests/acceptance/showcase.py`, view 3, frame 30, 1280 × 720, Omniverse Kit). The RGB, semantic and depth cameras share one pose, so they share one render. The fourth panel is a debug class overlay, not a sensor output. Depth: white is near, black is far or sky.*

## The five blueprints

Each blueprint declares the outputs it needs; a group's capture asks for the union of its sensors' outputs.

| Blueprint | `outputs` | Python class | Data |
|---|---|---|---|
| `sensor.camera.rgb` | `rgb` | `Image` | 8-bit RGBA, rows top to bottom |
| `sensor.camera.semantic_segmentation` | `semantic` | `SemanticSegmentationImage` | one class id per pixel |
| `sensor.camera.instance_segmentation` | `instance`, `labels` | `InstanceSegmentationImage` | instance-code plane plus the label rows |
| `sensor.camera.depth` | `depth` | `DepthImage` | float32 metres along the view axis; sky is `depth_max` (1000) |
| `sensor.camera.bounding_boxes` | `labels` | `BoundingBoxes` | label rows, no image |

`InstanceSegmentationImage` is a `BoundingBoxes`, so one instance camera gives masks and boxes.

## Camera attributes

Set with `ActorBlueprint.set_attribute` before `spawn_actor`; the values are copied into `camera.attributes`. Defaults are in `sim/api/bridge.js` (`spawnSensor`).

| Attribute | Default | Meaning |
|---|---|---|
| `fov` | `90` | horizontal field of view in degrees; the vertical one follows from the image aspect |
| `image_size_x`, `image_size_y` | the core's `--res` (1280 × 720) | size of the semantic, instance, depth and label output. An RGB camera ignores them: its size is always `--res` |
| `sensor_tick` | `0.0` | simulated seconds between captures; `0` captures every tick |
| `amodal` | `0` | how many of the largest objects get `amodal_bbox` and `occlusion`; see [Bounding boxes](/features/bounding-boxes) |
| `min_pixels` | `30` | labels with fewer visible pixels are left out |
| `exposure_mode` | `"auto"` | RGB only. `"auto"` meters each frame; `"manual"` drops the metered term and keeps the preset's base exposure plus `exposure_compensation` |
| `exposure_compensation` | `0.0` | RGB only, EV added in both modes |
| `render_mode` | `"raster"` | RGB only; `"pathtrace"` makes the renderer draw this RGB plane with its path tracer |
| `samples_per_pixel` | `64` | RGB only, clamped to 1–4096; used when `render_mode` is `"pathtrace"` |

## Pose, parent and attachment

A camera spawned without `attach_to` keeps the transform given to `spawn_actor`; `set_transform` moves it. With `attach_to=actor` the given transform is relative to the parent (x forward, y left, z up) and the core recomputes the world pose from the parent every tick (`sensorWorld` in `sim/api/bridge.js`).

The spectator is an actor, not a sensor. The core loads the tiles its simulation needs around the spectator (`world.get_spectator().set_transform(...)` moves it). With `--stream`, it also tells the renderer to load the tiles round each listening camera in `render.load`; the default 24-tile block is loaded once.

## Grouping: one capture per pose

The core groups the due, listening sensors by this key:

```text
(parent, relative transform, fov, image_size_x, image_size_y)
```

Each group becomes one `render.capture`. The capture asks for the union of the group's outputs, `amodal` is the largest value in the group, and `min_pixels` the smallest. One renderer serves a group: the attached renderer that announces the most of the group's outputs. Outputs that renderer does not announce come back as `needs_renderer` rows; the core does not split a group across renderers (`serving()` in `core/api/render.mjs`).

The primary camera is the first listening RGB camera, else the first listening camera of any kind, else the first RGB camera. Its group is captured first and flagged `primary: true`; every other group has `switch: true` in the timing row and is captured after it, one at a time.

An RGB, a semantic and a depth camera at one pose with the same `fov` and size cost one capture. Changing `image_size_x` on one of them makes two groups and two captures.

![Sensor actors, the group key and one capture per group](/diagrams/feat-cameras-and-sensors.svg)

*Sensor actors carry attributes; the group key decides how many captures a tick needs.*

![The primary RGB camera at street level](/img/feat/cameras-and-sensors-street.jpg)

*The RGB output of the same showcase run: view 1, frame 6, 2.2 m above Amsterdam Avenue's centre line, looking north.*

## What a capture costs

The price is per group. All rows are 1280 × 720, one camera group, from the Omniverse acceptance runs.

| Configuration | Cost | Source |
|---|---:|---|
| M1 vehicle capture, RGB + depth + semantic | 100.5 ms p50: Replicator step 79.4, cull 1.5, read 4.2, convert 9.1 | `docs/reports/README_M1.md` |
| Whole M1 tick (core, transport, state, capture) | 216 ms p50, 334 ms p95 | `docs/reports/README_M1.md` |
| S1 capture, anti-aliasing off, `rt_subframes 2` | 123.9 ms p50, 131.1 ms p95 | `docs/reports/s1_report.md` |
| Each extra subframe | about 18 ms per step | `docs/reports/s1_report.md` |
| Two render products in one `step()` | 516.7 / 643.2 ms p50 (two runs) | `docs/reports/s1_report.md` |
| First capture on a new product | 1.26 s | `docs/reports/s1_report.md` |
| GPU memory of a second product | +284 MiB | `docs/reports/s1_report.md` |

A rig with four cameras at four poses is four serial captures.

## Delivery and frame numbers

`listen(callback)` registers the callback on the client's reader thread and sends `sensor.listen`. The callback runs once per delivered frame, before the `world.tick()` that produced it returns. In synchronous mode every listening sensor that is due is served before `tick()` returns. In asynchronous mode the core steps on wall-clock time and sensors fire on their own clock.

`stop()` sends `sensor.stop` and removes the callback; a stopped sensor no longer fails ticks. `destroy()` removes the callback and the actor. When a client disconnects, its sensors stop listening but stay in the world, so destroy cameras in a `finally` block.

Every event of a group carries the capture's `frame` and `timestamp`, so planes captured together have equal frame numbers.

## One capture, several planes

```python
import spatialtwin
from spatialtwin import Location, Rotation, Transform

client = spatialtwin.Client("127.0.0.1", 2000)
client.set_timeout(120.0)
world = client.get_world()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

pose = Transform(Location(997.1, 2884.1, 28.4), Rotation(pitch=-38.7, yaw=60.9))
lib = world.get_blueprint_library()
latest, cameras = {}, []
for kind in ("rgb", "semantic_segmentation", "depth"):
    bp = lib.find("sensor.camera." + kind)
    bp.set_attribute("fov", 70)
    cam = world.spawn_actor(bp, pose)
    cam.listen(lambda data, kind=kind: latest.__setitem__(kind, data))
    cameras.append(cam)

world.get_spectator().set_transform(pose)   # tiles load round the rig
world.wait_until_loaded()
for _ in range(20):
    world.tick()
rgb, sem, depth = (latest[k] for k in ("rgb", "semantic_segmentation", "depth"))
assert rgb.frame == sem.frame == depth.frame
```

## `amodal` counts objects

`amodal` is a number of objects, not a switch. The renderer computes `amodal_bbox` and `occlusion` for the `amodal` largest label rows. The Omniverse renderer ignores the attribute unless it was started with `kit_host.py --amodal-cuboid` (`python renderer/run_omniverse.py -- --amodal-cuboid`); its `render.hello` then announces `amodal: true`. See [Bounding boxes](/features/bounding-boxes).

## `sensor_tick`

`bp.set_attribute("sensor_tick", 1.0)` makes a camera capture once per simulated second while the world keeps stepping at `fixed_delta_seconds`. The camera is simply not due on the other ticks. After a failed capture in asynchronous mode, the same attribute sets the retry delay: `max(sensor_tick, 1)` seconds.

## Exposure

`exposure_mode` and `exposure_compensation` go into every `render.capture` of the group as `exposure: {mode, compensation}`. The Omniverse renderer writes one global tonemap exposure per capture, so the value acts per camera. Its meter uses gain 1.0 and a ±0.1 EV dead-band, and after a camera cut it runs up to 4 warm passes (`env.py`). `exposure_ev` and `exposure_camera_ev` in the timing block report what was applied.

## Path tracing, warm frames and burst

| Field in `render.capture` | Source | Default | Effect |
|---|---|---|---|
| `mode` | `render_mode="pathtrace"` on the group's RGB camera | `"raster"` | the renderer draws the RGB plane with its path tracer; every other plane of the capture still comes from a raster pass at the same pose |
| `spp` | `samples_per_pixel` | `64` | samples per pixel, 1–4096 |
| `denoise` | not set by the core | `true` | OptiX denoiser on the last sample |
| `warm` | not set by the core | 16 frames after a cut, else 1 | raster frames rendered before the one that is read |
| `burst` | not set by the core | `false` | the renderer always renders warm frames inside the capture call, so the flag changes nothing |

A cut is a camera never captured before, moved more than 3 m, or turned more than 10° (`CUT_DISTANCE_M`, `CUT_ANGLE_DEG` in `capture.py`). A Python script can set only `render_mode` and `samples_per_pixel`.

Omniverse renders at most 32 samples per Kit frame and spreads `spp` over `ceil(spp / 32)` frames, so it reports the samples it rendered as `spp_rendered`: 33 renders 2 × 17 = 34, and 64 renders 2 × 32.

Measured on an RTX 3090 (24-tile stage, 640 × 360, anti-aliasing off, 3 bounces, denoiser off for the first four columns; `check_outputs_parity.py` on 2026-12-10, `out/kitgate/P3_outputs_parity.log`):

| `spp` | 1 | 4 | 16 | 64 | 512 (reference, denoised) |
|---|---:|---:|---:|---:|---:|
| RMS error against the reference (0–255) | 67.70 | 56.20 | 48.00 | 20.97 | |
| `pt_step_ms` | 109.0 | 99.4 | 184.6 | 491.4 | 3,719.9 |

At `spp` 4, RMS is 17.37 with the denoiser on and 56.20 off. A path-traced frame differs from the raster frame at the same pose by a mean absolute difference of 12.42 at 640 × 360 and 8.22 through the API at 1280 × 720. A path-traced API capture at 8 spp took 324.6 ms against 170.9 ms for the raster RGB + depth + semantic capture of the same view (a different run, in [Omniverse status and open risks](/explanation/omniverse-status-and-risks)).

## Other ways to reach the same feature

- Python: `world.get_blueprint_library().find("sensor.camera.rgb")`, `ActorBlueprint.set_attribute`, `world.spawn_actor(bp, transform, attach_to=...)`, `Sensor.listen`, `stop`, `destroy`; see [Python API: Sensors](/reference/python-api/sensors).
- Render protocol: each group is one `render.capture` with `width`, `height`, `fov`, the group's pose, `outputs`, `amodal`, `min_pixels` and `exposure`; the renderer answers `render.result`. `render.hello` declares `outputs`, `max_size`, `tier` and `amodal`. See [Render protocol](/reference/render-protocol).
- Command line: the core's `--res WxH` sets the RGB size and the default size of the other outputs ([CLI and environment](/reference/cli-and-env)). `fov`, `sensor_tick`, `amodal` and `min_pixels` are per-actor attributes with no flag or environment variable.

## Debugging

Start with `World.last_tick["timing"]["sensors"]` ([Diagnostics and timing](/features/diagnostics-and-timing)).

| Symptom | Read | Likely cause |
|---|---|---|
| `needs_renderer` on one sensor | `error`, `outputs`, `available` in its row | the chosen renderer does not announce that sensor's output; a mixed group still delivers the planes the renderer serves |
| no event at all | `is_listening`, `sensor_tick`, the core log's client list | no `listen()`, not due yet, or the client disconnected |
| planes of one rig disagree in `frame` | `frame` and `timestamp` of each event | they are in different groups (pose, `fov` or size differ), or the renderer returned a stale plane |
| RGB has the wrong size | the event's `width` and `height` | RGB ignores `image_size_x/y` and uses `--res` |
| `renderer_timeout` | core log, renderer log | no `render.result` within 180 s (plus `spp` seconds when path-traced) |
| exposure changes nothing | the timing block's `exposure_camera_ev` | a manual camera whose compensation offsets the preset; compare against `exposure_mode="auto"` |

The core log line `renderer #N: <name> <version> (<outputs>; tier <tier>)` lists the outputs the core routes captures against; read it first when a sensor fails. Error codes: [Errors](/reference/errors).

## Limits and availability

| Capability | Omniverse renderer |
|---|---|
| `rgb`, `depth`, `semantic` | yes |
| `instance`, `labels` | yes (`docs/reports/README_M2.md`) |
| Label scope | actor-pool roots; static scenery and trains are not instances |
| Capture size | declared `max_size` 3840 × 2160; accepts 1–8192 per side; non-RGB planes above 4096 are tiled |
| `amodal` | off unless `--amodal-cuboid`; projected 3D cuboid |
| `render_mode="pathtrace"`, `samples_per_pixel` | yes, 1–4096 spp, OptiX denoiser |
| `exposure_mode`, `exposure_compensation` | applied per camera |

The `denoise`, `warm` and `burst` fields exist only in `render.capture`; `blueprints()` carries `render_mode` and `samples_per_pixel`.

If the chosen renderer serves `rgb` but not `labels`, a mixed group delivers the RGB frame and records `needs_renderer` for the label camera. Destroy or stop the unsupported sensor to tick without the error; another attached renderer that could serve the output is not used for that group.

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| `fov` | `90` | horizontal degrees |
| `image_size_x`, `image_size_y` | `--res` | RGB always uses `--res` |
| `sensor_tick` | `0.0` | every tick; asynchronous retry after `max(sensor_tick, 1)` s |
| `amodal` | `0` | group maximum |
| `min_pixels` | `30` | group minimum |
| `exposure_mode` | `"auto"` | RGB only |
| `exposure_compensation` | `0.0` | RGB only, EV |
| `render_mode` | `"raster"` | RGB only |
| `samples_per_pixel` | `64` | RGB only, 1–4096 |
| capture timeout | 180 s | core side; plus `spp` seconds when path-traced |
| primary camera | first listening RGB, else first listening, else first RGB | its group is captured first |

## Related

- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth)
- [How to move a camera or attach it to an actor](/how-to/move-camera-and-attach)
- [Python API: Sensors](/reference/python-api/sensors)
- [Render protocol](/reference/render-protocol)
- [Depth](/features/depth), [Semantic segmentation](/features/semantic-segmentation), [Instance segmentation and object labels](/features/instance-segmentation-and-labels), [Bounding boxes](/features/bounding-boxes)
- [Renderer backends](/features/renderer-backends) and [The Omniverse renderer](/features/omniverse-renderer)
