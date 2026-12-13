---
title: "API on the core and the Omniverse renderer"
kind: reference
---

# API on the core and the Omniverse renderer

The `spatialtwin` Python package (`PythonAPI/spatialtwin`, version `0.3.0`) has one public surface. Every call reaches
the headless core, which answers the world, the map, actors, controls, takes, weather state, traffic queries and the
building records itself. Sensor captures are the exception: the core forwards them to the attached renderer over
`valdrada.render/0`, and on this branch the only renderer client is the Omniverse one.

That leaves two deployment shapes, not three:

| | Core only | Core + Omniverse renderer |
|---|---|---|
| Process answering `world.*`, `map.*`, `actor.*`, `building.*` | `tools/core/serve.mjs` → `sim/api/bridge.js` | the same |
| Sensor capture | none; `needs_renderer` | `tools/usd/omniverse/valdrada_omni`, over `valdrada.render/0` |
| Renderer handshake | — | `render.hello` |
| `renderer` name in the protocol | — | `"omniverse"` |
| `server_version` (`Client.get_server_version`) | `0.1.0` (`core/api/server.mjs`) | `0.1.0` |
| API version | `0.1.0` | `0.1.0` |
| Python package | `0.3.0` | `0.3.0` |
| `get_server_info()["renderer"]` | `null` (`sensors: "need a renderer client"`) | `[{renderer, version, outputs, tier, pending, gpu, max_size}]` |

This page is the surface-by-surface comparison of those two shapes: what needs a renderer, where a limit comes from,
the units and the error a script receives. It does not restate the member-by-member reference; for that see
[Python API: Client and World](/reference/python-api/client-and-world) and the pages beside it.

![Where a Valdrada Python API call is answered](/diagrams/api-per-backend.svg)

*The world half of the API is one implementation in `sim/api/bridge.js`; only sensor capture branches to a renderer.
The core answers everything else with no renderer attached.*

## Paths in the evidence column

| Written as | Means |
|---|---|
| `bridge.js` | `sim/api/bridge.js` (the handler table the core runs) |
| `world.py`, `client.py`, `actors.py`, `sensor_data.py`, `transport.py`, `util.py`, `geometry.py` | `PythonAPI/spatialtwin/<file>` |
| `capture.py`, `labels.py`, `pools.py`, `walker_pool.py`, `protocol.py`, `scene.py`, `kit_host.py` | `tools/usd/omniverse/valdrada_omni/<file>` |
| `README_M0.md`, `README_M1*.md`, `README_M2.md`, `README_conformance.md` | `tools/usd/omniverse/valdrada_omni/<file>` |

## `render.hello`: what the Omniverse client announces

| Hello field | Value | Evidence |
|---|---|---|
| Handshake | `render.hello` | `valdrada_omni/client.py:send_hello` |
| `renderer` | `"omniverse"` | `kit_host.connect_core`; `protocol.hello_params` |
| `version` | `"valdrada_omni 0.1.0"` | `protocol.VERSION` |
| `outputs` | All five: `rgb`, `semantic`, `instance`, `depth`, `labels` | `capture.SERVED`; `kit_host.connect_core` |
| `max_size` | `[3840, 2160]` declared; the capture path clamps each side to `1..8192` and renders a non-RGB side above 4096 as tiles of at most 4096, stitched | `protocol.DEFAULT_MAX_SIZE`, `protocol.ACCEPT_MAX_SIZE`; `Capturer._clamp_size`, `tile_grid`, `Capturer._capture_tiled` |
| `tier` | The `--quality` string; default `high`; `--quality-flag` re-applies a tier's RTX settings at runtime but the hello keeps the startup tier | `kit_host.QUALITY_SETTINGS`, `kit_host.apply_quality`, `kit_host.connect_core` |
| `amodal` | `false` by default; `true` only with `--amodal-cuboid` | `kit_host.connect_core`; `README_M2.md` |
| `ground_classes` | Field absent by default, so the core fills; `--renderer-ground-labels` sends `"renderer"` to opt out | `core/api/render.mjs`; `scene.hello_with_renderer_ground_labels` |
| `protocol` / `formats` | `valdrada.render/0`; `{rgb: rgba8, semantic: class_u8, instance: instance_rgba8, depth: depth_f32, labels: labels}`; `albedo` and `normal` are accepted as unannounced `rgba8` guides | `core/api/render.mjs`; `capture.GUIDES`; `Capturer._ensure_guide_annotators` |

`max_size` is a declaration, not a protocol rule ([Render protocol](/reference/render-protocol)). The client declares
4K and accepts up to 8K per axis by tiling a side above 4096.

::: warning `server_version` is not the API version
`Client.get_client_version()` is always `0.3.0`; `Client.get_server_version()` returns the core's `0.1.0`. Use
`get_server_info()["api_version"]` when a script needs the wire/API version.
:::

## What needs a renderer

Everything below is answered by the core with no renderer attached. Only the five camera products need one.

| Class or module | Needs a renderer? | Notes |
|---|---|---|
| `Client` — connect, versions, `get_server_info`, `get_renderer_info(name)`, `wait_for_renderer`, `wait_until_ready`, `get_world`, `close` | No | `get_renderer_info` is `None` until a client attaches; `wait_for_renderer` blocks until one does |
| `World` — `get_settings`, `apply_settings`, `tick`, `wait_until_loaded`, `get_snapshot`, `get_actors`, `spawn_actor`, `try_spawn_actor`, `start_take`, `stop_take`, weather state, ambient traffic, traffic-light state, `get_semantic_classes` | No | `tick` with no listening sensor does not touch a renderer; see [Tick timing](#tick-timing) |
| `World` — `get_buildings(filter=None, near=None, radius=None, *, use=None, landuse=None, bldgclass=None, name=None, address=None, tile=None, limit=None, footprint=False)`, `get_building(id)`, `get_building_at(location)` | No | Answered from the building sidecar (`data/buildings_meta/`), never from a streamed tile |
| `Map` — `name`, `geo_origin`, `get_spawn_points`, `get_waypoint`, `get_junctions`, `plan_walk_route`, `get_surface`, geolocation conversions, `get_road_segments`, `get_topology`, `get_street`, `get_street_names`, `render_2d` | No | Queries see what the streamer has loaded |
| `Actor`, `Vehicle`, `Walker`, `WalkerAIController`, `Spectator`, controls, `ActorList`, `WorldSnapshot` | No | The spectator still moves the streamer's centre |
| `BlueprintLibrary`, `ActorBlueprint` | No | Camera attributes are stored in the core and sent with the capture |
| `Sensor.listen`, `stop`, `destroy`, and a `world.tick` with a due listening sensor | **Yes**, for the group's outputs | Fails `needs_renderer` when nothing attached serves them |
| `SemanticSegmentationImage`, `InstanceSegmentationImage`, `BoundingBoxes`, `ObjectLabel`, `DepthImage`, `SensorData` | **Yes** (built from the capture) | Pixels and label rows come from the renderer; the core does the grouping, the ground fill and the API form |
| `Image`, `Vector3D`, `Location`, `Rotation`, `Transform`, `BoundingBox`, `GeoLocation`, `spatialtwin.util`, `spatialtwin.png` | No | Client-side; no server call |

## Client and transport

| API surface | Core | Behaviour and evidence |
|---|---|---|
| `Client(host="127.0.0.1", port=2000, timeout=120.0, worker_threads=0)` | Served | Retries `socket.create_connection` once a second until `timeout`, then raises `ConnectionError` with the last `OSError` as cause (`Client.__init__`). `worker_threads` is accepted for CARLA-shaped call sites and ignored. |
| `set_timeout(seconds)` | Served | Sets the transport's per-call wait (`Client.set_timeout`; `Transport.call`). |
| `get_client_version()` | `0.3.0` | `__init__.py`. |
| `get_server_version()` | `0.1.0` | `core/api/server.mjs` `SERVER_VERSION`. |
| `get_server_info()` | Served | `api_version`, `engine: "valdrada-core"`, `map`, `renderer` (hub list or `null`) and `sensors` (`core/api/session.mjs`). |
| `wait_until_ready(timeout=300)` | Served | Polls `server.status.ready` once a second, then `server.info`. |
| `get_world()` | Served | Waits for ready, caches one `World`. |
| `close()`, context manager | Served | Closes the socket; pending calls get `connection_closed`. |
| `server.status`, `server.ping` | Served | Answered by the TCP layer before the world is ready (`core/api/server.mjs`). |

## World, time and settings

| API surface | Core | Behaviour and evidence |
|---|---|---|
| `get_settings()` / `apply_settings(settings)` | Served | `{synchronous_mode, fixed_delta_seconds}`; the wire also carries `idle_nap_ms` but the Python object does not. Values are clamped to `0.001..0.5`; a settings change switches the free-run loop (`bridge.js`). |
| `World.tick(seconds=None, raise_on_sensor_error=False)` | Served | Requires synchronous mode (`not_synchronous` otherwise), advances one fixed step and returns the frame; every listening due sensor has delivered before the return (`World.tick`; `bridge.js`). `seconds` is only the transport wait. |
| `wait_until_loaded(timeout=180)` | Served | With a renderer attached, waits for its real asset/streaming status as `pending`/`resident`; `pending` is `compiling`, so it reaches 0 when file loads end and a capture's streaming settles. With `--stream`, `pending` also counts the tiles still to load, so a fresh teleport takes minutes. The core releases only when every attached renderer has the current set in and reports 0 (`core/api/render.mjs`). |
| `get_snapshot()` | Served | `{frame, timestamp, actors[{id, type_id, transform, velocity}]}`, controllers excluded. |
| `get_map()`, `get_spectator()` | Served | `map.info` and actor id 1. |
| `get_blueprint_library()` | Served | Vehicles `vehicle.<kind>`; walkers `walker.pedestrian.NNNN` (or one procedural); `controller.ai.walker`; five cameras. Each call returns fresh `ActorBlueprint` copies, but within one library `find` returns the library's own object, so `set_attribute` on it persists for later `find` calls of the same id. |
| `spawn_actor`, `try_spawn_actor`, `get_actors`, `get_actor` | Served | Vehicles and walkers snap to the ground; sensors and controllers use `attach_to`. `try_spawn_actor` returns `None` on any `SpatialTwinError`; `get_actor` returns `None` on `no_such_actor`. |
| `Actor.destroy()` | Served | Destroys attached sensors and controllers; a second call returns `False`. |
| Weather state (`get_weather`, `set_weather`, presets) | Served | The state is the core's; the image changes only where the renderer applies it (four presets, night emission; no rain). |
| Ambient traffic (`set_ambient_traffic`, `get_ambient_traffic`) | Served | Counts are the core's; the renderer draws what it is sent. |

### Tick timing

`World.tick` closes when every listening due sensor has delivered. With no listening sensor, no renderer is involved
and `last_tick` carries only the step's own timing. With a capture, `last_tick["timing"]["sensors"]` has one entry per
sensor group, and the renderer's own object under `timing.sensors[i]["renderer"]`. Capture failures appear in the
same list as `{sensors: [id], type_id, error, outputs, renderer, available, message}`; the served sensors in the same
tick still deliver. Per-tick numbers are on [Measurements](/reference/measurements).

## Sensors and camera attributes

| API surface | Core + Omniverse | Behaviour and evidence |
|---|---|---|
| Camera blueprints (`sensor.camera.rgb`, `.depth`, `.semantic_segmentation`, `.instance_segmentation`) | Served | Five cameras in the blueprint library; the group is formed by parent, relative transform, horizontal fov and image size (`bridge.js`). |
| `image_size_x`, `image_size_y`, `fov` | Partial | RGB is always the core's view size; only depth, semantic, instance and label cameras honour a requested size, up to the client's `max_size`. |
| `render_mode="pathtrace"`, `samples_per_pixel` | Served | The core forwards `mode`/`spp`; the Omniverse client path-traces the RGB plane with the RTX tracer and the OptiX denoiser and keeps the other planes raster. |
| `exposure_mode`, `exposure_compensation` | Served | The client meters with gain 1.0 and a ±0.1 EV dead-band, reports the result in the capture's timing block and warms four passes on a cut. |
| `amodal` | Partial | No amodal fields unless the host is started with `--amodal-cuboid`; then they are a projected 3D cuboid, not a rendered extent. `amodal_bbox`/`occlusion` are `None` when absent. |
| `min_pixels` | Served | The smallest labelled area over the group is sent with the capture; the core drops smaller rows. |
| `sensor_tick` | Served | Due-sensor scheduling is the core's, in synchronous and asynchronous mode. |
| Instance codes | Served | `code = r + g*256 + b*65536`; `id = code * 5029001 mod 2^24`; 0 for background and stuff. Same codec as the wire protocol. |
| `labels.counts` and `labels.instance_encoding` | Not in Python | The client sends them; the hub's `labelsOut` drops them. Decode the plane with the constants in [Instance codes](/reference/instance-codes). |
| `depth_max` | Partial | `min(far, 1000)` on the live client. |
| Ground fill | Served | With `ground_classes: "core"` the core adds `depth` to the semantic capture, fills unlabelled pixels from the surface map and reports `ground_ms`/`ground_px`. |

## Errors and failure routing

| Code | When | Seen by |
|---|---|---|
| `bad_request`, `bad_json`, `connection_closed` | Malformed or closed transport | The Python call |
| `unknown_method` | A method the core does not know | The Python call |
| `needs_renderer` | No attached renderer serves the group's outputs | `world.tick()` by default (after served sensors delivered), and `last_tick` |
| `renderer_timeout` | No `render.result` within 180 s (plus `spp` seconds for a path-traced capture) | `last_tick`; raised only with `raise_on_sensor_error=True` |
| `renderer_gone` | The client disconnected with captures pending, or between two sensor groups of one tick | `last_tick`; raised only with `raise_on_sensor_error=True` |
| `renderer_exiting` | A renderer answers outstanding captures during shutdown | The pending capture |
| `internal` | A renderer-side failure it reports as internal | `last_tick`; raised only with `raise_on_sensor_error=True` |

A grouped capture is all-or-nothing per sensor, not per plane: one renderer serves the group, and an output it does not
announce is `needs_renderer` for that sensor. The core never splits one capture across renderers. Every code, with the
Python exception aliases, is in [Errors](/reference/errors).

## Facts that used to be per-backend differences

These remain true on this branch even though the other clients are gone, because they come from the core or the
protocol rather than from a particular renderer:

1. **`RGB` ignores `image_size_x`/`image_size_y`.** RGB is always the core's view size; only the other planes honour
   the requested size.
2. **`Client(worker_threads=N)` is accepted and ignored.**
3. **A capture timeout is 180 s by default** (`VALDRADA_CAPTURE_TIMEOUT_MS`).
4. **The declared `max_size` is a declaration.** The Omniverse capture path clamps to 8192 per axis and tiles a side
   above 4096; a tile the GPU cannot hold fails `internal`, which `World.tick()` does not raise by default.
5. **`get_server_version()` is not the API version.** It is `0.1.0` on the core.
6. **`labels.counts` and `labels.instance_encoding` never reach Python.**
7. **Wait for coverage, not for loading, in the block scene.** `wait_until_loaded()` reports Kit's loading work; in
   the default scene it does not promise the static 24-tile block covers the camera. With `--stream` it counts the
   tiles still to load, so give it a timeout of minutes after a teleport.

## Not verified

::: warning What this page does not establish

- **The Omniverse numbers are not cold-start numbers.** The final runs were dev-session runs on a GPU shared with
  other jobs; the quiet-GPU runs of 2026-12-10 stand as the accepted evidence.
- **The `--quality` tiers are not measured.** `high` is Kit's own state and writes nothing; the other tiers were
  verified by writing and reading the RTX settings in a unit test, and no Kit run measured their effect on the image
  or the tick time.
- **`--gpu` device selection is untested.** The flag reaches `SimulationApp.active_gpu`; the host has one GPU.
- **Omniverse depth is the tick's own capture on the Python API path.** S4 observed a stale plane in its rig;
  `check_step0.py` then found depth, semantic and RGB from the same capture. Depth values were not compared with
  another renderer.
- **Nothing is compared with a running Unreal client here.** The Unreal rows of the parity spec are read from the
  plugin source; that client is not part of this branch. Where the parity spec
  (`docs-vitepress/specs/omniverse-ue5-parity.md`) and this page disagree, this page follows the code cited here.

:::

## Related

- [CARLA and Valdrada API compared](/reference/carla-vs-valdrada) — the same features against CARLA 0.9.15/0.9.16.
- [API design](/explanation/api-design) — why the world half is in the core and the renderer is replaceable.
- [Render protocol](/reference/render-protocol) — `render.hello` through `render.result`.
- [Python API: Sensors](/reference/python-api/sensors) — camera attributes and delivered events.
- [Instance codes](/reference/instance-codes) — the code/decode table.
- [Errors](/reference/errors) — every API and renderer code.
- [Measurements](/reference/measurements) — the Omniverse tables in full.
- [Omniverse client API](/reference/omniverse-client-api) — the Python modules behind the renderer.
