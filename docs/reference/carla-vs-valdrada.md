---
title: "CARLA and Valdrada API compared"
kind: reference
---

# CARLA and Valdrada API compared

The `spatialtwin` package (`PythonAPI/spatialtwin`, version 0.3.0) is modelled on CARLA's Python API and uses the same
object names and verbs where the New York simulation has them. This page lists the CARLA classes and says what the
Valdrada package does with each one: the same name and signature, a renamed call, a different signature or return, or
nothing. The map, the renderer, the sensor set and the coordinate frame differ, so a CARLA script does not run
unchanged.

- CARLA names, signatures and defaults are taken from the 0.9.x Python API reference and the sensor reference:
  [`carla.Client`](https://carla.readthedocs.io/en/latest/python_api/#carlaclient),
  [`carla.World`](https://carla.readthedocs.io/en/latest/python_api/#carlaworld),
  [`carla.Actor`](https://carla.readthedocs.io/en/latest/python_api/#carlaactor),
  [`carla.Vehicle`](https://carla.readthedocs.io/en/latest/python_api/#carlavehicle),
  [sensors](https://carla.readthedocs.io/en/latest/ref_sensors/),
  [blueprint library](https://carla.readthedocs.io/en/latest/bp_library/) and
  [coordinates](https://carla.readthedocs.io/en/latest/coordinates/). Class anchors are cited per section.
- Valdrada behaviour is checked against the package source and the reference pages
  [Client and World](/reference/python-api/client-and-world), [Actors](/reference/python-api/actors),
  [Sensors](/reference/python-api/sensors), [Map](/reference/python-api/map), [Utilities](/reference/python-api/utilities),
  [Errors](/reference/errors) and [Semantic classes](/reference/semantic-classes).

Status vocabulary used in every table:

| Status | Meaning |
|---|---|
| **SAME** | The name, signature and meaning carry over; units and frame follow the table below. |
| **RENAMED** | The object or verb exists under another name in Valdrada. |
| **DIFFERENT** | The name exists but the signature, units, frame, defaults or error behaviour differs; the note gives the exact difference. |
| **ABSENT** | No counterpart. The note gives the Valdrada alternative when one exists. |
| **ADDED** | A Valdrada-only call with no CARLA item, listed next to the CARLA item it replaces or complements. |

::: warning Version scope
The CARLA side is the published 0.9.15/0.9.16-era API. CARLA adds calls between minor releases (V2X, Ackermann
control, large-map settings, light manager). This page does not claim a per-minor-version diff; check a method against
the `carla` package actually installed when a row matters. The Valdrada side is fixed at package 0.3.0.
:::

```mermaid
flowchart LR
  C["CARLA body frame<br/>left-handed, x forward, y right, z up<br/>yaw 0 = +X, +yaw turns right"]
  V["Valdrada body frame<br/>right-handed, x forward, y left, z up"]
  W["Valdrada world, ENU<br/>x east, y north, z up<br/>yaw 0 = east, +yaw turns left"]
  C -->|"offset (x, y, z) to (x, -y, z)<br/>rotation (pitch, yaw, roll) to (pitch, -yaw, -roll)"| V
  V -->|"Rotation.matrix() = Rz(yaw) Ry(-pitch) Rx(roll)"| W
```

## Frames, units and encodings

| Property | CARLA | Valdrada | Status |
|---|---|---|---|
| World axes | x forward, y right, z up | x east, y north, z up | **DIFFERENT** |
| Handedness | Left-handed | Right-handed | **DIFFERENT** |
| World origin | Map/OpenDRIVE origin | 40.7831 N, 73.9712 W, altitude 0 | **DIFFERENT** |
| Distances | Metres | Metres | **SAME** |
| Angles | Degrees in the API; radians only where a field says so (radar, IMU, compass) | Degrees in `Rotation` and `steer`; the take JSON stores `heading` in radians and rotation as quaternions | **DIFFERENT** (scope of radians) |
| Rotation constructor | `Rotation(pitch, yaw, roll)`, intrinsic order yaw, pitch, roll | `Rotation(pitch, yaw, roll)`, body-to-world `Rz(yaw) · Ry(-pitch) · Rx(roll)` | **DIFFERENT** (frame and signs) |
| Yaw zero | +X of the world | East | **DIFFERENT** |
| Positive yaw | Turns right (clockwise viewed from above) | Turns left (counter-clockwise from east) | **DIFFERENT** |
| Actor body frame | x forward, y right, z up | x forward, y left, z up | **DIFFERENT** (y mirrored) |
| Camera axis | Looks along +x; image right is +y | Looks along +x; image right is −y | **DIFFERENT** (consistent with the body mirror) |
| Image bytes | BGRA, 8 bits per channel (`Image.raw_data`) | RGBA, 8 bits per channel (`Image.raw_data`) | **DIFFERENT** (channel order) |
| Depth | 24-bit fixed point packed into BGRA; decoded by `ColorConverter.Depth` | `float32` metres along the view axis in `DepthImage` | **DIFFERENT** |
| Semantic ids | Tag in the red channel of BGRA; `ColorConverter.CityScapesPalette` colours it | One class id per pixel (`class_u8`), 0–255; class table from `World.get_semantic_classes()` | **DIFFERENT** |
| Instance ids | Red = semantic tag, green = low byte, blue = high byte of a 16-bit id | 24-bit code in RGB; `id = code × 5029001 mod 2^24` | **DIFFERENT** |
| Tick timestamps | `SensorData.timestamp` float seconds; `WorldSnapshot.timestamp` a `Timestamp` object | `SensorData.timestamp` float seconds; `WorldSnapshot.timestamp` float seconds | **DIFFERENT** (snapshot type) |

A body-relative offset `(x, y, z)` in CARLA becomes `(x, −y, z)` and a body-relative rotation
`(pitch, yaw, roll)` becomes `(pitch, −yaw, −roll)`: `Rotation.matrix()` in `PythonAPI/spatialtwin/geometry.py` builds
the body-to-world matrix as `Rz(yaw) · Ry(−pitch) · Rx(roll)`, and `util.project_point` projects with image right = −y.
World poses are not a fixed rotation apart, because the maps and origins differ: a port spawns from the Valdrada map
instead of transforming CARLA coordinates.

## `carla.Client`

CARLA: [`carla.Client`](https://carla.readthedocs.io/en/latest/python_api/#carlaclient).

| CARLA item | Kind | Valdrada status | Valdrada counterpart and difference |
|---|---|---|---|
| `__init__(host="127.0.0.1", port=2000, worker_threads=0)` | constructor | **DIFFERENT** | `Client(host="127.0.0.1", port=2000, timeout=120.0, worker_threads=0)`. `timeout` also bounds the initial TCP retry loop; `worker_threads` is accepted and ignored. CARLA has no `timeout` keyword and no connection retry loop. |
| `host`, `port` | attributes | **SAME** | Stored on the instance. |
| `set_timeout(seconds)` | method | **SAME** | Sets the per-call answer timeout. Default differs: CARLA documents 5 s; Valdrada is 120 s. |
| `get_client_version()` | getter | **SAME** | Returns the package version, `"0.3.0"`. |
| `get_server_version()` | getter | **DIFFERENT** | Returns the host's own version string, not the API version. Compare `get_server_info()["api_version"]`. |
| `get_world()` | getter | **DIFFERENT** | Waits up to `max(client timeout, 300)` s until the world is ready, then caches one `World`; CARLA returns the current world immediately. |
| `get_server_info()` | getter | **ADDED** | Valdrada-only metadata call (CARLA has no equivalent): `api_version`, `engine`, `map`, `resolution`, `gpu`, `fps`, `frame`, `timestamp`, `synchronous_mode`, `fixed_delta_seconds`, `geo_origin`, `vehicles`, `walker_variants`, and on the headless core `renderer`, `sensors`. |
| `get_renderer_info(name=None, timeout=None)` | getter | **ADDED** | Valdrada-only: the attached renderer as a `RendererInfo` (`name`, `attached`, `version`, `gpu`, `outputs`, `max_size`, `tier`, `pending`, `address`). Never waits. |
| `wait_for_renderer(timeout=900.0, name=None, progress=None)` | getter | **ADDED** | Valdrada-only: polls `server.info` every 0.5 s until a renderer (of that name, if given) is attached; raises `needs_renderer` on timeout. |
| `wait_until_ready(timeout=300.0)` | getter | **ADDED** | Valdrada-only readiness poll; `get_world()` performs it implicitly. |
| `apply_batch(commands, do_tick=False)` | method | **ABSENT** | No command queue. Each `spawn_actor`, `apply_control`, `set_transform`, `destroy` is a synchronous call. |
| `apply_batch_sync(commands, do_tick=False)` | method | **ABSENT** | No command queue, so no `command.Response` either; see `apply_batch`. |
| `load_world(map_name, reset_settings=True, map_layers=MapLayer.All)` | method | **ABSENT** | One city (NYC); no map switch. |
| `load_world_if_different(...)` | method | **ABSENT** | One city and no map switch, so there is no map name to compare. |
| `reload_world(reset_settings=True)` | method | **ABSENT** | No episode reload; reconnect to the server. |
| `generate_opendrive_world(...)` | method | **ABSENT** | No OpenDRIVE import. |
| `replay_file(...)` | method | **ABSENT** | No CARLA recorder replay. `World.start_take`/`stop_take` record a run but cannot replay it through the Python API. |
| `start_recorder(filename, additional_data=False, stop_replayer=True)` | method | **RENAMED** | `World.start_take(actor, name)` records one vehicle or walker and the view as a take, not a whole-world log. |
| `stop_recorder()` | method | **RENAMED** | `World.stop_take(path=None)` returns the take and optionally writes JSON. |
| `stop_replayer(keep_actors)` | method | **ABSENT** | No replayer. |
| `request_file(name)` | method | **ABSENT** | No server file transfer. |
| `get_required_files(folder, download=True)` | getter | **ABSENT** | No map file cache. |
| `set_files_base_folder(path)` | setter | **ABSENT** | No server file transfer (`request_file`, `get_required_files`), so there is no download folder. |
| `get_available_maps()` | getter | **ABSENT** | One map. `Map.name` is `"NYC"`. |
| `get_trafficmanager(client_connection=8000)` | getter | **ABSENT** | No Traffic Manager object; see [Traffic control](#traffic-control-and-command-batches). |
| `show_recorder_actors_blocked(...)` | method | **ABSENT** | No recorder analysis. |
| `show_recorder_collisions(...)` | method | **ABSENT** | No recorder log to analyse (see `show_recorder_actors_blocked`). |
| `show_recorder_file_info(...)` | method | **ABSENT** | No recorder log to read; a take is JSON from `World.stop_take`. |
| `set_replayer_ignore_hero(bool)` | setter | **ABSENT** | No replayer (see `stop_replayer`). |
| `set_replayer_ignore_spectator(bool)` | setter | **ABSENT** | No replayer. |
| `set_replayer_time_factor(float)` | setter | **ABSENT** | No replayer. |
| `close()` | method | **ADDED** | Valdrada-only; also a context manager (`with spatialtwin.Client(...) as client:`). CARLA has no documented `close` or context-manager protocol. |

## `carla.World`

CARLA: [`carla.World`](https://carla.readthedocs.io/en/latest/python_api/#carlaworld).

| CARLA item | Kind | Status | Note |
|---|---|---|---|
| `id` | attribute | **ABSENT** | No episode id. |
| `debug` (`DebugHelper`) | attribute | **ABSENT** | No debug-shape API. |
| `tick(seconds=10.0)` | method | **DIFFERENT** | `tick(seconds=None, raise_on_sensor_error=False)`: one fixed step, returns the frame; `seconds` is the answer timeout (default client timeout, not 10 s). Raises `not_synchronous` in asynchronous mode and, by default, `needs_renderer` for this client's sensors whose outputs the chosen renderer does not serve. |
| `apply_settings(world_settings)` | method | **SAME** | Applies and returns the frame. Valdrada sends only `synchronous_mode` and `fixed_delta_seconds` and clamps the step to 0.001–0.5 s. |
| `get_settings()` | getter | **DIFFERENT** | Returns a `WorldSettings` carrying only `synchronous_mode` and `fixed_delta_seconds`; the other CARLA settings fields do not exist. |
| `spawn_actor(blueprint, transform, attach_to=None, attachment_type=AttachmentType.Rigid)` | method | **DIFFERENT** | `spawn_actor(blueprint, transform=None, attach_to=None)`. Rigid attachment only; no `attachment_type`/SpringArm. Vehicles and walkers are snapped to the ground under `transform.location`. |
| `try_spawn_actor(...)` | method | **DIFFERENT** | Same signature reduction; returns `None` on every `SpatialTwinError`. |
| `get_actor(actor_id)` | getter | **SAME** | Returns `None` when absent. |
| `get_actors(actor_ids=None)` | getter | **DIFFERENT** | `get_actors(filter=None)`: a glob on `type_id` (`"vehicle.*"`), not a list of ids; returns an `ActorList`. |
| `get_blueprint_library()` | getter | **SAME** | Cached and copied per call; see the blueprint notes. |
| `get_map()` | getter | **DIFFERENT** | Returns a `Map` over the city streamed around the spectator; there is no OpenDRIVE map and queries miss unloaded tiles. |
| `get_spectator()` | getter | **DIFFERENT** | Returns `Spectator` id **1** (CARLA documents id 0) with `follow`/`unfollow`; see [Spectator](#spectator). |
| `get_snapshot()` | getter | **DIFFERENT** | `WorldSnapshot` holds only non-controller API actors (`{id, type_id, transform, velocity}`), not every actor or acceleration. |
| `get_weather()` / `set_weather(weather)` | getters/setter | **DIFFERENT** | Two fields (`time_of_day`, `rain`), not CARLA's full `WeatherParameters`; bad `time_of_day` raises `bad_weather`. |
| `wait_for_tick(seconds=10.0)` | method | **ABSENT** | No asynchronous snapshot wait. |
| `on_tick(callback)` / `remove_on_tick(callback_id)` | method | **ABSENT** | No client tick callbacks. |
| `wait_until_loaded(timeout=180.0)` | method | **ADDED** | Valdrada-only: renders with time frozen until streaming and dressing are quiet; returns `{loaded, seconds, tiles, macro}`. |
| `get_traffic_light_state(heading)` | getter | **ADDED** | Valdrada-only query that replaces the per-actor traffic-light API; one global 40 s cycle. |
| `get_semantic_classes()` | getter | **ADDED** | Valdrada-only: the 37-row class table as `{id, name, rgb, isthing}`. |
| `get_ambient_traffic()` / `set_ambient_traffic(vehicles=None, walkers=None)` | getters/setter | **ADDED** | Valdrada-only background population control; API-spawned actors are not counted or removed. |
| `start_take(actor, name="api_take")` / `stop_take(path=None)` | method | **ADDED** | Valdrada-only take recording (30 fps, camera and body rows); replaces the CARLA recorder for one actor. |
| `get_random_location_from_navigation()` | getter | **ABSENT** | No random sidewalk destination. Construct one from `Map.get_junctions` corners plus `Map.plan_walk_route`, as `generate_traffic.py` does. |
| `cast_ray(initial_location, final_location)` | method | **ABSENT** | No ray cast or `LabelledPoint`; `Map.get_surface(location)` gives ground height and surface kind at one point. |
| `project_point(location, direction, search_distance)` | method | **ABSENT** | No ray cast against the scene (see `cast_ray`). |
| `ground_projection(location, search_distance)` | method | **ABSENT** | `Map.get_surface(location)["height"]` is the ground-height query. |
| `get_level_bbs(actor_type=CityObjectLabel.Any)` | getter | **ABSENT** | No level bounding boxes; labels carry per-object 3D poses instead. |
| `get_environment_objects(object_type=CityObjectLabel.Any)` | getter | **ABSENT** | No environment-object inventory. |
| `enable_environment_objects(env_objects_ids, enable)` | method | **ABSENT** | No environment-object inventory to switch (see `get_environment_objects`). |
| `freeze_all_traffic_lights(frozen)` | method | **ABSENT** | The cycle is fixed and global. |
| `reset_all_traffic_lights()` | method | **ABSENT** | The cycle is fixed and global, so there is nothing to reset (see `freeze_all_traffic_lights`). |
| `get_traffic_light(landmark)` | getter | **ABSENT** | No landmarks or traffic-light actors. |
| `get_traffic_light_from_opendrive_id(traffic_light_id)` | getter | **ABSENT** | No traffic-light actors and no OpenDRIVE ids; `World.get_traffic_light_state(heading)` is the only query. |
| `get_traffic_lights_from_waypoint(waypoint, distance)` | getter | **ABSENT** | No traffic-light actors to look up from a waypoint; use `World.get_traffic_light_state(heading)`. |
| `get_traffic_lights_in_junction(junction_id)` | getter | **ABSENT** | No traffic-light actors to list per junction; one global cycle serves every junction. |
| `get_traffic_sign(landmark)` | getter | **ABSENT** | No traffic-sign actors. |
| `get_vehicles_light_states()` | getter | **ABSENT** | No vehicle light state. |
| `get_lightmanager()` | getter | **ABSENT** | No scene light manager. |
| `load_map_layer(map_layers)` / `unload_map_layer(map_layers)` | method | **ABSENT** | No map layers. |
| `apply_color_texture_to_object`, `apply_color_texture_to_objects`, `apply_float_color_texture_to_object`, `apply_float_color_texture_to_objects`, `apply_textures_to_object`, `apply_textures_to_objects` | method | **ABSENT** | No scene texture authoring. |
| `get_names_of_all_objects()` | getter | **ABSENT** | No scene-object inventory, so no object names (see `get_environment_objects`). |
| `set_annotations_traverse_translucency(enable)` | setter | **ABSENT** | No annotation traversal switch. |
| `set_pedestrians_cross_factor(percentage)` | setter | **ABSENT** | Pedestrian crossing is simulation behaviour, not a knob. |
| `set_pedestrians_seed(seed)` | setter | **ABSENT** | The API exposes no pedestrian seed (see `set_pedestrians_cross_factor`). |

### `carla.WorldSettings`

`WorldSettings(synchronous_mode=False, no_rendering_mode=False, fixed_delta_seconds=0.0, max_culling_distance=0.0,
deterministic_ragdolls=False, tile_stream_distance=3000, actor_active_distance=2000, spectator_as_ego=True)`.

| CARLA item | Valdrada status | Note |
|---|---|---|
| `synchronous_mode` | **SAME** | Valdrada default is `True`, CARLA's is `False`. |
| `fixed_delta_seconds` | **SAME** | Valdrada default is `0.05`; CARLA's is `0.0` (variable). |
| `no_rendering_mode` | **ABSENT** | Not exposed; the headless core is a server choice. |
| `substepping`, `max_substep_delta_time`, `max_substeps` | **ABSENT** | Kinematic simulation. |
| `max_culling_distance` | **ABSENT** | Streaming is tile-based and not configurable through the API. |
| `deterministic_ragdolls` | **ABSENT** | No ragdolls. |
| `tile_stream_distance`, `actor_active_distance`, `spectator_as_ego` | **ABSENT** | The core streams around the spectator; not configurable through the API. |

Valdrada constructor: `WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)`.

### `carla.WorldSnapshot`, `carla.ActorSnapshot`, `carla.Timestamp`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `WorldSnapshot.id` | **ABSENT** | No snapshot id. |
| `WorldSnapshot.frame` | **SAME** | `WorldSnapshot.frame`. |
| `WorldSnapshot.elapsed_seconds` | **ABSENT** | `timestamp` is the simulated seconds value. |
| `WorldSnapshot.timestamp` (`Timestamp`) | **DIFFERENT** | A `float` of simulated seconds. |
| `WorldSnapshot.find(actor_id)` | **DIFFERENT** | Returns `{id, type_id, transform, velocity}` or `None`, not an `ActorSnapshot`. |
| `WorldSnapshot.has_actor(actor_id)` | **ABSENT** | `find(id) is not None`. |
| `WorldSnapshot.__iter__`, `__len__`, `__eq__` | **DIFFERENT** | Iterates the dicts and has a length; equality is not defined. |
| `ActorSnapshot.id` | **ABSENT** | The dict carries `id`. |
| `ActorSnapshot.get_transform()` | **DIFFERENT** | The dict's `transform` is a plain `dict` (`{'location': {x,y,z}, 'rotation': {pitch,yaw,roll}}`), not a `Transform`; wrap it with `Transform.from_dict()` if you need the object. |
| `ActorSnapshot.get_velocity()` | **DIFFERENT** | The dict's `velocity` is a plain `dict` (`{x,y,z}`), not a `Vector3D`; wrap it with `Vector3D.from_dict()` if you need the object. |
| `ActorSnapshot.get_acceleration()` | **ABSENT** | Not in the snapshot. |
| `ActorSnapshot.get_angular_velocity()` | **ABSENT** | Not in the snapshot. |
| `Timestamp.frame`, `elapsed_seconds`, `delta_seconds`, `platform_timestamp` | **ABSENT** | No `Timestamp` class; `SensorData.timestamp` and `WorldSnapshot.timestamp` are floats. |

## Blueprints

CARLA: [`carla.BlueprintLibrary`](https://carla.readthedocs.io/en/latest/python_api/#carlablueprintlibrary),
[`carla.ActorBlueprint`](https://carla.readthedocs.io/en/latest/python_api/#carlaactorblueprint),
[`carla.ActorAttribute`](https://carla.readthedocs.io/en/latest/python_api/#carlaactorattribute).

### `carla.BlueprintLibrary`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `find(id)` | **DIFFERENT** | Returns the library's own object, so `set_attribute` on it persists for later `find` of the same id on that library (call `world.get_blueprint_library()` again for a clean one). Exact id; Valdrada raises a local `KeyError`, not a server error. |
| `filter(wildcard_pattern)` | **SAME** | `fnmatch` on the id, or a tag equal to the pattern. |
| `filter_by_attribute(name, value)` | **ABSENT** | The library can be filtered in Python. |
| `__getitem__`, `__iter__`, `__len__`, `__str__` | **DIFFERENT** | Indexing, iteration and length exist; no `__str__`. |

### `carla.ActorBlueprint`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `id` | **SAME** | e.g. `vehicle.taxi2`. |
| `tags` | **SAME** | List of server tags. |
| `has_tag(tag)` | **SAME** | Exact membership. |
| `has_attribute(id)` | **SAME** | Checks the default table. |
| `get_attribute(id)` | **DIFFERENT** | Returns the raw value (usually a string), not an `ActorAttribute`; `None` when absent. |
| `set_attribute(id, value)` | **DIFFERENT** | Stores any key and sends only overrides; no modifiability check and no type conversion. |
| `match_tags(wildcard_pattern)` | **ABSENT** | The equivalent is `any(fnmatch.fnmatch(t, pattern) for t in bp.tags)`. |
| `__iter__`, `__len__` | **ABSENT** | `bp.attributes.items()` is the iteration source. |
| `attributes` | **ADDED** | Valdrada property merging defaults and overrides. |

### `carla.ActorAttribute` and `carla.ActorAttributeType`

The class does not exist in Valdrada. Blueprint attributes are plain `str`/number values in a dict.

| CARLA item | Valdrada status | Note |
|---|---|---|
| `id`, `is_modifiable`, `recommended_values`, `type` | **ABSENT** | No metadata; only the default value is available. |
| `as_bool()`, `as_int()`, `as_float()`, `as_str()`, `as_color()` | **ABSENT** | Values are raw; `float(bp.get_attribute("fov"))` casts. |
| `__bool__`, `__float__`, `__int__`, `__nonzero__` | **ABSENT** | The raw value is cast directly. |
| `ActorAttributeType.Bool/Int/Float/String/RGBColor` | **ABSENT** | No enum. |

### `carla.ActorList`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `filter(wildcard_pattern)` | **SAME** | `fnmatch` on `type_id`. |
| `find(actor_id)` | **SAME** | Returns `None` when absent. |
| `__getitem__`, `__iter__`, `__len__` | **SAME** | A `list` subclass. |
| `__str__` | **ABSENT** | Standard list representation. |

## Actors

CARLA: [`carla.Actor`](https://carla.readthedocs.io/en/latest/python_api/#carlaactor).

### `carla.Actor`

| CARLA item | Kind | Valdrada status | Note |
|---|---|---|---|
| `id` | attribute | **SAME** | Spectator is id 1, not 0. |
| `type_id` | attribute | **SAME** | Blueprint id. |
| `attributes` | attribute | **SAME** | Dict as reported by the server. |
| `parent` | attribute | **DIFFERENT** | An `int` actor id (0 for none), not an `Actor` handle. |
| `is_alive` | attribute | **SAME** | Property; cleared by `destroy()`. |
| `bounding_box` | attribute | **DIFFERENT** | Present for vehicles and walkers only; `None` otherwise. |
| `is_active`, `is_dormant` | attributes | **ABSENT** | No dormant-actor model. |
| `semantic_tags` | attribute | **ABSENT** | Blueprint tags exist; no per-actor semantic-tag list. |
| `actor_state` (`ActorState`) | attribute | **ABSENT** | `is_alive` is the only state. |
| `get_transform()` | getter | **SAME** | World pose; for an attached sensor the composed pose. A live server call, not a cached last-tick value. |
| `get_location()` | getter | **SAME** | `get_transform().location`. |
| `get_velocity()` | getter | **SAME** | World-frame m/s. |
| `get_acceleration()` | getter | **ABSENT** | Not exposed. |
| `get_angular_velocity()` | getter | **ABSENT** | Not exposed. |
| `get_world()` | getter | **ABSENT** | No public accessor; the world is held privately. |
| `get_speed()` | getter | **ADDED** | Valdrada-only: `get_velocity().length()`, m/s. |
| `set_transform(transform)` | setter | **DIFFERENT** | Returns the server's new pose in Valdrada (CARLA returns nothing); on an attached sensor it sets the relative offset. |
| `set_location(location)` | setter | **DIFFERENT** | Teleports, keeps the current rotation; returns the new `Transform` in Valdrada, nothing in CARLA. |
| `set_target_velocity(velocity)` | setter | **DIFFERENT** | World frame in both. On a Valdrada vehicle with autopilot on it raises `autopilot`; CARLA warns about TM conflicts. |
| `set_target_angular_velocity(angular_velocity)` | setter | **ABSENT** | No angular target. |
| `add_force(force)`, `add_force_at_location(force, location)` | method | **ABSENT** | Kinematic actors; no physics forces. |
| `add_impulse(impulse)`, `add_impulse_at_location(impulse, location)` | method | **ABSENT** | Kinematic actors: no impulses (see `add_force`). |
| `add_torque(torque)`, `add_angular_impulse(angular_impulse)` | method | **ABSENT** | Kinematic actors: no torque or angular impulse (see `add_force`). |
| `enable_constant_velocity(velocity)`, `disable_constant_velocity()` | method | **ABSENT** | `set_target_velocity` or autopilot is the alternative. |
| `set_simulate_physics(enabled=True)` | setter | **ABSENT** | No per-actor physics toggle; `role_name="hero"`/`physics="arcade"` selects the play-mode body at spawn. |
| `set_enable_gravity(enabled)` | setter | **ABSENT** | Kinematic actors have no gravity switch (see `set_simulate_physics`). |
| `destroy()` | method | **SAME** | Destroys attached sensors and controllers first; in Valdrada a second call returns `False`. |
| `enable_for_ros()`, `disable_for_ros()`, `is_enabled_for_ros()` | method | **ABSENT** | No ROS 2 publishing. |

### `carla.Vehicle`

CARLA: [`carla.Vehicle`](https://carla.readthedocs.io/en/latest/python_api/#carlavehicle).

| CARLA item | Valdrada status | Note |
|---|---|---|
| `bounding_box` | **SAME** | Oriented box in the body frame. |
| `apply_control(control)` | **DIFFERENT** | `VehicleControl` in both; positive `steer` turns right in both. Raises `autopilot` if the vehicle is on autopilot; CARLA lets the Traffic Manager conflict. |
| `get_control()` | **DIFFERENT** | Returns a `VehicleControl` with the five basic fields only; no gear, manual-shift or timestamp. |
| `set_autopilot(enabled=True, port=8000)` | **DIFFERENT** | `set_autopilot(enabled=True, route=None)`. No TM port; `route` lists `"left"`, `"straight"`, `"right"` turns at upcoming junctions. Raises `off_road` when the vehicle is more than 12 m from a lane it may drive. |
| `get_obstacle_ahead(max_distance=30.0, width=2.2)` | **ADDED** | Valdrada-only query replacing `sensor.other.obstacle`: nearest vehicle or walker in a corridor ahead of the bumper, or `None`. |
| `get_speed_limit()` | **ABSENT** | Lane speed limits are on `Waypoint.speed_limit` (km/h), not vehicle state. |
| `get_traffic_light()` | **ABSENT** | No traffic-light actors. `World.get_traffic_light_state(vehicle_yaw)` gives the approach phase, not the trigger-box occupancy. |
| `get_traffic_light_state()` | **ABSENT** | No traffic-light actors, so no per-vehicle light state; see `get_traffic_light`. |
| `is_at_traffic_light()` | **ABSENT** | No per-vehicle trigger test. |
| `get_light_state()` / `set_light_state(light_state)` | **ABSENT** | No vehicle light state; the renderer draws lamps from its own state. |
| `get_failure_state()` | **ABSENT** | No failure states. |
| `get_wheel_steer_angle(wheel_location)` | **ABSENT** | No wheel telemetry. |
| `set_wheel_steer_direction(wheel_location, angle_in_deg)` | **ABSENT** | No visual wheel override. |
| `apply_ackermann_control(control)` | **ABSENT** | No Ackermann control. |
| `apply_ackermann_controller_settings(settings)` / `get_ackermann_controller_settings()` | **ABSENT** | No Ackermann control, so no controller settings (see `apply_ackermann_control`). |
| `apply_physics_control(physics_control)` / `get_physics_control()` | **ABSENT** | No `VehiclePhysicsControl`, wheels or gears. |
| `open_door(door_idx)` / `close_door(door_idx)` | **ABSENT** | Doors are not simulated. |
| `enable_carsim(simfile_path)`, `use_carsim_road(enabled)`, `enable_chrono_physics(...)` | **ABSENT** | No external physics solvers. |
| `show_debug_telemetry(enabled=True)` | **ABSENT** | No debug overlay. |

### `carla.VehicleControl`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `throttle` | **SAME** | 0–1, default 0. |
| `steer` | **SAME** | −1 left … 1 right, default 0. Valdrada caps the wheel angle at 35°; CARLA takes the limit from the vehicle physics. |
| `brake` | **SAME** | 0–1, default 0. |
| `hand_brake` | **SAME** | Default `False`. |
| `reverse` | **SAME** | Default `False`. |
| `manual_gear_shift`, `gear` | **ABSENT** | No gearbox. |
| `timestamp` | **ABSENT** | No control timestamp. |
| `__init__(...)` | **DIFFERENT** | Valdrada takes the five fields only. `to_dict()` is the Valdrada wire form. |

### `carla.Walker`

CARLA: [`carla.Walker`](https://carla.readthedocs.io/en/latest/python_api/#carlawalker).

| CARLA item | Valdrada status | Note |
|---|---|---|
| `apply_control(control)` | **SAME** | Direction is world-frame; speed m/s; cancels an AI route. |
| `get_control()` | **ABSENT** | No walker control read-back. |
| `blend_pose(blend_value)`, `show_pose()`, `hide_pose()` | **ABSENT** | No custom pose blending. |
| `get_bones()` / `set_bones(bones)` | **ABSENT** | No `WalkerBoneControlIn`/`Out`. |
| `get_pose_from_animation()` | **ABSENT** | No pose or bone API (see `get_bones`). |

### `carla.WalkerControl`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `direction` | **SAME** | World-frame vector; only x and y are used. |
| `speed` | **DIFFERENT** | m/s in both, but Valdrada defaults to `1.3`; CARLA's constructor default is `0.0`. |
| `jump` | **SAME** | Requested jump flag. |
| `timestamp` | **ABSENT** | No control timestamp. |

### `carla.WalkerAIController`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `go_to_location(destination)` | **DIFFERENT** | `go_to_location(location, direct=False)` returns the planned `List[Location]`; `direct=True` walks a straight line. Raises `no_route` when the loaded sidewalk graph has no path. |
| `start()` | **SAME** | Puts the controller in `idle`. |
| `stop()` | **SAME** | Clears the walker's route and sets `stopped`. |
| `set_max_speed(speed=1.4)` | **SAME** | m/s, clamped to 0.1–6 in Valdrada; updates an active route. |
| `get_state()` | **ADDED** | Valdrada-only: `"stopped"`, `"idle"`, `"walking"` or `"arrived"`. |

### `carla.Sensor`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `listen(callback)` | **SAME** | One `SensorData` subclass per delivery; the callback runs on the client network thread before `tick()` returns in synchronous mode. With no renderer attached `listen()` itself raises `needs_renderer` (`core/api/session.mjs`). With a renderer attached that lacks the sensor's output, `listen()` succeeds and the next `world.tick()` raises `needs_renderer`, keeping the failure in `World.last_tick["timing"]["sensors"]`. |
| `stop()` | **SAME** | Stops delivery. |
| `is_listening()` | **DIFFERENT** | A **property** `is_listening`, not a method. |
| `listen_to_gbuffer(gbuffer_id, callback)`, `is_listening_gbuffer(gbuffer_id)`, `stop_gbuffer(gbuffer_id)` | **ABSENT** | No GBuffer textures. |
| `send(message)` | **ABSENT** | No V2X. |

### `Spectator`

CARLA has no `Spectator` class: `World.get_spectator()` returns an `Actor` (documented id 0), and following is scripted.

| Valdrada item | Status | Note |
|---|---|---|
| `Spectator` class | **RENAMED** | An `Actor` subclass; `World.get_spectator()` returns id 1. |
| `follow(actor, mode=None)` | **ADDED** | Rides the play camera: vehicle `"chase"`/`"bonnet"`, walker `"third"`/`"first"`. An unknown mode falls back per kind; following anything else raises `wrong_actor_type`. |
| `unfollow()` | **ADDED** | Leaves the spectator where the camera was. |
| `set_transform`, `set_location` | **SAME** | Moves the spectator and therefore the streaming centre. |

## Sensors

CARLA: [sensors reference](https://carla.readthedocs.io/en/latest/ref_sensors/) and
[blueprint library](https://carla.readthedocs.io/en/latest/bp_library/).

A listening sensor is a group in the core, one capture in the renderer, and one `SensorData` subclass in your script:

```mermaid
flowchart LR
  B["blueprint attributes<br/>fov, sensor_tick, amodal, render_mode"]
  L["Sensor.listen<br/>PythonAPI/spatialtwin/actors.py"]
  G["group by parent, pose and attributes<br/>sim/api/bridge.js runSensors"]
  C["render.capture<br/>mode, spp, exposure, outputs"]
  R["valdrada_omni/capture.py<br/>Replicator step + annotators"]
  P["planes<br/>rgba8, class_u8, instance_rgba8, depth_f32, labels"]
  D["sensor_data.from_event"]
  B --> L --> G
  G -- "core/api/render.mjs capture()" --> C --> R --> P --> D
```

### Sensor blueprints

| CARLA blueprint | Output | Valdrada status | Note |
|---|---|---|---|
| `sensor.camera.rgb` | `Image` | **SAME** | Output is RGBA 8-bit, not BGRA; rendered at the server resolution. |
| `sensor.camera.depth` | `Image` | **DIFFERENT** | `DepthImage`: `float32` metres along the view axis, no `ColorConverter`. Sky and every no-hit pixel read `depth_max` = `min(far, 1000)` m, which is 1000 m with the core's 20 km far plane. |
| `sensor.camera.semantic_segmentation` | `Image` | **DIFFERENT** | `SemanticSegmentationImage`: one class id 0–255 per pixel from the 37-class table, not CARLA's red-channel tags. `colorize()` uses Valdrada's palette. |
| `sensor.camera.instance_segmentation` | `Image` | **DIFFERENT** | `InstanceSegmentationImage`: 24-bit instance code in RGB plus `labels`/`camera`/`classes`; not CARLA's 16-bit id in G/B. |
| `sensor.camera.normals` | `Image` | **ABSENT** | No GBuffer normals camera. |
| `sensor.camera.dvs` | `DVSEventArray` | **ABSENT** | No event camera. |
| `sensor.camera.optical_flow` | `OpticalFlowImage` | **ABSENT** | No optical-flow camera. |
| `sensor.camera.rgb.wide_angle_lens` and the other `.wide_angle_lens` variants | `Image` | **ABSENT** | No fisheye/lens-distortion model. |
| `sensor.camera.bounding_boxes` | `BoundingBoxes` | **ADDED** | Valdrada-only camera: labels alone (visible boxes, optional amodal boxes and occlusion, 3D pose, `actor_id`) with no image. CARLA has no such blueprint. |
| `sensor.lidar.ray_cast` | `LidarMeasurement` | **ABSENT** | No lidar. |
| `sensor.lidar.ray_cast_semantic` | `SemanticLidarMeasurement` | **ABSENT** | No semantic lidar. |
| `sensor.other.radar` | `RadarMeasurement` | **ABSENT** | No radar. |
| `sensor.other.gnss` | `GnssMeasurement` | **ABSENT** | `Map.transform_to_geolocation(actor.get_location())` gives the position. |
| `sensor.other.imu` | `IMUMeasurement` | **ABSENT** | No accelerometer/gyroscope/compass; `Actor.get_velocity()` and `get_speed()` are the available motion data. |
| `sensor.other.collision` | `CollisionEvent` | **ABSENT** | No collision events; hero bodies stop on contact but do not report it. |
| `sensor.other.lane_invasion` | `LaneInvasionEvent` | **ABSENT** | No lane-marking query. |
| `sensor.other.obstacle` | `ObstacleDetectionEvent` | **RENAMED** | `Vehicle.get_obstacle_ahead(max_distance=30.0, width=2.2)` returns `{distance, kind, actor_id, speed}` or `None`. |
| `sensor.other.rss` | `RssResponse` | **ABSENT** | No RSS. |
| `sensor.other.v2x`, `sensor.other.v2x_custom` | `CAMEvent`, `CustomV2XEvent` | **ABSENT** | No V2X. |

### Camera attributes

CARLA common camera attributes are `fov` (90), `image_size_x` (800), `image_size_y` (600) and `sensor_tick` (0.0),
plus lens-distortion and post-process attributes on RGB/DVS.

| CARLA attribute | Valdrada status | Note |
|---|---|---|
| `fov` | **SAME** | Horizontal degrees; default 90. |
| `image_size_x`, `image_size_y` | **DIFFERENT** | Label cameras only. RGB always renders at the server's `--res`, so a port that sets 1280×720 on the RGB camera silently gets the server size. |
| `sensor_tick` | **SAME** | Seconds between frames; 0 means every tick. |
| `lens_circle_falloff`, `lens_circle_multiplier`, `lens_k`, `lens_kcube`, `lens_x_size`, `lens_y_size` | **ABSENT** | No lens distortion. |
| `bloom_intensity`, `fstop`, `iso`, `gamma`, `lens_flare_intensity`, `shutter_speed`, `enable_postprocess_effects` and the other RGB post-process attributes | **ABSENT** | Fixed renderer look; `--quality` is a server option. |
| `amodal` | **ADDED** | Valdrada-only: how many of the largest objects also get an amodal box and occlusion value (default 0, about 5 ms each). |
| `min_pixels` | **ADDED** | Valdrada-only: smallest visible area that receives a label (default 30). |
| `exposure_mode`, `exposure_compensation` | **DIFFERENT** | RGB exposure mode (`"auto"`, metered per frame, or `"manual"`, the time of day's fixed exposure) and compensation in EV. `spawnSensor()` stores them and the core sends them in `render.capture` as `exposure`; `valdrada_omni/env.py` applies them per camera. CARLA exposes additional exposure attributes (`exposure_min_bright`, `exposure_speed_up`, …) that Valdrada does not. |
| `render_mode`, `samples_per_pixel` | **ADDED** | Valdrada-only: `"raster"` or `"pathtrace"` and the sample count (1–4096, default 64) of the RGB camera. Stored by `spawnSensor()`, sent as `mode`/`spp` in `render.capture`; `valdrada_omni/capture.py` renders that RGB plane with Kit's RTX path tracer and leaves the capture's other planes rasterised. The capture timeout gains `spp × 1000` ms. |
| `role_name` | **SAME** | Stored; unused by sensors. |

### Sensor data classes

| CARLA class | Valdrada status | Note |
|---|---|---|
| `SensorData` (`frame`, `timestamp`, `transform`) | **SAME** | Valdrada adds `sensor_id`, `type_id`, `width`, `height`, `fov`, `raw_data`. |
| `Image` | **DIFFERENT** | `Image` for RGB: RGBA 8-bit, `to_numpy()` (H×W×4), `save_to_disk(path, alpha=False)`. No `convert()`, indexing or `ColorConverter`; the image is not the carrier for depth/semantic. |
| `ColorConverter` (`Raw`, `Depth`, `LogarithmicDepth`, `CityScapesPalette`) | **ABSENT** | Replaced by typed data classes and save flags: `SemanticSegmentationImage.save_to_disk(path, colorize=True)`, `DepthImage.save_to_disk(path)` by extension, `Image.save_to_disk(path, alpha=...)`. |
| `LidarMeasurement` (`channels`, `horizontal_angle`, `raw_data`, `save_to_disk`, `get_point_count`, iteration) | **ABSENT** | No point-cloud sensor. |
| `LidarDetection` (`point`, `intensity`) | **ABSENT** | No point-cloud sensor, so no detection class (see `LidarMeasurement`). |
| `SemanticLidarMeasurement`, `SemanticLidarDetection` | **ABSENT** | No semantic lidar sensor. |
| `RadarMeasurement` (`raw_data`, `get_detection_count`, iteration), `RadarDetection` (`altitude`, `azimuth`, `depth`, `velocity`) | **ABSENT** | No radar sensor. |
| `GnssMeasurement` (`latitude`, `longitude`, `altitude`) | **RENAMED** | `GeoLocation(latitude, longitude, altitude)` returned by `Map.transform_to_geolocation(location)`. |
| `IMUMeasurement` (`accelerometer`, `gyroscope`, `compass`) | **ABSENT** | No IMU. |
| `CollisionEvent` (`actor`, `other_actor`, `normal_impulse`) | **ABSENT** | No collision events. |
| `LaneInvasionEvent` (`actor`, `crossed_lane_markings`) | **ABSENT** | No lane markings. |
| `ObstacleDetectionEvent` (`actor`, `other_actor`, `distance`) | **RENAMED** | `Vehicle.get_obstacle_ahead()` returns a dict with `distance`, `kind`, `actor_id`, `speed`. |
| `DVSEvent` (`x`, `y`, `t`, `pol`), `DVSEventArray` | **ABSENT** | No event camera. |
| `OpticalFlowImage`, `OpticalFlowPixel` | **ABSENT** | No optical flow. |
| `BoundingBoxes`, `ObjectLabel` | **ADDED** | Valdrada-only. `ObjectLabel`: `id`, `class_id`, `class_name`, `actor_id`, `bbox` `[x,y,w,h]`, `amodal_bbox`, `occlusion`, `truncated`, `area`, `location`, `yaw`, `extent`. |
| `SemanticSegmentationImage` | **RENAMED** | Valdrada class for the semantic camera: `to_numpy()` (H×W class ids), `colorize()`, `save_to_disk(path, colorize=True)`. |
| `DepthImage` | **RENAMED** | Valdrada class for the depth camera: `to_numpy()`, `to_array()`, `save_to_disk()` to `.pfm`/`.npy`/`.png` (16-bit millimetres, saturating at 65.535 m). |
| `InstanceSegmentationImage` | **RENAMED** | Valdrada class for instance segmentation: `instance_ids()`, `mask(label_or_id)`, `save_to_disk(path, labels=True)`; also carries the label rows. |

`Color` (RGBA 0–255) is used by CARLA images and debug drawing; Valdrada has no `Color` class. Blueprint colours are
the string `"r,g,b"`, and image bytes are consumed through numpy or the PNG writer.

## Map and road model

CARLA: [`carla.Map`](https://carla.readthedocs.io/en/latest/python_api/#carlamap),
[`carla.Waypoint`](https://carla.readthedocs.io/en/latest/python_api/#carlawaypoint),
[`carla.Junction`](https://carla.readthedocs.io/en/latest/python_api/#carlajunction),
[`carla.Landmark`](https://carla.readthedocs.io/en/latest/python_api/#carlalandmark).

### `carla.Map`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `name` | **SAME** | `"NYC"`. |
| `geo_origin` | **ADDED** | Valdrada-only `{lat, lon}` of the ENU origin. |
| `get_spawn_points()` | **DIFFERENT** | `get_spawn_points(center=None, radius=150.0, spacing=30.0)` returns lane-centre poses within `radius`, every `spacing` m, 0.3 m above the surface; `center` defaults to the spectator. CARLA returns its whole authored list. |
| `get_waypoint(location, project_to_road=True, lane_type=LaneType.Driving)` | **DIFFERENT** | `get_waypoint(location, heading=None, max_distance=30.0)`. Searches loaded edges within `max_distance`; `heading` selects the direction; returns `None` when nothing is in range. No lane-type or exact-location mode. |
| `get_junctions(center=None, radius=120.0)` | **ADDED** | Valdrada-only: junctions with three or more arms, nearest first, as `Junction` objects. |
| `plan_walk_route(start, end)` | **ADDED** | Valdrada-only: `(length, [Location])` over sidewalks and crosswalks; raises `no_route`. |
| `get_surface(location)` | **ADDED** | Valdrada-only: `{height, kind, road}`. `kind`/`road` are `None` when the tile has no surface answer; it does not raise. |
| `geolocation_to_transform(geo_location)` | **RENAMED** | `geolocation_to_location(latitude, longitude, altitude=0.0)` takes numbers, not a `GeoLocation`, and returns `Location`. |
| `transform_to_geolocation(location)` | **SAME** | Returns `GeoLocation`; rounded server-side to 7 decimals of lat/lon and 3 of altitude. |
| `get_georeference()` | **ABSENT** | `Map.geo_origin` gives the origin only. |
| `get_geoprojection()` | **ABSENT** | No GeoProjection classes. |
| `get_all_landmarks()` | **ABSENT** | No landmarks. |
| `get_all_landmarks_from_id(opendrive_id)` | **ABSENT** | No landmarks and no OpenDRIVE ids (see `get_all_landmarks`). |
| `get_all_landmarks_of_type(type)` | **ABSENT** | No landmarks (see `get_all_landmarks`). |
| `get_landmark_group(landmark)` | **ABSENT** | No landmarks, so no landmark groups. |
| `get_crosswalks()` | **ABSENT** | Crosswalks are inside the walk graph used by `plan_walk_route`; no polygon query. |
| `get_topology()` | **SAME** (new) | Returns `List[Tuple[Waypoint, Waypoint]]` as CARLA's does: (entry, exit) per lane direction of every road segment, built from `get_road_segments()`. Entry and exit are on the right-most lane of that direction, within 1 cm of the segment's ends. Two requests per pair; a few seconds for the whole graph. `Waypoint.lane_id`, `s` and `road_id` follow Valdrada's lane ids, not OpenDRIVE's. |
| `get_road_segments(center=None, radius=None)`, `get_street(name)`, `get_street_names()`, `render_2d(...)` | **ADDED** | Not in CARLA: the road graph as polylines with widths, one-way flags and street names, street lookup by name, and a 2D map render. See [Map](/reference/python-api/map#road-graph). |
| `generate_waypoints(distance)` | **ABSENT** | No full-lane sampling; `Waypoint.next(distance)` steps from one point. |
| `get_waypoint_xodr(road_id, lane_id, s)` | **ABSENT** | No OpenDRIVE s/lane lookup. |
| `cook_in_memory_map(path)` | **ABSENT** | No map cooking. |
| `save_to_disk(path)` / `to_opendrive()` | **ABSENT** | No `.xodr` access. |
| `Map(name, xodr_content)` | **ABSENT** | A `Map` is only obtained from `World.get_map()`. |

### `carla.Waypoint`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `id` | **DIFFERENT** | A string `<edge>:<dir>:<lane>:<s>`, not an int hash. |
| `transform` | **SAME** | Lane pose. |
| `road_id` | **SAME** | Valdrada calls it the edge id. |
| `lane_id` | **SAME** | Positive with the road's direction, negative against it. |
| `s` | **SAME** | Metres along the road. |
| `lane_width` | **SAME** | Metres. |
| `is_junction` | **SAME** | Inside a junction mouth. |
| `lane_change` | **ABSENT** | No `LaneChange` enum. |
| `lane_type` | **ABSENT** | No `LaneType` enum. |
| `right_lane_marking`, `left_lane_marking` | **ABSENT** | No `LaneMarking`. |
| `section_id`, `junction_id` | **ABSENT** | No OpenDRIVE sections or junction ids. |
| `is_rht` | **ABSENT** | No right-hand-traffic flag. |
| `lanes` | **ADDED** | Number of lanes in this direction. |
| `road_class` | **ADDED** | Lane-graph road class. |
| `oneway` | **ADDED** | One-way flag. |
| `speed_limit` | **ADDED** | km/h; default 40. |
| `road_name` | **ADDED** | The street's name (e.g. `AMSTERDAM AVE`), `None` when the road is unnamed. |
| `next(distance)` | **SAME** | One waypoint per onward road; may be empty at the loaded graph edge. |
| `previous(distance)` | **ABSENT** | `next` walks forward only. |
| `next_until_lane_end(distance)`, `previous_until_lane_start(distance)` | **ABSENT** | Step `next` in a loop. |
| `get_junction()` | **ABSENT** | `is_junction` and `World.get_map().get_junctions()` only. |
| `get_landmarks(distance, stop_at_junction=False)` | **ABSENT** | No landmarks. |
| `get_landmarks_of_type(distance, type, stop_at_junction=False)` | **ABSENT** | No landmarks (see `get_landmarks`). |
| `get_left_lane()` / `get_right_lane()` | **ABSENT** | No adjacent-lane query. |

### `carla.Junction`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `id` | **DIFFERENT** | A string id, not the OpenDRIVE int. |
| `bounding_box` | **ABSENT** | No junction box. |
| `get_waypoints(lane_type)` | **ABSENT** | Replaced by `location`, `signalized`, `names` and `arms`. |
| `location` | **ADDED** | Centre on the ground. |
| `signalized` | **ADDED** | Any node in the junction has a signal. |
| `names` | **ADDED** | The streets that meet here, sorted (`'AMSTERDAM AVE'`, `'W 120 ST'`). |
| `arms` | **ADDED** | `JunctionArm(road_id, heading, lanes, oneway, road_class, road_name)`: outgoing arms, not lane pairs. |

### `carla.Landmark`, `carla.LaneMarking`, `carla.LaneType`, `carla.LaneChange`

No counterpart. Valdrada exposes no landmark, lane-marking, lane-type or turn-permission objects. The road model is a
lane graph queried through `Waypoint` and `Junction`; traffic regulation is the single global signal cycle.
`carla.Landmark`'s attributes (`road_id`, `distance`, `s`, `t`, `id`, `name`, `is_dynamic`,
`orientation`, `z_offset`, `country`, `type`, `sub_type`, `value`, `unit`, `height`, `width`, `text`, `h_offset`,
`pitch`, `roll`, `waypoint`, `transform`) and `get_lane_validities()` are all **ABSENT**, as are
`TrafficSign.trigger_volume`, `LaneMarking` (`color`, `type`, `width`, `lane_change`), the `LaneMarkingColor` values
(`Standard`, `Blue`, `Green`, `Red`, `White`, `Yellow`, `Other`), the `LaneMarkingType` values (`NONE`, `Other`,
`Broken`, `Solid`, `SolidSolid`, `SolidBroken`, `BrokenSolid`, `BrokenBroken`, `BottsDots`, `Grass`, `Curb`), the
`LaneType` values (`Driving`, `Stop`, `Shoulder`, `Biking`, `Sidewalk`, `Border`, `Restricted`, `Parking`,
`Bidirectional`, `Median`, `Special1`–`Special3`, `RoadWorks`, `Tram`, `Rail`, `Entry`, `Exit`, `OffRamp`, `OnRamp`,
`Any`) and the `LaneChange` values (`NONE`, `Right`, `Left`, `Both`).

### Traffic lights and signs

| CARLA item | Valdrada status | Note |
|---|---|---|
| `TrafficSign` actor (`trigger_volume`) | **ABSENT** | Signs are renderer geometry, not API actors. |
| `TrafficLight` actor (`state`) | **ABSENT** | No traffic-light actors. |
| `TrafficLight.get_state()` / `set_state(state)` | **ABSENT** | The cycle cannot be changed. |
| `TrafficLight.freeze(freeze)` / `is_frozen()` | **ABSENT** | The cycle is fixed and global, so there is nothing to freeze. |
| `TrafficLight.reset_group()` | **ABSENT** | No light groups: one cycle serves every junction. |
| `TrafficLight.get_affected_lane_waypoints()` / `get_stop_waypoints()` | **ABSENT** | No traffic-light actors, so no stop or affected-lane waypoints. |
| `TrafficLight.get_elapsed_time()`, `get_green_time()`, `get_yellow_time()`, `get_red_time()`, `set_green_time()`, `set_yellow_time()`, `set_red_time()` | **ABSENT** | One fixed 40 s cycle: north–south green 0–15 s, yellow to 18, all red to 20; east–west green 20–35, yellow to 38. |
| `TrafficLight.get_group_traffic_lights()`, `get_pole_index()` | **ABSENT** | No groups or poles. |
| `TrafficLight.get_light_boxes()` | **ABSENT** | No light boxes. |
| `TrafficLight.get_opendrive_id()` | **ABSENT** | No OpenDRIVE. |
| `TrafficLightState` enum (`Red`, `Yellow`, `Green`, `Off`, `Unknown`) | **DIFFERENT** | Valdrada has a **class with the same name** returned by `World.get_traffic_light_state(heading)`: `state` is the string `"green"`, `"yellow"` or `"red"`, plus `time_left`, `cycle` and `axis` (`"north_south"`/`"east_west"`). There is no `Off` or `Unknown`. |

## Geometry and weather

CARLA: [`carla.Location`](https://carla.readthedocs.io/en/latest/python_api/#carlalocation),
[`carla.Rotation`](https://carla.readthedocs.io/en/latest/python_api/#carlarotation),
[`carla.Transform`](https://carla.readthedocs.io/en/latest/python_api/#carlatransform),
[`carla.Vector3D`](https://carla.readthedocs.io/en/latest/python_api/#carlavector3d).

### `carla.Vector3D` / `carla.Location`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `x`, `y`, `z` | **SAME** | Metres; the meaning of x/y differs by frame. |
| `length()`, `squared_length()`, `distance()`, `distance_2d()`, `dot()`, `cross()`, `make_unit_vector()` | **SAME** | Same names. |
| `distance_squared()`, `distance_squared_2d()`, `dot_2d()`, `get_vector_angle()` | **ABSENT** | No helper; the components are available. |
| `__add__`, `__sub__`, `__eq__`, `__ne__` | **SAME** | Component-wise addition/subtraction and comparison. |
| `__mul__`, `__truediv__`, unary `__neg__` | **DIFFERENT** | Valdrada multiplies and divides by a scalar and negates; there is no component-wise operator. |
| `__abs__` | **ABSENT** | No absolute-value operator. |
| `Location.distance(location)` | **SAME** | Inherited from `Vector3D`. |
| `to_dict()`, `from_dict()` | **ADDED** | Valdrada-only serialization helpers. |

### `carla.Rotation`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `pitch`, `yaw`, `roll` | **SAME** | Degrees; constructor order is `(pitch, yaw, roll)` in both. Signs and zero direction differ (see frames). |
| `get_forward_vector()` | **SAME** | Unit forward in the respective world frame. |
| `get_right_vector()` | **SAME** | Unit right. |
| `get_up_vector()` | **SAME** | Unit up. |
| `get_left_vector()` | **ADDED** | Valdrada-only. |
| `matrix()` | **ADDED** | 3×3 body-to-world matrix; not a CARLA method. |
| `to_dict()`, `from_dict()` | **ADDED** | Valdrada-only. |

### `carla.Transform`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `location`, `rotation` | **SAME** | Attributes. |
| `__init__(location, rotation)` | **DIFFERENT** | Valdrada defaults both to identity values, so `Transform()` is valid; CARLA documents both arguments as required. |
| `transform(in_point)` | **RENAMED** | `transform_point(p)`: body → world. |
| `inverse_transform(in_point)` | **RENAMED** | `inverse_transform_point(p)`: world → body. |
| `transform_vector(in_point)` | **ABSENT** | Rotate a direction yourself with `rotation.matrix()`. |
| `get_matrix()` / `get_inverse_matrix()` | **SAME** | 4×4 homogeneous matrices. |
| `get_forward_vector()`, `get_right_vector()`, `get_up_vector()` | **SAME** | Delegated to the rotation. |
| `__eq__`, `__ne__` | **DIFFERENT** | Valdrada has no `Transform.__eq__`; compare `location` and `rotation`. |
| `to_dict()`, `from_dict()` | **ADDED** | Valdrada-only. |

### `carla.BoundingBox`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `location`, `extent`, `rotation` | **SAME** | Centre in the parent body frame, half sizes, orientation. |
| `__init__(location, extent)` | **DIFFERENT** | Valdrada also accepts `rotation`; CARLA documents only the first two. |
| `get_local_vertices()` | **DIFFERENT** | Eight axis-aligned local corners; the box's own `rotation` is not applied. |
| `get_world_vertices(transform)` | **SAME** | Applies the actor transform. |
| `contains(world_point, transform)` | **ABSENT** | No containment predicate; the local box is compared directly. |
| `__eq__`, `__ne__` | **ABSENT** | Field comparison. |

### `carla.GeoLocation`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `latitude`, `longitude`, `altitude` | **SAME** | Same fields and positional constructor. |
| Source | **DIFFERENT** | Valdrada's origin is fixed at 40.7831 N, 73.9712 W; CARLA's comes from the map's OpenDRIVE georeference. |

### `carla.Color`

| CARLA item | Valdrada status | Note |
|---|---|---|
| `Color(r=0, g=0, b=0, a=255)` | **ABSENT** | No colour class; blueprint colours are the string `"r,g,b"`. |
| `r`, `g`, `b`, `a` | **ABSENT** | No image or debug colour objects. |
| `__eq__`, `__ne__`, `__str__` | **ABSENT** | — |

### `carla.WeatherParameters`

CARLA: [`carla.WeatherParameters`](https://carla.readthedocs.io/en/latest/python_api/#carlaweatherparameters).

| CARLA item | Valdrada status | Note |
|---|---|---|
| `cloudiness`, `precipitation`, `precipitation_deposits`, `wind_intensity` | **ABSENT** | No separate controls. |
| `sun_azimuth_angle`, `sun_altitude_angle` | **ABSENT** | Time of day is a preset, not a sun angle. |
| `fog_density`, `fog_distance`, `fog_falloff` | **ABSENT** | No fog control. |
| `wetness` | **ABSENT** | `rain` (0–1) is the single control; 1 is a downpour with wet streets. |
| `scattering_intensity`, `mie_scattering_scale`, `rayleigh_scattering_scale`, `dust_storm` | **ABSENT** | No atmospheric scattering controls. |
| Presets (`ClearNoon`, `CloudyNoon`, `WetNoon`, …, `HardRainSunset`) | **RENAMED** | `WeatherParameters.Day`, `.Golden`, `.Dusk`, `.Night`, `.RainyDay`, `.RainyNight`. |
| `time_of_day` (`"day"`, `"golden"`, `"dusk"`, `"night"`) | **ADDED** | Valdrada-only. |
| `rain` (0–1) | **ADDED** | Valdrada-only; CARLA's `precipitation` is 0–100. |

## Traffic control and command batches

### `carla.TrafficManager`

CARLA: [`carla.TrafficManager`](https://carla.readthedocs.io/en/latest/python_api/#carlatrafficmanager). Valdrada has
no Traffic Manager. `Vehicle.set_autopilot(True, route=None)`, `World.set_ambient_traffic()` and
`World.get_traffic_light_state()` are the only traffic control.

| CARLA method | Valdrada status | Nearest alternative or note |
|---|---|---|
| `auto_lane_change(actor, enable)` | **ABSENT** | Traffic decides lane changes. |
| `collision_detection(reference_actor, other_actor, detect_collision)` | **ABSENT** | No collision filtering. |
| `distance_to_leading_vehicle(actor, distance)` | **ABSENT** | Car following is internal. |
| `force_lane_change(actor, direction)` | **ABSENT** | No lane-change command. |
| `global_lane_offset(offset)` | **ABSENT** | No lane offset. |
| `global_percentage_speed_difference(percentage)` | **ABSENT** | No global speed bias. |
| `ignore_lights_percentage(actor, perc)` | **ABSENT** | Signals are always obeyed. |
| `ignore_signs_percentage(actor, perc)` | **ABSENT** | No signs. |
| `ignore_vehicles_percentage(actor, perc)` | **ABSENT** | No ignore knob. |
| `ignore_walkers_percentage(actor, perc)` | **ABSENT** | No ignore knob. |
| `keep_slow_lane_rule_percentage(actor, perc)` | **ABSENT** | No per-vehicle lane rule (see `ignore_vehicles_percentage`). |
| `random_left_lanechange_percentage(actor, percentage)`, `random_right_lanechange_percentage(actor, percentage)` | **ABSENT** | No per-vehicle lane-change percentage. |
| `shut_down()` | **ABSENT** | No TM process. |
| `update_vehicle_lights(actor, do_update)` | **ABSENT** | No vehicle lights. |
| `vehicle_lane_offset(actor, offset)` | **ABSENT** | No per-vehicle lane offset. |
| `vehicle_percentage_speed_difference(actor, percentage)` | **ABSENT** | No per-vehicle speed bias (see `global_percentage_speed_difference`). |
| `get_all_actions(actor)` / `get_next_action(actor)` | **ABSENT** | No route introspection; `set_autopilot(route=...)` only sends turns. |
| `get_port()` | **ABSENT** | No TM port. |
| `set_boundaries_respawn_dormant_vehicles(lower_bound, upper_bound)` | **ABSENT** | No dormant actors. |
| `set_desired_speed(actor, speed)` | **ABSENT** | `Vehicle.set_target_velocity()` or control. |
| `set_global_distance_to_leading_vehicle(distance)` | **ABSENT** | The API has no following-distance parameter. |
| `set_hybrid_physics_mode(enabled=False)`, `set_hybrid_physics_radius(r=50.0)` | **ABSENT** | Kinematic simulation. |
| `set_osm_mode(mode_switch=True)` | **ABSENT** | No OSM maps. |
| `set_path(actor, path)`, `set_route(actor, path)` | **ABSENT** | `set_autopilot(route=["left", "straight", "right"])` plans turns; no point path. |
| `set_random_device_seed(value)` | **ABSENT** | No exposed traffic seed. |
| `set_respawn_dormant_vehicles(mode_switch=False)` | **ABSENT** | No dormant vehicles, so no respawn switch (see `set_boundaries_respawn_dormant_vehicles`). |
| `set_synchronous_mode(mode_switch=True)` | **ABSENT** | Traffic follows `WorldSettings.synchronous_mode`. |

### `carla.command` and `Client.apply_batch`

| CARLA command class | Valdrada status | Note |
|---|---|---|
| `ApplyAngularImpulse`, `ApplyForce`, `ApplyImpulse`, `ApplyTorque`, `ApplyTargetAngularVelocity` | **ABSENT** | No physics commands. |
| `ApplyTargetVelocity` | **ABSENT** | `Actor.set_target_velocity()` is the equivalent. |
| `ApplyTransform` | **ABSENT** | `Actor.set_transform()` is the equivalent. |
| `ApplyVehicleAckermannControl` | **ABSENT** | No Ackermann control. |
| `ApplyVehicleControl` | **ABSENT** | `Vehicle.apply_control()` is the equivalent. |
| `ApplyVehiclePhysicsControl` | **ABSENT** | No physics control. |
| `ApplyWalkerControl` | **ABSENT** | `Walker.apply_control()` is the equivalent. |
| `ApplyWalkerState` | **ABSENT** | `set_transform()` and `apply_control()`. |
| `DestroyActor` | **ABSENT** | `Actor.destroy()` is the equivalent. |
| `SetAutopilot` | **ABSENT** | `Vehicle.set_autopilot()` is the equivalent. |
| `SetEnableGravity`, `SetSimulatePhysics` | **ABSENT** | No physics toggles. |
| `SetVehicleLightState` | **ABSENT** | No light state. |
| `ShowDebugTelemetry` | **ABSENT** | No telemetry overlay. |
| `SpawnActor` | **ABSENT** | `World.spawn_actor()` is the equivalent; `FutureActor` and `command.Response` do not exist. |

## Valdrada-only API

Additions with no CARLA item.

| Call | What it adds |
|---|---|
| `Client.get_server_info()`, `Client.get_renderer_info()`, `Client.wait_for_renderer()`, `Client.wait_until_ready()` | Renderer, resolution, GPU, frame, settings and geo origin; the renderer's outputs and size; a blocking wait for it; an explicit readiness poll. |
| `World.wait_until_loaded()` | Blocks until streaming and dressing are quiet around the spectator. |
| `World.last_tick` | The whole tick answer, including `timing` per sensor group and per-sensor failure rows. |
| `World.start_take()` / `stop_take()` | Records a vehicle or walker and the view at 30 fps as a JSON take; positions are in the simulation's three.js frame (x east, y up, z south), not ENU. |
| `World.set_props(rows)` | Replaces the set of props: USD models of `out/props/` whose pose the client owns, rows `(id, model, x, y, z, yaw, pitch, roll, spin)`. No physics, not seen by traffic. |
| `World.set_crowd(rows)` | Replaces the crowd: skinned people whose pose the client owns, rows `(id, x, y, z, yaw, speed)`. Not limited by the core's 700 walkers; sets the ambient walkers to 0; cars stop for them. |
| `World.set_ambient_traffic()` / `get_ambient_traffic()` | Controls the background population (default 620 vehicles / 520 walkers) without touching API actors. |
| `World.get_traffic_light_state(heading)` | One query for the 40 s signal cycle's phase for an approach. |
| `World.get_semantic_classes()` | The 37-row class table with `{id, name, rgb, isthing}`. |
| `Map.get_junctions(center, radius)` | Junction list with arms, heading and signalized flag. |
| `Map.plan_walk_route(start, end)` | Walkable path and length over sidewalks and crosswalks. |
| `Map.get_surface(location)` | Ground height and surface kind (`asphalt`, `sidewalk`, `curb`, `gutter`, `busred`, `paintW`, `paintY`, `grass`, …). |
| `Vehicle.get_obstacle_ahead()` | Obstacle sensor as a query: distance, kind, actor id and speed. |
| `Vehicle.set_autopilot(route=...)` | Turn plan at upcoming junctions. |
| `WalkerAIController.get_state()` | `stopped` / `idle` / `walking` / `arrived`. |
| `WalkerAIController.go_to_location(..., direct=False)` | Returns the planned path; straight-line mode. |
| `Spectator.follow()` / `unfollow()` | Built-in chase/bonnet/third/first camera. |
| `sensor.camera.bounding_boxes` + `BoundingBoxes` + `ObjectLabel` | Label-only camera with visible boxes, amodal boxes, occlusion, 3D pose and `actor_id`; `BoundingBoxes.filter(classes, min_area, actors_only)` and `ObjectLabel.to_dict()`. |
| `SemanticSegmentationImage.colorize()` / `save_to_disk(colorize=...)` | Palette rendering without a `ColorConverter`. |
| `DepthImage.save_to_disk()` | `.pfm`, `.npy` or 16-bit millimetre `.png` from float metres. |
| `Image.save_to_disk(path, alpha=...)` | PNG writer with no dependency; `%d`/`%06d` frame substitution. |
| `spatialtwin.util` | `camera_intrinsics`, `project_point`, `project_bbox`, `CocoWriter`, `draw_boxes_rgb`, KITTI helpers. |
| `GeoLocation` + `Map.geolocation_to_location()` | WGS84/ENU conversion on the fixed NYC origin. |

## Not in the Valdrada API at all

These CARLA calls have no Valdrada counterpart, for any renderer; the list is the one kept in
`docs/specs/omniverse-renderer-proposal.md`, Annex A.3.

| CARLA call | Valdrada status |
|---|---|
| Lidar (`sensor.lidar.ray_cast`, semantic lidar), radar, IMU, GNSS, collision, lane-invasion, DVS, optical-flow and normals cameras | **ABSENT**. The sensors are the five cameras; the obstacle query replaces `sensor.other.obstacle`. |
| Vehicle physics: `VehiclePhysicsControl`, wheel and gear parameters, tyre friction, PhysX dynamics, `set_simulate_physics`, forces and torques | **ABSENT**. Traffic and walkers are kinematic; `role_name="hero"`/`physics="arcade"` is simplified play-mode dynamics inside the core. |
| Traffic Manager (`Client.get_trafficmanager`, per-vehicle speed, lane-change and following parameters, hybrid mode) | **ABSENT**. `Vehicle.set_autopilot(True, route=...)` is the only traffic control. |
| Traffic lights and signs as actors (`TrafficLight.set_state`, `freeze`, `get_group`) | **ABSENT**. `World.get_traffic_light_state(heading)` reads the fixed 40 s cycle. |
| `Client.load_world`, other maps, OpenDRIVE import/export, map layers, level building and environment-object queries (`get_level_bbs`, `get_environment_objects`) | **ABSENT**. One city; the map is queried through `Map`. |
| `BatchCommand` / `apply_batch_sync`, the CARLA recorder and replayer (`start_recorder`), `World.on_tick`, sensor events other than cameras | **ABSENT**. The recording equivalent is `World.start_take`/`stop_take`. |
| Pedestrian bone control (`WalkerBoneControl`), vehicle lights (`VehicleLightState`), vehicle doors, procedural weather beyond `time_of_day` and `rain` (fog, wind, wetness, sun angle) | **ABSENT** from the API. The renderer state's lamp byte exists, but no Python method sets it. |

## Classes with no Valdrada counterpart

Everything below is **ABSENT**; the list closes the class inventory so nothing is silently omitted.

| CARLA class | Role |
|---|---|
| `ActorAttribute`, `ActorAttributeType`, `ActorState`, `AttachmentType` | Blueprint attribute metadata, actor lifecycle and attachment modes. |
| `AckermannControllerSettings`, `VehicleAckermannControl`, `VehiclePhysicsControl`, `WheelPhysicsControl`, `GearPhysicsControl`, `VehicleDoor`, `VehicleFailureState`, `VehicleWheelLocation` | Vehicle dynamics, gears, wheels, doors and failure states. |
| `VehicleLightState`, `Light`, `LightGroup`, `LightManager`, `LightState` | Vehicle and scene lights. |
| `WalkerBoneControlIn`, `WalkerBoneControlOut` | Pedestrian skeleton control. |
| `TrafficSign`, `TrafficLight`, `Landmark`, `LandmarkOrientation`, `LandmarkType` | Sign and landmark actors and their OpenDRIVE metadata. |
| `LaneMarking`, `LaneMarkingColor`, `LaneMarkingType`, `LaneType`, `LaneChange` | Lane markings and turn permissions. |
| `MapLayer`, `EnvironmentObject`, `LabelledPoint`, `DebugHelper`, `MaterialParameter`, `TextureColor`, `TextureFloatColor`, `GBufferTextureID` | Map layers, level objects, ray-cast labels, debug drawing, texture authoring and GBuffer access. |
| `CityObjectLabel` | The semantic tag enum used by `get_level_bbs`/`get_environment_objects`; Valdrada's class table is a different 37-row table. |
| `Color`, `FloatColor` | RGBA colour values. |
| `Timestamp` | Frame/elapsed/delta/platform time. |
| `Vector2D` | 2D vector used by torque/steering curves. |
| `GeoEllipsoid`, `GeoProjectionLCC2SP`, `GeoProjectionTM`, `GeoProjectionUTM`, `GeoProjectionWebMerc` | Geodetic projection models. |
| `OpendriveGenerationParameters`, `Osm2Odr`, `Osm2OdrSettings` | OpenDRIVE/OSM world generation. |
| `DVSEvent`, `DVSEventArray`, `OpticalFlowImage`, `OpticalFlowPixel` | Event and optical-flow cameras. |
| `LidarDetection`, `LidarMeasurement`, `SemanticLidarDetection`, `SemanticLidarMeasurement`, `RadarDetection`, `RadarMeasurement`, `GnssMeasurement`, `IMUMeasurement` | Point-cloud and inertial sensors. |
| `CollisionEvent`, `LaneInvasionEvent`, `ObstacleDetectionEvent` | Trigger sensor events (the obstacle query replaces the last one). |
| `RssSensor`, `RssResponse`, `RssRestrictor`, `RssActorConstellationData`, `RssActorConstellationResult`, `RssEgoDynamicsOnRoute`, `RssLogLevel`, `RssRoadBoundariesMode` | Responsibility-Sensitive Safety. |
| `CAMData`, `CAMEvent`, `CustomV2XBytes`, `CustomV2XData`, `CustomV2XEvent` | V2X messaging. |
| `TrafficManager` | Client-side traffic controller. |
| `command.*` (all 21 entries: commands, `FutureActor`, `Response`) | Batch command objects. |

## Which outputs the renderer serves

A renderer announces its outputs in `render.hello`. The core serves each sensor group from the one attached renderer
that announces the most of that group's outputs; outputs that renderer does not announce come back as
`needs_renderer`, never a hang.

| Output | Plane format | Valdrada class | What it carries |
|---|---|---|---|
| `rgb` | `rgba8` | `Image` | 8-bit RGBA at the server's `--res` |
| `semantic` | `class_u8` | `SemanticSegmentationImage` | one class id, 0–255, per pixel |
| `instance` | `instance_rgba8` | `InstanceSegmentationImage` | 24-bit instance code per pixel, plus the label rows |
| `depth` | `depth_f32` | `DepthImage` | little-endian `float32` metres along the view axis |
| `labels` | `labels` | `BoundingBoxes` | label rows only, no image |

The Omniverse renderer (`valdrada_omni/kit_host.py`, `capture.SERVED`) announces all five. It attaches the instance and
labels annotator on the first capture that asks for `instance` or `labels`, so an RGB-only run never pays for it. A
capture that asks for `albedo` or `normal` also gets those two denoiser guides; the hello never announces them and no
sensor blueprint maps to them. See [Render protocol](/reference/render-protocol).

## Related

- [How to port a CARLA script to Valdrada](/how-to/port-a-carla-script) — the step-by-step conversion, blueprint and
  semantic-class tables.
- [Python API: Client and World](/reference/python-api/client-and-world), [Actors](/reference/python-api/actors),
  [Sensors](/reference/python-api/sensors), [Map](/reference/python-api/map), [Utilities](/reference/python-api/utilities).
- [Semantic classes](/reference/semantic-classes) and [Instance codes](/reference/instance-codes) for the id planes.
- [The Python API: design and call flows](/explanation/api-design) for the request sequences behind these calls.
