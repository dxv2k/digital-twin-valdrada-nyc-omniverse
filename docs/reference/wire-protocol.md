---
title: Wire protocol
kind: reference
---

# Wire protocol (API 0.1.0)

Every message between a client and the core is a length-prefixed TCP frame: 4 bytes of big-endian length, 1 byte of
kind, then the payload. `PythonAPI/spatialtwin/transport.py` writes and reads them for the Python package;
`core/api/server.mjs` does it for the core, which hands decoded requests to `sim/api/bridge.js` (method handlers) and
`core/api/session.mjs`, which answers `map.get_buildings` and `map.get_road_segments` itself, rejects `sensor.listen` with `needs_renderer` while no renderer is attached, routes every `render.*` message to the renderer hub and adds the `engine`, `gpu`, `renderer` and `sensors` keys to `server.info`. The Omniverse renderer
uses the same frames with `render.*` methods, implemented in `core/api/render.mjs` and
`renderer/valdrada_omni/protocol.py`; those messages are on [Render protocol](/reference/render-protocol).

```mermaid
sequenceDiagram
  participant S as your script
  participant C as core
  participant R as Omniverse renderer
  S->>C: JSON request: world.tick, id 7
  C->>R: render.state, render.capture
  R-->>C: render.result plus image blobs
  C-->>S: sensor events first, then the reply for id 7
```

## Transport

One TCP connection per client, default `127.0.0.1:2000`. Both directions send frames:

```text
[u32 big-endian length N][u8 kind][N-1 payload bytes]
```

| Field | Type | Meaning |
|---|---|---|
| `N` | u32 big-endian | total frame length including the kind byte; `N >= 1` |
| `kind` | u8 | `1` JSON (UTF-8 object), `2` binary blob |
| payload | `N-1` bytes | the JSON text or the blob |

| Property | Value | Source |
|---|---|---|
| default port | `2000` (`--port`) | `core/serve.mjs`, `core/api/server.mjs` |
| default host | `127.0.0.1` (`--host`) | same |
| maximum frame length | 1,073,741,824 bytes; a larger length destroys the connection | `server.mjs` |
| Nagle | disabled (`setNoDelay(true)`) | `server.mjs` |
| connection limit | none in the server; each connection is one client id | `server.mjs` |

A JSON message that is followed by binary frames carries a top-level `"blobs": n`; the receiver reads exactly the next
`n` kind-2 frames before dispatching it. The sender adds the field when it attaches blobs. A blob with no announced
message is discarded. `server.send` writes the JSON frame and then each blob as its own frame.

The server reads a connection into a chunk list and joins a frame once its whole length has arrived: it reads the u32,
destroys the socket when `N < 1` or `N > 1 GiB`, takes the frame when `4 + N` bytes are buffered, and otherwise waits.
Kind-2 frames go into the open message's `_blobs`; other kinds are skipped. The Python client reads 5 header bytes, then
`N-1` payload bytes, parses kind-1 JSON, and then reads the announced blobs.

## Message envelope

| Direction | Shape | Fields |
|---|---|---|
| request | `{"id", "method", "params", "blobs"?}` | `id` any integer chosen by the sender; `method` string; `params` object (default `{}`); `blobs` the count of binary frames that follow |
| response | `{"id", "result"}` or `{"id", "error": {"code", "message"}}` | echoes the request's `id`; `result` is `null` when a handler returns nothing |
| event | `{"event", ...fields, "blobs"?}` | no `id`; unsolicited server push |

The client numbers requests from 1 and keeps one waiting slot per id; its reader thread matches each response by id,
so responses need not complete in request order, and a response whose id is not waiting is dropped. Sensor events of a
synchronous tick are emitted before that tick's `world.tick` response, and the client dispatches them to the callback
registered for `sensor` (the sensor id) on the reader thread, in arrival order. A request that arrives before the core
has loaded its world is queued by `server.mjs`; `server.status` and `server.ping` are answered immediately by the socket
layer, without waiting for the world.

A response that carries blobs gets a `"blobs": n` field added to its JSON object; the blobs follow in order.

## Methods answered by the server

These work while the city is still loading.

| Method | Params | Result |
|---|---|---|
| `server.status` | none | `{ready, server_version, uptime, clients}` |
| `server.ping` | none | `"pong"` |

`server.status`: `ready` boolean, `server_version` string (`"0.1.0"`, the constant `SERVER_VERSION` in
`core/api/server.mjs` — not the package release), `uptime` seconds since the server started, `clients` the current
connection count.

## Simulation methods

All other methods are answered by the simulation (`bridge.js`), except `render.*` (see the
[render protocol](/reference/render-protocol)), `map.get_buildings` (`core/api/buildings.mjs`) and
`map.get_road_segments` (`core/api/roadmap.mjs`), which `session.mjs` serves directly. Error codes are in
[Errors](#errors).

### Server and world

| Method | Params | Result |
|---|---|---|
| `server.info` | none | `{api_version, engine, map, frame, timestamp, synchronous_mode, fixed_delta_seconds, resolution, gpu, fps, geo_origin, vehicles, walker_variants, renderer, sensors}` |
| `world.get_settings` | none | `{synchronous_mode, fixed_delta_seconds, max_substep, idle_nap_ms}` |
| `world.apply_settings` | `synchronous_mode?`, `fixed_delta_seconds?`, `idle_nap_ms?` | the settings plus `frame` |
| `world.tick` | `dt?` | `{frame, timestamp, timing}` |
| `world.wait_until_loaded` | `timeout?` | `{loaded, seconds, tiles, macro}` |
| `world.get_snapshot` | none | `{frame, timestamp, actors: [{id, type_id, transform, velocity}]}` |
| `world.get_blueprints` | none | `[{id, tags, attributes}]` |
| `world.get_actors` | `filter?` | array of actor descriptions |
| `world.get_actor` | `id` | actor description |
| `world.spawn_actor` | `blueprint, transform?, attributes?, attach_to?` | actor description |
| `world.destroy_actor` | `id` | `{destroyed}` |
| `world.set_weather` | `time_of_day?`, `rain?` | `{time_of_day, rain}` |
| `world.get_weather` | none | `{time_of_day, rain}` |
| `world.set_ambient_traffic` | `vehicles?`, `walkers?` | `{vehicles, walkers}` |
| `world.get_ambient_traffic` | none | `{vehicles, walkers, vehicles_now, walkers_now}` |
| `world.get_traffic_light_state` | `heading?` | `{state, time_left, cycle, axis}` |
| `world.start_take` | `id, name?` | `{recording}` |
| `world.stop_take` | none | take object, or `{frames: 0}` |

| Field | Type | Default | Meaning |
|---|---|---|---|
| `world.tick` `dt` | number | `fixed_delta_seconds` | step in seconds; synchronous mode only |
| `world.wait_until_loaded` `timeout` | number | `120` | seconds to wait |
| `world.apply_settings` `fixed_delta_seconds` | number | — | clamped to 0.001–0.5 |
| `world.apply_settings` `idle_nap_ms` | number | — | clamped to 0–1000; 0 disables idle naps |
| `world.set_weather` `time_of_day` | string | — | `day`, `golden`, `dusk` or `night`; any other value is `bad_weather` |
| `world.set_weather` `rain` | number | — | clamped to 0–1 |
| `world.set_ambient_traffic` `vehicles` / `walkers` | integer | — | target counts; clamped to `>= 0`; API actors are not removed |
| `world.get_traffic_light_state` `heading` | number | `0` | API yaw in degrees; chooses the served axis |
| `world.start_take` `id` / `name` | integer / string | — / `"api_take"` | a vehicle or walker to record; the name labels the take |
| `world.get_actors` `filter` | string | — | glob on `type_id`: `*` is the wildcard, the match is anchored; the characters `. + ^ $ { } ( ) \| [ ] \` are escaped, any other (a `?`) stays a regex operator |

`server.info` on the core returns `engine: "valdrada-core"`, `map: "NYC"`, `resolution` of the server's `--res`,
`renderer` as the list of attached renderer rows (`null` when none) and `sensors` as `"served by the renderer client"`
or `"need a renderer client"`. `fps` is 0: the core draws nothing. `get_server_info()` in the Python package returns this
answer unchanged.

`world.tick` result `timing`: `{step_ms, sensors: [...], total_ms}`. Each sensor entry is
`{sensors, switch?, render_ms?, renderer?, total_ms}` or `{sensors, error}`.

`world.wait_until_loaded` loops one frame at a time while time is frozen: it counts 10 consecutive frames in which the
streamer reports idle, the dress queue is empty, the near tile count, macro count and dress-active flag are unchanged,
and every attached renderer reports `pending: 0`; then it returns `loaded: true`. `tiles` is the near tile count, `macro` is
0 on the core. On timeout only `loaded` and `seconds` are returned.

`world.get_snapshot` excludes controllers; the spectator is included. `velocity` is an API-frame vector in m/s, zero for
sensors and the spectator.

`world.get_blueprints` attributes by blueprint kind:

| Blueprint | Attributes |
|---|---|
| `vehicle.<kind>` | `class` (`car`/`bus`/`truck`), `width`, `height`, `length`, `color`, `role_name`, `capacity` |
| `walker.pedestrian.<NNNN>` | `name`, `gender`, `age`, `build`, `uniform`, `speed`, `role_name` |
| `walker.pedestrian.procedural` | the same keys, with `name: "procedural"`; only when the core runs with no variant table |
| `controller.ai.walker` | `max_speed` (default 1.4) |
| `sensor.camera.*` | `image_size_x`, `image_size_y`, `fov`, `sensor_tick`, `amodal`, `min_pixels`; the RGB camera adds `exposure_mode`, `exposure_compensation`, `render_mode`, `samples_per_pixel` |
| `sensor.radar.uwb` | `frequency`, `bandwidth`, `tx_rows`, `tx_cols`, `rx_rows`, `rx_cols`, `spacing`, `pattern`, `taps`, `max_depth`, `sensor_tick`, `role_name` ([UWB radar](/reference/uwb-radar)) |
| `static.patient` | `breath_hz`, `breath_mm`, `heart_hz`, `heart_mm`, `rcs` |

`capacity` is the number of moving instances of that kind the traffic pool stores; a spawn beyond it is `pool_full`.
A camera also accepts `role_name` at spawn, which is kept in the actor's attributes but is not in the blueprint's list.

An actor description (the result of `world.get_actor`, `world.spawn_actor` and each `world.get_actors` row):

| Field | Type | Meaning |
|---|---|---|
| `id` | integer | actor id |
| `type_id` | string | the blueprint id |
| `parent` | integer | parent id, `0` when none |
| `attributes` | object | what the handler stored: a camera's attributes with defaults, a vehicle's spawn attributes plus `color`, a walker's plus `name`, a controller's as sent |
| `transform` | transform | API-frame pose |
| `velocity` | `{x, y, z}` | API-frame horizontal velocity, m/s |
| `bounding_box` | `{extent, location}` | vehicles and walkers only |
| `autopilot` | boolean | vehicles only: `true` when not under manual control |

`world.spawn_actor`: `transform` carries `location` and `rotation`; a missing coordinate or angle is read as 0. A
vehicle or walker uses `location` and `rotation.yaw` and is placed on the ground under `location`; a sensor or
controller with `attach_to` (a parent actor id) keeps the transform as a relative pose (x forward, y left, z up),
pitch and roll included.
An RGB camera's `image_size_x`/`image_size_y` are replaced by the server's render resolution. The sensor attribute
defaults are in [Sensors](/reference/python-api/sensors).

`world.destroy_actor` destroys attached sensors and controllers first and returns `false` for an unknown id or the
spectator.

`world.set_ambient_traffic` only removes non-API actors; `world.get_ambient_traffic`'s `*_now` counts exclude API actors.

`world.get_traffic_light_state` reads the signal state at `traffic.time`, which follows one fixed 40 s cycle:
north–south green 0–15 s, amber 15–18 s, all red 18–20 s, east–west green 20–35 s, amber 35–38 s, all red 38–40 s.
`state` is `green`, `yellow` or `red`; `axis` is `east_west` or `north_south`; `time_left` is the seconds until that
axis's next change.

`world.start_take` returns `{recording: <actor id>}`; `world.stop_take` returns the take
`{version, fps, frames, duration, aspect, mode, kind, time, source, cam, body}` or `{frames: 0}` when fewer than two
frames were sampled. Recording a second take without stopping the first replaces the recorder.

### Actors and vehicles

| Method | Params | Result |
|---|---|---|
| `actor.get_transform` | `id` | transform |
| `actor.get_velocity` | `id` | `{x, y, z}` |
| `actor.get_bounding_box` | `id` | `{extent: {x, y, z}, location: {x, y, z}}` |
| `actor.set_transform` | `id, transform` | the new transform |
| `actor.set_target_velocity` | `id, velocity, reverse?` | the actor's reported velocity |
| `vehicle.apply_control` | `id, throttle?, steer?, brake?, hand_brake?, reverse?` | the full control object |
| `vehicle.get_control` | `id` | `{throttle, steer, brake, hand_brake, reverse}` |
| `vehicle.get_obstacle_ahead` | `id, max_distance?, width?` | `{distance, kind, actor_id, speed}` or `null` |
| `vehicle.set_autopilot` | `id, enabled, route?` | `{autopilot, route}` |
| `walker.apply_control` | `id, direction, speed, jump` | the full control object |
| `spectator.follow` | `id, mode?` | `{following, mode}` |

| Field | Type | Default | Meaning |
|---|---|---|---|
| `actor.set_transform` `transform` | object | — | partial `{location, rotation}`; missing components keep their current value |
| `actor.set_target_velocity` `velocity` | `{x, y, z}` | — | horizontal target; `z` is ignored |
| `actor.set_target_velocity` `reverse` | boolean | `false` | vehicle only: negative target speed |
| `vehicle.apply_control` `throttle`/`steer`/`brake` | number | current | control values; omitted fields keep their value |
| `vehicle.apply_control` `hand_brake`/`reverse` | boolean | current | |
| `vehicle.get_obstacle_ahead` `max_distance` | number | `30` | clamped to 1–150 m |
| `vehicle.get_obstacle_ahead` `width` | number | `2.2` | corridor width; clamped to 0.5–8 m |
| `vehicle.set_autopilot` `enabled` | boolean | — | false returns the car to manual control |
| `vehicle.set_autopilot` `route` | `["left", "straight", …]` | `null` | optional turn choices |
| `walker.apply_control` `direction` | `{x, y, z}` | `{0, 0, 0}` | horizontal direction; normalized when non-zero |
| `walker.apply_control` `speed` | number | `1.3` | m/s; clamped to 0–12 when it moves (0–6 for a hero body) |
| `walker.apply_control` `jump` | boolean | `false` | |
| `spectator.follow` `id` | integer | — | `0` stops following |
| `spectator.follow` `mode` | string | `chase` (vehicle) / `third` (walker) | `chase`, `bonnet`, `third`, `first` |

`actor.get_bounding_box` is local: `extent` is `{x: length/2, y: width/2, z: height/2}` and `location` is
`{x: 0, y: 0, z: height/2}` for a vehicle; a walker reports `extent {x: 0.2, y: 0.28, z: 0.875}` and the same centre.
`actor.get_velocity` is horizontal and in the API frame; for a vehicle it is its speed along its yaw.

`vehicle.apply_control` and `actor.set_target_velocity` on a vehicle require manual control (`autopilot` is
`false`), otherwise the call fails with `autopilot`. `vehicle.set_autopilot(enabled: true)` fails with `off_road` when no
lane is within 12 m. `vehicle.get_obstacle_ahead` returns the nearest road user whose centre is inside a corridor
`width` wide ahead of the front bumper; `kind` is `vehicle` or `walker`; `speed` is the vehicle's speed and `0` for a
walker.

`spectator.follow` accepts a vehicle or walker; any other actor type is `wrong_actor_type`. The spectator stays where the
follow left it when following stops.

### Walker AI

| Method | Params | Result |
|---|---|---|
| `walker_ai.start` | `id` | `{state}` |
| `walker_ai.stop` | `id` | `{state}` |
| `walker_ai.set_max_speed` | `id, speed` | `{max_speed}` |
| `walker_ai.go_to_location` | `id, location, direct?` | `{state, length, path}` |
| `walker_ai.get_state` | `id` | `{state}` |

`id` is the controller's id, not the walker's. `set_max_speed` clamps to 0.1–6 m/s. `go_to_location` computes a route
over sidewalk edges unless `direct` is true; failure is `no_route`. `state` is `stopped`, `idle`, `walking` or
`arrived`. `path` is an array of API-frame locations on the ground; `length` is in metres.

### Sensors

| Method | Params | Result |
|---|---|---|
| `sensor.listen` | `id` | `{listening: true}` |
| `sensor.stop` | `id` | `{listening: false}` |

A sensor must be listening to push events. On the headless core with no renderer attached, `sensor.listen` fails with
`needs_renderer`; sensors can still be spawned, attached and moved. When the client that listens disconnects, its
listening sensors stop and its actors stay.

### Map and geo

| Method | Params | Result |
|---|---|---|
| `map.info` | none | `{name, geo_origin, frame, tiles_loaded}` |
| `map.get_spawn_points` | `center?, radius?, spacing?` | transforms on lane centres |
| `map.get_waypoint` | `location, heading?, max_distance?` | waypoint or `null` |
| `map.waypoint_next` | `id, distance` | waypoints |
| `map.get_junctions` | `center?, radius?` | `[{id, location, signalized, names, arms}]` |
| `map.plan_walk_route` | `start, end` | `{length, path}` |
| `map.get_surface` | `location` | `{height, kind, road}` |
| `map.get_buildings` | `use?, landuse?, bldgclass?, name?, address?, text?, id?, ids?, bin?, bbl?, tile?, center?, radius?, contains?, limit?, footprint?` (all optional, ANDed; an unknown key is `bad_request`) | `{total, tiles, missing, matched, count, buildings}`; core only, no renderer needed. See [Buildings](/reference/python-api/map#buildings) |
| `map.get_road_segments` | `center?, radius?, name?, geometry?` (all optional, ANDed; an unknown key is `bad_request`) | `{total, count, segments}`: the road graph, with `id`, `name`, `polyline`, `length`, `width`, `lanes`, `lanes_per_direction`, `oneway`, `road_class`, `speed_limit`, `node_a`, `node_b`, `junction_a`, `junction_b`, `reversed`; a one-way segment's polyline runs the way cars drive; core only, no renderer needed. See [Road graph](/reference/python-api/map#road-graph) |
| `map.get_semantic_classes` | none | `[{id, name, rgb, isthing}]` from `renderer/semantic_classes.json` |
| `geo.to_location` | `lat, lon, alt?` | location |
| `geo.to_geolocation` | `x, y, z` | `{lat, lon, alt}` |

| Field | Type | Default | Meaning |
|---|---|---|---|
| `map.get_spawn_points` `center` | location | the spectator | search centre |
| `map.get_spawn_points` `radius` | number | `150` | m |
| `map.get_spawn_points` `spacing` | number | `30` | m between points along a lane |
| `map.get_waypoint` `max_distance` | number | `30` | m to the nearest lane |
| `map.get_waypoint` `heading` | number | — | degrees; chooses the direction along the lane |
| `map.waypoint_next` `distance` | number | `5` | m along the lane |
| `map.get_junctions` `center` | location | the spectator | search centre |
| `map.get_junctions` `radius` | number | `120` | m |

A waypoint object:

| Field | Type | Meaning |
|---|---|---|
| `id` | string | `"<edge>:<dir>:<lane>:<s>"`; pass it to `map.waypoint_next` |
| `road_id` | number | the lane-graph edge id |
| `lane_id` | integer | `lane + 1` in the driving direction, negative against it |
| `s` | number | metres along the edge |
| `transform` | transform | API-frame pose on the lane centre |
| `lane_width` | number | m, clamped to 3–3.4 |
| `lanes` | number | lanes in this direction |
| `is_junction` | boolean | inside a junction mouth |
| `road_class` | string | the edge's class |
| `oneway` | boolean | |
| `speed_limit` | number | km/h |
| `road_name` | string or `null` | the street's name (`"AMSTERDAM AVE"`) |

`map.waypoint_next` returns one waypoint within the same edge, or every onward arm at the node when `distance` passes the
edge end. An id that is not on a loaded road is `no_such_waypoint`.

A junction object: `id` (string key), `location` (API), `signalized` (boolean), `names` (the streets that meet there, sorted, each once), `arms`
(`[{road_id, heading, lanes, oneway, road_class, road_name}]`). Junctions with fewer than three arms are omitted.

`map.get_surface` returns the ground height in metres, the ground-cover kind (for example `asphalt`, `sidewalk`, `grass`) and
whether it is a road; `kind` and `road` are `null` when no loaded tile answers.

`map.get_buildings` searches the tiles named by `tile`, or within `radius` of `center`, or the loaded ring around the
spectator; `total` is the sidecar's whole index, `tiles` the tile count searched, `missing` the tiles skipped because
their shard is not installed, `matched` the rows that pass the filters and `count` the rows returned (after `limit`).
A named tile, or the tile holding `center`/`contains`, without a shard is `no_building_metadata`.

`geo.to_location` returns the API location rounded to 4 decimals; `geo.to_geolocation` returns `lat`/`lon` rounded to 7
decimals and `alt` to 3.

## Sensor events

A listening sensor pushes one event per captured frame:

```json
{"event": "sensor", "sensor": 110, "type_id": "sensor.camera.rgb", "frame": 42, "timestamp": 2.1,
 "transform": {"location": {"x": 0, "y": 0, "z": 0}, "rotation": {"pitch": 0, "yaw": 0, "roll": 0}},
 "width": 1280, "height": 720, "fov": 90, "format": "rgba8", "blobs": 1}
```

| Field | Type | Meaning |
|---|---|---|
| `event` | string | `"sensor"` |
| `sensor` | integer | the sensor's actor id |
| `type_id` | string | the sensor blueprint |
| `frame` | integer | the tick's frame |
| `timestamp` | number | simulation time after the step |
| `transform` | transform | the sensor's pose in the API frame |
| `width`, `height` | integer | image size; the renderer may return a different size, reported here |
| `fov` | number | horizontal field of view, degrees; absent from radar sensor events |
| `format` | string | `rgba8`, `class_u8`, `instance_rgba8`, `depth_f32`, `labels` or `cir_c64` |
| `labels` | object | present for `instance_rgba8` and `labels`; shape below |
| `depth_max` | number | present for `depth_f32`; metres marking pixels with no geometry |
| `cir`, `truth` | object | present for `cir_c64`; see [UWB radar](/reference/uwb-radar#sensor-event) |
| `blobs` | integer | number of binary frames that follow |

| `format` | Blob |
|---|---|
| `rgba8` | RGBA, 8 bit per channel, `width * height * 4` bytes, rows top to bottom |
| `class_u8` | one class id per pixel, `width * height` bytes |
| `instance_rgba8` | RGBA; `code = r + g*256 + b*65536`; the [instance id](/reference/instance-codes) is `code * 5029001 mod 2^24`; 0 for background and stuff |
| `depth_f32` | float32 little-endian per pixel, metres along the camera's view axis |
| `labels` | no blob; the boxes are in `labels` |
| `cir_c64` | complex64 little-endian, `[rx_ant, tx_ant, taps]`; see [UWB radar](/reference/uwb-radar#blob-layout) |

The sensor group is the unit of capture: each group gets one result from a renderer, and the primary camera's group goes
first. Cameras group by parent, relative transform, `fov` and image size. Radars group by parent, relative transform and
radar settings. A radar never shares a group with a camera.

`labels` = `{camera, sensor_transform, instances, classes}`. `camera` is the camera block the renderer sent
(`K`, `fov_y_deg`, `aspect`, `near`, `far`, `lonlat`, `pos`, `quat`, `yaw`, `pitch`, `roll`); `sensor_transform` is the
camera's pose in the API frame; `classes` is the class table. Each instance row:

| Field | Type | Meaning |
|---|---|---|
| `id` | integer | the renderer's instance id |
| `class_id` | integer | class table id |
| `class` | string | class name |
| `actor_id` | integer | API actor id, `0` for background or an actor the API did not spawn |
| `bbox` | `[x, y, w, h]` | visible pixels, image coordinates |
| `area` | integer | visible pixel count |
| `truncated` | boolean | touches the image border |
| `location` | location | world point on the ground below the object centre |
| `yaw` | number | heading in degrees, CCW from east |
| `extent` | `{x, y, z}` | half sizes: x along the heading, y across, z up |
| `amodal_bbox`, `occlusion` | `[x, y, w, h]`, number | only when the sensor's `amodal > 0` |

The Omniverse renderer sends one row per vehicle and per pedestrian, each with `location`, `yaw` and `extent`. Static
scenery (trees, street furniture, buildings) is drawn with instance code 0, the protocol's class-only instance, so it
has no row. `bbox` and `area` always describe visible pixels.

## Frames, rotations and composition

| Concept | Convention |
|---|---|
| world | ENU metres from 40.7831 N, 73.9712 W: x east, y north, z up |
| rotation | `{pitch, yaw, roll}` degrees; yaw CCW from east, pitch nose-up, roll right-side-down |
| transform | `{"location": {"x", "y", "z"}, "rotation": {"pitch", "yaw", "roll"}}` |
| attached offset | a child's `location` is x forward, y left, z up; the offset turns with the parent's yaw and the yaw adds to the parent's; pitch and roll are the child's own |
| renderer frame | tiles: metres, x east, y up, z south; `toThree(l) = (x, z, -y)` |

`compose(parent, rel)` in `bridge.js` rotates the child's `(x, y)` by the parent's yaw, adds it to the parent's location,
adds the child's `z` straight to the parent's and adds the child's yaw to the parent's. A sensor without a parent is
placed at its relative transform as an absolute pose.

Pose results round locations to 4 decimals, angles to 3 and velocities to 4; `map.get_surface` returns the unrounded
height. The geo origin and the tile streaming are described in [World model](/explanation/world-model) and
[Streaming](/explanation/streaming).

## Errors

| Code | When |
|---|---|
| `bad_request` | JSON object has no string `method`; an unknown or ill-typed parameter of `map.get_buildings` or `map.get_road_segments` |
| `bad_json` | a kind-1 frame is not JSON; the core echoes the frame's readable integer `id` (best effort) so a waiting client gets the error instead of its timeout |
| `unknown_method` | no handler for the method |
| `unknown_blueprint` | the spawn blueprint is not loaded or has the wrong prefix |
| `no_such_actor` | the id is not in the actor table |
| `wrong_actor_type` | the id exists but is not the required kind (vehicle, walker, sensor, controller) |
| `no_such_waypoint` | a waypoint id names an edge that is not loaded |
| `not_synchronous` | `world.tick` while `synchronous_mode` is false |
| `off_road` | autopilot requested where no lane is within 12 m |
| `no_route` | no walkable route between the points |
| `pool_full` | no free instance slot for that vehicle kind or the walker pool is full |
| `autopilot` | manual control requested while the vehicle is on autopilot |
| `bad_weather` | `time_of_day` is not `day`, `golden`, `dusk` or `night` |
| `no_traffic` | vehicle spawn while the traffic simulation is absent |
| `no_walkers` | walker spawn while the pedestrian simulation is absent |
| `no_take` | `world.stop_take` with no take in progress |
| `no_building_metadata` | a building query names a tile whose metadata shard is not installed |
| `needs_renderer` | a sensor call on a core with no renderer client attached, or a renderer that does not serve the output |
| `internal` | any unexpected exception |

A frame length below 1 or above 1,073,741,824 destroys the connection instead of producing an error response. A client
disconnect stops that connection's listening sensors; its actors stay. `render.*` error codes (`bad_protocol`,
`not_a_renderer`, `renderer_timeout`, `unsupported_output`) are on the
[render protocol](/reference/render-protocol#errors) page.

## Related

- [Render protocol](/reference/render-protocol) — the renderer client's message set.
- [Python API: Client and World](/reference/python-api/client-and-world) — the Python classes that call these methods.
- [Errors](/reference/errors) — client-visible error handling.
- [Explanation: tick and time](/explanation/tick-and-time) and [ground truth](/explanation/ground-truth).
