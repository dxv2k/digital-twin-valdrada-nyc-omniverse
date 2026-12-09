---
title: "Python API: Client and World"
kind: reference
---

# Python API: Client and World

`spatialtwin.Client` and `spatialtwin.World`: connect to a running server, own simulated time, and read or change the city.
The package is 0.3.0, pure Python 3.8+; numpy is optional and only `to_numpy()`, `instance_ids()`, `mask()`, `.npy` and
`.png` depth and `draw_boxes_rgb` need it.

::: tip The module is now `spatialtwin`
Since 0.3.0 the Python package is `spatialtwin` and `SpatialTwinError` is the exception base class; `import valdrada`
and `ValdradaError` still work as aliases and warn once. See
[How to migrate to spatialtwin](/how-to/migrate-to-spatialtwin).
:::

## Reference map

| Area | What it covers | Page |
|---|---|---|
| Client and server info | `Client`, versions, readiness, `get_server_info()` keys | this page, [Client](#client) |
| World, time, takes | `World`, `WorldSettings`, `WeatherParameters`, take JSON | this page, [World](#world) |
| Blueprints and spawning | `ActorBlueprint`, `BlueprintLibrary`, spawn attributes | this page, [Blueprints](#blueprints) |
| Actors and control | `Actor`, `Vehicle`, `Walker`, `Spectator`, `WalkerAIController` | [Actors](/reference/python-api/actors) |
| Sensors and data | five cameras, `Sensor`, `Image` … `ObjectLabel` | [Sensors](/reference/python-api/sensors) |
| Map | `Map`, `Waypoint`, `Junction`, `TrafficLightState` | [Map](/reference/python-api/map) |
| Geometry and utilities | vectors, transforms, projection, COCO/KITTI, PNG | [Utilities](/reference/python-api/utilities) |
| Performance | milliseconds per step on the browser, UE5 and Omniverse | this page, [Performance](#performance) |
| Errors | exception classes, API codes, backend routing | this page, [Errors](#errors); [Errors reference](/reference/errors) |

![Your script, the Client, the cached World, and the objects and renderer branch below it](/diagrams/apiref-client-world.svg)

*One client owns one cached world. Every listening sensor due on a tick has delivered before `tick()` returns; only
capture branches to the renderer chosen for the sensor group.*

```python
import spatialtwin

with spatialtwin.Client("127.0.0.1", 2000) as client:
    world = client.get_world()               # waits for the server to boot
    print(client.get_server_info()["resolution"])
```

## Client

```python
client = spatialtwin.Client(host="127.0.0.1", port=2000, timeout=120.0)  # retries for timeout s
client.set_timeout(120.0)          # default answer timeout of later calls
client.get_client_version()        # "0.3.0"
client.get_server_version()        # "0.6.1" on the page, "0.1.0" on the headless core
client.get_server_info()           # api_version, engine, resolution, gpu, fps, frame, ...
client.wait_until_ready(timeout=300)
world = client.get_world()         # waits for ready, caches one World
client.close()                     # or leave a `with spatialtwin.Client() as client:` block
```

| call | what it does |
|---|---|
| `Client(host="127.0.0.1", port=2000, timeout=120.0, worker_threads=0)` | Retries the TCP connect once a second until `timeout` s, then raises `ConnectionError` with the last `OSError` as cause. `worker_threads` is accepted for CARLA-shaped call sites and ignored. |
| `set_timeout(seconds)` | Default answer timeout of later calls. A tick with many sensor groups can need more than 120 s. |
| `get_client_version()` | Installed package version, `"0.3.0"`. |
| `get_server_version()` | The host's own constant: `"0.6.1"` in `server/main.js`, `"0.1.0"` in `core/api/server.mjs`. Not the release version. |
| `get_server_info()` | One `server.info` answer; keys below. |
| `wait_until_ready(timeout=300.0)` | Polls `server.status` every second, then returns `server.info`; raises `TimeoutError` after the deadline. The first start compiles shaders: 1–2 minutes. |
| `get_world()` | Waits up to `max(client timeout, 300)` s, caches and returns one `World`. |
| `close()` | Closes the socket; pending calls fail with `ConnectionClosed`. The client is a context manager and closes on block exit. |

`host` and `port` remain attributes of the constructor values.

### `get_server_info()` keys

| Key | Type | Meaning |
|---|---|---|
| `api_version` | `str` | Protocol version, `"0.1.0"`; use this for compatibility, not the two version strings above |
| `engine` | `str` | `"valdrada"` on the page-backed Electron server, `"valdrada-core"` on the headless core |
| `map` | `str` | `"NYC"` |
| `frame`, `timestamp` | `int`, `float` | Frame counter and simulated seconds at the answer |
| `synchronous_mode`, `fixed_delta_seconds` | `bool`, `float` | Settings in force; step in seconds |
| `resolution` | `[int, int]` | Server render size, `[W, H]` |
| `gpu`, `fps` | `str`, `float` | Renderer string and the page's measured frame rate; the headless core reports that there is no GPU |
| `geo_origin` | `{lat: float, lon: float}` | Geodetic origin of the ENU frame |
| `vehicles`, `walker_variants` | `int` | Blueprint kinds and walker bodies the server loaded |
| `renderer`, `sensors` | `dict`/`list` or `None`, `str` | Headless core only: attached renderers and whether sensor data is served; the page has no `renderer` key |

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

| call | what it does |
|---|---|
| `get_settings()` / `apply_settings(settings) -> int` | Reads or writes `synchronous_mode` and `fixed_delta_seconds`; returns the new frame. Synchronous mode (default) advances only on `tick()`; asynchronous mode free-runs on real time. The server clamps the step to 0.001–0.5 s. |
| `tick(seconds=None, raise_on_sensor_error=False) -> int` | One fixed step; returns the frame. Every listening sensor due on this step has delivered before it returns. `seconds` bounds the answer wait (default: the client timeout). By default raises `SpatialTwinError('needs_renderer')` for a sensor **this client** listens to whose renderer lacks an output, after the tick's served sensors have delivered. Transient failures (`renderer_timeout`, `renderer_exiting`, `renderer_gone`, `internal`) stay in `last_tick` and log one throttled warning; `raise_on_sensor_error=True` raises them too. `not_synchronous` in asynchronous mode. |
| `wait_until_loaded(timeout=180) -> dict` | Renders with time frozen until the streamer's ring and any attached renderer are quiet. Returns `{loaded, seconds, tiles, macro}`; on timeout `{loaded: false, seconds}`. **Omniverse** answers `pending: 0` for the static 24-tile stage, so it returns as soon as the core's ring is in. |
| `get_snapshot() -> WorldSnapshot` | `{frame, timestamp, actors[{id, type_id, transform, velocity}]}`; controllers excluded. `find(id)` returns one entry. |
| `get_map() -> Map` | A `Map` over the city loaded around the spectator; see [Map](/reference/python-api/map). |
| `get_spectator() -> Spectator` | Actor id 1: the streaming centre and the window's view when no camera is attached. |
| `get_blueprint_library() -> BlueprintLibrary` | Built on first call from the server, then fresh copies on each call; overrides made through an earlier library are not copied. Within one library, `find` returns the same object, so its `set_attribute` persists. |
| `spawn_actor(blueprint, transform=None, attach_to=None) -> Actor` / `try_spawn_actor(...)` | Places an actor. Vehicles and walkers snap to the ground under `transform.location`; a sensor or controller with `attach_to` uses a relative transform. `try_spawn_actor` turns any `SpatialTwinError`, `ConnectionClosed` included, into `None`. |
| `get_actors(filter=None) -> ActorList` / `get_actor(id)` | `filter` is a glob on `type_id` with `*` as the only wildcard, e.g. `"vehicle.*"`; `get_actor` returns `None` on any `SpatialTwinError`, not only `no_such_actor` (a dead connection included). |
| `set_weather(weather)` / `get_weather() -> WeatherParameters` | Time of day and rain. The page draws rain; **UE5** and **Omniverse** parse it and leave the streets dry. |
| `set_ambient_traffic(vehicles=None, walkers=None) -> dict` / `get_ambient_traffic() -> dict` | Background population kept around the spectator; defaults 620 vehicles and 520 walkers, `0` empties the streets. API actors are never counted or removed. `set_ambient_traffic` returns `{vehicles, walkers}`, the target counts now in force (`None` leaves a count unchanged); `get_ambient_traffic` returns the targets plus `vehicles_now` and `walkers_now`, the ambient actors currently alive. |
| `get_traffic_light_state(heading) -> TrafficLightState` | Signal state for traffic travelling at that yaw in degrees; one 40 s cycle. Lenses are unlit in **UE5** and **Omniverse**; the query is simulation data. |
| `get_semantic_classes() -> List[dict]` | Cached `[{id, name, rgb, isthing}]`, a 37-class Cityscapes-compatible table. |
| `start_take(actor, name="api_take") -> dict` / `stop_take(path=None) -> dict` | Records a vehicle or walker and the view every tick, resampled to 30 fps. `stop_take` returns the take and writes it as JSON to `path`; it returns `{frames: 0}` when fewer than two frames were sampled. |

### Tick diagnostics

`world.last_tick` is the whole answer of the most recent tick: `frame`, `timestamp` and `timing`.

| Key | Meaning |
|---|---|
| `timing.step_ms`, `timing.total_ms` | The simulation step and the whole tick |
| `timing.sensors[]`, served group | **browser**: `switch`/`switch_ms`, `rgb_ms`, `labels_ms`, `encode_send_ms`; **UE5** and **Omniverse**: `render_ms` and `renderer` with the client's own block |
| `timing.sensors[]`, failed sensor | `sensors` (`[id]`), `type_id`, `error`, `outputs`, `renderer` (or `null`), `available`, `message` |

Only this client's listening sensors are checked, so another client's sensor cannot fail the tick. In asynchronous
mode there is no `tick()` to raise: every failure is logged and retried after `sensor_tick`, or after 1 s when that is 0.

### Settings and weather attributes

| Object | Fields | Values |
|---|---|---|
| `WorldSettings` | `synchronous_mode: bool = True`, `fixed_delta_seconds: float = 0.05` | Synchronous advances only on `tick()`; the step is clamped to 0.001–0.5 s |
| `WeatherParameters` | `time_of_day: str = "day"`, `rain: float = 0.0` | `"day"`, `"golden"`, `"dusk"`, `"night"`; rain is clamped to 0–1; any other time raises `bad_weather` |

Presets are ready-made instances: `WeatherParameters.Day` (`"day", 0.0`), `.Golden`, `.Dusk`, `.Night`,
`.RainyDay` (`"day", 0.8`), `.RainyNight` (`"night", 0.8`).

### Take format

`start_take` records the actor's body and the current camera each tick; `stop_take` resamples to 30 fps.

| Key | Value |
|---|---|
| `version`, `fps` | `1`, `30` |
| `frames`, `duration` | Frame count and `(frames - 1) / fps` seconds |
| `aspect`, `name`, `mode`, `kind`, `time`, `source` | Camera aspect; the `start_take` name; `"drive"` or `"walk"`; vehicle kind; time of day; `"api"` |
| `cam` | Per frame `[x, y, z, qx, qy, qz, qw, fov_y]` |
| `body` | Per frame `[x, y, z, heading, speed, flags]` |

Positions use the client's internal frame (**x east, y up, z south**); quaternions are camera rotation; `heading` is
radians. The same JSON is replayed by `tools/ad/record.mjs` and the offline export; the Python API has no replayer.
See [Actor track format](/reference/actor-tracks).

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
cab.set_attribute("role_name", "hero")      # play-mode body: arcade physics
world.spawn_actor(cab, transform)
```

| call | what it does |
|---|---|
| `find(id)` | Exact id; raises `KeyError` locally when the library has no such blueprint |
| `filter(pattern)` | Blueprints whose id matches the glob **or** whose tag list contains `pattern` as an exact entry |
| `len(lib)`, `lib[i]`, iteration | Count, indexed access and server order |
| `bp.has_tag(tag)`, `bp.has_attribute(name)` | Exact tag membership and whether a default exists |
| `bp.get_attribute(name)`, `bp.set_attribute(name, value)` | Override if set, else the default; values are sent as given, with no type conversion |
| `bp.attributes` | Merged defaults and overrides |

| Family | Members | Attributes |
|---|---|---|
| `vehicle.<kind>` | The loaded NYC fleet, 33 kinds in the 0.2.1 asset shelf: `taxi`, `taxi2` (the current TLC cab), `lincoln`, `suv`, `charger`, `impala`, `mercedes`, `mini`, `van`, `boxtruck`, `police`, `ambulance`, `minibus`, `firetruck`, `model3`, `auditt`, `mustang`, plus 16 NYPD, transit and delivery kinds; a kind whose model is missing is absent | `class`, `width`, `height`, `length` (m), `color` (`"r,g,b"`), `role_name`, `capacity` (how many can exist at once; beyond it `pool_full`) |
| `walker.pedestrian.0000` … `0085` | 37 outfits (`0000`–`0036`) and 49 Rocketbox bodies (`0037`–`0085`, MIT); `--pedestrians procedural` replaces them with the single `walker.pedestrian.procedural` | `name`, `gender`, `age`, `build`, `uniform`, `speed` (m/s), `outfit` (bit mask: 1 coat, 2 hoodie, 4 backpack, 8 bag, 16 phone, 32 umbrella) |
| `controller.ai.walker` | Walker route controller | `max_speed` (m/s, default 1.4) |
| `sensor.camera.*` | `.rgb`, `.semantic_segmentation`, `.instance_segmentation`, `.depth`, `.bounding_boxes` | See [Sensors](/reference/python-api/sensors#camera-attributes) |

At spawn the server reads `color`, `role_name` and `physics` (`"arcade"` for the play-mode body) on a vehicle;
`speed`, `outfit`, `role_name` and `physics` on a walker; and the camera attributes on a sensor. The remaining
attributes are informational. The photoreal outfits contain MetaHuman-derived components and may not be used to build
a dataset or train or test AI models; see [Licensing and data](/reference/licensing-and-data).

## Performance

Browser numbers: release build on Windows 11, NVIDIA RTX 3060 Laptop GPU (Direct3D 11 through ANGLE), W 120th St &
Amsterdam Ave, 1280 × 720, synchronous mode, fixed step 0.05 s. `PythonAPI/examples/benchmark.py` runs 60 ticks after
5 warm-up ticks; these are the second of two consecutive runs. Milliseconds per step, not p50/p95.

| Sensor configuration | ms / step | × real time |
|---|---:|---:|
| none | 54 | 0.93 |
| RGB | 67 | 0.75 |
| depth | 90 | 0.56 |
| RGB + semantic + instance, one pose | 152 | 0.33 |
| RGB + semantic + instance, amodal boxes for 8 objects | 219 | 0.23 |
| RGB + semantic + instance, plus a vehicle-mounted RGB camera | 201 | 0.25 |

The same API on the other renderers, measured under their own conditions:

| Backend | Condition | Measured |
|---|---|---|
| Unreal Engine 5 | RTX 6000 Ada, release 0.6.2, 1280×720 RGB + depth, `--quality low` | first tick 2.4–2.5 s, following ticks 0.14–0.26 s |
| Omniverse, M0 | RTX 3090, 24 tiles, 1280×720 rgb + depth + semantic, renderer-labelled ground | p50 176 ms / p95 221 ms; with core ground fill 1,276 / 2,806 ms |
| Omniverse, M1 | 634 live vehicles, frustum cull on | p50 216 ms / p95 334 ms |
| Omniverse, walkers | 150 ambient + one API walker | p50 184.2 ms / p95 185.8 ms |
| Omniverse, S1 capture loop | spike stage, one product after warm-up | p50 123.9 ms / p95 131.1 ms |

The rows are not like-for-like: different GPUs, scenes, quality settings and capture sets. Full conditions and the
ground-fill scaling are in [Measurements](/reference/measurements).

Rules of thumb:

- The first RGB camera is the **primary** view: its image is the tick's own frame and the window shows it.
- Every further camera pose costs one more rendered frame per tick. Co-locate cameras.
- Label cameras cost their passes; use `sensor_tick` to run them less often than the simulation steps.
- `server --quality medium` renders cheaper frames in the browser build.
- **Omniverse** pays a full frustum re-cull on a pose switch (about 5 s measured); keep one pose per tick.

## Errors

| Exception or code | Raised by | Meaning |
|---|---|---|
| `ConnectionError` | `Client(...)` | No server answered within the constructor timeout; the last `OSError` is the cause |
| `TimeoutError` | Any call, `wait_until_ready` | No answer within the call's timeout, or the readiness deadline passed |
| `ConnectionClosed` (`connection_closed`) | Any call after the socket dies | Pending calls receive it; the connection is not reusable |
| `ValueError` | Any call, before sending | A non-finite float (`NaN`, `Infinity`) anywhere in the request, named in the message; nothing is sent and `try_spawn_actor` does not swallow it |
| `KeyError` | `BlueprintLibrary.find` | No blueprint with that id: `"no blueprint '<id>'"`, raised locally |
| `needs_renderer` | `tick()`, `Sensor.listen()` | A listening sensor needs outputs its group's renderer does not serve, or the core has no renderer |
| `unknown_blueprint`, `pool_full`, `no_traffic`, `no_walkers` | `spawn_actor` | Unknown id, exhausted kind or walker slot, traffic simulation off, pedestrian simulation off |
| `bad_weather` | `set_weather` | `time_of_day` is not `day`, `golden`, `dusk` or `night` |
| `not_synchronous`, `no_take` | `tick()`, `stop_take()` | Tick in asynchronous mode; stop with no recording in progress |

Every API code and its backend routing is in [Errors](/reference/errors) and
[API behaviour per backend](/reference/api-per-backend).
