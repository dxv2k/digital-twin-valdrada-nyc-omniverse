---
title: How to record a dataset
kind: how-to
---

# How to record a dataset

Goal: a folder with one RGB, one semantic, one depth and one label file per recorded frame, all named by the same frame number, plus an index. The ready-made script is `PythonAPI/examples/tutorials/record_dataset.py`; this page runs it, then shows the loop it is built on.

```mermaid
sequenceDiagram
  participant S as your script
  participant C as core
  participant R as renderer
  S->>C: world.tick()
  C->>C: advance 0.05 s, find the cameras due this step
  C->>R: render.capture, one per camera group
  R-->>C: rgb, semantic, instance, depth planes and labels
  C-->>S: one sensor event per camera, then the tick reply with the frame number
  S->>S: write every file as frame number .png
```

Cameras with the same parent, the same offset, the same `fov` and the same image size form one group and share one `render.capture` (`runSensors` in `sim/api/bridge.js`). A camera with its own pose costs an extra capture per tick. A camera whose `sensor_tick` is not yet elapsed is not in the step, so its queue stays empty.

![Four planes of one recorded frame, RGB, semantic palette, instance codes and depth, all named 000114](/img/howto/record-frame-planes.jpg)

*One frame as four files with the same name `000114`, from a `record_dataset.py` run. The white box truck is white in RGB, navy in the semantic plane, one flat colour in the instance plane and a grey silhouette in depth. If the truck is in a different place in two planes, the files were taken from different frames. The frame numbers of one run do not start at 0 and step by `--every` ticks; the recorded frame number is what ties the files of one frame together.*

## Prerequisites

- Core and renderer running on one port, as in [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer). For a dataset, start the core with `--pedestrians procedural`, and the renderer with `--amodal-cuboid` (flags after `--` go to `kit_host.py`):

  ```bash
  node tools/core/serve.mjs --port 2000 --res 1280x720 --pedestrians procedural
  python3 tools/usd/omniverse/run_omniverse.py --attach --port 2000 -- --amodal-cuboid
  ```

  Without `--amodal-cuboid` the renderer announces `amodal: false`, and the label JSON has no `amodal_bbox` and no `occlusion`.
- `--res` is the image size every camera gets unless it sets `image_size_x` and `image_size_y`.
- `--pedestrians procedural` sends no CARLA walker table: the library has one walker blueprint, `walker.pedestrian.procedural`, and the renderer draws one of the 49 Rocketbox bodies (MIT licence) per walker (`tools/usd/omniverse/valdrada_omni/walker_pool.py`). The default `photoreal` sends one blueprint id per CARLA variant (`walker.pedestrian.0000`, ...) and the renderer substitutes a Rocketbox body for each; `procedural` keeps the CARLA variant names out of your labels. The licence position of the CARLA pedestrian assets is in [Licensing](/data/licensing#metahuman-notice).
- `numpy` for depth `.png` and `.npy` files and for the contact sheet.

## 1. Run the example

```bash
python PythonAPI/examples/tutorials/record_dataset.py --frames 24 --every 20
```

Options: `--host`, `--port 2000`, `--frames 24`, `--every 20` (simulation steps between recorded frames), `--vehicles 20`, `--walkers 40`, `--warmup 6.0` (seconds), `--seed 3`, `--out _out/record_dataset`.

The script does this, in order:

1. Sets synchronous mode with `fixed_delta_seconds=0.05`.
2. Moves the spectator to W 120th St and Amsterdam Ave and calls `world.wait_until_loaded()`.
3. Spawns up to 20 autopilot vehicles on spawn points within 120 m of the junction, and 40 walkers with AI controllers that walk between the junction's corners.
4. Ticks for the warm-up (6 s, 120 ticks) so the traffic spreads out.
5. Spawns four cameras at one pose, 24 m south-west of the junction centre and 8 m up, pitched down 12 degrees, `fov` 70, `sensor_tick = every * 0.05`: `rgb`, `semantic_segmentation`, `instance_segmentation` (with `amodal=8`) and `depth`.
6. Ticks until it has the requested number of frames. On a step where no image arrived it continues; on a step where all four arrived it writes the files, one COCO entry, and a thumbnail.
7. Writes `annotations_coco.json` and `contact_sheet.png`, destroys its actors and restores the original world settings.

Output, with `<frame>` the six-digit server frame number:

| Path | Content |
|---|---|
| `rgb/<frame>.png` | 8-bit RGB |
| `semantic/<frame>.png` | class ids drawn in the class palette |
| `instance/<frame>.png` | 24-bit instance codes in the RGB channels |
| `instance/<frame>.json` | that frame's labels: box, class, `actor_id`, world pose, and with `--amodal-cuboid` the amodal box and occlusion |
| `depth/<frame>.png` | 16-bit PNG, millimetres, clipped at 65.535 m |
| `annotations_coco.json` | one COCO detection file of the cars, buses, trucks, bicycles and pedestrians with at least 100 visible pixels |
| `contact_sheet.png` | quarter-size frames with their boxes drawn |

Each recorded frame prints `frame <n>: <k> road users, <j> of them spawned here`, and the last line gives the frame, box and per-class counts.

Each `contact_sheet.png` tile is a quarter-size RGB frame with the road-user boxes drawn on it, 4 tiles per row.

## 2. Write your own loop

Cameras with the same pose and `fov` share one capture, and `sensor_tick = EVERY * DT` makes them fire once per `EVERY` steps. The setup (`world`, `lib`, `pose`) is the one in [Capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth).

```python
import json
import os
import queue

KINDS = ("rgb", "semantic_segmentation", "depth", "bounding_boxes")
DT, EVERY, FRAMES = 0.05, 20, 100
OUT = "_out/run"

queues = {k: queue.Queue() for k in KINDS}
cameras = []
for kind in KINDS:
    bp = lib.find("sensor.camera." + kind)
    bp.set_attribute("fov", 70)
    bp.set_attribute("sensor_tick", EVERY * DT)
    if kind == "bounding_boxes":
        bp.set_attribute("amodal", 8)       # amodal box for the 8 largest rows; needs --amodal-cuboid on the renderer
        bp.set_attribute("min_pixels", 40)  # drop objects smaller than 40 visible pixels
    cam = world.spawn_actor(bp, pose)
    cam.listen(lambda data, k=kind: queues[k].put(data))
    cameras.append(cam)
```

Tick, and write only on steps where the cameras fired:

```python
os.makedirs(OUT, exist_ok=True)
written, step = 0, 0
with open(os.path.join(OUT, "frames.jsonl"), "w", encoding="utf-8") as index:
    while written < FRAMES and step < FRAMES * EVERY * 4:
        frame = world.tick()
        step += 1
        if queues["rgb"].empty():                  # the cameras did not fire on this step
            continue
        data = {k: queues[k].get(timeout=5.0) for k in KINDS}
        if any(d.frame != frame for d in data.values()):
            continue                               # skip a step whose files carry different frame numbers
        rgb, sem, depth, boxes = (data[k] for k in KINDS)
        name = f"{frame:06d}"
        rgb.save_to_disk(os.path.join(OUT, "rgb", name + ".png"))
        sem.save_to_disk(os.path.join(OUT, "semantic", name + ".png"))
        sem.save_to_disk(os.path.join(OUT, "semantic_ids", name + ".png"), colorize=False)
        depth.save_to_disk(os.path.join(OUT, "depth", name + ".npy"))
        boxes.save_to_disk(os.path.join(OUT, "boxes", name + ".json"))
        index.write(json.dumps({
            "frame": frame, "timestamp": rgb.timestamp,
            "camera": rgb.transform.to_dict(), "width": rgb.width, "height": rgb.height,
            "fov": rgb.fov, "objects": len(boxes.labels),
            "road_users": len(boxes.filter(classes=("car", "bus", "truck", "bicycle", "pedestrian"),
                                           min_area=100)),
        }) + "\n")
        written += 1
```

`save_to_disk` creates the folders. Its formats:

| Call | File |
|---|---|
| `Image.save_to_disk(path)` | 8-bit RGB PNG (`alpha=True` for RGBA) |
| `SemanticSegmentationImage.save_to_disk(path)` | class-palette PNG; `colorize=False` writes the class ids as an 8-bit grey PNG |
| `DepthImage.save_to_disk(path)` | `.npy` (float32 metres, needs numpy), `.pfm` (float32, no numpy) or `.png` (16-bit millimetres, clipped at 65.535 m, needs numpy) |
| `BoundingBoxes.save_to_disk(path)` | JSON with the camera, the frame and one entry per object |
| `InstanceSegmentationImage.save_to_disk(path)` | RGB PNG of instance codes, plus a `.json` next to it unless `labels=False` |

## 3. Write a manifest once

```python
manifest = {
    "frames": written,
    "server": client.get_server_info(),
    "dt": DT, "every": EVERY, "sensor_tick": EVERY * DT,
    "camera_pose": pose.to_dict(),
    "K": spatialtwin.util.camera_intrinsics(rgb.width, rgb.height, rgb.fov),
    "classes": world.get_semantic_classes(),
}
with open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=1)
```

Take `width`, `height` and `fov` from the last frame, not from constants, if you changed the core's `--res`. The class table goes in the manifest because it is read from `tools/usd/omniverse/semantic_classes.json` by the core and can change between versions.

## 4. Stop

```python
for cam in cameras:
    cam.destroy()
world.apply_settings(original)    # original = world.get_settings() taken before apply_settings
client.close()
```

Put this in a `finally`. Destroy every actor you spawned, and restore any ambient traffic counts you changed; they stay in the core after your script exits.

## Fields to store with the frames

- Join an object across frames and cameras on `label.actor_id`. The instance id in the code image is stable only within one session.
- The core fills ground pixels with the finer classes `gutter`, `bus_lane`, `plaza` and `footpath` from its surface query by default; the renderer's own labels lack them. Store which mode you used ([Choose where ground classes come from](/how-to/choose-ground-class-source)).
- Store the renderer and the `--res`, `--pedestrians` and seed values you started with. [Ground truth](/explanation/ground-truth) says what each plane holds.

## Variations

| Goal | Change |
|---|---|
| Fewer outputs | Drop `bounding_boxes`; the three image planes stay in one group. |
| Every step | `EVERY = 1`: one frame per 0.05 s of simulation. The label passes cost more than the image planes. |
| A moving rig | Spawn the cameras with `attach_to=vehicle` and the same offset each, so they stay one group. See [Move a camera or attach it to an actor](/how-to/move-camera-and-attach). |
| Another place | Move the spectator, call `world.wait_until_loaded()`, then take the pose from a junction or from `m.get_surface(here)["height"]`. |

`bounding_boxes` and `instance_segmentation` run a label pass even though `bounding_boxes` has no image. `amodal` is computed from each actor's pose and its kind's dimensions, not from a second render ([How to get bounding boxes](/how-to/get-bounding-boxes#_3-read-the-amodal-box-and-occlusion)). In the S1 spike, adding the instance pass raised the readback from 4.4 to 19.5 ms ([Measurements](/reference/measurements)); that is a spike number, not a measurement of this script. Depth is the largest plane: a 1280 x 720 `.npy` is 3.7 MB (1280 x 720 x 4 bytes).

## If it fails

| Symptom | Cause and fix |
|---|---|
| `needs_renderer` raised by `world.tick()` | No renderer is attached to the core, or the attached one cannot serve a camera's output. Run `python3 tools/usd/omniverse/run_omniverse.py --attach --port 2000` and wait for it to report attached. |
| The loop ends with fewer than `FRAMES` files | `step` reached `FRAMES * EVERY * 4` without enough fired steps, for example because a mismatched `frame` skipped several. Check that all four cameras share pose, `fov` and size. |
| `queue.Empty` after `queues["rgb"].empty()` was false | One of the other cameras did not deliver in 5 s. Look at the renderer log (`docker logs valdrada-omni-renderer`) for a failed capture. |
| Labels are empty or missing instances | See [Fix empty semantic captures](/how-to/fix-empty-semantic-captures). |
