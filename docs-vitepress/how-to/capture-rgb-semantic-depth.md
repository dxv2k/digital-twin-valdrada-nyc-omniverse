---
title: How to capture RGB, semantic and depth
kind: how-to
---

# How to capture RGB, semantic and depth

Goal: spawn an `rgb`, a `semantic_segmentation` and a `depth` camera at one pose, call `world.tick()` once, and write
three images from the same frame to `_out/capture/`. The core asks the renderer for one capture and splits it into the
three camera events.

```mermaid
sequenceDiagram
  participant S as your script
  participant C as core (node)
  participant R as renderer (Isaac Sim)
  S->>C: world.tick()
  C->>C: step 0.05 s: traffic, walkers, attached cameras
  C->>R: render.state (pose of every actor)
  C->>R: render.capture (one pose and fov and size, outputs rgb and semantic and depth)
  R-->>C: planes rgba8, class_u8, depth_f32
  C-->>S: one sensor event per camera, all with the same frame
  C-->>S: tick reply with the frame number
```

![One capture split into RGB, semantic palette and depth: the same intersection and the same white box truck in all three panels](/img/howto/capture-planes.png)

*`showcase.py`, view 3 ("25 m oblique"), frame 30, drawn by Isaac Sim. The three panels are the three outputs of one
tick. The depth panel is drawn bright = near.*

## Prerequisites

- The core and the Omniverse renderer are running on port 2000: `tools/usd/omniverse/run_omniverse.py` starts both
  ([Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer)). Without a renderer there are no pixels.
- `pip install -e PythonAPI` (package `spatialtwin`). `numpy` is needed to save `depth.npy` and `depth.png` (and for
  every `to_numpy()`); `depth.pfm` and the RGB and semantic PNG files need nothing.

## What each camera delivers

| Blueprint | Python class | Pixel format | Saved as |
|---|---|---|---|
| `sensor.camera.rgb` | `Image` | 8-bit RGBA, rows top to bottom, always the core's `--res` (default 1280x720) | PNG without alpha; `alpha=True` keeps it |
| `sensor.camera.semantic_segmentation` | `SemanticSegmentationImage` | one `uint8` class id per pixel | palette PNG, or grey PNG of the ids with `colorize=False` |
| `sensor.camera.depth` | `DepthImage` | `float32` metres along the view axis; 1000 m (`depth_max`) is sky | `.npy`, `.pfm` (exact) or `.png` (16-bit millimetres, clipped at 65.535 m) |

## 1. Connect, switch to synchronous mode, load the area

```python
import os

import spatialtwin
from spatialtwin import Location, Rotation, Transform

OUT = "_out/capture"

client = spatialtwin.Client("127.0.0.1", 2000)
client.set_timeout(120.0)
world = client.get_world()
original = world.get_settings()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)   # W 120th St and Amsterdam Ave, altitude 0
world.get_spectator().set_transform(Transform(here + Location(0, 0, 30)))
world.wait_until_loaded()                               # the core loads the tiles around the spectator
```

In synchronous mode the core advances only on `world.tick()` ([Ticks and time](/explanation/tick-and-time)).
`wait_until_loaded()` returns when the tiles around the spectator are in; map queries and cameras see only loaded tiles.

## 2. Choose the pose

```python
junction = m.get_junctions(center=here, radius=60)[0]
pose = Transform(junction.location + Location(-24, -22, 9), Rotation(pitch=-12, yaw=45))
```

`junction.location` lies on the ground, so `+ Location(-24, -22, 9)` puts the camera 9 m above the street.
`geolocation_to_location` returns altitude 0, not the ground height: for a ground-level shot use
`m.get_surface(here)["height"]` plus your eye height.

## 3. Spawn the three cameras at that pose

```python
lib = world.get_blueprint_library()
latest, cameras = {}, []

for kind in ("rgb", "semantic_segmentation", "depth"):
    bp = lib.find("sensor.camera." + kind)
    bp.set_attribute("fov", 70)                 # horizontal, degrees
    cam = world.spawn_actor(bp, pose)
    cam.listen(lambda data, kind=kind: latest.__setitem__(kind, data))
    cameras.append(cam)
```

The core groups listening cameras by parent, transform, `fov` and image size (`runSensors` in `sim/api/bridge.js`). All
cameras of one group get one `render.capture`, so these three cost one render. A camera with another pose, `fov` or
`image_size_x`/`image_size_y` is a separate group and a separate render. The `rgb` camera ignores `image_size_x` and
`image_size_y`; the other cameras default to the same size.

## 4. Tick, check the frames, save

```python
try:
    for _ in range(20):                         # skip the first captures: warm-up, exposure still settling
        frame = world.tick()

    rgb, sem, depth = (latest[k] for k in ("rgb", "semantic_segmentation", "depth"))
    assert rgb.frame == sem.frame == depth.frame == frame

    os.makedirs(OUT, exist_ok=True)
    rgb.save_to_disk(os.path.join(OUT, "rgb.png"))
    sem.save_to_disk(os.path.join(OUT, "semantic.png"))                      # class palette
    sem.save_to_disk(os.path.join(OUT, "semantic_ids.png"), colorize=False)  # one class id per pixel
    depth.save_to_disk(os.path.join(OUT, "depth.npy"))                       # float32 metres
    print("frame", frame, rgb.width, "x", rgb.height)
finally:
    for cam in cameras:
        cam.destroy()
    world.apply_settings(original)
    client.close()
```

`world.tick()` returns after every listening camera has delivered, so `latest` holds the current frame's data when it
returns. Steps 1 to 3 print nothing. Run `python capture.py`. Expected output: one line, `frame <n> 1280 x 720`, and these files:

| File | Content |
|---|---|
| `_out/capture/rgb.png` | 8-bit RGB |
| `_out/capture/semantic.png` | class colours, for looking at |
| `_out/capture/semantic_ids.png` | 8-bit grey, the pixel value is the class id (train on this one) |
| `_out/capture/depth.npy` | `float32` metres, shape (720, 1280) |

![The depth plane of the same intersection: the near building wall and foreground road are bright, the far end of the street is dark](/img/howto/capture-depth.jpg)

*The depth plane of the same capture as an image, bright = near. The metric values are in `depth.npy`.*

The depth plane may lag by one capture: the Omniverse depth annotator returned the previous capture's depth in an
earlier rig while RGB and semantic were current ([Ground truth](/explanation/ground-truth)). Whether this affects the
API's depth plane was not tested, so this page makes no claim either way. The frame numbers on the three events match
regardless.

## When it fails

| Symptom | Cause | Fix |
|---|---|---|
| `cam.listen()` raises `needs_renderer` | no renderer is attached to the core (`tools/core/serve.mjs` alone draws nothing) | start `run_omniverse.py`, or `run_omniverse.py --attach` against a running core |
| `world.tick()` raises `needs_renderer` | a renderer is attached but does not serve one of the outputs; the exception names the sensor and the missing output | attach a renderer that serves `rgb`, `semantic` and `depth` (the Omniverse renderer serves all five outputs) |
| `world.tick()` times out | the capture passes take longer than the client timeout | `client.set_timeout(300.0)` |
| Every pixel of `semantic_ids.png` is 0 | the capture is empty | [How to fix empty semantic captures](/how-to/fix-empty-semantic-captures) |
| `ImportError: ... needs numpy` | `depth.npy` and `depth.png` need numpy | `pip install numpy`, or save `depth.pfm` |
| Transient capture errors (`renderer_timeout`, `renderer_gone`) | not raised by default; they are in `world.last_tick["timing"]["sensors"]` | call `world.tick(raise_on_sensor_error=True)` to raise them |

## Variations

| Goal | Change |
|---|---|
| Capture less often than you simulate | `bp.set_attribute("sensor_tick", 1.0)` captures once per simulated second while the world steps at 0.05 s |
| Different size for the label cameras | set `image_size_x` and `image_size_y` on the semantic and depth blueprints; the camera then forms its own group and is rendered separately |
| Add instance segmentation | add `instance_segmentation` to the tuple; it joins the same group and adds the instance pass ([How to decode segmentation planes](/how-to/decode-segmentation)) |
| Boxes without an image | `sensor.camera.bounding_boxes` ([How to get bounding boxes](/how-to/get-bounding-boxes)) |
| Depth as a PNG | `depth.save_to_disk("depth.png")` writes 16-bit millimetres and clips at 65.535 m; keep `.npy` or `.pfm` when the far field matters |

The camera blueprints and attributes are listed in [Python API: Sensors](/reference/python-api/sensors).
