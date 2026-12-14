---
title: Ticks and time
kind: explanation
---

# Ticks and time

Simulation time in the core is the sum of the steps it has taken. `world.tick()` makes the core take one step of `fixed_delta_seconds` (0.05 s by default), send the new poses to the renderer, ask the renderer for every sensor image that is due, and return the frame number. The wall clock decides how long a tick takes, never how far the world moves. The poses the renderer receives carry the previous frame number, for the reason given below.

## One tick

```mermaid
sequenceDiagram
  participant P as Python script
  participant B as bridge.js tick()
  participant W as world.mjs step(dt)
  participant H as render hub
  participant R as Omniverse renderer
  P->>B: world.tick
  B->>B: updateCamera, pick due sensors
  B->>W: advance(dt)
  W->>W: ENV.time += dt, move traffic and walkers
  W->>H: afterStep(dt)
  H->>R: render.load (only if it changed)
  H->>R: render.state, frame N-1
  W-->>B: step done
  B->>B: frame += 1, simTime += dt
  B->>H: capture(group), frame N (one per camera group)
  H->>R: render.capture, frame N
  R-->>H: render.result, planes and labels
  H-->>B: planes and labels
  B-->>P: sensor callbacks, then the tick answer: frame N
```

In order, with `N` the frame number the tick returns:

1. `tick()` in `sim/api/bridge.js` raises `not_synchronous` unless synchronous mode is on. It takes `dt` from `fixed_delta_seconds`. The wire method accepts a `dt` parameter; `World.tick(seconds)` in Python does not send it. `seconds` is the call timeout.
2. It updates the camera poses, then selects the sensors due at `simTime + dt` (see [Which sensors fire](#which-sensors-fire)).
3. `advance(dt)` asks for exactly one core step. `W.step(dt)` in `core/sim/world.mjs` runs: add `dt` to `ENV.time`; `preStep` (manual cars); the spectator controller; spawn and view guards; `streamer.update` (loads missing tiles to completion); `traffic.update`; `peds.update`; the post hook, which runs the bridge's `postStep` (manual walkers, attached cameras follow their parent) and then `hub.afterStep(dt)`.
4. `hub.afterStep` in `core/api/render.mjs` sends `render.load` when the load set changed and then `render.state` with the poses of this step.
5. After the step returns, the bridge increments `frame` and adds `dt` to `simTime`.
6. For each group of due sensors that share a pose, the hub sends one `render.capture` stamped `N`, and the bridge waits for `render.result`. The primary RGB camera goes first.
7. The tick returns `{frame: N, timestamp, timing}` after every sensor callback has been delivered. A tick therefore lasts as long as its slowest capture.

## The counters

| Counter | Held in | Advances | Read by |
|---|---|---|---|
| API `frame` | `bridge.js` `frame` | +1 per tick; +1 per 16 ms pump in asynchronous mode; unchanged on `dt = 0` frames | the tick answer, `render.capture`, sensor events, the `frame` label of `render.state` |
| API `timestamp` | `bridge.js` `simTime` | `+= dt` after the step | sensor events, `last_tick`, `world.get_snapshot`, due-sensor test |
| `traffic.time` | `Traffic.time` in `sim/sim/traffic.js` | `+= dt` inside `traffic.update` | the 40 s signal cycle (`sim/sim/signals.js`), the 20 s boot fill below |
| `ENV.time` | shared uniform, `W.ENV.time` | `+= dt` first thing in the step | the trains' timetable; `env.clock` in `render.state` |
| `W.frame`, `W.simTime` | `core/sim/world.mjs` | `+1` and `+= dt` on every step, including `dt = 0` | the core's own bookkeeping; the API does not use them |
| wall clock | `performance.now()` | real time | timeouts, `timing` in `last_tick`, asynchronous mode |

`ENV.time` is incremented at the start of the step and `simTime` after it. For a tick from 76.00 s to 76.05 s the `render.state` message therefore has `env.clock = 76.05` and `timestamp = 76.00`. The renderer evaluates closed-form motion at `env.clock`; sensor events and labels carry `timestamp`.

## Why `render.state` is labelled `N-1`

The hub reads the frame number and time with `clock()`, which returns the bridge's `frame` and `simTime`. `hub.afterStep` runs inside the step, before step 5 increments them. So `render.state` carries `frame = N-1` and `timestamp = (N-1) × dt`, while its poses are the ones the step just produced. `render.capture` and the tick answer are sent after the increment and carry `N`.

| Message | Sent | `frame` |
|---|---|---|
| `render.load` | inside the step | N-1 |
| `render.state` | inside the step | N-1 |
| `render.capture` | after the increment | N |
| sensor event | after the capture returns | N |
| `world.tick` answer | last | N |

The first tick after start shows it: `render.state` has `frame = 0` and the tick returns 1. A renderer draws every `render.state` it receives as it arrives and stamps its images with the `frame` of the `render.capture`. Subtracting 1 from the state's label gives no benefit; the poses are already current. `check_against_core.py` asserts `state.frame == tick frame - 1` and that the poses match the post-step poses.

## Synchronous and asynchronous mode

| | Synchronous (default) | Asynchronous |
|---|---|---|
| Set by | `WorldSettings(synchronous_mode=True)` | `synchronous_mode=False` in `world.apply_settings` |
| What steps the world | each `world.tick()`, by `fixed_delta_seconds` (clamped to 0.001 to 0.5) | a 16 ms pump adds the elapsed wall time, at most 0.1 s per frame |
| `world.tick()` | works | raises `not_synchronous` |
| Sensors | due by `simTime`, every tick that reaches `sensor_tick` | due by `simTime` on the pump; a failed capture waits `max(sensor_tick, 1 s)` before the next try |
| Same script twice | same states | different states: the steps depend on how fast the machine ran |

Use asynchronous mode for watching. A dataset needs synchronous mode.

## Which sensors fire

A listening sensor is due at time `t` when `t - lastT >= sensor_tick` (1e-6 s tolerance). `sensor_tick = 0` (the default) fires every tick. `lastT` is set to `simTime` when its capture is served, so a slow renderer delays an image but never makes the sensor skip simulation time.

![Drive-and-record tutorial frame 103: a taxi seen from 6.5 m behind and 3 m above, a van waiting at a crossing](/img/exA/tutorial-frame-103.jpg)

*Frame 000103 from `tools/usd/omniverse/valdrada_omni/tutorial_drive_record.py`: a camera attached 6.5 m behind and 3 m above a taxi, `sensor_tick = 0.5`. The file name is the tick counter, not a clock time.*

## Idle frames and waiting

A `dt = 0` frame runs `W.step(0)`: no actor moves and no time passes, but the streamer still loads tiles, the traffic model still spawns ambient cars while `traffic.time < 20` and the live count is below 75 % of the target (this fills the streets at boot), and the hub still sends `render.load` and, at most every 100 ms, `render.state`. Idle frames come from three places: `world.wait_until_loaded()`, `serve.mjs --idle-fps N` (default 0: none), and a renderer's `render.hello`, which triggers one state at once.

`world.wait_until_loaded()` runs one idle frame at a time and counts a frame as quiet when all of these hold:

- every attached renderer has answered the latest `render.load` with `render.loaded` and `pending: 0` (`hub.idle()`);
- the number of loaded tiles is the same as in the previous frame;
- the tile under the spectator is loaded (`streamer.readyUnder()`).

After 10 consecutive quiet frames it returns `{loaded: true, seconds, tiles, macro}`. At the timeout it returns `loaded: false` and does not raise. The wire default timeout is 120 s; `World.wait_until_loaded()` in Python sends 180 s.

## Capture timing

`render.capture` is waited for up to 180 s (`VALDRADA_CAPTURE_TIMEOUT_MS` changes it); after that the sensor gets `renderer_timeout`. `World.last_tick["timing"]` holds:

| Field | Meaning |
|---|---|
| `step_ms` | from the start of the tick to the end of the core step, including the wait for the step frame |
| `sensors` | one entry per sensor group in capture order, with the renderer's own timings, or an `error` entry |
| `total_ms` | the whole tick |

A group that fails adds an error entry and the tick still returns. `World.tick()` raises only for `needs_renderer` unless you pass `raise_on_sensor_error=True`.

## Reproducibility

Two synchronous runs with the same `--seed`, tiles, `fixed_delta_seconds` and call sequence produce the same states. Spawning draws from the seeded random stream, so a different call order gives a different run. Depth and labels are stable between runs; RGB is not. The full list of what is and is not reproducible is in [The simulation core](/explanation/simulation-core#reproducing-a-run).

## Related

- [The wire protocol](/reference/wire-protocol): the `world.*` fields.
- [The render protocol](/reference/render-protocol): `render.state`, `render.capture`, `render.loaded`.
- [Actor tracks](/reference/actor-tracks): the frame block inside `render.state`.
- [How to record a dataset](/how-to/record-a-dataset).
