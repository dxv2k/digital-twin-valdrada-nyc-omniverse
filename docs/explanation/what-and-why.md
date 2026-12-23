---
title: What Valdrada is and why
kind: explanation
---

# What Valdrada is and why

Valdrada simulates New York City for generating labelled sensor data. A Node.js core (`core/serve.mjs`) moves
cars, pedestrians, signals and trains through a city compiled from public records; an Omniverse renderer draws camera
images; your Python script (`spatialtwin`) spawns actors, steps time and reads RGB, depth, semantic and instance
images and per-object labels.

```mermaid
flowchart LR
  REC["public records<br/>NYC Open Data, OSM, USGS"] --> COMP["build/pipeline/compile.mjs"]
  COMP --> TILES["data/tiles<br/>3,532 near, 261 far"]
  TILES --> CORE["core<br/>core/serve.mjs"]
  TILES --> USDX["export/*.py"]
  USDX --> USD["out/usd, out/usd_full"]
  PY["Python script<br/>spatialtwin"] <-->|"TCP port 2000"| CORE
  CORE -->|"render.load, render.state,<br/>render.capture"| REN["Omniverse renderer<br/>run_omniverse.py"]
  USD --> REN
  REN -->|"RGB, depth, semantic,<br/>instance, labels"| CORE
```

The core simulates and answers API calls. It draws nothing and needs no GPU. The renderer draws what the core tells it to
and returns the pixels. Without a renderer the map, building queries, spawning, traffic and recording all still work
([The simulation core](/explanation/simulation-core)).

![Four panels from one camera: RGB, semantic classes, tinted overlay, grayscale depth](/img/exB/ground-truth-planes.jpg)

*Omniverse showcase run 2026-12-05 (`renderer/tests/acceptance/showcase.py`, view 4), 1280 x 720: RGB, semantic class colours, the
semantic tint over RGB, and depth in metres. The four planes come from one camera at one tick.*

## What a label is made of

A label for one object in one frame joins two sources:

| Part | Source | Where |
|---|---|---|
| actor id, kind, 3D pose | the core's actor tables, sent as `render.state`; the renderer derives the class from the kind name | [Actors](/explanation/actors) |
| pixel box, occlusion ratio, depth | the renderer's instance and depth passes for that camera | `valdrada_omni/labels.py` |
| class names and colours | one table, `renderer/semantic_classes.json`, read by the core, the renderer and `world.get_semantic_classes()` | |
| road, sidewalk and other ground classes | the core assigns them to pixels whose depth puts them on the simulation's ground surface, when the renderer's hello asks (`ground_classes`; Omniverse does) | `core/api/render.mjs` |

Consequences: an actor with no pixels still exists in the core and can be queried; a label under the camera's `min_pixels`
is omitted; a renderer that cannot produce a requested output returns an error (`needs_renderer`) instead of a blank
frame ([Ground truth](/explanation/ground-truth)).

## Where the city comes from

`build/pipeline/compile.mjs` joins NYC Open Data (building footprints, MapPLUTO tax lots, facade filings, street
centrelines, tree census, hydrants), NY State data (subway entrances), OpenStreetMap (colours, gap-filled footprints), USGS
elevation and other sources into binary tiles. Each source, its dataset id and the fields used are in `DATA_SOURCES.md`.

| Fact | Value |
|---|---|
| Near tiles | 3,532 of 512 m, 1,085,937 buildings, all five boroughs |
| Far tiles | 261 of 2,048 m, simplified skyline |
| Traffic and walker routes | the compiled street centreline graph |
| Building identity | name, BIN, BBL, use, class, address from `data/data/buildings_meta/` (`world.get_building_at`) |

The compiler writes records; facade geometry is built from them by `export/tile_to_usd.py`. Records are incomplete in
places (footprints gap-filled from OpenStreetMap, inferred heights, hand-patched areas), which
[The world model](/explanation/world-model) lists.

![Omniverse capture 55 m above a junction: four blocks of roofs, painted turn lanes and traffic](/img/exA/omni-aerial-rgb-6.jpg)

*Omniverse showcase run 2026-12-05, view 6. Streets, buildings and trees come from the tiles; traffic and pedestrians are
simulated.*

## What it replaces

| Alternative | What it gives | What Valdrada does differently |
|---|---|---|
| CARLA | physics-based driving, authored towns, many sensors | borrows CARLA's Python object model (`Client`, `World`, `Map`, blueprints, `spawn_actor`, `Sensor.listen`, `world.tick`) so scripts look the same; it uses none of CARLA's server, RPC protocol, maps or physics |
| Real-world logs | the true sensor distribution | a log replays one recording: you cannot move a pedestrian or change a signal phase and run it again. Valdrada covers those scenarios and does not replace logs |
| Image-based auto-labelling | cheap labels for any frame | labels come from actor tables and a renderer pass, not from a detector's guess |

## Reproducibility and the two-process split

The same tiles, `--seed` and sequence of API calls give the same actor positions on the same machine, and a recorded take
is byte-identical; RGB pixels still differ because of renderer sampling ([The simulation core](/explanation/simulation-core#reproducing-a-run)).

The simulation code started as a browser application in JavaScript. This branch runs it in Node without a screen, with
`core/env/shim.mjs` supplying the few browser features it touches; the renderer is a separate process, which adds one
network hop per tick. The hop alone was not measured. The M1 run (634 vehicles and 520 walkers) took a median 109 ms for
the core's step, building the state, the transport and the renderer applying it, next to a 100.5 ms capture
([Measurements](/reference/measurements)).

![Omniverse frame at W 120th St and Amsterdam Ave: RGB and the semantic plane of the same frame](/img/exA/omni-rgb-1.jpg)

*Omniverse showcase run 2026-12-05, view 1: street level, 45 m south of the light (`valdrada_omni` 0.1.0, 60 ambient
vehicles, 120 ambient walkers).*

![The semantic plane of the same frame: road purple, sidewalk magenta, cars navy, pedestrians crimson, vegetation olive](/img/exA/omni-sem-1.jpg)

*Semantic plane of the frame above.*

## What it does not do

| Not present | Instead |
|---|---|
| vehicle physics | kinematic motion on a lane graph; only `hero` / `arcade` vehicles use a collision body |
| lidar, detection radar, IMU, GNSS, collision and lane-invasion sensors | five camera blueprints: `rgb`, `semantic_segmentation`, `instance_segmentation`, `depth`, `bounding_boxes`; one UWB radar, `sensor.radar.uwb`, that returns channel impulse responses of a `static.patient` ([How the UWB radar works](/explanation/uwb-radar)); plus `get_obstacle_ahead` |
| Traffic Manager, CARLA recorder, OpenDRIVE, other maps | autopilot on the built-in model; takes in `ATRK` format; one city |
| renderer-independent pixels | materials, lighting and sampling are the renderer's |

## Next

[The world model](/explanation/world-model) describes the tiles. The shortest way to see a frame is the
[first-frame tutorial](/tutorials/first-frame). Milestones and open risks of the renderer:
[Omniverse status and open risks](/explanation/omniverse-status-and-risks).
