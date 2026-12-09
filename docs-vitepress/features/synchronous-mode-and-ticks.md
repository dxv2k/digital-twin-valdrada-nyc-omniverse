---
title: Synchronous mode and ticks
kind: feature
---

# Synchronous mode and ticks

Synchronous mode is the clock of a scripted run. The world advances only when the client calls `World.tick()`, by a
fixed `fixed_delta_seconds` (0.05 s by default), and the tick does not return until every sensor that is due has
produced its data for that step. `World.last_tick` keeps the whole answer, including where the time went. Asynchronous
mode is the alternative: the core free-runs on wall time while the client does something else. Both live in
`WorldSettings`, `World.apply_settings()` and `World.tick()`; the core owns the clock, so every renderer follows the
same tick numbering.

![Tick cost of 24 synchronous ticks on the headless core](/img/feat/synchronous-mode-and-ticks-core.png)

*Produced by the page's probe (`timing.py`) against `tools/core/serve.mjs --port 2130 --seed 1`, day, with no renderer
attached: 24 ticks at `dt = 0.05`, bars are `step_ms` from `World.last_tick["timing"]`. The steady state is mostly 6–11 ms
(median 9.0 ms, p95 12.2 ms). The 1,077.9 ms bar at frame 19 is a one-off during the first simulated second, while the
boot work is still settling; the simulation time still advanced exactly 0.05 s. The flat, cheap ticks are the point: with no sensor attached a
tick is simulation work only.*

## General features

**`WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)`**
Two fields and one default: synchronous mode is on, and one tick is 0.05 s of simulated time (20 ticks per simulated
second). The constructor does not validate; `apply_settings` is where the server clamps the step to 0.001–0.5 s.

**`World.apply_settings(settings)`**
Sends both fields and returns the frame at which they took effect. Switching `synchronous_mode` off starts the
asynchronous pump; switching it on stops the pump. Each field is applied even if the other is unchanged. The wire
method also accepts `idle_nap_ms`; `WorldSettings` does not expose it.

**`World.tick(seconds=None, raise_on_sensor_error=False)`**
Requires synchronous mode, advances one fixed step, waits for every listening sensor that is due, and returns the new
frame number. `seconds` is the answer timeout for this call only; it is not the step size. The default timeout is the
client's `timeout` (120 s), not the server's capture timeout.

**`World.last_tick`**
The complete answer of the most recent `tick()`: `{frame, timestamp, timing}`. `timestamp` is simulated seconds
(`frame × fixed_delta_seconds` in a fresh run). `timing` is `{step_ms, sensors: [...], total_ms}`; a sensor group
adds `total_ms` plus the backend's fields (`switch` on the page, `render_ms` and `renderer` on a renderer
client), and a failed group adds `error`, `outputs`, `available` and `message` instead. The answer survives the exception, so a failed tick can still be diagnosed.

**`fixed_delta_seconds`**
The simulated step per tick, and therefore the sensor cadence base. Clamped to 0.001–0.5 s. A `sensor_tick` of 0.5 s
captures every tenth step at 0.05 s. Changing the step changes how much simulated time a tick buys; it does not
change wall-clock latency.

**`synchronous_mode`**
On: the world does not move between ticks. Idle frames (`wait_until_loaded`, the core's `--idle-fps`) have `dt = 0`:
they stream and dress the city without advancing simulation time. Off: the core pumps frames from real elapsed time,
capped at 0.1 s per frame, and a client cannot ask for a tick (`not_synchronous`).

**Sensor cadence (`sensor_tick`)**
A camera attribute, in simulated seconds; 0 means every tick. A sensor is due at `simTime + dt` when
`t - lastT >= sensor_tick`. In asynchronous mode a failed capture waits out its `sensor_tick` (or 1 s when it fires
every frame) before retrying; in synchronous mode the failure is reported in the tick and the next tick tries again.

**`raise_on_sensor_error`**
Default `False`: `World.tick` raises only `needs_renderer`, a deterministic capability gap. Transient capture
failures (`renderer_timeout`, `renderer_gone`, `renderer_exiting`, `internal`) stay in `last_tick["timing"]["sensors"]`
and log one throttled core warning. `True` raises for every capture failure of this client's listening sensors.
Sensors that *were* served have delivered their frames before the exception is raised.

**Frame numbering**
`tick()` increments the frame after the step, then runs due sensors, then returns. The render state sent during the
step is labelled `N − 1` because it leaves before the increment, but its poses are the step's post-step poses. The
capture request and the tick answer are labelled `N`. Subtract one from a correct capture and every pose is
mislabelled; do not do it.

**Timeouts**
`world.tick(seconds=...)` bounds the wait for the answer. Independently, the core waits up to 180 s for one
`render.result` (`VALDRADA_CAPTURE_TIMEOUT_MS`; a path-traced capture adds `spp × 1000` ms). The Python client's
default call timeout is 120 s, so a heavy capture should get an explicit `set_timeout()` or `tick(seconds=...)`.

**`World.wait_until_loaded(timeout=180.0)`**
Idle frames (`dt = 0`) until the streamer is idle, the near ring is unchanged, the dresser is empty and every
attached renderer reports `pending: 0`; returns `{loaded, seconds, tiles, macro}`, or `loaded: false` on timeout. It
does not advance simulation time, and the API frame counter does not move.

**Determinism boundary**
Same seed, tiles, `dt` and call sequence give the same simulation state. Spawning consumes the random stream, so a
different spawn order is a different run. Asynchronous mode is wall-time driven and not reproducible. Renderer RGB
is only partly reproducible; labels and depth are the stable planes.

## The tick in detail

### The sequence

![One synchronous tick, step by step](/diagrams/feat-synchronous-mode-and-ticks.svg)

*The core does the step, increments the frame and simulation clock, runs the due sensor groups, and only then answers.
The renderer receives the post-step poses under the previous frame label; its captures are stamped with the new one.
This is a labelling convention, not a pose lag.*

### What a tick costs

A tick without a renderer is simulation only (the figure above). With a renderer attached the sensor group dominates:
in the six-view 2026-12-05 showcase on Omniverse Kit at 1280 × 720 the core step stayed at 4.8–19.5 ms while one
sensor group took 355 ms–5.9 s, and the core's ground fill inside `render_ms` grew with camera height — 4 ms for the
25 m oblique view, 5.7 s for the 55 m aerial. A high semantic camera can therefore miss a synchronous budget even
when the simulation step is cheap. The published tick budgets and their conditions are in
[Measurements](/reference/measurements); [Tick and time](/explanation/tick-and-time) explains the split.

![Capture-tick budget by view](/img/feat/synchronous-mode-and-ticks-capture.png)

*The six views as a bar chart. Look at the core step in single-digit milliseconds against the sensor group's hundreds
to thousands; the inner dark bar is the core's ground-class fill inside `render_ms`.*

![One frame returned by a tick](/img/feat/synchronous-mode-and-ticks-frame.jpg)

*A real frame delivered by one tick, from `tools/usd/omniverse/valdrada_omni/tutorial_frame.py` against a core and
Omniverse client on port 2030. The tick answered only after this RGB image and its semantic plane for the same frame
were both in hand; it is sensor data, not an editor screenshot.*

### Sync versus async

`apply_settings` switches modes; a `tick()` while asynchronous raises `not_synchronous`. In asynchronous mode the core
free-runs while the script is busy, and a capture may be dropped if the renderer is late — fine for viewing, not for a
dataset. In synchronous mode a slow capture lengthens the tick; it does not skip the step. The Python recipe is in
[How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth).

Waiting for the city is the `World.wait_until_loaded(timeout=...)` call described above: `dt = 0` frames, so actors do
not move. Its Python default is 180 s and the wire default 120 s; a `loaded: false` answer means the timeout expired
while the renderer or the ring was still working.

## Other ways to reach it

### Python API

```python
from spatialtwin import WorldSettings

settings = world.get_settings()               # what is in force
world.apply_settings(WorldSettings(True, 0.1))# 0.1 s per tick, clamped to 0.001-0.5
frame = world.tick()                          # one step, waits for due sensors
timing = world.last_tick["timing"]            # step_ms, sensors[], total_ms
```

### Wire protocol

| Method | Params | Returns |
|---|---|---|
| `world.get_settings` | none | `{synchronous_mode, fixed_delta_seconds}` |
| `world.apply_settings` | `synchronous_mode?`, `fixed_delta_seconds?`, `idle_nap_ms?` | settings plus `frame` |
| `world.tick` | `dt?` | `{frame, timestamp, timing}` |
| `world.wait_until_loaded` | `timeout?` | `{loaded, seconds, tiles, macro}` |

The wire `world.tick` accepts a per-call `dt`; the Python wrapper does not send it. A client that needs a different
step from the same core can use the wire field, but the setting is the documented path. See
[the wire protocol](/reference/wire-protocol).

### Command line and environment

| Entry point | Flag / variable | Effect |
|---|---|---|
| Headless core | `--idle-fps N` | frames of `dt = 0` per second between ticks (default 0) |
| Headless core | `--seed N` | the simulation's random stream (default 1) |
| Both servers | `--res WxH` | capture size; larger images cost more per tick |
| Core/renderer | `VALDRADA_CAPTURE_TIMEOUT_MS` | capture wait, default 180000 ms |
| Electron | `--headless` | render without showing the window; the tick path is unchanged |

There is no `--synchronous` flag: synchronous mode is the default, and it is set per client over the API. See
[command lines and environment](/reference/cli-and-env).

## Debugging

**A tick is slow and the bar is in `render_ms`.** That is the renderer, not the simulation. Read the group's
`renderer` block (Omniverse reports `step_ms`, `read_ms`, `convert_ms`, `ground_ms`, `subframes`); for a semantic
camera, `ground_ms` is the usual culprit. Move the camera closer or lower, or accept the cost.

**A tick is slow and the bar is in `step_ms`.** The step includes streaming, population and actor work. The page's
core run shows a 1,077.9 ms boot outlier against a 9 ms steady state. Warm the ring with `wait_until_loaded()` before a
timed loop, and keep the spectator near the capture so new tiles do not load mid-run.

**`needs_renderer` on a tick.** A listening sensor needs an output the chosen renderer does not serve, or no
renderer is attached. The five API camera outputs (rgb, depth, semantic, instance and labels) are served on the
Omniverse client since M2, as well as on the browser and Unreal clients. A direct `render.capture` for an output
outside them (albedo or normal) still fails. The served sensors have already delivered; inspect
`last_tick["timing"]["sensors"]` for the failing group and its `outputs`.

**`TimeoutError`.** The call, not the simulation, timed out. Raise the client timeout or pass `tick(seconds=...)` for
one call. If the renderer is genuinely stuck, the core's capture timeout will eventually report `renderer_timeout`.

**`not_synchronous`.** `tick()` was called after `apply_settings(False)`. Switch synchronous mode back on, or use
`wait_until_loaded()` if you only needed frames.

**A sensor is missing a frame.** Check `sensor_tick`: a 0.5 s camera only captures every tenth 0.05 s tick. In
asynchronous mode it retries after its interval; in synchronous mode the next tick tries again. Compare
`data.frame` with the tick's frame before writing anything.

**The frame numbers look one behind.** The render state is labelled `N − 1`; the capture and the tick answer are
labelled `N`. That is the protocol, not lag. Do not adjust a capture's frame.

**The same script gives a different world.** Check the seed, the tile set and the call order; spawning consumes the
random stream. Asynchronous mode is not deterministic even with the same seed.

**`wait_until_loaded` returns `false`.** The timeout expired. A renderer may still be compiling, or the ring may be
loading; raise the timeout for a cold start. Inspect the core log and the renderer's `pending` answer.

## Limits and availability

### What is served

| Capability | Browser three.js | Unreal 5 | Omniverse |
|---|---|---|---|
| Synchronous ticks, fixed delta | yes | yes | yes |
| Asynchronous mode | yes | yes | yes |
| Sensor capture inside the tick | yes (all five cameras) | yes (all five) | yes (all five cameras, M2) |
| Per-group timing in `last_tick` | yes | yes | yes |
| Path-traced capture | API bug: `render_mode` is not forwarded | same API bug; replay-side path trace exists | no path trace |
| Tick cost | GPU/CPU-dependent | GPU-dependent | GPU-dependent; ground fill can dominate |

The clock semantics are shared because the core owns them; the latency and the available outputs are backend
properties. A tick on a renderer without a served output is still a valid tick for the sensors it could serve.

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| `synchronous_mode` | `True` | the world advances only on `tick()` |
| `fixed_delta_seconds` | `0.05` | 20 ticks per simulated second |
| Step clamp | 0.001–0.5 s | applied server-side |
| Client call timeout | 120 s | `Client(timeout=...)`, `set_timeout()`, `tick(seconds=...)` |
| Capture timeout | 180 s | `VALDRADA_CAPTURE_TIMEOUT_MS`; path trace adds `spp × 1000` ms |
| `sensor_tick` | `0.0` | every tick |
| Async pump | 16 ms, max 0.1 s/frame | wall-clock driven |
| `wait_until_loaded` timeout | 180 s (Python) / 120 s (wire) | returns `loaded: false` on expiry |
| Idle frames | off in the core | `--idle-fps 0`; `wait_until_loaded` uses `dt = 0` |
| `raise_on_sensor_error` | `False` | only `needs_renderer` raises by default |

### Warnings

::: warning A tick is not real time
A 1 s tick still advances `fixed_delta_seconds` of simulation time. Two runs with the same seed and call sequence are
deterministic; the wall clock is not an input. Do not use tick duration as a measure of simulated time.
:::

::: warning Asynchronous mode is not a dataset mode
The sequence of states depends on the machine. Use it for interactive viewing, never for a reproducible capture.
:::

::: warning `render_mode` is advertised but not forwarded
`bridge.js` puts `render_mode` in the camera library, but the API does not copy it onto the spawned sensor (the same
gap on both renderers). Do not budget a path-traced capture from Python today; see
[the sensors reference](/reference/python-api/sensors).
:::

::: warning Far semantic cameras can cost seconds
The core ground fill is inside the capture tick: measured from 72.5 ms at 3 m to 6,043 ms at 25 m and 8,305 ms at
80 m in the project's measurements. A high, distant semantic camera can miss any synchronous budget.
:::

## Where to go next

- [Python API: client and world](/reference/python-api/client-and-world) for `WorldSettings`, `tick()` and
  `last_tick`.
- [Ticks and time](/explanation/tick-and-time) for the two clocks and the frame-labelling rule.
- [The render protocol](/reference/render-protocol) for `render.state` and `render.capture` frame numbers.
- [Errors](/reference/errors) for `needs_renderer`, `not_synchronous` and the transient capture codes.
- [Diagnostics and timing](/features/diagnostics-and-timing) for the wider timing surface.
- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth) for the loop this page explains.
