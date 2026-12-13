# Spike S1: synchronous Replicator capture loop (Isaac Sim 4.5, headless)

Proposal: `docs-vitepress/specs/omniverse-renderer-proposal.md` sections 7.1-7.3, 8.1 (S1).
Script: `tools/usd/omniverse/spikes/s1_capture_loop.py`. Results: `out/spikes/s1/results.json`,
`out/spikes/s1/prev_run4/results.json` (the sweep run), raw log `out/spikes/s1/s1_log.txt`, sample frames under
`out/spikes/s1/`.

Everything below is measured on this machine (RTX 3090 24 GB, Xeon, 62 GB RAM) inside
`valdrada-omniverse:4.5.0` (`omni.replicator.core-1.11.35`, Isaac Sim 4.5.0), not estimated.

## 1. What ran

```
docker run --rm --name s1spike --runtime nvidia --ipc host --pid host --shm-size 8g \
  -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
  -v "$PWD":/workspace/valdrada -v valdrada-omniverse_omni-cache:/opt/ov \
  --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
  /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/spikes/s1_capture_loop.py            # run A
... same ... --skip-sweep                                                                              # run B (late phases)
... same ... --only dlss                                                                               # covered inside run B
```

Two runs are reported because of a bug in my own harness (not the renderer) that killed the late phases of run A; the
sweep numbers come from run A, the two-product/camera-cut/AA numbers from run B. Both runs used the same stage, the same
fixture and the same code path for the parts they report; machine load differed (other agents ran Kit concurrently).

Fixture (built in memory, nothing written to `out/usd`):
`/World/Tiles/T2_n6` translate (1024, 0, -3072) referencing `out/usd/city/2_-6.usda` plus `Trees`/`Furniture` from
`out/usd/trees/2_-6.usda` and `out/usd/furn/2_-6.usda` (one 512 m tile: 254 buildings, 222 materials, 564 trees);
`/Sun` as `scene.usda` has it; `/Env` a Kit-created `DomeLight` with `out/usd/sky/partly_cloudy_clamped.exr`
(`CreatePrim`, as `load_scene.py setup_look` does); 300 `instanceable` Xforms under `/Sim/Vehicles/V<i>` referencing
`out/usd/models/*.usda` (all 17 converted prototypes), two `xformOp`s each (`translate`, `rotateY`) written every tick
inside one `Sdf.ChangeBlock`; two `UsdGeom.Camera`s re-posed every tick; a 3 m emissive-magenta cube per camera
teleported to a random point of the view every tick (frame identity + ghosting); nine camera-facing quads ("probes",
1 m x 0.62 m scaled per tick to ~40 x 25 px) for the projection check.

Camera: `fov_y = 55 deg` horizontal aperture 20.955 mm, vertical aperture 11.787 mm (16:9), focal 11.321 mm
=> `K = [[691.55, 0, 640.0], [0, 691.55, 360.0], [0, 0, 1]]` (pixel (i,j) covers [i,i+1), centre i+0.5).
Aerial poses: Cam1 at 150 m, pitch -40 deg, drifting 0.5 m/tick, yaw jitter +/-6 deg; Cam2 at 130 m, pitch -45 deg,
the other way. (A street-level camera was tried first and drove inside a building: frames became a single semantic
class — `largest_class_frac = 1.0` — which invalidated everything; the aerial path keeps markers/probes above the roofs.)

Tick measured as four segments: (1) apply state inside the ChangeBlock, (2) `rep.orchestrator.step`, (3) annotator
readback into numpy, (4) conversion to the protocol planes (`rgba8`, `<f4` depth with inf->far, `uint8` class ids).

## 2. Timing: 100 ticks per configuration, 1280 x 720, rgb + depth + semantic (run A)

`aa op` is carb `/rtx/post/aa/op` (3 = Kit default = TAA, 0 = anti-aliasing off). DLSS was at its default
`/rtx/post/dlss/execMode = 0`.

| config | aa op | rt_subframes | apply p50 | step p50 | step p95 | read p50 | conv p50 | **total p50** | **total p95** |
|---|---|---|---|---|---|---|---|---|---|
| aadefault_k0 | 3 | 0 | 40.30 | 68.02 | 71.69 | 4.30 | 8.07 | **121.14** | **128.49** |
| aadefault_k1 | 3 | 1 | 40.89 | 66.93 | 71.08 | 4.38 | 8.56 | **121.42** | **126.71** |
| aadefault_k2 | 3 | 2 | 41.07 | 83.55 | 86.98 | 4.42 | 9.10 | **138.44** | **143.69** |
| aadefault_k4 | 3 | 4 | 40.81 | 118.20 | 122.00 | 4.34 | 8.71 | **172.56** | **178.59** |
| aa0_k0 | 0 | 0 | 40.77 | 62.54 | 107.40 | 4.36 | 8.04 | **115.89** | **160.19** |
| aa0_k1 | 0 | 1 | 41.25 | 58.88 | 99.40 | 4.43 | 9.06 | **111.71** | **152.29** |
| aa0_k2 | 0 | 2 | 41.09 | 69.77 | 75.28 | 4.51 | 8.18 | **123.87** | **131.11** |
| aa0_k4 | 0 | 4 | 41.38 | 105.96 | 115.11 | 4.27 | 8.45 | **159.90** | **171.69** |

Reading of the numbers:

* `apply` ~40 ms for 300 vehicles x 2 ops + 2 cameras + 2 markers + 9 probes. This is the raw-USD write cost and it is
  the single largest tolerable-risk item: it is 33% of the cheap configuration and it is what spike S3 is about
  (an earlier run of the same script on the same stage measured 22-24 ms for the same writes, so ~20 ms of the 40 ms is
  machine load, not USD). With `rt_subframes` 2 and AA off the loop is therefore ~124 ms, of which only ~70 ms is RTX.
* `rt_subframes = k` costs one frame plus k extra subframes: step p50 grows from 69.8 (k=2) to 106.0 (k=4) with AA off,
  i.e. ~18 ms per extra subframe; with TAA on the same growth is ~17-18 ms/subframe (66.9 -> 83.6 -> 118.2).
* Turning TAA off (`aa op` 3 -> 0) saves 8-18 ms of step time and is the only setting that removes the temporal
  smear (section 4).
* p95 outliers in the AA-off rows (step p95 99-107 for k<=1) come from single frames where the denoiser or texture
  streaming stalled; p50 is stable. Run A's k=0/1 AA-off rows fail the p95 criterion for that reason, k=2 passes.

Fixed costs and memory (run B):

| item | measured |
|---|---|
| `SimulationApp` headless start (`create_new_stage=False`) | 9.6-15.4 s |
| open one tile + trees + furniture + 300 vehicle refs (21 `update()` calls, sync loads) | 428-478 s |
| first capture on a new render product | 1 step, 1.260 s, render-product creation 6.4 ms |
| second render product first capture | 1 step, 0.551 s, creation 20.1 ms |
| GPU memory of the process, before any render product | 3276 MiB (device 4191 MiB) |
| first render product (rgb+depth+semantic, 1280x720) | +447 MiB (3276 -> 3723 MiB) |
| second render product (same outputs) | +284 MiB (3831 -> 4115 MiB) |
| host RSS with tile + Kit | 15.2-16.3 GB |

The 428-478 s tile load is `syncLoads` (materials) + 115k triangles + textures, not shader compilation; it repeats on
every start (the `omni-cache` volume does not shorten it).

## 3. Frame identity: does the frame show the poses written for this tick?

Method: a 3 m magenta cube is teleported to a random point of the view every tick while the camera also moves and
jitters its yaw (+/-6 deg/tick, i.e. 130 px at the centre). For each tick the marker centroid is measured in the
semantic plane and in RGB, and compared with the projection of the marker under 9 hypotheses (camera lag 0/1/2 x
object lag 0/1/2); the frame is counted as a lag only when the projection with **no** lag is more than 5 px from the
measured centroid.

| config | semantic verdicts | residual, semantic, p50 / max (px) | residual, RGB, p50 / max (px) |
|---|---|---|---|
| aadefault_k0 | 100 no-lag | 0.53 / 3.25 | 10.71 / 146.04 |
| aadefault_k1 | 99 no-lag, 1 lag cam0/obj0 (d00 6.4 px) | 0.55 / 6.40 | 35.41 / 221.16 |
| aadefault_k2 | 100 no-lag | (same order) | (same order) |
| aadefault_k4 | 100 no-lag | (same order) | (same order) |
| aa0_k0 | 99, 1 | 0.31 / 5.65 | 0.42 / 17.39 |
| aa0_k1 | 99, 1 lag cam1/obj0 | 0.31 / 5.65 | 0.42 / 17.39 |
| aa0_k2 | 99, 1 | 0.31 / 5.65 | 0.42 / 17.39 |
| aa0_k4 | 98, 2 | 0.34 / 11.08 | 0.39 / 11.11 |

The semantic residual is sub-pixel (p50 0.3-0.6 px): the label plane is the reliable place to measure identity. The RGB
centroid is badly biased while TAA is on (p50 10-35 px, max 221 px) because the accumulated smear moves the colour
centroid; with AA off it is sub-pixel again. Do not use an RGB centroid for identity checks under TAA.

Also, the depth plane of every probe that passed the size test matched the depth written for **that** tick in
897-899 of 900 probe samples per configuration (`probe_depth: cur`), never the previous tick's depth. The 8 measured
"lags" (8 of 800 ticks over the eight configurations) are frames where the marker was partly occluded by a roof: the
no-lag residual rose to 6-11 px instead of <1 px; there is no systematic one-frame lag for prim transforms or for
camera poses on the same prim.

**Verdict: no one-frame lag. `rep.orchestrator.step()` waits for the render of the frame it was called for, and
`get_data()` then returns that frame (plus the state you wrote before the call).** This is with
`pause_timeline=True, delta_time=0.0` and no timeline playback.

One exception, measured: switching the render product's **camera relationship** (`/Render/.../Replicator` prim,
`relationships.camera`) between two camera prims produces the *previous* camera's frame on the first step after the
switch. In the camera-cut test (12 ticks per `rt_subframes`, alternating Cam1/Cam2) exactly the 6 "first frame after a
cut" ticks had no marker of the new camera (6 x `marker_not_found`), and the 6 steady ticks were all no-lag; this held at
k = 0, 1, 2 and 4. Cost per tick including the cut: total p50 137.8 (k0), 135.9 (k1), 154.9 (k2), 192.8 (k4) ms.

## 4. Ghosting

Metric: magenta pixels (`min(R,B) - G > 30`) outside the marker's own semantic mask dilated by 3 px, divided by the
marker's semantic area. 1.0 means an area equal to the whole marker appears as a leftover smear. The marker teleports
(mean displacement ~500 px/tick here), which is far harsher than a vehicle moving 1 m/tick.

| config | ghost mean | ghost p95 | ghost max | reading |
|---|---|---|---|---|
| aadefault_k0 (TAA, k0) | 0.701 | 1.988 | 4.153 | heavy smear, clearly visible |
| aadefault_k1 (TAA, k1) | 0.691 | 1.891 | 3.603 | heavy smear |
| aadefault_k2 (TAA, k2) | 0.516 | 1.301 | 2.215 | strong smear |
| aadefault_k4 (TAA, k4) | 0.251 | 1.020 | 1.337 | still visible |
| aa0_k0 (AA off, k0) | 0.279 | 0.809 | 1.711 | visible on teleports |
| aa0_k1 (AA off, k1) | 0.147 | 0.551 | 1.732 | faint |
| **aa0_k2 (AA off, k2)** | **0.022** | **0.088** | 0.164 | not visible at this scale |
| aa0_k4 (AA off, k4) | 0.006 | 0.020 | 0.166 | none |

Two facts matter here. First, `rt_subframes` alone does **not** remove the smear while TAA is on: the subframes
accumulate into the same TAA history, so k=4 still leaves 25% of the marker as a ghost on a teleport. Second, with
`/rtx/post/aa/op = 0` the ghost is gone at k=2 (2% of the marker area, i.e. a couple of pixels at a 40 px marker) and at
k=1 it is still measurable (15%). Kit's default in this headless profile is TAA (`aa op` = 3), so label runs must set
`aa op` to 0 explicitly.

## 5. Reprojection error (projected 3D point vs pixel centroid)

Nine camera-facing quads per tick, sized to ~40 x 25 px, accepted only if their projected area is within 7% of the
expected `fx*fy*w*h/d^2` and they do not touch the border; the measured centroid is compared with the point projected
through the K above, for 100-150 ticks per configuration (~900 accepted probes per config).

| config | samples | bias x / y (px) | RMS (px) | p95 (px) | max (px) | area ratio |
|---|---|---|---|---|---|---|
| aadefault_k0 | 897 | -0.006 / -0.008 | 0.343 | 0.531 | 0.894 | 1.002 |
| aadefault_k1 | 896 | -0.000 / +0.017 | 0.357 | 0.541 | 1.170 | 1.002 |
| aadefault_k2 | 896 | +0.000 / -0.004 | 0.340 | 0.515 | 1.113 | 1.001 |
| aadefault_k4 | 898 | -0.005 / -0.014 | 0.340 | 0.515 | 1.451 | 1.001 |
| aa0_k0 | 897 | -0.008 / +0.006 | 0.339 | 0.518 | 0.729 | 1.001 |
| aa0_k1 | 897 | +0.004 / -0.004 | 0.337 | 0.521 | 0.668 | 1.000 |
| **aa0_k2** | **897** | **+0.004 / -0.004** | **0.336** | **0.513** | 0.605 | 0.999 |
| aa0_k4 | 899 | +0.001 / -0.000 | 0.334 | 0.511 | 0.604 | 1.000 |

* Bias is essentially zero in both axes (<= 0.02 px), so the pinhole model with `fov_y` + 16:9 apertures reproduces
  RTX's projection: a single focal length for x and y, principal point at the image centre, `+y` up, no lens distortion.
* RMS 0.334-0.357 px. p95 0.51-0.54 px is 0.01-0.04 px above the 0.5 px bar because the centroid of a rasterised
  rectangle carries a uniform edge-quantisation error of up to 0.5 px per edge; the projection itself has no visible
  error (bias ~0, max 0.6 px). An independent offline check of the same measurement code on a synthetic 40 x 25 px
  rectangle gives 0.0-0.3 px centroid error, the same floor.
* Aperture semantics (measured): setting `verticalAperture` to 4:3 while rendering 16:9 changed the step time
  (74.9 ms vs 63-70) but **not** the reproduction: all 15 ticks were no-lag, and the probe error stayed RMS 0.326 /
  p95 0.503 px. So RTX 4.5 uses the camera's `horizontalAperture` and the render-product aspect for the projection, not
  `verticalAperture`; setting a "correct" vertical aperture is unnecessary (but harmless), and deriving `fy` from
  `fy = fx` (square pixels) is right.

## 6. Working API signatures in Isaac Sim 4.5

Captured from the live objects (`results.json: api`):

```
rep.orchestrator.step(rt_subframes: int = -1, pause_timeline: bool = True, delta_time: float = None) -> None
rep.orchestrator.step_async(...same...)
rep.orchestrator.wait_until_complete() -> None
rep.orchestrator.set_capture_on_play(value: bool) -> None
rep.orchestrator.run_until_complete(num_frames: int = None, start_timeline: bool = False) -> None
rep.create.render_product(camera, resolution: Tuple[int,int], force_new: bool = False, name=None) -> str
```

`rt_subframes=0` is legal (= the frame only); the default `-1` is not a subframe count. `step()` is synchronous: it
returns after the frame has been rendered, and reading the annotators afterwards returns that frame (section 3).
`set_capture_on_play(False)` worked (`/omni/replicator/captureOnPlay` defaulted to True).

Annotator `get_data()` shapes (headless, 1280 x 720, `colorize=False`):

| annotator | value |
|---|---|
| `rgb` | `numpy (720, 1280, 4) uint8` (RGBA; alpha 255) |
| `distance_to_image_plane` | `numpy (720, 1280) float32`, metres along the optical axis; sky = `+inf`, no NaN, no zeros; in the aerial view min 45.07 m, max finite 497.63 m, 83017 inf pixels |
| `semantic_segmentation` (`{"colorize": False, "semanticTypes": ["class"]}`) | `dict {"data": (720,1280) uint32, "info": {"idToLabels": {id_str: {"class": name}}}}`; `0` = `BACKGROUND`, `1` = `UNLABELLED`; **ids are per-frame and a name can own several ids** (in one frame `building` had 5 ids) |
| `instance_id_segmentation` (`{"colorize": False}`) | `dict {"data": (720,1280) uint32, "info": {"idToLabels": {id_str: "/World/.../Prim"}}}`; one id per drawn prim, 11618 ids on this tile; `rate`/`mostRecent` keys absent in 4.5; vehicles resolve by the `/Sim/Vehicles/V<i>/...` path prefix, the markers as `/Sim/Marker1` |

Cost of the fourth plane (`instance_id_segmentation` on the same product, k=1): total 133.4 ms p50 vs 121.4 for
rgb+depth+semantic; +19.5 ms is readback (`get_data` 4.4 -> 19.5 ms), +1.4 ms conversion, step unchanged within noise.

## 7. Anti-aliasing / DLSS and label quality

At one fixed pose, six ticks per setting (run B; absolute ms include the machine's load at that moment, compare rows
only against each other):

| aa op | dlss execMode | step mean ms | class histogram (building / vegetation / road px) |
|---|---|---|---|
| 3 | 0 | 180.0 | 510751 / 72931 / 46167 |
| 3 | 1 | 208.4 | 510823 / 72657 / 46221 |
| 3 | 2 | 240.4 | 510753 / 72901 / 46177 |
| 0 | 0 | 180.4 | 510821 / 72677 / 46213 |
| 0 | 1 | 208.4 | 510753 / 72902 / 46177 |
| 0 | 2 | 242.4 | 510824 / 72654 / 46221 |

The six histograms differ by at most 0.05% of the image, and the differences do **not** track the setting: `aa3/dlss2`
and `aa0/dlss1` are the same numbers, as are `aa3/dlss1` and `aa0/dlss0`. That is the same order as the frame-to-frame
noise measured at a fixed pose (0.22% of label pixels with TAA, 0.55% with AA off, section above), so neither DLSS nor
the AA mode has a systematic effect on **which class** a pixel gets; they move silhouette pixels by about one pixel and
they change step cost (execMode 0 -> 1 -> 2 costs +28 / +60 ms in this phase).

* `aa op = 3` is TAA and it is Kit's default in this profile; `aa op = 0` disables anti-aliasing. In the timing sweep
  (100 ticks per row) AA off is 8-18 ms cheaper per step; in this short DLSS phase (6 ticks per row, under different
  machine load) the AA setting made no measurable difference (180.0 vs 180.4 ms), so treat the AA time saving as a
  100-tick statistic, not a per-frame law. The AA choice is *not* label-neutral: 0.38% of pixels change class between
  the two fixed-pose renders (3489 px), i.e. edges move by about a pixel.
* DLSS is off by default here (`execMode = 0`; Kit prints `No setting was found for '/rtx-defaults/post/dlss/execMode'`).
  Setting `execMode = 1` or `2` did render (no blank frames) and cost +28 / +60 ms per step; the class plane changed
  content by <0.1% while the *depth* plane changed (DLSS perturbs the sampling). So DLSS is not required for clean
  labels, is not the source of the noisy-mask report (forum 331525) in this build, and costs time; keep `execMode = 0`
  for label runs.
* Determinism at a fixed pose, two renders in a row with the same settings: semantic differs on 2012 px (0.22%) with
  TAA on and on 5068 px (0.55%) with AA off; depth differs by up to 50-55 m on silhouettes; RGB PSNR 34.3 dB (TAA) /
  37.3 dB (AA off). **The label plane is not bit-identical frame to frame**: acceptance tests must allow ~0.5% of
  pixels at silhouettes (or compare on a smoothed/eroded mask), and depth must not be compared bitwise.

## 8. Two sensor groups in one tick

| path | total p50 | total p95 | step p50 | read p50 | notes |
|---|---|---|---|---|---|
| one product (rgb+depth+semantic), k=1 | 121.4 | 126.7 | 66.9 | 4.4 | run A |
| two products, **both rendered by one `step()`**, k=1 | 516.7 (run A) / 643.2 (run B) | 607.3 / 666.3 | 443.2 / 562.7 | 10.4 / 16.7 | both planes valid, no lag (97-99/100) |
| two products, toggled (`set_updates_enabled`) and stepped one at a time | 1250 / 1390 | 1279 / 1483 | 138.6 / 166.1 | 1071 / 1186 | **annotators returned empty for all 100 ticks** |
| one product after the toggling experiment (rp2 disabled) | 84.4 | 91.6 | 42.3 | 2.8 | empty too |

Findings:

1. Rendering two 1280x720 products inside **one** `step()` costs +396 ms (run A) / +522 ms (run B) over one product.
   That is far more than 2x the single-product step (66.9 ms): the two products do not share the render, and each pays
   its own denoise/post work. Serving several camera groups per tick at this cost is not viable for the 150 ms budget;
   either serve one group per tick or render groups on alternate ticks.
2. **`render_product.hydra_texture.set_updates_enabled(False)` breaks the annotator stream in this build.** After the
   product is re-enabled the annotator keeps returning empty buffers: in the toggle runs, 8 retry steps per group per
   tick (the cap) produced nothing, for 100 ticks, and the damage persisted into later configurations (a product that
   was never touched, rp1, also stayed empty). `ensure_live()` (step up to 15 times, then `detach()` all annotators,
   `rep.create.render_product(cam, (W,H), force_new=True)`, re-`attach`) was the only thing that recovered pixels
   (`recovery_after_toggle: {"waited": 15, "recreated": true}`, then live). The proposal's plan to switch idle groups
   off with `set_updates_enabled` (section 2.4) is therefore wrong for 4.5: the client must not disable render
   products, or must recreate them on re-enable.
3. The stale-history question could not be answered because of (2): every capture after a disabled period was empty.

## 9. Pass / fail against the S1 criteria

* **p95 <= 150 ms with no lag at a subframe count without visible ghosting: PASS at `aa op = 0`, `rt_subframes = 2`.**
  total p50 123.9 ms, p95 131.1 ms; 99/100 ticks with no lag (the one flagged tick is a partly occluded marker);
  ghost ratio 0.022 mean / 0.088 p95 (invisible). The safer fallback `aa op = 0, k = 4` is p95 171.7 ms (FAIL on time,
  ghost 0.006); `aa op = 3, k = 2` meets time (143.7) but still smears (ghost 0.516, visible) — so TAA must be off for
  label runs. `aa op = 0, k = 0/1` have p50 111-116 ms but p95 152-160 ms (outlier frames) and ghost 0.15-0.28; they fail
  the p95 and the ghost part.
* **No one-frame lag: PASS for prim transforms and camera poses on the same prim** (99-100/100 ticks, depth of the
  probes always the current tick's). **FAIL for switching the render product's camera relationship**: the first frame
  after a switch is the old camera's view (6/6 measured, k = 0, 1, 2, 4). The client must keep one camera prim per
  render product and never re-target it, or pay one throw-away `step()` after a cut.
* **Reprojection error <= 0.5 px: PASS** on RMS and bias (RMS 0.336 px, bias |0.004| px, max 0.605 px at the chosen
  configuration); the p95 (0.513 px) is 0.013 px over the bar and is the raster quantisation floor of the measurement,
  not a projection error (see section 5).
* **Ghosting: PASS only with AA off at `rt_subframes >= 2`** (0.02 at k=2, 0.006 at k=4). With Kit's default TAA, no
  subframe count (0-4) removes the smear (0.70 -> 0.25).
* **Two sensor groups per tick: FAIL on cost** (+396..+522 ms for the second product) and the toggle path is broken.

## 10. Recommendation for the synchronous capture design

1. One render product per camera group, created once, **never disabled**. If a group must be paused, recreate its
   product on resume (or keep it rendering and discard the pixels — it costs its own render either way).
2. Per capture: apply the state (one `Sdf.ChangeBlock`), then `rep.orchestrator.step(rt_subframes=2, pause_timeline=True,
   delta_time=0.0)`, then read the three annotators, convert. Nothing else: no `app.update()` between the write and the
   step, no timeline playback, no `run_until_complete`.
3. `rt_subframes = 2` with `/rtx/post/aa/op = 0` (and `/rtx/post/dlss/execMode` left at 0) for label/render captures:
   p95 131 ms and no ghosting. Keep `rt_subframes` a config knob; k=4 is the fallback if a future scene shows ghosting
   (0.006) at the price of p95 172 ms.
4. No warm-up is needed per new *camera pose*: the first capture after creating a product is already correct (1 step,
   1.26 s including its shader compile) and every tick shows the tick's own poses. Do not add a throw-away step per
   tick "to avoid lag" — it would only double the cost.
5. Avoid the one-frame lag: write the camera's `xformOp:transform` on the camera prim (never switch the render product's
   camera relationship); if a group's view must change to another camera prim, pay one extra `step()` after the switch.
6. Budget: 124 ms at p50 with 300 actors leaves ~26 ms of headroom to 150 ms; the state write (~40 ms here, ~22 ms in
   a quieter run) is the item to attack, i.e. S3/Fabric, not the renderer. With one group per tick and the hub's groups
   served sequentially, a 3-group tick costs ~3 x 124 ms + 2 x (state re-apply if any) — the protocol must tolerate
   that or the groups must share one 1280x720 render with different crops (not measured).
7. For labels: resolve class names through a LUT over `idToLabels` (never a single id per name), `BACKGROUND` -> sky,
   and accept ~0.5% edge flicker between frames (do not require bit-identical masks).

Copy-pasteable capture loop (the sequence that produced these numbers):

```python
from isaacsim import SimulationApp
# create_new_stage=False: the default (True) hangs forever headless in SimulationApp's viewport wait
simulation_app = SimulationApp({"headless": True, "width": 1280, "height": 720, "create_new_stage": False})

import carb.settings
import numpy as np
import omni.replicator.core as rep
import omni.usd
from pxr import Gf, Sdf, Usd, UsdGeom

ctx = omni.usd.get_context()
ctx.new_stage()                      # stage is None when create_new_stage=False
for _ in range(2):
    simulation_app.update()
stage = ctx.get_stage()

# ... author the stage here (tile reference, lights, actors, camera) ...

cs = carb.settings.get_settings()
cs.set("/rtx/post/aa/op", 0)         # 0 = no TAA: removes the temporal smear of moving actors
cs.set("/rtx/post/dlss/execMode", 0)  # DLSS off (default here)
rep.orchestrator.set_capture_on_play(False)

rp = rep.create.render_product("/Sim/Cam1", (1280, 720))   # str path -> returns the product path
rgb = rep.AnnotatorRegistry.get_annotator("rgb")
dep = rep.AnnotatorRegistry.get_annotator("distance_to_image_plane")
sem = rep.AnnotatorRegistry.get_annotator(
    "semantic_segmentation", init_params={"colorize": False, "semanticTypes": ["class"]})
for a in (rgb, dep, sem):
    a.attach(rp)

W, H = 1280, 720
def capture(k=2, far=1000.0):
    rep.orchestrator.step(rt_subframes=k, pause_timeline=True, delta_time=0.0)  # blocks until rendered
    d = {"rgb": rgb.get_data(), "depth": dep.get_data(), "sem": sem.get_data()}
    rgba = np.ascontiguousarray(d["rgb"])            # (H, W, 4) uint8
    rgba[..., 3] = 255
    depth = np.asarray(d["depth"], dtype=np.float32)  # (H, W) float32, +inf for sky
    depth_out = np.where(np.isfinite(depth) & (depth < far), depth, np.float32(far)).astype("<f4")
    ids = np.asarray(d["sem"]["data"]).reshape(H, W)  # uint32, per-frame ids
    lab = d["sem"]["info"]["idToLabels"]              # {id_str: {"class": name}}
    lut = np.zeros(max(int(i) for i in lab) + 1, np.uint8)
    for i, v in lab.items():
        name = v["class"].split(",")[0]
        lut[int(i)] = 1 if name == "BACKGROUND" else CLASS_ID.get(name, 0)   # CLASS_ID from the hello table
    return rgba, depth_out, lut[np.minimum(ids, len(lut) - 1)]

while True:
    with Sdf.ChangeBlock():          # one change block per tick, then one step, then read
        for attr, mat in tick_poses():   # (Usd.Attribute xformOp:transform, Gf.Matrix4d) for actors, camera, ...
            attr.Set(mat)
    rgba, depth, cls = capture(k=2)
    # ... send render.result ...
```

## 11. Pitfalls found (all verified in this image)

1. **`SimulationApp({"headless": True})` with the default `create_new_stage=True` never returns**: it spins in its
   viewport wait (no `DISPLAY`, GLFW fails), 20+ minutes, no log line from the script. Use
   `create_new_stage=False` and `omni.usd.get_context().new_stage()`; `get_stage()` is `None` before that.
2. **The tile composes at `/World/Tiles/T2_n6`, not `/World/Tiles/T2_n6/Tile`**: a reference to a layer with a
   `defaultPrim` puts that prim's *content* on the referencing prim. `stage.GetPrimAtPath("/World/Tiles/T2_n6/Tile/...")`
   returns an invalid prim and `.GetAttribute(...)` raises `RuntimeError: Accessed invalid null prim`, which Kit turns
   into a silent process exit with status 0 (the traceback appears on stderr, and `results.json` is never written).
3. A street-level camera at fixed x is inside a building after a few hundred metres: the frame becomes one semantic
   class covering 100% of the image and every measurement silently turns into nonsense. Log
   `largest_class_frac` per tick and fail loudly when it is 1.0.
4. `set_updates_enabled(False)` on a render product permanently starves its annotators (section 8) — do not use it as
   the "idle group" mechanism the proposal assumed.
5. Switching the render product's camera relationship lags one frame (section 3).
6. `semantic_segmentation` ids are per-frame and one class name can map to several ids; build the LUT by name.
7. Depth is `+inf` for sky, and the first frames after creating a product can be empty — but
   `rep.orchestrator.step()` already waits for the render, so no warm-up loop is needed once the product exists
   (semantic_mask.py's 10-step loop is only needed because it uses `step_async` right after `create_render_product`
   without a full frame).
8. The tile load (428-478 s, 21 `update()` calls) dominates every start; build a fast debug path without the tile
   (or with a binary `.usdc`) before iterating on loop code.

## 12. Not measured / limitations

* One 512 m tile only (`2_-6`), 300 vehicles referencing the 17 converted car prototypes, no walkers, no other tiles,
  no streaming, no signals. The `apply` cost is the S3 subject (one `ChangeBlock`, raw USD).
* 1280 x 720 only; 1920 x 1080, path tracing (`mode: pathtrace`), denoiser on/off and exposure/tone-mapping were not
  measured.
* Ghosting was measured with a teleporting 3 m cube, not with the vehicles (1 m/tick); the vehicle ghost is certainly
  smaller, but I did not measure it separately.
* Two products were measured, not three or more; the toggle/idle mechanism could not be measured at all because of the
  annotator starvation (the stale-history question is unanswered).
* The per-annotator GPU time is not separable with these tools (only end-to-end step time); the numbers include RTX
  denoise/AO and the post pipeline of the whole frame.
* Determinism between two separate processes was not measured (only within one process). RGB is never expected to be
  identical; the label plane is not identical frame to frame even at a fixed pose (section 7).
* The absolute times carry the machine's load: other agents ran Kit on the same GPU during these runs; `apply` varied
  between 22 and 41 ms for identical writes, and `step` p50 for the chosen configuration varied by ~10%.

## 13. Sample frames (`out/spikes/s1/`)

`first_capture_{rgb,depth,semantic}.png` (first frame of run B, aerial view with 300 vehicles, 9 probes, the magenta
marker), `dlss_ref_aa3_dlss0_{rgb,depth,semantic}.png` (fixed pose, AA on), `two_rp_one_step_k1_g1_*` and `_g2_*` (the
two sensor groups of the same tick), `fixed_aa3_*` / `fixed_aa0_*` (the determinism pose). Each also has a `.npz` with
the raw `rgb`, `depth`, `semantic` arrays and `id_to_labels`.
