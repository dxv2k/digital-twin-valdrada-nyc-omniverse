---
title: The simulation core
kind: explanation
---

# The simulation core

The simulation core is a headless Node process that owns the city's moving state and answers the Python API. It is not
a rendering server with the graphics turned off, and it is not a thin wrapper around a game engine. It runs the same
traffic, pedestrian, signal and train models as the browser client, without a page, a mesh or a GPU. Understanding why
that separation exists is the key to understanding the rest of the system.

## The split

Valdrada has two kinds of process. The core simulates. A renderer draws. The contract between them is the
`valdrada.render/0` protocol.

The core decides what exists, where it is, how it is classed and when it moves. It also decides which parts of the
city are resident and which cameras are asking for a capture. A renderer holds the city's content, draws the state at
a tick and answers capture requests with pixels, depth and labels. A renderer may choose its materials, culling, level
of detail and temporal filtering. It may not create an actor, move one, resize one or change its class.

That division is the reason the same actor id survives a renderer swap. It is also the reason a dataset recorded
through Unreal can be checked against the same take rendered in Omniverse: the state and the labels should agree even
where the beauty frames do not.

## What the core actually is

`tools/core/serve.mjs` starts a Node process that imports the browser client's simulation modules directly. Traffic,
pedestrians, signals and trains are the page's own files. The browser globals those modules touch are supplied by
`core/env/shim.mjs`: `fetch` reads files from `client/public/`, a canvas is an inert object, and `Math.random` is a
seeded generator. No mesh is loaded. Fleet kinds are read from each GLB's JSON chunk for size, hubs, wheelbase,
turntable pivot and plan box; a walker's "mesh" is an instance-matrix store with gait state, not a skin.

On top of that world, `core/api/session.mjs` runs the page's API module, `client/src/api/bridge.js`, unchanged. The
same code that serves the Python API inside the Electron client serves it here, against the headless world. The TCP
half is `core/api/server.mjs`; the renderer half is `core/api/render.mjs`.

The core is therefore not a reimplementation. It is the page's simulation with a different host. That is a deliberate
trade: the models do not have to be written twice, and a page query flag that changes the simulation changes it in
both hosts. The cost is that the headless host has to emulate enough of the browser for the modules to run, and the two
hosts can drift if a module starts depending on something the shim does not provide. The parity tools exist because of
that risk.

## What the core owns

The core owns the clock and the simulation time. It owns the traffic vehicles, their pools and parked records, and the
signalised junctions. A junction's red, amber or green is a function of `traffic.time`, not a stored per-signal object.
It owns the pedestrians and their gait. It owns the trains, which are closed-form timetable runs on the simulation
clock. It owns API actors, sensors, cameras, blueprints and map queries. It owns the streaming decisions for the
simulation ring and the load set sent to renderers. It owns the time of day and rain values that are visible to the
simulation. It owns the recorded take.

It does not own the look. LOD selection, temporal history, materials and post-processing belong to the renderer. The
core says what is resident and which camera to draw from; the renderer decides how to draw it. The core also does not
serve sensor pixels. When no renderer is attached, `sensor.listen` fails with `needs_renderer`; the sensor can still
be spawned, attached and moved, and its pose is the core's.

This ownership list is the answer to a common confusion: the core is not "the server" in the sense of a web service
that happens to have a simulation inside. It is the authoritative state, and the API and the render protocol are two
views of that state.

![Module map of core and the data each module owns](/diagrams/exA-core-modules.svg)

*The core's files grouped by what they own. `api/server.mjs` owns the TCP framing and per-connection order;
`api/session.mjs` runs the page's `bridge.js` and owns API actors, sensors and cameras; `sim/world.mjs` owns `dt`,
`W.frame` and simulation time; the fleet, rig and pathcam modules own vehicle motion state, gait phase and the take
camera. On the right, `world/streamer.mjs` and `world/simTile.mjs` own tile residency and the lane graph,
`streaming/stream.mjs` owns the load set, and `api/render.mjs` and the track modules own the two outward views. Notice
that no box on the right owns a pixel.*

## Why headless

A headless core can run on a machine with no GPU. That matters for dataset generation, where the expensive part is
often a batch of takes rather than an interactive session, and for testing, where a deterministic state is more useful
than a frame. It also means the simulation can run while a renderer is restarting, and a renderer can attach or detach
without stopping the city.

More importantly, headless makes the state the product. If the simulation lived inside the renderer, the renderer's
frame rate, culling and content pipeline would become part of the simulation's semantics. A dataset would depend on
which engine recorded it. The split keeps those concerns apart: the state is whatever the core computed, and a
renderer is a projection of it.

The split is not free. A live session pays a transport hop for every state and every capture, and the core has to
serialize enough state for a renderer to draw without running the simulation. The measured cost is visible in the M1
run: core, transport and state together took 109 ms at p50 and 173 ms at p95 for 634 vehicles and 520 walkers, next to
a 100.5 ms capture. That is not a core-only benchmark, and it is not a promise for every machine, but it shows the
separation is practical at the scale the project targets. The numbers are collected in
[Measurements](/reference/measurements).

## Why Node and the page's own modules

The browser client is where the city is authored and where the simulation was first written. Rewriting the traffic
and pedestrian models in C++ for a standalone server would give more headroom, but it would also create a second
implementation of every rule: car following, signal phasing, walker gait, spawning, routing. The two would drift, and
the page and the core would disagree about what a tick means.

Using Node and importing the page's modules keeps one implementation. It also keeps the page query as the simulation's
configuration language: a flag such as `?crowd=0` or `?pedtarget=N` changes the simulation in both hosts because both
read the same query. The core builds that query exactly as the Electron host does, including the start position in tile
metres, the spectator height, the time of day and the population targets.

The trade-off is real. JavaScript is slower than a native simulation for the same work, and the core carries three.js
for scene storage even though it never renders. The project accepts that because the simulation is kinematic and the
scale is bounded: hundreds of vehicles and walkers, not a whole city's population. A native core would be the right
answer only if the models were being rewritten anyway, which would defeat the sharing argument.

## One step

A step follows the page's frame order rather than an ad-hoc order invented for the server. The shared clock advances
first, because the shader and the closed-form effects read it. The API's pre-step hook runs, then the camera controller,
then the spawn and view guards. The streamer loads the near ring synchronously inside the step, so the simulation never
sees a half-loaded neighbourhood. Traffic advances, then pedestrians, then the API's post-step hook, which includes the
renderer hub. The world's frame counter and simulation time advance last.

Two consequences matter for a renderer. The streamer is synchronous inside a step, so a step is atomic with respect to
tile residency. And the hub sends its state from the post-step hook, after the cameras have followed their parents and
after the sims have moved, which is why the state's poses match the tick even though its frame label is one behind. The
frame arithmetic is explained in [Ticks and time](/explanation/tick-and-time).

## Determinism

The core is built to reproduce a take. The same tiles, the same code, the same seed and the same step count produce a
byte-identical `tracks.atrk`. That is the contract the actor-tracks specification states, and the implementation
arranges it deliberately.

The random stream is a seeded sfc32 generator, seeded through splitmix32. The boot order is fixed: the world awaits the
data the models need before a tile can be read, so arrival timing cannot reorder the simulation. Tile loading is
ordered nearest first, then by key, and synchronous inside a step. The simulation stream is reseeded after
construction, because three.js consumes `Math.random` for object UUIDs and the number of meshes built during boot would
otherwise shift the models' draws. It is reseeded again once the start ring is loaded. The step is fixed: same `dt`,
same step count, same tiles, same seed.

The limits are as important as the guarantee. Determinism is per build and per platform, not across code changes or
across operating systems. Asynchronous mode is wall-time driven and is not expected to match a synchronous run. Your
call sequence is part of the state: spawning consumes randomness for colours and walker skins, so two scripts that
spawn in a different order are different runs. Renderer pixels are only partly reproducible; labels and depth are
expected to be stable for the same script in Omniverse, while RGB is not, because sampling and denoisers are
stochastic.

::: warning
"Deterministic" here means reproducible for the same build, platform, seed and call sequence. It does not mean that a
take recorded on one machine replays byte-for-byte on another, and it does not cover asynchronous mode or renderer
beauty frames.
:::

## The API and the renderer hub

The core exposes one TCP port with a length-prefixed framing: a 32-bit big-endian length, a one-byte kind and a
payload. JSON messages carry requests and events; binary blobs carry ATRK frame blocks and capture planes. The Python
client speaks that protocol. A renderer speaks the same framing, with `render.hello`, `render.load`, `render.state` and
`render.capture` on top.

The hub is per core, not per renderer. It holds the load set, the per-tick state and the capture dispatch. Each capture
goes to the renderer that serves the most of that sensor group's outputs. Several renderers may be attached at once,
but one capture is answered by one of them. A renderer that cannot serve an output returns `unsupported_output`; the
core maps that to `needs_renderer` rather than inventing a plane.

The class table is owned by the core. It is defined once in `client/src/perception/segRender.js`, sent in
`render.hello`, served as `map.get_semantic_classes()` and exported to the Omniverse client's checks. That is why the
package, the sensor plane and the API agree on class ids by construction.

## The two hosts

There are two ways to run the simulation. The packaged Electron server runs the page and exposes the same TCP API; it is
the release host. `tools/core/serve.mjs` runs the simulation without a page; it is the standalone, display-free host
used for takes, batches and tests. They share the models and the API module, but they do not share the frame loop: the
page uses `requestAnimationFrame` and its own streaming, while the core uses queued frames, a synchronous streamer and
the `--idle-fps` pump.

That is the main architectural risk in this part of the system. Two hosts mean two places where a frame can be
scheduled, two places where a tile can arrive, and two places where a new simulation feature must be wired. The
project mitigates it with shared modules, a shared page query and parity checks, but it cannot make the risk disappear
without collapsing the two hosts into one. The standalone core exists because a GPU-free host is worth that cost.

## Alternatives and what they would cost

Running the simulation inside the renderer would remove the transport hop and make captures cheaper. It would also tie
the state to one engine's tick, make headless batches impossible without a GPU, and make a dataset depend on the
renderer that produced it. The page does run the simulation in-process for interactive work; that is a different use
case, not a replacement for the core.

Writing a native core would give more CPU headroom and a smaller memory footprint. It would also duplicate every model
and every page-query branch, and the duplication would be hard to keep honest. The Node core is the cheaper way to
keep one simulation.

Precomputing takes and replaying them would make rendering cheap and perfectly repeatable. It would also remove
closed-loop interaction: no spawning, no controls, no sensor feedback. The take format exists for offline rendering,
not as the only way to run the city.

## What the core does not do

It does not draw. There is no WebGL context, no scene-graph traversal and no material; `engine.getContext()` returns a
stub that says so. The three.js objects the models write into are instance storage.

It does not load meshes. Fleet kinds come from the GLB JSON chunk; tiles become simulation records; the walker rig has
no skin.

It does not serve sensor pixels. It groups and times captures and converts a renderer's labels into the API's form,
but the pixels come from a renderer.

It does not run vehicle physics. Traffic and walkers are kinematic. There is no PhysX, no tyre model and no force API.
The `hero`/`arcade` body in play mode is a limited dynamic exception, not a physics engine.

It does not decide the look. LOD, materials, temporal history and post-processing belong to the renderer.

Those exclusions keep the core small enough to run headless and make the state simple enough to reproduce. They also
define what a renderer must supply, which is the subject of
[Rendering clients and the alternatives](/explanation/rendering-clients).

## Where to go next

If you want the runtime detail behind the step order, read [Ticks and time](/explanation/tick-and-time). If you want
the data the core reads, read [The world model](/explanation/world-model). If you want the contract a renderer
implements, read [The render protocol](/reference/render-protocol).
