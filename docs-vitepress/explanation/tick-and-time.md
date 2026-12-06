---
title: Ticks and time
kind: explanation
---

# Ticks and time

Time in Valdrada is not the clock on the wall. It is a sum of the steps the simulation was asked to take. That choice
is what makes a dataset reproducible and what makes a slow renderer change latency rather than the world. It also
produces the frame-number off-by-one that every new renderer client trips over at least once.

## Two clocks

The first clock is simulation time. It starts at zero and advances by `dt` for every step. A tick that takes 300 ms of
real time still advances 50 ms of simulation time if `dt` is 0.05. The Python API exposes it as `timestamp`; a take
stores it per frame; sensors stamp their events with it.

The second clock is wall time. The process uses it for asynchronous mode, timeouts and performance measurements. It is
not an input to the synchronous simulation. That is the point: a capture that is slower on one machine must not make
the actor move further.

Around those two there are derived clocks, and it helps to keep them distinct. `ENV.time` is the shader and closed-form
clock: the boats, the water, the fountains and the trains' timetable read it. `traffic.time` is the traffic model's own
sum of `dt`; the signal cycle is a function of it, not a stored state. `W.frame` is the core's frame counter, and it
counts every frame, including the `dt = 0` frames that exist only to stream. The API's `frame` is the tick counter. They
are related, but they are not the same number.

The ordering inside a step explains a detail that otherwise looks like a bug. `ENV.time` advances at the *start* of the
step; the API's `simTime` advances after the step. So a tick that steps from 76.0 to 76.05 sends a state whose
`env.clock` is 76.05 and whose `timestamp` is 76.0. The renderer evaluates closed-form motion at `env.clock`, while
labels and events are stamped at `timestamp`. Both are correct for their purpose.

![Two clocks and the frame N minus one rule](/diagrams/exA-two-clocks.svg)

*A single synchronous tick with both clocks. Notice that the state leaves the core labelled frame N−1 while carrying the
poses the step has just produced; the capture and the tick answer that follow are labelled frame N. The off-by-one is a
labelling convention, not a pose lag, and the wall clock never enters the state.*

## Synchronous mode

Synchronous mode is the default. The world advances only when the client asks for a tick. `fixed_delta_seconds` is 0.05
by default and is clamped to 0.001–0.5 by `world.apply_settings`.

A tick does a fixed sequence of work. It first checks that the world is synchronous, computes the step and the sensors
that are due at `simTime + dt`, then asks the core for exactly one frame. The core runs one frame at a time, and the
bridge holds a busy flag for the duration of the tick, so a slow capture delays the next call rather than overlapping
it. When the frame's post-step hook has run, the bridge
increments its frame and simulation time, runs the due sensors and waits for their answers, and only then returns the
tick result.

This is why a tick's latency includes rendering. A synchronous tick is not "advance the world and return"; it is
"advance the world and answer every sensor that is due before the caller can see the new frame". A dataset script can
therefore reason about one tick as one atomic observation.

The Python `World.tick(seconds=None)` argument is a call timeout, not a step override. The wire protocol can carry a
per-call `dt`, but the Python wrapper does not send it. The step is changed through `fixed_delta_seconds`; the timeout
exists for slow captures, not for changing time. This is a common source of confusion because the parameter name
suggests otherwise.

![Tutorial drive-and-record frame 000103](/img/exA/tutorial-frame-103.jpg)

*Produced by `tools/usd/omniverse/valdrada_omni/tutorial_drive_record.py` into `out/tutorial-drive-record/`, the
drive-and-record tutorial: 20 rgb frames over 191 ticks at `dt = 0.05`, with `sensor_tick = 0.5 s` so the cameras capture every tenth step. Frame `000103`: the
yellow taxi is centred, seen from 6.5 m behind and 3 m up; a dark van waits at the zebra crossing ahead and pedestrians
line the right sidewalk. Notice that the frame number is a simulation artefact, not a wall-clock time.*

![Tutorial drive-and-record frame 000193](/img/exA/tutorial-frame-193.jpg)

*The last frame of the same run, `000193`. The taxi has moved about 30 m from the first frame of the run and slowed to 0.1 m/s
as it approaches the crossing; the van and the pedestrians are still there. The 191 ticks are 9.55 s of simulation;
the recording took 114.7 s of wall time, which is exactly the distinction this page is about.*

## Asynchronous mode

Asynchronous mode is the wall-clock mode. A roughly 16 ms pump accumulates real elapsed time and asks for frames, with
each frame capped at 0.1 s. The core keeps stepping while the client does something else. Sensors fire on their own
clock, a renderer draws the newest state it holds, and a capture carries the frame at which it was taken.

This is useful for interactive viewing and for a renderer that needs to run at its own pace. It is not useful for a
dataset. The sequence of states depends on how fast the machine is, so two runs are not the same run. The simulation's
own rules are unchanged, but the sampling of those rules is not reproducible.

## Idle frames and waiting

A `dt = 0` frame advances no simulation time and does not move existing actors. It can still change the population:
while `traffic.time` is below 20 s and the live count is below 75% of the target, the traffic model keeps spawning
ambient cars. That is how the streets fill during boot. The streamer may also load or unload, the render hub may send a
throttled state, and a renderer may load packages.

`world.wait_until_loaded()` is made of such frames. It does not advance simulation time. It runs frames until ten
consecutive frames are quiet: the streamer is idle, the dresser queue is empty, the near-ring key is unchanged,
`readyUnder()` agrees, and every attached renderer has answered the latest load set with `pending: 0`. On timeout it
returns `loaded: false` rather than raising. The protocol default timeout is 120 s; the Python wrapper passes 180 s.

Idle frames are also what `--idle-fps` schedules. They keep the ring loading and let a renderer catch up while nobody
ticks. They are not a way to advance the world.

## Why the state is one frame behind

This is the detail that defines a renderer's frame bookkeeping.

```mermaid
sequenceDiagram
  participant P as Python client
  participant C as core
  participant R as renderer
  P->>C: world.tick (tick N)
  C->>C: step dt, sims move
  C-->>R: render.state, frame N-1, post-step poses
  C->>C: bridge increments frame and simTime
  C-->>R: render.capture, frame N
  R-->>C: pixels and labels
  C-->>P: tick answer, frame N
```

The bridge increments `frame` and `simTime` only after `advance(dt)` returns. The render hub sends `render.state` from
inside the step's post-step hook, before that increment. So the state's frame label is the previous counter, while its
poses are the poses the sims just produced. The state is not late. Its label is.

This is not an accident of implementation; it is what lets a renderer draw immediately. The renderer receives a state
at the moment the step is complete, draws it, and answers captures stamped with the capture's frame. If the state were
held until after the bridge incremented, the renderer would either draw a frame late or need a second round trip. The
current arrangement gives it the freshest poses with the previous label.

The renderer's rule is to draw the state it has just received and stamp its captures with the capture's `frame`, not
the state's; subtracting one would mislabel a correct pose. The off-by-one is a labelling convention, not a pose lag.
The Omniverse acceptance script asserts exactly this: `state.frame == tick frame - 1`, and its poses are already the
tick's post-step poses.

The other stamped events follow the tick counter. A `render.capture` sent after tick N carries frame N. A sensor event
delivered for tick N carries frame N. The `world.tick` answer carries frame N. A `render.load` computed during the step
shares the state's previous label, because it is built from the same pre-increment clock; it describes a load set, not
a drawable frame.

## Captures and timing

Sensors are due on simulation time. A sensor with `sensor_tick = 0` captures every tick; a sensor with a positive
`sensor_tick` captures when `t - lastT >= sensor_tick`. The interval is simulation time, not wall time, so a slow
renderer does not make a sensor skip a tick's worth of simulation.

Captures run after the step. The renderer receives the capture request with the camera and the output list, and the
core waits for the result before the tick returns. A path-traced capture adds a wait, not a frame: the request carries
the mode and the sample count, and the core extends the timeout accordingly. The base timeout is 180 s.

`World.last_tick` keeps the tick's timing. `step_ms` runs from before the camera update to after the frame returns and
includes waiting for the frame. Each sensor group contributes an entry in capture order, with the renderer's own
timing passed through. A group that fails contributes an error and the tick still returns. This is deliberate: a
missing output should be detectable, not fatal to the whole step.

## What determinism does not cover

The frame arithmetic is deterministic; the wall clock is not. Two runs with the same seed, tiles, `dt` and call
sequence produce the same state, but a run that takes a different path through the API does not. Spawning consumes the
random stream, so two scripts that spawn in a different order are different runs. Asynchronous mode is wall-time
driven and is not expected to match a synchronous run. Renderer pixels are only partly reproducible: labels and depth
are expected to be stable for the same script in Omniverse, while RGB is not.

The determinism contract and its limits are stated in [The simulation core](/explanation/simulation-core); the format
that freezes a run is in [Actor tracks](/reference/actor-tracks).

## Why this design

The alternative is to let the renderer's frame rate define the simulation step, as many game engines do. That is
simpler for interactive play and worse for datasets: the world would advance differently on a fast and a slow machine,
and a capture would change the state it was measuring. Fixed steps decouple the two, at the cost of making a tick wait
for its captures and making the frame labels subtle.

The off-by-one is the price of sending state from inside the step. The project could remove it by holding the state
until after the increment, but then the renderer would receive poses one tick late or the tick would need another
round trip. The current choice favours fresh poses and a simple draw rule, and documents the label.

## Where to go next

The wire-level fields are in [The wire protocol](/reference/wire-protocol); the renderer's message flow is in
[The render protocol](/reference/render-protocol). If you want to see the clocks in a recorded run, read
[How to record a dataset](/how-to/record-a-dataset).
