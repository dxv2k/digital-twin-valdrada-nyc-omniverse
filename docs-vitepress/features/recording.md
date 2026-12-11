---
title: Recording takes and datasets
kind: feature
---

# Recording takes and datasets

Valdrada has two recording surfaces. A **take** freezes one vehicle or walker and the camera around it, tick by tick,
as a small JSON file that the page replay and the offline export read, and that the Unreal replay path consumes after the export harvest. A **dataset**
freezes synchronized sensor planes — RGB, depth, semantic, instance, labels — one file per plane per frame, joined by
the frame number. `World.start_take()` / `World.stop_take()` own the first; the `listen()` loop and the examples in
`PythonAPI/examples/data_collection/` own the second. Both rely on the core's synchronous tick, so every frame in a
file belongs to exactly one step.

![Frame 000003 from a real 20-frame drive recording](/img/feat/recording-frame-rgb.jpg)

*Produced by `tools/usd/omniverse/valdrada_omni/tutorial_drive_record.py`: a `vehicle.taxi2` on autopilot at W 120th
St and Amsterdam Ave, an RGB camera 6.5 m behind and 3 m above it, `sensor_tick = 0.5`, 20 frames over 191 ticks,
written to `out/tutorial-drive-record/rgb/`. This is frame `000003`, the first recorded frame. Look at the parked cars
and the sidewalk: the frame is the tick's RGB plane, not an editor screenshot, and the semantic plane below is the
same frame index.*

![The semantic plane for the same frame](/img/feat/recording-frame-semantic.png)

*`out/tutorial-drive-record/semantic/000003.png`, the same tick as the RGB frame above, saved with the renderer's
class palette. The two files share the frame number because the cameras were in one group and the tick waited for
both. This is the join that a dataset depends on; a file named by an independent counter would be a different frame.*

## General features

**`World.start_take(actor, name="api_take")`**
Starts recording one actor. `actor` must be a vehicle or a walker; a spectator, sensor or controller raises
`wrong_actor_type`. Returns `{recording: <actor id>}`. Nothing is written yet. The recorder samples the current
camera and the actor's body on every step with `dt > 0`, including steps driven by `world.tick()`.

**`World.stop_take(path=None)`**
Stops the recorder and returns the take as a Python `dict`. It resamples the samples to 30 fps and computes
`frames` and `duration`. If `path` is given, the Python wrapper writes the dict as JSON to that path; without it the
take exists only in memory. Fewer than two samples returns `{frames: 0}` rather than a partial take.

**Take JSON fields**

| Key | Type | Meaning |
|---|---|---|
| `version` | int | `1` |
| `fps` | int | `30` |
| `frames` | int | resampled frame count |
| `duration` | float | `(frames - 1) / fps` seconds |
| `aspect` | float | camera aspect at recording time |
| `name` | str | the `start_take` name |
| `mode` | str | `"drive"` or `"walk"`, from the actor kind |
| `kind` | str | vehicle kind for a drive take |
| `time` | str | time of day when recording started |
| `source` | str | `"api"` |
| `cam` | list | per frame `[x, y, z, qx, qy, qz, qw, fov_y]` |
| `body` | list | per frame `[x, y, z, heading, speed, flags]` |

Positions are the client's internal frame (**x east, y up, z south**), the camera quaternion is its rotation and
`heading` is radians. `fov_y` is the vertical field of view. `flags` is the take format's per-frame bit field; the
body's `speed` is m/s.

**What is sampled**
Every `dt > 0` frame: the camera's position, quaternion and vertical FOV, and the actor's body pose, heading, speed
and flags. A hero actor with the play-mode body contributes that body's pose; an ordinary API actor contributes its
simulation pose. The recorder runs after the step, so the samples are the step's post-step state.

**Resampling**
The simulation may step at any rate; the take is always written at 30 fps. `duration` is `(frames - 1) / 30` and
the camera quaternion is slerped, the heading interpolated the short way round. The example in this page recorded 60
ticks at 0.05 s and produced 89 frames / 2.933 s; the frame count is not the tick count.

**`sensor_tick` and the dataset cadence**
For a dataset, the cameras' `sensor_tick` is simulated seconds between captures; 0 means every tick. Putting every
camera on the same value and the same pose keeps a rig's planes registered, and a step where the rig is not due
delivers nothing. The record loop skips those steps; it never shifts a frame.

**`listen()` and file writing**
A camera's `listen(callback)` delivers its data on the tick's frame before `world.tick()` returns. `save_to_disk()`
is the client's own write: RGB as 8-bit PNG, semantic as a palette PNG (or class ids with `colorize=False`), depth as
`.npy` (exact) or `.pfm` without numpy, and labels as JSON. The frame number is the server's, not a local `0..N-1`
counter.

**`record_sequence.py`**
The complete dataset example: four cameras (RGB, depth, semantic, instance) at one pose on an autopilot car, one
capture per tick at 20 Hz, 100 frames. It writes `rgb/`, `depth/`, `semantic/`, `instance/`, `labels/`,
`poses.jsonl`, `tracks.json` and `coco.json`; it drops a frame if any plane is missing, and it excludes the carrying
car from the labels' tracks. On an RTX 6000 Ada at 1280 × 720 it took 118 s for 100 frames.

**The other data-collection examples**
`first_frame.py` (one RGB frame and its boxes), `camera_path.py` (a still and a 60-frame path), `sensor_suite.py`
(four camera types and class masks), `boxes_coco_kitti.py` (2D/3D boxes in COCO and KITTI), `actors_control.py`
(spawning, driving and walking, chase frames), `weather_time.py` (six lighting/rain conditions) and
`record_sequence.py` (the synchronized sequence). All of them take `--host` and `--port`; all but `first_frame.py` also take `--out`
(`first_frame.py` writes `_out/`, and its defaults are `127.0.0.1` and port `2000`, so point it at a core on another port with `--port`).

**Replay consumers**
A take JSON feeds the browser replay (`createReplay` via `tools/ad/takes.mjs`), the offline export, and the Unreal
replay path (`tools/core/replay.mjs` drives the Unreal client from harvested cameras and `tracks.atrk` frame blocks).
The Python API has no take replayer. Omniverse live replay is not implemented; the project's plan puts it in M5.

**Full-scene takes**
`tools/core/take.mjs --shot <name>` records every vehicle and walker near a shot's lens path into `tracks.atrk`
(ATRK v1) plus `stats.json`. That is the full-scene format used by renderer replay; `start_take` is the small,
one-actor camera/body take. They are different files with different consumers.

![The two recording paths and their consumers](/diagrams/feat-recording-take-flow.svg)

*Top: the one-actor take and the consumers that read its JSON. Bottom: the synchronized dataset and the files it
writes. The two paths share the tick but not the format; the diagram also marks the one live consumer that does not
exist yet, the Omniverse take replay. Read the availability table at the end before choosing a path for a dataset.*

## A take, a dataset, and what lands on disk

### A real take

`World.start_take(actor, name)` begins a one-actor take; `World.stop_take(path)` resamples it to 30 fps and writes JSON.
The header carries `fps`, `frames`, `duration`, `mode`, `kind`, `time` and `source`; the rows are `cam`
(`[x, y, z, qx, qy, qz, qw, fov_y]`) and `body` (`[x, y, z, heading, speed, flags]`). The signature and field table
are in [Client and World](/reference/python-api/client-and-world#take-format).

![The body path and speed of the real take](/img/feat/recording-take-plot.png)

*A real take from the page's probe against `tools/core/serve.mjs`: 89 frames, 2.933 s and 10,480 bytes for a taxi on
autopilot. Left: the body path in plan view (x east, y north), with time markers at 0.00, 0.97, 1.97 and 2.93 s.
Right: the body speed rising from 2.94 to 7.24 m/s. In this headless run the camera stayed at the pre-take spectator
pose; on a page-backed server it is wherever the spectator or follow camera is.*

### A synchronized dataset

A dataset is several sensors recording the same frames. `sensor_tick` is simulation seconds — `0` means every tick —
and a listener receives each due frame before the tick returns. Because the cadence is simulated time, the loop may run
at any wall-clock speed. The frame number is the join key: every plane and every metadata row is named by the server's
frame, not `0..N-1`.

The file-per-plane layout (`rgb/`, `depth/`, `semantic/`, `instance/`, `labels/`, plus `poses.jsonl`, `tracks.json` and
`coco.json`), the complete writer loop, the manifest and the cleanup steps are in
[How to record a dataset](/how-to/record-a-dataset). The Python signatures are in
[Sensors](/reference/python-api/sensors); the protocol methods are in
[the wire protocol](/reference/wire-protocol#sensors).

### What is stored, and what is not

- **RGB** is the tick's beauty frame at the server resolution.
- **Semantic** is the class plane; `colorize=False` writes ids; the class table is data and belongs in the manifest.
- **Depth** is metres; `.npy` keeps the full float plane, `.pfm` works without numpy, and a 16-bit PNG clips at
  65.535 m.
- **Instance ids** are stable while an object exists, so they double as track ids; `actor_id` is the API identity.
  Static scenery is class-only (instance code 0). Amodal box and occlusion are present only when the renderer
  produces them; on Omniverse that is the `--amodal-cuboid` opt-in.
- **Poses** include the camera transform, intrinsics and the carrying vehicle's transform, so 3D boxes can be moved
  into the camera or vehicle frame.
- **Not stored automatically:** the renderer name, the class table, the ground-fill source, the seed, the weather or
  the settings. Put them in a manifest next to the frames; they are renderer facts and run facts, not scene facts.

## Other ways to reach it

### Python API

| Method | Purpose |
|---|---|
| `World.start_take(actor, name)` | begin a one-actor camera/body take |
| `World.stop_take(path=None)` | finish, resample to 30 fps, optionally write JSON |
| `Sensor.listen(callback)` | receive each due frame before the tick returns |
| `SensorData.save_to_disk(path, ...)` | write RGB, semantic, depth or labels |

### Wire protocol

| Method | Params | Returns |
|---|---|---|
| `world.start_take` | `id`, `name?` | `{recording: <actor id>}` |
| `world.stop_take` | none | the take JSON |
| `sensor.listen` | `id` | `{listening: true}` |
| `sensor.stop` | `id` | `{listening: false}` |

The take is a core-side recording; the file write is the Python client's. A non-Python client receives the same
JSON and writes it itself. See [the wire protocol](/reference/wire-protocol).

### Command line and environment

| Entry point | Flag / variable | Effect |
|---|---|---|
| Server / core | `--pedestrians procedural` | the licence-clean walker set for datasets; default is photoreal |
| Server / core | `--res WxH` | capture resolution; RGB renders at this size |
| `tools/core/take.mjs` | `--shot`, `--frames`, `--seed`, `--out` | full-scene `tracks.atrk` take, not the API take |
| `tools/core/replay.mjs` | `--shot`, `--frames`, `--out` | replay a harvested take through the Unreal client |
| `kit_host.py` | `--amodal-cuboid` | opt-in amodal/occlusion fields on Omniverse; off by default |
| Core tools | `VALDRADA_CELLCACHE` | cell cache used by the render hub and replay |

## Debugging

**`stop_take` returns `{frames: 0}`.** The recorder saw fewer than two `dt > 0` samples. Start the take, tick at
least twice, then stop. A take started and stopped around `wait_until_loaded()` has only idle (`dt = 0`) frames.

**`wrong_actor_type`.** The actor is a spectator, sensor or controller. A take records a vehicle or a walker.

**The JSON file is missing.** `stop_take(path)` writes on the Python client; the server returns the dict. Check the
path is writable, and remember that a take without `path` is memory-only.

**The camera does not move in the take.** The take records the current camera, not the actor's body. On a page-backed
server this is the spectator or its follow camera; in a headless core it is the core's spectator. Inspect
`take["cam"]` before relying on a moving shot.

**The dataset has skipped frames.** The rig's `sensor_tick` was not due on that step, or a plane missed the tick.
Compare `data.frame` with the tick's frame and skip the step; never renumber the files.

**`needs_renderer` while recording.** The core has no renderer, or the chosen renderer does not serve one output. A
take still records without pixels; sensor planes do not. On Omniverse, all five API cameras are served since M2; a
direct request for an output outside the five (albedo or normal) still fails, and amodal/occlusion fields are absent
unless the host runs with `--amodal-cuboid`.

**The frames are timestamped differently from the filenames.** The filename is the server's frame number; the
timestamp is simulated seconds. Use the frame number as the join key and the timestamp as data.

**The run leaves actors behind.** Actors persist after the client disconnects, as do ambient counts and settings.
Destroy what you spawned and restore `world.apply_settings(original)` and the weather in a `finally` block.

**A dataset cannot be built from the default walkers.** The default photoreal crowd is MetaHuman-derived and its
licence forbids dataset and training use. Start the server with `--pedestrians procedural` and record the manifest
with that fact.

## Limits and availability

### What is served

| Capability | Browser three.js | Unreal 5 | Omniverse | Headless core |
|---|---|---|---|---|
| `start_take` / `stop_take` | yes | yes | yes | yes (no pixels) |
| RGB / depth / semantic sensors | yes | yes | yes | no (needs a renderer) |
| Instance segmentation / visible boxes | yes | yes | yes (M2) | no |
| Amodal box / occlusion | when camera `amodal` > 0 | when camera `amodal` > 0 | host `--amodal-cuboid` + camera `amodal` | no |
| Static scenery instance ids | class-only | class-only | class-only (instance 0) | no |
| Dataset scripts | yes | yes | all five camera planes (M2) | no |
| Live take replay | page replay | Unreal replay tool | **no (M5)** | no |
| Offline export | yes | Movie Render Queue | no | yes (export tools) |

The take is core-owned, so recording works on every backend. The dataset's available planes are the renderer's
outputs: all five API cameras are served on Omniverse since M2. A group that asks for an output outside the five
(for example albedo or normal through a direct `render.capture`) still raises `needs_renderer` rather than writing an
empty file.

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| Take frame rate | 30 fps | resampled from the tick samples |
| Take name | `"api_take"` | `start_take` default |
| Take mode | inferred | `"drive"` or `"walk"` from the actor |
| Take written on stop | only with `path` | otherwise memory-only |
| `< 2` samples | `{frames: 0}` | no partial take |
| `sensor_tick` | `0.0` s | every tick |
| Synchronous mode | `True` | the recording loop's expectation |
| `fixed_delta_seconds` | `0.05` s | 20 ticks per simulated second |
| Server resolution | `1280x720` | RGB renders at this size |
| `record_sequence.py` frames | 100 | four sensors, one capture per tick |
| Walker default | photoreal | use `--pedestrians procedural` for datasets |
| Depth extension | `.npy` with numpy, `.pfm` without | `.png` is clipped at 65.535 m |

### Warnings

::: warning A take is one actor, not a scene
`start_take` records a vehicle or walker and the camera; it does not record the traffic around it. For a full-scene
replay use `tools/core/take.mjs` and `tracks.atrk`, and keep the two formats distinct.
:::

::: warning Photoreal walkers are not dataset-legal
The default peds24 crowd carries MetaHuman-derived terms that forbid datasets and model training or testing. Use
`--pedestrians procedural` and record that choice in the manifest. See
[licensing and data](/reference/licensing-and-data).
:::

::: warning Omniverse replay and amodal are gaps
The Omniverse client serves all five API cameras since M2: RGB, depth, semantic, instance and visible-box labels.
Amodal box/occlusion is off by default and needs `kit_host.py --amodal-cuboid`; static scenery is class-only (instance
0). Live take replay is still M5. A dataset tier that needs amodal/occlusion or take replay is not available on that
backend yet.
:::

::: warning Frame numbers, not loop counters
A dataset's join key is the server frame number. Renumbering files to `0..N-1` breaks the join with labels, poses
and any renderer timing recorded for the same step.
:::

## Where to go next

- [How to record a dataset](/how-to/record-a-dataset) for the complete writer, manifest and COCO loop.
- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth) for the camera setup this page builds
  on.
- [Python API: client and world](/reference/python-api/client-and-world) for the take fields and method signatures.
- [Actor track format](/reference/actor-tracks) for the full-scene `tracks.atrk` format.
- [Tutorial: drive and record](/tutorials/drive-and-record) for the run that produced the sample frames.
- [Ground truth](/explanation/ground-truth) for identity, provenance and the ground-fill distinction.
- [Licensing and data](/reference/licensing-and-data) for the walker-body terms.
- [Omniverse status and risks](/explanation/omniverse-status-and-risks) for the M2/M3/M5 status.
