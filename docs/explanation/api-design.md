---
title: "The Python API: design and call flows"
kind: explanation
---

# The Python API: design and call flows

The `spatialtwin` package (`PythonAPI/spatialtwin`) turns each method call into one JSON request on a TCP connection to the core. The core runs `sim/api/bridge.js` to answer it, and for camera sensors it sends `render.capture` to the attached renderer and forwards the pixels back to your callback. The names (`Client`, `World`, `spawn_actor`, `Sensor.listen`, `world.tick`) follow CARLA's Python API; the package, the wire protocol and the server are separate code.

```mermaid
flowchart LR
  S["your script<br/>import spatialtwin"]
  P["PythonAPI/spatialtwin<br/>transport.py + reader thread"]
  SV["core/api/server.mjs<br/>frames, ids, ready queue"]
  SS["core/api/session.mjs<br/>loads sim/api/bridge.js"]
  SIM["sim/ + core/sim/<br/>traffic, walkers, signals"]
  H["core/api/render.mjs<br/>renderer hub"]
  K["renderer<br/>renderer kit_host.py"]
  S --> P
  P -- "JSON + blobs over TCP :2000" --> SV
  SV --> SS
  SS --> SIM
  SS --> H
  H -- "render.state, render.capture" --> K
  K -- "render.hello, render.loaded, render.result" --> H
```

## What each layer does

| Layer | Files | Does |
|---|---|---|
| Package | `client.py`, `world.py`, `actors.py`, `sensor_data.py`, `transport.py`, `geometry.py` | builds requests, numbers them, matches answers by `id`, decodes blobs into `Image`, `DepthImage`, `SemanticSegmentationImage`, `InstanceSegmentationImage`, `BoundingBoxes`; runs one reader thread |
| Server | `core/api/server.mjs` | splits the byte stream into frames (`[u32 BE length][u8 kind][payload]`, kind 1 JSON, kind 2 blob), answers `server.status` and `server.ping` at once, queues every other request until the world is loaded |
| Session | `core/api/session.mjs` | creates the headless world (`core/sim/world.mjs`), supplies the objects `bridge.js` expects (`engine`, `streamer`, `traffic`, `peds`, `cam`), imports `sim/api/bridge.js`, routes `render.*` methods to the hub, answers `map.get_buildings`, the road-graph query and `server.info` itself |
| Bridge | `sim/api/bridge.js` | the actor table, ids, blueprints, spawn and control rules, `world.tick`, sensor grouping, label conversion, error codes |
| Hub | `core/api/render.mjs` | one entry per attached renderer, `render.state` after each step, `render.load`, `render.capture` and its 180 s timeout (`VALDRADA_CAPTURE_TIMEOUT_MS`) |
| Renderer | `renderer/valdrada_omni/` | writes the poses into the USD stage and returns planes for each capture |

`World._call()` is one round trip, `Actor.get_transform()` is one round trip, and a `Sensor` is a handle plus a callback stored in the transport. A loop over `get_transform()` is therefore a network loop; `world.get_snapshot()` reads every actor in one request.

## One call, step by step

1. `Transport.call(method, params)` takes `_send_lock`, assigns `id = _next_id`, and encodes the body with `allow_nan=False`. A NaN or Infinity raises `ValueError` naming the field, because the server can only reject such a frame as `bad_json`, and a client without a readable `id` would wait for its timeout.
2. It writes one JSON frame and waits on a per-request `threading.Event`, for `timeout` seconds (the `Client` default is 120 s).
3. The reader thread (`spatialtwin-reader`) reads frames. A message with `"blobs": k` is followed by k blob frames, which it collects first. A message with `event` goes to the listener registered for `sensor`; anything else is matched by `id` to the waiting call.
4. The answer sets the event; `call` returns `result`, or raises `SpatialTwinError(code, message)` for an `error` answer, or `ConnectionClosed` when the socket drops.

Sensor callbacks run on the reader thread. A callback that calls the API waits for an answer that only the reader thread can deliver, so it blocks until the timeout. Copy the data out and handle it on your own thread.

## Connect and become ready

```mermaid
sequenceDiagram
  participant S as script
  participant C as core server.mjs
  participant R as renderer
  S->>C: TCP connect (retry every 1 s up to timeout)
  S->>C: server.status
  C-->>S: ready false, uptime, clients
  R->>C: render.hello (queued until ready)
  Note over C: loads tiles, sims, bridge.js
  S->>C: server.status
  C-->>S: ready true
  C-->>R: hello answer: class table, kinds, load set
  C->>R: render.state (first state at once)
  S->>C: server.info
  C-->>S: renderer list, gpu, API version
```

`Client(host, port, timeout=120)` retries the connection every second. `Client.get_world()` calls `wait_until_ready`, which polls `server.status` once a second for up to `max(timeout, 300)` seconds and then constructs `World`. `server.status` and `server.ping` are the only requests the core answers while it loads; the rest, including the renderer's `render.hello`, wait in its queue.

The renderer is a second client of the same port. `render.hello` carries `protocol: "valdrada.render/0"` and the outputs it serves. The Omniverse client sends `rgb`, `semantic`, `instance`, `depth`, `labels` (`valdrada_omni/protocol.py: OUTPUTS`), its `--quality` tier, and `amodal: true` only with `--amodal-cuboid`. It also serves the denoiser guides `albedo` and `normal` without announcing them (`GUIDE_OUTPUTS`). The core rejects a hello with another protocol string as `bad_protocol`. `client.get_renderer_info()` returns what the core recorded (name, version, outputs, max size, tier, `pending`), and `client.wait_for_renderer(timeout=900)` blocks until one has said hello.

## Spawn and control

```mermaid
sequenceDiagram
  participant S as script
  participant B as bridge.js
  participant H as hub render.mjs
  participant R as renderer
  S->>B: world.spawn_actor(blueprint, transform, attach_to)
  B->>B: pool check, ground height, lane snap
  B-->>S: actor description (id, type_id, transform, bounding box)
  Note over B: next step
  B->>H: afterStep
  H->>R: render.state with actors.add for the new id
  S->>B: vehicle.set_autopilot / apply_control
  B-->>S: ok (no renderer message)
```

`world.spawn_actor` sends the blueprint id, its attributes, the transform and an optional `attach_to`. `bridge.js` branches on the id prefix:

| Prefix | Created | Rules (`sim/api/bridge.js`) |
|---|---|---|
| `vehicle.<kind>` | a car in the traffic simulation, manual control | `pool_full` when the kind's `capacity` is used; placed on the ground under the location; an ambient car in the way is removed; snapped to a lane when one is within 12 m |
| `walker.pedestrian.<nnnn>` | a walker | `pool_full` when the pedestrian cap is reached |
| `sensor.camera.*` | a camera with an offset relative to its parent (x forward, y left, z up) | attributes `fov` (default 90), `image_size_x/y`, `sensor_tick`, `amodal`, `min_pixels` (30); RGB size is always the core's `--res` |
| `controller.ai.walker` | a route planner attached to a walker | `no_route` when the walk planner finds no path |

The renderer learns about a new vehicle or walker from the next `render.state`: an `actors.add` record carries its static fields (kind, paint, variant, outfit, `api` flag) and the frame block carries its pose. A kind with no prototype in the USD export is drawn as a labelled box of the size in the renderer's hello (`pools.py`), never skipped.

Control calls change only the core's state. `Vehicle.set_autopilot(True, route=[...])` needs a lane within 12 m, otherwise `off_road`. `Vehicle.apply_control` on a car under autopilot raises `autopilot`. `Walker.apply_control` sets a world-frame direction and speed. The next step integrates them and the next `render.state` carries the new pose.

## world.tick with sensors

```mermaid
sequenceDiagram
  participant S as script
  participant B as bridge.js
  participant H as hub
  participant R as renderer
  S->>B: world.tick
  B->>B: pick the sensors due at simTime + dt
  B->>B: one step: traffic, walkers, signals, attached cameras
  B->>H: postStep
  H->>R: render.state (frame N-1)
  B->>B: frame = N, group the due sensors by pose and size
  loop each group, primary group first
    B->>H: capture(group)
    H->>R: render.capture (frame N, outputs, camera)
    R-->>H: render.result (planes as blobs, labels)
    H-->>B: planes
    B-->>S: sensor event per sensor (before the answer)
  end
  B-->>S: answer: frame N, timestamp, timing
```

1. `world.tick` requires synchronous mode (`not_synchronous` otherwise). `bridge.js` collects the listening sensors whose `sensor_tick` has elapsed at `simTime + dt`.
2. It advances the simulation by `dt` (0.05 s by default). After the traffic, walkers, signals and attached cameras have moved, the post-step hook makes the hub send `render.state` to every renderer.
3. The state is sent before the frame counter increments, so a tick that produces frame N sends `render.state` with `frame: N-1` and the pre-step timestamp. The poses in it are the ones the step just produced. The capture that follows carries `frame: N`. Key your sensor data by the sensor event's `frame`.
4. Sensors form one group when they share parent, relative transform, fov and image size. A group asks for the union of its sensors' outputs, the largest `amodal`, the smallest `min_pixels`, and the exposure of its RGB camera. Three cameras at one pose are one capture.
5. The group containing the primary sensor goes first. The primary sensor is the first listening RGB camera, else the first listening camera, else the first RGB camera, else the spectator. The capture carries `primary: true`; the Omniverse client only echoes it.
6. The hub sends the group to the one renderer that announces the most of its outputs. A capture is never split between renderers. Outputs that renderer does not announce are listed as unserved.
7. `render.capture` carries the capture id, sensor ids, outputs, size, fov, the API transform, the renderer-frame camera (position, quaternion, vertical fov, aspect, near, far), `amodal`, `min_pixels` and exposure. `render.result` returns planes in `outputs` order, `labels` as JSON, and `depth_max`.
8. The bridge converts `labels` with `labelsOut` (adds API actor ids and ENU poses) and emits one sensor event per served sensor. The events reach the package before the `world.tick` answer.

### Errors in a tick

| Code | Meaning | Where it shows up |
|---|---|---|
| `needs_renderer` | no attached renderer announces an output the group needs, or no renderer is attached | `World.tick` raises it by default, for this client's sensors only, after the served sensors delivered |
| `renderer_timeout`, `renderer_exiting`, `renderer_gone`, `internal` | the capture failed | stays in `world.last_tick["timing"]["sensors"]`; the core logs one warning per 5 s; `raise_on_sensor_error=True` raises it |

`sensor.listen` itself answers `needs_renderer` when no renderer is attached. In asynchronous mode there is no tick to raise from: the core logs each failure, and a failed sensor waits out `max(sensor_tick, 1 s)` before retrying. All error codes are in [Errors](/reference/errors).

![Four API walkers on the Amsterdam Avenue sidewalk, drawn by Omniverse](/img/api/showcase-walkers.png)

*View 2 of `renderer/tests/acceptance/showcase_client.py` (2026-12-05): an RGB, a semantic and a depth camera share one pose, fov and size, so the tick issued one `render.capture` and received three planes.*

A minimal listener, with no renderer-specific call:

```python
import spatialtwin as st

client = st.Client("127.0.0.1", 2000)
world = client.get_world()
bp = world.get_blueprint_library().find("sensor.camera.rgb")
cam = world.spawn_actor(bp, st.Transform(st.Location(0, 0, 20), st.Rotation(pitch=-30)))
frames = {}
cam.listen(lambda image: frames.__setitem__(image.frame, image.to_numpy()))
frame = world.tick()          # the callback has run for this frame before tick returns
```

## Reading state

| Call | Request | What the core does |
|---|---|---|
| `world.get_snapshot()` | `world.get_snapshot` | returns `frame`, `timestamp` and one row (`id`, `type_id`, `transform`, `velocity`) per actor except controllers; sensors and the spectator are included. All rows come from one point in time |
| `world.wait_until_loaded(timeout=180)` | `world.wait_until_loaded` | runs `dt = 0` frames until the tile ring has been quiet for 10 frames and every attached renderer has echoed the current `render.load` `seq` with `pending: 0`; returns `{loaded, seconds, tiles, macro}`, or `loaded: false` on timeout (no exception). The package allows `timeout + 30` s on the socket |
| `world.start_take(actor, name)` / `stop_take(path)` | `world.start_take`, `world.stop_take` | a `TakeRecorder` samples the primary camera and the actor's body each step and resamples to 30 fps; `stop_take` returns `version`, `fps`, `frames`, `duration`, `aspect`, `mode`, `kind`, `cam` (`[x, y, z, qx, qy, qz, qw, fov_y]`), `body` (`[x, y, z, heading, speed, flags]`) in the simulation's frame (x east, y up, z south), and writes JSON when given a path. Only a vehicle or a walker can be recorded (`wrong_actor_type`) |
| `world.get_map()` and `Map.*` | `map.info`, `map.get_spawn_points`, `map.get_waypoint`, `map.get_junctions`, `map.plan_walk_route`, `map.get_surface`, `geo.*` | answered from the traffic lane graph and the streamed tiles; no renderer message |

What `wait_until_loaded` waits for depends on the renderer: the default 24-tile stage is already open, so the Omniverse client answers `pending` from Kit's file and streaming counters. With `run_omniverse.py --stream` it counts the tiles it still has to load or hide, and the call takes minutes after a teleport. [How the whole city loads in Omniverse](/explanation/omniverse-streaming) has the details.

## Defaults and differences from CARLA

| Item | CARLA | `spatialtwin` |
|---|---|---|
| Module and blueprint ids | `carla`, `vehicle.tesla.model3` | `spatialtwin` (`valdrada` is a deprecated alias), `vehicle.taxi2`, `walker.pedestrian.0000` |
| `synchronous_mode` default | false | true, with `fixed_delta_seconds = 0.05` (`WorldSettings`) |
| `World.tick()` wait | `seconds=10.0` | the client timeout (120 s) unless `seconds` is given |
| World frame | Unreal Engine's left-handed, Z-up axes | ENU metres from 40.7831 N, 73.9712 W: x east, y north, z up, yaw counter-clockwise from east |
| Attachment offsets | engine axes | x forward, y left, z up, in the parent's frame |
| `World.get_map()` | asks the server for the XODR | one `map.info` request; a lane-graph query, not a file |
| Traffic control | Traffic Manager, PhysX vehicles | kinematic cars; `set_autopilot(True, route=[...])` is the only control |
| Weather | numeric sun and atmosphere parameters | `time_of_day` (`day`, `golden`, `dusk`, `night`) and `rain` |
| Not present | | LiDAR, detection radar (`sensor.other.radar`), GNSS, IMU, collisions, `load_world`, batch commands, the recorder; calling an absent method raises `AttributeError`. The radar that exists is `sensor.radar.uwb`, which returns channel impulse responses ([UWB radar](/reference/uwb-radar)) |

The carried-over arithmetic is where a ported script goes wrong without an error: yaw direction, the y offset of an attached sensor and the default mode. [CARLA and Valdrada compared](/reference/carla-vs-valdrada) lists every difference and [Port a CARLA script](/how-to/port-a-carla-script) is the step list. The CARLA values above are from [carla.readthedocs.io/en/latest/python_api](https://carla.readthedocs.io/en/latest/python_api/).

## Choices that affect scripts

### Synchronous mode

`synchronous_mode=True` makes every sensor event belong to the tick that produced it, and `world.tick()` returns only after every due sensor has delivered. Throughput is then the renderer's: [Measurements](/reference/measurements) lists 176 ms p50 / 221 ms p95 per tick for three planes on the Harlem block (M0), and 216 / 334 ms with 634 vehicles (M1). In asynchronous mode the core steps on wall-clock time (at most 0.1 s per step), sensors fire on their own `sensor_tick`, and capture failures are only logged.

### Group sensors that share a view

A second pose is a second capture. On Omniverse a second render product at full rate cost +396 to +522 ms in spike S1 ([Measurements](/reference/measurements)). Put cameras that describe one view at the same pose, fov and size, and use `sensor_tick` to run the label cameras less often than the simulation.

### Labels join pixels and simulation state

| Field in a label row | Comes from |
|---|---|
| visible box, area, truncation, instance code, amodal box (with `--amodal-cuboid`) | the renderer, from the pixels |
| `class`, `class_id` | the class table the core sent in the hello |
| `actor_id` | the `api<id>` suffix of the renderer's instance key; a renderer cannot assign an id |
| `location`, `yaw`, `extent` | the renderer's pose, converted from its frame to ENU in `labelsOut` (`bridge.js`) |

The poses in the capture are the ones the step just produced: `render.state` is sent at the end of the step, before `render.capture` for the same tick.

### Sensor payloads share the socket

Image bytes travel as binary frames on the same connection, with no base64: a 1280 × 720 RGBA frame is 3.5 MB. The cost is the reader thread and the rule above that callbacks must not call the API.

### Check the renderer before a long run

`client.get_renderer_info().outputs` lists what the attached renderer announces. Keep the sensor set inside it: `needs_renderer` is a fixed property of the pair (sensor, renderer), so a retry does not help. A transient code in `last_tick` is different and is worth looking at, not a capability gap.

## See also

- [Python API: Client and World](/reference/python-api/client-and-world), [Actors](/reference/python-api/actors), [Sensors](/reference/python-api/sensors), [Map](/reference/python-api/map): the tables of names, types and defaults.
- [Wire protocol](/reference/wire-protocol) and [Render protocol](/reference/render-protocol): the message fields.
- [API on the core and the Omniverse renderer](/reference/api-per-backend) and [Omniverse client Python API](/reference/omniverse-client-api).
- [Tick and time](/explanation/tick-and-time) and [The simulation core](/explanation/simulation-core).
