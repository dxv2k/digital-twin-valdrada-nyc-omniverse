---
title: Glossary
kind: reference
---

# Glossary

Terms used by the core, the Python package and the Omniverse renderer, in alphabetical order, with the reference page for each.

| Term | Meaning | Where |
|---|---|---|
| Actor | An entity the core tracks and numbers: an API-spawned vehicle, walker, sensor or controller, or an ambient vehicle or walker with an id the core assigned. | [Actors](/explanation/actors) |
| Actor id | The integer key of an actor in the wire protocol and in ATRK frames. API actors start at 100 (`nextId = 100` in `sim/api/bridge.js`); the core's ambient actors start at 1,000,000 (`rec.nextId = API_IDS_BELOW` in `core/api/render.mjs`); a recorded take numbers its actors from 1. | [Wire protocol](/reference/wire-protocol) |
| Actor track (ATRK) | The binary actor-track format: a JSON header, a frame index and one record block per frame (a vehicle record is 52 B, a walker 44 B, a train car 72 B, plus one byte per signal). A recorded take uses it, and so does the frame block of `render.state`; `core/tracks/format.mjs` writes it. | [Actor tracks](/reference/actor-tracks) |
| Amodal box | The full projected box of an object including its hidden part, with an `occlusion` value; requested with `amodal > 0`. | [Sensors](/reference/python-api/sensors) |
| API 0.1.0 | The API version the core reports (`API_VERSION` in `sim/api/bridge.js`); the Python package version is 0.3.0. | [Wire protocol](/reference/wire-protocol) |
| Blueprint | A spawn template such as `vehicle.taxi2`, `walker.pedestrian.0050` or `sensor.camera.rgb`, with its attributes and a capacity. | [Actors](/reference/python-api/actors) |
| CARLA | The simulator whose object model and verbs the Python package copies. The package does not import CARLA and does not run its server. | [CARLA and Valdrada](/reference/carla-vs-valdrada) |
| Cell | An L0 static-scenery package: a 128 m square keyed `"<cx>_<cz>"` in `cellcache/index.json`, with a glb and a sidecar. | [Streaming](/explanation/streaming) |
| Chunk | An LOD package of `128 · 2ⁿ` m keyed `L<n>_<i>_<j>`: L6 is 8,192 m, L5 4,096, L4 2,048, L3 1,024. `tools/lod/build_persistent.mjs` builds them and writes the `index.json` the manager reads. | [Streaming](/explanation/streaming) |
| Collider | A building footprint prism in the streamed tile, used by the walker simulation to keep pedestrians out of buildings (`core/world/streamer.mjs`, `sim/sim/peds.js`). | [Simulation core](/explanation/simulation-core) |
| Core | The headless Node.js process started by `tools/core/serve.mjs`: clock, actors, traffic, walkers, signals, tile streaming and the API. It draws nothing. | [Simulation core](/explanation/simulation-core) |
| Depth | The `depth_f32` output: metres along the camera's view axis; `depth_max` is `min(far, 1000 m)` and marks pixels that hit nothing and the sky. | [Render protocol](/reference/render-protocol) |
| ENU | The Python API's world frame: metres east, north, up from the geo origin (x east, y north, z up). | [Wire protocol](/reference/wire-protocol) |
| Fabric | NVIDIA USDRT's scene graph inside Kit; the renderer's default pose writer writes actor transforms there (`--writer fabric`). | [Omniverse client](/reference/omniverse-client) |
| Far tile | A 2,048 m coarse tile (`far_<mx>_<mz>.bin`) holding quantised building shells and a terrain grid. | [World model](/explanation/world-model) |
| Geo origin | 40.7831 N, 73.9712 W, the point every metric coordinate is measured from. | [Wire protocol](/reference/wire-protocol) |
| Ground class | A class the core fills into a pixel the renderer left at 0, using the frame's depth and the tile's ground kind. | [Semantic classes](/reference/semantic-classes) |
| Ground truth | Labels, boxes, depth and poses produced from the simulation's state and the export's prim labels, not annotated from the image afterwards. | [Ground truth](/explanation/ground-truth) |
| Instance id | The 24-bit id on the instance plane: `code = r + g·256 + b·65536`, `id = code · 5,029,001 mod 2²⁴`; 0 means no actor. | [Instance codes](/reference/instance-codes) |
| Instance segmentation | A per-pixel instance code plane plus label rows (id, class, key, box, pose, occlusion). | [Render protocol](/reference/render-protocol) |
| Isaac Sim | NVIDIA's simulator, 4.5 on Kit 106.5, run in the `valdrada-omniverse:4.5.0` image; it executes the Omniverse renderer. | [Omniverse design](/explanation/omniverse-design) |
| Junction | A road-graph intersection with three or more arms, a `signalized` flag and per-arm data. | [Map](/reference/python-api/map) |
| Kit | The Omniverse Kit SDK (106.5 in the tested install) that provides the renderer, stage and application loop. | [Omniverse design](/explanation/omniverse-design) |
| Landmark | A named structure with a separate L6 package, listed in `data/data/landmarks.json`; every load set keeps all of them. | [Streaming](/explanation/streaming) |
| Lane graph | The routable lane centrelines and connections compiled from street records; autopilot, spawn points and waypoints read it. | [Simulation core](/explanation/simulation-core) |
| Load set | The list `render.load` carries when it changes: baked and missing cells, chunks, fading entries, landmarks, the tier and the centre (plus the cameras' x/z when the renderer asked with `load_cameras`). | [Streaming](/explanation/streaming) |
| LOD | Level of detail: L0 cells, chunks at L3–L6 (L6 is always resident), landmarks packaged separately. | [Streaming](/explanation/streaming) |
| M0 | Omniverse milestone 0: headless RGB, depth and semantic captures of the 24-tile block. | [Omniverse status](/explanation/omniverse-status-and-risks) |
| M1 | Omniverse milestone 1: the core's vehicles and walkers drawn and moved each tick. | [Omniverse status](/explanation/omniverse-status-and-risks) |
| M2 | Omniverse milestone 2: instance ids, label rows and the label-based box check. | [Omniverse status](/explanation/omniverse-status-and-risks) |
| M3 | Omniverse milestone 3: the four environment presets (`day`, `golden`, `dusk`, `night`), per-camera exposure, and night emission (lit windows, street lamps, vehicle beams) driven by the core's `env.night`. | [Omniverse status](/explanation/omniverse-status-and-risks) |
| M4 | Omniverse milestone 4: whole-city streaming, opt-in with `tools/usd/omniverse/run_omniverse.py --stream`. | [Whole-city streaming](/explanation/omniverse-streaming) |
| Map | The API object for queries over the compiled road graph: spawn points, waypoints, junctions, walk routes, ground kind and geolocation. | [Map](/reference/python-api/map) |
| Meshopt | `EXT_meshopt_compression`, the mesh compression used by the fleet and pedestrian GLB builders in `tools/assets/`. | [USD scene layout](/reference/usd-scene-layout) |
| Occlusion | How much of an object is hidden behind other geometry, from 0 to 1; reported with the amodal box. | [Render protocol](/reference/render-protocol) |
| Omniverse | NVIDIA's Isaac Sim/Kit stack, attached to the core as a renderer through `valdrada.render/0`. | [Omniverse design](/explanation/omniverse-design) |
| Persistent tier | The set every load set keeps: all L6 chunks and every landmark package. | [Streaming](/explanation/streaming) |
| PointInstancer | The USD schema the export uses for trees, furniture and roof clutter; Kit charges one semantic uid per instance. | [USD scene layout](/reference/usd-scene-layout) |
| Primary view | The camera whose RGB is the tick's frame: first listening RGB camera, else first listening camera, else first RGB camera; with none, the spectator is the view (`primarySensor()` in `sim/api/bridge.js`). | [Render protocol](/reference/render-protocol) |
| Record | A fixed-layout row in compiled data (a 44-byte building, a 20-byte furniture item in `sim/world/tiledata.js`) or in an ATRK frame (52/44/72-byte actor rows). | [Actor tracks](/reference/actor-tracks) |
| Render protocol | `valdrada.render/0`: `render.hello`, `render.load`, `render.loaded`, `render.state`, `render.capture` and `render.result` between the core and a renderer. | [Render protocol](/reference/render-protocol) |
| Renderer client | A process attached to the core on the render protocol that draws the core's actors and returns planes and labels. It has no message that changes the simulation. | [Omniverse client](/reference/omniverse-client) |
| Renderer tier | A preset (`low`, `medium`, `high`, `cinematic`) fixing the cell grid (5, 7, 9, 11 cells a side), the screen-error threshold, the byte and chunk budgets. | [Streaming](/explanation/streaming) |
| Replicator | Omniverse's capture and annotator API (`omni.replicator.core`), used for the RGB, depth, semantic and instance planes. | [Omniverse design](/explanation/omniverse-design) |
| `rt_subframes` | Frames one Replicator capture step renders, the one that is read included: more of them cost more time per capture; the quality tier's default is 1, 2, 2 or 4. | [Measurements](/reference/measurements) |
| S1 | Spike: a synchronous Replicator capture loop, with timing, camera geometry and frame identity. | [Measurements](/reference/measurements) |
| S2 | Spike: semantic and instance segmentation of point-instanced props. | [Measurements](/reference/measurements) |
| S3 | Spike: per-tick pose write throughput, Fabric `_localMatrix` against plain USD. | [Measurements](/reference/measurements) |
| S4 | Spike: live walker skinning through Fabric joint arrays. | [Measurements](/reference/measurements) |
| Semantic class | One of the 37 ids in `tools/usd/omniverse/semantic_classes.json`. | [Semantic classes](/reference/semantic-classes) |
| Sensor group | Sensors that share a parent, relative transform, field of view and image size; the core issues one capture per group. | [Render protocol](/reference/render-protocol) |
| Spectator | The default viewpoint; its position is where the world streams when no camera is listening. Under `--stream` the renderer holds tiles around every camera of the load set instead. | [Client and World](/reference/python-api/client-and-world) |
| Streaming manager | `core/streaming/stream.mjs`, which turns cameras, the tier and what is resident into a load set. | [Streaming](/explanation/streaming) |
| Synchronous mode | The default: the world advances only on `world.tick()`, and due sensor events arrive before the tick returns. | [Ticks and time](/explanation/tick-and-time) |
| TAA | Temporal anti-aliasing: a per-camera history a raster renderer can keep; the measured Omniverse runs use AA off. | [Measurements](/reference/measurements) |
| Take | In the Python API, a recording of one actor's run and the view (not an ATRK file; see Track): `world.start_take` / `world.stop_take` sample each tick and resample to 30 fps, returning JSON with a `cam` and a `body` row per frame (`TakeRecorder` in `sim/game/control.js`). | [Client and World](/reference/python-api/client-and-world) |
| Tick | One fixed simulation step (`fixed_delta_seconds`, default 0.05 s) that advances the world and emits due captures. | [Ticks and time](/explanation/tick-and-time) |
| Tile | A compiled 512 m binary city unit (`t_<tx>_<tz>.bin`, or `far_<mx>_<mz>.bin` at 2,048 m); 3,532 near tiles and 261 far tiles in `data/tiles`. | [World model](/explanation/world-model) |
| Tile compiler | `tools/pipeline/compile.mjs`, which turns the cached public records into the near and far tile binaries. | [World model](/explanation/world-model) |
| Track | A per-frame trajectory of an actor, as ATRK frames record it for vehicles, walkers and trains; a whole `tracks.atrk` file is also called a take there. | [Actor tracks](/reference/actor-tracks) |
| USD | OpenUSD, the scene description of the city export and of the Omniverse stage. | [USD scene layout](/reference/usd-scene-layout) |
| UsdSkel | USD's skeletal-animation schema, used for the Rocketbox walkers. | [USD scene layout](/reference/usd-scene-layout) |
| Waypoint | A point on a lane with a heading, lane and road data, and a `next(distance)` query. | [Map](/reference/python-api/map) |
| World model | The compiled city: near and far tiles, LOD chunks, cells, landmarks and the tall-building backdrop. | [World model](/explanation/world-model) |

## Related

- [Reference index](/reference/): the other tables.
- [Explanation index](/explanation/): the explanations behind these terms.
