---
title: "Python API: Client and World"
kind: reference
---

# Python API: Client and World

`valdrada.client` and `valdrada.world`. The public names are re-exported from `valdrada`; everything here is pure
Python with no required dependency. The client speaks the [wire protocol](/reference/wire-protocol) to either the
Electron server (`server/main.js`) or the headless core (`tools/core/serve.mjs`); the server executes these methods in
`client/src/api/bridge.js`.

```python
import valdrada

with valdrada.Client("127.0.0.1", 2000) as client:
    world = client.get_world()
    print(client.get_server_info()["resolution"])
```

## `valdrada.Client`

`Client(host="127.0.0.1", port=2000, timeout=120.0, worker_threads=0)`

| Name | Type | Default | Meaning |
|---|---|---|---|
| `host` | `str` | `"127.0.0.1"` | Server host |
| `port` | `int` | `2000` | Server TCP port |
| `timeout` | `float` | `120.0` | Seconds to retry the initial TCP connection, and the default answer timeout of later calls |
| `worker_threads` | `int` | `0` | Accepted for CARLA-shaped call sites; ignored |
| `host`, `port` | `str`, `int` | — | Attributes holding the constructor values |

The constructor retries the TCP connection once a second until `timeout`; it then raises `ConnectionError` with
`no Valdrada server on <host>:<port> (<os error>)`. The client is a context manager; leaving the block calls `close()`.

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `set_timeout` | `(seconds: float)` | `None` | Sets the default answer timeout for later calls; a tick with many sensors may need more than 120 s |
| `get_client_version` | `()` | `str` | The installed package version, `"0.2.0"` |
| `get_server_version` | `()` | `str` | The server's own version string from `server.status`; not the release version |
| `get_server_info` | `()` | `dict` | Keys below; the server answers once its page or core is ready |
| `wait_until_ready` | `(timeout: float = 300.0)` | `dict` | Polls `server.status` every second, then returns `server.info`; raises `TimeoutError` after the deadline |
| `get_world` | `()` | `World` | Waits up to `max(client timeout, 300)` s, then caches and returns one `World` |
| `close` | `()` | `None` | Closes the socket; pending calls fail with `ConnectionClosed` |

`get_server_info()` keys:

| Key | Type | Meaning |
|---|---|---|
| `api_version` | `str` | API protocol version, `"0.1.0"` |
| `engine` | `str` | `"valdrada"` on the page-backed Electron server, `"valdrada-core"` on the headless core |
| `map` | `str` | `"NYC"` |
| `frame` | `int` | Current frame counter |
| `timestamp` | `float` | Simulated seconds |
| `synchronous_mode` | `bool` | World setting in force |
| `fixed_delta_seconds` | `float` | Step per tick in synchronous mode |
| `resolution` | `[int, int]` | Server render size, `[W, H]` |
| `gpu` | `str` | Renderer string; on the headless core it reports that there is no GPU |
| `fps` | `float` | The page's measured frame rate |
| `geo_origin` | `{lat: float, lon: float}` | Geodetic origin of the ENU frame |
| `vehicles` | `int` | Number of vehicle blueprint kinds loaded |
| `walker_variants` | `int` | Number of walker body variants loaded |
| `renderer` | `dict` or `None` | Headless core only: attached renderer info, `None` when none |
| `sensors` | `str` | Headless core only: whether sensor data is served by a renderer client |

::: warning Version strings
`get_server_version()` reports the host's own constant (`0.6.1` in `server/main.js`, `0.1.0` in
`core/api/server.mjs`); `get_client_version()` reports the Python package (`0.2.0`). For compatibility use
`get_server_info()["api_version"]`.
:::

## `valdrada.World`

Obtained from `Client.get_world()`; `World(client)`. One instance is cached per `Client`.

| Name | Type | Meaning |
|---|---|---|
| `last_tick` | `dict` or `None` | The whole answer of the most recent `tick()`: `frame`, `timestamp`, `timing` |

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `get_settings` | `()` | `WorldSettings` | Reads `synchronous_mode` and `fixed_delta_seconds` from the server |
| `apply_settings` | `(settings: WorldSettings)` | `int` | Applies both fields, returns the frame; the step is clamped server-side to 0.001–0.5 s |
| `tick` | `(seconds: Optional[float] = None, raise_on_sensor_error: bool = False)` | `int` | One fixed step; returns the new frame. `seconds` bounds the wait (default: the client timeout). Stores the answer in `last_tick`. By default raises `ValdradaError('needs_renderer')` for a listening sensor whose outputs the chosen renderer does not serve; `raise_on_sensor_error=True` raises for every capture failure |
| `wait_until_loaded` | `(timeout: float = 180.0)` | `dict` | Renders with time frozen until streaming and dressing are quiet; `{loaded, seconds, tiles, macro}`, or `{loaded: false, seconds}` on timeout |
| `get_snapshot` | `()` | `WorldSnapshot` | Frame, timestamp and every non-controller actor |
| `get_map` | `()` | `Map` | A `Map` over the loaded city |
| `get_spectator` | `()` | `Spectator` | Actor id 1, the streaming centre and window viewpoint |
| `get_blueprint_library` | `()` | `BlueprintLibrary` | Built on first call from the server, then copied on each call; overrides made through an earlier returned library are not copied |
| `spawn_actor` | `(blueprint: ActorBlueprint, transform: Optional[Transform] = None, attach_to: Optional[Actor] = None)` | `Actor` | Places an actor; vehicles and walkers are put on the ground under `transform.location` |
| `try_spawn_actor` | `(blueprint, transform=None, attach_to=None)` | `Actor` or `None` | `spawn_actor` with `ValdradaError` turned into `None` |
| `get_actors` | `(filter: Optional[str] = None)` | `ActorList` | `filter` is a glob on `type_id` with `*` as the only wildcard, e.g. `"vehicle.*"` |
| `get_actor` | `(actor_id: int)` | `Actor` or `None` | `None` when the server reports `no_such_actor` |
| `start_take` | `(actor: Actor, name: str = "api_take")` | `dict` | Starts recording; returns `{recording: <actor id>}` |
| `stop_take` | `(path: Optional[str] = None)` | `dict` | Stops and returns the take; writes it as JSON when `path` is given; `{frames: 0}` if the recorder sampled fewer than two frames |
| `get_weather` | `()` | `WeatherParameters` | Time of day and rain |
| `set_weather` | `(weather: WeatherParameters)` | `None` | Applies time of day and rain |
| `get_ambient_traffic` | `()` | `dict` | `{vehicles, walkers, vehicles_now, walkers_now}` |
| `set_ambient_traffic` | `(vehicles: Optional[int] = None, walkers: Optional[int] = None)` | `dict` | Sets the target counts and returns `{vehicles, walkers}`; `None` leaves a count unchanged |
| `get_traffic_light_state` | `(heading: float)` | `TrafficLightState` | Signal state for traffic travelling at that yaw (degrees) |
| `get_semantic_classes` | `()` | `List[dict]` | Cached `[{id, name, rgb, isthing}]` from the renderer's class table |

`spawn_actor` raises `unknown_blueprint` for an id the server does not have, `pool_full` when a kind or walker slot is
exhausted, `no_traffic` when the traffic simulation is not running, and `no_walkers` when the pedestrian simulation is
not running. `get_actor` turns `no_such_actor` into `None`; `try_spawn_actor` turns every `ValdradaError` into `None`.
`set_weather` raises `bad_weather` for an unknown `time_of_day`. A slow call raises `TimeoutError`; a dropped connection
raises `ConnectionClosed`. See [Errors](/reference/errors).

`tick()` passes `seconds` as the answer timeout; the call fails with `TimeoutError` if the server does not answer in
time. `last_tick["timing"]` is `{step_ms, sensors: [...], total_ms}`, where each sensor entry carries the group's
`switch`/`rgb_ms`/`labels_ms`/`encode_send_ms` (page) or `render_ms`/`renderer` (renderer client); a failed sensor has
its own entry instead, with `{sensors: [id], type_id, error, outputs, renderer, available, message}`. By default only
`needs_renderer` rows raise; `renderer_timeout`, `renderer_gone`, `renderer_exiting` and `internal` stay in `last_tick`
and log one throttled core warning, and `tick(raise_on_sensor_error=True)` raises them too.

`apply_settings` sends both `synchronous_mode` and `fixed_delta_seconds`; the server also accepts `idle_nap_ms` but
`WorldSettings` does not expose it. In asynchronous mode `tick()` is rejected with `not_synchronous`.

`set_ambient_traffic` counts only background actors. API-spawned vehicles and walkers are never counted or removed.
Defaults when the server builds the world are 620 background vehicles and 520 walkers (`serve.mjs` passes
`pedtarget=520`; the traffic target is the server's default).

`get_traffic_light_state` describes one global 40 s cycle. `state` is `"green"`, `"yellow"` or `"red"`; `time_left` is
the seconds until the next state edge for that approach; `cycle` is 40; `axis` is `"north_south"` or `"east_west"`.
See [TrafficLightState](/reference/python-api/map#valdradatrafficlightstate).

### Takes

`start_take` records the actor's body and the current camera every tick; `stop_take` resamples to 30 fps and returns a
JSON-serialisable dict.

| Key | Type | Meaning |
|---|---|---|
| `version` | `int` | `1` |
| `fps` | `int` | `30` |
| `frames` | `int` | Number of resampled frames |
| `duration` | `float` | `(frames - 1) / fps` seconds |
| `aspect` | `float` | Camera aspect at recording time |
| `name` | `str` | The name passed to `start_take` |
| `mode` | `str` | `"drive"` or `"walk"` |
| `kind` | `str` | Vehicle kind, for a drive take |
| `time` | `str` | Time of day at recording start |
| `source` | `str` | `"api"` |
| `cam` | `List[[float, ...]]` | Per frame: `[x, y, z, qx, qy, qz, qw, fov_y]` |
| `body` | `List[[float, ...]]` | Per frame: `[x, y, z, heading, speed, flags]` |

Positions are the client's internal frame (**x east, y up, z south**), quaternions are camera rotation, `heading` is
radians, and `flags` is the take format's per-frame bit field. The same JSON is read by the page's take replay and by
the offline export; the Python API has no take replayer.

## `valdrada.WorldSettings`

| Name | Type | Default | Meaning |
|---|---|---|---|
| `synchronous_mode` | `bool` | `True` | The world advances only when `World.tick()` is called |
| `fixed_delta_seconds` | `float` | `0.05` | Simulated seconds per tick; the server clamps applied values to 0.001–0.5 |

## `valdrada.WeatherParameters`

| Name | Type | Default | Meaning |
|---|---|---|---|
| `time_of_day` | `str` | `"day"` | One of `"day"`, `"golden"`, `"dusk"`, `"night"`; any other value is rejected with `bad_weather` |
| `rain` | `float` | `0.0` | 0 dry … 1 downpour; clamped to 0–1 |

Class presets, each a ready-made instance:

| Preset | Value |
|---|---|
| `WeatherParameters.Day` | `("day", 0.0)` |
| `WeatherParameters.Golden` | `("golden", 0.0)` |
| `WeatherParameters.Dusk` | `("dusk", 0.0)` |
| `WeatherParameters.Night` | `("night", 0.0)` |
| `WeatherParameters.RainyDay` | `("day", 0.8)` |
| `WeatherParameters.RainyNight` | `("night", 0.8)` |

## `valdrada.ActorBlueprint`

| Name | Type | Meaning |
|---|---|---|
| `id` | `str` | Blueprint id, e.g. `vehicle.taxi2`, `sensor.camera.rgb` |
| `tags` | `List[str]` | Server tags, e.g. `["walker", "pedestrian"]` |
| `attributes` | `dict` (property) | Merged defaults and overrides |
| `has_tag` | `(tag: str) -> bool` | Exact tag membership |
| `has_attribute` | `(name: str) -> bool` | Whether a default exists |
| `get_attribute` | `(name) -> Any` | Override if set, else the default |
| `set_attribute` | `(name, value) -> None` | Stores an override; values are sent as given, with no type conversion |

Only overrides are sent at spawn; attributes left alone take the server's defaults. `set_attribute` also accepts keys
the library does not advertise, such as a walker's `outfit` bit mask.

## `valdrada.BlueprintLibrary`

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `find` | `(id: str)` | `ActorBlueprint` | Exact id; raises `KeyError("no blueprint '<id>'")` locally |
| `filter` | `(pattern: str)` | `BlueprintLibrary` | Blueprints whose id matches the glob **or** whose tag list contains `pattern` as an exact entry |
| `len(lib)` | — | `int` | Number of blueprints |
| `lib[i]` | — | `ActorBlueprint` | Indexed access |
| `iter(lib)` | — | iterator | Blueprint order as the server sent it |

## Blueprint families

| Family | Members | Attributes |
|---|---|---|
| `vehicle.<kind>` | The kinds whose models load from the current fleet; `serve.mjs` logs the count. `taxi`, `taxi2`, `lincoln`, `suv`, `charger`, `mercedes`, `mini`, `van`, `boxtruck`, `police`, `ambulance`, `minibus`, `firetruck` and the newer NYPD/transit/delivery kinds are in the 0.7.1 asset set; a missing model removes its kind | `class`, `width`, `height`, `length`, `color` (`"r,g,b"`), `role_name`, `capacity` |
| `walker.pedestrian.NNNN` | One per loaded walker variant (`0000` upward); with `--pedestrians procedural` the library instead has the single `walker.pedestrian.procedural` | `name`, `gender`, `age`, `build`, `uniform`, `speed`, `role_name` |
| `controller.ai.walker` | Walker route controller | `max_speed` |
| `sensor.camera.rgb`, `.semantic_segmentation`, `.instance_segmentation`, `.depth`, `.bounding_boxes` | The five cameras | See [Sensors](/reference/python-api/sensors#camera-blueprints) |

Vehicle `capacity` is the number of that kind that can exist at once; spawning beyond it fails with `pool_full`.
Vehicle `width`, `height` and `length` are metres; `color` is three 0–255 integers. Walker `speed` is m/s. The walker
`outfit` spawn attribute is a bit mask: 1 coat, 2 hoodie, 4 backpack, 8 bag, 16 phone, 32 umbrella.

Spawn reads only some of these attributes:

| Blueprint | Read at spawn | Informational only |
|---|---|---|
| Vehicle | `color`, `role_name`, `physics` (`"arcade"` enables the play-mode body) | `class`, `width`, `height`, `length`, `capacity`; the body size comes from the loaded fleet kind |
| Walker | `speed`, `outfit`, `role_name`, `physics` | `name`, `gender`, `age`, `build`, `uniform`; the server reports the variant's own name and body |
| Sensor | The camera attributes on [Sensors](/reference/python-api/sensors#camera-attributes) | `role_name` is stored but unused |

## `valdrada.WorldSnapshot`

| Name | Type | Meaning |
|---|---|---|
| `frame` | `int` | Frame the snapshot was taken at |
| `timestamp` | `float` | Simulated seconds |
| `len(snapshot)` | `int` | Number of actors |
| `iter(snapshot)` | iterator of `dict` | Each `{id, type_id, transform, velocity}`; controllers are excluded |
| `find` | `(actor_id: int) -> Optional[dict]` | One actor's entry |

## `valdrada.ActorList`

A `list` subclass returned by `World.get_actors`.

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `filter` | `(pattern: str)` | `ActorList` | Actors whose `type_id` matches the glob, via `fnmatch` |
| `find` | `(actor_id: int)` | `Actor` or `None` | The actor with that id |

## Related

- [Actors](/reference/python-api/actors) for what `spawn_actor` returns.
- [Map](/reference/python-api/map) for `get_map()` queries.
- [Actor track format](/reference/actor-tracks) for the take JSON.
- [Ticks and time](/explanation/tick-and-time) for why synchronous mode is the default.
