# Omniverse renderer: API conformance re-run (2026-12-08)

One live Omniverse session (headless core on port 2300 + one Kit container `conf2`, started once and reused for
everything below), the committed client code at `209dc8d` (M0, M1, S4, M2 part 1, M3), the extended
`conformance_api.py` (37 surfaces), every script under `PythonAPI/examples/**` unmodified, `PythonAPI/tests`, and the
renderer-agnostic UE gates `ue_client/ValdradaUE/Tools/e2e_*.py`. This file **replaces** the 2026-12-06 pre-M2 run
(its matrix, its F1/F4 failures and its "expected after fix" notes are gone; F2 weather is now served by M3 and F3
first-frame was fixed in `a5d8d59`). Evidence is under `out/spikes/conformance2/` (gitignored).

Classification of every failure:

- **(a)** Omniverse client gap: an output or behaviour the client does not serve, by decision or by milestone.
- **(b)** Omniverse client bug: wrong behaviour in `tools/usd/omniverse/valdrada_omni/`; file, line and proposed fix
  given. **No client code was changed in this task.**
- **(c)** core / API / script issue independent of the renderer, verified against the core's own answers.
- **(d)** harness: the runner, an argument, an environment, or this run's own mistakes.

## Result in one screen

| Area | Result |
|---|---|
| API matrix (`conformance_api.py`, 37 surfaces) | **31 PASS, 3 FAIL, 3 UNSUPPORTED (expected)**; the 3 FAILs are one client bug (labels after a camera pose change, F1) plus a preset calibration miss at a view the M3 check never fitted (F3) |
| Examples (20 `PythonAPI/examples/**` script runs) | 20 of 20 exit 0 after harness fixes; **1 silently wrong** (`intersection_120_amsterdam.py`: 11 of 15 frames have no boxes, F1); 2 first-run failures were not the renderer (F6, uv cwd); 1 script mounts its camera inside the car (F7) |
| `PythonAPI/tests` | `test_util_kitti` 5/5, `test_live_autopilot` 1/1 live; `test_nonfinite` (untracked WIP, someone else's) 8/9 with its own spelling of the env var (F10) |
| `check_unsupported_outputs.py` (host only, own core) | 39/39: the `needs_renderer` raise semantics |
| UE gates | `e2e_check.py` exit 0; `e2e_api.py` all 22 distinct checks pass across three runs (the combined run timed out in `wheels`, F2); `e2e_compare.py` runs only self-vs-self |
| Doc spot-check | 24 claims checked, 19 hold, **5 mismatches** with exact fixes in the last section |
| Most important defect | **F1**: after the camera pose changes between captures, `instance`/`labels` frames come back with 0 rows and an empty instance plane, with no error. Reproduced three ways and in a shipped example. |

## Session

Machine: RTX 3090 24 GB, 62 GB RAM, 12 CPUs, Linux 6.8.0-149. Image `valdrada-omniverse:4.5.0` (Isaac Sim 4.5 /
Kit 106.5), cache volume `valdrada-omniverse_omni-cache`, scene `out/usd/scene.usda`. `docker ps` was checked first: no
Kit container was running. Host memory was tight (swap 22.4 of 25.6 GiB used before the start, by other work; an
`apport` core-dump process of 18 to 22 GiB RSS from an earlier crash was running at the start and was gone at the end).

```bash
cd /media/ubuntu_data/self-project/valdrada
# core with the renderer (API port = renderer port)
env -u DISPLAY node tools/core/serve.mjs --port 2300 --host 127.0.0.1 --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
# a second core with NO renderer, for the needs_renderer row
env -u DISPLAY node tools/core/serve.mjs --port 2301 --host 127.0.0.1 --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
# the one Kit session (default Fabric writer, subframes 2, frustum cull on, night emission on, env on)
docker run -d --name conf2 --network host --runtime nvidia --ipc host --shm-size 8g \
  -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
  -v "$PWD":/workspace/valdrada:ro -v valdrada-omniverse_omni-cache:/opt/ov \
  --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
  /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py --host 127.0.0.1 --port 2300 \
  --env-report /workspace/valdrada/out/spikes/conformance2/env_report.json    # (the mount is :ro: no report was written)
# harness: forward :2000 -> :2300 so first_frame.py (hard-coded port 2000) runs unmodified
python3 out/spikes/conformance2/proxy2000.py 2000 2300
```

Cold start: container started 06:32:02Z, `renderer: attached to the core` about 13 min later (`Up 13 minutes` when
`m1begin` printed; the 24-tile stage open dominates). The first capture took 7.9 s. The hello the core recorded:
`{"renderer": "omniverse", "version": "valdrada_omni 0.1.0", "outputs": ["rgb","semantic","instance","depth","labels"],
"tier": "high", "pending": 0}` (`hello.json`). Host python: `cd /tmp && ~/.local/bin/uv run --no-config --no-project
--with numpy --with pillow python -u ...` (from `/tmp`: under `/media/ubuntu_data` uv fails with
`failed to query metadata of symlink /media/ubuntu_data/.venv: Input/output error`, which broke the first attempt of
every script, F11). Kit log (`kit_conf2.log`, 76,721 lines): the only Python tracebacks are the pre-existing
`isaacsim.asset.browser` `requests` import and the expected `ValueError` for captures above `max_size`; no capture
re-step, no renderer disconnect. Final counters `capture 6176`; GPU memory 2,890 MiB during the stage open, 19,668 MiB before the 4K
test, 22,099 MiB after it (one sample each; not a leak measurement, but a session of this kind leaves ~2.5 GiB of the
24 GiB card free). Stopped at the end: `docker stop conf2 && docker rm conf2`, both cores, the proxy (see the bottom).

## 1. API surface matrix (`conformance_api.py`, 37 surfaces)

```bash
cd /tmp && ~/.local/bin/uv run --no-config --no-project --with numpy --with pillow python -u \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/conformance_api.py \
  --port 2300 --no-renderer-port 2301 --hello-out out/spikes/conformance2/hello.json --out out/spikes/conformance2/matrix
```

Final run (run 5): **31 PASS, 3 FAIL, 3 UNSUPPORTED(expected)** of 37, exit 1, 526 s. The script now also takes
`--settle` (ticks after a preset or exposure change, default 30) and writes PNGs, `take.json`, `tick_timing.json`,
`multi_group_labels.json` and `matrix.json` to `--out`. `conformance_sizes.py` (new) is the `image_size` ladder, run last.

`UNSUPPORTED(expected)` is used for exactly three things: amodal fields on a default host (`hello amodal:false`), rain
(parsed, undrawn by the owner's M3 decision) and `render_mode`/`samples_per_pixel` (dropped by the bridge on every
backend). Everything else must PASS.

| # | Surface | Result | Evidence (this run) | s |
|---:|---|---|---|---:|
| 1 | `Client` | **PASS** | core 0.1.0, client 0.2.0, resolution [1280, 720], renderers [('omniverse', ['rgb', 'semantic', 'instance', 'depth', 'labels'])] | 0.0 |
| 2 | `World settings (apply/get)` | **PASS** | synchronous=True dt=0.05 | 0.0 |
| 3 | `Map queries` | **PASS** | junctions=1022_-2910 arms=4, spawn_points=33, waypoint road=8111 lane=1, surface=asphalt h=3.37, walk_route=87.3 m/9 pts | 0.32 |
| 4 | `wait_until_loaded` | **PASS** | returns {'loaded': True, 'seconds': 0, 'tiles': 18, 'macro': 0} | 0.04 |
| 5 | `World.tick` | **PASS** | snapshot frame 3645 -> tick returned 3646 | 0.0 |
| 6 | `get_snapshot` | **PASS** | frame=3646 t=190.27 actors=1 | 0.0 |
| 7 | `spawn_actor / Actor` | **PASS** | id=306 alive=True at (1004.4,2835.2,3.4) bbox=BoundingBox(location=Location(x=0.000, y=0.000, z=0.775), extent=Vector3D(x=2.445, y=1.115, z=0.775)) velocity=Vector3D(x=0.000, y=0.000, z=0.000), set_transform -> z=3.39 | 0.0 |
| 8 | `Vehicle.apply_control` | **PASS** | speed after 24 ticks 3.38 m/s, get_control throttle=0.70 | 0.08 |
| 9 | `Vehicle.set_autopilot` | **PASS** | displacement after 200 ticks 3.56 m, speed 6.01 m/s | 0.51 |
| 10 | `Walker.apply_control` | **PASS** | walker moved 1.68 m in 24 ticks, type=walker.pedestrian.0003 | 0.06 |
| 11 | `WalkerAIController` | **PASS** | route 7 points, state after 20 ticks 'walking' | 0.32 |
| 12 | `sensor.camera.rgb` | **PASS** | 1280x720, fov 75.0, frame 3915, 3686400 bytes | 18.39 |
| 13 | `sensor.camera.depth` | **PASS** | 1280x720, depth_max 20000.0 m, min/median 17.66/47.10 m, sky 0.0 % | 0.71 |
| 14 | `sensor.camera.semantic_segmentation (+image_size, sensor_tick)` | **PASS** | 640x360, fov 70.0, 3 frames in 12 ticks (sensor_tick 0.2 -> 4 ticks), ids 0..33, 37 semantic classes | 61.23 |
| 15 | `sensor.camera.instance_segmentation` | **PASS** | 1280x720, 5 rows, 213511 nonzero px, 100.00 % in rows, actor 306 rows 1, wrong-area 0 | 15.93 |
| 16 | `sensor.camera.bounding_boxes` | **PASS** | 5 rows, actor 306 rows 1, camera missing none, 37 classes | 0.46 |
| 17 | `sensor.camera.bounding_boxes (amodal)` | UNSUPPORTED (expected) | amodal off on this host (hello amodal:false, the documented default): 5 visible rows, no amodal fields; --amodal-cuboid opts in | 0.34 |
| 18 | `set_weather (API state round trip)` | **PASS** | night -> WeatherParameters(time_of_day='night', rain=0.0), restored -> WeatherParameters(time_of_day='day', rain=0.0) | 0.0 |
| 19 | `instance decode + ObjectLabel fields` | **PASS** | id=code*5029001 mod 2^24 equals instance_ids(): True; every row id in plane: True; id*3635641 mod 2^24 in plane codes: True; alpha 255; row id 1018 class 19/car actor 306 bbox [512, 361, 255, 273] area 60642 occlusion None truncated False amodal None yaw 151.455 location Location(x=1004.380, y=2835.150, z=3.390) extent Vector3D(x=2.446, y=1.113, z=0.776); background code-0 px 708089 | 1.42 |
| 20 | `labels after the camera moved between captures (single group)` | **FAIL** | parked actor rows in the instance frames before the pose change [1, 1] (rows [5, 5]), after rgb at the aerial pose and back [0, 0, 0] (rows [0, 0, 0]); renderer instance_px 0 unmapped px 213511 | 16.13 |
| 21 | `labels with three capture groups in one tick (rgb+depth, instance, boxes)` | **FAIL** | 4 ticks, 3 groups: ticks with empty label rows or without the parked actor [1, 2, 3]; tick seconds [12.6, 12.51, 11.53, 11.39]; instance_px [[None, 213511, 197879], [None, 0, 0], [None, 0, 0], [None, 0, 0]]; instance_unknown_px [[None, None, None], [None, 213511, 197879], [None, 213511, 197879], [None, 213511, 197879]] | 48.04 |
| 22 | `set_weather presets (auto exposure): luma ordering` | **FAIL** | median luma day/golden/dusk/night 38.0/35.0/22.0/16.0 (gaps 3.0/13.0/6.0), mean 57.0/58.7/41.6/35.3, day-vs-night mean abs diff 39.4; exposure_mode reported ['auto', 'auto', 'auto', 'auto'], camera_ev [-0.1, -1.14, -0.76, 0.73] | 75.45 |
| 23 | `set_weather presets (manual exposure): luma ordering` | **PASS** | median luma day/golden/dusk/night 41.0/82.0/49.0/15.0 (gaps -41.0/33.0/34.0), mean 60.1/104.8/75.5/34.0, day-vs-night mean abs diff 41.9; exposure_mode reported ['manual', 'manual', 'manual', 'manual'], camera_ev [0, 0.31, 0.49, 0.63] | 73.77 |
| 24 | `set_weather rain (undrawn by decision)` | UNSUPPORTED (expected) | rain 0.8 vs 0.0 same preset: mean abs pixel diff 2.03 (RTX frame noise ~1; the documented behaviour is that rain is parsed and not drawn); get_weather round-trips WeatherParameters(time_of_day='day', rain=0.0) | 26.56 |
| 25 | `set_weather bad time_of_day -> bad_weather` | **PASS** | code 'bad_weather': bad_weather: time_of_day is day, golden, dusk or night | 0.0 |
| 26 | `exposure_compensation +1 EV ~ 2x linear luma` | **PASS** | manual mode, day: linear-light mean ratio +1 EV 1.89x, -1 EV 0.47x; sRGB-luma mean ratio +1 EV 1.51x (60.2 -> 91.2); timing exposure_ev/compensation/camera_ev at +1: 1/1/1 | 27.34 |
| 27 | `exposure_mode auto vs manual (night)` | **PASS** | night: auto median 15.0 (reported mode auto, ev 0.0896) vs manual 13.0 (reported mode manual, ev 0); manual median over 6 ticks range 0.00 | 29.41 |
| 28 | `camera attribute fov (pinhole geometry)` | **PASS** | parked taxi bbox width 147 px at fov 90 vs 255 px at fov 60: ratio 1.735 (pinhole expectation 1.732); reported fov 90.0/60.0 | 21.8 |
| 29 | `camera attribute min_pixels` | **PASS** | rows with min_pixels 30: 6, 4000: 5; rows under 4000 px kept: 0; min area 3173 / 4445 | 2.36 |
| 30 | `camera attributes render_mode / samples_per_pixel (dropped?)` | UNSUPPORTED (expected) | pathtrace+256spp vs raster, same pose/manual exposure: mean abs diff 2.37, 8 ticks 2.5 s; spawned sensor attributes keep render_mode/samples_per_pixel: False (attrs ['amodal', 'exposure_compensation', 'exposure_mode', 'fov', 'image_size_x', 'image_size_y', 'min_pixels', 'role_name', 'sensor_tick']) | 10.41 |
| 31 | `depth_max / sky value` | **PASS** | depth_max 20000.0 (renderer far 20000), sky value max 20000.0 with 49.4 % of pixels at depth_max looking up 45 deg, aerial view sky 0.0 %; dtype float32, shape (720, 1280) | 4.68 |
| 32 | `start_take / stop_take` | **PASS** | start_take -> {'recording': 351}; 40 ticks of dt 0.05 s (2.00 s) -> 59 cam rows / 59 body rows (30 fps would be 60), keys ['aspect', 'body', 'cam', 'duration', 'fps', 'frames', 'kind', 'mode'], cam row width 8, body row width 6, file 7430 bytes, round-trips True; second stop_take -> no_take | 0.17 |
| 33 | `World.tick timing (sync)` | **PASS** | no sensors: p50 2 ms p95 15 ms; rgb: p50 273 ms p95 286 ms; rgb (sensor_tick 0.2 -> a capture every 4th tick): p50 2 ms p95 304 ms | 8.43 |
| 34 | `World.tick raise semantics (oversize capture -> internal)` | **PASS** | default tick returned frame 4503, rows [('internal', ['semantic'], 'renderer: capture 2997: 4000x2200 above max 3840x2160')]; raise_on_sensor_error=True -> internal: internal: sensor 354 (sensor.camera.semantic_segmentation) needs semantic: renderer: capture 2999: 4000x2200 above max 3; rgb camera frames during the failures 2; healthy after destroy True | 2.54 |
| 35 | `needs_renderer (no renderer attached: sensor.listen)` | **PASS** | core with no renderer (renderer=None): listen() raised needs_renderer: needs_renderer: sensor.camera.rgb 104: sensor data needs a renderer client; this server is the headl; tick without a listener returns frame 5 | 0.01 |
| 36 | `asynchronous mode (free-run, sensors on their own clock)` | **PASS** | tick() in async mode -> not_synchronous; core frames advanced 46 in 12.0 s with no tick, 45 rgb frames delivered (3.74/s), timestamps monotonic True | 12.03 |
| 37 | `wait_until_loaded outside the stage block` | **PASS** | spectator at Times Square (outside the 24-tile Harlem block): wait_until_loaded {'loaded': True, 'seconds': 6.9, 'tiles': 22, 'macro': 0} in 6.9 s; rgb frame saved (3 frames) | 74.14 |

### Matrix run history (why there are five runs)

The matrix was re-run five times in the same Kit session; runs 1 to 4 are kept as `matrix_run1..4.*` and each exposed
either a bug in my harness or the client bug:

| run | result | what it showed |
|---|---|---|
| 1 | 29 P / 3 F / 3 U of 35 | harness bug: `BlueprintLibrary.find` returns the library's own object, so `set_attribute("exposure_compensation", -1)` on one camera stuck to every later `find("sensor.camera.rgb")` (a manual-exposure night frame reported `exposure_ev` -1). Fixed with `bp_of()` (a fresh library per lookup). Also: my manual-preset ordering bar was an assumption (the spec has none), see F3 |
| 2 | 28 P / 5 F / 2 U | first run with fresh blueprints: `bounding_boxes`, `amodal` and `decode` returned 0 rows although the same taxi was in the instance plane: **F1** (it had been hidden in run 1 by luck of the visible-prim count) |
| 3 | 29 P / 4 F / 3 U of 36 | label rows isolated from the other cameras; added the three-group row, which reproduces F1 deterministically |
| 4 | 30 P / 4 F / 3 U of 37 | `NameError` in two rows (helper defined after use): harness ordering bug; added the single-group pose-change row |
| 5 | **31 P / 3 F / 3 U of 37** | final |

Two criteria changed after seeing data, with reasons: `exposure_mode` night no longer demands auto > manual + 3 luma
(the night preset base EV 0.63 already lands the manual frame at median 13 against the auto key 15.3; the row now checks
that auto meters onto the key, manual reports `exposure_ev` 0 and holds still, and the two report different EVs); the manual
preset row no longer demands strict day > golden > dusk > night (manual keeps only the preset base EV; golden at a
low sun lights more facade than the day sun; it checks only that night is darkest, the frames differ and every frame
reports manual/EV 0). The auto-exposure preset row keeps the M3 bars (median gaps >= 3, mean ordering).

### What the matrix established (numbers)

- **Instance / boxes / labels are served and correct in isolation (rows 15, 16, 19, 28, 29):** 1280x720 plane, 5 rows
  and 213,511 non-zero pixels with 100.00 % in rows, every row's area equals its plane pixel count, the parked actor is
  named by `actor_id`, `id = code * 5029001 mod 2^24` equals `instance_ids()`, `id * 3635641 mod 2^24` is in the
  plane, alpha 255, class 19 `car`, `amodal_bbox` and `occlusion` `None`, `extent` (2.446, 1.113, 0.776) equals the blueprint
  box (2.445, 1.115, 0.775). `fov` 90 vs 60 gives a bbox width ratio 1.735 (pinhole 1.732). `min_pixels` 4000 drops rows
  from 6 to 5 and none under 4000 px stays.
- **M3 environment:** the four presets change the image (day-vs-night mean absolute pixel difference 39.4 auto, 41.9
  manual; see the images below), the metered median lands on the key (auto: 38/35/22/16 against 255 x key = 38.3/33.2/
  23.0/15.3), `exposure_compensation` +1 EV is **1.89x** in linear light (-1 EV 0.47x; the sRGB mean ratio is 1.51x
  because of ACES), `exposure_mode` is reported per capture (`auto`/`manual`, EV 0 in manual), `bad_weather` is raised for
  an unknown preset, rain 0.8 vs 0.0 differs by 2.0 (frame noise ~1; not drawn).
- **Tick semantics:** no sensor 2 ms p50; one 1280x720 rgb group 273 ms p50 / 286 ms p95; `sensor_tick` 0.2 s gives a
  capture every 4th tick; `World.tick()` in async mode raises `not_synchronous`; the async core free-ran 46 frames in
  12 s and delivered 45 rgb frames (3.74/s, timestamps monotonic); `world.tick()` on a core with no renderer: `listen()`
  raises `needs_renderer`; a capture above `max_size` (4000x2200) fails with the transient code **`internal`**: the default
  tick returns (the row is in `last_tick["timing"]["sensors"]`), `tick(raise_on_sensor_error=True)` raises it, the rgb
  camera in another group still delivered 2 frames and the renderer stayed healthy.
- **Take:** 40 ticks of dt 0.05 s (2.0 s) gave 59 camera rows and 59 body rows (30 fps), row widths 8 and 6, the file
  round-trips, a second `stop_take` raises `no_take`.
- **`render_mode="pathtrace"` / `samples_per_pixel=256` are dropped:** the spawned sensor's attributes contain neither,
  the frame differs from raster by 2.4 (noise), and 8 ticks took the same 2.5 s.

Images (all opened): `matrix/preset_auto_{day,golden,dusk,night}.png` (day: sunlit facades, dim sky; golden: warm and
pastel; dusk: violet with the first lit windows; night: near-black sky, lit windows, lamp heads, headlamp glare),
`matrix/rain_day_rain0.{0,8}.png` (identical), `matrix/exposure_*`, `matrix/times_square_outside_block.png`
(coarse far-ring boxes only, no street detail: the documented coverage), `first_steps_sheet.png`, `weather_sheet.png`.

## 2. Failures and findings

### F1. `instance` / `labels` come back empty after the camera pose changes (b, **severe**, silent)

Symptom: a capture whose instance AOV is read at a pose different from the previous capture's returns a frame with
**0 rows and an all-zero instance plane**, no error, `world.tick()` returns normally.

Evidence:

- matrix row 20 (single group, no other camera): instance at the probe pose gives 5 rows with the parked actor; an rgb
  capture at another pose; the instance camera again gives `[0, 0, 0]` rows, renderer `instance_px 0`, **unmapped px
  213,511** (the plane is full, none of its uids maps to an actor).
- matrix row 21 (rgb+depth group at the aerial pose, instance and boxes at the probe pose): tick 0 delivers 213,511 and
  197,879 mapped px; ticks 1 to 3 deliver 0 mapped and 213,511 / 197,879 **unmapped** px, every tick, 11.4 to 12.6 s each.
  `multi_group_labels.json`.
- `intersection_120_amsterdam.py --frames 60` (pole camera group, then a moving dashcam): the first four saved frames
  (9482 to 9494) have 14, 28, 26, 28 objects, then **0 objects for the remaining 11** (9498 to 9538); `annotations_coco.json` lists 15
  images but its 96 boxes sit on the first four;
  the saved `instance/*.png` after frame 9494 are completely black while the rgb frames show cars and a truck
  (`m_inter.png`).
- the Kit log shows it per capture: `m1capture ... instance_px=0 ... changed=153` on captures that follow a pose change.
- it is **not** triggered by a single group moving smoothly (an instance camera attached to an autopilot taxi, 24 ticks:
  10 rows on every tick, `spotcheck.json`), by two groups at one pose (0.8 to 0.9 s/tick, 5 rows), or by a product
  rebuild (a size change re-attaches the annotator and resets the cache, which is why `e2e_api.py` labels, with a 960x540
  back camera that resizes the product every tick, never saw it; this reading is an inference).

Likely cause (not proven by an experiment, client code was not touched): the uid -> prim-path table is cached in
`capture.py:359-383` (`_instance_label_map`) under the key `(labels.generation, sdIMMinInstanceIndex, sdIMNumInstances)`;
`labels.generation` changes only when the *actor root set* changes (`labels.py:275-280, 358-362`). When the frustum cull
toggles hundreds of prims between captures (`changed=150..750` in the log), Kit renumbers the instance uids but the key
does not change, so the stale table maps none of them. The first capture after a product rebuild (which sets
`_instance_map_cache = None`, `capture.py:157,173`) is always correct, which matches every observation.

Proposed fix: `capture.py:572-574` discards the second value of `labels.instance_ids(...)` (the unmapped uid pixel
count). Use it: when it is above 0 and the uids are non-zero, set `self._instance_map_cache = None`, rebuild with
`_instance_label_map()` and recompute once (this costs one 46k-entry rebuild only on the failing frames); and add a cheap
content fingerprint of `outputs:ids` (`len`, first, last) to the cache key. Regression test: matrix rows 20 and 21 must
PASS and `intersection_120_amsterdam.py --frames 12` must keep boxes on every frame. A frame with `instance_unknown_px`
equal to the whole plane should also never be delivered silently: raise `internal` so `needs_renderer`-style routing
shows it.

### F2. A second capture group at another pose costs 5 to 37 s (b / performance, documented as "hundreds of ms")

`api-per-backend.md:242` says extra full-rate products cost hundreds of ms. Measured on this RTX 3090 session:

| scenario | per-tick cost | where |
|---|---|---|
| one rgb group | 273 ms p50 | matrix row 33 |
| pole rgb+sem+instance + dashcam (two poses) | 4.63 s/tick | `benchmark.py --ticks 3` |
| rgb+depth at the aerial pose + instance + boxes at the probe pose | 11.4 to 12.6 s/tick; the log shows the two pose-switch captures at `step=5.4 s` each and the same-pose capture at 0.4 s | matrix row 21 |
| `cameras.py --seconds 4` (chase + dashcam on the same taxi, two relative poses) | 3.2 s/tick; 260 s for 80 ticks | `results/t_cameras.log` |
| `intersection_120_amsterdam.py` | 20 s per tick (1,227 s for 60) | `results/intersection_120_amsterdam.log` |
| `e2e_check.py` (Times Square + W 125th, two far places) | **mean 50.3 s/tick**, first tick 184.9 s; the same script with `--only w125` 3.7 s/tick | `ue_gates/e2e_check_*` |
| `e2e_api.py` wheels section while the earlier section's two cameras at Lenox Ave were still alive | 34.8 s and 37.2 s per capture, `changed=749`; the combined run timed out in it | `kit_conf2.log` |

Correlation in the Kit log: a capture that follows a pose change has `changed=150..750` pool visibility toggles and
`step` 5 to 37 s; the next capture at the same pose has `changed=3` and `step` 0.4 s. Cause not isolated; frustum culling
is the suspect (`--no-cull-frustum` exists and was not tried here). Impact: any script with two cameras at two poses in
one tick is 10 to 100x slower than the documented cost, and cameras on one moving car (chase + dashcam) pay it each tick.
Doc fix in the last section.

### F3. Presets are not ordered at a view the M3 check never fitted (b, minor calibration)

Matrix row 22 (auto exposure, the aerial junction view): median luma day/golden/dusk/night 38.0/35.0/22.0/16.0 (gaps
3.0/13.0/6.0: the day-golden gap sits exactly on the bar), but **mean** luma 57.0/58.7/41.6/35.3: golden is brighter than
day by 1.7, so the M3 mean-ordering bar (README_M3 5.1) fails. Other views: `weather_time.py` (W 120th & Amsterdam, 60
settle ticks) gives median 38.4/33.6/**34.1**/15.1: **dusk is no darker than golden** (gap -0.5); `first_steps.py` (Lenox)
39.1/33.6/26.2/17.0 is ordered. This is what README_M3 5.4 predicted (`dome_k` fitted on one view, dusk sits on its -1.5 EV
floor so its key is met by construction only there). Not an API break; fix: re-fit golden/dusk `dome_k` and the dusk EV floor
on at least three views and add them to `check_m3.py`. The manual row passes with the non-monotone numbers
41/82/49/15 (manual golden is twice day: base EV +0.31 and a sun at 15 degrees lighting facades).

### F4. Amodal off by default; the `bounding_boxes.py` tutorial prints empty amodal columns (a, by decision)

`bounding_boxes.py` documents "visible and amodal boxes"; on the default host `amodal_bbox` and `occlusion` are `None`,
so the table prints `None` / `-` and no amodal overlay is drawn (exit 0, no warning). The matrix row is UNSUPPORTED
(expected). `--amodal-cuboid` was not run (not part of the default session).

### F5. `render_mode` / `samples_per_pixel` never reach a renderer (c, documented)

`bridge.js:103` advertises both on the rgb blueprint; `spawnSensor()` (`bridge.js:355-365`) copies neither into the sensor's
attributes; `bridge.js:790-791` reads them from `x.attributes` to build `mode`/`spp`, so that code never runs. Verified
live (matrix row 30). `e2e_api.py`'s "a path-traced frame" check therefore **passes vacuously** on any backend through the
Python API (46.2 mean, a raster frame, 188 s for 3 ticks in a busy session). Fix: store both attributes in
`spawnSensor()` so UE can path trace and the Omniverse client answers `unsupported_output`, or delete `bridge.js:790-791`
and the gate's path-trace step.

### F6. `generate_traffic.py --async` leaves the world asynchronous (c) -> `first_frame.py` failed (d)

`generate_traffic.py:41` applies `synchronous_mode=False` and the `finally` (line 110) only destroys actors.
`benchmark.py` then read that as "old" and restored it. `data_collection/first_frame.py` assumes the default synchronous
world: first run `ValdradaError: not_synchronous` at `world.tick()` (exit 1, 0.7 s); after resetting the settings it ran
(exit 0, 2.4 s, `rgb.png` and `boxes.json` with 4 objects). Fix: save `world.get_settings()` and restore it in the
`finally` of `generate_traffic.py`.

### F7. `record_sequence.py` mounts its rig inside the SUV (c)

`record_sequence.py:55,61`: `vehicle.suv` (height 2.06 m) with the camera at `Location(0.6, 0, 1.9)`; every one of the
40 rgb frames has **46.2 % black pixels** (the cabin interior; the windscreen header edge is visible). Not a renderer
failure (the body is 16 cm taller than the camera); on UE or the page the cabin may render differently (not run).
Fix: mount at z >= 2.2 or use `vehicle.taxi2` (1.55 m) as the other scripts do.

### F8. `get_server_info()["gpu"]` says the core is GPU-less while a renderer is attached (c, cosmetic)

`core/api/session.mjs:94` returns `none: the headless core (sensors need a renderer client)` for the stub WebGL
context; `benchmark.py` prints it as the GPU line, `info["renderer"]` is the truthful field. Fix: report
`renderer.renderer + version` when the hub has a renderer.

### F9. A killed client's actors stay in the core (c) and made a later spawn fail (d)

The combined `e2e_api.py` run was killed by my 3,550 s timeout; its 24 vehicles, 24 walkers, 24 controllers and 6 sensors
stayed alive (`world.get_actors()` showed 79). The next run's SUV spawn then failed on every spawn point with
`pool_full: no free suv slot (150 in use)` (`e2e_api_lamps_run1.log`); after destroying the leftovers the same check
passed. Correlation, not a proof of cause. Cleanup is now part of my harness; the core does not reap a dead client's
actors.

### F10. `PythonAPI/tests/test_nonfinite.py` (untracked, another agent's) (c/d)

It reads `VALDADA_TEST_PORT` (a typo of `VALDRADA_TEST_PORT`, which `test_live_autopilot.py` reads): with the right
spelling all 8 tests skip. With its own spelling against this core: 8 pass, 1 FAILS: `test_bad_json_echoes_the_request_id`
(`reply["id"]` is `None`, wanted 77). The core in this run was started before the working-tree change to
`core/api/server.mjs` that the test targets; restart the core and re-run before judging.

### F11, F12 (d): harness

F11: uv fails when its cwd is under `/media/ubuntu_data` (stale `.venv` symlink, I/O error): every first batch attempt
exited 2 in 0.0 s; the runner now uses `/tmp/conf2run/<name>`. F12: the five matrix runs above (blueprint sharing,
criteria, a helper defined after use).

### F13. No client bug found in the rest

No capture error row in any script, no renderer disconnect, no Kit traceback beyond the expected oversize
`ValueError`s. `image_size` ladder (`conformance_sizes.py`, run last): 640x360, 960x540, 1920x1080 and **3840x2160** all
deliver; 3841x2160, 3840x2161, 4000x2200 and 8192x8192 are refused per axis with the row
`internal: renderer: capture N: WxH above max 3840x2160`; GPU 22,099 MiB at 4K.

## 3. Every example, unmodified

Runner: `out/spikes/conformance2/run_examples.py` (cwd `/tmp/conf2run/<name>/`, copied to `out/spikes/conformance2/run/<name>/`,
logs in `results/<name>.log`, `<name>.json`). Command prefix for all: `uv run --no-config --no-project --with numpy --with
pillow python -u PythonAPI/examples/<path> --port 2300 ...` (`PYTHONPATH=PythonAPI`). Only documented arguments were added;
where a documented default would take hours at 3 to 20 s per tick, a smaller documented value was used and is stated. All
PNGs below were opened (montages `quickstart_sheet.png`, `m1.png`, `m_cams.png`, `m_misc.png`, `m_inter.png`,
`first_steps_sheet.png`, `weather_sheet.png`).

| # | Script, arguments | Exit | Wall | Files | Correct on Omniverse? | Class |
|---:|---|---:|---:|---:|---|---|
| 1 | `quickstart.py` | 0 | 64.6 s | 60 PNG (93 MB) | Yes. Chase view, taxi present **in the first frame** (old F3 fixed), speed 1.0 to 3.8 m/s | |
| 2 | `walk_and_drive.py` (defaults: 300 drive, 240 walk) | 0 | 207.6 s | 18 PNG + 2 take JSON | Yes. Hero taxi and pedestrian views; walk take 240 frames / 7.967 s | |
| 3 | `intersection_120_amsterdam.py --frames 60` (default 240) | 0 | 1,227 s | 92 files | **No.** 15 frames saved; frames 1 to 4 have 14/28/26/28 objects, **11 frames have 0**; COCO 96 boxes (all on the first four images); instance PNGs black after 9494; 20 s per tick | **(b) F1**, (b) F2 |
| 4 | `generate_traffic.py --seconds 20` | 0 | 25.4 s | none | Yes. 30 vehicles on autopilot, 40 walkers, 110 actors destroyed; 20 s simulated in 14.2 s | |
| 5 | `generate_traffic.py --seconds 6 --async --no-ambient` | 0 | 16.3 s | none | Yes, but it leaves the world asynchronous | **(c) F6** |
| 6 | `benchmark.py --ticks 3` (default 60) | 0 | 175.9 s | stdout | Yes. Frame counts 3/9/9/12/3 correct (every sensor every tick); s/tick 0.002 / 0.288 / 1.058 / 1.156 (amodal 8) / **4.631** (dashcam group) / 0.253 (depth) | (b) F2, (c) F8 |
| 7 | `tutorials/first_steps.py` | 0 | 166.9 s | 5 PNG | Day, golden, dusk, night differ (median luma 39.1/33.6/26.2/17.0, day-vs-night diff 37.1); `rain.png` = day (diff 4.5, undrawn by decision) | (a) rain |
| 8 | `tutorials/cameras.py --seconds 4` (default 12) | 0 | 266 s and 260 s (run twice by mistake) | 8 PNG | Yes. Chase and dashcam show the taxi and traffic; 3.2 s/tick | (b) F2 |
| 9 | `tutorials/depth.py` | 0 | 33.6 s | 5 files (`depth.npy`, `depth.png`, `depth_colormap.png`, `points.ply`, `rgb.png`) | Yes. 5/50/95th percentile 10.3/39.9/139.0 m, sky 7.3 %, 49.4 % at or beyond 65.535 m, 213,363 points; the same numbers as the pre-M2 run | (c) `depth_max` 20000 |
| 10 | `tutorials/bounding_boxes.py` | 0 | 28.5 s | 4 files | Boxes and 3D boxes drawn on 6 road users out of 14 objects; amodal and occlusion `None` | (a) F4 |
| 11 | `tutorials/segmentation.py` | 0 | 185.5 s | 7 files | Yes. 21 labelled objects, every listed mask equals its area; palette semantic coherent | |
| 12 | `tutorials/record_dataset.py --frames 8` (default 24) | 0 | 76.8 s | 42 files | Yes. 8 frames, 390 boxes (car 84, truck 29, pedestrian 277); contact sheet coherent | |
| 13 | `tutorials/actors.py --seconds 10` (default 30) ("controlling actors") | 0 | 72.9 s | 6 files | Yes. Distances manual 42.0 m, autopilot 29.8, walker 14.0, AI walker 14.1; top view and path overlay correct | |
| 14 | `data_collection/actors_control.py` | 0 | 145.6 s | 16 files | Yes. Throttle 3.4 m/s, brake 0.0, signal red 8.7 s left, autopilot, routed walker | |
| 15 | `data_collection/boxes_coco_kitti.py` | 0 | 21.6 s | 21 files | Yes. 11 objects and 11 KITTI lines per frame, COCO 55 boxes | |
| 16 | `data_collection/camera_path.py` | 0 | 59.4 s | 62 files | Yes. 60 path frames + `placed.png` + `poses.json` | |
| 17 | `data_collection/first_frame.py` (needs :2000, proxied) | **1**, then 0 | 0.7 s, then 2.4 s | 2 files on the rerun | First run `not_synchronous` (state left by #5); rerun: `rgb.png` + `boxes.json` (4 objects) | **(c) F6**, (d) |
| 18 | `data_collection/record_sequence.py --frames 40` (default 100) | 0 | 63.7 s | 203 files | 40 frames, 0 incomplete, 11 tracks, 440 boxes; but 46.2 % of every rgb frame is black | **(c) F7** |
| 19 | `data_collection/sensor_suite.py` | 0 | 41.9 s | 22 files | Yes. Depth at centre 19.1 m, classes road 35.8 %, building 21.6 %, ...; 7 masks | |
| 20 | `data_collection/weather_time.py` | 0 | 155.9 s | 6 PNG | day/golden/dusk/night differ; `rain_day` = `day` (diff 1.9); `rain_night` = night; dusk median 34.1 vs golden 33.6 | (a) rain, (b) F3 |
| 21 | `PythonAPI/tests` | | | | `test_util_kitti` 5/5 (offline); `test_live_autopilot` OK live; `test_nonfinite` see F10 | (c)/(d) F10 |

Not run at their documented defaults (time only): `walk_and_drive` ran its defaults; `intersection` 60 of 240 frames,
`record_dataset` 8 of 24, `cameras` 4 of 12 s, `actors` 10 of 30 s, `record_sequence` 40 of 100, `benchmark` 3 of 60
ticks, `generate_traffic` 20 s of "until Ctrl+C". `check_unsupported_outputs.py` (no Kit): `39/39 checks passed`, which
covers the `needs_renderer` raise on the unserved-output path the live renderer cannot reach (every output the
Python API can request is served).

## 4. UE renderer-agnostic gates (`ue_client/ValdradaUE/Tools/`)

All three are plain `valdrada` API clients; none needs a UE artifact to attach. What each needs and did:

- **`e2e_check.py`** needs a core with a renderer attached (it polls `info["renderer"]`); `--port` (default 2000), `--out`
  (default under `/data0/...`, must be overridden). Run: `--port 2300 --frames 10 --every 5` (both places) and `--only
  w125`. Exit 0 both times; 24 and 12 files; it has no assertions, it writes images, depth planes and `report.json`. Both
  places load (Times Square only as the far ring, `m_e2e.png`); mean tick 50.3 s (first 184.9 s) for two places, 3.7 s
  for one (F2).
- **`e2e_compare.py`** needs two `e2e_check.py` output directories, one from the UE client and one from the three.js
  build; neither exists here. Ran Omniverse run A vs B (`--only w125`): 830,591 shared pixels, **median absolute depth
  difference 0.0 m**, sky 9.36 % in both; the `tsq` pair was skipped (B has no Times Square). This proves the script
  and a repeatable depth plane only, not a UE comparison.
- **`e2e_api.py`** needs a core with a renderer, `ue_client/ValdradaUE/Data/fleet.json` (present, for `wheels`) and
  optionally `--core-log`. Results, all against the unmodified script:
  `labels` (`--frames 20`): instance frames 20 of 20, 245 rows, 0 rows missing from their plane, every row's area equals its
  box count, the API taxi named in the back camera's labels in 20 of 20 frames, ground classed (road 27.1 %, sidewalk
  5.3 %, unlabelled 0.0 %), a "path-traced" frame (vacuous, F5), a walker 4 m away drawn and labelled (25,820 px) and dressed
  (colourful 20.9, detail 0.121); `actors` (`--actor-frames 100`): 23 vehicles on autopilot, 24 walkers with routes, 11 of
  23 cars and 21 of 24 walkers moved, 31 API actors named in the labels, a taken-over car braked to 0.00 m/s; `wheels`
  (run alone): near-wheel disc coverage **0.969 / 0.972** (>= 0.8), `core stepped every frame (0 failed)`; `lamps` (run
  alone, after cleaning leftovers): taxi 1,572 and SUV 16,825 lit pixels at four times the car's median at night
  (>= 30). The combined run timed out at 3,550 s inside `wheels` (F2: two capture groups at distant poses at 35 to 37 s
  per capture, because the earlier section's cameras stay alive), so `wheels` and `lamps` were run with `--only`; the
  first `lamps` run FAILED the SUV check with `pool_full` after the killed run's leftovers (F9) and passed after cleanup.
  The label checks pass here because the script's back camera resizes the product every tick, which resets the uid map
  (F1 never triggers); they say nothing about two-pose scenes.

## 5. Doc spot-check (`docs-vitepress/reference/api-per-backend.md`, `carla-vs-valdrada.md`, working tree on 2026-12-08)

24 claims were checked against what the live session returned; 19 hold. Line numbers are the working tree (another
agent was editing both files during this run; the versions now read 0.2.1).

| # | Claim (file:line) | Observed | |
|---:|---|---|---|
| 1 | SERVED outputs: all five (`api-per-backend:81`, hello) | hello `outputs` = rgb, semantic, instance, depth, labels; `tier` high; `pending` 0 | holds |
| 2 | `depth_max = far`, 20000 m, sky = `depth_max` (`:249`; `carla-vs-valdrada` depth row) | `depth_max` 20000.0 = the renderer's `far`; looking up 45 degrees: 49.4 % of pixels equal 20000.0; float32 | holds |
| 3 | Instance codec and alpha 255 (`:251, :267`) | `id = code * 5029001 mod 2^24` equals `instance_ids()`; row ids `* 3635641` are in the plane; alpha 255 | holds |
| 4 | `ObjectLabel` fields, `amodal_bbox`/`occlusion` `None` when absent, `extent` from `dims` (`:124, :278`) | all present; `amodal_bbox None`, `occlusion None`; extent (2.446, 1.113, 0.776) vs blueprint box (2.445, 1.115, 0.775); class 19 `car`; `truncated` bool; `yaw`, `location` set | holds |
| 5 | Above `max_size` the capture fails `internal`, tick does not raise by default (`:298, :371-373`) | exactly so; message `renderer: capture N: 4000x2200 above max 3840x2160`; `raise_on_sensor_error=True` raises it; the limit is per axis (3841x2160 and 3840x2161 refused), 3840x2160 delivers | holds (add: per axis) |
| 6 | `amodal` default off, no fields (`:234`) | `amodal=4` on `bounding_boxes`: 5 rows, none with `amodal_bbox` | holds |
| 7 | `sensor_tick` honoured by the bridge (`:233`) | 0.2 s with dt 0.05: 3 frames in 12 ticks (a capture every 4th tick) | holds |
| 8 | `needs_renderer` when no renderer serves the output (`:296`) | no-renderer core: `listen()` raises `needs_renderer`; stub renderer without instance/labels: tick raises, served sensors deliver (39/39) | holds |
| 9 | `exposure_compensation` SERVED on Omniverse (`:237`) | +1 EV: 1.89x linear luma, -1 EV 0.47x, timing `exposure_compensation` 1 | holds |
| 10 | `render_mode`/`samples_per_pixel` NOT SERVED (`:238`) | dropped: absent from the sensor's attributes, image equals raster | holds |
| 11 | `wait_until_loaded` answers `pending: 0`, ring only (`:157`) | `{'loaded': True, 'seconds': 0..10.5, 'tiles': 18..26}`; Times Square (outside the block) returns loaded in 5.5 to 7.5 s and renders only coarse far-ring boxes | holds |
| 12 | RGB ignores `image_size_x/y` (`:232`, item 14) | requested 640x360, got 1280x720, 3,686,400 bytes | holds |
| 13 | Take at 30 fps (`:191`) | 2.0 s -> 59 rows (30 fps) | holds |
| 14 | Semantic sky is class 1 only where there is no geometry (`:250`) | looking up: classes {1, 2}, class 1 = 41.0 %, class 0 = 0.0 % | holds |
| 15 | `bad_weather` for an unknown time of day (`carla-vs-valdrada:131`) | `bad_weather: time_of_day is day, golden, dusk or night` | holds |
| 16 | `tick` raises `not_synchronous` in async mode (`carla-vs-valdrada:120`) | raised; the core free-ran 46 frames in 12 s | holds |
| 17 | Versions: server 0.1.0, API 0.1.0, client = package (`:56-58, :66`) | server 0.1.0, api 0.1.0; client 0.2.0 in the final matrix run and 0.2.1 in the later spot-check (another agent bumped the package in the working tree in between); the doc now says 0.2.1 | holds now |
| 18 | `get_server_info()["renderer"]` is `[{renderer, version, outputs, tier, pending}]` (`:59`) | exactly those five keys; `max_size` and `amodal` are not visible through the Python API at all | holds |
| 19 | The five camera blueprints; `lib.filter` (`:161`) | five `sensor.camera.*`, 23 vehicles, 86 walkers | holds |
| 20 | **Renderer timing keys for Omniverse (`:174`)** | the rgb group's `renderer` block also carries `exposure_apply_ms, exposure_camera_ev, exposure_compensation, exposure_cut, exposure_ev, exposure_median, exposure_meter_ms, exposure_mode, exposure_next_ev, exposure_path, exposure_preset, exposure_samples, night_light_ms`; `instance_unknown_px` exists only when > 0; the doc's `ground_ms`/`ground_px` were not present in these blocks | **MISMATCH** |
| 21 | **"`exposure_ev` is reported only in UE's renderer timing" (`:417`)** | Omniverse reports it on every rgb capture | **MISMATCH** |
| 22 | **Camera grouping cost "extra full-rate products cost hundreds of ms" (`:242`)** | 5.4 s per extra group at another pose, 11 to 13 s with three groups, 35 s for far poses (F2) | **MISMATCH** |
| 23 | **`BlueprintLibrary.find` "SAME" as CARLA (`carla-vs-valdrada:207`); "fresh copies" (`api-per-backend:161`)** | fresh copies per `get_blueprint_library()` call, but `find` returns the library's **own object**: `bp.set_attribute("fov", 33)` is visible through the next `lib.find("sensor.camera.rgb")` (33) and not through a new library (90) | **MISMATCH** |
| 24 | **`conformance_api.py` "still calls instance_segmentation and bounding_boxes `unsupported_camera`, 17-surface matrix is stale" (`api-per-backend:406-407`); `omniverse-client-api.md:45, 1394, 1408-1450` describe 17 surfaces and `UNSUPPORTED` only for `needs_renderer`** | the script now has 37 surfaces, both label surfaces PASS, `UNSUPPORTED(expected)` for amodal, rain, `render_mode`; new options `--out --no-renderer-port --settle --hello-out`; this README is the current run | **MISMATCH** |

Exact fixes:

- **20/21** `api-per-backend.md:174`: add to the Omniverse cell `exposure_ev`, `exposure_camera_ev`, `exposure_preset`,
  `exposure_mode`, `exposure_compensation`, `exposure_cut`, `exposure_apply_ms`, `exposure_path`, `exposure_median`,
  `exposure_next_ev`, `exposure_meter_ms`, `exposure_samples` (rgb groups), `night_light_ms`; say `instance_unknown_px` is
  present only when non-zero. `:417`: replace with "`exposure_ev` is reported in the `renderer` block of
  `last_tick['timing']['sensors']` by UE and, since M3, Omniverse; neither the core nor the Python API turns it into a
  first-class field."
- **22** `:242` Omniverse cell: "One render product per size (a new size pays a warm-up). A capture group at another pose
  than the previous capture costs a full frustum re-cull: about 5 s on the RTX 3090 (`benchmark.py` pole + dashcam 4.6 s/tick;
  three groups 11 to 13 s; a group 5 km away 35 s). Keep one pose per tick."
- **23** `carla-vs-valdrada.md:207`: `find(id)` -> **DIFFERENT**: "returns the library's own object; `set_attribute` on it
  persists for later `find` of the same id on the same library (call `world.get_blueprint_library()` again for a clean
  one)." `api-per-backend.md:161`: add "within one library, `find` returns the same object each time".
- **24** delete the bullet `api-per-backend.md:404-407`'s `conformance_api.py` sentence (keep the amodal and spec bullets);
  rewrite `omniverse-client-api.md:1394` and the table at 1408-1450 for 37 surfaces, the new options, and
  `UNSUPPORTED(expected)` for amodal/rain/`render_mode`; point to this README.
- Also add to `api-per-backend.md:82/298` that the `max_size` limit is per axis, and to `:157` the observed
  `{'loaded': True, 'seconds': 0..10.5, 'tiles': 18..26}` range.

## 6. What could not be verified

- **UE and the page were not run**; the UE gates ran against Omniverse only. `e2e_compare.py` ran self-vs-self.
- **F1's cause** is inferred from `unmapped px == the whole plane`, the Kit log and the product-rebuild recovery, not from a
  patched run; **F2's cause** (frustum cull toggles) is a correlation; `--no-cull-frustum` was not tried.
- Amodal (`--amodal-cuboid`), `--writer usd`, `--no-env`, replay look overrides, long-run memory (GPU 22,099 MiB at the end
  of a 4-hour session is one sample), path tracing, rain, a second GPU and the pool/walker configurations were not exercised.
- Full-length defaults of `intersection` (240 frames), `record_dataset` (24), `cameras` (12 s) and `benchmark` (60 ticks)
  were not run; the shortened runs reach the same code and, for `intersection`, the same defect.
- `test_nonfinite.py` was not re-run against a restarted core.
- `World.tick` raising for an unserved output could not be forced on the live renderer (it serves every output the Python
  API can request); it is covered by `check_unsupported_outputs.py` (39/39, a stub renderer) and the no-renderer core row.
- The doc spot-check reads the working tree of two files another agent was editing; line numbers may move.

## Re-run and stop

```bash
cd /tmp
# matrix (Kit up, core :2300, renderer-less core :2301); sizes last (it fills the GPU)
~/.local/bin/uv run --no-config --no-project --with numpy --with pillow python -u <repo>/tools/usd/omniverse/valdrada_omni/conformance_api.py --port 2300 --no-renderer-port 2301
~/.local/bin/uv run --no-config --no-project --with numpy --with pillow python -u <repo>/tools/usd/omniverse/valdrada_omni/conformance_sizes.py --port 2300
python3 <repo>/out/spikes/conformance2/run_examples.py quickstart walk_and_drive ...     # CONF_PORT=2300; see ENTRIES
# stop
docker stop conf2 && docker rm conf2
pkill -f "serve.mjs --port 2300"; pkill -f "serve.mjs --port 2301"; pkill -f proxy2000.py
```
