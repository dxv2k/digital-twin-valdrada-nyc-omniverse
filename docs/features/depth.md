---
title: Depth
kind: feature
---

# Depth

`sensor.camera.depth` returns one float32 value per pixel: the distance in metres from the camera along its view axis,
rows top to bottom. Pixels with no geometry hold `depth_max` (1000 m). The Omniverse renderer reads Kit's
`distance_to_image_plane` annotator, the core forwards the plane, and the Python client wraps it in `DepthImage`.

```mermaid
flowchart LR
  A["Kit annotator<br/>distance_to_image_plane"] --> B["capture.py depth_plane()<br/>keep finite values in (0, depth_max),<br/>write depth_max elsewhere"]
  B -- "render.result: depth plane (f32), depth_max" --> C["core: sensor event<br/>format depth_f32, depth_max"]
  C --> D["Python: DepthImage"]
  D --> E[".npy / .pfm: exact float32"]
  D --> F[".png: 16-bit millimetres, clipped at 65.535 m"]
```

![A depth plane from the showcase run at the ground-level camera](/img/feat/depth-map.jpg)

*Depth capture from the 2026-12-05 showcase run (`renderer/tests/acceptance/showcase.py`, view 4, frame 42, 1280 × 720). White is
near, black is far or sky. The camera is 1.8 m above a corner of W 120th St & Amsterdam Ave. The picture is a
normalised preview; the plane itself holds metres.*

## The plane

| Property | Value |
|---|---|
| Format | `depth_f32`, little-endian float32, one value per pixel |
| Unit | metres along the camera's forward axis (not the distance along the pixel's own ray) |
| Layout | row-major, top row first, `width × height` of the capture |
| No geometry | `depth_max`; a served plane contains no NaN or inf |
| `depth_max` | `min(camera far, 1000)`; the core sends `far` = 20000 in every capture, so it is 1000.0 |
| Event fields | `frame`, `timestamp`, `sensor_id`, `type_id`, `transform`, `width`, `height`, `fov`, `depth_max` |
| Python | `DepthImage.raw_data` (bytes), `to_numpy()` (needs numpy), `to_array()` (`array('f')`), `depth_max` |

`depth_max` measured: 1000.0 at `far` 20000 and 500.0 at `far` 500 (`out/spikes/outputs_parity/results.json`).
`DepthImage.depth_max` falls back to 1000.0 only when the event has no `depth_max`.

`transform` is the camera's world pose at capture. Use it, not the spectator's pose, for back-projection.

## From a pixel to a world point

The Python frame is x forward, y left, z up. A camera looks along its +x; image right is its −y and image down is its −z.
`spatialtwin.util.project_point` returns `(u, v, x)` with that convention, and its third value is the same quantity the
plane stores. For a pixel `(u, v)` with depth `d`, focal length `f = width / (2 tan(fov/2))` in pixels, and principal
point `(cx, cy) = (width/2, height/2)`:

| Camera-frame coordinate | Value |
|---|---|
| x | `d` |
| y | `−(u − cx) · d / f` |
| z | `−(v − cy) · d / f` |

`world = transform.location + R · (x, y, z)`, where the columns of `transform.rotation.matrix()` are the forward, left and
up axes.

```python
import math
import numpy as np

def points_from_depth(depth):
    d = depth.to_numpy().astype(np.float64)
    H, W = d.shape
    f = W / (2.0 * math.tan(math.radians(depth.fov) / 2.0))
    v, u = np.mgrid[0:H, 0:W]
    body = np.stack([d, -(u + 0.5 - W / 2) * d / f, -(v + 0.5 - H / 2) * d / f], axis=-1)
    R = np.array(depth.transform.rotation.matrix())
    t = depth.transform.location
    pts = body @ R.T + np.array([t.x, t.y, t.z])
    valid = (d > 0) & (d < depth.depth_max * 0.999)        # drops the no-geometry value
    return pts[valid]
```

To read the depth at a known world point instead, project it and index the plane:

```python
from spatialtwin.util import project_point

p = project_point(vehicle.get_transform().location, depth.transform, depth.width, depth.height, depth.fov)
if p:
    u, v, x = p
    print(depth.to_numpy()[int(v), int(u)], "m measured;", x, "m projected")   # differ when the point is occluded
```

The M1 vehicle check used this comparison: 94.0 % of 168 not-occluded ticks were within 0.5 m of the projected box
centre; median error 0.200 m, p95 0.508 m ([Measurements](/reference/measurements)).

## Sky = `depth_max`

Where nothing is hit, or the hit is at or beyond `depth_max`, the plane holds `depth_max`. A point cloud built from
every pixel gains a shell of points at 1000 m, so mask `d >= 0.999 × depth_max` first. The semantic plane uses the same
threshold: class 0 with depth at or above `0.999 × depth_max` becomes `sky` (1).

The core's [ground-class fill](/features/ground-classes) reads this plane and skips pixels at or above the same
threshold.

## Saving

`DepthImage.save_to_disk(path)` picks the format from the extension:

| Extension | Encoding | Precision | Rows | Needs numpy |
|---|---|---|---|---|
| `.npy` | float32 array | exact | top first | yes |
| `.pfm` | portable float map, `Pf`, scale `-1.0` | exact | bottom first | no |
| `.png` (and any other extension) | 16-bit grayscale, `clip(d × 1000, 0, 65535)` millimetres, big-endian | 1 mm, saturates at 65.535 m | top first | yes |

Every surface beyond 65.535 m and every no-geometry pixel becomes 65535 in the PNG. Use `.npy` or `.pfm` for training
data that needs the far field.

![Two depth views: near saturation and a street-level gradient](/img/feat/depth-near-saturation.jpg)

*View 2 (1.65 m sidewalk camera, frame 18) and view 1 (2.2 m street camera, frame 6) of the same run. Near objects at
1 m and 2 m look alike in this preview because of its brightness scaling.*

## Capture size

| Item | Value |
|---|---|
| Limit | up to 8192 × 8192; the renderer clamps each side to 1..8192 |
| Tiling | a side above 4096 is rendered as tiles of at most 4096 × 4096 and stitched (`Capturer._capture_tiled` in `capture.py`) |
| Tile borders | no correction: image-plane depth is the same for a pixel in any tile |
| Parity | an 8192 × 8192 capture (four 4096² tiles) differs from a direct capture of the same view by 0.007 % at p99 (`out/spikes/outputs_parity/results.json`, `tiled_8192.depth_rel_err_p99` = 6.97e-5) |
| Errors | on a GPU shared with other jobs the capture guard can refuse the allocation and answer `internal`; an `rgb` capture above 4096 a side is answered `bad_request` (RGB is always rendered at the server's `--res`) |

## Other entry points

| Route | Detail |
|---|---|
| Python | `sensor.camera.depth`, `listen()`, `DepthImage` ([Python API: sensors](/reference/python-api/sensors)) |
| Render protocol | request output `depth`; the answer's plane is `depth_f32` and its params carry `depth_max` ([Render protocol](/reference/render-protocol)) |
| Resolution | the camera attribute `image_size_x` / `image_size_y`; no command-line flag sets the depth unit or the sentinel |

When a semantic capture needs the ground fill, the core adds `depth` to the request and removes it from the answer unless
the script also has a depth camera in the same group.

## Debugging

| Check | What it tells you |
|---|---|
| `depth.depth_max` | the value that means no geometry for this capture |
| `depth.to_numpy().min()`, `.max()` | all `depth_max` means the camera sees no geometry (wrong pose, tiles not loaded) |
| share of pixels `>= 0.999 × depth_max` | sky share; an unexpected value points at the pose or the stage |
| `depth.width`, `depth.height` against the RGB event | a mismatch means the cameras are not in one group or RGB used `--res` |
| `depth.frame` against `sem.frame` | whether both planes come from the same tick |
| `timing.sensors[i].renderer.depth_ms`, `read_ms` | time spent reading the depth annotator back, not rendering |
| a moving camera's depth looks one capture old | compare `frame` and the image content before trusting the plane. `VALDADA_DEBUG_STALE_DEPTH=1` makes the renderer serve depth one capture behind on purpose, to test such checks |

## Related

- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth)
- [Python API: Sensors](/reference/python-api/sensors)
- [Render protocol](/reference/render-protocol)
- [Ground classes](/features/ground-classes): how the fill reads depth.
- [Bounding boxes](/features/bounding-boxes): projecting a 3D box and sampling depth at its centre.
- [Ground truth](/explanation/ground-truth)
- [Measurements](/reference/measurements)
