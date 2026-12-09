---
title: Architecture of the original system
kind: explanation
---

# Architecture of the original system

"Original" here means the system that existed before the Omniverse client: a three.js page hosted by Electron, a
headless Node core, a Python package modelled on CARLA, and an Unreal Engine 5 plugin. It still runs, and it is still
the reference against which the newer renderer is read. The Omniverse client is a later implementation of the same
render contract, not a replacement for the architecture described here; its own design is in
[Why the Omniverse backend is built this way](/explanation/omniverse-design).

The architecture is easier to hold in mind as three separations. Public records are compiled once into a city that the
runtime reads but cannot rewrite. The simulation owns the moving state, and a renderer owns only its projection into
pixels. And the same simulation runs in two hosts: inside the page, where simulation and rendering share a process, and
in a headless core, where a renderer must attach over a socket.

![The original system end to end: public records, the compiler, binary banks, two hosts, the Python and Unreal clients, and the returned planes](/diagrams/orig-system.svg)

*Figure 1. Follow one path from left to right. The important seam is not the compiler but the port: the Python client
and the Unreal client meet the same framed transport, while the browser page is a host that runs the simulation itself.
Notice that the browser is labelled a reference renderer but not a `render.*` client, and that the outputs at the
bottom are planes and one small state block, not a scene file.*

## The city as a compiled input

The raw material is heterogeneous: building footprints, tax lots, facade inspection filings, street centerlines, tree
censuses, hydrants, park polygons, elevation, imagery and OpenStreetMap gap fills. The compiler turns that into binary
banks before any simulation starts. This is a design decision about reproducibility as much as about speed. A run's
input becomes a set of files plus a seed and a step count, not a live query whose answer may change between two runs.

The first bank is the near tiles: 3,532 files of 512 m covering the five boroughs, holding 1,085,937 buildings. A tile
is not a mesh. It is a `CTL1` container with a JSON header and typed-array sections: footprint rings, 44-byte building
records, road records, a road-graph node list, 20-byte furniture records, a terrain grid and ground polygons by surface
type. The facade generator, window kit and material library turn those records into walls and windows at run time. That
is why a change to a facade rule is a change to the generator, not a re-export of the city.

Beyond the near tiles sit the far tiles: 261 files of 2,048 m with quantised shells and coarse terrain. They are not a
second simulation; they let a renderer draw the skyline beyond the streamed near city. Between the tile and the draw
call sit two more representations. A 128 m cell is a glTF package with merged meshes, instanced prototypes and a
sidecar, baked from the page's generated detail so a renderer that cannot run the page's generators can still draw the
same street. An L4–L6 chunk is a level-of-detail node of the persistent skyline, with L6 always resident. Four cells
fit exactly inside a 512 m tile, which is why the compiler, the streamer and the load set can all speak in whole units
without a conversion layer.

The build graph in `tools/valdrada.mjs` is the maintenance answer to having this many derived forms. Each step hashes
its inputs and records its outputs; an unchanged step costs a hash check, and a changed tile or baker option
invalidates exactly the work that depends on it. The same idea reaches the cells: their cache key is a hash of the
schema, cell key, source tree, baker options and the tile files they read, and a changed cell is written beside the old
one rather than over it. The boundary between compiled and generated is therefore explicit: positions, heights, floor
counts, styles and surface kinds are compiled; facade geometry, materials and shading are generated, and a generated
change reaches Unreal or Omniverse only through a bake or a renderer port.

![The data atlas: sources, compiled banks, the CTL1 sections of a tile, and the per-tick sizes](/diagrams/orig-data.svg)

*Figure 2. Read the middle band as an inventory, not a scene graph. The tile's sections are records and triangles; the
building record is 44 bytes and the furniture record 20, while a 1280 × 720 RGBA plane is 3.52 MiB. The state block is
31.1 KiB p50 per tick, with a peak of 634 live vehicles in the core. That ratio is the reason the design can afford to
send state every tick and planes only when a camera asks.*

The banks are read-only at run time. The compiled set lives under `client/public/tiles`; the simulation reads it by
default and `VALDRADA_TILES` points it at another set, while the page's `?tiles=` query does the same for the browser.
Unreal reads a cooked city manifest and its cell tables rather than the raw tiles. The cell cache is a
development-machine convention under `/data0/` by default, not a repository path, so a fresh checkout may have no baked
cells at all; a cell-based renderer then reports the missing grid as `cells_missing` and the LOD chunks have to cover
the difference. This is a real operational seam, not a detail to gloss over. The exact names and defaults are in
[CLI and environment](/reference/cli-and-env).

## Two hosts, one simulation

The browser page is the authoring host. `client/src/main.js` runs the streamer, traffic, walkers, signals, trains, the
facade dresser, the lamps and the frame loop; `client/src/perception/segRender.js` produces labels in the same process.
The packaged Electron application puts a TCP server in front of that page: `server/main.js` accepts the API connection
and forwards each request over Electron IPC to `window.boundlessHost`, the page's API module. The page is the reference
renderer because it draws every output plane and runs the models first, but it is not an attachable `render.*` client:
it has no `render.hello` or `render.state` handling, and its frame scheduling is the browser's, not a server's.

The headless core is the second host. `tools/core/serve.mjs` starts a Node process that imports the page's simulation
modules directly; `core/sim/world.mjs` builds the world on top of them. `core/env/shim.mjs` supplies the browser
globals those modules touch: `fetch` reads files from `client/public/`, a canvas is inert, and `Math.random` is a
seeded generator. No mesh is loaded and no WebGL context is created. On top of that world, `core/api/session.mjs`
runs the page's API module `client/src/api/bridge.js` unchanged;
the TCP half is `core/api/server.mjs`, the renderer half is `core/api/render.mjs`. The core is therefore not a
reimplementation. It is the page's simulation with a different host.

That choice buys one implementation of every rule and one configuration language: a page query such as `?crowd=0` or
`?pedtarget=N` changes the simulation in both hosts. It costs a second frame loop. The page uses
`requestAnimationFrame` and its own streamer; the core uses queued frames, a synchronous streamer and an `--idle-fps`
pump. Two places can schedule a frame, two places can receive a tile, and a new feature must be wired into both. The
project mitigates this with shared modules, a shared page query and parity checks, but the risk does not disappear.
It is the main architectural debt of the original system.

The split is still worth it because headless makes the state the product. A dataset can be generated on a machine with
no GPU, and a renderer can restart or detach without stopping the city. If the simulation lived only inside the
renderer, the renderer's frame rate, culling and content pipeline would become part of the simulation's semantics. The
core's exclusions keep that from happening: it does not draw, load meshes, serve sensor pixels or run vehicle physics.
LOD, materials, temporal history and post-processing belong to the renderer. The ownership list is set out in
[The simulation core](/explanation/simulation-core).

![The browser client's first frame at W 120th Street and Amsterdam Avenue](/img/orig/browser-first-frame.jpg)

*The quickstart's first-frame capture, produced by `PythonAPI/examples/data_collection/first_frame.py`
(`docs/quickstart.md`) at W 120th Street and Amsterdam Avenue. The repository does not record the capture date or
seed. Look at the street furniture, the scaffold shed and the crossing pedestrians: all of them are generated
from the compiled records and moved by the page's own simulation, not placed by hand in a scene file.*

The wire protocol is deliberately small. One TCP connection carries `[u32 big-endian length N][u8 kind][N − 1 payload
bytes]`; kind 1 is a UTF-8 JSON object, kind 2 a binary blob. The default endpoint is `127.0.0.1:2000`, the maximum frame
is 1 GiB, and Nagle is disabled. A JSON message followed by blobs announces `"blobs": n`; the receiver reads exactly
that many kind-2 frames before dispatching it. Requests carry an `id`, responses echo it, and events carry no `id`.
Sensor events for a synchronous tick are emitted before that tick's `world.tick` response. The Python package
`PythonAPI/spatialtwin` implements the client side with one reader thread; `server.status` and `server.ping` answer even
while the city is loading. The exact fields are in [The wire protocol](/reference/wire-protocol).

The render protocol rides the same port and the same framing, with its own message set. `render.hello` is the first
request on a renderer connection; it names the client, its outputs, maximum image size, tier and optional ground-class
policy. The answer carries the class table, vehicle kinds, walker variants, environment, view and the first load set.
Thereafter the core pushes `render.load`, `render.state` and `render.capture`, and the renderer answers
`render.loaded` and `render.result`. A capture that requests an output the renderer did not announce is answered with
`unsupported_output`, which the core turns into `needs_renderer`; a missing output is an error, never a silent black
frame. The full contract is in [The render protocol](/reference/render-protocol).

::: warning The browser is not an attachable renderer
The protocol was written from the page's in-process capture path, but the page does not implement `render.hello` or
`render.state`. The shipped attachable client in the original system is the Unreal plugin `ValdradaRender`. A renderer
described as "the three.js client" in the protocol specification is a model for other clients, not a second shipped
binary.
:::

## One tick is one observation

Synchronous mode is the default. A tick does a fixed sequence of work: the shared clock advances, the API's pre-step
hook runs, the camera controller follows, the spawn and view guards run, in the core the streamer loads the near
ring synchronously, traffic and walkers advance, and the API's post-step hook — which includes the render hub — runs. The
world's frame counter and simulation time advance last. The order is the page's frame order, not a server-specific
one, which is what keeps the two hosts comparable.

The detail that defines every renderer's bookkeeping is the frame label. The hub sends `render.state` from inside the
post-step hook, before the bridge increments `frame` and `simTime`: the state labelled F carries step F+1's poses and
precedes capture F+1 in the same tick. A renderer draws that state and stamps its captures with the capture's frame, not
the state's; subtracting one would mislabel a correct pose. The state is not late. Its label is.

![The sequence of one synchronous tick, from world.tick to the sensor event and the tick answer](/diagrams/orig-tick.svg)

*Figure 3. Follow the two verticals on the right: the state is sent before the capture, and the capture's frame is one
ahead of the label on the state. The bottom note is the arithmetic that makes the Omniverse acceptance check assert
`state.frame == tick frame - 1` while its poses already match the tick. The M1 numbers at the bottom are measured, not
budgeted.*

A synchronous tick is not "advance the world and return"; it is "advance the world and answer every sensor that is due
before the caller can see the new frame". That is why a tick's latency includes rendering, and why a dataset script can
reason about one tick as one atomic observation. The base capture timeout is 180 s; a path-traced capture extends it
rather than changing the tick. Asynchronous mode is the wall-clock mode: a roughly 16 ms pump accumulates real elapsed
time, sensors fire on their own clock, and two runs are not the same run. The two clocks and their consequences are
developed in [Ticks and time](/explanation/tick-and-time).

The state block is small enough to send every tick. One ATRK v1 frame is a 52-byte record per vehicle, 44 bytes per
walker, one state byte per signal and 72 bytes per train car. The M1 vehicle run's block was 31.1 KiB p50 while the
core peaked at 634 live vehicles, next to a 100.5 ms capture; in that Omniverse acceptance run the tick measured 216 ms
at p50 and 334 ms at p95 on an RTX 3090 at 1280 × 720, including the renderer. The block is also the take format: a
`tracks.atrk` file is a JSON header, an offset table and one block per frame, and the same records drive a live renderer
and a recorded replay. The byte layout is in [Actor tracks](/reference/actor-tracks).

## Two routes to ground truth

The premise is that the simulator's state is the ground truth, not the image. A vehicle has an id, kind, pose, speed,
wheel state and lamp byte whether or not a camera sees it. A renderer adds visibility: which pixels it drew, how much of
an actor is occluded, what the depth plane says. It cannot add, remove, rename or reclassify an actor. The two ways the
original system turns that into labels differ in where the join happens, not in what a label means.

![The two paths: the page's in-process override pass and the core's join with a renderer's planes](/diagrams/orig-ground-truth.svg)

*Figure 4. The left path never crosses a socket; the right path does. Notice that both end at the same class table, the
same instance encoding and the same plane formats. The shared contracts at the bottom are what make a label comparable
across the page, Unreal and Omniverse, even when the visible box or the beauty frame differs.*

The in-page path is a material override pass. Nothing in the world is re-authored: every mesh keeps its geometry and
its place in the scene graph, and each one is temporarily given a flat-id `ShaderMaterial` that writes the exact byte
the label needs. Post-processing is bypassed, so antialiasing, bloom, haze and tone mapping cannot smear a class. The
instance buffer is then read back and decoded with `id = code × 5029001 mod 2^24`, and one pass over the buffer gives
area and bounding box per id. A separate "solo" pass switches the camera to a scratch layer that only one object's
meshes are on; every override material discards fragments whose code differs, so the depth test runs against the
instance alone and its full silhouette becomes the amodal box. That pass costs about 5 ms per amodal object.

The core path is a join. The actor table and an ATRK frame carry identity, class and pose. The renderer returns RGB,
semantic, instance and depth planes for the camera the core named, plus its own label rows. The hub projects the state
through the camera, attaches the visible box and area the renderer measured, adds `actor_id` and the API-frame pose,
and converts the rows into the API's form. For Unreal the instance plane is not a general object-id pass: the client
draws a copy of each road user in an id material that only the instance capture sees, encodes the 24-bit code in the
copy's colour and its depth in alpha, and compares that depth with the full scene's. A pixel belongs to the road user
where the copy is not behind the scene. This is why instance and labels cover road users while buildings, trees and
furniture return class only.

The two paths share one class table and one encoding. The table has 37 ids, 18 of them things, and is defined once in
`client/src/perception/segRender.js`; the core parses the same rows for `map.get_semantic_classes` and `render.hello`,
and the Omniverse export writes a verbatim copy. The instance code is `code = id × 3635641 mod 2^24`, with inverse
`5029001`; zero means background or a stuff class. A semantic plane is complete over the image but anonymous, an
instance plane identifies pixels, a label row summarises one object's visible extent, and depth is geometry with no
identity in it. Confusing the four is the most common way to misread a capture. The tables are in
[Semantic classes](/reference/semantic-classes) and [Instance codes](/reference/instance-codes); the Python classes that
wrap the planes are in [Sensors](/reference/python-api/sensors).

![RGB, semantic segmentation, instance segmentation and depth from one pose](/img/orig/sensor-planes.jpg)

*The data-collection guide's four-plane capture, produced by `sensor_suite.py` at W 120th Street and Amsterdam Avenue
(`docs/data-collection.md`); the same section reports a run at this corner that labelled 140 objects and wrote masks
for 88 vehicles and pedestrians. The guide does not record the tick or seed. Look at the four panels as four
different statements: class per pixel, object per pixel, object summaries, distance. The instance panel's black
ground is stuff, not missing data.*

![The front page's aerial frame at W 125th Street and Lenox Avenue, with semantic and depth panels](/img/orig/hero-state.jpg)

*The front page's hero image (`docs/index.md`), captioned there as a frame at W 125th Street and Lenox Avenue with its
semantic segmentation and depth; the repository does not record the run behind the composite. The panels are
diagonally sliced for the page layout, so read it as an illustration of the three products rather than a pixel-aligned
triptych. Notice that the semantic panel keeps the street, the cars and the building masses as flat classes while
the depth panel keeps the geometry but none of the identity.*

Ground classes are the one place where the core deliberately does something the renderer cannot. A tile export splits
ground into a few soups: asphalt, sidewalk, curb, grass, terrain, white paint and yellow paint. Gutter, bus lane,
plaza, footpath and detectable warning are not separate meshes there, so a renderer that labels the soups can only
produce road or sidewalk. The core's streamer, by contrast, has a surface kind per 0.5 m cell. When a renderer opts in
with `ground_classes: "core"`, the hub casts each class-0 pixel through the camera into that surface and accepts the
surface's class only when the point is within 0.3 m of it. On the 2026-12-04 M0 run this cost 1,504 ms for 530,740
filled pixels on the first tick, and the `bench_ground_classes.mjs` rerun of 2026-12-05 brought the 3 m top-down case
from 967.5 ms before the fill cache to 65.7 ms warm. A filled pixel is an inference, not a measurement; the full
argument is in [Ground truth](/explanation/ground-truth).

## The Unreal client in detail

The Unreal client is the shipped protocol renderer. The plugin lives at
`ue_client/ValdradaUE/Plugins/ValdradaRender`. `FValdradaLink` runs a background socket thread, parses the same
frames and queues messages; the game thread drains the queue, then runs the streaming step and the capture step. A
capture pauses message dispatch until it is answered, because the renderer must draw exactly the state it was sent
before another state can arrive. On a reconnect it re-sends `render.hello`; the hello's outputs are `rgb` and `depth`
always, `semantic` when the semantic material's shaders are ready, and `instance` plus `labels` when the id material is
present. The maximum capture is declared as 3840 × 2160 and the tier comes from `-ValdradaTier`.

The city side is a set of Unreal packages, not the raw tiles. `Data/city.json` names the near 1 km block levels, the
128 m cell tables, the far packages, the chunks and the landmarks. A `render.load` is resolved into a near set and a far
set: every block a cell falls in draws its block level and its cells' tables; over the rest, each drawn chunk is cut
down to its children so it stays disjoint from the near blocks, with separate packages for L6 water, city ground,
bridges, landmarks and near-edge remainders. The cell table is a compact `VCEL` v1 format: a mesh path, material
overrides, flags, twelve floats per instance and optional custom floats. The client answers `render.loaded` with a
`pending` count, which is what `world.wait_until_loaded()` waits on.

The state side decodes one ATRK frame and turns it into instance slots. Vehicles of a kind are one instanced mesh, with
four wheel meshes; the record's spin rotates the wheels, its steer turns the front pair, its bend articulates a bus, and
its lamp byte becomes the first custom float of the instance so `M_client_lamp` can light the right parts. Walkers are
the photoreal crowd from `Data/crowd.json`, each a skeletal body with idle, walk and run clips played at the web
crowd's rate; a body that leaves is hidden and reused. The table holds 37 photoreal variants on 25 CARLA-converted
peds24 bodies (`Data/crowd.json`; the plugin's loader reads only `variants`, `ValdradaCrowd.cpp:40`). The peds24
materials include MetaHuman-derived parts, so the dataset-safe configuration is `--pedestrians procedural`, which draws
labelled capsules when no crowd table is present; the terms are in
[Licensing and data](/reference/licensing-and-data). Trains are rigid boxes and get no class or id copy. The id copy of
every road user follows the same slot so instance segmentation and beauty frames cannot drift apart.

![Inside the Unreal client: the link, hello, load, state, six scene captures and the instance pass](/diagrams/orig-unreal.svg)

*Figure 5. Notice that the six captures exist because a Unreal scene capture is configured per output, not per frame:
RGB with Lumen and history, depth for geometry and sky, semantic through a post-process material, albedo and normal as
denoiser guides, and an instance pass that draws only the road users' copies. The instance pass is the clever seam: it
compares the copy's depth with the full scene's to decide which pixels are visible.*

Six scene captures share one capture job. RGB uses `SCS_FinalColorLDR` with Lumen and the film look; depth uses
`SCS_SceneDepth` in centimetres and converts to metres; semantic uses a post-process material over the final colour
with antialiasing and TAA off, and treats a class-0 pixel at the far depth as sky; albedo and normal are guides for an
external denoiser; instance uses `SCS_SceneColorSceneDepth` with a show-only list of the id copies. One depth readback
serves the depth output, the semantic sky test and the instance comparison. Labels and the instance plane share one
pass: the visible set is the copy pixels whose depth is not behind the scene, the amodal set is every copy pixel of
that code, and the label row carries the visible box, area, truncated flag and the state's pose and speed. The plane is
returned as RGBA8 code bytes. The output order is the order the capture named, and the result carries per-pass timing.

![Frame 54 of the t7ArchSoffit shot rendered with Unreal Engine 5.8 and the cinematic preset](/img/orig/unreal-frame.jpg)

*Frame 54 of `t7ArchSoffit`, rendered by Unreal Engine 5.8 through Movie Render Queue with the cinematic preset at
1280 × 720 (`docs/unreal.md`). This is the offline take route, not a live capture, but it shows what the same content
looks like after the client's materials and lights are ported to Unreal. Look at the viaduct's lattice, the graffiti
wall and the glass facade: the geometry and placement are the client's; the shading is Unreal's.*

The measured cost is a first tick of 2.4–2.5 s with RGB and depth at 1280 × 720, then 0.14–0.26 s per tick on an RTX
6000 Ada at the low tier. The renderer attaches about 15 s after launch, the core is ready in 3.8 s, and
`world.wait_until_loaded()` returns 3.8 s after the camera is placed at W 120th Street and Amsterdam Avenue. The first
tick carries the one-off cost of the first frame; the steady state is the number that matters for a live session.
The known gaps are no rain, street lamps that cast no light at night, rigid trains and walkers without bags. They are renderer
limitations, not state limitations, and the same actor ids and labels survive them.

The offline route is a different contract, and conflating the two is a common mistake. Blender Cycles and Unreal's
Movie Render Queue render a recorded take's USD, not a live `render.*` session. The take folder holds the geometry,
materials, textures, lights, camera and per-frame movers; every material carries a `UsdPreviewSurface`, and a recognised
material also carries a `bx` tag that a renderer can rebuild. An offline renderer may be a day behind the client's look
and still be correct because the take is frozen. A live renderer cannot: its state must be the tick's state. The split
is described in [Rendering clients and the alternatives](/explanation/rendering-clients) and
[USD scene layout](/reference/usd-scene-layout).

## Streaming is three regions

The runtime does not load "the city". It maintains three regions with different jobs and different radii. The
simulation ring is a ring of 512 m tiles, loaded within 1,000 m of the spectator and unloaded beyond 1,320 m plus a
0.7-tile margin; in the core the load is synchronous inside a step, so the simulation never sees a half-loaded
neighbourhood; the page assembles one tile per frame, which changes when a tile arrives, not what it contains. The
draw set is the renderer's city: 128 m cells around each camera, a tier grid of 5 × 5, 7 × 7, 9 × 9 or 11 × 11 cells,
L4–L6 chunks with hysteresis and 0.45 s fades, and the persistent L6 tier and landmarks. The actor region is a 300 m
radius around the view, the spectator when it is far from it, and every listening camera; parked vehicles and signal
heads get 50 m more, train cars 300 m more.

The independence is deliberate. The simulation needs tiles for lanes and surface kinds, the renderer needs cells and
chunks for geometry, and the socket needs only the actors near a camera. A single radius would either load too much
city for the simulation or send too few actors for the renderer. It also produces a failure that looks like a bug: a
camera can see a beautifully drawn street with no traffic because the street is in the draw set but the actor region is
centred on a different point. That is the design working as intended. The three regions, their constants and their
measured effects are in [Streaming and regions](/explanation/streaming).

## What this architecture costs

The original system is not free of trade-offs, and most of them are consequences of the separations above.

- **Two hosts.** The page and the core share modules but not a frame loop. A new simulation feature must be wired into
  both, and the two can drift when a module starts depending on something the shim does not provide. The parity tools
  exist because of this risk.
- **A transport hop.** A live session pays a socket round trip for every state and every capture. The M1 acceptance split is
  visible in the numbers: core, transport and state took 109 ms at p50 and 173 ms at p95, next to a 100.5 ms capture.
  That is practical at the tested scale, not a promise for every machine.
- **JavaScript in the core.** The core carries three.js for scene storage even though it never renders, and it is
  slower than a native simulation for the same work. The project accepts this because the simulation is kinematic and
  bounded at hundreds of vehicles and walkers, and because a native core would duplicate every model.
- **A heavy renderer.** Unreal is tens of gigabytes installed and takes seconds to a first frame. The browser is
  lighter but cannot attach to the core; the cell cache that the protocol's streaming units expect is a
  development-machine path, not a repository asset.
- **Uneven determinism.** The same build, seed, tiles, step count and call sequence reproduce a take; different
  platforms, code changes, asynchronous mode and renderer beauty frames do not. The contract and its limits are in
  [The simulation core](/explanation/simulation-core).

The alternatives were considered and rejected for reasons that still hold. One renderer for everything would remove
the transport hop but tie the state to one engine and make headless batches impossible without a GPU. Attaching the
browser page to the core was tempting because the page already draws every plane, but the page is built around its own
in-process sims and has no `render.hello`/`render.state` path, and a browser's frame scheduling is a poor fit for a
synchronous server renderer. A native core would be faster but would duplicate every rule. Precomputing takes would be
perfectly repeatable but would remove closed-loop interaction. The original architecture chooses one simulation and
replaceable projections, and pays for it in transport, duplication of the host loop and a heavy production renderer.

::: warning What the figures do not record
The browser first-frame and four-plane images are the project's guide figures (`docs/quickstart.md`,
`docs/data-collection.md`); their capture dates, seeds and ticks are not recorded. The M1 tick numbers are from the
Omniverse acceptance runs (RTX 3090, 1280 × 720), not a browser or Unreal benchmark; the Unreal timing figures come
from its own smoke test on an RTX 6000 Ada. The measurements are comparable in shape, not like-for-like across GPUs.
:::

## Where the story continues

The original system answers "what exists, what moves, and how is it projected". The later Omniverse client keeps the
same core, the same actor table and the same class table, and replaces the renderer half with an Isaac Sim/Kit process
that opens a USD stage. Its architecture is the subject of
[Architecture with Isaac Sim, Kit and Replicator](/explanation/omniverse-architecture); the USD scene, the primitives
and the label mapping are in [USD scene layout](/reference/usd-scene-layout).

For the runtime detail behind this page, read [The world model](/explanation/world-model),
[The simulation core](/explanation/simulation-core), [Ticks and time](/explanation/tick-and-time),
[Actors](/explanation/actors) and [Streaming and regions](/explanation/streaming). For the contracts, read
[The wire protocol](/reference/wire-protocol), [The render protocol](/reference/render-protocol),
[Actor tracks](/reference/actor-tracks), [Semantic classes](/reference/semantic-classes) and
[Measurements](/reference/measurements).
