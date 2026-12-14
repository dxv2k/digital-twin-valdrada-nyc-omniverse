---
title: The simulation core
kind: explanation
---

# The simulation core

The core is the program that simulates the city. It is a Node.js process, started with `tools/core/serve.mjs`, and it
is the thing your Python script connects to. It moves the cars, the pedestrians, the signals and the trains, and it
answers every `spatialtwin` call. It draws nothing and needs no GPU.

The Omniverse renderer is a second program. It connects to the core, receives the position of every actor and camera
each tick, draws the frame, and sends the pixels back. If you stop the core, the renderer has nothing to draw from and
your script has nothing to talk to.

## What runs where

```mermaid
flowchart LR
  P["Your script<br/>Python, spatialtwin"]
  C["Core<br/>Node.js, tools/core/serve.mjs<br/>simulates, draws nothing"]
  K["Renderer<br/>Isaac Sim in Docker<br/>draws the frames"]
  D[("data/<br/>tiles, models,<br/>building records")]
  U[("out/usd or out/usd_full<br/>the city as OpenUSD")]
  P -- "API requests, TCP port 2000" --> C
  K -- "attaches to the same port" --> C
  D --> C
  U --> K
```

| Program | Language | Started by | Its job |
|---|---|---|---|
| Your script | Python (`spatialtwin`) | you | asks: spawn, tick, read a camera, query the map |
| The core | JavaScript on Node.js | `tools/core/serve.mjs`, or `run_omniverse.py` for you | simulates the city and answers the API |
| The renderer | Python inside Isaac Sim (Kit) | `run_omniverse.py` | draws RGB, depth, segmentation and labels |

All three use one TCP port (2000 by default). The core listens on it. Your script and the renderer are both clients of
that port. Your script never talks to the renderer directly.

## What the core does

| Job | How it works | Where |
|---|---|---|
| Serve the API | accept connections, decode requests, send replies and sensor data | `core/api/server.mjs`, `core/api/session.mjs`, `sim/api/bridge.js` |
| Step time | `world.tick()` calls `W.step(dt)` once with the fixed step | `core/sim/world.mjs` |
| Traffic | each vehicle follows its lane, keeps distance from the one ahead, turns at junctions and stops at red. Moving slots per kind are capped (suv 150, taxi2 120, lincoln 100 and so on). While simulated time is under 20 s and cars are under 75 % of the target, extra cars spawn so the streets fill at boot | `sim/sim/traffic.js`, `sim/sim/fleet24.js`, `core/sim/fleet.mjs` |
| Signals | one 40 s cycle: north-south green 0 to 15 s, amber 15 to 18, all red 18 to 20, east-west green 20 to 35, amber 35 to 38, all red 38 to 40. The colour is a function of the simulation time | `sim/sim/signals.js` |
| Pedestrians | each walker follows a route on the sidewalk graph, crosses at crossings and has a gait. The rig holds up to 700 walkers, and `serve.mjs` asks for a target of 520 | `sim/sim/peds.js`, `core/sim/rig.mjs` |
| Trains | the 1 train (10 cars) and Metro-North (6 to 10 cars) run on timetables that are a closed-form function of the simulation time | `sim/sim/trains.js` |
| Actors you spawn | vehicles, walkers, cameras and sensors created through the API, and their attachment to each other | `sim/api/bridge.js` |
| The map | waypoints, junctions, spawn points, the road graph and street names | `sim/api/bridge.js`, `core/api/roadmap.mjs` |
| Building records | name, use, class, BIN and BBL of a building | `core/api/buildings.mjs` |
| Loading the city for the simulation | read the tiles around the spectator so traffic has lanes and walkers have sidewalks | `core/world/streamer.mjs`, `core/world/simTile.mjs` |
| Telling the renderer what to load and draw | which parts of the city each camera needs, and every actor's pose, kind and lamp state each tick | `core/streaming/stream.mjs`, `core/api/render.mjs` |
| Weather and time of day | the values your script sets, passed on to the renderer | `sim/api/bridge.js` |
| Actor frames | every vehicle and walker near the cameras, sampled each step into the binary block that `render.state` carries; `writeTracks` can write the same blocks to a file | `core/tracks/recorder.mjs`, `core/tracks/format.mjs` |
| Recording a take | `world.start_take` / `world.stop_take` record one vehicle or walker, resampled to 30 fps, and return it as JSON | `sim/api/bridge.js`, `sim/game/control.js` |

Which file calls which:

```mermaid
flowchart TD
  S["core/api/server.mjs<br/>TCP port and message framing"]
  SE["core/api/session.mjs<br/>routes each request"]
  B["sim/api/bridge.js<br/>the spatialtwin methods"]
  Q["core/api/buildings.mjs, roadmap.mjs<br/>building and map queries"]
  H["core/api/render.mjs<br/>render hub, one entry per renderer"]
  ST["core/streaming/stream.mjs<br/>what each renderer loads"]
  T["core/tracks/recorder.mjs, format.mjs<br/>actor poses as binary blocks"]
  W["core/sim/world.mjs<br/>W.step(dt)"]
  F["core/sim/fleet.mjs, fleetState.mjs,<br/>rig.mjs, pathcam.mjs"]
  M["sim/sim/<br/>traffic, peds, signals, trains"]
  L["core/world/streamer.mjs, simTile.mjs<br/>read tiles from data/"]
  E["core/env/shim.mjs<br/>file reads and seeded random<br/>in place of the browser"]
  S --> SE
  SE --> B
  SE --> Q
  SE --> H
  SE --> W
  W -- "pre and post hooks" --> B
  W -- "post hook: afterStep" --> H
  H --> ST
  H --> T
  W --> F
  W --> M
  W --> L
  E -.-> M
```

## What the core does not do

- **It does not draw.** A camera or sensor can be spawned and moved with no renderer attached, but `listen()` raises
  `needs_renderer` while none is attached, and `world.tick()` raises it when the attached renderer cannot produce an
  output a listening sensor needs.
- **It does not decide how the frame looks.** Materials, anti-aliasing, level of detail and exposure are the
  renderer's.
- **It does not run vehicle physics.** Vehicles and walkers move along paths; there are no tyre forces and no
  collisions solved by a physics engine.
- **It does not load the 3D models.** It reads only each vehicle model's dimensions (length, wheelbase, wheel
  positions).

## What one tick does

```mermaid
sequenceDiagram
  participant P as Your script
  participant C as Core
  participant K as Renderer
  P->>C: world.tick()
  C->>C: advance clock, load tiles, move traffic and pedestrians
  C->>K: render.state (every actor's pose) and render.capture (cameras to draw)
  K->>K: draw RGB, depth, segmentation
  K->>C: images and labels
  C->>P: frame number, then sensor callbacks
```

On `world.tick()` in synchronous mode, the core runs these steps in this order:

1. Advance the clock by the fixed step.
2. `preStep` in `sim/api/bridge.js`: move the cars you drive by hand. The spectator camera is updated next.
3. Load any tiles the spectator now needs. This finishes inside the step, so traffic never runs on a half-loaded
   area.
4. Move the traffic.
5. Move the pedestrians.
6. `postStep` in `sim/api/bridge.js`: place the walkers you control, then move attached cameras and sensors with
   their parents.
7. Send every actor's pose to the renderer as `render.state` (`hub.afterStep` in `core/api/render.mjs`).
8. After the step, pick the sensors that are due, group those with the same pose and size, send `render.capture` for
   each group, collect the renderer's images and labels and deliver them to your script's callbacks.

The frame numbering that results is explained in [Ticks and time](/explanation/tick-and-time).

## What works without a renderer

Start only the core (`node tools/core/serve.mjs --port 2000`) and you can still use everything that needs no pixels:
the map and road graph, `render_2d`, building queries, spawning and driving actors, traffic and pedestrians, and
recording a take. No GPU is involved. Add the renderer only when you want images.

## Why it is JavaScript on Node

The project started as a browser application written in JavaScript that both simulated and drew the city. When the
Omniverse renderer was added, it replaced the drawing. The simulation was kept as it was and run in Node without a
screen, because that gave the same traffic and pedestrians behind the same API with nothing rewritten. This branch
then removed the browser application; the simulation's sources are what is left in `sim/`.

Three consequences follow from that history:

- **The simulation still expects a browser.** `core/env/shim.mjs` supplies the few browser features the code touches:
  reading files from `data/` where the browser would have fetched them, and a seeded random generator. If simulation
  code starts using a browser feature the shim does not provide, the core fails at start.
- **The `three` package is still a dependency.** The simulation builds parts of the city in memory with three.js
  geometry classes, to know where the ground and the obstacles are. Nothing is rendered with it.
- **Node must be installed** (version 20 or newer) alongside Python.

The cost of the two-process design is one network hop per tick. That hop has not been measured on its own. The M1
measurement of 109 ms at the median and 173 ms at the 95th percentile, for 634 vehicles and 520 walkers, covers the
core's step, building the state, the transport and the renderer applying it. The capture next to it took 100.5 ms
([Measurements](/reference/measurements)).

## Reproducing a run

The same tiles, the same code, the same `--seed` and the same sequence of API calls give the same actor positions on
every run on the same machine, and a recorded take is byte-identical. This holds because the random generator is
seeded and tiles load in a fixed order inside the step.

It does not hold in these cases:

- across different code versions or operating systems;
- in asynchronous mode, where the core steps on wall-clock time;
- when two scripts make their calls in a different order, since spawning draws random numbers for colours and outfits;
- for RGB pixels, because the renderer's sampling and denoising are random. Depth and labels are stable.

## The port and the two protocols

Every message on the port is a 4-byte length, a 1-byte kind and a payload. JSON carries requests, replies and events;
binary carries images and actor poses.

- Your script uses the API protocol: [Wire protocol](/reference/wire-protocol).
- The renderer uses the render protocol on the same port: [Render protocol](/reference/render-protocol). It announces
  itself with `render.hello`, then receives `render.load` (what to load), `render.state` (poses each tick) and
  `render.capture` (which cameras to draw).

The list of semantic classes is defined once, in `tools/usd/omniverse/semantic_classes.json`. The core reads it and
sends it to the renderer and to your script (`world.get_semantic_classes()`), so class ids agree everywhere.

More than one renderer can attach to one core. Each capture is answered by one of them.

## Could the core be something else?

Omniverse has no built-in city traffic, signal or map logic to switch on, so the simulation has to live somewhere.
Three alternatives to the Node core have been considered. None is built.

| Alternative | What it would give | What it would cost |
|---|---|---|
| Port the simulation to Python and run it inside the Kit process | one language, one process, no network hop | rewriting JavaScript that `wc -l` counts as: `core/` 3,091 lines, `sim/sim` 9,316 (traffic, pedestrians, signals, trains, fleet), `sim/api` 1,441 (the API bridge), `sim/shared` 1,928 (geometry, landmark spec), which is 15,776 lines. The tile reading in `sim/world` (17,136 lines) and the in-memory city geometry in `sim/city` (105,498 lines) would add to that unless Omniverse's scene makes them unnecessary, which is unmeasured. `sim/game` and `sim/core` hold 1,048 more. Every count is all `.js` and `.mjs` files in the folder, subfolders included. The port would also need its behaviour re-validated |
| Replace the traffic model with SUMO, driven from Python | an established traffic simulator instead of our own code | traffic behaviour changes; the NYC lane graph must be converted to SUMO's network format; untested |
| Record takes and only replay them | cheap, repeatable rendering | no interaction: no spawning, no control, no sensors in the loop |

For comparison, NVIDIA's Smart City AI Blueprint simulates outdoor traffic in a separate simulator, CARLA, and uses
Cosmos Transfer to turn the simulator's output into photoreal variations
([source](https://docs.nvidia.com/vss/latest/smartcity-docs/Simulation-SDG.html)).

## Related

- [Ticks and time](/explanation/tick-and-time): frame numbers and synchronous mode.
- [The world model](/explanation/world-model): the data the core reads.
- [Omniverse architecture](/explanation/omniverse-architecture): the renderer's side.
- [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer): starting both programs.
