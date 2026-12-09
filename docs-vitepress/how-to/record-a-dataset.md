---
title: How to record a dataset
kind: how-to
---

# How to record a dataset

Goal: a folder of synchronized frames — RGB, semantic, depth and boxes — with one file per plane per frame and an
index that joins them, recorded at a fixed cadence while the traffic keeps moving.

![A 5 by 4 contact sheet of 20 recorded chase-camera frames, each labelled with its server frame number](/img/howto/record-contact-sheet.jpg)

*`tutorial_drive_record.py` wrote these 20 RGB frames to `out/tutorial-drive-record/rgb`, one capture every 0.5 s of
simulation. This is an Omniverse run with a chase camera 6.5 m behind and 3 m above the taxi. Look at the frame
numbers: they run 3, 13, 23 … 193, not 0–19. That number is the join key, and the same number names the semantic file in
the next folder. The recipe's own default cadence is 1.0 s, so a run of your own will step differently.*

## 1. Start the server for data collection

Use the procedural pedestrian body. The photoreal walkers contain MetaHuman-derived components whose licence forbids
datasets and model training or testing.

```bash
Valdrada.exe --port 2000 --res 1280x720 --pedestrians procedural
```

On Linux add the same flag to the Electron command from
[How to install and start the simulator](/how-to/install-and-start).

## 2. Fix the rig and the cadence

Put every camera at one pose with one field of view and one image size. They then share one capture per tick, and
the planes register pixel for pixel. Record once per simulated second while the world still steps at 0.05 s:

- `EVERY = 20` steps between recorded frames;
- `sensor_tick = EVERY * 0.05 = 1.0` s on every camera;
- a step where the rig is not due delivers nothing, so skip it without consuming a frame.

The clock and the delivery rule are in [Ticks and time](/explanation/tick-and-time).

## 3. Run the complete example first

```bash
python PythonAPI/examples/tutorials/record_dataset.py --frames 24 --every 20
```

It spawns autopilot vehicles and walking pedestrians around W 120th St and Amsterdam Ave, warms up for 6 s, records
the rig once per second, writes a COCO file for the road users and builds a contact sheet. It needs `numpy` and a
renderer that serves labels.

```text
_out/record_dataset/
  rgb/<frame>.png            8-bit RGB
  semantic/<frame>.png       class palette
  instance/<frame>.png       24-bit instance codes
  instance/<frame>.json      that frame's labels: boxes, occlusion, 3D poses, actor ids
  depth/<frame>.png          16-bit millimetres
  annotations_coco.json      one COCO detection file
  contact_sheet.png          quarter-size frames with their boxes
```

Every file is named by the server's frame number, not by `0..N-1`; that number is the join key.

![The dataset tree on the left and the cadence rule on the right: every plane under one frame number, every twentieth 0.05 s step recorded](/diagrams/howto-record-tree.svg)

*The folder is the dataset. The cadence is the other half of the contract: `EVERY = 20`, `sensor_tick = 1.0`, and a
step where the rig is not due writes nothing. A run of your own also writes `frames.jsonl` and `manifest.json`.*

![Four synchronized planes of one recorded M2 frame: RGB, semantic palette, instance codes and depth, all named 000114](/img/howto/record-frame-planes.jpg)

*A real recorded frame from the M2 `record_dataset` run. The four panels are the same frame number and the same camera;
what changes is the plane. Look at the white box truck: it is a white shape in RGB, a navy truck in the semantic plane,
a cyan blob in the instance plane and a mid-grey silhouette in depth. That is how you check that the four files belong
together before training on them.*

## 4. Write your own loop

Start from the setup in [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth): a `world`, a
`lib`, and a `pose`. Add the fourth camera and one queue per output.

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
        bp.set_attribute("amodal", 8)
        bp.set_attribute("min_pixels", 40)
    cam = world.spawn_actor(bp, pose)
    cam.listen(lambda data, k=kind: queues[k].put(data))
    cameras.append(cam)
```

Then tick and write only when the rig is due:

```python
os.makedirs(OUT, exist_ok=True)
written, step = 0, 0
with open(os.path.join(OUT, "frames.jsonl"), "w", encoding="utf-8") as index:
    while written < FRAMES and step < FRAMES * EVERY * 4:
        frame = world.tick()
        step += 1
        if queues["rgb"].empty():                  # the rig is not due on this step
            continue
        data = {k: queues[k].get(timeout=5.0) for k in KINDS}
        if any(d.frame != frame for d in data.values()):
            continue                               # never mix two frames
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

`.npy` is the exact depth; use `.pfm` without `numpy`, or `.png` for 16-bit millimetres clipped at 65.535 m.

## 5. Write a manifest once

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

Use the frame's actual `width`, `height` and `fov` if you changed the server resolution. The class table belongs in
the manifest: ids are data from the core and can change between releases.

## 6. Stop cleanly

```python
for cam in cameras:
    cam.destroy()
world.apply_settings(original)
client.close()
```

Put this in a `finally`. In a script that spawns actors, also restore the ambient traffic counts you changed and
destroy your actors; both outlive the client otherwise.

## Record the provenance beside the frames

Three rules keep a dataset readable across renderers; the reasoning is in [Ground truth](/explanation/ground-truth).

- Join identity on `label.actor_id`, never on the renderer's session-local instance id.
- Mark classes that came from the core's ground fill as surface inferences, and keep the renderer's own class where
  the distinction matters.
- Record the renderer that produced the frame and the outputs it served: ground source, instance coverage, walker set
  and depth timing are renderer facts, not scene facts.

## Adapt it

- **Fewer outputs.** Drop `bounding_boxes` and record the three image planes. On the Omniverse client that is the
  supported set today; `instance` and boxes wait for M2.
- **More frames per second.** Set `EVERY = 1` to record every 0.05 s step; the cost is dominated by the label passes.
- **A moving rig.** Attach the cameras to a vehicle with one offset each and keep the offsets identical, so they stay
  in one capture group. See [How to move a camera or attach it to an actor](/how-to/move-camera-and-attach).
- **A different scene.** Move the spectator, call `world.wait_until_loaded()`, then choose the pose from a junction or
  `m.get_surface(here)["height"]`.
- **A budget.** A measured 100-frame sequence with four sensors at every step wrote 528 MB
  (`docs/data-collection.md`); depth is a large plane. Recording every twentieth step cuts the output by roughly 20×.

::: warning Labels are not free, and not everywhere
`bounding_boxes` and `instance_segmentation` run the label pass even though one has no image; `amodal` adds about
5 ms per measured object. The three.js/browser server serves all five cameras; Omniverse serves `rgb`, `depth` and
`semantic` only until M2. Check [Rendering clients and the alternatives](/explanation/rendering-clients) before
committing to a rig.
:::
