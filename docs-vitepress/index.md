---
layout: page
title: Valdrada Developer Docs
titleTemplate: ':title'
description: A digital twin simulator of New York City, with an Isaac Sim / Omniverse renderer. Features, tutorials, how-to guides, reference and explanation.
---

<div class="vd-home vp-doc">

<div class="vd-hero">
<div class="vd-hero__body">
<img class="vd-hero__mark no-zoom" src="/logo.svg" alt="">
<h1 class="vd-hero__title">Valdrada</h1>
<p class="vd-hero__tag">A digital twin simulator of New York City — with an Isaac Sim / Omniverse renderer</p>
<p class="vd-hero__lead">Valdrada simulates New York City and returns labelled camera images of it. A Node.js program, the core, moves traffic, pedestrians, signals and trains through 1,085,937 buildings compiled from public city records and answers a Python API (<code>spatialtwin</code>, modelled on CARLA). An Isaac Sim 4.5 renderer attached to the core draws RGB, depth, semantic and instance images and per-object labels from the actor poses the core sends it.</p>
<div class="vd-hero__buttons">
<a class="vd-btn vd-btn--primary" href="/how-to/run-omniverse-renderer">Connect Python to Omniverse</a>
<a class="vd-btn" href="/tutorials/first-frame">Quick start</a>
<a class="vd-btn" href="/features/">Features</a>
<a class="vd-btn" href="/reference/python-api/client-and-world">Python API</a>
<a class="vd-btn" href="/data/">Data</a>
</div>
</div>
<div class="vd-hero__shots">
<img class="vd-hero__shot" src="/img/home/hero_omniverse.jpg" alt="An Omniverse frame at W 120th St and Amsterdam Ave in Harlem, sliced into its RGB image, its semantic segmentation and its depth">
<p class="vd-hero__shotcap">One frame at W 120th St and Amsterdam Ave as RGB, semantic segmentation and depth, drawn by the Omniverse renderer (depth colour-mapped for display).</p>
</div>
</div>

<div class="vd-cards">
<a class="vd-card" href="/features/"><span class="vd-card__kicker">Features</span><span class="vd-card__title">What Valdrada can do</span><span class="vd-card__text">One page per capability: its controls, defaults, limits and whether the core or the renderer produces it.</span></a>
<a class="vd-card" href="/tutorials/"><span class="vd-card__kicker">Tutorials</span><span class="vd-card__title">I am new</span><span class="vd-card__text">Three tutorials in order: a first rendered frame, semantic and depth images, a recorded taxi drive.</span></a>
<a class="vd-card" href="/how-to/"><span class="vd-card__kicker">How-to guides</span><span class="vd-card__title">I have a goal</span><span class="vd-card__text">Numbered steps: install and start, capture images, spawn and drive a vehicle, export USD, fix a hang.</span></a>
<a class="vd-card" href="/reference/"><span class="vd-card__kicker">Reference</span><span class="vd-card__title">I need the exact facts</span><span class="vd-card__text">Python signatures, wire and render protocol messages, flags, class tables and measured timings.</span></a>
<a class="vd-card" href="/explanation/"><span class="vd-card__kicker">Explanation</span><span class="vd-card__title">I want to know how it works</span><span class="vd-card__text">The core, the tick, streaming, how labels are produced, the USD export and the renderer's internals.</span></a>
<a class="vd-card" href="/data/"><span class="vd-card__kicker">Data</span><span class="vd-card__title">Where the city comes from</span><span class="vd-card__text">Each source dataset and the field it becomes, building records, licences, acknowledgements, citation.</span></a>
</div>

<div class="vd-stats">
<div class="vd-stat"><b>1,085,937</b><span>buildings in the five boroughs</span></div>
<div class="vd-stat"><b>3,532</b><span>near tiles of 512 m (plus 261 far tiles of 2,048 m)</span></div>
<div class="vd-stat"><b>3</b><span>programs on one TCP port: your script, the core, the renderer</span></div>
<div class="vd-stat"><b>37</b><span>semantic classes, one <code>uint8</code> id per pixel</span></div>
</div>

## What runs where

```mermaid
flowchart LR
  S["your script<br/>import spatialtwin"]
  C["core (Node.js)<br/>tools/core/serve.mjs<br/>simulates, draws nothing"]
  R["renderer (Isaac Sim 4.5 in Docker)<br/>tools/usd/omniverse/run_omniverse.py<br/>draws, simulates nothing"]
  D["data/<br/>tiles, models, textures"]
  U["out/usd/ or out/usd_full/<br/>OpenUSD export"]
  S -- "API calls, TCP port 2000" --> C
  R -- "render.hello, then poses in, images out, same port" --> C
  D --> C
  U --> R
```

| Program | Reads | Does |
|---|---|---|
| Your script (`PythonAPI/spatialtwin`) | nothing from disk | sends calls: spawn, tick, set weather, query the map; receives sensor data in `listen` callbacks |
| Core (`core/`, `sim/`) | `data/` | steps traffic, pedestrians, signals and trains; answers every API call; sends the renderer each actor's pose and class every tick |
| Renderer (`tools/usd/omniverse/`) | the OpenUSD export in `out/` | moves its prims to the poses it receives, draws RGB, depth, semantic and instance planes, returns them with label rows |

Your script never talks to the renderer. With no renderer attached, the core still answers everything except camera sensors, which fail with `needs_renderer`. [The simulation core](/explanation/simulation-core) describes the core; [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer) starts all three.

## One tick

```mermaid
sequenceDiagram
  participant S as script
  participant C as core
  participant R as renderer
  S->>C: world.tick()
  C->>C: step traffic, pedestrians, signals
  C->>R: render.state (poses of actors near the cameras)
  C->>R: render.capture (one per group of sensors)
  R->>C: render.result (planes and label rows)
  C->>S: sensor data for camera.listen callbacks, then the tick reply
```

`world.tick()` advances the simulation by `fixed_delta_seconds` and blocks until the images of that step have arrived. [Ticks and time](/explanation/tick-and-time) explains the frame numbering.

## What the core holds

| Record | Fields | Source |
|---|---|---|
| Building | footprint, height, floor count, use, wall material | NYC Building Footprints, PLUTO, facade filings, compiled into `data/tiles/` by `tools/pipeline/compile.mjs`; name, BIN, BBL in `data/data/buildings_meta/` |
| Street and lane | width, lane count, direction, speed limit | NYC Street Centerline, compiled into the lane and sidewalk graphs in the tiles |
| Vehicle | pose, speed, route on the lane graph; follows the car ahead with the Intelligent Driver Model | `sim/sim/traffic.js` |
| Pedestrian | pose, route on the sidewalk graph | `sim/sim/peds.js` |
| Signal | colour as a function of simulation time | `sim/sim/signals.js` |
| Train | timetable run of the 1 train or Metro-North | `sim/sim/trains.js` |

```mermaid
flowchart LR
  R["public records<br/>footprints, tax lots, street centreline"] --> K["tools/pipeline/compile.mjs"]
  K --> T["data/tiles<br/>512 m binary tiles"]
  T --> C["core<br/>moves actors, keeps class and pose of each"]
  T --> X["USD export<br/>out/usd/"]
  X --> O["Omniverse renderer<br/>draws RGB, depth, class and instance planes"]
  C -- "render.state" --> O
  O -- "render.result" --> G["planes and label rows<br/>to your script"]
```

*From public records to a frame and its ground truth. [The data section](/data/) lists every dataset with its ID, cache file and the fields used.*

## Camera outputs

![RGB, semantic segmentation and depth for one capture at W 120th St and Amsterdam Ave](/img/howto/capture-planes.png)

*One capture at showcase view 3 (25 m oblique), frame 30, drawn by Isaac Sim: RGB, the semantic palette and depth come from one sensor group and one frame.*

![Nine label rows drawn as numbered boxes on an RGB frame, with a legend of class, instance id, actor id and pixel area](/img/howto/boxes-2d-labels.jpg)

*Boxes drawn from the `labels.json` of a label run on its own `rgb.png`: five cars, one truck, three pedestrians ([Get bounding boxes](/how-to/get-bounding-boxes)).*

Each camera blueprint asks the renderer for fixed planes, which the core delivers in the format below (`sim/api/bridge.js`, `core/api/render.mjs`):

| Blueprint | Output | Wire format |
|---|---|---|
| `sensor.camera.rgb` | `rgb` | RGBA, 8 bits per channel |
| `sensor.camera.semantic_segmentation` | `semantic` | one class id (`uint8`) per pixel |
| `sensor.camera.instance_segmentation` | `instance`, `labels` | RGBA instance code per pixel; one label row per object |
| `sensor.camera.depth` | `depth` | `float32` metres per pixel |
| `sensor.camera.bounding_boxes` | `labels` | label rows only |

A label row holds `id`, `class_id`, `class`, `actor_id`, the visible `bbox`, `area` and `truncated`; for road users it also holds `location`, `yaw` and `extent`, and `amodal_bbox` and `occlusion` when the renderer runs with `--amodal-cuboid` and the camera sets `amodal`. `spatialtwin.util.CocoWriter` collects label rows into a COCO detection file. [Ground truth](/explanation/ground-truth) explains how the core and the renderer produce the rows.

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=1 / 30))
lib = world.get_blueprint_library()
pose = spatialtwin.Transform(spatialtwin.Location(x=0, y=0, z=20), spatialtwin.Rotation(pitch=-20, yaw=45))
cameras = {kind: world.spawn_actor(lib.find(f"sensor.camera.{kind}"), pose)
           for kind in ("rgb", "depth", "semantic_segmentation")}
```

## What the renderer draws

![An Omniverse frame at street level on W 120th St and Amsterdam Ave](/img/feat/omniverse-renderer-street.jpg)

*A capture from `valdrada_omni/showcase.py` (1280 × 720): a street-level camera at a corner of W 120th St & Amsterdam Ave with signals, a box truck, taxis, a pedestrian and the exported facades.*

The renderer is a headless Isaac Sim 4.5 process in a Docker container. It opens an OpenUSD stage of the city and, on each `render.capture`, draws the stage from the camera pose in the message.

| Mode | Command | Stage opened | Tiles in memory |
|---|---|---|---|
| Default | `run_omniverse.py` | `out/usd/scene.usda`: a 24-tile block of Harlem plus a low-detail skyline ring | all 24, fixed |
| Whole city | `run_omniverse.py --stream` | `out/usd_full/scene_full.usda`: 3,532 near tile payloads, 261 far tiles, 149 district stages, none loaded at start | at most 49 near tiles; a tile loads when its index lies in the ±1,000 m box round a camera and its centre is within 1,358.4 m of it (`valdrada_omni/stream.py`) |

![The buildings of the five boroughs shaded by height, with the tile grid and the streaming radii around a camera in Harlem](/img/home/coverage.jpg)

*The compiled city: buildings shaded by height, the tile grid and the streaming radii around a camera in Harlem. "The client" in the picture's own text is the renderer.*

The core runs the same tile rule for the simulation, around the spectator only (`core/world/streamer.mjs`: `NEAR_R` = 1,000 m, plus 0.7 tile = 1,358.4 m). [How the whole city loads in Omniverse](/explanation/omniverse-streaming) and [World and coverage](/features/world-and-coverage) give the details; [Omniverse status and open risks](/explanation/omniverse-status-and-risks) lists what was measured and what is not served.

## Generated video from recorded drives

![A drive up Amsterdam Avenue: the RGB frame, inverse depth, semantic segmentation in Cityscapes colours and an edge map](/img/home/controls.jpg)

*A drive up Amsterdam Avenue below West 120th Street, recorded through the Python API with the Unreal Engine 5 client this branch no longer ships: RGB (top left), depth shown as inverse depth (top right), semantic segmentation (bottom left) and an edge map computed from the RGB frame (bottom right). 121 frames at 30 frames per second.*

The depth, segmentation and edge frames of a recorded drive can condition a generative video model such as NVIDIA's Cosmos3-Nano-Sim-Transfer<sup><a href="#ref-cosmos3">1</a></sup>, which repaints the frames while the layout and motion follow the controls. Nothing in this repository calls that model; the example below comes from the original project.

![The same drive through Cosmos3-Nano-Sim-Transfer: the simulator frame and the model's output conditioned on depth, segmentation and edges](/img/home/sim2real.jpg)

*The same drive through Cosmos3-Nano-Sim-Transfer: the simulator frame (top left) and the model output conditioned on its depth (top right), its semantic segmentation (bottom left) and edges computed from its RGB frame (bottom right). 121 frames at 30 frames per second, 832 × 480, four sampling steps, seed 2025; about one minute of generation per video on one NVIDIA RTX 6000 Ada GPU (figures from the [original project's site](https://mkturkcan.github.io/valdrada/), not re-run here).*

<div class="tgrid">

![Seventh Avenue through Times Square: simulator frame, edges in daylight, depth at blue hour, depth at night after rain](/img/home/cosmos_tsq.jpg)

![Park Avenue toward the Helmsley Building: simulator frame, edges in daylight, depth in snowfall, depth at golden hour](/img/home/cosmos_park.jpg)

</div>

*Left: Seventh Avenue through Times Square, driving south. Right: Park Avenue toward the Helmsley Building. Each image shows the simulator frame (top left) and three generated versions with the caption changed (daylight, blue hour, night after rain, snowfall, golden hour).*

## Gallery

![The four weather presets, day, golden, dusk and night, on one avenue view](/img/m3/m3-presets-2x2.jpg)

*The four presets (`day`, `golden`, `dusk`, `night`) on one avenue, rendered by Omniverse: `check_m3.py`, 1280 × 720, AA off.*

<div class="tgrid">

![The 24-tile block seen from above in Kit](/img/feat/world-and-coverage-omni-block.jpg)

![A live Omniverse capture with the live fleet, walkers and trees at W 120th St and Amsterdam Ave](/img/conv/assets-om-rgb1.jpg)

</div>

*Left: the 24-tile block opened by the Omniverse renderer (`out/usd/scene.usda`). Right: a street-level capture with the live fleet, walkers and trees (`showcase.py`, view 1).*

## Citation

Valdrada is developed and maintained by Mehmet Kerem Turkcan. If you use Valdrada, the compiled city or imagery rendered with it, please cite Valdrada itself ([citation page](/data/citation)):

```bibtex
@software{turkcan2026valdrada,
  author  = {Turkcan, Mehmet Kerem},
  title   = {{Valdrada}: a real-data, real-time digital twin of New York City},
  year    = {2026},
  version = {0.7.1},
  url     = {https://github.com/mkturkcan/valdrada}
}
```

## References

<ol class="vd-refs">
<li id="ref-cosmos3">NVIDIA. Cosmos3-Nano-Sim-Transfer, model card, 2026. <a href="https://huggingface.co/nvidia/Cosmos3-Nano-Sim-Transfer">huggingface.co/nvidia/Cosmos3-Nano-Sim-Transfer</a>.</li>
</ol>

</div>
