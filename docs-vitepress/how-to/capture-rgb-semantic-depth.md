---
title: How to capture RGB, semantic and depth
kind: how-to
---

# How to capture RGB, semantic and depth

Goal: one capture at one camera pose, with the beauty frame, the class-id image and metric depth written to disk and
all three taken from the same simulation step. This rig also runs on the Omniverse client, which serves these three
outputs today.

![One showcase capture split into RGB, semantic palette and depth; the same intersection and the same frame in all three panels](/img/howto/capture-planes.png)

*A real capture from `showcase.py`, view 3 ("25 m oblique"), frame 30, drawn by Omniverse Kit. The three panels are the
three outputs of one sensor group. Look for the same four crosswalks and the same white box truck in each: that is what
"registered" means. The depth panel uses bright = near, so the right-hand building wall is the brightest surface.*

## 1. Connect and load the area

```python
import os

import spatialtwin
from spatialtwin import Location, Rotation, Transform

HOST, PORT = "127.0.0.1", 2000
OUT = "_out/capture"

client = spatialtwin.Client(HOST, PORT)
client.set_timeout(120.0)
world = client.get_world()
original = world.get_settings()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)   # height 0: the junction carries the ground height
world.get_spectator().set_transform(Transform(here + Location(0, 0, 30)))
world.wait_until_loaded()                               # map queries and cameras only see loaded tiles
```

Synchronous mode makes the world advance only on `world.tick()`, so file writes cannot change the scene between
captures. For how ticks and sensor delivery interact, see [Ticks and time](/explanation/tick-and-time).

## 2. Choose the pose

```python
junction = m.get_junctions(center=here, radius=60)[0]
pose = Transform(junction.location + Location(-24, -22, 9), Rotation(pitch=-12, yaw=45))
```

The junction's location is on the ground (about 3.4 m above the zero that `geolocation_to_location` returns), which
keeps the camera above the street instead of inside it. For a ground-level shot use
`m.get_surface(here)["height"]` and add your eye height.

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

All three share the parent (none), the transform, the field of view and the image size, so the server renders one
capture and derives the three planes from it. RGB ignores `image_size_x`/`image_size_y` and always renders at the
server's `--res`.

![The capture rig: one pose and field of view feed rgb, semantic_segmentation and depth cameras, one world tick produces one capture, and four files are written with one frame number](/diagrams/howto-capture-rig.svg)

*The contract is the pose, the field of view and the size. What to check in your own script: the three `.frame` values
agree, and the two label planes are written as ids, not only as the palette image.*

## 4. Step once the rig has settled, then save

```python
try:
    for _ in range(20):                         # let lighting and the image history settle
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

Run it with `python capture.py` while the server is up. It prints the frame number and the server resolution, and
writes:

```text
_out/capture/
  rgb.png           8-bit RGB
  semantic.png      class colours (readable, not the identity)
  semantic_ids.png  8-bit grey: the class id
  depth.npy         float32 metres along the view axis
```

![A grayscale depth plane of the same intersection: the near building wall and foreground road are bright, the far end of the street is dark](/img/howto/capture-depth.jpg)

*The depth plane alone, from the same showcase capture. Bright means near. Look at the smooth gradient on the road and
the bright wall on the right; the far end of the avenue fades to black. This is a preview of `depth.png`; the metric
values are in `depth.npy` (float32 metres).*

![The original project's guide image: a two by two grid of RGB, semantic, instance and depth outputs from a city scene](/img/howto/capture-sensors-original.jpg)

*The original project's output family (`docs-vitepress/assets/guide/sensors.jpg`), not this run. Top-left is RGB, top-right
semantic classes, bottom-left instance colours and bottom-right depth. Use it to see what the fourth camera,
`instance_segmentation`, adds; the panels are illustrative and may not all be one frame, so do not use them to check
registration.*

A label rig costs more than a bare step because of the label and depth passes. If `world.tick()` times out, raise
`client.set_timeout()`.

The frame stamps agree because the core stamps the result with the capture's frame, but the Omniverse depth annotator
has been measured to return the previous capture's depth. On a moving rig, read depth one step later or use the
semantic plane ([Ground truth](/explanation/ground-truth)).

## Adapt it

- **Capture less often than you simulate.** Set `bp.set_attribute("sensor_tick", 1.0)` to capture once per simulated
  second while the traffic keeps stepping at 0.05 s.
- **Different sizes for the label cameras.** Set `image_size_x` and `image_size_y` on the semantic and depth
  blueprints. All cameras in one pose group must use the same size to keep one capture.
- **Add instance segmentation.** Append `instance_segmentation` to the tuple; it costs no extra capture at the same
  pose, but adds instance codes and labels. Decode it with
  [How to decode segmentation planes](/how-to/decode-segmentation).
- **Add boxes.** `sensor.camera.bounding_boxes` returns labels without an image; see
  [How to get bounding boxes](/how-to/get-bounding-boxes).
- **Depth as an image.** `depth.save_to_disk("depth.png")` writes 16-bit millimetres and saturates at 65.535 m. Keep
  `.npy` or `.pfm` when the far field matters; `.npy` needs numpy, `.pfm` does not.

The five camera blueprints and every camera attribute are listed in
[Python API: Sensors](/reference/python-api/sensors).

::: warning No renderer, no pixels
On the API-only core (`tools/core/serve.mjs`), `camera.listen()` raises `needs_renderer`. That is not retried and not
a client bug: attach the server's page, Unreal or the Omniverse client, or use the full server.
:::
