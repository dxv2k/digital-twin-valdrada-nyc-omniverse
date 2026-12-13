---
title: Glossary
kind: reference
---

# Glossary

The vocabulary used across these docs, alphabetically, with the page that treats it.

| Term | Meaning | Where |
|---|---|---|
| Actor | An entity the core tracks: an API-spawned vehicle, walker, sensor or controller, the spectator, or an ambient road user with a core-owned id. | [Actors](/explanation/actors) |
| Actor id | The integer key of an actor in the wire protocol and the ATRK records. API actor ids start at 100; a live render session's own ids start at 1,000,000, and a recorded take's ids start at 1. | [Wire protocol](/reference/wire-protocol) |
| Actor track (ATRK) | The binary take format: a JSON header and one fixed-layout record block per frame (vehicles 52 B, walkers 44 B, train cars 72 B, signal bytes). | [Actor tracks](/reference/actor-tracks) |
| Amodal box | The full projected box of an object including its hidden part, with an occlusion value; requested with `amodal > 0`. | [Sensors](/reference/python-api/sensors) |
| API 0.1.0 | Valdrada's framed JSON/blob TCP protocol and the Python package's surface. Modelled on CARLA, not CARLA's RPC. | [Wire protocol](/reference/wire-protocol) |
| Blueprint | A spawn template such as `vehicle.taxi2`, `walker.pedestrian.0050` or `sensor.camera.rgb`, with attributes and a capacity. | [Actors reference](/reference/python-api/actors) |
| Build graph | The content-hash DAG in `tools/valdrada.mjs` that runs LOD, cell, take, load-set, render and gate steps and skips unchanged ones. | [World model](/explanation/world-model) |
| CARLA | The simulator whose object model and verbs Valdrada mirrors; Valdrada does not run `import carla` or CARLA's server. | [What and why](/explanation/what-and-why) |
| Cell | A 128 m square of static city, keyed `"<cx>_<cz>"`, with its own glTF package and `cell.json` sidecar; 4 × 4 cells per 512 m tile. | [World model](/explanation/world-model) |
| Chunk | An LOD package at level *n*: a square of `128 × 2^n` m keyed `L<n>_<i>_<j>`. L6 is the persistent skyline. | [Streaming](/explanation/streaming) |
| City compiler | The Node programs under `the city compiler (not part of this branch)` that turn cached public records into binary near and far tiles. | [World model](/explanation/world-model) |
| Collider | A building footprint prism the walker simulation uses to keep pedestrians out of buildings. | [Simulation core](/explanation/simulation-core) |
| Core | The headless Node process: clock, actors, traffic, walkers, signals, streaming decisions and API. It draws nothing. | [Simulation core](/explanation/simulation-core) |
| Depth | The `depth_f32` output: metres along the camera's view axis, with `depth_max` marking pixels that hit no geometry. | [Render protocol](/reference/render-protocol) |
| Dresser | The runtime builder that reconstructs nearby buildings on their real footprints with the procedural generator kit. | [World model](/explanation/world-model) |
| ENU | The Python API's frame: metres east, north, up from the geo origin (x east, y north, z up). | [Wire protocol](/reference/wire-protocol) |
| Fabric | NVIDIA USDRT's scene graph in Omniverse, used for cheap per-tick pose and joint writes. | [Omniverse client](/reference/omniverse-client) |
| Facade shader | The tile material that derives walls, windows and storefronts from building records without a mesh per building. | [World model](/explanation/world-model) |
| Far tile | A 2,048 m coarse tile (`far_<mx>_<mz>.bin`) holding quantised building shells and a 33 × 33 terrain grid. | [World model](/explanation/world-model) |
| Geo origin | The project origin at 40.7831 N, 73.9712 W, from which every metric coordinate is measured. | [Wire protocol](/reference/wire-protocol) |
| Ground class | A class the core fills into ground pixels a renderer left at 0, using the frame's depth and the simulation's surface map. | [Ground truth](/explanation/ground-truth) |
| Ground truth | Labels, boxes, depth and poses emitted from simulation state, not annotated from the image afterwards. | [Ground truth](/explanation/ground-truth) |
| Instance id | The 24-bit id on the instance plane: `code = r + g·256 + b·65536`, `id = code · 5,029,001 mod 2^24`; 0 is background or stuff. | [Instance codes](/reference/instance-codes) |
| Instance segmentation | A per-pixel instance code plane plus label rows (class, key, box, pose, occlusion). | [Render protocol](/reference/render-protocol) |
| Isaac Sim | NVIDIA's simulator, 4.5 on Kit 106.5, that hosts Valdrada's Omniverse renderer. | [Omniverse design](/explanation/omniverse-design) |
| Junction | A road-graph intersection with three or more arms, a `signalized` flag and per-arm data. | [Map reference](/reference/python-api/map) |
| Kit | The Omniverse Kit SDK (106.5 in the tested Isaac Sim 4.5 install) providing the renderer, stage and app loop. | [Omniverse design](/explanation/omniverse-design) |
| Landmark | A named structure with its own model or package, tracked in `landmarks.json`. | [World model](/explanation/world-model) |
| Lane graph | The routable lane centrelines and connections compiled from street records; autopilot, spawn points and waypoints read it. | [Simulation core](/explanation/simulation-core) |
| Load set | The per-frame list of cells, chunks, landmarks and fade states a renderer should hold, decided by the streaming manager. | [Streaming](/explanation/streaming) |
| LOD | Level of detail. The city uses L0 cells, L4–L6 chunks and separately packaged landmarks. | [Streaming](/explanation/streaming) |
| Lumen | Unreal Engine 5's dynamic global illumination and reflections path; the Unreal renderer's default mode. | [Rendering clients](/explanation/rendering-clients) |
| M0 | Omniverse milestone 0: headless RGB, depth and semantic captures. It passes 9/9 checks on the 24-tile block. | [Omniverse status and risks](/explanation/omniverse-status-and-risks) |
| M1 | Omniverse milestone 1: vehicles and walkers. Partly met: appearance, wheels and no-leak pass; tick p95 334 ms was accepted, the paint probe's pixel comparison failed, the literal 5 px blob check is informational (54.5 %), and depth geometry passes at 94 %. | [Omniverse status and risks](/explanation/omniverse-status-and-risks) |
| M2 | Omniverse milestone 2: instance ids and labels, including the label-based box check. Built: 30 of 31 acceptance checks pass; the +30 ms instance cost bar does not. | [Omniverse status and risks](/explanation/omniverse-status-and-risks) |
| M4 | Omniverse milestone 4: whole-city streaming. Built on 2026-12-13 as the opt-in `run_omniverse.py --stream` mode; measured at seven places on Kit, with pedestrians through a fixed pool of 240 slots and the block scene still the parity reference. | [How the whole city loads in Omniverse](/explanation/omniverse-streaming) |
| Map | The API object for queries over the compiled road graph: spawn points, waypoints, junctions, walk routes, surface, geolocation. | [Map reference](/reference/python-api/map) |
| Meshopt | `EXT_meshopt_compression`, the lossless mesh compression used by cell and chunk packages. | [World model](/explanation/world-model) |
| Module | An ownership and data-contract unit (records, cellbuild, core, renderers, qa, …) with dependency rules between modules. | [World model](/explanation/world-model) |
| Nanite | Unreal Engine 5's virtualised geometry system, used for the city's meshes in the Unreal client. | [Rendering clients](/explanation/rendering-clients) |
| Occlusion | How much of an object is hidden behind other geometry; reported with the amodal box. | [Render protocol](/reference/render-protocol) |
| Omniverse | NVIDIA's Isaac Sim/Kit stack, attached to the core as a renderer client through `valdrada.render/0`. | [Omniverse design](/explanation/omniverse-design) |
| Persistent tier | The set always resident in every load set: every L6 chunk and every landmark package. | [Streaming](/explanation/streaming) |
| PointInstancer | The USD instancing schema used for props and point-instanced geometry; its labels were the subject of spike S2. | [USD scene layout](/reference/usd-scene-layout) |
| Primary view | The camera whose RGB is the tick's own frame: first listening RGB camera, else first listening camera, else first RGB camera; with none, the spectator is the view. | [Render protocol](/reference/render-protocol) |
| Prototype library | The shared `protos/<hash>.glb` store: one copy of an instanced set's geometry, referenced by cells that use it. | [World model](/explanation/world-model) |
| Record | A fixed-layout row in compiled data (a 44-byte building, a 20-byte furniture item) or in an ATRK frame (52/44/72-byte actor record). | [Actor tracks](/reference/actor-tracks) |
| Render protocol | `valdrada.render/0`: hello, load, state, capture and result between the core and a renderer. | [Render protocol](/reference/render-protocol) |
| Renderer client | A process attached to the core that holds packages, draws the core's state and returns planes and labels; it cannot change content. | [Rendering clients](/explanation/rendering-clients) |
| Renderer tier | A quality preset (`low`, `medium`, `high`, `cinematic`) fixing the loaded grid, screen-error threshold and budgets. | [Streaming](/explanation/streaming) |
| Replicator | Omniverse's capture and annotator API (`omni.replicator.core`), used for RGB, depth and semantic planes. | [Omniverse design](/explanation/omniverse-design) |
| `rt_subframes` | RTX subframes rendered per capture; M0 used 2, and the M1 vehicle run chose 1 with AA off. | [Measurements](/reference/measurements) |
| S1 | Spike: synchronous Replicator capture loop, timing, projection and frame identity. It passes. | [Measurements](/reference/measurements) |
| S2 | Spike: semantic and instance segmentation of point-instanced props. It passes after an exporter fix. | [Measurements](/reference/measurements) |
| S3 | Spike: per-tick pose write throughput. Fabric `_localMatrix` is stable but over the 10 ms bar at 2,650 Sets; plain USD is far over. | [Measurements](/reference/measurements) |
| S4 | Spike: live walker skinning. Fabric joint arrays cost 2.03 ms for 150 walkers and the pose renders same-frame. | [Measurements](/reference/measurements) |
| Semantic class | One of the 37 Cityscapes-compatible class ids in `CLASS_ROWS` (`sim/perception/segRender.js`). | [Semantic classes](/reference/semantic-classes) |
| Sensor group | Sensors that share a parent, pose, field of view and image size; the core issues one capture per group. | [Render protocol](/reference/render-protocol) |
| Shot | A camera-path entry in `tools/ad/shots.json`; a take records that shot. | [Actor tracks](/reference/actor-tracks) |
| Sidecar | The `cell.json` beside a cell's glb: buildings, ground grid, roads, signals, lights, furniture and material keys. | [World model](/explanation/world-model) |
| Spectator | The default viewpoint; its position drives streaming when no camera is listening. | [Client and World](/reference/python-api/client-and-world) |
| Streaming manager | The renderer-agnostic module `core/streaming/stream.mjs` that decides the load set from cameras, tier and residency. | [Streaming](/explanation/streaming) |
| Synchronous mode | The default: the world advances only on `world.tick()`, and due sensor events arrive before the tick returns. | [Tick and time](/explanation/tick-and-time) |
| TAA | Temporal anti-aliasing; a renderer keeps per-camera history. The measured Omniverse path keeps AA off to avoid ghosting. | [Rendering clients](/explanation/rendering-clients) |
| Take | A recorded sequence of frames for a shot, or the API's `start_take`/`stop_take` recording of a run. | [Actor tracks](/reference/actor-tracks) |
| Tick | One fixed simulation step (`fixed_delta_seconds`, default 0.05 s) that advances the world and emits due captures. | [Tick and time](/explanation/tick-and-time) |
| Tile | A compiled 512 m binary city unit (`t_<tx>_<tz>.bin`); 3,532 near tiles and 261 far tiles cover the five boroughs. | [World model](/explanation/world-model) |
| Track | A per-frame trajectory of an actor; in a take it is stored in the ATRK format. | [Actor tracks](/reference/actor-tracks) |
| USD | OpenUSD, the scene description used for the city export, the Omniverse stage and the recorded simulation. | [USD scene layout](/reference/usd-scene-layout) |
| UsdSkel | USD's skeletal-animation schema, used for the Rocketbox walkers. | [USD scene layout](/reference/usd-scene-layout) |
| Waypoint | A point on a lane with a heading, lane and road data, and a `next(distance)` query. | [Map reference](/reference/python-api/map) |
| World model | The compiled city plus its contracts: sources, tiles, cells, chunks, modules and the build graph. | [World model](/explanation/world-model) |

## Related

- [Reference index](/reference/) — the other tables.
- [Explanation index](/explanation/) — the discussions behind these terms.
