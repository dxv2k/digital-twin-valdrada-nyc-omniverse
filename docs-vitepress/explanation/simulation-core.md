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

| Program | Language | Started by | Its job |
|---|---|---|---|
| Your script | Python (`spatialtwin`) | you | asks: spawn, tick, read a camera, query the map |
| The core | JavaScript on Node.js | `tools/core/serve.mjs`, or `run_omniverse.py` for you | simulates the city and answers the API |
| The renderer | Python inside Isaac Sim (Kit) | `run_omniverse.py` | draws RGB, depth, segmentation and labels |

All three use one TCP port (2000 by default). The core listens on it. Your script and the renderer are both clients of
that port. Your script never talks to the renderer directly.

## What the core is responsible for

| Job | What it means | Where |
|---|---|---|
| Serve the API | accept connections, decode requests, send replies and sensor data | `core/api/server.mjs`, `core/api/session.mjs`, `sim/api/bridge.js` |
| Step time | advance everything by one fixed step on `world.tick()` | `core/sim/world.mjs` |
| Traffic | each vehicle follows its lane, keeps distance from the one ahead, turns at junctions and stops at red | `sim/sim/traffic.js`, `core/sim/fleet.mjs` |
| Signals | each signalised junction's colour, computed from the simulation time | `sim/sim/signals.js` |
| Pedestrians | each walker's route on the sidewalk graph, crossings and gait | `sim/sim/peds.js`, `core/sim/rig.mjs` |
| Trains | timetable runs of the 1 train and Metro-North | `sim/sim/trains.js` |
| Actors you spawn | vehicles, walkers, cameras and sensors created through the API, and their attachment to each other | `sim/api/bridge.js` |
| The map | waypoints, junctions, spawn points, the road graph and street names | `sim/api/bridge.js`, `core/api/roadmap.mjs` |
| Building records | name, use, class, BIN and BBL of a building | `core/api/buildings.mjs` |
| Loading the city for the simulation | read the tiles around the spectator so traffic has lanes and walkers have sidewalks | `core/world/streamer.mjs`, `core/world/simTile.mjs` |
| Telling the renderer what to load and draw | which parts of the city each camera needs, and every actor's pose and class each tick | `core/streaming/stream.mjs`, `core/api/render.mjs` |
| Weather and time of day | the values your script sets, passed on to the renderer | `sim/api/bridge.js` |
| Recording a take | every actor's pose per frame, written to a file | `core/tracks/` |

![The core's modules and the data each one holds](/diagrams/exA-core-modules.svg)

## What the core does not do

- **It does not draw.** A camera or sensor can be spawned and moved with no renderer attached, but `listen()` fails
  with `needs_renderer` until one is.
- **It does not decide how the frame looks.** Materials, anti-aliasing, level of detail and exposure are the
  renderer's.
- **It does not run vehicle physics.** Vehicles and walkers move along paths; there are no tyre forces and no
  collisions solved by a physics engine.
- **It does not load the 3D models.** It reads only each vehicle model's dimensions (length, wheelbase, wheel
  positions).

## What one tick does

On `world.tick()` in synchronous mode, the core runs these steps in this order:

1. Advance the clock by the fixed step.
2. Apply what your script asked for since the last tick (controls, new transforms).
3. Load any tiles the spectator now needs. This finishes inside the step, so traffic never runs on a half-loaded
   area.
4. Move the traffic.
5. Move the pedestrians.
6. Move attached cameras and sensors with their parents.
7. Send every actor's pose, and each camera that wants a picture, to the renderer.
8. Collect the renderer's images and labels and deliver them to your script's callbacks.

The frame numbering that results is explained in [Ticks and time](/explanation/tick-and-time).

## What works without a renderer

Start only the core (`node tools/core/serve.mjs --port 2000`) and you can still use everything that needs no pixels:
the map and road graph, `render_2d`, building queries, spawning and driving actors, traffic and pedestrians, and
recording a take. No GPU is involved. Add the renderer only when you want images.

## Why it is JavaScript on Node

This is history, not a design preference. The project started as a browser application written in JavaScript that both
simulated and drew the city. When the Omniverse renderer was added, it replaced the drawing. The simulation was kept
as it was and run in Node without a screen, because that gave the same traffic and pedestrians behind the same API
with nothing rewritten. This branch then removed the browser application; the simulation's sources are what is left in
`sim/`.

Three consequences follow from that history:

- **The simulation still expects a browser.** `core/env/shim.mjs` supplies the few browser features the code touches:
  reading files from `data/` where the browser would have fetched them, and a seeded random generator. If simulation
  code starts using a browser feature the shim does not provide, the core fails at start.
- **The `three` package is still a dependency.** The simulation builds parts of the city in memory with three.js
  geometry classes, to know where the ground and the obstacles are. Nothing is rendered with it.
- **Node must be installed** (version 20 or newer) alongside Python.

The cost of the two-process design is one network hop per tick. In the M1 measurement, the core, the transport and the
renderer's state update together took 109 ms at the median and 173 ms at the 95th percentile for 634 vehicles and 520
walkers, next to a 100.5 ms capture ([Measurements](/reference/measurements)).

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
| Port the simulation to Python and run it inside the Kit process | one language, one process, no network hop | porting roughly 30,000 lines (API, traffic, pedestrians, signals, tile reading) and re-validating behaviour; the estimate assumes the in-memory city geometry in `sim/city` is not needed once Omniverse holds the scene, which is unmeasured |
| Replace the traffic model with SUMO, driven from Python | an established traffic simulator instead of our own code | traffic behaviour changes; the NYC lane graph must be converted to SUMO's network format; untested |
| Record takes and only replay them | cheap, repeatable rendering | no interaction: no spawning, no control, no sensors in the loop |

For comparison, NVIDIA's own Smart City AI Blueprint also uses a separate simulator for outdoor traffic (CARLA) and
uses the NVIDIA stack for rendering and data generation.

## Related

- [Ticks and time](/explanation/tick-and-time): frame numbers and synchronous mode.
- [The world model](/explanation/world-model): the data the core reads.
- [Omniverse architecture](/explanation/omniverse-architecture): the renderer's side.
- [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer): starting both programs.
