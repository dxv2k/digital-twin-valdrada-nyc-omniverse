# Omniverse renderer: API conformance run (2026-12-06)

One Omniverse session (core + one headless Kit container), the five enumerated scripts in `PythonAPI/examples/`
and every script in `PythonAPI/examples/tutorials/` run unmodified, and every API surface of Annex A.2 of
`docs/specs/omniverse-renderer-proposal.md` exercised once. This file records the commands, exit codes, wall times,
produced files, the API matrix, and the classification of every failure.

Classification used below:

- **(a) Omniverse client gap**: an output the client does not serve yet (expected milestone named).
- **(b) bug in the Omniverse client**: wrong behaviour in `tools/usd/omniverse/valdrada_omni/`; file and line given,
  proposed fix given, client not edited in this task.
- **(c) script/core issue independent of the renderer**: the script or the core's own API/bridge behaviour, verified
  against the core's records rather than inferred from a missing image.
- **(d) harness**: the runner itself (timeouts, shortened documented arguments, output directories).

> **Superseded for the instance and label outputs (M2 part 1, commits `4fedf25` and `b97536e`).**
> This run predates M2 part 1 and is kept as the pre-M2 conformance record. At the time the hello served only
> `rgb`, `depth` and `semantic`; it now serves `rgb`, `semantic`, `instance`, `depth` and `labels` from one render
> product, with `amodal: false` by default. `check_m2.py` passed 30/31 (the one failure is the +125 ms (true p95)
> instance-cost target, not a missing output) and the unmodified `bounding_boxes.py`, `segmentation.py` and
> `record_dataset.py` tutorials pass; see `README_M2.md`. **F1 and F4 below no longer describe the current client.**
> Re-run against an M2 part 1 host: `conformance_api.py` (instance and bounding boxes must PASS; amodal reports
> `UNSUPPORTED(expected)` only while the hello says `amodal:false`), `bounding_boxes.py`, `segmentation.py`,
> `record_dataset.py`, `intersection_120_amsterdam.py` and `benchmark.py`. The rgb/depth/semantic measurements and the
> findings F2 (weather, M3), F3 (first-frame, since fixed by `check_step0.py`'s settle render) and the performance
> observations remain the record of this pre-M2 session.

## Session

Machine: RTX 3090 24 GB, 62 GB RAM, 12 CPUs, Linux 6.8.0-149. Image `valdrada-omniverse:4.5.0` (Isaac Sim 4.5 /
Kit 106.5), cache volume `valdrada-omniverse_omni-cache`, scene `out/usd/scene.usda` (the 24-tile Harlem block,
1.5 GB export). `docker ps` was checked first: no Kit container was running. No other renderer was attached.

Core, port 2050 (`--idle-fps 0`; the scripts that need the city's background traffic kept it, and `actors.py`
emptied it only for its own run and restored it):

```bash
cd /media/ubuntu_data/self-project/valdrada
env -u DISPLAY node tools/core/serve.mjs --port 2050 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
```

`[core-api] world ready in 7.9 s`; `renderer #1: omniverse valdrada_omni 0.1.0 (rgb, depth, semantic; tier high)`.

Container, named `conf`, host network, full scene and pools on (no `--no-actors`, no `--no-walkers`; default Fabric
writer, `--subframes 2`, cull frustum on):

```bash
cd /media/ubuntu_data/self-project/valdrada
docker run -d --name conf --network host --runtime nvidia --ipc host --shm-size 8g \
  -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
  -v "$PWD":/workspace/valdrada:ro -v valdrada-omniverse_omni-cache:/opt/ov \
  --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
  /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py \
  --host 127.0.0.1 --port 2050
```

Started `2026-12-05T18:33:39Z`; the ready line appeared about 9 min 10 s later (±10 s, readiness was polled every
10 s):

```text
[m0] renderer   : ready, attaching to 127.0.0.1:2050 (outputs rgb, depth, semantic)
[m0] renderer: attached to the core: valdrada.render/0, API 0.1.0, 37 classes, 23 vehicle kinds, 86 walker variants
[m0] pool       : fabric writer, root /Sim/Vehicles, ...; cull frustum=True distance=0.0 m margin=0.0 m
[m0] walkers    : fabric skeleton writer, root /Sim/Walkers, ...; 86 walker variants registered (49 Rocketbox)
[m0] m1begin states=1 frame=0 adds=417 removes=0 ...
```

Final client counters from the container log: `hello 1  load 13  state 1802  capture 715  result 715  error 0
exiting 0`, `first capture=8587 ms`. No capture error, no renderer disconnect, no client traceback. The only startup
error in the Kit log is unrelated (`isaacsim.asset.browser` cannot import `requests`).

The container and the core were stopped at the end of the run (commands at the bottom).

## API surface matrix

`tools/usd/omniverse/valdrada_omni/conformance_api.py` (new in this run) exercises each Annex A.2 surface once. It
prints one line per surface and exits non-zero only on a real FAIL. The matrix below was printed by the pre-fix
script, which accepted the core's timing-row error without requiring the tick to raise; the current script instead
expects the two instance/box surfaces to PASS and reserves `UNSUPPORTED(expected)` for amodal fields on a default
host. Against this pre-M2 session:

```text
PASS                   Client
PASS                   World settings (apply/get)
PASS                   Map queries
PASS                   wait_until_loaded
PASS                   World.tick
PASS                   get_snapshot
PASS                   spawn_actor / Actor
PASS                   Vehicle.apply_control
PASS                   Vehicle.set_autopilot
PASS                   Walker.apply_control
PASS                   WalkerAIController
PASS                   sensor.camera.rgb
PASS                   sensor.camera.depth
PASS                   sensor.camera.semantic_segmentation (+image_size, sensor_tick)
UNSUPPORTED(expected)  sensor.camera.instance_segmentation
UNSUPPORTED(expected)  sensor.camera.bounding_boxes
PASS                   set_weather
summary: 15 PASS, 0 FAIL, 2 UNSUPPORTED(expected) of 17 surfaces
```

Command (`QA=/tmp/omni_qa`, `REPO=/media/ubuntu_data/self-project/valdrada`):

```bash
mkdir -p /tmp/omni_qa && cd /tmp/omni_qa
~/.local/bin/uv run --no-config --no-project --with numpy --with pillow python -u \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/conformance_api.py --port 2050
```

Exit 0, wall 90 s.

| Annex A.2 surface | Result | Evidence (this run) |
|---|---|---|
| `Client` (connect, server info) | **PASS** | core 0.1.0, client 0.1.0, resolution 1280x720, `renderer: [('omniverse', ['rgb','depth','semantic'])]` |
| `World.tick` | **PASS** | snapshot frame 0 -> tick returned 1; no sensor attached |
| settings (`apply_settings` / `get_settings`) | **PASS** | `synchronous=True dt=0.05` round-tripped |
| `spawn_actor` / `Actor` | **PASS** | `taxi2` id 100, alive, bbox extent `(2.445, 1.115, 0.775)`; `get_transform`, `get_velocity`, `set_transform` all answered (set_transform snapped z 3.40 -> 3.39, the ground under the location) |
| `Vehicle.apply_control` | **PASS** | hero taxi speed 3.38 m/s after 24 ticks; `get_control` reports throttle 0.70 |
| `Vehicle.set_autopilot` | **PASS** | 37.83 m displacement after 200 ticks; end speed 0 (stopped, likely at a signal) |
| `Walker.apply_control` | **PASS** | walker moved 1.68 m in 24 ticks |
| `WalkerAIController` (extra row) | **PASS** | 7-point route, state `walking` after 20 ticks |
| `Map` queries | **PASS** | junction `1022_-2910`, 4 arms; 33 spawn points; waypoint road 15 lane 1; surface asphalt h=3.37; walk route 87.2 m / 9 points; geolocation |
| `set_weather` (API) | **PASS** | `night` -> `WeatherParameters(time_of_day='night', rain=0.0)` -> restored `day`; **the renderer does not apply it visually, see F2** |
| `get_snapshot` | **PASS** | frame 1, timestamp 0.05, one actor (spectator) at that point |
| `wait_until_loaded` | **PASS** | `{'loaded': True, 'seconds': 0.6, 'tiles': 18, 'macro': 0}` |
| `sensor.camera.rgb` | **PASS** | 1280x720, fov 75, frame 270, 3,686,400 bytes |
| `sensor.camera.depth` | **PASS** | 1280x720, `depth_max=20000.0 m`, finite min/median 17.66/47.09 m, sky 0.0 % at this pose |
| `sensor.camera.semantic_segmentation` | **PASS** | 640x360 (requested `image_size`), fov 70, 3 frames in 12 ticks with `sensor_tick=0.2` (4 ticks), ids 0..33, 37 classes |
| `sensor.camera.instance_segmentation` | **UNSUPPORTED (expected, M2)** | no frame; core records `{'sensors': [109], 'error': 'needs_renderer'}` in `world.last_tick["timing"]["sensors"]` |
| `sensor.camera.bounding_boxes` | **UNSUPPORTED (expected, M2)** | no frame; core records `{'sensors': [110], 'error': 'needs_renderer'}` |
| camera attribute `fov` | **PASS** | 75 on rgb/depth and 70 on semantic echoed back and used for the captures |
| camera attribute `image_size_x/y` | **PASS** | semantic 640x360; raw plane is exactly 640*360 bytes. RGB still renders at the server's 1280x720, as documented |
| camera attribute `sensor_tick` | **PASS** | 0.2 s with dt 0.05 delivered 3 frames in 12 ticks, not one per tick |

The two `UNSUPPORTED` lines above are the pre-M2 result. On an M2 part 1 host the current script expects both surfaces
to PASS: a camera with the instance output must deliver the plane and rows, and `bounding_boxes` must deliver the
labels block and rows (including the parked probe actor). Its only remaining `UNSUPPORTED(expected)` is amodal fields
while the hello says `amodal: false`; a returned tick without the plane/rows, a silent no-frame, or another error code
is a FAIL. Both PASSes are unverified until the re-run listed at the top.

Additional visual evidence for the semantic plane (not part of the 17 rows; saved separately): 1280x720, ids 0..33,
shares building 2 = 325,164 px (35.2 %), road 3 = 271,850 (29.5 %), sidewalk 4 = 95,150 (10.3 %), vegetation 17 =
93,751 (10.2 %), road markings 6 = 66,311 (7.2 %), pedestrian 23 = 1,277, car 19 = 572. The palette image shows
coherent classes with no void regions (`/tmp/omni_qa/semantic_palette.png`, `semantic_ids.png`).

## Per-script results

**Every result in this table predates the core fix described in F1/F4 and M2 part 1.** The `EXPECTED-AFTER-FIX` notes
state what a rerun should produce on the M2 part 1 build (instance/boxes now served); they are not measured. Each
script was run from its own directory so the documented default `--out _out/<name>` lands there. Only the documented
arguments were added, plus `--port 2050`; `$QA=/tmp/omni_qa`, `$REPO=/media/ubuntu_data/self-project/valdrada`, and
every command used:

```bash
~/.local/bin/uv run --no-config --no-project --with numpy --with pillow python -u "$REPO/<script>"
```

| # | Script and exact arguments | Exit | Wall | Outputs | Result |
|---|---|---:|---:|---|---|
| 1 | `examples/quickstart.py --port 2050` | 0 | 262 s | 60 PNG, 1280x720, frames 000287..000346, 82 MB | Correct chase-view PNGs; taxi moves 0.1 -> 4.6 m/s. First image `000287.png` lacks the new taxi; `000288.png` has it -> **F3 (b)**. |
| 2 | `examples/walk_and_drive.py --port 2050 --drive 30 --walk 24 --every 10` | 0 | 57 s | 5 PNG (drive 000347/357/367, walk 000377/387/397), 2 take JSON | Correct views and takes (`api_drive_take.json`: 30 frames, 0.967 s; `api_walk_take.json`: 24 frames, 0.767 s). First drive image lacks the ego car -> **F3 (b)**; later images correct. |
| 3 | `examples/intersection_120_amsterdam.py --port 2050 --frames 2 --every 1` | **1** | 91 s | `annotations_coco.json` (0 images/0 boxes), `scenario.json`; no PNG | This run: `_queue.Empty` at line 221 after the 60 s wait for the instance camera -> **F1 (a)** expected M2. **EXPECTED-AFTER-FIX:** the first tick raises `ValdradaError('needs_renderer')` naming the instance camera, with no 60 s wait. Unverified until rerun. |
| 4 | `examples/generate_traffic.py --port 2050 --vehicles 2 --walkers 2 --seconds 2` | 0 | 2 s | none (by design) | 2 vehicles on autopilot, 2 pedestrians walking, 6 actors destroyed. No sensors, no files expected. Correct. |
| 5 | `examples/benchmark.py --port 2050 --ticks 1` | 0 | 48 s | stdout table only | This run (exit 0): ran all six setups; the instance output was silently missing from the mixed groups (2 frames instead of 3; 3 instead of 4) -> **F1 (a)**. **EXPECTED-AFTER-FIX:** exit non-zero on the first mixed-group tick with `ValdradaError('needs_renderer')` naming the instance sensor. 1-tick timings are noisy; see table below. Unverified until rerun. |
| 6 | `examples/tutorials/actors.py --port 2050 --seconds 2` | 0 | 30 s | `top_001220.png`, `paths.png` | Correct top-down render and path overlay; taxi 6.1 m, autopilot 3.7 m, walker 2.8 m, AI walker 2.7 m travelled. |
| 7 | `examples/tutorials/bounding_boxes.py --port 2050` | **1** | 41 s | none | This run: `KeyError: 'bounding_boxes'` at line 101 -> **F1 (a)** expected M2. **EXPECTED-AFTER-FIX:** the first tick raises `ValdradaError('needs_renderer')` naming the boxes camera. Unverified until rerun. |
| 8 | `examples/tutorials/cameras.py --port 2050 --seconds 1 --every 20` | 0 | 96 s | `chase/001620.png`, `dashcam/001620.png` | The only saved frame is the first tick after the spawn; its chase view has no ego car -> **F3 (b)**. Rerun see #9. The taxi drives (0.1 -> 1.5 m/s in 0.75 s). |
| 9 | `examples/tutorials/cameras.py --port 2050 --seconds 1 --every 5` (rerun) | 0 | 46 s | 8 PNG (chase/dashcam 001640/1645/1650/1655) | Frames 001645, 001650, 001655 show the yellow ego taxi from the chase camera; 001640 (first tick) does not. Confirms the one-frame latency, not a persistent missing actor. |
| 10 | `examples/tutorials/depth.py --port 2050` | 0 | 42 s | `rgb.png`, `depth.npy`, `depth.png`, `depth_colormap.png`, `points.ply` (8.5 MB) | Correct: 5th/50th/95th percentile 10.3/39.9/139.0 m; sky 7.3 %; 49.4 % at or beyond the 16-bit PNG's 65.535 m; 213,363 points. Dark shadow bands in the RGB are shading, not holes (depth continuous; see observations). |
| 11 | `examples/tutorials/first_steps.py --port 2050` | 0 | 105 s | `day.png`, `golden.png`, `dusk.png`, `night.png`, `rain.png` | Correct shapes and the five conditions are named, but every image is daylight; `night.png` is not night -> **F2 (a)** expected M3. |
| 12 | `examples/tutorials/record_dataset.py --port 2050 --frames 1 --every 4 --warmup 0.2 --vehicles 2 --walkers 2` | **124** | 120 s | empty `rgb/ semantic/ instance/ depth/` dirs | This run: blocked on `queues[k].get()` line 135 for the never-delivered instance image, which follows the delivery contract; core-caused (**F4 (c)**). Exit 124 is the runner's own timeout **(d)**. **EXPECTED-AFTER-FIX:** the first tick raises `ValdradaError('needs_renderer')` instead of blocking. Unverified until rerun. |
| 13 | `examples/tutorials/segmentation.py --port 2050` | **1** | 172 s | none | This run: `KeyError: 'instance_segmentation'` at line 55 -> **F1 (a)** expected M2. **EXPECTED-AFTER-FIX:** the first tick raises `ValdradaError('needs_renderer')` naming the instance camera. Unverified until rerun. |
| 14 | conformance script (above) | 0 | 90 s | none; prints the matrix | Pre-fix script: 15 PASS, 0 FAIL, 2 UNSUPPORTED(expected). On M2 part 1 the two surfaces become PASS and only amodal remains `UNSUPPORTED` on a default host; unverified until rerun. |
| 15 | semantic probe (extra, inline script) | 0 | 6.4 s | `semantic_palette.png`, `semantic_ids.png` | Correct semantic plane; class shares above. Not one of the required scripts. |

**Superseded expectation:** rows 3, 5, 7, 12 and 13 say a rerun should fail with `needs_renderer` naming the
instance/boxes camera. On M2 part 1 that is wrong: those outputs are served, so the scripts should deliver planes/rows
and run to the end (`check_m2.py` measured 30/31 and the three label tutorials). A rerun that still raises
`needs_renderer` is a FAIL of the M2 contract, not an expected gap.

The documented arguments used to shorten the long-running examples were chosen only to bound wall time; the failures
are reached on the first instance/box frame regardless. `quickstart` used its default 60 frames;
`walk_and_drive` used 30 drive + 24 walk ticks; `intersection` 2 frames; `generate_traffic` 2 s; `benchmark` 1 tick;
`actors` 2 s; `cameras` 1 s.

### Benchmark output (smallest setting, `--ticks 1`)

```text
setup                                            s/tick  x real time
no sensors                                        0.006         8.24
pole rgb                                          0.221         0.23   (1 frames)
pole rgb + semantic + instance                    0.773         0.06   (2 frames)
  ... with amodal boxes (8)                       0.738         0.07   (2 frames)
pole rgb + semantic + instance, dashcam rgb       3.943         0.01   (3 frames)
depth only                                        0.203         0.25   (1 frames)
```

Frame counts: 1 (rgb), 2 (rgb+semantic; instance omitted), 3 (rgb+semantic+dashcam; instance omitted). One measured
tick after five warm-up ticks is not comparable with the 60-tick numbers in `docs/api/python_api.md`; the dashcam
3.943 s includes the second group's first capture and product/fov switch on the measured tick. The printed
`on none: the headless core (sensors need a renderer client)` is the core's stub WebGL context string
(`core/api/session.mjs:94`), not a renderer failure; `server.info["renderer"]` correctly lists Omniverse.

### Images inspected

Every produced PNG was opened and checked visually; the representative frames:

- `quickstart/_out/quickstart/000346.png`: rendered Manhattan street from a chase camera, yellow taxi centered, crosswalks,
  signal, trees, pedestrians, no black frame or missing geometry. `000287.png` (same view, one tick earlier) has the
  road empty; `000288.png` has the taxi (F3).
- `walk_and_drive/_out/walk_and_drive/drive_000367.png`: chase view of the yellow taxi; `walk_000397.png`: third-person
  view of the pedestrian at the junction; both coherent, no corruption.
- `actors/_out/actors/top_001220.png`: top-down four-way junction with crosswalks, lane arrows, vehicles, roofs and trees;
  no black frame. `paths.png`: the same frame with the manual/autopilot/walker/AI-walker tracks drawn in yellow, blue,
  pink and green.
- `cameras/_out/cameras/chase/001620.png`: first-tick chase frame, empty road; `cameras2/.../001645.png`, `001650.png`,
  `001655.png`: the same chase camera with the yellow ego taxi visible.
- `depth/_out/depth/rgb.png`: College Walk view (lawn, path, buildings, pedestrians); dark green shadow bands on the
  ground, no black void. `depth_colormap.png`: smooth near-warm/far-cool metric depth and a dark sky region, no holes.
- `first_steps/_out/first_steps/day.png`: bright day, blue sky, sunlit facades. `night.png`: still bright day, blue sky,
  lamps off; `golden.png`, `dusk.png`, `rain.png` are likewise daylight (F2). Reference
  `docs/assets/tutorials/first_steps_night.jpg` is dark with lit lamps.
- `semantic_palette.png` / `semantic_ids.png`: coherent Cityscapes-like classes (road, sidewalk, building, vegetation,
  vehicles, pedestrians, poles, signals), no void region.
- Reference images `docs/assets/tutorials/cameras_chase_1.jpg` and `depth_rgb.jpg` were opened for comparison; the
  chase framing and the dark curb/shadow at College Walk match in kind, while the night reference does not.

## Failures

### F1. Instance segmentation and bounding boxes were not served (a, pre-M2; superseded by M2 part 1)

**Superseded (2026-12-06, commits `4fedf25`, `b97536e`):** the Omniverse hello now serves `instance` and `labels`, and
`check_m2.py` passed 30/31 with the unmodified `bounding_boxes.py`, `segmentation.py` and `record_dataset.py`
tutorials. The current `conformance_api.py` expects both surfaces to PASS (plane and rows delivered); it keeps
`UNSUPPORTED(expected)` only for amodal fields on a default (`amodal:false`) host. The text below is the pre-M2 record.

At the time of this run the Omniverse hello advertised only `rgb`, `depth`, `semantic`
(`tools/usd/omniverse/valdrada_omni/kit_host.py`, `SERVED = ("rgb", "depth", "semantic")`; now
`("rgb", "semantic", "instance", "depth", "labels")`). The core rejects a capture
whose outputs no renderer serves (`core/api/render.mjs:420`, `needs_renderer`) and maps a renderer's
`unsupported_output` to the same code (`render.mjs:446`).

Manifestations in this run:

- `intersection_120_amsterdam.py`: waits for `inst` and raises `_queue.Empty` at line 221 after 60 s; writes only an
  empty COCO and `scenario.json`.
- `segmentation.py`: instance key absent after 40 ticks, `KeyError` at line 55.
- `bounding_boxes.py`: boxes key absent after 40 ticks, `KeyError` at line 101.
- `record_dataset.py`: blocks forever at `queues[k].get()` line 135; killed by the harness after 120 s.
- `benchmark.py` (pre-fix): in the mixed group the served rgb+semantic planes were returned and the instance plane
  was silently dropped; frame counts 2/3 instead of 3/4. On M2 part 1 a rerun should deliver the instance plane in the
  mixed group (3/4), not abort.
- `conformance_api.py` (pre-fix): recorded the expected `needs_renderer` in
  `world.last_tick["timing"]["sensors"]` and reported `UNSUPPORTED(expected)`. The current script instead expects the
  instance/box surfaces to PASS; see the note above the matrix.

Exact tails (the scripts are unmodified):

```text
intersection_120_amsterdam.py: line 221, in <genexpr>
    rgb, sem, inst, dcam = (q[k].get(timeout=60) for k in ("rgb", "sem", "inst", "dash"))
_queue.Empty

segmentation.py: line 55, in main
    rgb, sem, inst = latest["rgb"], latest["semantic_segmentation"], latest["instance_segmentation"]
KeyError: 'instance_segmentation'

bounding_boxes.py: line 101, in main
    rgb, boxes = latest["rgb"], latest["bounding_boxes"]
KeyError: 'bounding_boxes'

record_dataset.py: line 135 (blocked, no traceback; killed by timeout)
    rgb, sem, inst, depth = (queues[k].get() for k in ("rgb", "semantic_segmentation", "instance_segmentation", "depth"))
```

This was the documented pre-M2 gap (Annex A.3 at the time: "until M2 the capture answers `unsupported_output`"). No
client or core crash; the renderer's own counters show `error 0`.

**Core/API issue (c), fixed after this run.** The core's client-side bridge used to swallow the capture failure and
continue: `renderClientSensors` in `client/src/api/bridge.js` caught the `P.group(...)` rejection and `continue`d.
The sensor never emitted and `world.tick()` returned success; only `world.last_tick["timing"]["sensors"][i]["error"]`
said `needs_renderer`. That was a **hang or silent no-frame** instead of the documented error required by Annex A.4
item 5 ("never a hang or a silent black frame"). It was independent of the Omniverse client: the core knew the capture
failed. **Addressed after this run** by the core fix: the bridge records one error row per affected sensor in the
tick's `timing.sensors` (with its id, type and missing outputs), and `World.tick` (`PythonAPI/valdrada/world.py`)
raises `ValdradaError` for this client's failed sensors, by default `needs_renderer`, after the served sensors have
delivered. A group of only unserved outputs therefore fails on the first tick with the documented error instead of
waiting 60 s / KeyError / hanging. The results in this file predate that fix; the EXPECTED-AFTER-FIX notes are
unverified until a rerun. (Another agent is still editing `bridge.js`/`world.py`; this file and the conformance script
are coded against the documented contract, not the current line numbers.)

### F2. Weather presets are not applied by the renderer (a, expected M3)

`first_steps.py` exits 0 and writes all five condition images, but they are all daylight. Measured means (RGB 0..255):

| image | mean luma |
|---|---:|
| day | 69.8 |
| golden | 70.8 |
| dusk | 72.6 |
| night | 71.1 |
| rain | 70.9 |

Day vs night mean absolute pixel difference is 3.57 (actor/traffic motion), not a lighting change. The reference
`docs/assets/tutorials/first_steps_night.jpg` is dark with lit street lamps, lit windows and a night sky; our
`night.png` shows a blue day sky, unlit lamps and sunlight. The API state is correct (`set_weather` round-trips night
and the core reports night), so the gap is in the renderer: `kit_host.py:87-89` only logs the hello's `env`, and no
state handler applies `render.state`'s `env`; `scene.setup_look()` (`scene.py:406-455`) authors a fixed dome/sun and
never changes it. This is the M3 item in Annex A.2; rain and wet streets are listed in A.3 as later. The scripts are
correct; the outputs are shape/dtype correct but visually wrong for four of five named conditions.

### F3. First capture after an actor is added omits the new actor (b, minor, client)

Evidence in this run:

- `quickstart`: `000287.png` (first tick after spawning the taxi and camera) has empty road ahead; `000288.png`
  (next tick) shows the yellow taxi. The same first-frame miss is in `walk_and_drive` `drive_000347.png` and in
  `cameras` `001620.png`; `cameras` `001645.png` onward has the ego car.
- The actor is in the core's state before the capture (the Kit log shows `m1add frame=1619 actor=166`; the capture is
  frame 1620), so this is not a core state or script bug.
- `cameras --every 20` saves only step 0, so its only output is the wrong first frame; `--every 5` proves later frames
  are correct.

Cause in the client:

- `writers.py:472-473` (`FabricWriter.create_vehicle`): a genuinely new path sets `_pending_attach = True` and
  `_dirty_at = self._renders`.
- `writers.py:509` (`sync`): attaches only when `self._pending_attach and self._renders > self._dirty_at`; a new prim
  therefore needs one rendered frame before Fabric can attach it.
- `kit_host.py:271-275`: `reply = self.capturer(request)` runs **before** `self.writer.rendered()`; the tick's own
  capture is that first render, so it cannot contain the new prim. `walker_writers.py:399-400` and `:566` have the
  same rule for walkers.

Proposed fix (not applied here): in `Host._on_capture` (`kit_host.py:258`) before `self.capturer(request)`, when a
writer has pending new prims that have not been through a render (`writer._pending_attach` and
`writer._renders <= writer._dirty_at`), render one throwaway frame (`simulation_app.update()`, or the existing idle
update path) and call `writer.sync()` / `walkers.writer.sync()`; then capture. This keeps S3's crash avoidance (attach
only after the prims have been through a render) and costs one frame (~0.5 s measured in the S3 notes) only on the
first tick of a spawn batch. Alternative: answer the first capture after an add one frame late, but the protocol's
synchronous tick expects an answer in the same tick, and a one-frame-delayed result is a worse contract. Regression
test: spawn a taxi and a camera on the same tick, capture once, assert the taxi's pixels or instance are present,
then tick again and compare.

Impact: a wrong first saved frame of every actor-spawning script; no script exits because of it.

### F4. `record_dataset.py` timeout (c core; pre-M2, superseded by M2 part 1)

**Superseded (2026-12-06, commits `4fedf25`, `b97536e`):** the instance output is now served and the unmodified
`record_dataset.py` passes in `check_m2.py` (80 s, wrote `annotations_coco.json`). The blocking wait below was the M2
gap plus the core's swallowed error, both fixed. The text below is the pre-M2 record.

Exit 124 came from the runner's `timeout -k 5 120`, not from the script. The script blocked at `queues[k].get()`
(`record_dataset.py:135`) for an instance image that was never delivered (F1). That blocking wait follows the
documented contract — every listening sensor due on the step delivers before `tick()` returns
(`docs/api/python_api.md:25,78`) — so the script is not the defect. The cause was core-side (c): the bridge swallowed
the capture failure, so `world.tick()` returned success with no frame. **Addressed after this run** by the core fix
(per-sensor error rows plus `World.tick` raising `ValdradaError('needs_renderer')`); while the instance output was
still unserved, a rerun was expected to fail on the first tick with that error instead of hanging. With M2 part 1 the
output is served and the script passes. The 124 exit code is the harness's own timeout (d), not the defect. No core
or container crash; the core stayed healthy and later scripts ran.

## Observations, non-failures, and limits

- **Depth tutorial dark bands are shading, not geometry.** In `depth/_out/depth/rgb.png`, 48,343 pixels (5.2 %) are
  very dark (`max(rgb) < 12`) with continuous depth (band around 13.6-14.6 m; dark-pixel depth median 28.5 m, range
  12.5-295 m). `depth_colormap.png` shows no holes. The reference `docs/assets/tutorials/depth_rgb.jpg` has a dark
  curb/shadow at the same place. This is a shadow/tonemapping/AO difference (ACES, ambient occlusion ray length 150 in
  `scene.py:445-452`), not a missing plane; no client or script failure. A numeric histogram comparison against
  Unreal/three.js was not run.
- **Performance is dominated by first-use shader/scene work, not the steady state.** `quickstart` took 262 s for 60
  frames; Kit's per-capture step time was 0.22-13 s, with ~10 s spikes when new actor materials first appear
  (`m1capture ... step=10173 ms` at frame 300, `step=10123 ms` at frame 347) and ~0.9-1.3 s after warm-up in the
  actor-heavy scene. `first_steps` (one static RGB, 500 ticks) averaged 0.21 s/tick. `depth` averaged 1.05 s/tick
  (rgb+depth, 40 ticks). `segmentation` averaged 4.3 s/tick (rgb+semantic, 40 ticks). The bench numbers above are
  one-tick and include cold costs.
- **Mixing capture sizes is expensive.** In `conformance_api.py` the 640x360 semantic group alternated with the
  1280x720 rgb/depth group; the 3 semantic frames took 44.47 s because the single render product was recreated each
  time. Keep one size per session when measuring rates.
- **`depth_max` is 20000 m** (`sensor.camera.depth` result), from the core camera's far plane; the tutorial's 16-bit
  PNG therefore saturates at 65.535 m for 49.4 % of pixels. This is not a client output-format bug (the `.npy` plane
  is exact float32); it is the far plane the core sends.
- **`spawn_actor` `set_transform` snaps to the ground** (z 3.40 -> 3.39 in the conformance test), consistent with
  the API's documented "vehicles and walkers are set on the ground under transform.location". Not a failure.
- **`generate_traffic.py` has no file output**; its success is the printed spawn/destroy counts and exit 0.
- **Benchmark's `gpu` string is a core stub** and says "sensors need a renderer client" even though one is attached;
  `server.info["renderer"]` and `sensors` are the authoritative fields. Cosmetic, core-side (c), not renderer.
- **The 715 captures had zero renderer errors** (`error 0`), so the failures above are all missing-capability or
  first-frame issues, not plumbing failures.

## What could not be verified

- No same-view comparison with Unreal or three.js for the Annex A.4 acceptance checks (histogram distance, depth of a
  known pixel, label key/box overlap, determinism). The M0 part was measured earlier; this run only did visual and
  dtype/shape checks.
- Instance and bounding-box outputs could not be visually checked in this pre-M2 run because they were the M2 gap.
  M2 part 1 later measured the plane, rows, bbox area/pose and the three tutorials (`README_M2.md`); no M2 image set
  is part of this record.
- Weather presets, rain/wet streets, night emission, path tracing, albedo/normal and a second sensor group at full
  rate are out of scope/not served (A.3); only the API state and the daylight rendering were observed.
- Full-length runs of `intersection_120_amsterdam.py` (240 frames) and `record_dataset.py` (24 frames) were not
  attempted; both fail deterministically at their first instance/box frame, so the shorter documented-argument runs
  carry the same evidence.
- Cold-start time is ±10 s because readiness was polled every 10 s; the container's own first-capture line was
  8.6 s.
- No lidar/radar/IMU/GNSS/collision/lane-invasion, Traffic Manager, traffic-light actor, recorder, batch command or
  other A.3 surface was expected or tested.
- `PythonAPI/examples/data_collection/` (7 scripts: `actors_control.py`, `boxes_coco_kitti.py`, `camera_path.py`,
  `first_frame.py`, `record_sequence.py`, `sensor_suite.py`, `weather_time.py`) is a subdirectory not named in the
  assignment's list (which names the five top-level files plus `tutorials/*`) and was not run. `first_frame.py` also
  hard-codes port 2000 and has no argument, so it could not be pointed at this core without editing it.

## Stop

```bash
docker stop conf && docker rm conf
# core: SIGINT/SIGTERM to the `node tools/core/serve.mjs --port 2050 ...` process
```
