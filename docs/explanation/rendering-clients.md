---
title: Rendering clients and the alternatives
kind: explanation
---

# Rendering clients and the alternatives

A rendering client is a program that connects to the core's TCP port, names the image planes it can draw in `render.hello`, and then draws whatever the core asks for. This branch ships one, the Omniverse client in `renderer/valdrada_omni`. This page shows what the core and a client each do, which rules the core applies when a client cannot answer, and which other designs were not built.

```mermaid
flowchart LR
  S["your script<br/>spatialtwin"] -- "API calls, port 2000" --> H
  subgraph core ["core (Node.js)"]
    H["API server<br/>core/api/server.mjs"] --> W["simulation<br/>sim/, core/sim/"]
    H --> B["render hub<br/>core/api/render.mjs"]
  end
  B -- "render.load, render.state, render.capture" --> K["Omniverse client<br/>valdrada_omni, in Kit"]
  K -- "render.hello, render.loaded, render.result + planes" --> B
```

## Who does what

| Job | Core | Client |
|---|---|---|
| Which actors exist, their kind and pose (the renderer derives the class from the kind name) | decides; sends `render.state` with the added and removed actors and one ATRK block of poses (`core/tracks/format.mjs`) | writes exactly the poses it receives |
| Only actors near a camera | sends actors within 300 m of the view or of a listening camera (`VALDRADA_RENDER_RADIUS`) | draws what it was sent |
| What to load | computes the load set (`core/streaming/stream.mjs`) and sends `render.load` when it changes | loads it, answers `render.loaded` with the number of items still pending |
| Which cameras draw together | groups sensors with the same parent, relative transform, field of view and image size; one `render.capture` per group (`sim/api/bridge.js`, `runSensors`) | draws the group once |
| Which planes | puts them in `outputs` of the capture, with `amodal` and `min_pixels` | returns the planes in the order of `outputs` |
| Pixels and visibility | nothing | RGB, semantic, instance and depth planes; which pixels each object covers |
| Label rows in API form | adds `actor_id`, the API-frame pose and the sensor transform to the rows (`labelsOut` in `bridge.js`) | supplies box, area and truncation per instance |
| Ground classes | fills the class-0 ground pixels of the semantic plane from the depth plane and the simulation's surface kinds (`groundClasses`); off with `VALDRADA_GROUND_CLASSES=0` or when the client announces `ground_classes: renderer` | leaves ground at class 0 by default; labels its own ground meshes with `--renderer-ground-labels` |
| Map, spawn points, weather values, autopilot, signals, building records, takes | all of it | nothing |

The client hides vehicles and walkers outside the cameras of this capture and the previous one (`CullHistory` in `pools.py`, switched by `cull_union` in `kit_host.py`), so a tick with several camera poses does not toggle hundreds of prims. It does not move an actor, add one or change a class.

## One session and one tick

```mermaid
sequenceDiagram
  participant P as script
  participant C as core
  participant R as Omniverse client
  R->>C: render.hello (outputs, max_size, tier)
  C-->>R: classes, vehicle kinds, walker variants, env, load set, formats
  C-->>R: render.load
  R-->>C: render.loaded (pending)
  P->>C: world.tick
  C->>C: step the simulation
  C-->>R: render.state + ATRK block
  C-->>R: render.capture (one per sensor group)
  R-->>C: render.result + planes
  C-->>P: sensor data, tick reply
```

Messages are `[u32 big-endian length][u8 kind][payload]`, kind 1 for JSON and kind 2 for a binary blob ([Render protocol](/reference/render-protocol)). The protocol name is `valdrada.render/0`; a `render.hello` that names another protocol is answered with `bad_protocol`.

## What the core does when a client cannot answer

| Situation | Result | Code |
|---|---|---|
| No client is attached | `sensor.listen` is rejected with `needs_renderer` | `core/api/session.mjs` |
| A client is attached but announces none of the group's outputs | the capture is rejected; `world.tick()` raises `needs_renderer` for a sensor this script listens to | `capture()` in `core/api/render.mjs` |
| The client answers `render.result` with `unsupported_output` | turned into `needs_renderer` | `result()` |
| No `render.result` within 180 s (`VALDRADA_CAPTURE_TIMEOUT_MS`; a path-traced capture adds 1 s per sample per pixel) | `renderer_timeout`; recorded in `last_tick["timing"]`, `tick` does not raise | `capture()` |
| The client disconnects with a capture pending | `renderer_gone` | `bye()` |
| A message other than `render.hello` from a connection that has not sent it | `not_a_renderer` | `handle()` |
| Two clients attached | one client serves a whole group: the one that announces most of its outputs; the outputs it does not announce are reported as unserved, never split to the other client | `serving()` |
| `world.wait_until_loaded()` | returns when the streamer is idle and every attached client has answered the current load set with `pending: 0` | `idle()`, `core/api/session.mjs` |

## What the Omniverse client announces and serves

| Item | Value | File |
|---|---|---|
| `renderer` | `omniverse` | `valdrada_omni/protocol.py` |
| `outputs` | `rgb`, `semantic`, `instance`, `depth`, `labels` | `protocol.py` |
| `max_size` | 3840 × 2160 | `protocol.py` |
| `tier` | `high` (`--quality` low, medium, high, cinematic; it also sets the RTX tier) | `valdrada_omni/kit_host.py` |
| `load_cameras` | true with `--stream`: the load set then carries the cameras and the client picks 512 m tiles round them | `valdrada_omni/stream.py` |
| Extra planes | `albedo` and `normal` are served when asked and not announced | `valdrada_omni/capture.py` |
| Path tracing | `render_mode="pathtrace"` on an RGB camera path-traces the RGB plane with `samples_per_pixel` from 1 to 4096; the other planes stay raster | `capture.py` |
| Weather | four presets (`day`, `golden`, `dusk`, `night`), per-camera exposure, night window emission; `rain` is received and not drawn | `valdrada_omni/env.py`, `docs/reports/README_M3.md` |
| Walkers | Rocketbox bodies, one prim per live walker from a pool | `valdrada_omni/walker_pool.py` |

Measured cost of path tracing, from [Omniverse status and open risks](/explanation/omniverse-status-and-risks): 324.6 ms for a path-traced RGB capture at 8 samples per pixel against 170.9 ms for a raster RGB, depth and semantic capture of the same view.

These CARLA features do not exist in the `spatialtwin` API at all: lidar, detection radar (`sensor.other.radar`), IMU, GNSS, collision and lane-invasion sensors, vehicle physics, the Traffic Manager, traffic lights as actors, other maps and OpenDRIVE, batch commands and the CARLA recorder.

## Designs that were not built

| Alternative | Why not |
|---|---|
| Simulate inside the Kit process in Python | needs the simulation ported from JavaScript; estimate and the SUMO and replay variants are in [The simulation core](/explanation/simulation-core) |
| Export the city to USD and play a recording on the timeline | the export alone has no API connection and no per-tick state, so a script cannot spawn or drive anything; the export is still used for viewing and is what the client opens |
| Drive Kit from a separate process (Nucleus live layers, Kit's remote script channel, a file watcher) | Kit has no out-of-process scene interface fast enough for per-tick poses; the measured latency is seconds ([Why the Omniverse backend is built this way](/explanation/omniverse-design)); the client runs inside Kit |
| Stream 128 m cells and level-of-detail chunks, as `render.load` describes | the cell cache they need is not on the build machine and converting cell packages to USD is a project of its own; the client streams the 512 m tile export instead ([How the whole city loads in Omniverse](/explanation/omniverse-streaming)) |
| Path-trace every plane | cost per capture (table above); labels do not need it |

The browser application, the Unreal Engine 5 client and the Blender offline path that earlier releases carried are removed from this branch. The comparison with Unreal is recorded in `docs/specs/omniverse-ue5-parity.md`.

## Related

- [Ground truth](/explanation/ground-truth): how the core's actor table and the client's pixels become label rows.
- [Measurements](/reference/measurements): timings.
- [Omniverse client modules](/reference/omniverse-client): the client's code map.
