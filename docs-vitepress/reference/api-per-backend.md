---
title: "API behaviour per backend"
kind: reference
---

# API behaviour per backend

The `spatialtwin` Python package (`PythonAPI/spatialtwin`, version `0.3.0`) has one public surface, but a call is answered
by one of three deployments: the **browser/Electron page** whose simulation and three.js renderer live in the page, the
**Unreal Engine 5** renderer client, or the **Omniverse** renderer client. All three are answered by the same `bridge.js` handler table: the page runs it directly, while the UE and
Omniverse clients attach to a headless core that runs it.

This page is the per-surface comparison: what each backend actually does, where the behaviour differs, the units and
limits, the error code a script receives, and the measured cost where a measurement exists. It is not a tutorial and it
does not restate the member-by-member reference; for those see [Python API: Client and World](/reference/python-api/client-and-world)
and the pages beside it.

![Where a Valdrada Python API call is answered](/diagrams/api-per-backend.svg)

*The world half of the API is one implementation in `client/src/api/bridge.js`; only sensor capture branches to a
renderer. The browser captures in the page process; the headless core forwards `render.capture` to Unreal or
Omniverse.*

## Paths in the evidence column

| Written as | Means |
|---|---|
| `bridge.js` | `client/src/api/bridge.js` (the handler table both hosts run) |
| `world.py`, `client.py`, `actors.py`, `sensor_data.py`, `transport.py`, `util.py`, `geometry.py` | `PythonAPI/spatialtwin/<file>` |
| `Valdrada*.cpp`, `Valdrada*.h` | `ue_client/ValdradaUE/Plugins/ValdradaRender/Source/ValdradaRender/{Private,Public}/<file>` |
| `capture.py`, `labels.py`, `pools.py`, `walker_pool.py`, `protocol.py`, `scene.py`, `kit_host.py` | `tools/usd/omniverse/valdrada_omni/<file>` |
| `OV/<file>` | `tools/usd/omniverse/valdrada_omni/<file>` |
| `README_M0.md`, `README_M1*.md`, `README_M2.md`, `README_conformance.md` | `tools/usd/omniverse/valdrada_omni/<file>` |

## Status vocabulary

| Status | Meaning in this page |
|---|---|
| **SERVED** | The call behaves as the Python API documents, with the same result shape and units on this backend |
| **PARTIAL** | The call exists but an observable value, row set, limit or timing differs from at least one other backend |
| **NOT SERVED** | The backend does not produce the effect, or silently ignores the setting |
| **DIFFERENT** | A deliberate architectural difference (for example, the page has no `render.hello` at all) |
| **UNKNOWN** | The repository contains no evidence either way |

A status describes the whole row, not every field in it. Where a row is uniform, the behaviour column states the
shared path once.

## The three backends

| | Browser / Electron | Unreal Engine 5 | Omniverse |
|---|---|---|---|
| Process that answers `world.*`, `map.*`, `actor.*` | The Electron page, `server/main.js` → `client/src/api/bridge.js` | A headless core, `core/api/session.mjs` → the same `bridge.js` | A headless core, `core/api/session.mjs` → the same `bridge.js` |
| Sensor capture | `client/src/perception/segRender.js`, in the page | `ue_client/ValdradaUE/Plugins/ValdradaRender`, over `valdrada.render/0` | `tools/usd/omniverse/valdrada_omni`, over `valdrada.render/0` |
| Renderer handshake | None | `render.hello` | `render.hello` |
| `renderer` name in the protocol | — | `"unreal"` | `"omniverse"` |
| `server_version` (`Client.get_server_version`) | `0.6.1` (`server/main.js:23,123`) | `0.1.0` (`core/api/server.mjs:12,40`) | `0.1.0` (`core/api/server.mjs:12,40`) |
| API version | `0.1.0` (`bridge.js:26`) | `0.1.0` | `0.1.0` |
| Python package | `0.3.0` (`PythonAPI/spatialtwin/__init__.py:10`) | `0.3.0` | `0.3.0` |
| What `get_server_info()["renderer"]` returns | Key absent (`bridge.js:1131-1138`) | `[{renderer, version, outputs, tier, pending, gpu, max_size}]` or `null` (`core/api/render.mjs:535`) | Same list (`core/api/render.mjs:535`) |

The browser and the headless core run the *same* `bridge.js` handler table, so `World`, `Map`, `Actor`, controls,
takes, weather state and traffic queries are not three implementations. The differences below begin where a camera is
involved.

::: warning `server_version` is not the API version
`Client.get_client_version()` is always `0.3.0`. `Client.get_server_version()` returns the Electron host's `0.6.1` on
the browser backend and the core's `0.1.0` on the UE and Omniverse backends. Use `get_server_info()["api_version"]`
when a script needs the wire/API version.
:::

## `render.hello`: what each backend announces

The page does not speak the render protocol; it renders in-process and exposes none of these fields. The two renderer
clients announce themselves before serving a capture.

| Hello field | Browser / Electron | UE5 | Omniverse | Evidence |
|---|---|---|---|---|
| Handshake | None | `render.hello` | `render.hello` | `ValdradaClient.cpp:206-223`; `valdrada_omni/client.py:send_hello` |
| `renderer` | — | `"unreal"` | `"omniverse"` | `ValdradaClient.cpp:211`; `kit_host.connect_core`; `protocol.hello_params` |
| `version` | — | `"ValdradaRender 0.2, Unreal Engine <major>.<minor>"` | `"valdrada_omni 0.1.0"` | `ValdradaClient.cpp:212`; `protocol.VERSION` |
| `outputs` | Not advertised; fixed `rgb`, `semantic`, `instance`, `depth`, `labels` | `rgb`, `depth` always; `semantic` only if `M_client_semantic` loaded and compiled; `instance`, `labels` only if `M_client_id` loaded | All five: `rgb`, `semantic`, `instance`, `depth`, `labels` | `bridge.js:89-95`; `ValdradaClient.cpp:213-217`; `capture.SERVED`; `kit_host.connect_core` |
| `max_size` | Not advertised; RGB is the window's drawing buffer, other outputs allocate a render target of the requested size | `[3840, 2160]` declared; the capture code accepts and clamps any request to `1..8192` per axis | `[3840, 2160]` declared; the capture path clamps each side to `1..8192` and renders a non-RGB side above 4096 as tiles of at most 4096, stitched | `bridge.js:500`; `ValdradaClient.cpp:218-219`; `ValdradaCapture.cpp:28-29`; `protocol.DEFAULT_MAX_SIZE`, `protocol.ACCEPT_MAX_SIZE`; `Capturer._clamp_size`, `tile_grid`, `Capturer._capture_tiled` |
| `tier` | Not advertised; `--quality low/medium/high/cinematic` changes the page's own rendering | The `--quality` string (`low`, `medium`, `high`, `cinematic`); default `high` | The `--quality` string; default `high`; `--quality-flag` re-applies a tier's RTX settings at runtime but the hello keeps the startup tier | `docs/ue-client.md:95`; `ValdradaClient.h:43-44`; `kit_host.QUALITY_SETTINGS`, `kit_host.apply_quality`, `kit_host.connect_core` |
| `amodal` | Not advertised; the page measures amodal boxes itself | `true` when `M_client_id` exists, else `false` | `false` by default; `true` only with `--amodal-cuboid` | `ValdradaClient.cpp:221`; `kit_host.connect_core`; `README_M2.md` |
| `ground_classes` | Not applicable: the page labels its own ground meshes | Field absent, so the core fills unlabelled ground (`GROUND_DEFAULT.unreal = true`) | Field absent by default, so the core fills; `--renderer-ground-labels` sends `"renderer"` to opt out | `core/api/render.mjs:53-62`; `scene.hello_with_renderer_ground_labels`; `kit_host.connect_core` |
| `protocol` / `formats` | — | `valdrada.render/0`; `{rgb: rgba8, semantic: class_u8, instance: instance_rgba8, depth: depth_f32, labels: labels}` | Same; `albedo` and `normal` are also accepted as unannounced `rgba8` guides | `ValdradaClient.cpp:210`; `core/api/render.mjs:31,494-499`; `capture.GUIDES`, `Capturer._ensure_guide_annotators` |

`max_size` is a declaration, not a protocol rule (`reference/render-protocol.md`). Both live renderers declare 4K and
accept up to 8K per axis; Omniverse reaches 8K by tiling a side above 4096. The page declares nothing.

## Complete public surface

Every public class and member, with the backend sensitivity of the class. `SERVED` in the last column means the
member's result is identical on all three backends; "camera" points at the sections below.

| Class or module | Public members | Backend sensitivity |
|---|---|---|
| `Client` | `Client(host="127.0.0.1", port=2000, timeout=120.0, worker_threads=0)`; `set_timeout`, `get_client_version`, `get_server_version`, `get_server_info`, `get_renderer_info(name=None)`, `wait_for_renderer(timeout=900, name=None, progress=None)`, `wait_until_ready(timeout=300)`, `get_world`, `close`, context manager | `get_server_version` and `get_server_info` differ; the renderer info is `none` on a core with no renderer and `builtin` on the Electron server; `worker_threads` is accepted and ignored on every backend |
| `World` | `get_settings`, `apply_settings`, `tick(seconds=None, raise_on_sensor_error=False)`, `wait_until_loaded(timeout=180)`, `get_snapshot`, `get_map`, `get_spectator`, `get_blueprint_library`, `spawn_actor`, `try_spawn_actor`, `get_actors(filter=None)`, `get_actor(id)`, `start_take`, `stop_take`, `get_weather`, `set_weather`, `set_ambient_traffic`, `get_ambient_traffic`, `get_traffic_light_state`, `get_semantic_classes`, `get_buildings(...)`, `get_building(id)`, `get_building_at(location)`; `last_tick` | `tick` timing shape, `wait_until_loaded`, `set_weather` visual effect differ; the three building calls are answered by the core and fail with `unknown_method` on the browser/Electron backend; the rest is shared `bridge.js` |
| `WorldSettings` | `synchronous_mode=True`, `fixed_delta_seconds=0.05` | SERVED |
| `WeatherParameters` | `time_of_day="day"`, `rain=0.0`; presets `Day`, `Golden`, `Dusk`, `Night`, `RainyDay`, `RainyNight` | State SERVED; visual application differs (`set_weather`): all three apply the four presets, only the page draws rain |
| `ActorBlueprint` | `id`, `tags`, `has_tag`, `has_attribute`, `get_attribute`, `set_attribute`, `attributes` | Camera attributes differ; vehicle/walker attributes SERVED |
| `BlueprintLibrary` | iteration, `len`, indexing, `find(id)`, `filter(pattern)` | SERVED |
| `Actor` | `id`, `type_id`, `parent`, `attributes`, `bounding_box`, `is_alive`; `get_transform`, `get_location`, `set_transform`, `set_location`, `get_velocity`, `get_speed`, `set_target_velocity`, `destroy` | SERVED |
| `ActorList` | `filter(pattern)`, `find(actor_id)` | SERVED |
| `Vehicle` | `apply_control`, `get_control`, `get_obstacle_ahead`, `set_autopilot` | SERVED |
| `VehicleControl` | `throttle`, `steer`, `brake`, `hand_brake`, `reverse`, `to_dict` | SERVED |
| `Walker` | `apply_control` | SERVED |
| `WalkerControl` | `direction`, `speed`, `jump`, `to_dict` | SERVED |
| `WalkerAIController` | `start`, `stop`, `go_to_location`, `set_max_speed`, `get_state` | SERVED |
| `Spectator` | `follow(actor, mode=None)`, `unfollow()` | Sensor poses and streaming centre SERVED; the visible window view differs (page/UE only) |
| `Sensor` | `listen(callback)`, `stop`, `is_listening`, `destroy` | Camera: see [Sensors](#sensors-and-camera-attributes) |
| `Map` | `name`, `geo_origin`; `get_spawn_points`, `get_waypoint`, `get_junctions`, `plan_walk_route`, `get_surface`, `geolocation_to_location`, `transform_to_geolocation` | SERVED; queries see what the core/page streamer has loaded |
| `Map` (core-only calls) | `get_road_segments(center=None, radius=None)`, `get_topology()`, `get_street(name)`, `get_street_names()`, `render_2d(center=None, radius=300.0, size=1024, *, buildings=True, color_by="use", roads=True, junctions=True, labels=False, north_up=True)` | Answered by the core: SERVED on UE5 and Omniverse, `unknown_method` on the browser/Electron backend; no renderer needed |
| `RoadSegment`, `Map2D` | `id`, `name`, `polyline`, `length`, `width`, `lanes`, `lanes_per_direction`, `oneway`, `road_class`, `speed_limit`, `node_a`, `node_b`, `junction_a`, `junction_b`, `reversed`, `distance_to`; `width`, `height`, `pixels`, `legend`, `world_to_pixel`, `pixel_to_world`, `get_pixel`, `save_to_disk`, `to_numpy` | Data classes built from core answers; same on every backend that has the core |
| `Waypoint` | `id`, `road_id`, `lane_id`, `s`, `transform`, `lane_width`, `lanes`, `is_junction`, `road_class`, `oneway`, `speed_limit`, `road_name`; `next(distance)` | SERVED |
| `Junction`, `JunctionArm` | `id`, `location`, `signalized`, `names`, `arms`; `road_id`, `heading`, `lanes`, `oneway`, `road_class`, `road_name` | SERVED |
| `TrafficLightState` | `state`, `time_left`, `cycle`, `axis` | SERVED as data; lenses are unlit in UE and Omniverse |
| `WorldSnapshot` | `frame`, `timestamp`, `len`, iteration, `find(actor_id)` | SERVED |
| `SensorData` | `frame`, `timestamp`, `sensor_id`, `type_id`, `transform`, `width`, `height`, `fov`, `raw_data`; factory `from_event(meta, blobs)` | Camera: see [Outputs](#outputs-and-formats) |
| `spatialtwin.sensor_data` constants | `ID_MUL=3635641`, `ID_INV=5029001`, `ID_MOD=1<<24` | SERVED; protocol-wide instance codec |
| `Image` | `to_numpy()`, `save_to_disk(path, alpha=False)` | SERVED; pixels differ by renderer |
| `SemanticSegmentationImage` | class attribute `classes`; `to_numpy`, `colorize`, `save_to_disk(path, colorize=True)` | PARTIAL: class rules differ |
| `BoundingBoxes` | `labels`, `camera`, `classes`; `filter`, `to_dict`, `save_to_disk` | PARTIAL: row set and amodal differ |
| `InstanceSegmentationImage` | everything `BoundingBoxes` has; `instance_ids()`, `mask(label_or_id)`, `save_to_disk(path, labels=True)` | PARTIAL: row set differs |
| `ObjectLabel` | `id`, `class_id`, `class_name`, `actor_id`, `bbox`, `amodal_bbox`, `occlusion`, `truncated`, `area`, `location`, `yaw`, `extent`, `to_dict` | PARTIAL: amodal optional by backend |
| `DepthImage` | `depth_max`, `to_numpy()`, `to_array()`, `save_to_disk(path)` | PARTIAL: `depth_max` is 1000 m on the page and `min(far, 1000)` on both live renderers |
| `Vector3D`, `Location` | arithmetic, `length`, `squared_length`, `distance`, `distance_2d`, `dot`, `cross`, `make_unit_vector`, `to_dict`, `from_dict` | SERVED (client-side) |
| `Rotation` | `pitch`, `yaw`, `roll`, `matrix`, `get_forward_vector`, `get_left_vector`, `get_right_vector`, `get_up_vector`, `to_dict`, `from_dict` | SERVED (client-side) |
| `Transform` | `location`, `rotation`, `transform_point`, `inverse_transform_point`, `get_matrix`, `get_inverse_matrix`, vector getters, `to_dict`, `from_dict` | SERVED (client-side) |
| `BoundingBox` | `location`, `extent`, `rotation`, `get_local_vertices`, `get_world_vertices`, `from_dict` | SERVED |
| `GeoLocation` | `latitude`, `longitude`, `altitude` | SERVED |
| `spatialtwin.util` | `camera_intrinsics(width, height, fov)`, `project_point(point, camera, width, height, fov)`, `project_bbox(actor_transform, bbox, camera, width, height, fov)`, `CocoWriter(classes, thing_only=True)` with `add(...)`/`save(path)`, `draw_boxes_rgb(image, labels, color_of=None, thickness=2)`, `label_vertices(label)`, `kitti_calib(width, height, fov)`, `kitti_object(label, camera, types=None)`, `KITTI_TYPES` | SERVED (client-side) |
| `spatialtwin.png` | `encode_png(width, height, data, channels=4, bitdepth=8, level=6)`, `write_png(path, width, height, data, channels=4, bitdepth=8)` | SERVED (client-side) |
| Errors | `SpatialTwinError(code, message)`, `ConnectionClosed`; aliases `ValdradaError` and `BoundlessError` | Codes differ where a renderer fails; see [Errors](#errors-and-failure-routing) |

## Client and transport

| API surface | Browser / Electron | UE5 | Omniverse | Behaviour and evidence |
|---|---|---|---|---|
| `Client(host, port, timeout=120, worker_threads=0)` | SERVED | SERVED | SERVED | Retries `socket.create_connection` once a second until `timeout`; raises `ConnectionError` with the last `OSError` as cause (`Client.__init__`). `worker_threads` is accepted but never read. |
| `set_timeout(seconds)` | SERVED | SERVED | SERVED | Sets the transport's per-call wait (`Client.set_timeout`; `Transport.call`). |
| `get_client_version()` | `0.3.0` | `0.3.0` | `0.3.0` | `__init__.py:10`; `Client.get_client_version`. |
| `get_server_version()` | `0.6.1` | `0.1.0` | `0.1.0` | Page's `server.status` (`server/main.js:23,123`) versus core's `SERVER_VERSION` (`core/api/server.mjs:12,40`). |
| `get_server_info()` | PARTIAL | SERVED | SERVED | Page: `api_version`, `engine: "valdrada"`, `map`, `resolution`, `gpu`, `fps`, frame/settings/geo, but **no `renderer` key** (`bridge.js:1131-1138`). Core adds `engine: "valdrada-core"`, `renderer` (hub list or `null`) and `sensors` (`core/api/session.mjs:157-160`). |
| `wait_until_ready(timeout=300)` | SERVED | SERVED | SERVED | Polls `server.status.ready` once a second, then `server.info` (`Client.wait_until_ready`). |
| `get_world()` | SERVED | SERVED | SERVED | Waits for ready, caches one `World` (`Client.get_world`). |
| `close()`, context manager | SERVED | SERVED | SERVED | Closes the socket; pending calls get `connection_closed` (`Transport.close`). |
| `server.status`, `server.ping` | SERVED | SERVED | SERVED | Answered by the host's TCP layer before the world is ready (`server/main.js:123-124`; `core/api/server.mjs:39-41`). |

## World, time and settings

| API surface | Browser / Electron | UE5 | Omniverse | Behaviour and evidence |
|---|---|---|---|---|
| `WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)` | SERVED | SERVED | SERVED | Local value object (`WorldSettings`). |
| `get_settings()` | SERVED | SERVED | SERVED | `{synchronous_mode, fixed_delta_seconds}`; the wire also carries `idle_nap_ms` but the Python object does not (`World.get_settings`; `bridge.js:1140`). |
| `apply_settings(settings)` | SERVED | SERVED | SERVED | Returns the new frame. The page/core clamp `fixed_delta_seconds` to `0.001..0.5` and switch the free-run loop when `synchronous_mode` changes (`bridge.js:1141-1147`). |
| `World.tick(seconds=None, raise_on_sensor_error=False)` | PARTIAL | PARTIAL | PARTIAL | All: requires synchronous mode (`not_synchronous` otherwise), advances one fixed step and returns the frame; every listening due sensor has delivered before return (`World.tick`; `bridge.js:663-685`). The **timing shape** differs; see [Tick timing](#world-tick-semantics-and-timing). `seconds` is only the transport wait. |
| `wait_until_loaded(timeout=180)` | PARTIAL | PARTIAL | PARTIAL | Page: waits for the streamer's ring plus renderer-hub idle when a renderer is attached (`bridge.js:1152-1172`; `core/api/session.mjs:88`). UE: truthful `pending` from level/cell streaming (`ValdradaStreaming.cpp:354-407`). Omniverse: answers Kit's real asset/streaming status as `pending`/`resident`; `pending` is `compiling`, so it reaches 0 when file loads end and a capture's streaming settles (`Host.load_report`, `Host.on_load`, `Host.refresh_load`). The core releases only when every attached renderer has the current load set in and reports 0 (`core/api/render.mjs:533-534`). With `--stream`, `pending` also counts the tiles still to load, so a fresh teleport takes minutes (124 to 214 s with actors drawn, 65 to 75 s without, in the measured runs). Measured attach with no prior tick (block scene): `pending 0`, return in 0.37 s (`{'loaded': True, 'seconds': 0.4, 'tiles': 17, 'macro': 0}`) |
| `get_snapshot()` | SERVED | SERVED | SERVED | `{frame, timestamp, actors[{id, type_id, transform, velocity}]}`, controllers excluded (`bridge.js:1166-1170`). |
| `get_map()` | SERVED | SERVED | SERVED | `map.info` → `Map(name, geo_origin)` (`World.get_map`). |
| `get_spectator()` | SERVED | SERVED | SERVED | Actor id 1 (`World.get_spectator`). |
| `get_blueprint_library()` | SERVED | SERVED | SERVED | Cached list; each call returns fresh `ActorBlueprint` copies (`World.get_blueprint_library`), but within one library `find` returns the library's own object each time, so `set_attribute` on it persists for later `find` calls of the same id. Vehicles: `vehicle.<kind>`; walkers: `walker.pedestrian.NNNN` (or one procedural); `controller.ai.walker`; five cameras (`bridge.js:96-120`). |
| `spawn_actor`, `try_spawn_actor` | SERVED | SERVED | SERVED | Vehicles/walkers snap to the ground; sensors/controllers use `attach_to` (`World.spawn_actor`; `bridge.js:1173-1187`). `try_spawn_actor` returns `None` on any `SpatialTwinError`. |
| `get_actors(filter=None)`, `get_actor(id)` | SERVED | SERVED | SERVED | `get_actor` returns `None` on `no_such_actor` (`World.get_actor`); glob filter (`bridge.js:1171-1172`). |
| `Actor.destroy()` | SERVED | SERVED | SERVED | Destroys attached sensors/controllers; second call returns `False` (`actors.py:92-96`). |

### `World.tick` semantics and timing

| | Browser / Electron | UE5 | Omniverse |
|---|---|---|---|
| What a tick waits for | One engine frame (`advance`), then every due sensor group's in-process capture | One core step, then one `render.capture` per due sensor group over TCP; the renderer answers with planes | Same core sequencing; the Kit host runs `rep.orchestrator.step(rt_subframes=2)` per capture |
| Synchronous mode | Default; the world does not move between ticks | Same | Same |
| Asynchronous mode | The page free-runs on real time; sensors fire on their own clock and failures are logged, not raised | The core free-runs; the renderer draws the latest state | Same core free-run; the Kit host throttles idle updates |
| `last_tick["timing"]` shape | `step_ms`, `sensors[]` with per-group `switch` or `switch_ms`, `rgb_ms`, `labels_ms`, `labels` (the capture's own timing), `encode_send_ms`, `total_ms` (`bridge.js:678-682,831-899`) | Core `step_ms`, `sensors[]` with `switch`, `render_ms`, `renderer` (the UE timing block), `total_ms`; failure rows add `unserved` (`bridge.js:777-829`) | Same core envelope; the renderer block is the Omniverse one |
| Renderer timing keys | — | `depth_ms`, `exposure_ev`, `render_ms`, `readback_ms`, `convert_ms`, `renders`, `rgb_ms`, `semantic_ms`, `albedo_ms`, `normal_ms`, `instance_ms`, `instance_px`, `instance_unknown_px`, `total_ms` (`ValdradaCapture.cpp:305-321,397,575-620`) | The full list is in [Diagnostics and timing](/features/diagnostics-and-timing#the-renderer-s-timing-block-per-backend): `step_ms`, `read_ms`, `read_ms_by`, `convert_ms`, `subframes`, `first`, `renders`, `cut`, `warm_frames`, `warm_steps`, `burst`, `render_mode`, the pose/fov fields, per-plane `*_ms`, instance/label fields, the path-tracer block (`spp`, `spp_rendered`, `pt_*`, `denoise`), `tiled`/`tiles`/`tile_size`, the exposure block, the look block (`env_look_applied`, `env_look_unsupported`, `env_fog_opacity_600m`, `night_light_ms`) and `total_ms` (`Capturer.__call__`) |
| Failure reporting | `sensor` rows only for a renderer-backed core; the in-page capture path has no `needs_renderer` entry (it has pixels) | One row per affected sensor in `timing.sensors`, with `sensors`, `type_id`, `error`, `outputs`, `renderer`, `available`, `message` | Same |
| `World.tick` raising | Raises `SpatialTwinError("needs_renderer", …)` for this client's listening sensors whose group the chosen renderer does not serve; in-page it does not arise | Raises the same by default; transient codes stay in `last_tick` | Raises the same by default; transient codes stay in `last_tick` |

`World.tick` raising `needs_renderer` by default is new in the `0.2.0` wheel (`World.tick` in `PythonAPI/spatialtwin/world.py`).
On `0.1.x` the tick returned and the sensor simply never delivered.

## Environment and traffic

| API surface | Browser / Electron | UE5 | Omniverse | Behaviour and evidence |
|---|---|---|---|---|
| `get_weather()` | SERVED | SERVED | SERVED | Returns the stored `{time_of_day, rain}` (`bridge.js:1193`). |
| `set_weather(WeatherParameters)` | SERVED (visual) | SERVED (visual) | SERVED (visual, M3) | Page: `sky.apply` changes the sun/sky and `weather.set` the rain (`bridge.js:1188-1192`; `World.set_weather`). UE: `ApplyEnv` repositions the sun/moon, swaps the time-of-day look, drives night emission, fog, atmosphere, film and skylight (`ValdradaClient.cpp:391-495`). Omniverse: `EnvApplier` writes the preset sun/dome/base EV, `night.py` drives windows, 64 street lamps and 12 beams, and the exposure hook meters each camera (`OV/env.py`, `OV/night.py`; README_M3.md). Rain is drawn by the page only; UE and Omniverse parse it and do not draw it (`docs/ue-client.md:157`). |
| `get_traffic_light_state(heading)` | SERVED | SERVED | SERVED | One 40 s cycle: NS green 0–15, yellow to 18, all red to 20; EW green 20–35, yellow to 38 (`bridge.js:1093-1105`). Lenses are unlit in UE and Omniverse; the query is simulation data. |
| `set_ambient_traffic(vehicles, walkers)` | SERVED | SERVED | SERVED | Defaults 620 vehicles / 520 walkers; API actors are never counted or removed; `0` empties the streets (`bridge.js:1106-1120`; `World.set_ambient_traffic`). UE and Omniverse draw the resulting state through their pools; the page draws them in-process. |
| `get_ambient_traffic()` | SERVED | SERVED | SERVED | Targets plus `vehicles_now` / `walkers_now` (`bridge.js:1195`). |
| `get_semantic_classes()` | SERVED | SERVED | SERVED | 37-class Cityscapes-compatible table from `segRender.js` `CLASS_ROWS`; cached after the first call (`World.get_semantic_classes`; `bridge.js:1391`). |
| `start_take(actor, name="api_take")` | SERVED | SERVED | SERVED | Records a vehicle/walker and the view at 30 fps (`World.start_take`; `bridge.js:1255-1260`). The Omniverse conformance run produced take JSON (`README_conformance.md`). |
| `stop_take(path=None)` | SERVED | SERVED | SERVED | Returns the take and writes JSON when `path` is given (`World.stop_take`). |
| `Spectator.follow(actor, mode=None)` | SERVED (window + sensors) | PARTIAL (window; sensors) | PARTIAL (no window) | Follow writes the engine camera and copies its pose back onto the spectator, so spectator-attached cameras and the streaming centre follow on every backend (`bridge.js:578-589,1245-1253`). The page shows it; UE applies `view` to its server-window camera (`ValdradaClient.cpp:435-446`); Omniverse ignores `view` (no window). |

## Map and content

| API surface | Browser / Electron | UE5 | Omniverse | Behaviour and evidence |
|---|---|---|---|---|
| `Map.get_spawn_points(center=None, radius=150, spacing=30)` | SERVED | SERVED | SERVED | Lane-centre transforms facing travel, every `spacing` m; centre defaults to the spectator (`bridge.js:1048-1060`; `Map.get_spawn_points`). |
| `Map.get_waypoint(location, heading=None, max_distance=30)` | SERVED | SERVED | SERVED | `None` when no lane edge is within `max_distance`; positive `lane_id` follows the road direction (`Map.get_waypoint`; `bridge.js:1366-1377`). |
| `Waypoint.next(distance)` | SERVED | SERVED | SERVED | One waypoint per onward road past a junction (`Waypoint.next`). |
| `Map.get_junctions(center=None, radius=120)` | SERVED | SERVED | SERVED | Three-or-more-arm junctions, nearest first (`Map.get_junctions`; `bridge.js:1067-1090`). |
| `Map.plan_walk_route(start, end)` | SERVED | SERVED | SERVED | `(length, [Location])` over sidewalks/crosswalks; `no_route` when the loaded graph has no path (`Map.plan_walk_route`). |
| `Map.get_surface(location)` | SERVED | SERVED | SERVED | `{height, kind, road}`; kinds include `sidewalk`, `curb`, `asphalt`, `gutter`, `busred`, `paint`, `grass` (`Map.get_surface`; `bridge.js:1386-1390`). |
| `geolocation_to_location` / `transform_to_geolocation` | SERVED | SERVED | SERVED | WGS84 around 40.7831 N, 73.9712 W (`Map.geolocation_to_location`). |
| `Map.get_road_segments(center=None, radius=None)`, `get_street(name)`, `get_street_names()` | NOT SERVED (`unknown_method`) | SERVED | SERVED | The road graph, one `RoadSegment` per road segment with polyline, width, lanes, one-way flag, street name and end junctions; answered by the core from the traffic model's graph (`core/api/roadmap.mjs`), no renderer. Sees the tiles the core streamed (`map.get_road_segments`). |
| `Map.get_topology()` | NOT SERVED (`unknown_method`) | SERVED | SERVED | CARLA's `(entry, exit)` waypoint pairs, one per lane direction, built from the road segments and `map.waypoint_next`. |
| `Map.render_2d(...)` | NOT SERVED (`unknown_method`) | SERVED | SERVED | A pure-Python 2D map from the road graph, the junctions and the building footprints; needs the core only, never a renderer (`spatialtwin/map2d.py`). |
| `World.get_buildings(...)`, `get_building(id)`, `get_building_at(location)` | NOT SERVED (`unknown_method`) | SERVED | SERVED | Building metadata from the per-tile sidecar `buildings_meta/`; the core reads a tile's shard when a query reaches it, and a query that names no tile or place searches the tiles the core has loaded (`core/api/buildings.mjs`). |
| `Waypoint.road_name`, `Junction.names`, `JunctionArm.road_name` | SERVED | SERVED | SERVED | The street names, filled by `bridge.js` from the tile header's name table. |
| Map coverage | The page's streamer ring | UE's streamed 1 km blocks/cells/far chunks (`ValdradaStreaming.cpp:101-407`) | Default: static 24-tile Harlem block plus a fixed far ring (`kit_host.open_scene`); opt-in `--stream`: the whole city as tile payloads round every camera (`stream.py`) | Map **queries** follow the core's/page's streamer, not the renderer's stage; the visual coverage still differs. In the default scene a camera outside the Omniverse block sees only the far ring (see [Measurements](/reference/measurements)); with `--stream` it sees the city, after a load of minutes ([How the whole city loads in Omniverse](/explanation/omniverse-streaming)). |

## Actors and control

| API surface | Browser / Electron | UE5 | Omniverse | Behaviour and evidence |
|---|---|---|---|---|
| `Actor` fields and transforms | SERVED | SERVED | SERVED | `get_transform` returns the world pose; an attached sensor's `set_transform` sets its relative offset (`actors.py:71-90`; `bridge.js:1197-1225`). |
| `Actor.get_velocity`, `get_speed` | SERVED | SERVED | SERVED | World-frame ENU m/s (`actors.py:83-87`). |
| `Actor.set_target_velocity` | SERVED | SERVED | SERVED | Vehicles must be off autopilot (`autopilot` otherwise); walkers get a direction/speed (`bridge.js:1226-1232`). |
| `Vehicle.apply_control(VehicleControl)` | SERVED | SERVED | SERVED | `throttle`/`brake` in `[0,1]`, `steer` in `[-1,1]` (right positive, up to 35° at the wheels); refused with `autopilot` while the autopilot is on (`actors.py:100-107`; `bridge.js:1233-1241`). |
| `Vehicle.get_control()` | SERVED | SERVED | SERVED | Current control dict (`actors.py:105-106`). |
| `Vehicle.get_obstacle_ahead(max_distance=30, width=2.2)` | SERVED | SERVED | SERVED | Nearest road user in a corridor ahead of the bumper; returns `{distance, kind, actor_id, speed}` or `None`; background actors have `actor_id` 0 (`actors.py:109-114`; `bridge.js:1269-1291`). |
| `Vehicle.set_autopilot(enabled, route=None)` | SERVED | SERVED | SERVED | Lanes, signals, car following, yielding; `off_road` when more than 12 m from a driveable lane; `route` is a list of `straight`/`left`/`right` (`actors.py:115-121`; `bridge.js:1293-1319`). |
| `Walker.apply_control(WalkerControl)` | SERVED | SERVED | SERVED | World-frame direction (only x, y matter), speed m/s; cancels an AI route (`actors.py:124-126`; `bridge.js:1321-1329`). |
| `WalkerAIController.start/stop/go_to_location/set_max_speed/get_state` | SERVED | SERVED | SERVED | Sidewalk/crosswalk planning; states `stopped`, `idle`, `walking`, `arrived`; `no_route` when no path (`actors.py:128-148`; `bridge.js:1330-1362`). |
| Hero/arcade bodies | SERVED | SERVED | SERVED | `role_name="hero"` or `physics="arcade"` uses the play-mode car/walker body; the same `control.js` code runs in the page and the core (`bridge.js:79-82,588-618`). |

## Sensors and camera attributes

All cameras are spawned through `world.spawn_actor` and follow their parent. A group is cameras with the same parent,
relative transform, `fov` and image size; the **primary** camera is the first listening RGB camera, else the first
listening camera, else the first RGB camera, else the spectator (`bridge.js:504-514,831-838`).

| Attribute | Browser / Electron | UE5 | Omniverse | Behaviour and evidence |
|---|---|---|---|---|
| `fov` (horizontal degrees, default 90) | SERVED | SERVED | SERVED | The bridge converts horizontal to vertical with the image aspect and sends `fov_y_deg` (`bridge.js:42,516-519,345-348`). UE uses the same vertical fov; Omniverse sets the focal length from it and the fixed 20.955 mm aperture (`capture.H_APERTURE`, `Capturer._apply_camera`; `ValdradaCapture.cpp:41-46,534-536`). |
| `image_size_x` / `image_size_y` | PARTIAL | PARTIAL | PARTIAL | Non-RGB captures use the requested size. RGB is forced to the server `--res` on every backend (`bridge.js:355-357`). Page: no declared maximum; allocates a render target of the requested size (`segRender.js:1143-1156`). UE: clamps each axis to `1..8192` (`ValdradaCapture.cpp:28-29`). Omniverse: clamps each axis to `1..8192` and tiles a non-RGB side above 4096 (`Capturer._clamp_size`, `Capturer._capture_tiled`). |
| `sensor_tick` (seconds, default 0 = every tick) | SERVED | SERVED | SERVED | Due check and async retry are in the shared bridge (`bridge.js:655-661,688-710`). |
| `amodal` (int, default 0) | PARTIAL (true amodal) | PARTIAL (road users alone) | PARTIAL (off by default) | Page: the N largest objects of the amodal classes are re-rendered alone, so the amodal box/area includes everything that hid them, and `occlusion = 1 - visible/amodal`; the blueprint documents about 5 ms per measured object (`segRender.js:1528-1562`; `ActorBlueprint.set_attribute`). UE: the instance pass draws the road users' id copies with the scene hidden; road users still occlude each other (`ValdradaCapture.cpp:463-467,468-520`). Omniverse: no amodal fields at all unless the host runs `--amodal-cuboid`; then the box is the union of visible pixels and the projected 3D cuboid, not a rendered second pass (`LabelState.labels_block`, `LabelState._amodal`). `ObjectLabel.amodal_bbox`/`occlusion` are `None` when absent. |
| `min_pixels` (default 30) | SERVED | SERVED | SERVED | Rows smaller than this are dropped; all backends compare against visible pixel count, not amodal (`segRender.js:1517-1519`; `ValdradaCapture.cpp:522-523`; `LabelState.labels_block`). |
| `exposure_mode` (`"auto"`/`"manual"`, RGB only) | **NOT SERVED** | SERVED | SERVED (M3) | The page stores the attribute but its own frame keeps a fixed exposure (`bridge.js:357-360`). UE meters median luma toward the time-of-day key, with clamps and compensation (`ValdradaCapture.cpp:432-462`). Omniverse applies Unreal's meter per capture group and writes the global tonemap exposure (`env.EnvApplier`, `env.ExposureController`; README_M3.md §2.2), with gain 1.0 and a ±0.1 EV dead-band. |
| `exposure_compensation` (EV, RGB only) | **NOT SERVED** | SERVED | SERVED (M3) | Same path; UE adds it to the camera EV (`ValdradaCapture.cpp:439-440,315`), and Omniverse adds it in both auto and manual modes and reports `exposure_camera_ev`. |
| `render_mode` (`"raster"`/`"pathtrace"`) | **NOT SERVED** (no path tracer; the frame is the page's usual one) | **SERVED**: the RGB plane is path-traced, other planes raster | **SERVED**: the RGB plane is path-traced (RTX path tracer, 3 bounces), other planes raster | `spawnSensor()` stores the attribute and `renderClientSensors` sends `mode`/`spp` for the group's RGB camera (`bridge.js:362-364,795`); `core/api/render.mjs:451`; `Capturer.__call__`, `Capturer._pathtrace_rgb`. A host check asserts the forwarding through the real core (`check_outputs_host.py` section 7). |
| `samples_per_pixel` (default 64) | **NOT SERVED** | **SERVED**: `spp`, clamped to 1–4096 | **SERVED**: `spp`, clamped to 1–4096; Omniverse renders at most 32 samples per Kit frame and spreads `spp` evenly over `ceil(spp / 32)` frames (33 renders 2 × 17), and reports `spp_rendered` | Same forwarding; `core/api/render.mjs:451`; `capture.pt_spp_split`, `Capturer._pathtrace_rgb` |
| `denoise` (`render.capture` only, default `true`) | Not applicable | **SERVED** | **SERVED** (OptiX denoiser on the last sample) | Not a camera attribute, so a Python sensor cannot set it; `core/api/render.mjs:451` does not forward it and the renderer's default applies. Omniverse reports it as `denoise` in the timing block (`Capturer._pathtrace_rgb`) |
| `warm` (`render.capture` only) | Not applicable | **SERVED**: 16 frames after a cut, else 1 | **SERVED**: the same default; a request value wins | `capture.WARM_ON_CUT`, `capture.warm_steps`; the timing block reports `warm_frames`, `warm_steps` and `renders` |
| `burst` (`render.capture` only, default `false`) | Not applicable | **SERVED**: warm frames in one tick | **ECHOED**: the warm frames are always rendered inside the capture call, so the flag changes nothing and the timing block reports it | `Capturer.__call__`; `protocol.CaptureRequest` |
| `Sensor.listen(callback)` | SERVED | SERVED | SERVED | Callback runs on the transport reader thread, before the producing tick returns (`actors.py:162-171`). On a core with no renderer, `sensor.listen` itself fails `needs_renderer` (`core/api/session.mjs:152-156`). |
| `Sensor.stop`, `is_listening`, `destroy` | SERVED | SERVED | SERVED | Removes the listener and asks the server to stop (`actors.py:173-179`). |
| Camera grouping cost | One engine frame per extra pose | One warm-up (1 frame; 16 after a cut >300 cm or >10°), then one capture per group | One render product per size (a new size pays a warm-up). A capture group at a pose different from the previous capture's pays a full frustum re-cull: about 5 s per pose switch, 11–13 s per tick with three groups and ~35 s for far poses (measured 2026-12-09, under investigation, F2). Keep one pose per tick. | `bridge.js:763-770`; `ValdradaCapture.cpp:77-85`; `capture.pose_jump`, `capture.warm_steps`; `README_M1.md`; `README_conformance.md` F2 |

## Outputs and formats

| Output | Browser / Electron | UE5 | Omniverse | Behaviour and evidence |
|---|---|---|---|---|
| `rgb` (`rgba8`) | PARTIAL (three.js/Lumen-less look) | PARTIAL (Lumen + film look) | PARTIAL (RTX raster, ACES) | All W×H×4, rows top to bottom; UE and Omniverse write A=255, the page returns the drawing buffer's alpha. Page reads the engine's drawing buffer and flips OpenGL rows (`bridge.js:895`); UE reads `SCS_FinalColorLDR` (`ValdradaCapture.cpp:295-330`); Omniverse forces alpha 255 (`Capturer._rgba`). Appearance cannot be pixel-compared across backends. |
| `depth` (`depth_f32`) | PARTIAL — `depth_max = 1000 m` | PARTIAL — `depth_max = min(far, 1000 m)` | PARTIAL — `depth_max = min(far, 1000 m)` | Page: the depth pass encodes 24-bit metres, decoded to f32 with `max_m = 1000` (`segRender.js:1486,1661`; `bridge.js:733-741`). UE: scene depth in cm → metres, clamp at `min(far, DepthMaxM=1000)` (`ValdradaCapture.cpp:264-285`; `ValdradaClient.h:51`). Omniverse: `distance_to_image_plane`, non-finite or ≥ `min(far, 1000)` → `depth_max` (`capture.DEPTH_MAX_M`, `capture.depth_plane`). Measured: `far` 20000 → 1000.0; `far` 500 → 500.0 (`out/spikes/outputs_parity/results.json`). |
| `semantic` (`class_u8`) | PARTIAL | PARTIAL | PARTIAL | Page: clear colour is class 1 (sky); every material writes its own class; ground meshes are labelled directly (`segRender.js:1158-1164`). UE: custom stencil per component; a class-0 pixel whose depth is `≥ 0.999 × depth_max` becomes 1 (sky) (`ValdradaCapture.cpp:361-379`). Omniverse: Replicator semantic name → class id, then Unreal's sky rule: class 0 with depth `≥ 0.999 × depth_max` becomes the table's `sky` id (`capture.class_plane`). UE and Omniverse then get the core ground fill for class-0 ground pixels; the page does not need it. The page and Omniverse keep curb and paint classes; UE's component stencil has no curb/paint split, so its ground fill yields road/sidewalk there. Omniverse releases `roof_structure` to fit its uid table. |
| `instance` (`instance_rgba8`) | PARTIAL — many static **things** have codes | PARTIAL — road users only | PARTIAL — pool road users only | All encode `code = id × 3,635,641 mod 2^24`, `id = code × 5,029,001 mod 2^24` (alpha 255 on UE/Omni; Python reads RGB), 0 = background/stuff (`sensor_data.py:21,173-183`). Page labels vehicles, walkers and visible thing-class statics; its instanced thing pools get ids within the 600 m radius (`segRender.js:412,758-776,846-940,1501-1527`). UE builds id copies only for road users — vehicles (moving and parked), walkers and wheels; trains carry code 0, static scenery has no code (`ValdradaActors.cpp:348-454,468-470`). Omniverse maps Replicator uids to actor-pool roots only; static scenery is code 0 (`labels.LabelState`; `README_M2.md`). |
| `bounding_boxes` / `labels` | PARTIAL | PARTIAL | PARTIAL | Same row sets as `instance`; `labels` travels in the JSON header, never as a blob (`bridge.js:813-823`). `min_pixels`, visible `bbox`, `area`, `truncated`, largest-first ordering are common. |
| `albedo`, `normal` (denoiser guides) | Not served | Served without being announced: `DiffuseAlbedo` and world `normals`, `rgba8` | Served without being announced: the same two `rgba8` planes; albedo is upsampled from Kit's half-resolution AOV (`capture.albedo_plane`, `capture.normal_plane`) | Neither is a sensor output in the Python API: they are reachable in a direct `render.capture`, as on Unreal. Normals are `0.5 + 0.5 n` of the world normal; a straight-down camera reads 128,255,128 on the ground (`out/spikes/outputs_parity/results.json`) |
| Amodal fields | PARTIAL (measured) | PARTIAL (road users alone) | PARTIAL (off; opt-in cuboid) | See the `amodal` attribute row. Python's `ObjectLabel.amodal_bbox` is `None` when the backend emitted none. |
| `labels.camera` | SERVED | SERVED | SERVED | `{pos, quat, yaw, pitch, roll, fov_y_deg, aspect, near, far, K, lonlat}` in the renderer frame (x east, y up, z south) (`segRender.js:1454-1470`; `ValdradaCapture.cpp:575-604`; `labels._camera_block`). The bridge also adds `sensor_transform` in the API frame (`bridge.js:746-760`). |
| `labels.counts`, `labels.instance_encoding` | Not exposed by Python | Not exposed by Python | Not exposed by Python | UE and Omniverse include `instance_encoding` and `counts` in the renderer's label block (`ValdradaCapture.cpp:605-611`; `LabelState.labels_block`), but the hub's `labelsOut` keeps only `camera`, `sensor_transform`, `instances` and `classes` (`bridge.js:746-760`). `BoundingBoxes` therefore has no `counts`/`instance_encoding` attribute on any backend. |

### Plane formats

All three backends return the same Python-side formats; the differences are precision and row provenance, not the
layout.

| Format | Output | Plane | Encoding | Backend notes |
|---|---|---|---|---|
| `rgba8` | `rgb` | `W × H × 4` bytes, rows top to bottom | R, G, B, A; A=255 on UE/Omni, the page's buffer value | Page reads the WebGL buffer bottom-up and flips it (`bridge.js:895`); UE copies `FColor` R,G,B and writes A=255 (`ValdradaCapture.cpp:317-318`); Omniverse copies rgb and forces A=255 (`Capturer._rgba`). |
| `depth_f32` | `depth` | `W × H` little-endian float32, row-major | Metres along the camera's view axis; `depth_max` marks no geometry | Page derives it from a 24-bit `rgb24` depth pass (`segRender.js:1661`); UE converts centimetres to metres (`ValdradaCapture.cpp:280-283`); Omniverse uses `distance_to_image_plane` float32 (`capture.depth_plane`). |
| `class_u8` | `semantic` | `W × H` bytes | Class id 0–255 from the 37-class table | Page maps the palette colour back to the id (`bridge.js:720-731`); UE reads the stencil (`ValdradaCapture.cpp:361-379`); Omniverse maps label names (`capture.class_plane`). |
| `instance_rgba8` | `instance` | `W × H × 4` bytes | `code = r + g·256 + b·65536`; id = code × 5,029,001 mod 2²⁴; alpha is 255 on UE/Omni and unused by Python | Same codec everywhere (`sensor_data.py:21`; `ValdradaCapture.cpp:516`; `protocol.code_for_id`). |
| `labels` | `labels` | No blob | JSON object in the sensor header | `camera`, `sensor_transform`, `instances`, `classes` after the hub; see [Label semantics](#label-semantics-shared-by-every-backend). |

### Label semantics shared by every backend

| Field | Meaning | Evidence |
|---|---|---|
| `ObjectLabel.id` | Session-sequential label id, stable per key, first-seen order | `segRender.js` id allocation; `ValdradaActors.cpp:116-119`; `labels.py` `LabelState` |
| `ObjectLabel.class_id` / `class_name` | Id and name from the 37-class table; vehicles are `car` 19, `bus` 20, `truck` 21; walkers `pedestrian` 23 | `segRender.js:56-94`; `World.get_semantic_classes` |
| `ObjectLabel.actor_id` | The API actor id parsed from the key's `api<id>` suffix, else 0 | `bridge.js:742-744,746-760` |
| `ObjectLabel.bbox`, `area`, `truncated` | Visible pixels only; `bbox` is `[x, y, w, h]` top-left; `truncated` when the box touches the image edge | `sensor_data.py:109-141`; `ValdradaCapture.cpp:534-537`; `LabelState.labels_block` |
| `ObjectLabel.location`, `yaw`, `extent` | Ground point below the object centre, heading degrees, half sizes `(along heading, across, up)`. The hub turns the renderer's `dims [w, h, l]` into `extent {x: l/2, y: w/2, z: h/2}` | `bridge.js:753-758`; `sensor_data.py:122-141`; `util.py:93-117` |
| `ObjectLabel.occlusion` | `1 − visible_area / amodal_area` when measured; `None` when the backend emitted no amodal fields | `sensor_data.py:131-132`; page `segRender.js`; UE `ValdradaCapture.cpp:544-555`; Omniverse `LabelState._amodal` |
| Instance id range | Page: instanced thing pools within 600 m (`segRender.js:412,758-776`); buildings, vehicles and walkers are registered by their own keys. UE/Omniverse: road-user actors in the core's renderer region, 300 m around each camera by default (`core/api/render.mjs:26`), plus parked vehicles farther out | `core/api/render.mjs:26-28,272-285` |

Trains are drawn by UE (rigid boxes or models) and by Omniverse (rigid boxes of 15.5 × 2.6 × 3.6 m; no model is exported)
but carry **no class and no id copy** on either, so neither produces a train label row (`ValdradaActors.cpp:448-454`;
`TrainPool` in `valdrada_omni/trains.py`). The 37-class table has no train class, so the page cannot label one as a train
either.

## Errors and failure routing

The Python exception is one class, `SpatialTwinError`, with `.code` and `.message` (`PythonAPI/spatialtwin/transport.py`). The backend
changes which code arrives. Python-side failures that never cross the wire are `ConnectionError` from `Client(...)`,
`TimeoutError` from a call or `wait_until_ready`, `KeyError` from `BlueprintLibrary.find`, `ImportError` from a
numpy-backed method, `ValueError` from `spatialtwin.png.encode_png`, and `ValueError` from the transport's request encoder
when an argument is a non-finite float (`NaN`/`Infinity`, named in the message); they are the same on every backend.

| Condition | Browser / Electron | UE5 | Omniverse | Notes |
|---|---|---|---|---|
| A sensor's output is not announced | Cannot happen through the page's five fixed cameras | `unsupported_output` from the plugin → the core converts it to **`needs_renderer`** for Python (`ValdradaCapture.cpp:49-56`; `core/api/render.mjs:464-470`) | Same conversion (`Capturer.__call__`; `core/api/render.mjs:464-470`) | The tick raises `needs_renderer` by default and names the sensor and missing outputs. |
| No renderer attached at all | Not applicable | `sensor.listen` fails `needs_renderer`; a capture has no renderer | Same | `core/api/session.mjs:152-156`; `bridge.js:843-856`. |
| Capture size above the backend's limit | UNKNOWN; no guard, the render target allocation is the only limit | Clamped to 8192 per axis, no error (`ValdradaCapture.cpp:28-29`) | Clamped to 8192 per axis, no error; a side above 4096 is tiled (`Capturer._clamp_size`, `tile_grid`, `Capturer._capture_tiled`). The only `internal` is the GPU guard refusing a tile product that does not fit (`Capturer._check_gpu_headroom`, `gpu_headroom_error`) | `internal` is transient: `World.tick()` does **not** raise it by default; the failure stays in `last_tick["timing"]["sensors"]`. |
| No camera block in a direct `render.capture` | Not applicable | `bad_request` (`ValdradaCapture.cpp:33-38`) | `bad_request` (`parse_camera`, `Capturer.__call__`) | Unreachable through the Python API: the core always fills a valid `camera` (`core/api/render.mjs:447`). |
| Malformed camera block | Not applicable | `bad_request` for a missing or unreadable `pos`/`quat`; other failures `internal` (`ValdradaCapture.cpp:33-46`) | `bad_request`: `parse_camera` raises `BadRequest` for a missing camera, a `pos` or `quat` that is not 3 or 4 finite numbers, a zero quaternion, or a projection that cannot render, and `Capturer.__call__` answers it with `Capturer._reject` | Any other handler exception reaches `RendererClient._on_capture`, which sends `internal`. Measured on Kit (`check_outputs_parity.py` section B, cold start): six malformed cameras all answered `bad_request` and the next capture was served. |
| Renderer timeout | Not applicable | `renderer_timeout` after 180 s (`+ spp × 1000 ms` for a path trace) | Same | `core/api/render.mjs:24,452-455`; transient by default. |
| Renderer disconnects with a capture pending | Not applicable | `renderer_gone` | `renderer_gone` | `core/api/render.mjs:526-531`. A renderer that detaches between two sensor groups of one tick also fails the groups not yet sent with `renderer_gone` (`client/src/api/bridge.js` `renderClientSensors`); until 2026-12-11 they failed with `internal: P.group is not a function`. |
| Renderer shuts down with a capture pending | Not applicable | `renderer_exiting` | `renderer_exiting` | `ValdradaClient.cpp:181-183`; `link.py` `cancel_pending`. |
| API errors | `unknown_method`, `unknown_blueprint`, `no_such_actor`, `wrong_actor_type`, `no_such_waypoint`, `not_synchronous`, `off_road`, `no_route`, `pool_full`, `autopilot`, `bad_weather`, `no_take`, `no_traffic`, `no_walkers`, `internal` | Same | Same | All raised in the shared `bridge.js`; see [Errors](/reference/errors). |
| Host and framing errors | `bad_request`, `bad_json`, `connection_closed`; Electron also `server_closing` when the window is gone | `bad_request`, `bad_json`, `connection_closed`; no `server_closing` | `bad_request`, `bad_json`, `connection_closed`; no `server_closing` | `server/main.js:115,121,147`; `core/api/server.mjs:39,85-91`; `SpatialTwinError`. |

Renderer-side codes a Python client does not receive directly are `unsupported_output` (converted to `needs_renderer`), `not_a_renderer` (a `render.*` request before `render.hello`) and `bad_protocol` (`core/api/render.mjs:487,515`).

`World.tick(raise_on_sensor_error=True)` raises for every capture failure of this client's sensors, including the
transient codes above; the served sensors in that tick have already delivered (`World.tick`, `World._raise_sensor_errors`). In asynchronous
mode there is no tick to raise: every failure is logged and the sensor stays silent until it is served again
(`bridge.js:693-710`).

## Measured cost

The numbers are not like-for-like: different scenes, GPUs, quality settings and capture sets. Rows state their
condition. See [Measurements](/reference/measurements) for the full Omniverse table and the ground-fill scaling.

| Backend | Condition | Measured | Source |
|---|---|---|---|
| Browser / Electron | RTX 3060 Laptop, 1280×720, W 120th St & Amsterdam, 60 ticks after 5 warm-up; ms per step (not p50/p95) | none 54; RGB 67; depth 90; RGB+semantic+instance 152; + amodal for 8 objects 219; + vehicle RGB 201 | `docs/api/python_api.md:160-170` |
| Unreal Engine 5 | RTX 6000 Ada, release 0.6.2 smoke test, 1280×720 RGB + depth, `--quality low` | first tick 2.4–2.5 s; following ticks 0.14–0.26 s (range, no p50/p95 stated) | `docs/ue-client.md:86-88` |
| Omniverse | RTX 3090, 24-tile block, 1280×720, one Kit process | M0 rgb+depth+semantic, renderer ground: p50 176 ms / p95 221 ms; with core fill: p50 1,276 / p95 2,806 ms; M1 634 vehicles: 216 / 334 ms; 150 walkers: 184.2 / 185.8 ms; S1 capture loop: 123.9 / 131.1 ms | `reference/measurements.md` |
| Omniverse | M2 labels, 1280×720, rgb+semantic+instance, core fill | final cold run on a quiet GPU (`check_m2.py`, `out/kitgate/S1_m2.log`): capture total p50 179.4 → 295.8 ms with the instance pass (+116 ms), p95 203.4 → 970.2 ms (one spike among 8 ticks); plane decode + labels p50 46.9 ms; readout `instance` 0.8 ms p50. The earlier run after the pose-change work gave +102.7 ms at p95 | `tools/usd/omniverse/valdrada_omni/README_M2.md` |
| Ground fill (core, shared by UE and Omniverse when the core fills) | 1280×720 flat synthetic depth, warm p50/p95 | 3 m top-down 65.7 ms; 25 m 5,934 ms; 80 m 8,510 ms | `reference/measurements.md` |

The Omniverse label run's own acceptance is **30/31** checks: every non-cost check passes; the +30 ms cost target does
not (`README_M2.md`). The 37-surface conformance run (`conformance_api.py`) on the final code reads **34 PASS / 0 FAIL / 2
UNSUPPORTED(expected) / 1 SKIPPED** (`--no-large`, dev session, 2026-12-11); the skipped row is the 4000 × 2200 / 8192 × 8192
capture, above the 1920 × 1080 cap used on the shared GPU. An earlier cold start with the GPU shared read 32 PASS / 3 FAIL /
2 UNSUPPORTED (three-group tick time of 3.2–3.8 s against a 3 s bar, large captures refused by the capture guard, and the
async row after that refusal), and a dev-session run before the reload fix read 30 PASS / 4 FAIL on a black raster; both
are superseded. Labels after a camera pose change pass since the F1 fix.

## World content and coverage

| Aspect | Browser / Electron | UE5 | Omniverse | Evidence |
|---|---|---|---|---|
| Geometry source | Page streamer tiles | Streamed 1 km blocks, 128 m cells, far chunks, landmarks | Default: static 24-tile USD block plus a fixed far ring; opt-in `--stream`: master stage with every near tile and far cell as a payload (`out/usd_full/scene_full.usda`) | `ValdradaStreaming.cpp:101-407`; `kit_host.open_scene`; `scene.py` |
| Load sets | Page streamer; `world.wait_until_loaded` uses its ring | Real `render.load` resolution, fading, `pending`, `resident` | Answers Kit's asset/streaming status as `pending`/`resident`: `levels`, `cells`, `chunks`, `levels_pending`, `cells_pending`, `compiling`; the static stage never gains tiles. With `--stream` `pending` also counts the tiles and far cells still to load or hide and `resident` adds `far`, `night`, `buildings`, `uids`; the hello sends `load_cameras` so `render.load` carries the cameras (`kit_host.py` `Host.load_report`, `stream.py`) | `core/api/render.mjs:332-347,533-534`; `ValdradaStreaming.cpp:354-407`; `Host.load_report`, `Host.on_load`, `Host.refresh_load` |
| Trains | Drawn by the page's sim | Drawn rigid, no class or id | Drawn as boxes (`TrainPool`), no class or id | `ValdradaActors.cpp:430-454`; `valdrada_omni/trains.py` |
| Ambient vehicles/walkers | Drawn in-page | Drawn through pools | Drawn through USD/Fabric pools | `bridge.js:1106-1120`; `pools.py`; `walker_pool.py` |
| Signal lenses | Animated from the phase clock | Not lit (the bytes are read only to skip signal records) | Not lit (bytes decoded but no prim driven) | `client/src/sim/signals.js:1-60`; `ValdradaActors.cpp:430`; `valdrada_omni/actors.py` `decode_signal` |
| Night look | Page sky/weather | Four presets, night emission, moon, fog | Four presets, per-preset dome, sun/moon, night windows plus 64 street lamps and 12 beams, auto/manual exposure (M3) | `ValdradaClient.cpp:391-547`; `env.EnvApplier`; `night.NightLayer`; README_M3.md |

## Behaviours that differ for a script author

1. **`World.tick()` raises `needs_renderer` by default.** Since wheel `0.2.0`, a listening sensor whose group the chosen
   renderer cannot serve raises after the served sensors deliver. On `0.1.x` the tick returned and that sensor was
   simply absent. Catch it, or stop the sensor.
2. **`depth_max` is `min(far, 1000 m)` on both live renderers.** Page and UE return sky at 1000 m; Omniverse does
   too, and reports `far` only when the camera's far plane is below 1000 m (measured: 1000.0 at `far` 20000, 500.0 at
   `far` 500). `DepthImage.depth_max` reports the value the server actually sent; read it rather than assuming.
3. **The page's `bounding_boxes` rows include static things; UE's and Omniverse's do not.** Buildings, vegetation,
   signals, hydrants, signs and street furniture get ids and rows on the page (instanced statics within its 600 m
   id radius); UE and Omniverse label only road users in the renderer's actor region (300 m around a camera by default). Dataset class
   histograms and row counts therefore differ even when the view looks the same.
4. **`amodal` means three different things.** Page: the object is re-rendered alone, so every occluder is removed. UE:
   the scene is hidden but road users still occlude each other. Omniverse: no amodal fields at all unless the host
   enables `--amodal-cuboid`, and then they are a projected 3D cuboid, not a rendered extent. `amodal_bbox`/`occlusion`
   are `None` when absent.
5. **`exposure_mode` and `exposure_compensation` work on UE and, since M3, Omniverse.** The page accepts the attributes
   but keeps its own fixed exposure. Omniverse's meter uses gain 1.0 and a ±0.1 EV dead-band, reports the result in the
   capture's timing block, and warms four passes on a cut (Unreal uses 1.65 and 16).
6. **`render_mode="pathtrace"` and `samples_per_pixel` work on the two live renderers.** `spawnSensor()` stores both
   and the group sends `mode`/`spp` to the renderer. UE and Omniverse path-trace the RGB plane and keep the other planes
   raster; the browser has no path tracer and draws its usual frame. `denoise`, `warm` and `burst` are protocol fields
   without a camera attribute: Omniverse denoises by default and renders every warm frame inside the capture call.
7. **`set_weather` changes the image on all three live backends, with different scope.** Page: presets, night emission and
   rain. UE: presets, night materials, fog/atmosphere/film from a take; no rain. Omniverse: presets, night
   windows/lamps/beams, and from a take its `sun`, film grade, vignette, grain and fog/aerial/atmosphere extinction (fog
   in-scatter and atmosphere scattering are not reproduced); no rain. The presets are four discrete looks, not a
   continuous sun path.
8. **`wait_until_loaded()` reports Kit's loading work, not coverage.** The Kit host answers `pending`/`resident` from
   Kit's asset and streaming status (`pending` is `compiling`; shader compiles are not counted), and the call returns
   when every attached renderer has the current set in and reports 0. In the default scene it still does not promise the static 24-tile
   block covers the camera: coverage is a separate question. With `--stream` it counts the tiles still to load, so it returns when the ring round every camera is in (minutes for a fresh teleport in the measured runs); give it a timeout of minutes.
9. **`get_server_version()` is not the API version.** It is `0.6.1` on the Electron page and `0.1.0` on the core;
   `get_server_info()["renderer"]` is absent on the page and a list (or `null`) on the core.
10. **The declared `max_size` is not the real limit.** Both live renderers declare 3840×2160 and accept up to 8192 per
    axis; UE renders a larger non-RGB request as one product, Omniverse tiles a side above 4096 and stitches. Only a
    4096² tile the GPU cannot hold fails `internal`, which `World.tick()` does **not** raise by default.
11. **Semantic sky is now one rule on the live renderers.** Page sky is the semantic clear colour; UE and Omniverse
    both call a pixel sky when its class is 0 and its depth is ≥ 0.999 × `depth_max`. UE and Omniverse then receive the
    core's ground fill; the page labels ground itself. Omniverse keeps curb/paint classes and loses
    `roof_structure`; UE's fill yields road/sidewalk where it has no curb/paint class.
12. **Instance and label ids cover different objects.** Same codec, same alpha, same visible-pixel boxes, but the page
    includes static things and UE/Omniverse do not; neither UE nor Omniverse emits a train row, although both draw
    train cars.
13. **A grouped camera capture is all-or-nothing per sensor, not per plane.** One renderer serves a group: an output it
    does not announce is `needs_renderer` for that sensor even if another attached renderer could serve it. The core
    never splits one capture across renderers. Served sensors in the same group still deliver.
14. **RGB ignores `image_size_x`/`image_size_y` on every backend.** RGB is always the server `--res`; only depth,
    semantic, instance and label cameras honour the requested size.
15. **`Client(worker_threads=N)` is accepted and ignored.** No backend starts worker threads from it.
16. **`Spectator.follow()` moves spectator-attached cameras and the streaming centre everywhere, but the visible
    window only on the page and UE.** Omniverse has no window; its sensors still follow.
17. **`labels.counts` and `labels.instance_encoding` never reach Python.** UE and Omniverse send them; the hub's
    `labelsOut` drops them. Decode the plane with the constants in [Instance codes](/reference/instance-codes).

## Not verified

::: warning What this page does not establish

- **UE was not run for this page.** Its rows come from the plugin source and `docs/ue-client.md`; the repository has no
  UE capture to compare. Whether the shipped `ValdradaRender 0.7.1` binary matches the source read here is unknown
  (the plugin's own version string still says `ValdradaRender 0.2`).
- **The browser's above-4K behaviour is unmeasured.** No guard exists; a large `image_size` allocates a large WebGL
  render target. Whether it fails, returns black, or succeeds depends on the GPU and driver.
- **Omniverse depth is the tick's own capture on the Python API path.** S4 observed `distance_to_image_plane` returning
  the previous capture while rgb/semantic were current in its rig; `check_step0.py` then teleported an actor between
  ticks through the API and found depth, semantic and RGB from the same capture (subframes 1 and 2, with a failing
  negative control). Depth values were not compared with Unreal's. The `VALDADA_DEBUG_STALE_DEPTH=1` switch reproduces
  the lag as a negative control (`capture.STALE_DEPTH_ENV`).
- **Tiled captures were run on Kit once, on a quiet GPU, on code before the FXAA default.** 8192² in 4 tiles and the vertical aperture-offset sign are
  confirmed (`check_outputs_parity.py` 97/97, `out/kitgate/P3_outputs_parity.log`); runs on a GPU shared with other jobs
  hit the capture guard or Kit's own out-of-memory.
- **The `--quality` tiers are not measured.** `high` is Kit's own state and writes nothing; `low`, `medium` and
  `cinematic` were verified by writing and reading the RTX settings in a unit test, and no Kit run measured their effect
  on the image or the tick time.
- **`--gpu` device selection is untested.** The flag reaches `SimulationApp.active_gpu`; the host has one GPU, so no run
  has shown a frame on a second device.
- **The `compiling` window is time-boxed.** Kit's streaming-busy flag counts only for 2 s after a capture (and only
  while no file load is in flight), so under continuous heavy captures `wait_until_loaded()` can return while streaming
  continues. That is deliberate: the flag never settles on a renderer that has not rendered, and counting it forever
  would hang the call.
- **Omniverse label conformance.** `README_M2.md` records 30/31 checks (cost target missed) and three unmodified
  tutorials passing. The 37-surface run (`conformance_api.py`, `README_conformance.md`) is summarised above; its final
  code was run in a dev session on a GPU shared with other jobs, not as a cold start. Unreal's `e2e_api.py` and
  `e2e_check.py` were run unchanged against the final code in the same dev session and pass (labels 60 of 60 instance
  frames, actors, wheels, lamps; 72 files in 50 ticks), as do all 22 `PythonAPI/examples`; neither was run at a cold start.
- **The parity spec is the reference for Omniverse against Unreal.** `docs/specs/omniverse-ue5-parity.md` (final state
  2026-12-11) states the evidence and the date of each row. Where the spec and this page disagree, this page follows the
  code cited here.
- **The Omniverse `--amodal-cuboid` semantics are an open owner decision**, not a parity claim: the projected cuboid
  over- or under-estimates and does not know which pixels another object actually hides.
- **Tick p50/p95 cannot be compared across backends.** The page numbers are 60-tick averages on an RTX 3060 Laptop,
  UE's are a range on an RTX 6000 Ada at `--quality low`, and Omniverse's are on an RTX 3090 with different stage and
  capture sets.
- **`exposure_ev` is not a first-class field.** It is reported in the `renderer` block of
  `last_tick['timing']['sensors']` by UE and, since M3, by Omniverse; neither the core nor the Python API turns it into
  a field.

:::

## Related

- [CARLA and Valdrada API compared](/reference/carla-vs-valdrada) — the same features against CARLA 0.9.15/0.9.16.
- [API design](/explanation/api-design) — why the world half is shared and the renderer is replaceable.
- [Rendering clients](/explanation/rendering-clients) — the three-client architecture.
- [Render protocol](/reference/render-protocol) — `render.hello` through `render.result`.
- [Python API: Sensors](/reference/python-api/sensors) — camera attributes and delivered events.
- [Instance codes](/reference/instance-codes) — the code/decode table.
- [Errors](/reference/errors) — every API and renderer code.
- [Measurements](/reference/measurements) — the Omniverse tables in full.
- [Omniverse client API](/reference/omniverse-client-api) — the Python modules behind the Omniverse column.
