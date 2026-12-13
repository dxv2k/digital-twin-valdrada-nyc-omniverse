---
title: Depth
kind: feature
---

# Depth

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

`sensor.camera.depth` returns a metric depth plane: one float32 value per pixel, in metres, measured along the
camera's view axis, with rows top to bottom. The plane also carries a `depth_max` value through which the renderer
marks "no geometry here" — sky or anything at or beyond the far clip. The Python client wraps the plane in
`DepthImage`, which can save it exactly (`.npy`, `.pfm`), convert it to 16-bit millimetres (`.png`), or hand back a
numpy array for projection. Depth is the geometric half of ground truth: it is what turns a pixel into a point and what
the core's ground-class fill reads.

![A depth plane from the showcase run at the ground-level camera](/img/feat/depth-map.jpg)

*A real depth capture from the 2026-12-05 showcase run (`valdrada_omni/showcase.py`, view 4 "Across the intersection",
frame 42, 1280 × 720, Omniverse Kit). White is near, black is far or sky. The camera is 1.8 m above a corner looking
diagonally across W 120th St & Amsterdam Ave; the foreground sidewalk and the near building face are bright, the far
corners fall to grey, and the sky gap is black. Look at the smooth gradient along the road: it is a distance field along
the view axis, not a disparity image.*

![The depth plane, its sentinel, the PNG encoding and the back-projection](/diagrams/feat-depth.svg)

*The whole depth path in one diagram: the renderer's view-axis buffer becomes a `depth_f32` plane with `depth_max`,
`DepthImage` saves it exactly or as a clipped 16-bit PNG, and the back-projection formula turns a pixel into a world
point. The lower right warning is the rule that matters most: `depth_max` is "no hit", not a distance.*

## General features

### The plane and its units

| Property | Value |
|---|---|
| Format | `depth_f32`, little-endian float32, one value per pixel |
| Unit | Metres along the camera's view axis (the sensor's forward axis), not Euclidean ray distance |
| Layout | Row-major, top to bottom; `width × height` matches the capture |
| Missing geometry | `depth_max`, a finite sentinel; a served plane carries no NaN or inf |
| Python type | `DepthImage`; `raw_data` is the plane, `depth_max` is the sentinel |
| Event fields | `frame`, `timestamp`, `sensor_id`, `type_id`, `transform`, `width`, `height`, `fov`, `depth_max` |

The view-axis convention matches the rest of the API: `spatialtwin.util.project_point` returns the camera-space `x` as its
third value, and that is the same quantity stored in the plane. For a camera looking along `+x`, a pixel at `(u, v)`
with depth `d` is at body-frame `(x, y, z) = (d, -(u-cx)·d/fx, -(v-cy)·d/fy)`, because image right is the camera's
`-y` and image down is its `-z`.

The event's `transform` is the sensor's world pose at capture. Use it, not the spectator's pose, for back-projection.

### `depth_max` is a sentinel

The renderer writes `depth_max` where no surface was hit, and also where a surface is at or beyond the effective far
distance. The value is per capture and per renderer:

| Backend | `depth_max` | Evidence |
|---|---|---|
| Browser three.js page | `1000 m` by default (the perception pass's `depthmax` default) | `sim/perception/segRender.js`; the depth shader clamps `vViewZ / uDepthMax` |
| Unreal 5 | `min(camera far, 1000 m)` | `ValdradaCapture.cpp` (`DepthMax = min(J.Far, DepthMaxM)`, `DepthMaxM = 1000`) |
| Omniverse Kit | `min(camera far, 1000 m)` | `capture.py` (`DEPTH_MAX_M = 1000`, `depth_plane`); measured `depth_max 1000.0` at `far` 20000 and `500.0` at `far` 500 (`out/spikes/outputs_parity/results.json`) |

Read `DepthImage.depth_max` instead of assuming a value. The Python class falls back to `1000.0` only when the event
omits the field, which should not happen on a served capture. All three live backends cap the sentinel at 1000 m, so a
sky value is comparable unless the camera's `far` is below 1000 m, where Unreal and Omniverse report `far`.

### Sky and the semantic plane

On the browser the depth pass clears to `depth_max`; on Unreal a pixel with no finite hit or with a depth at/over
`DepthMax` is stored as `DepthMax`; on Omniverse non-finite, or at/over `min(far, 1000 m)`, is stored as that same
`depth_max`. Sky is therefore a depth value, not a separate mask.

Two consequences follow:

- **Do not make a point from `depth_max`.** It means "no hit", not "a wall 20 km away". A point cloud that includes it
  gains a sphere of points at the far plane.
- **The semantic sky rule is now the same on the two live renderers.** Unreal and Omniverse (since M2's label path was
  reworked) both call a pixel sky when its class is 0 **and** its depth is at least `0.999 × depth_max`; the browser
  labels its sky directly. The depth plane alone cannot tell you which convention produced a class-1 pixel. See
  [Semantic segmentation](/features/semantic-segmentation).

### Exact and lossy encodings

`DepthImage.save_to_disk(path)` chooses by extension:

| Extension | Encoding | Range and precision | Rows |
|---|---|---|---|
| `.npy` | float32 array, numpy `.npy` | exact plane; needs numpy | top to bottom |
| `.pfm` | portable float map, `Pf`, scale `-1.0` | exact plane; no numpy needed | bottom to top |
| `.png` | 16-bit grayscale, millimetres | `clip(d × 1000, 0, 65535)`; saturates at **65.535 m**; needs numpy | top to bottom |

The PNG is the trap. It is a good preview and a compact 16-bit file, but every surface beyond 65.535 m and every sky
pixel becomes the same value (65535). Keep `.npy` or `.pfm` whenever the far field matters. The PNG is big-endian
because PNG is; the writer converts with `astype(">u2")`.

![Two depth views: near saturation and a street-level gradient](/img/feat/depth-near-saturation.jpg)

*Two more views from the same 2026-12-05 showcase run: view 2, the 1.65 m sidewalk camera (frame 18), and view 1, the
2.2 m street-level camera (frame 6). In view 2 the near pole, bike rack and pedestrian are almost uniformly white —
the near range is saturated, so two objects at 1 m and 2 m look alike. In view 1 the road keeps a visible gradient.
Read the white end as "closer than the display's near clamp", not as a precise distance.*

### Precision by backend

| Backend | Storage and quantum | Note |
|---|---|---|
| Browser page | 24-bit integer packed into RGB, `d = floor(clamp(vViewZ / depth_max, 0, 1) × 16,777,215)` | Quantum `depth_max / 16,777,215`, about 6 × 10⁻⁵ m at 1000 m; the API converts back to float32 |
| Unreal 5 | scene depth stored in centimetres, read as `R × 0.01` | About 1 cm quantum; values at/over `depth_max` become the sentinel |
| Omniverse | `distance_to_image_plane` float32 annotator | Float precision; non-finite/`>= far` becomes `depth_max` |

The browser's 24-bit packing is why `depth_max` must travel with the plane: the same integer means a different metre
value at a different maximum.

## Notable options

### Read depth at a projected point

The most common use is to ask "how far away is the object whose box centre I projected?":

```python
import spatialtwin
from spatialtwin.util import project_point

latest = {}
cam = world.spawn_actor(lib.find("sensor.camera.depth"), pose)
cam.listen(lambda data: latest.update(depth=data))
for _ in range(20):
    world.tick()

depth = latest["depth"]
label = world.get_actors().filter("vehicle.*")[0]
p = project_point(label.get_transform().location, depth.transform, depth.width, depth.height, depth.fov)
if p:
    u, v, _ = p
    d = depth.to_numpy()[int(v), int(u)]
    print("depth at the projected centre:", float(d), "m; sentinel:", depth.depth_max)
```

`project_point` returns `(u, v, camera_x)`. The plane's value at that pixel is the measured depth; compare it with the
third value only after accounting for occlusion. The M1 acceptance run used this form: 94.0 % of not-occluded ticks
were within 0.5 m of the projected box centre, with median error 0.200 m and p95 0.508 m.

### Back-project the whole plane to points

```python
import math
import numpy as np

def points_from_depth(depth):
    d = depth.to_numpy().astype(np.float64)
    H, W = d.shape
    f = W / (2.0 * math.tan(math.radians(depth.fov) / 2.0))   # square pixels
    fx = fy = f
    cx, cy = W / 2.0, H / 2.0
    v, u = np.mgrid[0:H, 0:W]
    body = np.stack([d, -(u - cx) * d / fx, -(v - cy) * d / fy], axis=-1)
    valid = (d > 0) & (d < depth.depth_max * 0.999)
    m = depth.transform.rotation.matrix()
    t = depth.transform.location
    pts = (body[..., 0, None] * np.array([m[0][0], m[1][0], m[2][0]])
           + body[..., 1, None] * np.array([m[0][1], m[1][1], m[2][1]])
           + body[..., 2, None] * np.array([m[0][2], m[1][2], m[2][2]])
           + np.array([t.x, t.y, t.z]))
    return pts[valid]
```

The matrix columns are the sensor's forward, left and up axes. `valid` drops the sentinel. On a moving camera, align
the depth event with the RGB or semantic event by `frame` first; Omniverse has been measured returning the previous
capture's depth while RGB and semantic were current (the S4 rig), so a frame number alone is not proof that the depth
of a moving rig is current.

### Save an exact plane and a preview

```python
depth.save_to_disk("depth.npy")     # exact float32, metres
depth.save_to_disk("depth.png")     # 16-bit mm, clipped at 65.535 m
depth.save_to_disk("depth.pfm")     # exact, no numpy required
```

## Other ways to reach the same feature

- **Python API:** `sensor.camera.depth`; `DepthImage.to_numpy()`, `to_array()`, `depth_max`, `save_to_disk()`.
  See [Python API: Sensors](/reference/python-api/sensors).
- **Render protocol:** request `depth`; the answer's plane is `depth_f32` and the params carry `depth_max`. The core
  adds `depth` to a semantic capture when it needs the ground fill and drops it again unless the caller asked for it.
  See [Render protocol](/reference/render-protocol).
- **Command line / environment:** no flag selects the depth unit or sentinel. The renderer's camera far plane and the
  backend's own cap decide `depth_max`; `--res` changes RGB, not depth. Use the API attribute `image_size_x/y` on the
  depth camera for its resolution.

## Debugging

| Check | What it tells you |
|---|---|
| `depth.depth_max` | Which sentinel the backend used; compare sky pixels against it, not against 1000 |
| `depth.to_numpy().min()/max()` | Whether the plane is all sentinel (no geometry) or has real values |
| fraction of pixels `>= 0.999 × depth_max` | Sky share; a surprising value suggests the far plane or the camera pose is wrong |
| `depth.width/height` vs the RGB event | A mismatch means the cameras are not in one group, or RGB used `--res` |
| `depth.frame` vs `sem.frame` | Whether the planes are from the same capture; Omniverse depth can lag |
| timing `read_ms_by.depth` (Omniverse) or `depth_ms` (Unreal) | The readback slice, not the render |

The M0 check treats a pixel with `depth >= 0.999 × depth_max` as sky and verifies it is not filled as ground. The M1
check projects a box centre and compares the plane there; a median error of 0.200 m and p95 of 0.508 m is the measured
health, not a guarantee. If depth is late on a moving rig, read one step later or use the semantic plane for the
alignment check.

## Limits and availability

| Capability | Omniverse Kit |
|---|---|
| `sensor.camera.depth` | yes |
| Units and axis | metres, view axis |
| `depth_max` | `min(far, 1000 m)` |
| Capture size | up to 8192 × 8192 accepted, clamped per axis; a side above 4096 is tiled and stitched |
| Exact float output | yes |
| Known timing risk | depth annotator returned the previous capture in the S4 rig; verify on moving cameras |

**Above 4096 a side.** A depth camera may ask for up to 8192 per axis. Omniverse renders such a capture as tiles of at
most 4096 a side and pastes them into one plane; image-plane depth is the same for a pixel in any tile, so there is no
seam correction to make. The grid, the per-tile frustum and the stitch are host-tested (`check_outputs_host.py`) and the 8192 × 8192 capture ran on
Kit (cold start, quiet GPU, `check_outputs_parity.py` 97/97): four tiles of 4096², depth within 0.007 % (p99) of a direct 2048² capture of the
same view, and no seam beyond the frame-to-frame noise of two untiled captures. That run predates the FXAA default and used `--aa off`;
on a GPU shared with other jobs the capture guard may refuse the product.

::: warning PNG depth is not dataset depth
`depth.png` clips at 65.535 m and maps sky to the same value as a far building. A dataset that trains on `.png` depth
has a hard 65.5 m horizon. Use `.npy` or `.pfm`, or write your own 32-bit format.
:::

::: warning Sky is not a distance
A point cloud built from every pixel includes a shell at `depth_max` that looks like geometry. Mask `d >= 0.999 ×
depth_max` before unprojecting, and read `depth_max` from the event rather than assuming 1000 m: Unreal and Omniverse
report the camera's `far` when it is below 1000 m.
:::

::: warning Omniverse depth can be one capture late
The S4 measurement returned the previous capture through `distance_to_image_plane` while RGB and semantic were
current. The effect was measured on a spike rig, not proven for every API capture, but treat a moving Omniverse depth
plane as suspect until `frame` and the image agree. See
[Omniverse status and risks](/explanation/omniverse-status-and-risks).
:::

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| Plane format | `depth_f32` | float32 little-endian, metres |
| `depth_max` (browser) | 1000 m | perception pass default |
| `depth_max` (Unreal) | `min(far, 1000 m)` | `DepthMaxM = 1000` |
| `depth_max` (Omniverse) | `min(camera far, 1000 m)` | `distance_to_image_plane`; `far` 20000 reports 1000 |
| `DepthImage.depth_max` fallback | 1000.0 | only when the event omits the field |
| Sky storage | `depth_max` | no NaN or inf sentinel |
| `.png` | 16-bit mm, clip 65.535 m | lossy; needs numpy |
| `.pfm` | `Pf`, scale `-1.0`, rows bottom-up | exact |
| `.npy` | float32, rows top-down | exact; needs numpy |

## Related

- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth) — the three-camera rig and the save
  calls.
- [Python API: Sensors](/reference/python-api/sensors) — `DepthImage` and its methods.
- [Render protocol](/reference/render-protocol) — `depth_f32` and `depth_max`.
- [Semantic segmentation](/features/semantic-segmentation) — how the depth plane drives the ground fill.
- [Bounding boxes](/features/bounding-boxes) — projecting a 3D box and sampling depth at its centre.
- [Explanation: ground truth](/explanation/ground-truth) — why depth is simulation output, not image analysis.
- [Measurements](/reference/measurements) — the projection and depth errors quoted above.
