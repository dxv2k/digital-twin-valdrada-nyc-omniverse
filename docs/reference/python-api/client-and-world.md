---
title: "Python API: Client and World"
kind: reference
---

# Python API: Client and World

`spatialtwin.Client` opens one TCP connection to the core and gives you a `World`. `World` sends the `world.*`,
`actor.*`, `vehicle.*`, `walker.*`, `walker_ai.*`, `map.*` and `geo.*` calls; a `Sensor` sends `sensor.listen` and
`sensor.stop`. `World` caches the blueprint library, the semantic class table and the latest tick, and returns the
other objects (`Map`, `Actor`, `BlueprintLibrary`, ...). `spatialtwin.RendererInfo` describes the renderer attached to
the core. `spatialtwin.SpatialTwinError` is the exception the server's errors arrive as. The package version is 0.3.0
(`PythonAPI/pyproject.toml`), Python 3.8+, with no required dependencies; numpy is optional and only `to_numpy()`,
`instance_ids()`, `mask()`, `.npy` and `.png` depth saving and `draw_boxes_rgb` need it.

```mermaid
flowchart LR
  S["your script"] --> CL["Client: host, port, timeout, one TCP connection"]
  CL --> W["World: cached per Client, last_tick"]
  W --> A["Actor, Vehicle, Walker, Sensor, Spectator"]
  W --> M["Map, BlueprintLibrary"]
  CL --> I["RendererInfo: read from server.info"]
  CL -- "JSON frames on port 2000" --> CORE["core: server.mjs, bridge.js"]
  CORE -- "render.capture" --> OM["Omniverse renderer"]
```

```python
import spatialtwin

with spatialtwin.Client("127.0.0.1", 2000) as client:
    world = client.get_world()               # waits for the server to finish loading
    print(client.get_server_info()["resolution"])
```

::: tip The module is now `spatialtwin`
The package is `spatialtwin`; `SpatialTwinError` is the exception base class. `import valdrada` still works: the
`valdrada` package imports `spatialtwin`, maps the old submodule names onto it and emits a `DeprecationWarning`.
`ValdradaError` and `BoundlessError` are plain aliases of `SpatialTwinError` and emit no warning. See
[How to migrate to spatialtwin](/how-to/migrate-to-spatialtwin).
:::

## Reference map

| Area | What it covers | Page |
|---|---|---|
| Client and server info | `Client`, versions, readiness, `get_server_info()` keys | this page, [Client](#client) |
| Renderer attach | `Client.get_renderer_info`, `Client.wait_for_renderer`, `RendererInfo` | this page, [Renderer](#renderer) |
| World, time, takes | `World`, `WorldSettings`, `WeatherParameters`, take JSON | this page, [World](#world) |
| Blueprints and spawning | `ActorBlueprint`, `BlueprintLibrary`, spawn attributes | this page, [Blueprints](#blueprints) |
| Actors and control | `Actor`, `Vehicle`, `Walker`, `Spectator`, `WalkerAIController` | [Actors](/reference/python-api/actors) |
| Sensors and data | five cameras, `sensor.radar.uwb`, `Sensor`, `Image` … `ObjectLabel`, `RadarCIR` | [Sensors](/reference/python-api/sensors) |
| Map and buildings | `Map`, `Waypoint`, `Junction`, `TrafficLightState`, `World.get_buildings`, `get_building`, `get_building_at`, `Building`, `BuildingList` | [Map](/reference/python-api/map), [Buildings](/reference/python-api/map#buildings) |
| Geometry and utilities | vectors, transforms, world-to-pixel and COCO/KITTI helpers, PNG | [Utilities](/reference/python-api/utilities) |
| Performance | milliseconds per step on the core and Omniverse | this page, [Performance](#performance) |
| Errors | `SpatialTwinError` and its aliases, `ConnectionClosed`, the `needs_renderer` text, API codes, backend routing | this page, [Errors](#errors); [Errors reference](/reference/errors) |

A `World`, `Map`, `Actor` or `Waypoint` is built by the client from a server answer; their constructors take a
`(world, description)` pair and are not meant to be called from your script. `spatialtwin.transport.Transport` is the
socket layer behind `Client`.

## Client

```python
client = spatialtwin.Client(host="127.0.0.1", port=2000, timeout=120.0, worker_threads=0)  # retries for timeout s
client.host, client.port           # the constructor values
client.set_timeout(120.0)          # default answer timeout of later calls
client.get_client_version()        # "0.3.0"
client.get_server_version()        # "0.1.0" on the core
client.get_server_info()           # api_version, engine, resolution, gpu, fps, frame, renderer, ...
info = client.get_renderer_info()  # RendererInfo: attached or not, what it serves; never waits for a renderer
client.get_renderer_info(name="omniverse", timeout=None)   # the attached renderer of that name, else "none"
info = client.wait_for_renderer(timeout=900.0, name=None, progress=print)   # blocks until one is attached
client.wait_until_ready(timeout=300.0)
world = client.get_world()         # waits for ready, caches one World
client.close()                     # or leave a `with spatialtwin.Client() as client:` block
```

| call | what it does |
|---|---|
| `Client(host="127.0.0.1", port=2000, timeout=120.0, worker_threads=0)` | Opens the TCP connection, retrying once a second until `timeout` s; then raises `ConnectionError` with the last `OSError` as cause. Its text names `host:port` and the two commands that start a server there (`renderer/run_omniverse.py --port P`, or `node core/serve.mjs --port P` for the core alone). After 5 s of retrying it prints one note to `stderr`. `timeout` is also the default answer timeout. `worker_threads` is accepted and ignored. |
| `host`, `port` | Attributes: the constructor values. |
| `set_timeout(seconds) -> None` | Default answer timeout of later calls, as a float. A tick with many sensor groups can need more than 120 s. |
| `get_client_version() -> str` | The installed package version, `"0.3.0"` (`__version__` in `spatialtwin/__init__.py`). |
| `get_server_version() -> str` | The core's constant, `"0.1.0"` (`SERVER_VERSION` in `core/api/server.mjs`), read from `server.status`. Not the package version. |
| `get_server_info() -> dict` | One `server.info` answer; keys below. |
| `get_renderer_info(name=None, timeout=None) -> RendererInfo` | Reads the renderer rows of one `server.info` answer and returns the first row as a typed object; see [Renderer](#renderer). With `name` (case-insensitive) it returns the attached renderer of that name, else a `RendererInfo` named `"none"` whose text says which renderers are attached instead. It never waits for a renderer; `timeout` bounds this one answer (default: the client timeout), and the core queues the request while it is still loading its world. |
| `wait_for_renderer(timeout=900.0, name=None, progress=None) -> RendererInfo` | Polls `server.info` every 0.5 s until a renderer (of that `name`, if given) is attached and returns its `RendererInfo`; see [Renderer](#renderer). Raises `SpatialTwinError('needs_renderer', ...)` after `timeout` s. |
| `wait_until_ready(timeout=300.0) -> dict` | Polls `server.status` every second until `ready` is true, then returns one `server.info` answer; raises `TimeoutError` (`the server did not finish loading within N s`) after the deadline. The core reports ready once its world and API session are built; requests that arrive earlier are queued, not failed. |
| `get_world() -> World` | Calls `wait_until_ready` with `max(client timeout, 300)` s, builds one `World` and returns it; later calls return the same object. |
| `close() -> None` | Closes the socket; calls still waiting fail with `ConnectionClosed`. The client is a context manager and closes on block exit. |

### `get_server_info()` keys

| Key | Type | Meaning |
|---|---|---|
| `api_version` | `str` | Protocol version, `"0.1.0"`; use this for compatibility, not the two version strings above |
| `engine` | `str` | `"valdrada-core"` |
| `map` | `str` | `"NYC"` |
| `frame`, `timestamp` | `int`, `float` | Frame counter and simulated seconds at the answer |
| `synchronous_mode`, `fixed_delta_seconds` | `bool`, `float` | Settings in force; step in seconds |
| `resolution` | `[int, int]` | The core's render size, `[W, H]` (its `--res`) |
| `gpu` | `str` | The attached renderer's name and version (`rendererGpu()` in `core/api/session.mjs`), or `"none: the headless core (sensors need a renderer client)"` with none attached |
| `fps` | `float` | `0`: the core draws no frames |
| `geo_origin` | `{lat: float, lon: float}` | Geodetic origin of the ENU frame |
| `vehicles`, `walker_variants` | `int` | Blueprint kinds and walker bodies the core loaded |
| `renderer` | `list` of renderer rows, or `None` | One row per attached renderer in attach order, `None` when there is none (`get_renderer_info()` reads these rows) |
| `sensors` | `str` | `"need a renderer client"` with none attached, else `"served by the renderer client"` |

A `renderer` row: `{renderer, version, outputs, tier, pending, max_size, gpu}` as the renderer's `render.hello`
announced them (`renderer` is the name as sent, e.g. `"omniverse"`; `outputs` a list; `max_size` `[w, h]` or `null`;
`pending` `null` until its first `render.loaded`; `version` and `gpu` may be `null`).

### Renderer

The core simulates and draws nothing. A separate renderer process (Omniverse) attaches to the address the client uses
and serves the sensors' pixels. A sensor whose output no attached renderer serves fails with `needs_renderer`.

```python
info = client.get_renderer_info()
if not info.attached:
    info = client.wait_for_renderer(timeout=900, progress=print)   # Kit attaches after it has opened the stage
print(info)                      # omniverse valdrada_omni 0.1.0 on NVIDIA GeForce RTX 3090 at 127.0.0.1:2000: serves rgb, semantic, instance, depth, labels, up to 3840x2160
if "semantic" not in info.outputs:
    raise SystemExit("this renderer cannot serve semantic segmentation")
```

`spatialtwin.RendererInfo(name, attached, version=None, gpu=None, outputs=(), max_size=None, tier=None, pending=None, address="", wanted=None, others=())` is a frozen dataclass: fields are read-only, compare by value and hash.

| Field | Type | Meaning |
|---|---|---|
| `name` | `str` | The renderer's name, lower case: `"omniverse"`, or the name a custom client sends (`"unknown"` when it sent none); `"none"` when nothing is attached; `"builtin"` when the server reports a built-in renderer (the Valdrada core never does), in which case `wait_for_renderer(name=...)` fails at once because no renderer process will ever attach |
| `attached` | `bool` | Whether a renderer is attached (and, with `name=`, whether that one is) |
| `version` | `Optional[str]` | Its version string; `None` when not reported |
| `gpu` | `Optional[str]` | Its GPU; `None` when not reported |
| `outputs` | `Tuple[str, ...]` | The planes it serves, from `rgb`, `semantic`, `instance`, `depth`, `labels`; `()` when none is attached. A sensor needing a plane that is not listed fails with `needs_renderer` |
| `max_size` | `Optional[Tuple[int, int]]` | The largest `image_size_x`, `image_size_y` it declares; `None` when not reported. A declaration, not a hard limit: see [Image size](/reference/python-api/sensors#image-size-and-the-backend-limit) |
| `tier` | `Optional[str]` | Its quality tier, e.g. `"high"`; `None` when not reported |
| `pending` | `Optional[int]` | Streaming work it still has queued (`0` = everything loaded); `None` until it has reported once |
| `address` | `str` | `"host:port"` of the core this was read from; `""` on a hand-built instance |
| `wanted` | `Optional[str]` | With `get_renderer_info(name=...)` and no such renderer attached: the lower-cased name asked for; otherwise `None` |
| `others` | `Tuple[str, ...]` | With `wanted`: the names of the renderers that are attached instead, in attach order; otherwise `()` |

`str(info)` is a one-line status:

| State | Text |
|---|---|
| Renderer attached | `omniverse valdrada_omni 0.1.0 on NVIDIA GeForce RTX 3090 at 127.0.0.1:2000: serves rgb, semantic, instance, depth, labels, up to 3840x2160` (the ` on <gpu>` and `, up to WxH` parts are left out when `gpu` or `max_size` is `None`) |
| Nothing attached | `no renderer attached to 127.0.0.1:2000` |
| `name=` asked, others attached | `no 'unreal' renderer attached to 127.0.0.1:2000 (attached: omniverse)` |
| `name=` asked, nothing attached | `no 'unreal' renderer attached to 127.0.0.1:2000 (no renderer is attached)` |

`wait_for_renderer(timeout=900.0, name=None, progress=None)` polls `server.info` every 0.5 s and returns the
`RendererInfo` of the first attached renderer, or of the first one called `name`. The default 15 minutes covers the
Omniverse cold start (9 to 13 minutes from command to attach in three measured runs of the default 24-tile block scene,
`how-to/run-omniverse-renderer`): the renderer opens that stage first and attaches last. With `--stream` the stage opens in
seconds and the tiles load afterwards. `progress`, if given, is called with one status line at
once and then about every 15 s while waiting, e.g.
`waiting for a renderer to attach to 127.0.0.1:2420 (0 s of 900 s)` (`progress=print`); the line adds
`; attached: <names>` when renderers are attached, or `the core was still loading its world`. The first poll also waits
for the world to finish loading.

```mermaid
flowchart TD
  P["server.info"] --> M{"renderer (of name) attached?"}
  M -->|yes| RET["return RendererInfo"]
  M -->|no| B{"name asked and the server has a built-in renderer?"}
  B -->|yes| ERR0["needs_renderer at once"]
  B -->|no| T{"timeout passed?"}
  T -->|no| W["sleep up to 0.5 s"] --> P
  T -->|yes| ERR["needs_renderer, the text depends on name and others, see the table"]
```

| Outcome | Result |
|---|---|
| A renderer (of that `name`) is attached | Returns its `RendererInfo`, at once if it already is |
| `timeout` passes, none attached | `SpatialTwinError('needs_renderer', 'no renderer attached to H:P within N s.')` (`no renderer (wanted 'X') attached ...` with `name`; ` (the core was still loading its world)` appended when the core had not finished loading); the text ends with what to start, see [the `needs_renderer` text](#the-needs-renderer-text) |
| `timeout` passes, `name` asked, others attached | `SpatialTwinError('needs_renderer', "renderer 'X' did not attach to H:P within N s; attached: a, b. See client.get_renderer_info().")` |

The returned info is a snapshot: a renderer that detaches right after the return is not noticed here; the next sensor
call or `world.tick()` raises `needs_renderer`.

## World

```python
world = client.get_world()
world.get_settings()                  # default: synchronous, 0.05 s step
world.apply_settings(spatialtwin.WorldSettings(
    synchronous_mode=True, fixed_delta_seconds=0.05))
world.tick()                          # one fixed step; timing in last_tick
world.wait_until_loaded(timeout=180)  # render until the tiles are in
snap = world.get_snapshot()           # every API actor's transform and velocity
world.spawn_actor(world.get_blueprint_library().find("vehicle.taxi2"), transform)
world.set_weather(spatialtwin.WeatherParameters.Night)
world.set_ambient_traffic(vehicles=620, walkers=520)
```

```mermaid
sequenceDiagram
  participant W as World.tick
  participant T as Transport
  participant C as core
  participant R as Omniverse renderer
  W->>T: world.tick
  T->>C: world.tick, id 7
  C->>R: render.capture for each due sensor group
  R-->>C: planes and labels
  C-->>T: sensor events, then the reply with frame 43
  T-->>W: frame, and World.last_tick keeps the whole answer
```

| call | what it does |
|---|---|
| `get_settings()` / `apply_settings(settings) -> int` | `get_settings()` returns a `WorldSettings`. `apply_settings` writes `synchronous_mode` and `fixed_delta_seconds` and returns the new frame. Synchronous mode (default) advances only on `tick()`; asynchronous mode steps on wall-clock time, at most 0.1 s a frame. The server clamps the step to 0.001–0.5 s. `apply_settings` sends only these two fields; the raw protocol also carries `idle_nap_ms`. |
| `tick(seconds=None, raise_on_sensor_error=False) -> int` | One fixed step; returns the frame. Every listening sensor due on this step that the renderer served has delivered before it returns. `seconds` bounds the answer wait (default: the client timeout). By default raises `SpatialTwinError('needs_renderer')` for a sensor this client listens to whose renderer lacks an output, after the tick's served sensors have delivered. Transient failures (`renderer_timeout`, `renderer_exiting`, `renderer_gone`, `internal`) stay in `last_tick` and log one warning per sensor per 5 s in the core; `raise_on_sensor_error=True` raises them too. `not_synchronous` in asynchronous mode. |
| `wait_until_loaded(timeout=180.0) -> dict` | Renders with time frozen until the streamer's ring and any attached renderer are quiet; the call waits up to `timeout + 30` s for the answer. Returns `{loaded, seconds, tiles, macro}`; on timeout `{loaded: false, seconds}`. The static 24-tile stage on Omniverse reports `pending: 0` once loaded, so it returns as soon as the core's ring is in; in `--stream` mode `pending` counts the tiles still to load. After a fresh teleport with actors drawn and `--park` (the default) it took 17.1 to 45.3 s (the very first place 137.6 s), then 38.3 to 62.3 s for the first capture (`e2e_fix2.log`); before `--park` it took 124 to 214 s. Pass a timeout of minutes. |
| `get_snapshot() -> WorldSnapshot` | `{frame, timestamp, actors[{id, type_id, transform, velocity}]}`; controllers excluded. `find(id)` returns one entry. |
| `get_map() -> Map` | A `Map` over the city loaded around the spectator; see [Map](/reference/python-api/map). |
| `get_spectator() -> Spectator` | Actor id 1: the point the core streams tiles around, and the pose the core renders from when no camera actor exists. |
| `get_blueprint_library() -> BlueprintLibrary` | Reads `world.get_blueprints` on the first call and builds each call's library from those defaults; overrides made through an earlier library are not copied. Within one library, `find` returns the same object, so its `set_attribute` persists. |
| `spawn_actor(blueprint, transform=None, attach_to=None) -> Actor` | Sends the blueprint id, the attributes set on it and the transform; a vehicle or walker is placed on the ground under `transform.location`; a sensor or controller with `attach_to` gets a relative transform. `transform=None` is the identity transform. Only the blueprint's overrides (`set_attribute`) are sent. |
| `try_spawn_actor(blueprint, transform=None, attach_to=None) -> Optional[Actor]` | `spawn_actor` that turns any `SpatialTwinError`, `ConnectionClosed` included, into `None` |
| `get_actors(filter=None) -> ActorList` | `filter` is a glob on `type_id` with `*` as the only wildcard, e.g. `"vehicle.*"`; lists the spectator and the API actors, not the ambient background population |
| `get_actor(actor_id) -> Optional[Actor]` | `None` on any `SpatialTwinError`, not only `no_such_actor` (a dead connection included) |
| `set_weather(weather)` / `get_weather() -> WeatherParameters` | Sets or reads the time-of-day name and the rain value. Omniverse switches its lighting preset on the name; the rain value is passed on and no rain is drawn. |
| `set_ambient_traffic(vehicles=None, walkers=None) -> dict` / `get_ambient_traffic() -> dict` | Sets the background population the core keeps around the spectator; defaults 620 vehicles and 520 walkers, `0` empties the streets. API actors are never counted or removed. `set_ambient_traffic` returns `{vehicles, walkers}`, the target counts now in force (`None` leaves a count unchanged); `get_ambient_traffic` returns the targets plus `vehicles_now` and `walkers_now`, the ambient actors currently alive. |
| `get_traffic_light_state(heading) -> TrafficLightState` | Signal state at `traffic.time` for traffic travelling at that yaw in degrees; one 40 s cycle. The renderer does not draw lit signal lenses; the answer comes from the traffic model. |
| `get_semantic_classes() -> List[dict]` | Cached `[{id, name, rgb, isthing}]` from `renderer/semantic_classes.json`: 37 classes |
| `start_take(actor, name="api_take") -> dict` | Starts recording a vehicle or walker and the view every tick; returns `{recording: <actor id>}`; `wrong_actor_type` for any other actor |
| `stop_take(path=None) -> dict` | Stops, resamples to 30 fps and returns the take (see [Take format](#take-format)); also writes it as JSON to `path` when given. Returns `{frames: 0}` when fewer than two frames were sampled; `no_take` when nothing is recording |
| `get_buildings(filter=None, near=None, radius=None, *, use=None, landuse=None, bldgclass=None, name=None, address=None, tile=None, limit=None, footprint=False) -> BuildingList` | Buildings of the compiled city that pass every filter given; nearest first with `near`. Answered by the core from a data file: no renderer, no sensor, no streamed tile. Every parameter is on [Map: Buildings](/reference/python-api/map#buildings). |
| `get_building(building_id) -> Optional[Building]` | One `Building` by id (`"1_-5:39"`), or `None` for a well-formed id that is not in the city; a malformed id raises `bad_request`. |
| `get_building_at(location) -> Optional[Building]` | The `Building` whose footprint holds the `x`, `y` of `location`, or `None`. |
| `last_tick` | Attribute: `None` until the first `tick()`, then the whole answer of the latest one; see [Tick diagnostics](#tick-diagnostics). `repr(world)` is `World(NYC)` |

### Tick diagnostics

`world.last_tick` is the whole answer of the most recent tick: `frame`, `timestamp` and `timing`.

| Key | Meaning |
|---|---|
| `frame`, `timestamp` | The frame `tick()` returned and the simulated seconds |
| `timing.step_ms`, `timing.total_ms` | Milliseconds for the simulation step, and for the whole tick with its sensor captures |
| `timing.sensors` | A list, `[]` when no sensor was due: one row per captured sensor group and one row per failed sensor |
| served group row | `sensors` (the group's sensor ids), `switch` (`true` when the group is not the primary camera's); **Omniverse**: `render_ms` (the core's wall clock around the `render.capture` request), `renderer` (the renderer's own timing block), `total_ms`, and `unserved` (outputs asked for and not served) when the group was served in part |
| failed sensor row | `sensors` (`[id]`), `type_id`, `error`, `outputs` (the missing ones), `renderer` (the chosen renderer's name, or `null`), `available` (what it serves, `[]` when none is attached), `message` |

Sensor data carries no timing: `Image`, `DepthImage` and the other `SensorData` classes have no timing attribute, and
`last_tick` is the only place these numbers appear. The `renderer` block is whatever the renderer sent, so its keys
depend on the client; the core adds `ground_ms` and `ground_px` when it fills the ground classes of a semantic plane.

| Backend | Keys of `renderer` |
|---|---|
| **Omniverse** | `step_ms`, `read_ms`, `read_ms_by`, `convert_ms`, `total_ms`, `subframes`, `first`, `renders`, `cut`, `warm_frames`, `warm_steps`, `burst`, `render_mode`, per-plane `*_ms`, the exposure block (`exposure_ev`, `exposure_camera_ev`, ...), `tiled`/`tiles`/`tile_size` for a capture tiled above 4096 px, and for `render_mode="pathtrace"` the path-tracer block: `spp` (requested), `spp_rendered` (whole 32-sample frames), `spp_per_frame`, `pt_frames`, `denoise`, `pt_ms` |

A field appears only when the output that produces it was asked for. The complete list is in
[Diagnostics and timing](/features/diagnostics-and-timing#the-renderer-s-timing-block).

Only this client's listening sensors are checked, so another client's sensor cannot fail the tick. In asynchronous
mode there is no `tick()` to raise: every failure is logged and retried after `max(sensor_tick, 1)` seconds.

### Settings and weather attributes

| Object | Fields | Values |
|---|---|---|
| `WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)` | `synchronous_mode: bool`, `fixed_delta_seconds: float` | Synchronous advances only on `tick()`; the step is clamped to 0.001–0.5 s; `repr` is `WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)` |
| `WeatherParameters(time_of_day="day", rain=0.0)` | `time_of_day: str`, `rain: float` | `"day"`, `"golden"`, `"dusk"`, `"night"`; rain is cast with `float()` and clamped to 0–1 by the server; any other time raises `bad_weather` |

| Preset | `time_of_day`, `rain` |
|---|---|
| `WeatherParameters.Day` | `"day"`, `0.0` |
| `WeatherParameters.Golden` | `"golden"`, `0.0` |
| `WeatherParameters.Dusk` | `"dusk"`, `0.0` |
| `WeatherParameters.Night` | `"night"`, `0.0` |
| `WeatherParameters.RainyDay` | `"day"`, `0.8` |
| `WeatherParameters.RainyNight` | `"night"`, `0.8` |

### Take format

`start_take` records the camera and the actor body each tick; `stop_take` resamples the samples to 30 fps
(`TakeRecorder.finish` in `sim/game/control.js`) and returns the take.

| Key | Value |
|---|---|
| `version`, `fps` | `1`, `30` |
| `frames`, `duration` | Frame count and `(frames - 1) / fps` seconds |
| `aspect`, `name`, `mode`, `kind`, `time`, `source` | Camera aspect; the `start_take` name; `"drive"` or `"walk"`; vehicle kind; time of day; `"api"` |
| `cam` | Per frame `[x, y, z, qx, qy, qz, qw, fov_y]` |
| `body` | Per frame `[x, y, z, heading, speed, flags]` |

Positions are in the renderer's tile frame (x east, y up, z south, metres, the same frame as the actor-track file), not the API's ENU
frame; quaternions are camera rotation; `heading` is
radians. The Python package returns the take and writes it to `path` on request; it has no replay function. See
[Actor track format](/reference/actor-tracks).

### `spatialtwin.WorldSnapshot`

Returned by `World.get_snapshot()`.

| Name | Type | Meaning |
|---|---|---|
| `frame` | `int` | Frame the snapshot was taken at |
| `timestamp` | `float` | Simulated seconds |
| `len(snapshot)` | `int` | Number of actors |
| `iter(snapshot)` | iterator of `dict` | Each `{id, type_id, transform, velocity}`; controllers are excluded |
| `find(actor_id)` | `Optional[dict]` | One actor's entry, or `None` |

### `spatialtwin.ActorList`

A `list` subclass returned by `World.get_actors()`.

| Name | Returns | Meaning |
|---|---|---|
| `filter(pattern)` | `ActorList` | Actors whose `type_id` matches the glob, via `fnmatch` |
| `find(actor_id)` | `Actor` or `None` | The actor with that id |

## Blueprints

```python
lib = world.get_blueprint_library()
cab = lib.find("vehicle.taxi2")             # exact id; KeyError("no blueprint '...'") locally
vehicles = lib.filter("vehicle.*")          # id glob, or an exact tag
cab.set_attribute("color", "220,40,40")     # only overrides are sent at spawn
cab.set_attribute("role_name", "hero")      # a body with collisions instead of the lane follower
world.spawn_actor(cab, transform)
```

| call | what it does |
|---|---|
| `find(id)` | Exact id; raises `KeyError` locally when the library has no such blueprint |
| `filter(pattern)` | Blueprints whose id matches the glob **or** whose tag list contains `pattern` as an exact entry |
| `len(lib)`, `lib[i]`, iteration | Count, indexed access and server order |
| `bp.has_tag(tag)`, `bp.has_attribute(name)` | Exact tag membership and whether a default exists |
| `bp.id`, `bp.tags` | The blueprint id and its tag list: `vehicle` plus `car`, `truck` or `bus`; `walker`, `pedestrian`, the age and the gender; `controller`, `walker`; `sensor`, `camera` |
| `bp.get_attribute(name)`, `bp.set_attribute(name, value)` | Override if set, else the default (`None` when there is neither); values are sent as given, with no type conversion |
| `bp.attributes` | Merged defaults and overrides |

| Family | Members | Attributes |
|---|---|---|
| `vehicle.<kind>` | The kinds the core's traffic pools hold; `get_server_info()["vehicles"]` counts them. The core of this checkout lists 23: `taxi`, `taxi2` (the current TLC cab), `lincoln`, `suv`, `charger`, `mercedes`, `mini`, `van`, `boxtruck`, `police`, `ambulance`, `minibus`, `firetruck`, `mtaxd60`, `mtalfsa`, `mtalfsal`, `mtaxd40`, `mtalfs`, `taxinv200`, `nypd`, `stepvan`, `cargovan`, `boxtruck26`; a kind whose model is missing is absent | `class`, `width`, `height`, `length` (m), `color` (`"r,g,b"`), `role_name`, `capacity` (moving instances the pool stores; beyond it `pool_full`) |
| `walker.pedestrian.0000` … `0085` | 37 outfits (`0000`–`0036`) and 49 Rocketbox bodies (`0037`–`0085`, MIT), 86 in all; `--pedestrians procedural` replaces them with the single `walker.pedestrian.procedural` | `name`, `gender`, `age`, `build`, `uniform`, `speed` (m/s, default 1.3), `role_name`; `outfit` (bit mask: 1 coat, 2 hoodie, 4 backpack, 8 bag, 16 phone, 32 umbrella) has no blueprint default; the spawn reads it when set and uses 1 otherwise |
| `controller.ai.walker` | Walker route controller | `max_speed` (m/s, default 1.4) |
| `sensor.camera.*` | `.rgb`, `.semantic_segmentation`, `.instance_segmentation`, `.depth`, `.bounding_boxes` | See [Sensors](/reference/python-api/sensors#camera-attributes) |
| `sensor.radar.uwb` | UWB radar | See [UWB radar](/reference/uwb-radar#sensor-radar-uwb) |
| `static.patient` | Chest with breathing and heartbeat motion | See [UWB radar](/reference/uwb-radar#static-patient) |

At spawn the server reads `color`, `role_name` and `physics` (`"arcade"` for a body with collisions) on a vehicle;
`speed`, `outfit`, `role_name` and `physics` on a walker; and the camera attributes on a sensor. The remaining
attributes are informational. The photoreal outfits contain MetaHuman-derived components and may not be used to build
a dataset or train or test AI models; see [Licensing and data](/reference/licensing-and-data).

## Performance

Milliseconds per `world.tick` under the listed conditions; each row's scene, capture set and quality settings are in
[Measurements](/reference/measurements).

| Backend | Condition | Measured |
|---|---|---|
| Omniverse, M0 | RTX 3090, 24 tiles, 1280×720 rgb + depth + semantic, renderer-labelled ground | p50 176 ms / p95 221 ms; with core ground fill 1,276 / 2,806 ms |
| Omniverse, M1 | 634 live vehicles, frustum cull on | p50 216 ms / p95 334 ms |
| Omniverse, walkers | 150 ambient + one API walker | p50 184.2 ms / p95 185.8 ms |
| Omniverse, S1 capture loop | spike stage, one product after warm-up | p50 123.9 ms / p95 131.1 ms |

Rules of thumb:

- The first RGB camera is the primary view: its image is the step's own frame.
- Every further camera pose costs one more rendered frame per tick. Co-locate cameras.
- An `instance_segmentation` or `bounding_boxes` camera adds the instance and labels passes to the capture: +102.7 ms p95 on the capture total in the final `check_m2.py` run (`docs/reports/README_M2.md`; baseline p95 123.6 ms, 226.3 ms with instance). Give such a camera a `sensor_tick` of several ticks to run it less often than the simulation steps.

## Errors

### `spatialtwin.SpatialTwinError`

`SpatialTwinError(code, message, address=None)` is a `RuntimeError`: the error the simulator reports, `code` being a short machine-readable tag.

| Member | Meaning |
|---|---|
| `code` | The tag: `needs_renderer`, `no_such_actor`, `bad_request`, ... (see [Errors](/reference/errors)) |
| `message` | The message as given, with any `needs_renderer` help text already appended (`str(error)` is `"<code>: " + message`) |
| `str(error)` | `"<code>: <message>"` |
| `address` (constructor argument) | `(host, port)` of the failed connection: not stored on the error; with `code="needs_renderer"` it makes the constructor append the help below. The client passes it for every error the server answers |
| `ValdradaError`, `BoundlessError` | The former class names: the same object as `SpatialTwinError` (`ValdradaError is SpatialTwinError`), kept for older scripts; `except ValdradaError` still catches |
| `ConnectionClosed(message="the connection to the simulator closed")` | A subclass with `code == "connection_closed"`: raised by any call after the socket dies, and for calls pending when it does |
| pickling | `pickle`, `copy` and `multiprocessing` rebuild the error with the same `code`, `message` and text without appending the help a second time |

#### The `needs_renderer` text

A `needs_renderer` error raised for a connection (the client passes its `(host, port)` as `address`) says what to do next, unless its message already mentions `get_renderer_info`:

| Situation (the message) | What `str(error)` ends with |
|---|---|
| No renderer is attached (the message contains `no renderer` or `needs a renderer client`) | `No renderer is attached to the core at host:port.` and the start line for the Omniverse launcher `run_omniverse.py --attach --port P` (for a non-local `host` it says to run it on that machine itself), then `client.wait_for_renderer(timeout=900); client.get_renderer_info() shows what it serves.` Local hosts are `127.0.0.1`, `localhost`, `::1`, `0.0.0.0` |
| A renderer is attached and lacks an output | `What the attached renderer serves: client.get_renderer_info().outputs.` |
| `address` is `None`, or any other `code` | Nothing appended |

`spatialtwin.transport.no_renderer_help(host, port) -> str` returns the first text.

### Exceptions and codes

| Exception or code | Raised by | Meaning |
|---|---|---|
| `ConnectionError` | `Client(...)` | No server answered within the constructor timeout; the last `OSError` is the cause |
| `TimeoutError` | Any call, `wait_until_ready` | No answer within the call's timeout, or the readiness deadline passed |
| `ConnectionClosed` (`connection_closed`) | Any call after the socket dies | Pending calls receive it; the connection is not reusable |
| `ValueError` | Any call, before sending | A non-finite float (`NaN`, `Infinity`) anywhere in the request, named in the message (`world.set_weather: params.rain is not a finite float (nan); ...`); nothing is sent and `try_spawn_actor` does not swallow it |
| `KeyError` | `BlueprintLibrary.find` | No blueprint with that id: `"no blueprint '<id>'"`, raised locally |
| `needs_renderer` | `Sensor.listen()`, `wait_for_renderer()`, `tick()` | `listen`: the core has no renderer attached. `wait_for_renderer`: none attached in time. `tick`: a listening sensor needs outputs its group's renderer does not serve, or its renderer detached while it listened |
| `unknown_blueprint`, `pool_full`, `no_traffic`, `no_walkers` | `spawn_actor` | Unknown id, exhausted kind or walker slot, traffic simulation off, pedestrian simulation off |
| `bad_weather` | `set_weather` | `time_of_day` is not `day`, `golden`, `dusk` or `night` |
| `bad_request` | `get_building`, `get_buildings` | A malformed id, an unknown or ill-typed parameter; see [Map: Buildings](/reference/python-api/map#building-errors) |
| `not_synchronous`, `no_take` | `tick()`, `stop_take()` | Tick in asynchronous mode; stop with no recording in progress |

Every API code and its backend routing is in [Errors](/reference/errors) and
[API on the core and the Omniverse renderer](/reference/api-per-backend).
