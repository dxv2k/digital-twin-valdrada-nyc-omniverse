---
title: Streaming and regions
kind: explanation
---

# Streaming and regions

Three separate regions decide what exists in a run: the tiles the core simulates on (1,000 m ring, `core/world/streamer.mjs`), the actors the core sends to the renderer (300 m, `core/api/render.mjs`), and the city the renderer holds on its USD stage (the 24-tile block, or tile payloads chosen by `stream.py` with `--stream`). Each has its own radius and its own centre, so a street can be drawn and have no cars on it.

```mermaid
flowchart LR
  CAM["spectator, view camera,<br/>listening cameras"] --> RING["core/world/streamer.mjs<br/>load 512 m tiles"]
  CAM --> ACT["core/api/render.mjs<br/>actors within 300 m"]
  CAM --> LOAD["core/streaming/stream.mjs<br/>render.load"]
  RING --> SIM["traffic, walkers, map queries"]
  ACT -->|"render.state"| R["Omniverse renderer"]
  LOAD -->|"render.load: cameras x, z"| R
  R --> STAGE["USD stage: static block<br/>or tile payloads (--stream)"]
```

| | Simulation ring | Actor region | Renderer's tile set |
|---|---|---|---|
| Decided by | `HeadlessStreamer` in `core/world/streamer.mjs` | `createRenderHub` in `core/api/render.mjs` | `TileStream` in `valdrada_omni/stream.py` (`--stream`); fixed without it |
| Unit | 512 m tile read from `data/tiles/t_<tx>_<tz>.bin` | one actor record in `render.state` | 512 m near-tile payload, 2,048 m far tile |
| Centre | the spectator | the view camera, the spectator if more than 50 m from it, every listening camera | every camera in `render.load.cameras` |
| Radius | load 1,000 m, unload 1,320 m (both plus 0.7 tile) | 300 m | load 1,000 m, keep 1,320 m (both plus 0.7 tile), far tiles to 8,000 m |
| What it affects | traffic, walkers, map queries, ground-class fill | which vehicles, walkers, trains, parked cars and signals the renderer draws | which buildings, trees and roads exist on the stage |

## Simulation ring

`HeadlessStreamer.update(x, z)` runs inside every step, before `traffic.update`:

1. `wanted(x, z)` lists the tiles whose index lies in the box `x ± 1,000 m`, `z ± 1,000 m`, whose centre is within 1,000 m + 0.7 × 512 m = 1,358.4 m of the spectator, and that appear in `data/tiles/manifest.json`.
2. They are sorted nearest first, ties by tile key.
3. Each missing tile is read and built to completion (`_load` in `core/world/streamer.mjs`, `core/world/simTile.mjs`) before the step goes on. A step never sees a half-loaded ring.
4. A tile in state `ready` whose centre is more than 1,320 m + 358.4 m = 1,678.4 m away is unloaded. The gap between 1,358.4 m and 1,678.4 m keeps a spectator on a tile edge from loading and unloading the same tile each step.

Map queries (`map.*`, surface and road lookups) only see loaded tiles. To query or drive somewhere else, move the spectator there and call `world.wait_until_loaded()`. A camera far from the spectator can look at a street with no traffic on it, because the traffic lives only on loaded tiles. `VALDRADA_TILES` points the core at another compiled tile set.

The radii are constants in the code (`NEAR_R = 1000`, `UNLOAD_R = NEAR_R + 320`); the repository records no derivation for them.

## Actor region

After every step `hub.afterStep` selects the actors for `render.state`:

1. The centres are the view camera, the spectator when it is more than 50 m from the view camera, and every listening camera.
2. A vehicle, walker or train car is sent when its horizontal distance (x, z only) to any centre is at most 300 m. The test ignores which way the camera points, so turning a camera never adds or removes actors.
3. Parked vehicles and signalised junctions use 300 m + 50 m, so they are in place before they come into view. They are re-selected when a centre enters a different 25 m grid cell or every 30 steps.
4. Train cars use 300 m + 300 m, because a train is long.
5. Each renderer gets the ids that entered or left since its last message (`actors.add`, `actors.remove`) and one ATRK frame block with the poses (see [Actor tracks](/reference/actor-tracks)).

`VALDRADA_RENDER_RADIUS` changes the 300 m. Cost grows with the actor count, because the renderer writes one pose for each vehicle body and wheel and for each walker joint. M1 ran 634 vehicles and 520 walkers (p95 tick 334 ms, including capture; [Measurements](/reference/measurements)). If an actor is missing at 400 m, the radius is the first thing to check.

## What the renderer holds

The core also computes a load set per renderer in `core/streaming/stream.mjs` (`StreamManager`) and sends it as `render.load` whenever it changes, before that step's `render.state`. The set was designed around a 128 m cell grid with LOD chunks and landmarks, read from the folder in `VALDRADA_CELLCACHE`. That folder is not part of this branch, so every grid cell is reported in `cells_missing` and `chunks` is empty. The Omniverse renderer ignores the cells, chunks and fades. It uses one field, `cameras` (`[x, z]` of every camera, re-sent when a camera crosses a 64 m cell), and only with `--stream`, because only then does its hello set `load_cameras: true` (`kit_host.py`). Without `--stream` the renderer answers `render.loaded` with `pending` taken from Kit's own file and streaming counters. All `render.load` fields are in the [render protocol](/reference/render-protocol#render-load).

How the renderer turns the cameras into stage content:

| Mode | Started by | Content | Changes at run time |
|---|---|---|---|
| Static block (default) | `run_omniverse.py` | `out/usd/scene.usda`: 24 near tiles, far ring to 8 km | none |
| Whole city | `run_omniverse.py --stream` | `out/usd_full/scene_full.usda`, opened with nothing loaded; 3,532 near tiles and 261 far tiles as payloads | `stream.py` loads and unloads payloads |

With `--stream`, `TileStream.observe(cameras)` applies the same radii as the core's ring to every camera and toggles payloads with a throttle:

| Rule | Value |
|---|---|
| Ask for a near tile | centre within 1,358.4 m of a camera and inside the ±1,000 m box |
| Keep a near tile | centre within 1,678.4 m of the nearest camera |
| Order | nearest first to load, farthest first to unload |
| Caps | 49 near tiles, 64 far tiles, 8,000 buildings, 36,000 semantic uids (the tiles within one tile of a camera are exempt from the building and uid caps) |
| Per `app.update()` | at most 2 near payloads in and 4 out in one `Usd.Stage.LoadAndUnload`; far tiles up to 8 |
| Near over far | a far cell is hidden exactly while its near tile is loaded |
| Night | `env.night` above 0.6 swaps each near tile to its `_night` variant; below 0.4 swaps back |

The reasons and measurements are in [How the whole city loads in Omniverse](/explanation/omniverse-streaming).

![Omniverse frame from 55 m above a junction with the semantic plane blended over RGB](/img/exA/omni-aerial-overlay-6.jpg)

*Omniverse frame, view 6 of `renderer/tests/acceptance/showcase.py`: 55 m above a corner of the static 24-tile stage, RGB blended with the semantic plane (road purple, sidewalk magenta, cars navy, lane paint white). The 1,000 m simulation ring around this view is larger than the four blocks visible here.*

## Waiting for a load

`world.wait_until_loaded()` returns after ten consecutive idle frames in which the tile under the spectator is loaded, the loaded-tile count has stopped changing, and every attached renderer has answered the latest `render.load` with `pending: 0`. With `--stream` a teleport takes the time Kit needs to compose the new payloads; `pending` stays above 0 until they are in. The wait advances no simulation time ([Ticks and time](/explanation/tick-and-time#idle-frames-and-waiting)).

## Settings

| Setting | Default | Effect |
|---|---|---|
| `VALDRADA_TILES` | `data/tiles` | compiled tile set the core simulates on |
| `VALDRADA_RENDER_RADIUS` | 300 | actor region, metres |
| `VALDRADA_CELLCACHE` | `/data0/projectnyc_aux/cellcache` (a development-machine path that does not exist here, so no cell cache is read) | cell and LOD indexes for `render.load` |
| `VALDRADA_CAPTURE_TIMEOUT_MS` | 180000 | wait for one `render.result` |
| `VALDRADA_GROUND_CLASSES` | on | `0` disables the core's ground-class fill |

All names are in [CLI and environment](/reference/cli-and-env). The message fields are in [The render protocol](/reference/render-protocol). Tasks: [move a camera or attach it to an actor](/how-to/move-camera-and-attach), [fix empty semantic captures](/how-to/fix-empty-semantic-captures).
