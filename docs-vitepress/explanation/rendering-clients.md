---
title: Rendering clients and the alternatives
kind: explanation
---

# Rendering clients and the alternatives

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

Valdrada separates a simulation from the thing that draws it. The core owns the city's state, the clock, the actor
table and the Python API. A renderer client owns content and pixels. A script that stays within the outputs a renderer
serves does not change when the renderer does, because the API is the invariant and the renderer is the replaceable
half. This page explains why the repository keeps that seam, what the seam costs, why Omniverse is the client this
branch ships, and which clients and alternatives this branch removed.

## Why a separate renderer at all

The alternative is the browser-only build the project started with: one process that streams the city, runs the
simulation and draws the frame. It fails on two hard constraints. A production pipeline must be headless and
scriptable, and a dataset must be buildable on a machine with no display; and the best offline look is not the same as
the best live look. Folding the simulation into the renderer also makes the renderer's frame rate, culling and content
pipeline part of the simulation's semantics: an actor would move where the camera happened to be looking.

The seam buys one implementation of every simulation rule, a state that can be recorded and replayed without pixels,
and a renderer that can restart or detach without stopping the city. It costs a protocol, a second process and a
latency budget per capture; those are visible in the design and measured rather than hidden.

![The core and a renderer divided by which API surfaces each serves](/diagrams/exB-serves-what.svg)

*Who serves what, from Annex A.2 of the renderer proposal. The core owns the object model, world, actors, map, weather
decisions, takes, the obstacle query and the building records; a renderer serves only the five camera products. Look
at the seam: `render.hello`, `load`, `state` and `capture` are the whole coupling, and the core keeps the grouping,
`min_pixels`, `amodal` and `actor_id`.*

## The contract that makes a renderer replaceable

A live client speaks `valdrada.render/0`. Frames are `[u32 big-endian length][u8 kind][payload]` on the API port,
kind 1 for JSON and kind 2 for a blob. A renderer opens with `render.hello`, naming itself, the outputs it can serve,
its maximum image size, its tier and optional ground-class policy. The core answers with the class table, vehicle
kinds, walker variants, train kinds, environment, view, load set and output formats.

The core then remains the only authority. It decides which cells, chunks or tiles are resident, steps the simulation,
sends `render.state` with the actor adds and removes plus an ATRK frame block, and sends one `render.capture` per sensor
group with the camera. The renderer applies the adds and removes, writes exactly the poses it was sent, draws, and
returns the planes in the order the capture named. It may keep its own culls, level-of-detail and temporal history. It
may not move an actor, invent one or change a class.

A few rules make the seam safe. A capture that requests an output the renderer did not announce is answered with
`unsupported_output`, which the core turns into `needs_renderer`; the call fails, it does not hang or return a silent
black frame. `world.wait_until_loaded()` returns only when every attached renderer reports `pending: 0` for the current
load set. A capture times out after 180 s. Several renderers may be attached, and each capture goes to the one that
serves the most of that group's outputs.

```mermaid
sequenceDiagram
  participant P as Python client
  participant C as core
  participant R as renderer
  R->>C: render.hello (outputs, size, tier)
  C-->>R: classes, kinds, load, formats
  C-->>R: render.load
  R-->>C: render.loaded (pending)
  P->>C: world.tick
  C->>C: step the simulation
  C-->>R: render.state + ATRK frame block
  C-->>R: render.capture (one per sensor group)
  R-->>C: render.result + planes
  C-->>P: sensor events, tick answer
```

The split is not "core does logic, renderer does pixels" in a loose sense. The core groups cameras by size, FOV and
sensor tick, enforces `amodal` and `min_pixels`, converts label rows into API form, attaches `actor_id`, the API-frame
pose and the sensor transform, and owns `start_take`. The renderer supplies RGB, depth, semantic and instance pixels
and the visibility part of labels. Map queries, spawn points, junctions, geolocation, weather decisions, autopilot,
the traffic-light cycle and the building records stay in the core.

Several CARLA surfaces are absent from the Valdrada API entirely: lidar, radar, IMU, GNSS, collision and
lane-invasion sensors, vehicle physics, the Traffic Manager, traffic lights as actors, other maps and OpenDRIVE,
batch commands and the CARLA recorder. That absence is a scope decision, not a renderer gap. The surfaces that exist
but the Omniverse client does not serve are narrower: rain, lit signal lenses, and more than one full-rate sensor group
per tick.

## Why Omniverse is the client this branch ships

Omniverse exists for the USD and Isaac Sim ecosystem. The city already exports to OpenUSD for offline work; a Kit-based
client lets that same content answer the live API, gives the project a second independent implementation to check the
protocol against, and opens NVIDIA's renderer, Fabric and synthetic-data tooling. It is packaged as a container, so the
renderer installs without an engine project.

Its scope is measured rather than assumed. The default scene is a static 24-tile block of Harlem with a low-detail
skyline ring; the opt-in `--stream` mode loads the whole city's tiles around the cameras, which was driven at seven
places and takes minutes per fresh teleport. It serves RGB, depth, semantic, instance and labels, plus the unannounced
albedo and normal guides; it path-traces the RGB plane on request; it applies the four environment presets, per-camera
exposure and night emission; and it draws Rocketbox walkers for licensing reasons. Rain is undrawn by decision, and
the whole-city mode is newer than the block scene. The evidence is in [Omniverse status and open
risks](/explanation/omniverse-status-and-risks) and [How the whole city loads in
Omniverse](/explanation/omniverse-streaming); the design is in [Why the Omniverse backend is built this
way](/explanation/omniverse-design).

## What this branch removed, and what it still teaches

Three clients that earlier releases carried are not part of this branch:

**The three.js browser page.** It was the authoring and reference client: the whole compiled city in 512 m tiles, all
five output planes and the simulation in one process. It had no `render.hello`/`render.state` path, so it could not be
attached to the headless core; the Electron server put a TCP socket in front of the page's own API instead. That was
two hosts for one simulation, and it is what the branch removes. The page's simulation modules are what `sim/` holds
today, and the core still runs them — what is gone is the drawing half and its hosts.

**The Unreal Engine 5 client.** It was the production live renderer: cells and far chunks, Nanite and Lumen, the
widest live sensor set. Its comparison with Omniverse is still the sharpest written record of what "parity" means for
this protocol, so the parity spec (`docs-vitepress/specs/omniverse-ue5-parity.md`) and the summary in [Omniverse status and open
risks](/explanation/omniverse-status-and-risks) stay as history and reference. No Unreal code ships, and no page asks
you to start it.

**Blender Cycles and the offline take path.** The offline route harvested a recorded shot to USD and rendered it with
Cycles or Unreal's Movie Render Queue. The export itself remains (the block and the whole city), and any USD renderer
can open it; what is gone is the harvest tooling, the take-render scripts and the guides for those two renderers. A
take folder is no longer a pipeline this repository runs.

The reason to keep the comparisons is diagnostic: they record where the protocol was ambiguous and what a second
implementation had to decide. They are not a claim that the clients are available.

## Alternatives considered

**One renderer for everything.** The simplest architecture, and the one the browser-only build started with. It fails
on the two constraints above and gives no independent check on the protocol; a bug in the only renderer becomes the
spec.

**Attach the browser page to the headless core.** Tempting because the page already drew every plane and ran the
simulation. It was not done: the page had no `render.hello` / `render.state` path, and a browser's frame scheduling, GPU
memory and windowing are a poor fit for a synchronous server renderer.

**Keep Omniverse as an export only.** This was the earlier route: convert the city, open `out/usd/scene.usda` in Isaac
Sim and play a recording on the timeline. It is still useful for viewing and for offline work, but it has no API
bridge, no per-tick state and no `render.hello`, so a Python script cannot drive it. The live client was built to close
that gap rather than replace the export.

**Drive Kit from an outside process.** A separate process could own the socket and push transforms into Kit through
Nucleus live layers, Kit's remote script channel or a file-watch command channel. It was rejected because Kit exposes no
out-of-process scene API fast enough for per-tick transforms; the latency is seconds, not milliseconds. The live client
runs inside Kit and owns the main loop for that reason.

**Cells and chunks instead of tiles.** The protocol's streaming units are 128 m cells and L4–L6 chunks. The Omniverse
client uses the 512 m tile export instead because the cell cache that feeds cells and chunks is not present on the
build machine and a glTF-to-USD converter for cell packages would be a project of its own. The owner later decided to
stream tiles of the whole-city export in an opt-in mode, which is not cell-and-chunk parity ([How the whole city loads
in Omniverse](/explanation/omniverse-streaming)).

**Path tracing everywhere.** The Python API forwards `render_mode="pathtrace"` and `samples_per_pixel`; Omniverse
path-traces the RGB plane. Path tracing multiplies capture cost: a path-traced RGB capture at 8 spp took 324.6 ms in
total against 170.9 ms for a raster RGB, depth and semantic capture of the same view in the same run, and the other
planes stay raster. It is not a label requirement.

The result is one protocol with one shipped client that has a measured cost and coverage profile. [Ground
truth](/explanation/ground-truth) explains which of those differences change labels; [Measurements](/reference/measurements)
holds the numbers, and [Omniverse client modules](/reference/omniverse-client) maps the client's code.
