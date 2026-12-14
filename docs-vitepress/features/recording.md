---
title: Recording takes and datasets
kind: feature
---

# Recording takes and datasets

There are two ways to record. A take is the camera pose and one vehicle's or walker's pose for every tick, kept by the core and returned as a JSON object by `World.stop_take()`. A dataset is the sensor planes (RGB, depth, semantic, instance, labels) that your script receives through `listen()` and writes to files, one set per tick; `world.tick()` returns only after every due sensor frame of that step has been delivered.

```mermaid
flowchart LR
    subgraph Take
        T1["start_take(actor)"] --> T2["core samples camera and actor each tick with dt above 0"]
        T2 --> T3["stop_take(path)"]
        T3 --> T4["core resamples to 30 fps, returns JSON"]
        T4 --> T5["Python writes the JSON file when path is given"]
    end
    subgraph Dataset
        D1["spawn cameras, listen(callback)"] --> D2["world.tick()"]
        D2 --> D3["core captures every due group, sends sensor events"]
        D3 --> D4["callbacks run before tick() returns"]
        D4 --> D5["your script saves one file per plane, named by frame"]
        D5 --> D2
    end
```

![Frame 000003 from a 20-frame drive recording](/img/feat/recording-frame-rgb.jpg)

*`tools/usd/omniverse/valdrada_omni/tutorial_drive_record.py`: a `vehicle.taxi2` on autopilot at W 120th St and Amsterdam Ave, an RGB camera 6.5 m behind and 3 m above it, `sensor_tick = 0.5`, 20 frames over 191 ticks, written to `out/tutorial-drive-record/rgb/`. This is frame `000003`, the first recorded frame.*

![The semantic plane for the same frame](/img/feat/recording-frame-semantic.png)

*`out/tutorial-drive-record/semantic/000003.png`, the same tick, saved in the class palette. The semantic camera shares the RGB camera's group, so both files come from one capture and carry the same frame number.*

## Takes

`World.start_take(actor, name="api_take")` sends `world.start_take`. The core accepts a vehicle or a walker (any other actor raises `wrong_actor_type`) and creates a `TakeRecorder` (`sim/game/control.js`). It returns `{recording: <actor id>}`. Starting a second take replaces the first.

After each step with `dt > 0`, the core appends one sample: the simulation time, the position, rotation and vertical field of view of the core's view camera (`engine.camera`), and the actor's body pose `[x, y, z, heading, speed, flags]`. With no camera actor in the world the view camera is the spectator's, so a take records a moving shot only if the spectator moves (`Spectator.follow(actor)` makes it chase or ride the actor). While any camera actor exists, the view camera is the primary camera's pose (`viewPose()` in `sim/api/bridge.js`), and the take records that pose instead; the spectator's movement is then not recorded.

`World.stop_take(path=None)` sends `world.stop_take`. Without a running take it raises `no_take`. The core resamples the samples to 30 fps and returns the take. The Python wrapper writes it as JSON to `path` when one is given; without `path` the take exists only in memory. Fewer than two samples return `{frames: 0}`.

Resampling: frame count `n = floor(duration × 30) + 1`; camera positions and the body's position and speed are interpolated linearly, the camera rotation by slerp, the heading along the shorter angle; `flags` come from the nearer sample. A run of 60 ticks at 0.05 s gave 89 frames and 2.933 s.

| Key | Type | Meaning |
|---|---|---|
| `version` | int | `1` |
| `fps` | int | `30` |
| `frames` | int | number of resampled frames |
| `duration` | float | `(frames - 1) / fps` seconds |
| `aspect` | float | camera aspect when `stop_take` ran |
| `name` | str | the `start_take` name |
| `mode` | str | `"drive"` for a vehicle, `"walk"` for a walker |
| `kind` | str | vehicle kind, drive takes only |
| `time` | str | time-of-day mode of the world |
| `source` | str | `"api"` |
| `cam` | list | per frame `[x, y, z, qx, qy, qz, qw, fov_y]` |
| `body` | list | per frame `[x, y, z, heading, speed, flags]` |

Positions are in the simulation's internal frame: x east, y up, z south (API `z` up, API `y` north). `heading` is the model yaw in radians, `fov_y` the vertical field of view in degrees, `speed` m/s. `flags` is 0 for an API actor.

![The body path and speed of a real take](/img/feat/recording-take-plot.png)

*A take from a probe against `tools/core/serve.mjs`: 89 frames, 2.933 s, 10,480 bytes, a taxi on autopilot. Left: body path in plan view (x east, y north) with time markers at 0.00, 0.97, 1.97 and 2.93 s. Right: speed rising from 2.94 to 7.24 m/s. The camera stayed at the spectator's pre-take pose.*

No program in this repository reads a take JSON. The readers named in older comments (`tools/ad/record.mjs`, `tools/ad/takes.mjs`) are not on this branch. `core/sim/world.mjs` `setPath({takeData})` can replay a take body through `createReplay` in `sim/game/control.js`, but no command or API call passes it a take.

### Actor tracks

The core's renderer link (`core/api/render.mjs`) records every vehicle, walker and train near the cameras on every tick with `TrackRecorder` (`core/tracks/recorder.mjs`) and sends the result to the renderer in `render.state` as an ATRK frame block (`core/tracks/format.mjs`). `tools/core/replay.mjs` replays an existing `tracks.atrk` plus its camera file through an attached renderer and writes JPEGs. No command on this branch writes a `tracks.atrk` file (`tools/core/take.mjs` is not present). Format: [Actor track format](/reference/actor-tracks).

## Datasets

A dataset is several sensors recording the same frames. `sensor_tick` is in simulated seconds (`0` means every tick), so the loop runs at any wall-clock speed. A camera that is not due on a step delivers nothing; the loop skips that step.

Cameras at one pose with the same `fov` and image size form one group and one capture, so their planes are registered pixel for pixel and carry the same `frame` and `timestamp`. The `frame` is the join key between planes, labels and poses.

What each plane is on disk:

| Plane | Saved by | File |
|---|---|---|
| RGB | `Image.save_to_disk(path)` | 8-bit PNG (`alpha=True` for RGBA) |
| Semantic | `SemanticSegmentationImage.save_to_disk(path, colorize=True)` | palette PNG, or class ids as 8-bit gray with `colorize=False` |
| Depth | `DepthImage.save_to_disk(path)` | `.npy` or `.pfm` (exact floats); `.png` is 16-bit millimetres and clips at 65.535 m |
| Instance | `InstanceSegmentationImage.save_to_disk(path, labels=True)` | PNG of the 24-bit instance codes, plus a `.json` of the labels |
| Labels | `BoundingBoxes.save_to_disk(path)` | JSON |

`path` may contain `%d` or `%06d`, which becomes the frame number. Instance ids are stable while an object exists, so they work as track ids; `actor_id` is the API id (0 for the city's own objects). Static scenery is class-only (instance id 0). The renderer's name, the class table, the seed, the weather and the world settings are not saved by any of these calls; write them to a manifest yourself.

### The example scripts

All are in `PythonAPI/examples/` and take `--host` and `--port` (defaults `127.0.0.1`, 2000).

| Script | What it records | Output |
|---|---|---|
| `data_collection/record_sequence.py` | four cameras (RGB, depth, semantic, instance) on an autopilot SUV, one capture per tick at 20 Hz, `--frames 100` | `rgb/`, `depth/`, `semantic/`, `instance/`, `labels/`, `poses.jsonl`, `tracks.json`, `coco.json` under `--out` |
| `tutorials/record_dataset.py` | a pole-mounted rig over ambient traffic, `--frames 24 --every 20` | `rgb/`, `semantic/`, `instance/`, `depth/`, `annotations_coco.json`, `contact_sheet.png` |
| `data_collection/first_frame.py` | one RGB frame and its boxes | `_out/` |
| `data_collection/camera_path.py` | a still and a 60-step camera path | `_out/camera_path` |
| `data_collection/sensor_suite.py` | the four camera types and class masks | `_out/sensor_suite` |
| `data_collection/boxes_coco_kitti.py` | 2D and 3D boxes in COCO and KITTI | `_out/boxes` |
| `data_collection/actors_control.py` | spawning, driving, walking, chase frames | `_out/actors` |
| `data_collection/weather_time.py` | six lighting and rain conditions | `_out/weather` |

`record_sequence.py` names its files with a counter `000000`, `000001`, … of written frames, not with the server frame. It stores the server `frame` in `poses.jsonl` and in `coco.json`, and skips (and counts) a tick where a plane is missing. `record_dataset.py` and `tutorial_drive_record.py` name their files with the server frame. Whichever scheme a script uses, keep the server `frame` somewhere next to the files.

The full writer loop, manifest and COCO export are in [How to record a dataset](/how-to/record-a-dataset).

## Python and wire calls

| Python | Wire method | Params | Returns |
|---|---|---|---|
| `World.start_take(actor, name)` | `world.start_take` | `id`, `name?` | `{recording: <actor id>}` |
| `World.stop_take(path=None)` | `world.stop_take` | none | the take JSON, or `{frames: 0}` |
| `Sensor.listen(callback)` | `sensor.listen` | `id` | `{listening: true}` |
| `Sensor.stop()` | `sensor.stop` | `id` | `{listening: false}` |

The core records the take; the file write is the Python client's. A client in another language receives the same JSON and writes it itself ([Wire protocol](/reference/wire-protocol)). Related flags: `--pedestrians procedural` and `--res WxH` on `tools/core/serve.mjs`; `kit_host.py --amodal-cuboid` for amodal boxes; `VALDRADA_CELLCACHE` for the cell cache that `core/api/render.mjs` reads.

## Debugging

| Symptom | Cause |
|---|---|
| `stop_take` returns `{frames: 0}` | fewer than two steps with `dt > 0` since `start_take`. Tick at least twice. Steps that only wait for loading have `dt = 0`. |
| `wrong_actor_type` | the actor is a spectator, sensor or controller |
| `no_take` | `stop_take` without a running `start_take` |
| no JSON file | `stop_take` writes only when `path` is given, and the Python process writes it; check the path |
| the camera does not move in the take | the take records the view camera, not the actor. With no camera actor that is the spectator: call `Spectator.follow(actor)` or move it. With a camera actor it is the primary camera's pose: move or attach that camera |
| a dataset has gaps | the rig's `sensor_tick` was not due on that step, or a plane was missing; skip the step and keep the server frame numbers |
| `needs_renderer` | no renderer is attached, or it does not serve one of the outputs. A take still records without a renderer; sensor planes do not |
| actors left in the world | actors stay after the client disconnects; destroy them and restore `world.apply_settings(original)` in a `finally` block |

## Limits and availability

| Capability | Core + Omniverse renderer | Core alone |
|---|---|---|
| `start_take` / `stop_take` | yes | yes |
| RGB, depth, semantic cameras | yes | no (`needs_renderer`) |
| Instance and label rows | yes (`README_M2.md`) | no |
| Amodal box and occlusion | only with `kit_host.py --amodal-cuboid` | no |
| Instance ids of static scenery | class-only (0) | no |

### Default conditions

| Setting | Default |
|---|---|
| take frame rate | 30 fps |
| take name | `"api_take"` |
| take written on stop | only with `path` |
| `sensor_tick` | `0.0` s (every tick) |
| `fixed_delta_seconds` | `0.05` s (20 ticks per simulated second), set by your script |
| image size | `--res`, `1280x720` |
| walker set | `photoreal`; `--pedestrians procedural` for datasets |

::: warning Walkers and dataset use
The default photoreal pedestrian bank is flagged as MetaHuman-derived; Epic's terms forbid building a dataset or training or testing a model with it. Start the core with `--pedestrians procedural` for datasets and record that in your manifest. Details: [Licensing and data](/reference/licensing-and-data).
:::

## Related

- [How to record a dataset](/how-to/record-a-dataset)
- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth)
- [Python API: client and world](/reference/python-api/client-and-world)
- [Actor track format](/reference/actor-tracks)
- [Tutorial: drive and record](/tutorials/drive-and-record)
- [Ground truth](/explanation/ground-truth)
- [Omniverse status and risks](/explanation/omniverse-status-and-risks)
