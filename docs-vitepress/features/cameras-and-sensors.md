---
title: Cameras and sensors
kind: feature
---

# Cameras and sensors

Cameras are ordinary actors you spawn from the blueprint library: `sensor.camera.rgb`,
`sensor.camera.semantic_segmentation`, `sensor.camera.instance_segmentation`, `sensor.camera.depth` and
`sensor.camera.bounding_boxes`. Each one is placed at a world transform or attached to a parent actor, and each one
delivers one `SensorData` event per captured frame through `listen()`. The pixels are produced by whichever renderer
client is attached; the core owns the clock, the grouping, the pose and the delivery. This page is the catalogue of the
camera surface — the attributes that change the image, how sensors are grouped into captures, and what each backend
serves.

![Four views of one camera pose: rgb, semantic, depth and a class overlay](/img/feat/cameras-and-sensors-planes.jpg)

*One capture from the 2026-12-05 showcase run (`valdrada_omni/showcase.py`, view 3, "25 m oblique", frame 30, 1280 ×
720, port 2012, Omniverse Kit). The RGB, semantic and depth cameras shared one pose, so they shared one render; the
fourth panel is the debug class overlay, not a sensor output. Look at the same objects in all panels: the box truck at
the top, the crosswalks and the pedestrians on the lower-right sidewalk. The depth panel uses white for near and black
for far or sky.*

## General features

### The five camera blueprints

Each blueprint declares the outputs its sensor needs. A group's capture asks for the union of those outputs.

| Blueprint | `outputs` | Python data class | What it returns |
|---|---|---|---|
| `sensor.camera.rgb` | `rgb` | `Image` | 8-bit RGBA, row-major, top to bottom |
| `sensor.camera.semantic_segmentation` | `semantic` | `SemanticSegmentationImage` | One class id (0–36) per pixel |
| `sensor.camera.instance_segmentation` | `instance`, `labels` | `InstanceSegmentationImage` | Instance-code plane plus every object's label row |
| `sensor.camera.depth` | `depth` | `DepthImage` | float32 metres along the view axis, sky at `depth_max` |
| `sensor.camera.bounding_boxes` | `labels` | `BoundingBoxes` | Label rows only, no image |

`instance_segmentation` inherits `BoundingBoxes`, so a script that wants masks and boxes can use one camera instead of
two. `bounding_boxes` exists for the case where only labels are needed and no image should be rendered.

### Camera attributes

Every camera blueprint carries the attributes below. The values are per actor; two cameras with the same pose but
different attributes are still separate actors, but only `fov` and the image size split a capture group.

| Attribute | Type | Default | Meaning and constraints |
|---|---|---|---|
| **`fov`** | float | `90` | Horizontal field of view in degrees. The server derives the vertical FOV from the image aspect. Changing `fov` changes the capture-group key, so two otherwise identical cameras with different `fov` render separately. |
| **`image_size_x`** | int | server `--res` width | Width of the label images (semantic, instance, depth, labels). RGB cameras ignore it: the RGB plane always comes from the server's `--res` window. Changing it changes the group key. |
| **`image_size_y`** | int | server `--res` height | Height of the label images. Same RGB exception and grouping effect as `image_size_x`. |
| **`sensor_tick`** | float | `0.0` | Seconds of simulated time between captures. `0` captures every tick. A value larger than the tick period skips ticks. In asynchronous mode, a failed sensor retries after `max(sensor_tick, 1)` seconds. |
| **`amodal`** | int | `0` | How many of the largest eligible objects also get `amodal_bbox` and `occlusion`. `0` disables the amodal pass. The group uses the maximum value across its sensors. Each measured object costs about 5 ms on the browser build; the eligible classes are limited (see [Bounding boxes](/features/bounding-boxes)). |
| **`min_pixels`** | int | `30` | Smallest visible area, in pixels, that receives a label. Rows below the threshold are omitted from the capture, not deleted from the world. The group uses the minimum value across its sensors. |
| **`exposure_mode`** | string | `"auto"` | RGB only. `"auto"` meters each frame; `"manual"` drops the metered term and keeps the time of day's base exposure plus compensation. The browser page keeps its own fixed exposure and does not apply it; Unreal and Omniverse (M3) apply it. |
| **`exposure_compensation`** | float | `0.0` | RGB only. Exposure compensation in EV, added in both modes. Same backend application as `exposure_mode`; Omniverse reports the result as `exposure_camera_ev`. |
| **`render_mode`** | string | `"raster"` | RGB only. `"raster"` or `"pathtrace"`; the spawned sensor keeps it and the capture sends `mode: "pathtrace"` for the group's RGB camera. UE5 and Omniverse render that RGB plane with their RTX path tracer; the browser has no path tracer and draws its usual frame. Every other plane of the same capture still comes from a raster pass at the same pose. |
| **`samples_per_pixel`** | int | `64` | RGB only, 1–4096, the path tracer's samples when `render_mode="pathtrace"`. Omniverse renders at most 32 samples per Kit frame and spreads `spp` evenly over `ceil(spp / 32)` frames, so it reports the samples it rendered (`spp_rendered`) in the capture's timing block: 33 renders 2 × 17 = 34, 64 renders 2 × 32. |

A blueprint also carries `tags` and, for RGB, the exposure keys; `spawn_actor` copies the attributes into the actor's
`attributes` dict. Reading `camera.attributes` is the reliable way to see what a spawned sensor will use.

### Pose, parent and attachment

A camera spawned without `attach_to` keeps the world transform passed to `spawn_actor`; `set_transform` moves it.
`spawn_actor(..., attach_to=actor)` composes the given relative transform onto the parent every tick, so a camera
mounted on a taxi follows it. The capture group key includes the parent id and the relative transform, not the resolved
world pose: a camera attached to a moving actor and a free camera that happens to be at the same world point are
different groups.

The spectator is not a sensor. It is what the server window shows when no camera is listening; `world.get_spectator()`
moves that view, and the primary-camera rule below decides when a camera replaces it.

### Grouping: one capture per pose

Sensors are grouped by

```text
(parent, relative transform, fov, image_size_x, image_size_y)
```

All due sensors in one group share **one** renderer capture per tick; a sensor whose `sensor_tick` is not due is
simply not part of that tick's group. The group's outputs are the union of its sensors' outputs, `amodal` is the
maximum over the group and `min_pixels` is the minimum. A group is served by exactly one renderer: the attached
renderer that announces the most of its outputs. The hub never splits one group across two renderers.

The **primary camera** is the first listening RGB camera, else the first listening camera of any kind, else the first
RGB camera, else the spectator. The primary group goes first and its RGB is the tick's own frame; every other pose is a
camera switch, rendered serially. A label-only group runs its label passes without drawing a beauty frame.

This is why the normal capture rig — RGB, semantic and depth cameras spawned at one pose with the same `fov` and image
size — costs one capture, not three. It is also why changing `image_size_x` on only one of them splits the rig into two
captures and doubles the render work.

![The primary RGB camera at street level](/img/feat/cameras-and-sensors-street.jpg)

*The RGB output at street level from the same showcase run: view 1, frame 6, 2.2 m above Amsterdam's centre line,
looking north. This is what the primary camera's group contributes to a tick — the beauty frame, at the server's
`--res`, with shadows, TAA and grading already applied. Look at the lane paint and the queued traffic: the label planes
in the previous figure come from different cameras at a different pose, not from this frame.*

![Sensor actors, the group key and one capture per group](/diagrams/feat-cameras-and-sensors.svg)

*The grouping rule drawn: sensor actors carry attributes, the group key decides one capture, and the capture returns
the union of the group's planes. The primary camera's group is the tick's own frame; every other pose is a serial
camera switch. Use this when a rig costs more than expected: the bill is the number of distinct keys, not the number of
sensors.*

### What a capture costs

There is no per-sensor price; there is a per-group price. The measured numbers below are 1280 × 720, one camera group,
from the Omniverse acceptance runs.

| Configuration | Cost | Source |
|---|---:|---|
| M1 vehicle capture, RGB + depth + semantic | 100.5 ms p50 total; Replicator step 79.4 ms, cull 1.5 ms, annotator read 4.2 ms, conversion 9.1 ms | `README_M1.md` |
| Whole M1 tick, including core, transport and state | 216 ms p50 / 334 ms p95 | `README_M1.md` |
| S1 capture, RGB + depth + semantic, AA off, `rt_subframes 2` | 123.9 ms p50 total, 131.1 ms p95; step 69.8 ms | `s1_report.md` |
| Extra subframe | about 18 ms per step | `s1_report.md` |
| Two render products in one `step()` | 516.7 / 643.2 ms p50 total (two runs); step 443.2 / 562.7 ms | `s1_report.md` |
| First capture on a new product | 1.260 s; product creation 6.4 ms | `s1_report.md` |
| GPU memory of a second product | +284 MiB | `s1_report.md` |

The second pose in a tick is a switch, not a second sensor in the same capture. On the browser the primary frame is the
tick's own frame; another RGB pose swaps in its own TAA history and draws its own frame. A label-only pose runs the
label passes without drawing. Both are serial, so a four-camera rig at four poses is four captures, not one.

### Delivery and frame stamps

`listen(callback)` registers a callback on the client transport's reader thread. The callback runs once per delivered
frame, before the `tick()` that produced it returns. `stop()` removes the listener and asks the server to stop; after
that the sensor no longer fails a tick. `destroy()` removes the listener and destroys the actor. A camera stays in the
world after the client disconnects, so destroy cameras in a `finally` block.

In synchronous mode, `world.tick()` advances only on the call and every listening sensor due at that simulated time is
served before the call returns. In asynchronous mode the core free-runs and sensors fire on their own clock. The frame
number and timestamp on every event of a group are the capture's, so sensors at one pose agree even when the client
reads their callbacks at different moments.

## Notable options

### One capture, several planes

The following rig is the cheapest way to get colour, classes and metric depth from the same instant:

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

world.get_spectator().set_transform(pose)   # stream the tiles round the rig
world.wait_until_loaded()
for _ in range(20):
    world.tick()
rgb, sem, depth = (latest[k] for k in ("rgb", "semantic_segmentation", "depth"))
assert rgb.frame == sem.frame == depth.frame
```

All three share a parent (none), the same transform, `fov` and image size, so they are one group. RGB still renders at
the server's `--res`; the other two use the requested size.

### `amodal` is a budget, not a flag

`amodal` is the number of objects the renderer will measure, not a boolean. The browser build walks rows largest first,
skips classes it cannot measure alone, and spends about 5 ms per measured object. Buildings and trees can consume the
budget before road users do, and the browser capture caps buildings at two on the API path. Set the value to the number
of road users you actually need; a large value inflates the capture without labelling small objects.

On Omniverse, `amodal` is off by default regardless of the attribute (the hello announces `amodal: false`). The
projected-cuboid experiment is behind `kit_host.py --amodal-cuboid`; see [Bounding boxes](/features/bounding-boxes).

### `sensor_tick` decouples capture from simulation

A camera can capture once per simulated second while traffic keeps stepping at 0.05 s:

```python
bp.set_attribute("sensor_tick", 1.0)
```

The world still advances every `world.tick()`; the sensor is simply not due on the skipped ticks. The same attribute
controls the asynchronous retry interval after a failed capture, which is why a slow renderer does not spin on a sensor
that cannot be served.

### Exposure on the backends that apply it

`exposure_mode="manual"` plus `exposure_compensation` is meaningful on Unreal and Omniverse, where the camera meters
toward the time of day's key or keeps the preset base, and adds the EV offset. The browser page's RGB frame keeps its
fixed exposure. Omniverse (M3) writes the global tonemap exposure per capture and serialises groups, so the value is
per-camera in effect; its meter uses gain 1.0 and a ±0.1 EV dead-band rather than Unreal's 1.65, and a cut warms four
passes rather than sixteen. Do not use exposure as a cross-backend pixel calibration knob.

### Path tracing, warm frames and burst

Two attributes select a path-traced RGB frame; three more fields exist only in the render protocol, so a Python sensor
cannot set them.

| Field | Where it comes from | Default | What it does |
|---|---|---|---|
| `mode` | `render_mode="pathtrace"` on the group's RGB camera | `"raster"` | Render this capture's RGB plane with the renderer's path tracer instead of the raster frame |
| `spp` | `samples_per_pixel` | `64` | Path-tracer samples per pixel, clamped to 1–4096 by the core and again by the renderer |
| `denoise` | `render.capture` only | `true` | Unreal's OIDN / Omniverse's OptiX denoiser on the last sample |
| `warm` | `render.capture` only | none: 16 frames after a cut, else 1 | Raster frames rendered before the one that is read |
| `burst` | `render.capture` only | `false` | Whether those warm frames are rendered inside one tick. Unreal can spread them; Omniverse always renders them inside the capture call, so it echoes the flag without changing the work |

A *cut* is a camera never captured before, moved more than 3 m or turned more than 10°. Omniverse renders the warm
frames as throw-away Replicator steps: a step renders `rt_subframes` frames and the read step is one, so `warm` 5 at 2
subframes costs 2 extra steps and reports `warm_frames: 5, warm_steps: 2, renders: 6` in the timing block; `warm` 0
reports `renders: 2`. `renders` counts every frame the capture drew, warm and read, and a path-traced capture replaces
the warm frames with its own `spp` frames.

The sampled result on Omniverse (RTX 3090, 24-tile stage, 640 × 360, AA off, RTX path tracer at 3 bounces; cold start on
a quiet GPU, section F of `check_outputs_parity.py`, 2026-12-10) is a monotone error ladder against a 512-spp denoised
reference:

| `spp` | 1 | 4 | 16 | 64 | 512 (reference, denoised) |
|---|---:|---:|---:|---:|---:|
| RMS against the reference (0–255) | 67.70 | 56.20 | 48.00 | 20.97 | — |
| `pt_step_ms` | 109.0 | 99.4 | 184.6 | 491.4 | 3,719.9 |

At `spp` 4 the denoiser is the difference between usable and not: RMS 17.37 with `denoise` on against 56.20 with it
off. A path-traced frame differs from the raster frame at the same pose by mean absolute 12.42 at 640 × 360 and 8.22
through the API at 1280 × 720 (luma correlation 0.974 and 0.976), so it is a different image, not a re-rendered copy. A
path-traced API capture at 8 spp took 324.6 ms in total against 170.9 ms for the raster rgb + depth + semantic capture of
the same view. The measurements are in `out/kitgate/P3_outputs_parity.log` and `out/spikes/outputs_parity/results.json`.
A 512-spp reference takes seconds, which is why `spp` above a few dozen is an offline setting, not a tick budget.

## Other ways to reach the same feature

- **Python API:** `world.get_blueprint_library().find("sensor.camera.rgb")`, `ActorBlueprint.set_attribute`,
  `world.spawn_actor(bp, transform, attach_to=...)`, `Sensor.listen/stop/destroy`. The full table is
  [Python API: Sensors](/reference/python-api/sensors).
- **Render protocol:** each group becomes one `render.capture` with `width`, `height`, `fov`, the group's pose, the
  union of `outputs`, `amodal`, `min_pixels` and `exposure`. The renderer answers `render.result` with planes in the
  requested formats. `render.hello` declares `outputs`, `max_size`, `tier` and `amodal`. See
  [Render protocol](/reference/render-protocol).
- **Command line:** the server's `--res WxH` sets the RGB size and the default label size; a renderer's declared
  `max_size` bounds non-RGB captures. There is no environment variable for `fov`, `sensor_tick`, `amodal` or
  `min_pixels`; they are per-actor attributes. See [CLI and environment](/reference/cli-and-env).

## Debugging

Start with `World.last_tick["timing"]["sensors"]`. A served group records `sensors`, `switch` (page path), `render_ms`
and the renderer's own timing; a failed group records `sensors`, `type_id`, `error`, `outputs`, `renderer`, `available`
and a message. `World.tick()` raises `SpatialTwinError` for a deterministic failure such as `needs_renderer`; transient
failures stay in the timing block and produce one throttled core-log warning per failure per 5 s.

| Symptom | What to read | Likely cause |
|---|---|---|
| `needs_renderer` on one sensor | `error`, `outputs`, `available` in the timing entry | The chosen renderer does not announce one of that sensor's outputs. A mixed group still delivers the planes it serves. |
| No event at all | `is_listening`, `sensor_tick`, the core log's client list | No `listen()`, not due yet, or the client disconnected. |
| Frames of one rig disagree | `frame` and `timestamp` on each event | They are not in one group (different pose, `fov` or size), or the renderer returned a stale plane. |
| RGB is the wrong shape | the event's `width` and `height` | RGB ignores `image_size_x/y`; it is the server's `--res`. |
| `renderer_timeout` | core log, renderer log | The renderer did not answer within 180 s (plus `spp` seconds for a path-traced request). |
| Exposure changes nothing | `exposure_mode`, `exposure_camera_ev` in the renderer timing | Browser keeps fixed exposure; on Unreal and Omniverse check that the preset carried the change and that a manual camera is not simply at a large negative compensation. |

The core log line `renderer #N: <kind> <version> (<outputs>; tier <tier>)` is the first thing to check when a sensor
fails: it lists the outputs the core will route captures against. See
[Diagnostics and timing](/features/diagnostics-and-timing) and [Errors](/reference/errors).

## Limits and availability

| Capability | Browser three.js | Unreal 5 | Omniverse Kit |
|---|---|---|---|
| `rgb`, `depth` | yes | yes (always declared) | yes |
| `semantic` | yes | yes, if the semantic material loaded | yes |
| `instance`, `labels` | yes | yes, if the id material loaded | yes, since M2 (`README_M2.md`) |
| Label scope | every drawn thing within the 600 m id radius | road users | actor-pool roots; static scenery and trains are not instances |
| Declared `max_size` | server `--res` for RGB; label planes at the requested size | `3840 × 2160` declared, accepts up to `8192 × 8192` | `3840 × 2160` declared, accepts up to `8192 × 8192`; non-RGB sides above 4096 are tiled |
| `amodal` | yes, full-silhouette pass for a limited class set, ~5 ms per object | yes when the id material is loaded; scene hidden, other road users still occlude | off by default; `--amodal-cuboid` opt-in, geometric and approximate |
| `render_mode="pathtrace"`, `samples_per_pixel` | not served: no path tracer | path-traced RGB, 1–4096 spp | path-traced RGB, 1–4096 spp, OptiX denoiser |
| `exposure_mode`, `exposure_compensation` | page keeps its own fixed exposure | applied per camera, metered toward the preset key | applied per camera (M3); gain 1.0, ±0.1 EV dead-band, 4 warm passes on a cut |

::: warning The parity matrix is the reference for differences
`docs/specs/omniverse-ue5-parity.md` compares the two clients row by row, with the evidence for each row. The Omniverse
run serves `rgb, semantic, instance, depth, labels` from one product, applies the four presets, night emission and
per-camera exposure, and draws vehicles, trains and walkers. Where the matrix and a run disagree, the run and the page's
own `available` fields govern.
:::

::: warning `denoise`, `warm` and `burst` are not camera attributes
`blueprints()` carries only `render_mode` and `samples_per_pixel`. The other three exist in `render.capture` and a
Python script cannot set them: Omniverse denoises by default, and renders every warm frame inside the capture call, so
`burst` changes nothing there. See [Path tracing, warm frames and burst](#path-tracing-warm-frames-and-burst).
:::

::: warning A group is served by one renderer, not by the best renderer per output
If the chosen renderer serves `rgb` but not `labels`, a mixed group still delivers the RGB frame and records
`needs_renderer` for the label camera. Stop or destroy the unsupported sensor to continue ticking without it. Another
attached renderer that could produce the missing output is not used for that group.
:::

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| `fov` | `90` | Horizontal degrees; vertical derived from aspect |
| `image_size_x`, `image_size_y` | server `--res` | RGB ignores both and always uses `--res` |
| `sensor_tick` | `0.0` | Every tick; async retry after `max(sensor_tick, 1)` s |
| `amodal` | `0` | Off; group maximum |
| `min_pixels` | `30` | Group minimum; applied by the renderer |
| `exposure_mode` | `"auto"` | RGB only; applied by Unreal and Omniverse |
| `exposure_compensation` | `0.0` | RGB only, EV |
| `render_mode` | `"raster"` | RGB only; `"pathtrace"` on UE5 and Omniverse |
| `samples_per_pixel` | `64` | RGB only, clamped to 1–4096 |
| capture timeout | `180 s` | Core-side, plus `spp` seconds for a path-traced request |
| primary camera | first listening RGB, else first listening, else first RGB, else spectator | Its group is the tick's own frame |

## Related

- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth) — the three-camera rig end to end.
- [How to move a camera or attach it to an actor](/how-to/move-camera-and-attach) — world poses and parents.
- [Python API: Sensors](/reference/python-api/sensors) — every method and data class.
- [Render protocol](/reference/render-protocol) — `render.capture` and `render.result`.
- [Depth](/features/depth), [Semantic segmentation](/features/semantic-segmentation),
  [Instance segmentation and object labels](/features/instance-segmentation-and-labels),
  [Bounding boxes](/features/bounding-boxes) — what each plane means.
- [Renderer backends](/features/renderer-backends) and [The Omniverse renderer](/features/omniverse-renderer) — the
  clients that produce the pixels.
- [Explanation: rendering clients](/explanation/rendering-clients) — why a missing output fails instead of returning a
  black frame.
