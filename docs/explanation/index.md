---
title: Explanation
kind: explanation
---

# Explanation

How Valdrada works inside. Install and run steps are in the [how-to guides](/how-to/), complete lists of flags and message fields in [reference](/reference/), lessons in [tutorials](/tutorials/).

```mermaid
flowchart TD
  D["public records<br/>build/pipeline/compile.mjs"] --> T["data/tiles"]
  T --> C["core: simulation and API<br/>core/serve.mjs"]
  T --> X["USD export<br/>export/*.py"]
  M["data/models, data/textures"] --> X
  X --> U["out/usd/, out/usd_full/"]
  U --> R["Omniverse renderer<br/>run_omniverse.py"]
  C <-- "render protocol, port 2000" --> R
  P["your script<br/>spatialtwin"] -- "API, port 2000" --> C
```

## The data and the core

- [What Valdrada is and why](/explanation/what-and-why): why labels come from the simulator's actor table and why the city is compiled from public records.
- [The world model](/explanation/world-model): what a 512 m tile and a 128 m cell contain, and which parts of the city are compiled from records and which are generated.
- [The simulation core](/explanation/simulation-core): the Node.js process, its jobs, the steps of one tick, and what works without a renderer.
- [Ticks and time](/explanation/tick-and-time): the simulation clock, synchronous and asynchronous stepping, and why a renderer sees frame numbers one behind.
- [Actors](/explanation/actors): the record kept for each vehicle, walker, train and signal, and the binary block that carries them to a renderer or into a take.
- [Streaming and regions](/explanation/streaming): the three separate areas around a camera: tiles the simulation loads, content the renderer loads, actors sent over the socket.
- [The Python API: design and call flows](/explanation/api-design): how a `spatialtwin` call reaches the core and what each main call returns.

## Labels and renderers

- [Ground truth](/explanation/ground-truth): how a label row is built from the core's actor table and the renderer's pixels.
- [Rendering clients and the alternatives](/explanation/rendering-clients): which jobs the core and a renderer each do, the errors the core returns when a renderer cannot answer, and the designs not built.
- [Architecture with Isaac Sim, Kit and Replicator](/explanation/omniverse-architecture): the renderer's processes, loop and capture path inside Kit.
- [Why the Omniverse backend is built this way](/explanation/omniverse-design): the design decisions of the renderer: pools, transport and the options that were rejected.
- [How the whole city loads in Omniverse](/explanation/omniverse-streaming): how `run_omniverse.py --stream` turns the core's load set into tile loads and unloads, with the measurements.
- [Omniverse status and open risks](/explanation/omniverse-status-and-risks): what was measured, what passed, what is not served.
- [How the UWB radar works](/explanation/uwb-radar): the radar and the moving chest in the test room, Sionna RT paths turned into channel taps, and the phase and spectrum steps that give breathing and heart rate.

## The USD export

- [OpenUSD scene, primitives and labels](/explanation/openusd-and-labels): the stage `out/usd/scene.usda`, its prims, and how a prim gets its semantic class.
- [Conversion overview](/explanation/conversion/overview): the exporters in `export/` and what each writes.
- [Coordinate frames and units](/explanation/conversion/coordinate-frames): the frames a scene passes through and the conversions between them.
- [Tile translation](/explanation/conversion/tiles): how one compiled tile becomes one USD layer.
- [Asset translation](/explanation/conversion/assets): vehicles, crowds, trees, furniture and the far city as USD assets.
- [Traffic signals](/explanation/conversion/traffic-signals): the signal hardware in the tiles and the state byte the core sends.
- [Actors in the conversion](/explanation/conversion/actors): how the same actor record becomes USD samples or a pooled prim.
- [Environment, materials and labels](/explanation/conversion/environment-and-labels): the sky, sun, exposure and night materials, and the class attached to each prim.

## Suggested order

Read [The simulation core](/explanation/simulation-core) first, then [Ticks and time](/explanation/tick-and-time) and [Rendering clients and the alternatives](/explanation/rendering-clients). If you have not yet seen a frame, run [Your first Omniverse frame](/tutorials/first-frame) before them: it shows the tick, the capture and the tile load that these pages explain.
