---
title: Synchronous mode and ticks
kind: feature
---

# Synchronous mode and ticks

In synchronous mode (the default) the world does not move until your script calls `World.tick()`. One tick advances the
simulation by `fixed_delta_seconds` (0.05 s by default), asks the renderer for every camera that is due, and returns
after those frames have reached your callbacks; `World.last_tick` keeps the reply, including where the milliseconds
went. In asynchronous mode the core steps on real elapsed time and `tick()` is refused.

```mermaid
sequenceDiagram
  participant P as Python script
  participant C as core
  participant R as renderer
  P->>C: world.tick
  Note over C: pick the sensors due at simTime + dt
  C->>C: step dt: load tiles, traffic, pedestrians, follow camera, attached cameras
  C->>R: render.state (frame N-1, poses after the step)
  Note over C: frame = N, simTime += dt
  C->>R: render.capture (frame N), one per camera group
  R-->>C: render.result (planes)
  C-->>P: sensor events (frame N) to the callbacks
  C-->>P: reply {frame N, timestamp, timing}
```

## Calls and settings

| Call | What it does |
|---|---|
| `WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)` | two fields; 0.05 s is 20 ticks per simulated second. The constructor does not validate |
| `World.get_settings()` | the two values in force |
| `World.apply_settings(settings)` | sends both fields, returns the frame at which they took effect. The server clamps the step to 0.001–0.5 s. Switching synchronous mode off starts the asynchronous loop and switching it on stops it. The wire method also accepts `idle_nap_ms`; `WorldSettings` does not |
| `World.tick(seconds=None, raise_on_sensor_error=False)` | synchronous mode only (`not_synchronous` otherwise). Returns the new frame number. `seconds` is the timeout of this call, not a step size; the default is the client's timeout (120 s) |
| `World.last_tick` | the last reply, `{frame, timestamp, timing}`; kept even when `tick()` raised |
| `World.wait_until_loaded(timeout=180.0)` | runs `dt = 0` frames until everything around the spectator is loaded; simulation time and the frame counter do not move |

`timestamp` is simulated seconds. `timing` is `{step_ms, sensors: [...], total_ms}`:

| Field | Meaning |
|---|---|
| `step_ms` | the core's step, from the start of the tick to the end of the simulation step (includes tile loading) |
| `sensors[i]` for a served group | `sensors` (ids), `switch`, `render_ms` (the whole capture round trip), `renderer` (the renderer's own breakdown, for Omniverse `step_ms`, `read_ms`, `convert_ms`, `depth_ms`, `semantic_ms`, `instance_ms`, `ground_ms`, `subframes`), `total_ms` |
| `sensors[i]` for a failed group | `sensors`, `type_id`, `error`, `outputs`, `available`, `message` |
| `total_ms` | the whole tick |

## Order inside a tick

`tick()` in `sim/api/bridge.js` and `step()` in `core/sim/world.mjs`:

1. Refuse with `not_synchronous` if the world is asynchronous.
2. `dt` = the wire's `dt` if sent (the Python wrapper never sends it), else `fixed_delta_seconds`.
3. Update the view and list the sensors due at `simTime + dt`: a sensor is due when `t − lastT ≥ sensor_tick`.
4. Run one core step: clock, manual vehicle control, spectator position, tiles around the spectator (awaited, so the
   step never runs on a half-loaded area), traffic, pedestrians, manual walker placement, the follow camera,
   attached cameras, the take sample, then `render.state` to every renderer.
5. Increment `frame` and `simTime += dt`.
6. For each group of due cameras (same parent, offset, `fov` and size) send `render.capture` and wait for
   `render.result`; the group of the primary camera goes first. Deliver the sensor events.
7. Reply with `{frame, timestamp, timing}`.

Frame labels follow from the order: `render.state` leaves in step 4, before the increment, so it carries `N − 1` and
the timestamp before the step, but its poses are the post-step poses. The capture request, the sensor events and the
reply carry `N`. Do not subtract one from a capture.

![One frame returned by a tick](/img/feat/synchronous-mode-and-ticks-frame.jpg)

*An RGB frame delivered by one tick (`tools/usd/omniverse/valdrada_omni/tutorial_frame.py`, core and Omniverse renderer on
port 2030). The tick returned after this image and its semantic plane for the same frame were in hand.*

## Failures during a tick

| Code | When | Does `tick()` raise? |
|---|---|---|
| `needs_renderer` | a renderer is attached but does not serve an output a camera needs, or the renderer detached while a sensor was listening. With no renderer attached, `listen()` itself raises it, so no tick reaches this state | yes, always. Served sensors have already delivered their frames |
| `renderer_timeout` | no `render.result` within 180 s (`VALDRADA_CAPTURE_TIMEOUT_MS`; a path-traced capture adds `spp × 1000` ms) | only with `raise_on_sensor_error=True` |
| `renderer_gone`, `renderer_exiting`, `internal` | the renderer disconnected, was shutting down, or failed | only with `raise_on_sensor_error=True` |

The transient failures stay in `last_tick["timing"]["sensors"]` and the core logs one warning per sensor and code every
5 s. In synchronous mode the next tick tries again. A heavy capture can exceed the client's 120 s call timeout before the
core's 180 s one: use `client.set_timeout(...)` or `tick(seconds=...)`.

## Cost of a tick

![Tick cost of 24 synchronous ticks on the headless core](/img/feat/synchronous-mode-and-ticks-core.png)

*`step_ms` of 24 ticks at `dt = 0.05` on `tools/core/serve.mjs --port 2130 --seed 1`, day, no renderer attached
(probe script `timing.py`). Steady state 6–11 ms (median 9.0 ms, p95 12.2 ms); one 1,077.9 ms tick at frame 19 while the
world was still settling. Simulation time advanced exactly 0.05 s on it.*

With a renderer attached, the capture dominates:

![Capture-tick budget by view](/img/feat/synchronous-mode-and-ticks-capture.png)

*Six views on Omniverse Kit at 1280 × 720 (2026-12-05 showcase run): core step 4.8–19.5 ms, one sensor group 355 ms to
5.9 s. The dark inner bar is the core's ground fill inside `render_ms`; it grew with camera height, from 4 ms at the
25 m oblique view to 5.7 s at the 55 m aerial view.*

A high semantic camera can therefore exceed any synchronous budget even when the step is cheap. The fill's bench numbers
are in [Ground classes](/features/ground-classes); published tick budgets are in
[Measurements](/reference/measurements).

## Synchronous and asynchronous

| | Synchronous | Asynchronous |
|---|---|---|
| Who advances time | your `tick()` calls, `fixed_delta_seconds` each | the core, on real elapsed time, at most 0.1 s per frame (16 ms loop) |
| `tick()` | allowed | `not_synchronous` |
| Sensor due at | `simTime + dt` | `simTime` |
| A failed capture | reported in the tick; next tick retries | the sensor waits `max(sensor_tick, 1)` s, then retries; the core logs it |
| Reproducible | yes (below) | no |

Use asynchronous mode only for watching. Switch with `world.apply_settings(WorldSettings(False, 0.05))`.

`wait_until_loaded` (`bridge.js`, `world.wait_until_loaded`) runs `dt = 0` frames. It returns `loaded: true` after 10
consecutive frames in which the tile streamer is idle, the number of loaded tiles is unchanged, and every attached
renderer reports its load set in with `pending: 0`. The reply is `{loaded, seconds, tiles, macro}`; on timeout it is
`{loaded: false, seconds}`. The Python default timeout is 180 s; a raw wire call defaults to 120 s. Call it before a timed
loop and after moving the spectator far.

## Reproducing a run

The same seed (`--seed`), tiles, `fixed_delta_seconds` and call sequence give the same simulation state, because the
random stream is seeded and tiles load inside the step. Spawning draws from the stream, so a different spawn order is a
different run. Labels and depth are stable between runs; RGB pixels are not, because the renderer's sampling is random.

## Python and wire

```python
from spatialtwin import WorldSettings

settings = world.get_settings()
world.apply_settings(WorldSettings(True, 0.1))   # 0.1 s per tick
frame = world.tick()                             # one step, waits for due sensors
timing = world.last_tick["timing"]               # step_ms, sensors[], total_ms
```

| Method | Params | Returns |
|---|---|---|
| `world.get_settings` | none | `{synchronous_mode, fixed_delta_seconds, max_substep, idle_nap_ms}` |
| `world.apply_settings` | `synchronous_mode?`, `fixed_delta_seconds?`, `idle_nap_ms?` | the settings plus `frame` |
| `world.tick` | `dt?` | `{frame, timestamp, timing}` |
| `world.wait_until_loaded` | `timeout?` | `{loaded, seconds, tiles, macro}` |

Command line: `serve.mjs --idle-fps N` steps `dt = 0` frames N times per second between ticks (they stream tiles, no
simulation time passes; default 0), `--seed N` seeds the random stream (default 1). There is no `--synchronous` flag; each
world starts synchronous. See [Command lines and environment](/reference/cli-and-env).

## Debugging

| Symptom | Cause | What to do |
|---|---|---|
| a tick is slow, the time is in `render_ms` | the renderer. Read the group's `renderer` block | for a semantic camera `ground_ms` is the usual cost: lower or move the camera closer, or use `--renderer-ground-labels` |
| a tick is slow, the time is in `step_ms` | tile loading or population in the step; the first ticks are slowest | `wait_until_loaded()` before a timed loop; keep the spectator near the cameras |
| `needs_renderer` | the renderer lacks an output the camera needs (or detached while the sensor was listening). With no renderer at all, `listen()` raises it | `last_tick["timing"]["sensors"]` names the group and `outputs`; `get_server_info()["renderer"]` lists what is served |
| `TimeoutError` in Python | the call timed out, not the simulation | raise `set_timeout()` or pass `tick(seconds=...)` |
| `not_synchronous` | `tick()` after `apply_settings(False)` | switch back, or use `wait_until_loaded()` |
| a camera skips ticks | `sensor_tick`: 0.5 s captures every tenth 0.05 s tick | compare `data.frame` with the tick's frame |
| frame numbers look one behind | `render.state` is labelled `N − 1` | expected; do not adjust |
| the same script gives another world | different seed, tile set or call order | spawning consumes the random stream |
| `wait_until_loaded` returns `false` | timeout expired while the renderer or the tile ring was still loading | raise the timeout on a cold start; read the core log |

## Limits

| Item | Value |
|---|---|
| Step clamp | 0.001–0.5 s (server side) |
| Python call timeout | 120 s (`Client(timeout=...)`, `set_timeout()`, `tick(seconds=...)`) |
| Core capture timeout | 180 s, `VALDRADA_CAPTURE_TIMEOUT_MS`; plus `spp × 1000` ms for path tracing |
| `sensor_tick` | 0 (every tick) |
| `raise_on_sensor_error` | `False` |
| Path-traced RGB (`render_mode="pathtrace"`) | the camera attribute is forwarded; the Omniverse capture code supports it; the other planes stay raster |

A tick's wall time is not simulated time: a tick that takes 1 s still advances `fixed_delta_seconds`.

## Related

- [Python API: client and world](/reference/python-api/client-and-world)
- [Ticks and time](/explanation/tick-and-time)
- [Render protocol](/reference/render-protocol): frame numbers in `render.state` and `render.capture`.
- [Errors](/reference/errors)
- [Diagnostics and timing](/features/diagnostics-and-timing)
- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth)
