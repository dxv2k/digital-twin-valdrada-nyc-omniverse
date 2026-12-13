---
title: Rendering clients and the alternatives
kind: explanation
---

# Rendering clients and the alternatives

Valdrada separates a simulation from the thing that draws it. The core owns the city's state, the clock, the actor
table and the Python API. A renderer client owns content and pixels. A script that stays within the outputs a renderer
serves does not change when the renderer does, because the API is the invariant and the renderer is the replaceable
half. This page explains why the repository ships several clients, what each is good at, what contract keeps them
interchangeable, and which alternatives were rejected.

## Why more than one renderer

No single engine is good at every job the project has. The browser client is the authoring and reference
implementation: it streams the whole compiled city, runs the simulation and draws the frame in WebGL2, all in one
process. That is the right tool for inspecting a change to a building rule or a material, but it is not a headless
production renderer and it cannot attach to `tools/core/serve.mjs`.

Unreal is the production live renderer. It streams cells and chunks, draws with Nanite and Lumen, can path-trace an
RGB camera on request, and serves instance segmentation and labels for road users today. Its costs are an engine
install measured in tens of gigabytes and a first tick measured in seconds, but a live Python API with every sensor
output is exactly its job.

Omniverse exists for a different reason: the USD and Isaac Sim ecosystem. The city already exports to OpenUSD for
offline work; a Kit-based client lets that same content answer the live API, gives the project a second implementation
to check the protocol against, and opens NVIDIA's renderer, Fabric and synthetic-data tooling. It is deliberately
narrower than Unreal: a static block by default (or the whole city in the opt-in `--stream` mode), road users, and the five camera outputs (RGB, depth, semantic, instance, labels).

Blender Cycles is the offline quality path. It renders a recorded shot, not a live session, and it writes frames and
depth to disk. There is no sensor event, no tick budget and no API — and for a hero shot that is the point.

The four also spread risk. They disagree about materials, lighting, anti-aliasing, culling and label coverage, and
those disagreements are how protocol assumptions get tested. A renderer that quietly returns a black frame instead of
an error is caught by comparing it with another.

![Browser, Unreal and Omniverse frames stacked for comparison](/img/exB/renderers-compare.jpg)

*Top to bottom: the browser three.js reference frame from the quickstart (`docs/assets/guide/first_frame.jpg`), an
Unreal Engine 5.8 Movie Render Queue take of `t7ArchSoffit` (`docs/assets/guide/unreal_frame.jpg`, described in
`docs/unreal.md`), and an Omniverse Kit capture (showcase 2026-12-05, view 4, `out/showcase/rgb_4.png`;
`valdrada_omni/showcase.py`). These are different cameras and paths; the Unreal image is a different scene and an offline
cinematic, not a live tick. Compare the material and lighting treatment, not pixels. The empty foreground and sparse traffic
in the first and third frames are the chosen camera, not a renderer failure.*

## The contract that makes them interchangeable

The live clients speak `valdrada.render/0`. Frames are `[u32 big-endian length][u8 kind][payload]` on the API port,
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
serves the most of that group's outputs; a second sensor group at another size is a cost, not a protocol problem.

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
and the visibility part of labels. Map queries, spawn points, junctions, geolocation, weather decisions, autopilot and
the traffic-light cycle stay in the core.

## Who serves what

The authoritative statement is Annex A.2 of `docs/specs/omniverse-renderer-proposal.md`, which lists every API surface
against the side that serves it. In summary, the core serves the object model and the world: `Client`, `World.tick`,
synchronous settings, `get_snapshot`, `wait_until_loaded`, spawn and destroy, actor transforms and controls, autopilot,
the spectator, the map, `set_weather`, `set_ambient_traffic`, takes and the obstacle query. A renderer serves the five
camera products — RGB, depth, semantic, instance and bounding boxes — and nothing else.

![The core and a renderer divided by which API surfaces each serves](/diagrams/exB-serves-what.svg)

*Who serves what, from Annex A.2. The core owns the object model, world, actors, map, weather decisions, takes and
the obstacle query; a renderer serves only the five camera products. Look at the seam: `render.hello`, `load`,
`state` and `capture` are the whole coupling, and the core keeps the grouping, `min_pixels`, `amodal` and
`actor_id`. The red band is the scope that exists on no backend; the yellow band is what exists in the API but not
yet on Omniverse.*

Several CARLA surfaces are absent from the Valdrada API on every backend: lidar, radar, IMU, GNSS, collision and
lane-invasion sensors, vehicle physics, the Traffic Manager, traffic lights as actors, other maps and OpenDRIVE,
batch commands and the CARLA recorder. That absence is a scope decision, not a renderer gap; adding a lidar would need
a protocol addition and a core request path first. The surfaces that exist but are not served by every renderer are
narrower: rain on every live client, lit signal lenses on every live client, and more than one full-rate sensor group per
tick on Omniverse. Instance, labels, the four environment presets and path-traced RGB used to be in this list; M2, M3 and
the 2026-12-10 work closed them, path tracing as a different tracer rather than an equal one (see below).

## What each client is good at

**Browser three.js.** The full city in 512 m tiles, all five output planes, the reference behaviour for models,
materials and the simulation. It is the place to author and debug, and the baseline the other clients are compared
against. Its limit is structural: `client/src` has no `render.hello` or `render.state` handling, so it cannot be
attached to the headless core. The Electron server exposes the page's own API over TCP; it is not a protocol renderer.

**Unreal Engine 5.** The production live renderer, release 0.7.1. It streams cells and far chunks, draws at a chosen
quality tier, serves RGB and depth always, semantic when its semantic material is present, and instance plus labels for
road users; it also answers albedo and normal for an external denoiser. Its instance pass draws a copy of each road user
that only the instance capture sees, and a pixel belongs to that road user where the copy's depth is not behind the
scene. It lets the core fill unlabelled ground by default. The measured cost is a 2.4–2.5 s first tick with RGB and
depth at 1280 × 720, then 0.14–0.26 s per tick. Known gaps are no rain, street lamps that cast no light at night, rigid
trains and walkers without bags.

**Omniverse / Isaac Sim.** A standalone Kit process that opens a static 24-tile USD block by default, or the whole city
with the opt-in `--stream` mode, and answers captures with
RGB, depth, semantic, instance and labels, plus the unannounced albedo and normal guides. It is the USD-ecosystem client
and a second protocol implementation; its design is discussed in
[Why the Omniverse backend is built this way](/explanation/omniverse-design). It serves one sensor group per capture at
full rate, applies the four environment presets, per-camera exposure and night emission, applies a replayed take's look
as far as RTX raster allows, can render the RGB plane with the RTX path tracer on request, and draws Rocketbox walkers
only for licensing reasons. Rain is undrawn by decision. The whole-city mode loads tile payloads round the cameras; it
was measured at seven places in all five boroughs, is newer than the block scene, and draws pedestrians through a fixed pool of 240 slots
([How the whole city loads in Omniverse](/explanation/omniverse-streaming)). Its measured status
is in [Omniverse status and open risks](/explanation/omniverse-status-and-risks).

**Blender Cycles.** The highest-quality offline frames of a fixed shot, with depth, from a take's USD. It consumes the
same export as Unreal's offline route but no API and no tick. The offline route has its own contract — the take folder
and its USD — rather than `valdrada.render/0`; [USD scene layout](/reference/usd-scene-layout) describes the stages.

## How close the Omniverse client is to Unreal

The parity matrix (`docs/specs/omniverse-ue5-parity.md`) compares the two clients row by row. This summary rests on
Omniverse-side measurements (RTX 3090, Kit 106.5) and on reading Unreal's source; nothing was captured from a running
Unreal. The matrix says for each number whether it came from a cold start on a quiet GPU (the accepted evidence), from
the persistent dev session (functional only) or from a host check.

- **The same contract.** Both clients announce their outputs, answer `bad_request`, `unsupported_output`, `internal` and
  `renderer_exiting`, report `depth_max = min(far, 1000)`, apply the same semantic sky rule, return Unreal's timing keys,
  honour `warm` with the same cut rule, and return label rows with keys and 3D pose. Both serve the albedo and normal
  guides, accept non-RGB captures up to 8192 per axis, and a Python `render_mode="pathtrace"` reaches both.
- **The same drawn content, with differences.** Both draw vehicles (a box for a kind without a model), train cars as
  unlabelled boxes, walkers with Unreal's height rule and a run clip above 2.6 m/s, a cylinder stand-in for a walker
  without a body, and opaque dark vehicle glass. Omniverse draws Rocketbox bodies where Unreal's default draws a crowd
  whose licence forbids dataset use, and it cuts the glass over lamp lenses out so the lamps show. The box, the run clip, the height rule and the stand-in
  ran on Kit in the dev session on the final code (not as a cold start) and pass the host checks.
- **Approximate.** The images come from different renderers (Lumen against RTX raster) and cannot be compared pixel by
  pixel. Omniverse's path-traced frame comes from RTX's tracer with the OptiX denoiser and rounds `spp` up to a whole
  number of frames of at most 32 samples; its albedo guide is half resolution; a replay's grade, vignette, grain and fog
  are fitted RTX settings, not Unreal's; its `--quality` tiers are its own table of RTX settings (`high` writes nothing)
  with an unmeasured effect; its `render.loaded` follows Kit's file loads but not shader compiles; its amodal fields are
  off by default and, when on, a projected cuboid; its default anti-aliasing is FXAA, which keeps a lamp change from
  smearing and adds slightly more still-frame noise than AA off (0.418 against 0.386 of 255).
- **Not reproducible on RTX raster.** Fog in-scatter (far geometry darkens where Unreal hazes toward the sky colour),
  atmosphere scattering, volumetric clouds and cloud shadows, Lumen quality settings, a real-time sky-light capture and a
  shader-compile counter. Rain is undrawn on both clients.
- **Closed on the final code.** The night lamp lens that one car in three could keep static was not reproduced on a
  healthy renderer (no static lens in 36 day/night car-cycles); the earlier sighting came from a dev-session defect (a
  black raster after two reloads, fixed and now guarded). The two `check_m3.py` failures (mean-luma ordering, no-pinned-EV
  bar) are closed: `check_m3.py` reads 47 passed / 0 failed / 3 skipped, `conformance_api.py --no-large` 34 PASS / 0 FAIL,
  Unreal's `e2e_api.py` and `e2e_check.py` pass unchanged and all 22 examples exit 0. All of these are dev-session runs
  on a shared GPU, not cold starts: the final cold-start acceptance re-runs were skipped because the GPU is shared, so
  the 2026-12-10 quiet-GPU results stand as the accepted evidence.
- **Never run on Kit.** The effect of the `--quality` tiers, a replay of a real take, and two Kit renderers on one core.
- **Run on Kit.** Tiled captures above 4096: 8192² came back in 4 tiles with no real seam (cold start, quiet GPU,
  `check_outputs_parity.py` 97/97).
- **Reversed on 2026-12-13.** Streaming and whole-city coverage had been put out of scope on 2026-12-10; the owner
  reversed that and the whole city is built as an opt-in mode (see above). Cells, chunks and landmarks are still not
  planned: the Omniverse client streams tiles.

## The offline route is a different contract

The repository also has an offline route through OpenUSD: the three.js client authors and simulates a shot, the shot is
harvested to a take's USD, and Blender Cycles and Unreal's Movie Render Queue render that take. The contract there is
the take folder: geometry, materials, textures, lights, camera and per-frame movers. Every material
carries a `UsdPreviewSurface`, so any USD renderer can draw something; a recognised material also carries a `bx` tag
that lets Blender or Unreal rebuild it with a family-specific shader. A renderer may improve how something looks, never
what exists or where.

That is a deliberately weaker interchangeability than the live protocol. An offline renderer can be a day behind the
client's look and still be correct, because the take is frozen. A live renderer cannot: its state must be the tick's
state, and its capture must return within the tick budget or the core reports the failure.

## Alternatives considered

**One renderer for everything.** The simplest architecture, and the one the browser-only build started with. It fails
on two hard constraints: a production install must be headless and scriptable, and the best offline look is not the
best live look. It also gives no independent check on the protocol; a bug in the only renderer becomes the spec.

**Attach the browser page to the headless core.** Tempting because the page already draws every plane and runs the
simulation. It was not done: the page is built around its own in-process sims and has no `render.hello` / `render.state`
path, and a browser's frame scheduling, GPU memory and windowing are a poor fit for a synchronous server renderer. The
protocol's "three.js renderer client" remains a model for other clients, not a shipped attachable client.

**Keep Omniverse as an export only.** This was the earlier route: convert the city, open `out/usd/scene.usda` in Isaac
Sim and play a recording on the timeline. It is still useful for viewing and for offline work, but it has no API bridge,
no per-tick state and no `render.hello`, so a Python script cannot drive it. The live client was built to close that gap
rather than replace the export.

**Drive Kit from an outside process.** A separate process could own the socket and push transforms into Kit through
Nucleus live layers, Kit's remote script channel or a file-watch command channel. It was rejected because Kit exposes no
out-of-process scene API fast enough for per-tick transforms; the latency is seconds, not milliseconds. The live client
runs inside Kit and owns the main loop for that reason.

**Cells and chunks instead of tiles.** The protocol's streaming units are 128 m cells and L4–L6 chunks, and Unreal uses
them. The Omniverse client uses the 512 m tile export instead because the cell cache that feeds cells and chunks is not
present on the build machine and a glTF-to-USD converter for cell packages would be a project of its own. The trade-off
was coverage and streaming: tiles gave a static block. The owner later reversed the decision to leave streaming out, and
the client now streams tiles of the whole-city export in an opt-in mode, which is not cell-and-chunk parity with Unreal
(see [How the whole city loads in Omniverse](/explanation/omniverse-streaming)). The design discussion
is in [Why the Omniverse backend is built this way](/explanation/omniverse-design#content-tiles-before-cells).

**Path tracing everywhere.** Unreal and Omniverse both serve a path-traced RGB capture (`mode: "pathtrace"`), and the
Python API forwards `render_mode` and `samples_per_pixel` to either. Path tracing multiplies capture cost: on Omniverse a
path-traced RGB capture at 8 spp took 324.6 ms in total against 170.9 ms for a raster RGB, depth and semantic capture of
the same view in the same run, and the other planes of a path-traced capture stay raster. It is not a label requirement
and no frame was compared with Unreal's path tracer. For offline quality, Cycles already provides it without a tick
budget.

The result is not four equivalent renderers. It is one protocol with four different cost and coverage profiles, chosen
per job, and a rule that the differences are documented rather than smoothed over. [Ground truth](/explanation/ground-truth)
explains which of those differences change labels; [Measurements](/reference/measurements) holds the numbers, and
[Omniverse client modules](/reference/omniverse-client) maps the client's code.
