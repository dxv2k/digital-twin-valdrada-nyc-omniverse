---
title: What Valdrada is and why
kind: explanation
---

# What Valdrada is and why

Valdrada is a city-scale digital twin of New York City, compiled from public records and simulated as a set of moving
actors. Its purpose is to produce labelled sensor data and closed-loop scenarios at a scale and with a consistency that
manual annotation cannot reach. The important design choice is not the renderer, the city model or the API shape. It is
the claim that the simulator's state, not the image, is the ground truth.

## The problem

Perception, prediction and planning models need frames with labels. The labels have to agree with each other over time:
a pedestrian's box, instance id, occlusion ratio and depth must refer to the same body in every frame, through
crossings, turns and partial visibility. A dataset assembled from still images and separate annotations rarely keeps
that agreement. An annotator sees an occluded leg and guesses; a detector sees a blur and invents a box; a depth
network sees a textureless wall and returns a plausible but wrong surface.

The usual alternatives each solve part of the problem and leave another part open. Real-world logs have the right
sensor distribution but a fixed route, a fixed weather, an expensive annotation budget and no way to ask what an
occluded actor was doing. A driving simulator gives control and state, but its city is authored content, and its
vehicle dynamics are the point. An image-based auto-labeller gives cheap labels, but its errors are correlated with the
same visual ambiguities that make the image hard in the first place.

Valdrada takes a different starting point: build the city from records, simulate it, and emit labels from the
simulation's own actor table. The renderer then projects that state into pixels. When the image and the state disagree,
the state wins.

![Original project banner: one simulated frame split into RGB, semantic and depth](/img/exA/original-hero.jpg)

*The original project's banner frame at W 125th St and Lenox Ave, cut into RGB, semantic and depth strips from one
simulated frame. Notice that the three strips share the same geometry: the label planes are not a second photograph or
a second scene. Composed by `tools/figures/compose.mjs`; source `docs-vitepress/assets/figures/hero.jpg`.*

## The premise: state is the truth

A vehicle at a tick has an id, a kind, a pose, a speed, wheel state and a lamp byte whether or not a camera sees it. A
walker has a body variant, a gait phase and a speed even when it is behind a tree. Those records live in the core's
actor table. A renderer adds visibility: which pixels it drew, how much of an actor is occluded, what a depth plane
says. It cannot add, remove, rename or reclassify an actor.

This is why a label survives a renderer swap. The same actor id, class and 3D pose could be checked in three.js,
Unreal and Omniverse; the visible pixel box and the occlusion ratio change, and some renderers supply more pose fields
than others. This branch ships Omniverse, and the records are readable with no renderer at all. It is also why the system can make statements that an image cannot: an actor that is completely hidden still
exists, a label below the minimum pixel count is omitted rather than destroyed, and a depth plane that lags the colour
frame changes the pixels but not the actor's pose.

![One actor record projected by three renderers](/diagrams/exA-state-and-renderers.svg)

*The actor table is the only place an actor's identity, class and pose exist. Each renderer receives the same state and
adds visibility; the pixel box, occlusion ratio and depth are its observations, not new facts about the actor. Notice
that the class table is owned once by the core, so a class id means the same thing in every renderer that reads it.*

The premise has limits, and the documentation states them rather than hiding them. Visibility is renderer-dependent. A
class can be supplied by the renderer or filled by the core from the simulation's ground surface, and those are not the
same kind of statement. A renderer that cannot serve an output must return an error, not a black frame. The full
consequences are in [Ground truth](/explanation/ground-truth).

## Why public records

Valdrada compiles NYC Open Data, New York State data, OpenStreetMap, USGS elevation, NOAA charts and a small number of
research inventories. Building footprints, tax lots, facade filings, street centerlines, tree censuses, hydrants,
subway entrances, parks and borough boundaries become the city's geometry and its street network. The street network is
what the traffic and pedestrian models actually run on, so the simulation is grounded in the real lane graph rather
than in an artist's blockout.

Compiling records has three practical consequences.

The first is traceability. Every compiled element has a source in the dataset register, down to the dataset id and the
fields taken. A reviewer can ask why a particular building has a particular height or facade, and the answer is a
record, not a modelling decision.

The second is coverage. The near city covers all five boroughs: 3,532 tiles of 512 m and 1,085,937 buildings, with
coarser far tiles for the skyline. No team could author that by hand at the detail needed for a street-level camera.
The compiler does the boring part; the renderer generates the architectural detail that records do not contain.

The third is that the city can be rebuilt when the records change. A new building footprint or a corrected street
centerline is a compiler input, not a hand edit in a scene file. The cost is that records are messy: some footprints
are missing or wrong, some lots have no useful height, and some areas need gap filling from OpenStreetMap or a
hand-authored registry. Those compromises are documented in the world model and the data-sources register rather than
papered over.

![Six original project frames from one compiled city](/img/exA/original-gallery.jpg)

*The original project's six-frame gallery: 5th Avenue at 42nd Street at golden hour, 125th Street and Lenox Avenue,
Times Square at night, the brownstones of W 121st Street, rain under the elevated line in Williamsburg, and Low Library
from College Walk. Notice that the streets, buildings and trees come from the compiled records while time of day,
weather, traffic and pedestrians are simulated; this is one city, not six authored levels. Composed by
`tools/figures/compose.mjs`; source `docs-vitepress/assets/figures/gallery.jpg`.*

## Why not the obvious alternatives

**CARLA.** CARLA is the reference point for the API, not the engine. Valdrada borrows CARLA's Python object model —
`Client`, `World`, `Map`, blueprints, `spawn_actor`, `Sensor.listen`, synchronous `world.tick` — because that model is
familiar to the driving-simulation community and makes scripts portable in shape. It does not use CARLA's server, RPC
protocol, maps or physics. CARLA's value is a physics-first driving simulator with a broad sensor suite and authored
towns. Valdrada's value is a city assembled from the records of one real city, with a renderer-neutral state layer.
Using CARLA would mean giving up the record-driven city; rebuilding the city inside CARLA would mean maintaining a
second content pipeline and inheriting an engine's tick and content model. The API resemblance is deliberate; the
engine resemblance is not a goal.

**Real-world datasets.** Logs from instrumented vehicles have the sensor distribution no simulator matches. They also
have a fixed route, a fixed time of day, fixed weather, and annotations that are expensive, sparse and sometimes
inconsistent. More importantly, a log cannot answer counterfactuals: it cannot move a pedestrian, change the
signal phase, add a vehicle or replay the same scene with a different renderer. Privacy and licence terms add another
constraint. Valdrada is not trying to replace those datasets; it is trying to cover the scenarios and labels that logs
cannot.

**Image-based auto-labelling.** Detectors and segmentation models can label an enormous number of frames cheaply. Their
errors are exactly the errors that matter here: occlusion boundaries, small distant actors, depth ambiguity, identity
switches over time. A label derived from pixels is a statement about pixels. Valdrada derives the actor's identity and
pose from the simulation and uses the renderer only for visibility. That does not make the pixels perfect, but it makes
the source of each part of a label explicit.

**Game-engine capture.** A photoreal game can produce convincing frames and may expose some scene state. Its content is
licensed for its own purposes, its state is not designed as a measurement surface, and reproducing a frame exactly is
usually not a supported operation. Valdrada's renderers may be less photoreal, but the state behind the frame is
available, versioned and reproducible.

None of these alternatives is obsolete. They optimise for different questions. The choice here is to optimise for
labelled, repeatable, queryable city scenarios, and to accept the cost of building and maintaining a compiler and a
simulation core.

## One state, many pictures

The same city renders in three engines and exports to a fourth path. This is not a rendering project with a simulation
bolted on. It is a simulation project whose renderers are replaceable. The core does not load a mesh or draw a frame;
a renderer does not step the simulation or move an actor. The protocol between them is the contract.

![Original ground-truth figure at W 120th St and Amsterdam Ave](/img/exA/original-sensors.jpg)

*The original project's ground-truth figure at W 120th St and Amsterdam Ave: RGB, semantic, instance boxes and depth
from one synchronous scene state, with a 17-class legend. Notice the solid boxes for visible extent and the dashed
boxes for the amodal extent, including the occluded part. This is the premise drawn as a figure: the labels are
rendered from the state, not annotated afterwards. Composed by `tools/figures/compose.mjs`; source `docs-vitepress/assets/figures/sensors.jpg`.*

That division is what makes a dataset portable. A frame recorded in Unreal could be checked against the same take
rendered in Omniverse; the state and labels should agree, while the beauty frame may not. It also means a renderer can
be added without changing the Python API, and a new sensor output can be added without teaching every renderer a new
simulation rule.

![Omniverse beauty frame at W 120th St and Amsterdam Ave](/img/exA/omni-rgb-1.jpg)

*Our Omniverse client, showcase run 2026-12-05, view 1: street level 2.2 m above the centre line, 45 m south of the
light, looking north; frame 6 at 0.3 s. The run used `valdrada_omni` 0.1.0 with 60 ambient vehicles and 120 ambient
walkers. Notice the same junction as the original ground-truth figure above, but a different camera, renderer and
moment; only the actor records are the common source.*

![Semantic plane for the same Omniverse frame](/img/exA/omni-sem-1.jpg)

*The semantic plane of the frame immediately above, same showcase run and view. Road is purple, sidewalk magenta, cars
navy, pedestrians crimson, vegetation olive. The pixels differ from the original figure because the renderer
and camera differ; the actor ids, classes and 3D poses behind both come from the core's actor table.*

The split has a cost. The simulation modules still expect a browser environment, so the headless host carries a shim
for the globals they touch; keeping that shim honest is ongoing work, and the integration checks exist because of it.
The design accepts that cost in exchange for a simulation that runs on a machine with no GPU and a renderer that can be
swapped without re-running the city's logic.

## Scope and non-goals

Valdrada is a synthetic-data and scenario simulator, not a general-purpose driving simulator. The Python API is
CARLA-modelled, but it is not CARLA's package, RPC protocol or server. The reference pages state the exact surface, but
the important exclusions belong in the mental model.

- There is no vehicle physics. Traffic and walkers are kinematic. A vehicle follows a lane graph with car-following and
  signal logic; it has no tyre model, suspension, gearbox or force API. The `hero`/`arcade` body in play mode is a
  limited exception, not a physics engine.
- There are no lidar, radar, IMU, GNSS, collision or lane-invasion sensors, and no Traffic Manager, CARLA recorder,
  OpenDRIVE import/export or alternate maps. The sensors are camera outputs: RGB, semantic, instance, depth and
  bounding boxes, plus the obstacle query.
- There is one city. It is New York, and the map is queried through the compiled tiles. The project does not offer a
  world-loading API or a second map.
- Realism is renderer-specific, not a core guarantee. Materials, lighting and temporal filtering belong to each
  renderer; the core owns the state. Renderer differences are expected and measured rather than hidden.
- Detail is uneven by design. Some areas are authored in detail, some are generated from records, and some are gap
  filled. The data-sources register and the per-area pages are the authority on which is which.
- It is a lane-level traffic simulation with car-following and signals, not a vehicle-dynamics simulator. The
  dataset's value is in consistent labels, controlled scenarios and renderer-independent state.

Those exclusions are not temporary gaps in the documentation. They are the boundary that keeps the core small enough to
run headless and the state simple enough to reproduce. The Omniverse backend's milestone limits and the measured tick
costs are in [Omniverse status and open risks](/explanation/omniverse-status-and-risks); the exact API surface is in
[the Client and World reference](/reference/python-api/client-and-world).

## The shape of the system

```mermaid
flowchart LR
  R["Public records<br/>NYC, NY State, OSM, USGS, NOAA"] --> C["City compiler<br/>tiles, cells, LOD chunks"]
  C --> K["Headless core<br/>state, clock, actor table"]
  P["Python client"] <-->|"TCP API"| K
  K -->|"state and capture requests"| D["Renderer<br/>Omniverse, or none"]
  D -->|"pixels, depth, labels"| K
  K --> T["Takes and datasets"]
```

The compiler turns records into a city. The core turns the city plus a seed and a step count into state. A renderer
turns state into pixels. The Python API exposes the state and the pixels together, and a take freezes the state so it
can be replayed without the simulation.

The next page, [The world model](/explanation/world-model), follows the first arrow: what the records become before
anything moves. If you want to see the system run before reading the rest, the
[first-frame tutorial](/tutorials/first-frame) is the shortest path.
