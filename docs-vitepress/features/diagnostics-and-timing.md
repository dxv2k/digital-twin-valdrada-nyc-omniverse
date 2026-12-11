---
title: Diagnostics and timing
kind: feature
---

# Diagnostics and timing

Every tick answers with a timing block, and every process writes a log. This feature is the set of surfaces that say
where a tick's milliseconds went and why a capture did not arrive: `World.last_tick["timing"]` on the Python client,
the core's `[core-api]` log, the renderer's own timing in `render.result.params.timing` (which the core copies into the
tick), the Unreal or Omniverse renderer log, and the `check_*.py` scripts that assert a live run's health. It is not an
optional debug mode: the per-tick totals and the ordinary logs are always on. Extra detail is opt-in (`--verbose` on
the core or the Electron server), and the checks keep their own log folders.

![Measured breakdowns of an Omniverse capture, a tick and the M2 instance cost](/diagrams/feat-diagnostics-timing.svg)

*The three questions this feature answers, from the measured runs: where one capture's time goes, what a whole tick
costs on each configuration, and what adding the instance and label outputs costs. The numbers are p50 milliseconds
from `README_M1.md`, `README_M1_walkers.md` and `README_M2.md` on an RTX 3090 at 1280 × 720 with AA off. Look at the
first bar: the Replicator step is four-fifths of a capture, and readback and conversion are small. That ordering is
what tells you whether a regression is in the renderer or in the transport.*

## General features

### The tick's timing block

`World.tick()` stores the whole server answer in `World.last_tick`. The timing part is:

| Field | Meaning | Condition |
|---|---|---|
| `timing.step_ms` | Milliseconds from the tick's start through the step frame, before sensor captures | Every tick |
| `timing.sensors` | One entry per sensor group that was captured, or one entry per sensor that failed | Every tick with listening sensors |
| `timing.total_ms` | Milliseconds for the whole tick, sensor captures included | Every tick |

A served group's entry:

| Field | Backend | Meaning |
|---|---|---|
| `sensors` | all | The sensor ids in the group |
| `switch` | page | `true` when the group is not the primary camera's group (page: when its pose differs from the view); `false` when it reused the primary frame |
| `rgb_ms` | page | The beauty-frame grab or switch, milliseconds |
| `labels_ms` | page | The in-process label/depth/semantic capture, milliseconds |
| `encode_send_ms` | page | Plane conversion, blob packing and emitting the sensor events, milliseconds |
| `total_ms` | renderer client | The core's wall clock for this group's capture, including the reply |
| `render_ms` | renderer client | The core's wall clock around `render.capture` — request, renderer work and reply; not the renderer's self-report |
| `renderer` | renderer client | The renderer's own timing object (`render.result.params.timing`), whose fields differ per backend |
| `unserved` | renderer client | Outputs this capture asked for but the chosen renderer did not serve |

A failed sensor's entry is different: `{sensors: [id], type_id, error, outputs, renderer, available, message}`. It names
the missing outputs, the renderer chosen for the group (or `null`), what that renderer does serve, and the
human-readable reason. See [Errors](/reference/errors) for the codes.

::: warning The tick is not the capture
`total_ms` is wall clock at the client: the core's simulation step, state build, TCP transport, the renderer's capture,
the client's decode and the sensor encode. `renderer.total_ms` is the renderer's own loop. A tick can be much larger
than its capture — M1 vehicles: tick p50 216 ms, capture p50 100.5 ms, with the core, transport and state accounting for
109 ms p50 / 173 ms p95. Subtract before blaming a renderer.
:::

### The renderer's timing block, per backend

The object in `row["renderer"]` is whatever the attached renderer sent. The shapes are not the same, and a dashboard
must not assume they are.

| Omniverse (`capture.py`) | Unreal 5 (`ValdradaCapture.cpp`) | Browser page |
|---|---|---|
| `step_ms`, `read_ms`, `read_ms_by` (`rgb`, `depth`, `semantic`, `instance`), `convert_ms`, `total_ms` | `render_ms`, `readback_ms`, `convert_ms`, `depth_ms`, `semantic_ms`, `rgb_ms`, `total_ms` | `switch`, `rgb_ms`, `labels_ms`, `encode_send_ms` |
| `subframes`, `first`, `renders`, `cut`, `warm_frames`, `warm_steps`, `burst`, `render_mode` | `renders`, `exposure_ev`, `instance_ms`, `instance_px`, `instance_unknown_px` | — |
| `pose_ms`, `prepare_ms`, `warm_ms`, `fov_y_deg`, `aspect`, `focal_mm`, `near`, `far` | `albedo_ms`, `normal_ms` (served, not announced) | — |
| RGB: `rgb_ms`, `render_ms`, `readback_ms`; planes: `depth_ms`, `semantic_ms`, `albedo_ms`, `normal_ms` | — | — |
| instance: `instance_ms`, `labels_ms`, `instance_map_rebuilds`, `instance_px`, `instance_unknown_px`, `instance_map_stale` | — | — |
| path trace: `spp`, `spp_rendered`, `spp_per_frame`, `pt_frames`, `denoise`, `pt_ms`, `pt_step_ms`, `pt_read_ms` | — | — |
| tiled: `tiled`, `tiles`, `tile_size` | — | — |
| exposure: `exposure_ev`, `exposure_camera_ev`, `exposure_preset`, `exposure_mode`, `exposure_compensation`, `exposure_cut`, `exposure_warm_passes`, `exposure_apply_ms`, `exposure_path`, `exposure_median`, `exposure_meter_ms`, `exposure_samples`, `exposure_next_ev` | `exposure_ev` | — |
| environment: `env_look_applied`, `env_look_unsupported`, `env_fog_opacity_600m`, `night_light_ms` | — | — |
| debug: `depth_stale` (`VALDADA_DEBUG_STALE_DEPTH=1`) | — | — |
| `ground_ms`, `ground_px` (added by the core's fill) | — | — |

The Omniverse list is complete for one capture: a field appears only when the output that produces it was asked for,
so an RGB-only capture carries `render_ms`/`readback_ms`/`rgb_ms` but no `depth_ms` or `semantic_ms`, and only a tiled
capture carries `tiled`/`tiles`/`tile_size`. A tiled capture has its own message: no `read_ms_by`, warm, cut, exposure or
look fields, but it does carry `night_light_ms`. `total_ms` is always there. `renders` counts every frame the capture drew,
warm frames and path-tracer frames included; `warm_ms` is the time spent on them. `read_ms_by` values are per-annotator
reads for that capture (`rgb`, `depth`, `semantic`, and `instance` when the label path used the instance annotator). Since M3 the same block carries the exposure state: `exposure_ev` is
the metered term plus compensation (excluding the preset base, Unreal's semantics), `exposure_camera_ev` is the total
applied EV, `exposure_median` and `exposure_samples` describe the meter, and `exposure_meter_ms` times the histogram
and median separately. `exposure_cut` and `exposure_warm_passes` appear on a camera cut. `first: true` marks the first
capture on a newly created render product; its cost is not steady state. The core adds `ground_ms` and `ground_px` to
the renderer's object when it runs the ground-class fill, so a timing object can carry a field the renderer never sent.

The browser page is not a protocol renderer: its fields sit on the group row itself (`switch`, `rgb_ms`, `labels_ms`,
`encode_send_ms`), and `render_ms`/`renderer` appear only when a protocol renderer (Unreal or Omniverse) is attached.

![The M1 check's projected-box frame, with the taxi's projected centre marked](/img/feat/diagnostics-projected.jpg)

*A real debug frame written by `check_m1.py` (`out/spikes/m1/rgb_projected.png`). The camera is 25 m up and 25 m
behind the taxi's spawn, pitched −45° and looking at it; the white cross marks the projected centre of the driven
taxi's box, the point the depth-geometry check samples, and the red circle marks the blob centroid it is compared with.
This is how the timing numbers are tied to pixels: the check projects the API box into the image and compares the depth
plane there. Look at the crosshair, not at the whole frame — it is an assertion overlay, not a HUD.*

### The logs

| Surface | Where it goes | Prefix and lines to look for |
|---|---|---|
| Python client | Your process, from exceptions | `SpatialTwinError.code`, `TimeoutError`, `ConnectionClosed`; `World.last_tick` |
| Headless core | stdout; append to a file with `--log FILE` | `[core-api] listening on …`, `world ready in …`, `renderer #N: <kind> <version> (<outputs>; tier <tier>)`, `renderer #N (<kind>) detached`, `client #N connected/disconnected`; warnings `[api] sensor …: <code>: <message>` |
| Electron server | stdout / `--log`; page console messages under `page:` | `[valdrada] listening on …`, `world ready in … s (api …); N queued request(s)`, `client #N …`, `ERROR cannot listen on …`, `ERROR renderer gone: …` |
| Omniverse renderer | The container's stdout; checks redirect it to `renderer.log` | `[m0]` prefix: `m1capture … total_ms= … step= … read= … convert= …`, `m1state … ms= … pose_write= …`, `m1sem …`, `capture : FIRST …`, `capture : … failed (…); re-stepping (n/3)`, `renderer : stopped …` |
| Unreal renderer | `logs/renderer.out` and, in a Development build, `logs/renderer.log`; `--log-dir` changes the folder | The Unreal output log; the check-style timing fields arrive in the API, not as a fixed text line |
| Kit command channel | `<VALDRADA_CMD>.log` | `ok <mtime>` or a Python traceback |
| Checks | stdout, plus `out/spikes/<run>/{core,renderer}.log` | `[PASS]` / `[FAIL]` per check, a summary block, `RESULT: all N checks passed` or `RESULT: k of N checks FAILED` |

The `[m0]` prefix is the Omniverse host's fixed log prefix (`kit_host.py` `_log`), not the milestone name of the run.
The `[core-api]` prefix is likewise fixed; the `--log` file adds an ISO timestamp in front of each line.

A real core log (`out/spikes/m1/core.log`, the M1 vehicle run):

```text
[core-api] listening on 127.0.0.1:2012
[core-api] world: 17 tiles round (1024.1, -2939.4) in 6.5 s; 23 vehicle kinds, 86 walker variants
[core-api] client #1 connected from 127.0.0.1:58388
[core-api] ready: bridge.js API 0.1.0 on the headless core (seed 1, day, 1280x720)
[core-api] world ready in 7.8 s
[core-api] renderer #2: omniverse valdrada_omni 0.1.0 (rgb, depth, semantic; tier high)
[core-api] client #1 disconnected
[core-api] renderer #2 (omniverse) detached
[core-api] stopping
```

That run announced three outputs; the current M2 renderer announces `rgb, semantic, instance, depth, labels`. The
renderer line is the first thing to read when a sensor fails: it is the set the core will route captures against.

A real renderer log excerpt (`out/spikes/m1/renderer.log`):

```text
[m0] m1capture frame=95 capture=95 total_ms=155.5 cull_ms=1.19 step=133.8 read=4.9 convert=10.6 ground_ms=None subframes=1 drawn=22 culled=447 changed=0 tris=1273629
[m0] m1state states=170 frame=95 ms=7.09 moved=8 pool_ms=7.08 bytes=588 pose_gather=2.88 pose_filter=0.41 pose_write=2.06 …
[m0] capture    : FIRST 1 frame=1 1280x720 6952 ms (step 6930, read 7, convert 10)
[m0] signal 15: stopping
[m0] renderer   : stopped, 0 waiting capture(s) answered renderer_exiting; hello 1  load 2  state 172  capture 98  result 98  error 0  exiting 0
```

`…` marks an omission. The `m1capture` line is one capture's breakdown; `m1state` is the pose-write pass inside it;
the `FIRST` line is the warm-up capture and must not be read as steady state. The final line is the shutdown tally: if
`error` is non-zero, a capture failed.

![The Isaac Sim GUI in viewing mode, with its viewport statistics overlay](/img/feat/diagnostics-kit-gui.jpg)

*The host's Isaac Sim 4.5 GUI with the exported `scene.usda` and the Stage panel's tile hierarchy. The overlay reads
FPS 54.26 and frame time 18.43 ms. That frame time is the editor's own loop, not the headless renderer's capture and
not `world.tick`; use it to tell “Kit is sluggish” from “the API path is slow”, never as a substitute for the timing
block. The screenshot is from the host, not from a client capture.*

### The checks as health probes

The `check_*.py` scripts are the acceptance tests and the fastest way to answer “is this build healthy?”. Each starts
its own core (and, for the Kit checks, its own container), refuses a busy port, drives the real Python API, and prints
one `[PASS]`/`[FAIL]` line per assertion followed by a summary. Exit code 0 means every check passed.

| Script | What it proves | Default port | Ticks | Logs |
|---|---|---:|---:|---|
| `check_m0.py` | Link, load, `world.wait_until_loaded`, and rgb + depth + semantic at 1280 × 720 | 2012 | 100 | `out/spikes/m0/` |
| `check_m1.py` | Vehicles: frame contract, depth geometry, pool invariants, no stale paint, wheel read-back, tick and write budgets | 2012 | 200 + 20 warm-up | `out/spikes/m1/` |
| `check_m1_walkers.py` | 150 ambient walkers + one API walker: projection, depth, leak, GPU and RSS | 2013 | 220 + 20 warm-up | `out/spikes/m1_walkers/` |
| `check_m2.py` | Instance and label outputs: row area/bbox/pose, plane codes, IoU, determinism, the three tutorials, and the cost delta | 2080 | 8 measured + 6 warm-up, 8 baseline | `out/spikes/m2_labels/` |
| `check_m3.py` | Environment: four presets, ordering and key, exposure convergence/±1 EV/manual/two cameras, rain undrawn, domes and preset switch, window/lamp/beam A/B, meter and switch cost, night readability | 2220 | 12 measured + 10 warm-up per preset | `out/spikes/m3/`, `out/spikes/m3_env/` |
| `check_outputs_host.py` | Host-only (no Kit, no GPU): capture request fields, camera validation and `bad_request`, `depth_max`/sky rule, guide encodings, warm-frame arithmetic and the spp split, GPU headroom, tiled stitching, and `render_mode` forwarding through the real core | — | one scripted run | stdout |
| `check_outputs_parity.py` | Kit: outputs and error codes, guides, depth/sky numbers, warm frames, the path-tracer spp ladder and denoise, the size ladder and 8192 tiling with seam checks; exits 0 only when every check passes | 2350 (proxy on 2351) | per section | `out/spikes/outputs_parity/` |
| `check_ops_host.py` | Host-only: the four tier tables and their readback, `--quality`/`--gpu`/`--quality-flag`, `render.loaded` pending/resident/compiling, and two renderers' tier routing and `serving()` | — | one scripted run | stdout |
| `check_env_host.py` | Host-only (usd-core + stub `carb`): Unreal-unit sun, replay look precedence, `film.Expo`, no-op detection, moon and dome scalar, stable lamp slots, beam origin | — | 24 checks | stdout |
| `check_step0.py` | First-capture and depth-lag behaviour, with a negative control that serves the previous depth | 2060 | 8 warm-up, 6 teleports | `out/spikes/step0/` |
| `check_against_core.py` | Transport and state half against the real core with stub captures; no Kit | 2012 | one scripted run | temporary files |
| `check_ground_classes.py` | The core's ground fill against the real core; no Kit, no GPU | 2012 | one scripted run | temporary files |
| `check_unsupported_outputs.py` | `needs_renderer` for an output the renderer does not serve; no hang, no silent frame | 2012 | one scripted run | temporary files |
| `check_pools_host.py`, `check_walkers_pool_host.py` | Vehicle and walker pools against the real core on a host `usd-core` stage | 2014 / 2016 | 200 / 100 | stdout |

A check's summary is itself a diagnostic document. `check_m1.py` prints the tick p50/p95, the capture split (cull,
step, read, convert), the core/transport residual, the state-block size, the pool-write p50/p95 against the 10 ms bar,
the drawn/culled counts, the depth-check rate and the blob-centroid spread. When a milestone regresses, the failing
line names the measurement and the bar it missed.

### Error codes and where they surface

| Code | Raised by | Where you see it |
|---|---|---|
| `needs_renderer` | Core, when no attached renderer serves a group's outputs | `world.tick()` raises by default; the sensor's row in `last_tick["timing"]["sensors"]`; the async loop logs it |
| `renderer_timeout` | Core, no `render.result` within the capture budget | Sensor row; one `[api] sensor …` warning per 5 s; not raised unless `raise_on_sensor_error=True` |
| `renderer_exiting` | Renderer shutting down while a capture is pending | Sensor row; renderer's shutdown tally |
| `renderer_gone` | Renderer disconnected with a capture pending, or between two sensor groups of one tick (the unsent groups report it too) | Sensor row; core's `renderer #N detached` line |
| `unsupported_output` | Renderer, when asked for an output it cannot serve | Becomes `needs_renderer` in the Python API |
| `bad_request` | Renderer, when the capture is malformed (no camera, a bad `pos`/`quat`/`fov`/near/far; Omniverse also for `rgb` on a tiled capture) | Sensor row with the message; not raised by `World.tick()` by default |
| `internal` | Either side, an unexpected exception | Sensor row; the message is the exception text |
| `server_closing` | Electron server, window gone | Request error frame |
| `TimeoutError` | Python client, no answer in the call's timeout | The exception, with `"<method>: no answer … within N s"` |
| `ConnectionClosed` | Python client, reader thread ended | `code == 'connection_closed'` |

In synchronous mode, `needs_renderer` is deliberately left to the exception: the tick raises it because it is a
deterministic capability gap, not a transient failure. In asynchronous mode there is no `tick()` to raise, so every
failure — including `needs_renderer` — is logged by the core (one line per failure per 5 s) and the sensor retries after
its `sensor_tick`, or after 1 s when that is 0.

## Notable options

### Reading one tick

Take the M1 vehicle run. `world.tick` p50 is 216 ms and the capture p50 is 100.5 ms. The capture splits into step 79.4,
cull 1.5, read 4.2, convert 9.1 and 6.3 ms of capture overhead not attributed to those four phases. The check's summary
puts the core/transport/state residual at 109 ms p50 / 173 ms p95; the rest of the tick is the client's decode and
sensor encode plus bookkeeping.

What the split tells you:

- **Step dominates (`step_ms`).** The renderer is the cost: resolution, subframes, anti-aliasing, DLSS, the number of
  drawn actors. The capture row is where to look, not the core.
- **Read or convert dominates.** The renderer drew quickly but the readback or plane conversion is the cost. Omniverse
  `read_ms_by` separates rgb, depth, semantic and instance; `convert_ms` covers the class/depth/instance conversion.
- **Capture is small but the tick is large.** The core, state build or transport is the cost. Check the state block
  size in `m1state` (`bytes=`), the render radius, and the number of live actors.
- **One sensor group is much slower than another.** A camera switch (`switch: true`) or a second render product costs
  an extra frame; Omniverse recreates a product when the capture size changes, with a warm-up.

### Telling a renderer problem from a core problem

1. Read the sensor row's `render_ms` and `renderer.total_ms`. If they agree, the time is inside the renderer.
2. Read the renderer's own breakdown. Omniverse: `step_ms` vs `read_ms` vs `convert_ms`. Unreal: `render_ms` vs
   `readback_ms` vs `convert_ms` vs `depth_ms`/`semantic_ms`/`instance_ms`.
3. If `render_ms` is large but `renderer.total_ms` is small, the time is in the core's request path or the socket.
4. If the row is a failure, read `error`, then `outputs` and `available`: the renderer announced a different set from
   the one the sensor needs. The core's `renderer #N: … (outputs; tier)` line is the announced set.

### Timeouts and the capture budget

The core waits `VALDRADA_CAPTURE_TIMEOUT_MS` (default 180,000 ms) for a `render.result`; a path-traced capture adds
`spp × 1000` ms. On expiry the row is `renderer_timeout` and the renderer is not killed. A hung Kit process is a
different diagnosis: read the tail of `renderer.log` and see [How to fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes).

## Other ways to get the same numbers

**Python API.** The timing block is part of the tick answer; no extra call, no flag.

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
world.tick()

timing = world.last_tick["timing"]
print("step", timing["step_ms"], "total", timing["total_ms"])
for row in timing["sensors"]:
    if "error" in row:
        print("failed", row["sensors"], row["error"], row["outputs"], row["available"])
    else:
        print("group", row["sensors"], row.get("render_ms"), row.get("renderer"))
```

Raise on every capture failure, not only `needs_renderer`:

```python
world.tick(raise_on_sensor_error=True)
```

**Wire protocol.** `world.tick` returns `{frame, timestamp, timing}`, so a raw client reads the same object without a
second request. The shape is in [Wire protocol](/reference/wire-protocol).

**Command line.** `--log` writes timestamped lines to a file; `--verbose` adds one line per API method. Both exist on
the Electron server and the headless core.

```bash
node tools/core/serve.mjs --port 2000 --seed 1 --idle-fps 0 --verbose --log /tmp/core.log
```

**Environment.** The core's capture budget is an environment variable, read when `core/api/render.mjs` is imported:

```bash
VALDRADA_CAPTURE_TIMEOUT_MS=60000 node tools/core/serve.mjs --port 2000
```

**Checks.** Run the acceptance check that matches the claim you are testing; each is a probe with a machine-checkable
pass line:

```bash
python tools/usd/omniverse/valdrada_omni/check_m1.py --port 2012 --ticks 200 --warmup 20 --write-budget-ms 10
```

## Debugging

| Symptom | First look | Likely cause |
|---|---|---|
| Tick is slow, capture is most of it | Capture row: step vs read vs convert | Renderer settings or drawn actor count |
| Tick is slow, capture is small | `m1state` `bytes=`; live actor count; render radius | Core state build or transport |
| A sensor row is missing | The sensor's `sensor_tick` and `listening` state | The sensor was not due, or was never started |
| `needs_renderer` on an RGB camera | `renderer #N: … (outputs; tier)` | No renderer attached, or it does not announce `rgb` |
| `needs_renderer` only for instance or labels | Same line, plus `--label-source` | An older renderer build that does not announce the outputs |
| `renderer_timeout` | Tail of `renderer.log`; last `m1capture` line | Kit stalled, a cold shader/PSO compile, or a lost capture |
| First tick is seconds long | `first: true` / `FIRST` line; warm-up ticks | First-sight prim creation, Fabric attach, PSO/MDL compile |
| Semantic frame is empty | Kit log for a uid-budget overflow | The stage's semantic-instance cap; see [Fix empty semantic captures](/how-to/fix-empty-semantic-captures) |
| Depth looks one capture late | `depth.frame` vs `sem.frame`; `check_step0.py --negative-control` | A known S4 observation; the negative control proves the checker can see a lag |
| Instance capture doubled the time | `step_ms` vs `instance_ms` + `labels_ms`; M2 `+125 ms (true p95)` | The instance AOV pass (+78 ms step), not the readout |
| Electron server never answers | `[valdrada] world ready` and `page:` lines | The page did not finish loading, or the window is gone (`server_closing`) |
| `ERROR cannot listen` and exit 2 | Port in use | Choose another port; see [Fix port and uv errors](/how-to/fix-port-and-uv-errors) |

The single most misleading reading is a p95 from one scene compared with a p50 from another. The M1 vehicle p95 of
334 ms was accepted by the owner; the walker run's 185.8 ms p95 is a different scene, camera and actor mix. Quote the
condition with the number, or do not compare.

## Limits and availability

| Surface | Browser (Electron) | Unreal 5 | Omniverse |
|---|---|---|---|
| `last_tick.timing` | Yes, in-process sensor rows | Yes, renderer rows from the plugin | Yes, renderer rows from `capture.py` |
| Renderer self-timing | Page capture timings (`rgb_ms`, `labels_ms`, `encode_send_ms`) | `depth_ms`, `render_ms`, `readback_ms`, `convert_ms`, `*_ms`, `renders`, `exposure_ev`, `total_ms` | `step_ms`, `read_ms`, `read_ms_by`, `convert_ms`, `subframes`, `first`, `renders`, `cut`, `warm_frames`, `warm_steps`, `burst`, `render_mode`, instance/label costs, the path-tracer fields (`spp`, `spp_rendered`, `pt_*`, `denoise`), `tiled`/`tiles`/`tile_size`, the exposure fields (`exposure_ev`, `exposure_camera_ev`, `exposure_median`, `exposure_meter_ms`, …) and the look fields (`env_look_applied`, `env_look_unsupported`, `env_fog_opacity_600m`, `night_light_ms`) |
| Core log | `[core-api]` | `[core-api]` (the same core) | `[core-api]` (the same core) |
| Renderer log | Page console under `page:` | `logs/renderer.out`, plus `renderer.log` in a Development build | Container stdout / `renderer.log` |
| Kit command channel | — | — | Viewing mode only (`load_scene.py`); not the headless renderer |
| Acceptance checks | No live-sensor acceptance script; `tools/core/boot_check.mjs` checks a world boot | No M-series acceptance script; `ue_client/packaging/smoke_test.py` is a launch smoke test | `check_m0`–`check_m3`, `check_step0`, `check_outputs_host`, `check_outputs_parity`, `check_ops_host`, host checks |
| Per-plane split | Yes, page passes | Yes (`rgb_ms`, `semantic_ms`, `albedo_ms`, `normal_ms`) | Yes (`read_ms_by`, per-plane `*_ms`), plus per-capture exposure, path-trace, tiling and look fields |

### Default conditions

| Condition | Default | Notes |
|---|---|---|
| Renderer capture budget | 180 s (`VALDRADA_CAPTURE_TIMEOUT_MS`) | Path trace adds `spp × 1000` ms |
| Sensor warning throttle | One line per failure per 5 s | `bridge.js` `warnSensorErrors` |
| `world.tick` wait | Client timeout | Pass `seconds=` to bound it; `None` uses the client timeout |
| `raise_on_sensor_error` | Off | Only `needs_renderer` raises by default |
| Check tick window | 100 / 200 / 220 / 8 + baseline | `check_m0`, `check_m1`, `check_m1_walkers`, `check_m2` |
| Check warm-up | 0 / 20 / 20 / 6 | `check_m2` has 6 warm-up ticks after adding the instance sensors |
| Tick p95 bar (M1) | 250 ms | Failed at 334 ms; owner-accepted on 2026-12-04 |
| Pool-write bar (M1) | 10 ms p50 | `--write-budget-ms` |
| Quality tier | `high` | `--quality` on `kit_host.py`; announced in the hello |
| Capture size | 1–8192 per axis | A side above 4096 is tiled; the hello declares 3840 × 2160 |
| First capture on a new product | 1.26 s measured | Warm-up step; not steady state |
| First tick, 150 walkers | 15.5 s measured | First-sight prim creation and Fabric attaches |
| Cold PSO/MDL cache | ~13 min | `README_M0`; one-time shader compile |
| Log file | stdout only | `--log FILE` appends timestamped lines |
| Verbose | Off | One line per API method |

### Warnings

- **The numbers are not a league table.** Scenes, cameras and actor mixes differ between runs. A 184 ms walker tick and
  a 216 ms vehicle tick are not evidence that walkers are faster in general.
- **The three timing blocks have different meanings.** `render_ms` in a sensor row is the core's round trip;
  `renderer.total_ms` is the renderer's loop; `total_ms` at the top is the client's tick. Do not add them as if they
  partition the same interval.
- **First captures lie.** A new render product, a camera cut or a cold cache can cost seconds. The `first` flag and the
  `FIRST` log line mark them.
- **Instance and labels are not free.** On Omniverse the M2 capture is 208.3 ms p50 against 92.2 ms without them
  (+125 ms (true p95)), and the instance AOV pass is most of it.
- **The Unreal timing shape is not documented as a stable text log here.** The fields are asserted in the plugin and
  arrive through the API; log line formats are the Unreal output log's, not a Valdrada contract.

## Related

- [Errors](/reference/errors) for the stable codes and which of them raise.
- [Render protocol](/reference/render-protocol) for `render.result` and the timing field.
- [Measurements](/reference/measurements) for the measured tables behind the figures.
- [Wire protocol](/reference/wire-protocol) for the tick answer and sensor events.
- [How to run the Omniverse checks](/how-to/run-omniverse-checks) for the scripts in context.
- [Tick and time](/explanation/tick-and-time) for why a tick is the clock's unit.
- [Configuration: flags and environment](/features/configuration) for how those flags and their environment fallbacks are read, with the reference tables in [Command lines and environment](/reference/cli-and-env).
