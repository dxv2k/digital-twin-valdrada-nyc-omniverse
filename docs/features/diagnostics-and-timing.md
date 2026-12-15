---
title: Diagnostics and timing
kind: feature
---

# Diagnostics and timing

Every `world.tick` reply carries a `timing` object: the milliseconds the core spent on the step and on each sensor capture, and the renderer's own timing for that capture. The Python client keeps it in `World.last_tick["timing"]`. The core and the renderer each write a log, and the `check_*.py` scripts in `renderer/tests/acceptance/` assert a live run's health and print the same numbers.

```mermaid
sequenceDiagram
    participant S as your script
    participant C as core (bridge.js tick)
    participant R as renderer (kit_host.py)
    S->>C: world.tick
    Note over C: t0, advance one fixed step
    Note over C: timing.step_ms
    loop each sensor group, primary camera first
        C->>R: render.capture
        R-->>C: render.result with params.timing
        Note over C: row.render_ms (request to result), row.total_ms, row.renderer = renderer timing
        C-->>S: sensor events for the group
    end
    Note over C: timing.total_ms
    C-->>S: reply {frame, timestamp, timing}
```

![Measured breakdowns of an Omniverse capture, a tick and the M2 instance cost](/diagrams/feat-diagnostics-timing.svg)

*Milliseconds from `docs/reports/README_M1.md`, `docs/reports/README_M1_walkers.md` and `docs/reports/README_M2.md` (RTX 3090, 1280 × 720, anti-aliasing off). Left (p50): where one capture goes (the Replicator step is four-fifths of it). Middle (p50): a whole tick on each configuration. Right (p95, final M2 run): the cost of adding the instance and label outputs, +102.7 ms.*

## The tick's timing block

`World.tick()` stores the whole core reply in `World.last_tick`. The core builds `timing` in `tick()` in `sim/api/bridge.js`:

| Field | Meaning |
|---|---|
| `step_ms` | from the start of the tick until the fixed step has finished, before any sensor capture |
| `sensors` | list of rows, one per captured sensor group, or one per sensor that failed |
| `total_ms` | the whole tick on the core, sensor captures included |

`sensors` is empty when no sensor is listening. A row for a served group:

| Field | Meaning |
|---|---|
| `sensors` | ids of the sensors in the group |
| `switch` | `true` when the group is not the primary camera's group |
| `render_ms` | the core's wall clock from sending `render.capture` to receiving `render.result` (request, renderer work, reply, and the core's ground-class fill) |
| `total_ms` | the core's wall clock for the group, including building the request and sending the sensor events |
| `renderer` | the renderer's own timing object (`render.result.params.timing`) |
| `unserved` | outputs the group asked for that the chosen renderer does not serve (only present when non-empty) |

A row for a failed sensor has a different shape: `{sensors: [id], type_id, error, outputs, renderer, available, message}`. `outputs` lists the missing outputs, `renderer` is the name of the renderer chosen for the group (`null` if none), `available` is what that renderer serves, `message` is the reason. With no renderer attached, `listen()` is rejected with `needs_renderer`, so no sensor is listening and no row appears. A row with `error: "needs_renderer"` appears when a renderer is attached but lacks an output, or after the renderer detached while a sensor was listening (then `renderer` is `null` and `available` is `[]`). Codes are in [Errors](/reference/errors).

The three totals measure different intervals and do not add up: `render_ms` is the core's round trip, `renderer.total_ms` is the renderer's own capture loop, and `timing.total_ms` is the whole tick. A tick can be much longer than its capture. In the M1 vehicle run the tick p50 was 216 ms and the capture p50 100.5 ms; the core's simulation step, the state message and the transport took the other 109 ms at the median and 173 ms at p95 (`docs/reports/README_M1.md`).

## The renderer's timing block

`row["renderer"]` is the object the renderer sent. The Omniverse renderer builds it in `capture.py`; another renderer client may send fewer fields and only `total_ms` is guaranteed. A field appears only when the output that produces it was requested: an RGB-only capture has no `depth_ms`, and only a tiled capture has `tiled`/`tiles`/`tile_size`.

| Group | Fields |
|---|---|
| Capture | `step_ms`, `read_ms`, `read_ms_by` (per annotator: `rgb`, `depth`, `semantic`, `instance`), `convert_ms`, `total_ms` |
| Frames | `subframes`, `first`, `renders`, `cut`, `warm_frames`, `warm_steps`, `burst`, `render_mode` |
| Camera | `pose_ms`, `prepare_ms`, `warm_ms`, `fov_y_deg`, `aspect`, `focal_mm`, `near`, `far` |
| Per plane | `rgb_ms`, `render_ms`, `readback_ms`, `depth_ms`, `semantic_ms`, `albedo_ms`, `normal_ms` |
| Instance | `instance_ms`, `labels_ms`, `instance_map_rebuilds`, `instance_px`, `instance_unknown_px`, `instance_map_stale` |
| Path trace | `spp`, `spp_rendered`, `spp_per_frame`, `pt_frames`, `denoise`, `pt_ms`, `pt_step_ms`, `pt_read_ms` |
| Tiled | `tiled`, `tiles`, `tile_size` |
| Exposure | `exposure_ev`, `exposure_camera_ev`, `exposure_preset`, `exposure_mode`, `exposure_compensation`, `exposure_cut`, `exposure_warm_passes`, `exposure_apply_ms`, `exposure_path`, `exposure_median`, `exposure_meter_ms`, `exposure_samples`, `exposure_next_ev` |
| Environment | `env_look_applied`, `env_look_unsupported`, `env_fog_opacity_600m`, `night_light_ms` |
| Debug | `depth_stale` (only with `VALDADA_DEBUG_STALE_DEPTH=1` in the renderer's environment) |
| Added by the core | `ground_ms`, `ground_px` (the ground-class fill of the semantic plane, `core/api/render.mjs`) |

Reading the fields:

- `renders` counts every frame the capture drew: warm frames, path-tracer frames and the frame that was read. `warm_ms` is the time spent on the warm ones.
- `first: true` marks the first capture on a newly created render product; its cost is not steady state.
- `exposure_ev` is the metered term plus the compensation; `exposure_camera_ev` is the EV actually applied (preset base included). `exposure_cut` and `exposure_warm_passes` appear on a camera cut.
- A tiled capture (a side above 4096 px) reports `tiled`, `tiles`, `tile_size` and `night_light_ms`, but no `read_ms_by`, warm, cut, exposure or look fields.

## Reading one tick

The M1 vehicle run (634 vehicles and 520 walkers live, 1280 × 720, `docs/reports/README_M1.md`):

| Part | p50 ms |
|---|---:|
| `world.tick` (client) | 216 |
| capture total | 100.5 |
| of which Replicator step | 79.4 |
| of which frustum cull | 1.5 |
| of which annotator read | 4.2 |
| of which plane conversion | 9.1 |
| core step, state message, transport | 109 (p95 173) |

What each dominant term points to:

| Dominant term | Look at |
|---|---|
| `renderer.step_ms` | the renderer: resolution, `subframes`, number of drawn actors, anti-aliasing |
| `read_ms` or `convert_ms` | readback and plane conversion; `read_ms_by` splits the read per annotator |
| capture small, tick large | the core: simulation step, the `render.state` message size (`bytes=` in the renderer's `m1state` log line), number of live actors |
| one group slower than the rest | a camera switch (`switch: true`) or a second render product; the renderer creates a new product when the capture size changes and warms it |

To decide between renderer and core: compare `render_ms` with `renderer.total_ms`. If they agree, the time is inside the renderer. If `render_ms` is much larger, the time is in the core's request path or the socket.

## The logs

| Program | Where | Lines to look for |
|---|---|---|
| Core | stdout; `--log FILE` appends the same lines with an ISO timestamp | `[core-api] listening on …`, `world: N tiles round (x, z) in S s; …`, `world ready in S s`, `client #N connected`, `renderer #N: <name> <version> (<outputs>; tier <tier>)`, `renderer #N (<name>) detached`; warnings `[api] sensor <ids> (<type>): <code>: <message>` |
| Renderer | the container's stdout; the checks redirect it to `renderer.log` | prefix `[m0]`: `m1capture frame= … total_ms= … step= … read= … convert= …`, `m1state states= … ms= … pose_write= …`, `capture    : FIRST …`, `capture    : … failed (…); re-stepping (n/3)`, `renderer   : stopped …` |
| Checks | stdout, plus `out/spikes/<run>/core.log` and `renderer.log` | `[PASS]` / `[FAIL]` per assertion, a summary block, `RESULT: all N checks passed` or `RESULT: k of N checks FAILED` |
| Python client | your process | `SpatialTwinError.code`, `TimeoutError`, `ConnectionClosed`, `World.last_tick` |

`[core-api]` and `[m0]` are fixed prefixes (`core/serve.mjs`, `kit_host.py` `_log`); `[m0]` is not the milestone of the run. `--verbose` on the core adds one line per API method.

A core log from the M1 vehicle run (`out/spikes/m1/core.log`):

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

The `renderer #N` line lists the outputs the renderer announced in `render.hello`; the core routes captures against that list, so read it first when a sensor fails. That run announced three outputs; the current renderer announces `rgb, semantic, instance, depth, labels`.

A renderer log from the same run (`out/spikes/m1/renderer.log`; `…` marks an omission):

```text
[m0] m1capture frame=95 capture=95 total_ms=155.5 cull_ms=1.19 step=133.8 read=4.9 convert=10.6 ground_ms=None subframes=1 drawn=22 culled=447 changed=0 tris=1273629
[m0] m1state states=170 frame=95 ms=7.09 moved=8 pool_ms=7.08 bytes=588 pose_gather=2.88 pose_filter=0.41 pose_write=2.06 …
[m0] capture    : FIRST 1 frame=1 1280x720 6952 ms (step 6930, read 7, convert 10)
[m0] signal 15: stopping
[m0] renderer   : stopped, 0 waiting capture(s) answered renderer_exiting; hello 1  load 2  state 172  capture 98  result 98  error 0  exiting 0
```

`m1capture` is one capture's breakdown, `m1state` the pose write for one `render.state` message, `FIRST` the warm-up capture (not steady state). In the last line, a non-zero `error` count means a capture failed.

![The M1 check's projected-box frame, with the taxi's projected centre marked](/img/feat/diagnostics-projected.jpg)

*`out/spikes/m1/rgb_projected.png`, written by `check_m1.py`. The camera is 25 m up and 25 m behind the taxi, pitched −45°. The white cross is the projected centre of the taxi's API box, the point where the check samples the depth plane; the red circle is the centroid of the taxi's blob in the depth plane.*

## Errors and where they show up

| Code | Raised by | Where you see it |
|---|---|---|
| `needs_renderer` | core: `sensor.listen` with no renderer attached; or a capture where no attached renderer serves an output of the group | `listen()` raises it; `world.tick()` raises it and the sensor's row carries it |
| `unsupported_output` | renderer, for an output it cannot produce | the core turns it into `needs_renderer` |
| `renderer_timeout` | core, no `render.result` within the capture budget | sensor row; one `[api] sensor …` warning per 5 s; raised only with `raise_on_sensor_error=True` |
| `renderer_exiting` | renderer shutting down with a capture pending | sensor row; the renderer's shutdown line |
| `renderer_gone` | renderer disconnected with a capture pending, or between two groups of one tick | sensor row; the core's `renderer #N … detached` line |
| `bad_request` | renderer, malformed capture (no camera, bad `pos`/`quat`/`fov`/near/far, `rgb` on a tiled capture) | sensor row with the message |
| `internal` | either side, unexpected exception | sensor row with the exception text |
| `TimeoutError` | Python client, no answer within the call's timeout | the exception |
| `ConnectionClosed` | Python client, reader thread ended | `code == 'connection_closed'` |

In synchronous mode `World.tick()` raises only `needs_renderer` (a missing capability that retrying cannot fix) and only for sensors this client listens to. In asynchronous mode there is no `tick()`, so every failed capture, `needs_renderer` included, is logged once per 5 s and the sensor retries after `max(sensor_tick, 1)` seconds.

## Capture budget

The core waits `VALDRADA_CAPTURE_TIMEOUT_MS` (default 180000) for a `render.result`; a path-traced capture adds `spp × 1000` ms. On expiry the row is `renderer_timeout`; the renderer process is not touched. For a hung Kit process read the tail of `renderer.log` and see [How to fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes).

## The check scripts

Each script starts its own core (the Kit checks also start the renderer container), refuses a busy port, drives the Python API and prints one `[PASS]`/`[FAIL]` line per assertion. Exit code 0 means every assertion passed. Scripts and ports are in `renderer/valdrada_omni/`; [How to run the Omniverse checks](/how-to/run-omniverse-checks) explains running them.

| Script | Needs Kit and GPU | What it asserts |
|---|---|---|
| `check_m0.py` | yes | link, tile loading, `world.wait_until_loaded`, RGB + depth + semantic over 100 ticks |
| `check_m1.py` | yes | vehicles: depth geometry at the projected box, pool invariants, no stale paint, tick and pose-write budgets |
| `check_m1_walkers.py` | yes | 150 ambient walkers plus one API walker: projection, depth, GPU memory |
| `check_m2.py` | yes | instance and label outputs: row area, box and pose, plane codes, determinism, cost against the baseline |
| `check_m3.py` | yes | the four presets, exposure, rain, night emission |
| `check_outputs_parity.py` | yes | outputs and error codes, depth and sky values, warm frames, path-tracer spp ladder, tiling at 8192 px |
| `check_step0.py` | yes | first capture after spawn; depth is not one capture late (with a negative control) |
| `check_pose_change.py` | yes | labels after a camera pose change |
| `check_outputs_host.py`, `check_ops_host.py`, `check_env_host.py` | no | capture request fields and validation, flag tables and multi-renderer routing, environment application (stubbed `carb`) |
| `check_against_core.py`, `check_ground_classes.py`, `check_unsupported_outputs.py` | no | transport and state against the real core with stub captures; the core's ground fill; `needs_renderer` for an unserved output |
| `check_pools_host.py`, `check_walkers_pool_host.py` | no (needs `usd-core`) | vehicle and walker pools against the real core |
| `core/checks/boot_check.mjs` | no | the core boots a world |

A check's summary is itself a diagnostic. `check_m1.py` prints the tick p50/p95, the capture split, the core/transport residual, the pose-write p50/p95 against its 10 ms bar and the depth-check rate; a failing line names the measurement and the bar it missed.

## Other ways to get the numbers

Python:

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
        print("group", row["sensors"], row["render_ms"], row["renderer"])
```

Raise on every capture failure, not only `needs_renderer`:

```python
world.tick(raise_on_sensor_error=True)
```

Wire protocol: `world.tick` returns `{frame, timestamp, timing}` ([Wire protocol](/reference/wire-protocol)).

Core command line and environment:

```bash
VALDRADA_CAPTURE_TIMEOUT_MS=60000 node core/serve.mjs --port 2000 --seed 1 --idle-fps 0 --verbose --log /tmp/core.log
```

One check:

```bash
python renderer/tests/acceptance/check_m1.py --port 2012 --ticks 200 --warmup 20 --write-budget-ms 10
```

## Debugging

| Symptom | First look | Likely cause |
|---|---|---|
| tick slow, capture is most of it | `renderer.step_ms`, `read_ms`, `convert_ms` | renderer settings or drawn actor count |
| tick slow, capture small | `m1state` `bytes=`, live actor count | core step or `render.state` size |
| a sensor row is missing | the sensor's `sensor_tick`, `is_listening` | the sensor was not due, or `listen()` was never called |
| `needs_renderer` on an RGB camera | the `renderer #N: … (outputs; tier)` line | the renderer does not announce `rgb`, or it detached (with no renderer ever attached, `listen()` raised first) |
| `needs_renderer` only for instance or labels | same line | a renderer build that does not announce those outputs |
| `renderer_timeout` | tail of `renderer.log`, last `m1capture` line | Kit stalled, a cold shader compile, or a lost capture |
| first tick takes seconds | `first: true`, the `FIRST` log line | first-time prim creation, Fabric attach, shader compile |
| semantic frame empty | Kit log | the stage's semantic uid table overflowed; see [Fix empty semantic captures](/how-to/fix-empty-semantic-captures) |
| depth looks one capture late | `check_step0.py --negative-control` | the check serves the previous depth on purpose to prove it can see a lag |
| instance capture doubles the time | `step_ms` against `instance_ms` + `labels_ms` | the instance annotator pass (M2: capture p95 123.6 → 226.3 ms, +102.7 ms), not the readout |
| `ERROR cannot listen` and exit 2 | port in use | choose another port; see [Fix port and uv errors](/how-to/fix-port-and-uv-errors) |

Quote the conditions with every number. The M1 vehicle p95 of 334 ms and the walker run's p95 of 185.8 ms come from different scenes, cameras and actor mixes and are not comparable.

## Limits and availability

| Item | Core alone | Core + Omniverse renderer |
|---|---|---|
| `last_tick.timing` | `step_ms` and `total_ms`; `sensors` stays empty, because `listen()` is rejected with `needs_renderer` | plus one row per capture group with `renderer` |
| Core log | yes | yes |
| Renderer log | none | container stdout / `renderer.log` |
| Per-plane split | none | `read_ms_by` and the per-plane `*_ms` fields |

### Default conditions

| Condition | Default | Notes |
|---|---|---|
| Capture budget | 180 s (`VALDRADA_CAPTURE_TIMEOUT_MS`) | path trace adds `spp × 1000` ms |
| Sensor warning throttle | one line per failure per 5 s | `warnSensorErrors` in `sim/api/bridge.js` |
| `world.tick` wait | the client's timeout | `seconds=` bounds it |
| `raise_on_sensor_error` | off | only `needs_renderer` raises |
| Tick p95 bar of `check_m1.py` | 250 ms | M1 measured 334 ms; owner-accepted 2026-12-04 (`docs/reports/README_M1.md`) |
| Pose-write bar of `check_m1.py` | 10 ms p50 | `--write-budget-ms` |
| Quality tier | `high` | `--quality` on `kit_host.py`, announced in `render.hello` |
| Capture size | up to 8192 px a side | a side above 4096 is tiled; the hello declares 3840 × 2160 |
| First capture on a new product | 1.26 s measured | `docs/reports/README_M0.md` |
| First tick with 150 walkers | 15.5 s measured | `docs/reports/README_M1_walkers.md` |
| Cold shader cache | about 13 min once | `docs/reports/README_M0.md` |
| Core log file | stdout only | `--log FILE` appends |
| Core verbose | off | `--verbose`: one line per API method |

## Related

- [Errors](/reference/errors): the codes and which of them raise.
- [Render protocol](/reference/render-protocol): `render.result` and its timing field.
- [Measurements](/reference/measurements): the measured tables behind the figures.
- [Wire protocol](/reference/wire-protocol): the tick reply and sensor events.
- [How to run the Omniverse checks](/how-to/run-omniverse-checks).
- [Tick and time](/explanation/tick-and-time): what one tick does.
- [Configuration: flags and environment](/features/configuration) and [Command lines and environment](/reference/cli-and-env).
