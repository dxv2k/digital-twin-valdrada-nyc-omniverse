---
title: "The Python API: design and call flows"
kind: explanation
---

# The Python API: design and call flows

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

`spatialtwin` is one small Python package with a large promise: a script written against it keeps working when the thing
that draws the city is replaced. The package owns no pixels and the renderer owns no simulation; between them sit a
wire protocol and a core process that is the single authority on ids, time and state. This page explains why the API is
shaped like CARLA's, how a call crosses those layers, what each renderer actually receives for the main verbs, and which
consequences follow for a script that has to stay correct across backends. Tables of names, types and defaults live in
the [Python API reference](/reference/python-api/client-and-world); this page is about the machine behind them.

## Why the API is CARLA-modelled

Annex A.1 of the renderer proposal states the target: the **Valdrada Python API** is modelled on CARLA's `carla`
package, with the same object model and verbs where the NYC simulator has them (`Client`, `World`, `Map`, blueprints,
`spawn_actor`, `Actor`, `Vehicle`, `Walker`, `Sensor.listen`, synchronous `world.tick`), and its own wire protocol with
`valdrada.render/0` behind it. It is not CARLA's package, RPC protocol or server. A script written against
`import carla` runs only after a port, and a third-party tool that imports `carla` directly — CARLA's ROS bridge or the
Scenario Runner — is outside the contract.

### What compatibility buys

The vocabulary is already documented, so the project did not have to invent a second one. `Client.get_world()`,
`world.get_blueprint_library()`, `BlueprintLibrary.find()`, `world.spawn_actor()`, `Sensor.listen()`, `world.tick()` and
`World.get_snapshot()` mean what a CARLA user expects them to mean; the same names appear in
[CARLA's Python API](https://carla.readthedocs.io/en/latest/python_api/) for `carla.Client`, `carla.World`,
`carla.BlueprintLibrary`, `carla.Sensor.listen` and the rest. A CARLA tutorial can be followed with the module, map and
blueprint ids substituted, without relearning the lifecycle. The object model also gives the gaps a
place to be written down: Annex A.3 enumerates the CARLA surfaces that do not exist here, so a team can decide whether a
script is portable before writing it rather than after running it.

### What compatibility costs

The bill arrives in three forms. The first is nominal: the module is `spatialtwin`, blueprints are Valdrada's
(`vehicle.taxi2`, `walker.pedestrian.0000`), and weather is a time-of-day preset plus rain rather than CARLA's numeric
sun and atmosphere parameters.

The second is geometric. CARLA states that it uses "the Unreal Engine coordinates system. This is a Z-up left-handed
system"; Valdrada's API is ENU metres from 40.7831 N, 73.9712 W — x east, y north, z up, yaw counter-clockwise from
east. Attached actors use x forward, y left, z up in the parent's frame, where CARLA's attachment offsets use the
engine's axes. Ported arithmetic that treats yaw or the y offset as CARLA's will be wrong without raising anything.

The third is behavioural, and it is the expensive one. CARLA's `WorldSettings.synchronous_mode` "is false by default";
Valdrada's `WorldSettings` defaults to synchronous. CARLA's `World.tick(seconds=10.0)` defaults to a ten-second wait;
`World.tick()` here waits for the client timeout unless `seconds` is given. `World.get_map()` in CARLA asks the server for
the XODR and is documented as expensive; here it is a cheap query of the lane graph. Traffic is kinematic and
`Vehicle.set_autopilot(True, route=[...])` is the only traffic control, where CARLA offers a Traffic Manager, PhysX
vehicle physics, LiDAR, radar, GNSS, IMU, collisions, `load_world`, batch commands and the recorder. Calls to absent
methods fail loudly with `AttributeError`; a script that merely assumes CARLA's dynamics or default mode fails quietly.
That asymmetry is the reason the delta is a specification ([CARLA and Valdrada compared](/reference/carla-vs-valdrada))
and the port has its own guide ([port a CARLA script](/how-to/port-a-carla-script)) instead of a compatibility shim.

*The CARLA claims above follow the primary reference at [carla.readthedocs.io/en/latest/python_api](https://carla.readthedocs.io/en/latest/python_api/): `carla.Client.get_world`, `carla.Sensor.listen`, `carla.BlueprintLibrary`, `carla.WorldSettings.synchronous_mode` ("It is false by default"), `carla.World.tick(seconds=10.0)`, and `carla.Rotation` ("CARLA uses the Unreal Engine coordinates system. This is a Z-up left-handed system").*

![The quickstart's first frame, drawn by the original three.js client](/img/api/original-first-frame.jpg)

*A historical capture of the original stack, through the same package: `PythonAPI/examples/data_collection/first_frame.py`
spawns one RGB camera and one bounding-box camera, ticks once, and writes this frame and its labels. Nothing in the
script names a renderer; what a client changes is the pixels and which outputs it can serve. The client that drew this
frame, the three.js page, is not part of this branch.*

## The API layers and the renderer slot

![The three API layers and the renderer slot](/diagrams/api-design-layers.svg)

*One script-side package, one framed wire protocol, one core that owns the state, and a renderer slot behind
`valdrada.render/0`. The core runs the simulation's own `bridge.js`, so the API's semantics have one implementation.*

Each layer has a narrow contract.

| layer | owns | never does |
|---|---|---|
| the package (`PythonAPI/spatialtwin`) | object handles, request ids, decoding blobs into `Image`, `DepthImage`, `SemanticSegmentationImage`, `BoundingBoxes`; a reader thread for events | simulate, mirror actor state, know a renderer's name |
| the wire protocol (`docs/api/protocol.md`) | `[u32 big-endian length][u8 kind][payload]` frames on one TCP port, kind 1 JSON and kind 2 blob, request/response ids, events | carry any assumption about who produces a plane |
| the core (`tools/core/serve.mjs`, `core/api/`) | the clock, the actor table, the traffic and walker sims, sensor grouping, labels in API form, the renderer hub | load a mesh, draw a frame, extrapolate a pose |
| the renderer slot (`valdrada.render/0`) | content, materials, culls, temporal history, and the pixels and boxes it was asked for | step the sim, move an actor, rename a class |

The package is deliberately thin. `World._call()` is a transport call, `Actor.get_transform()` is a round trip, and a
`Sensor` is a handle plus a callback registered on the connection. That is why the object model ports cleanly and why a
tight loop over `get_transform()` is a network loop, not a local read.

The core is where the compatibility is implemented. `core/api/session.mjs` builds a headless world, provides the host
objects `bridge.js` expects (`engine`, `streamer`, `traffic`, `peds`, `cam`), then imports `sim/api/bridge.js`
**unchanged**. `bridge.js` is therefore not a host artifact with a server port; it is the API's semantics.
`server.mjs` does the framing and answers `server.status` and `server.ping` while the
city is still loading; every other request waits for ready and is routed to the session.

The renderer slot is a protocol, not a plugin ABI. A process opens with `render.hello`, naming its outputs, maximum
size, tier and amodal flag; the core replies with the class table, vehicle kinds, walker variants, train kinds,
environment, view, the first load set and the output formats. From then on the core pushes `render.load`,
`render.state` and `render.capture`, and the renderer answers `render.loaded` and `render.result`. Several renderers may
be attached; a capture is served by the one that announces the most of that group's outputs, and the hub never splits
one capture between two clients. This branch ships the Omniverse Kit client as the implementation; the Unreal Engine 5
plugin (release line 0.7) and the browser page that preceded it are removed, and their comparisons survive as reference.
The
[render protocol reference](/reference/render-protocol) has the message fields, and
[rendering clients](/explanation/rendering-clients) explains why the slot exists.

## The object model and its wire mapping

Every object a script holds is either a handle to server state or a decoded value. The mapping is uniform enough to
read as a table.

| Python object | what it is | main verbs | wire request(s) | renderer's part |
|---|---|---|---|---|
| `Client` | one TCP connection and the package's entry point | `get_world`, `wait_until_ready`, `get_server_info`, `set_timeout` | `server.status`, `server.info` | none |
| `World` | the session: time, spawning, weather, map access | `tick`, `apply_settings`, `spawn_actor`, `get_snapshot`, `get_map`, `wait_until_loaded` | `world.*`, `map.info` | produces the state and captures a tick makes |
| `Actor`, `Vehicle`, `Walker`, `Spectator` | handles to actors in the core's actor table | transform, velocity, control, autopilot, follow, `destroy` | `actor.*`, `vehicle.*`, `walker.*`, `spectator.*` | draws the id it is sent in `render.state` |
| `Sensor` | a camera handle with a client-side listener | `listen`, `stop`, `is_listening` | `sensor.listen`, `sensor.stop`; then sensor events | `render.capture` → `render.result` |
| `Image`, `DepthImage`, `SemanticSegmentationImage`, `BoundingBoxes` | decoded sensor values, built on the client | `to_numpy`, `save_to_disk`, `filter`, `mask` | none (decoded locally from blobs) | none |
| `Map`, `Waypoint`, `Junction` | queries over the lane and surface graph | spawn points, waypoint, junctions, walk route, surface, geolocation | `map.*`, `geo.*` | none |
| `WorldSnapshot` | a read of the actor table at one frame | iterate, `len`, `find` | `world.get_snapshot` | none |

Two consequences are worth stating because they surprise CARLA users. First, `Sensor.listen` is a client-side
registration followed by a core request: the callback is invoked on the package's **reader thread**, and it must not
call back into the API — a `transport.call()` from inside a callback waits on the same reader thread that would have to
deliver the answer. Second, `Actor` is not a local mirror. `get_transform()` asks the core; `get_snapshot()` is the
efficient way to read many actors at one frame.

The wire mapping also shows what a renderer can and cannot know. It receives ids, kinds, poses, paint and lamp bytes in
`render.state`, and a camera plus an output list in `render.capture`. It never receives an `Actor` object, a class
name table of its own choosing, or permission to reclassify. Identity and 3D pose are the core's; pixels and visible
boxes are the renderer's.

## Call flows

The diagrams below follow one call per verb across the layers. Solid arrows are requests; dashed arrows are answers;
yellow boxes are work done inside a layer. The split follows Annex A.2's who-serves-what table: state, control, map,
snapshots and takes are the core's; cameras, and the weather a renderer draws, are the renderer's. The band under each
diagram isolates the two live renderers, because most verbs never reach them and the ones that do differ in a small,
enumerable set of ways.

### Connect, become ready, and hello

![Connect, ready and renderer hello sequence](/diagrams/api-design-connect.svg)

*`Client()` retries the TCP connection; `get_world()` waits for `server.status.ready`; the renderer is a second client
on the same port and opens with `render.hello`. Against the headless core, `server.info()["renderer"]` lists the
attached clients.*

`Client.__init__` retries the TCP connection once a second until its `timeout`; it does not require the city to be
ready. `get_world()` then calls `wait_until_ready`, polling `server.status` until the core's world reports
ready, and only then constructs the `World`. `server.status` and `server.ping` are answered by `server.mjs` even while
the city is loading; every other method waits in the core's queue. On a first run the wait is dominated by shader
compilation, which is why the default is 300 s for `get_world()` and why the API documents a first start of one to two
minutes.

The renderer's connection is independent. Its `render.hello` carries `protocol: "valdrada.render/0"`, a name, the
outputs it can serve, its maximum image size, a tier and `amodal`. The answer is the only place a renderer learns the
class table, the vehicle kinds, the walker variants and the first load set; a core that speaks another protocol
rejects the hello with `bad_protocol`. The core immediately pushes the first `render.state`, so a renderer is useful
before the script has spawned anything.

The live implementations differed in what they declare, not in the handshake. The removed Unreal client announced `rgb`
and `depth`, added `semantic` when its semantic material loaded and `instance`/`labels` when its id material loaded, and
took its tier from `--quality`. The Omniverse client announces all five outputs — `rgb`, `semantic`, `instance`,
`depth` and `labels` — since M2 (`capture.py:30`; `kit_host.py:48,526`), takes its tier from `--quality` and announces
it, and can declare `amodal: true` behind `--amodal-cuboid` (the shipped host's default is false). The Omniverse client serves the
denoiser guides `albedo` and `normal` without announcing them, and clamps a capture to 8192 per axis; it renders a
side above 4096 as tiles of at most 4096 and stitches them (host-tested and run on Kit: 8192² in 4 tiles, no real seam, `check_outputs_parity.py` 97/97 on a quiet cold start). Against the headless core, a script that checks
`server.info()["renderer"]` before a long run sees these declarations, not a guess.

### spawn_actor

![spawn_actor sequence](/diagrams/api-design-spawn.svg)

*`spawn_actor` is answered by the core before any renderer is involved. The renderer learns about the actor from the
next `render.state` add record and its frame block row.*

`World.spawn_actor` sends the blueprint id, the attributes set on the blueprint, the transform and an optional
`attach_to`. The core branches on the id: `vehicle.*` and `walker.pedestrian.*` become simulation bodies; `sensor.*`
and `controller.*` are attached and keep a relative offset. Vehicles and walkers are placed on the ground under the
requested location, an ambient car occupying the same space is removed, and a vehicle is snapped to a lane within
12 m when one is there. Pools bound the population: a vehicle kind beyond its `capacity`, or a walker beyond the
pedestrian cap, fails with `pool_full` rather than growing the scene.

The answer is an actor description: id, type id, parent, attributes, transform, velocity, bounding box and, for a
vehicle, whether it is on autopilot. The package turns that into the most specific class it has, so
`world.spawn_actor(world.get_blueprint_library().find("vehicle.taxi2"), transform)` returns a `Vehicle`, while a camera
returns a `Sensor`. The renderer sees none of this exchange. Its next state carries an `actors.add` record with the
static fields — kind, seed, paint and finish for a vehicle; variant, outfit mask, tint, speed and phase0 for a walker;
the `api` flag on an API actor — and the frame block carries the pose and per-tick bytes.

The remaining difference between implementations is a drawing difference. The removed Unreal client kept an instanced
mesh per kind and fell back to a box when a kind's model was missing; the Omniverse client keeps pooled USD prototypes
and **skips** a kind with no prototype, so the actor is invisible rather than boxed. Unreal's default crowd was the
photoreal peds24 set, whose MetaHuman-derived bodies carry dataset restrictions; the Omniverse client never draws them
and uses Rocketbox instead. In both cases the actor exists in the core with the same id and transform, which is why `get_snapshot()` can
name an actor that a renderer does not draw.

### set_autopilot and apply_control

![set_autopilot and apply_control sequence](/diagrams/api-design-control.svg)

*Control is simulation state. The core integrates it in the next `dt > 0` step; the renderer only draws the resulting
pose and wheel, steer and lamp bytes.*

`Vehicle.set_autopilot(True, route=["left", "straight"])` hands the car to the traffic simulation: it must be within 12 m
of a lane it can drive or the call fails with `off_road`; the listed turns are taken at the next junctions; signals,
car following and yielding to walkers are the simulation's. `Vehicle.apply_control(VehicleControl(...))` requires a
manual vehicle, so a car on autopilot raises `autopilot` until it is taken off. Steering is normalised with positive
turning right, up to 35° at the wheels. `Walker.apply_control` sets a world-frame direction and a speed and cancels any
AI controller route; a `WalkerAIController` instead plans over sidewalks and crosswalks and can fail with `no_route`.

None of these verbs sends a message to a renderer. The next `render.state` carries the new pose and the wheel-spin,
steering and lamp bytes, and the renderer draws from those bytes. The removed Unreal client drove its lamp material from the lamp byte,
so blinkers and sirens flash on material time (historical comparison). The Omniverse client writes a lamp mask per slot too, but a lamp change
after a prim's first draw has no measured refresh path, so lamp state can remain at spawn time; that is an open M6 item,
not a protocol difference. Articulated buses do not bend in either renderer, because neither uses the record's `bend`
field; the shared gap is documented rather than papered over.

### sensor.listen, camera spawn, and world.tick

![synchronous tick with sensors sequence](/diagrams/api-design-tick.svg)

*A synchronous tick: the core steps once, sends one state, then one capture per due sensor group. The state is the block
produced by the step just taken but is labelled with the frame counter before the tick increments it; the capture that
follows names the new frame. Planes come back in `outputs` order and the tick answer follows the sensor events.*

This is the verb that exercises every layer, so it is worth following in order.

**Spawn and listen.** A camera blueprint carries `fov`, `image_size_x/y`, `sensor_tick`, `amodal`, `min_pixels` and, for
RGB, `exposure_mode`, `exposure_compensation`, `render_mode` and `samples_per_pixel`. RGB always renders at the server's
resolution; the other cameras use the requested size. `sensor.listen(callback)` registers the callback in the package
and sends `sensor.listen`; the core marks the actor listening. A core with no renderer attached answers `needs_renderer`
at this point, before a tick is ever requested — spawning a camera is allowed, listening to one is not.

**The tick.** `world.tick()` requires synchronous mode and sends `world.tick`. The core computes the sensors due at
`simTime + dt` from their `sensor_tick`, picks the **primary** camera (the first listening RGB, else the first listening
camera, else the first RGB, else the spectator), and advances the simulation by `dt`. `bridge.js` runs one engine
frame; after the traffic, walkers, signals and attached cameras have moved, the render hub sends `render.state`. Then
the API's frame counter increments, and `runSensors` builds the groups.

**The state, and the N − 1 label.** The state is sent from the post-step hook, before `world.tick` increments its frame
counter, so a tick that will be frame N sends `render.state` with `frame: N-1` and the pre-step timestamp, even though
the block contains the poses the step just produced. The capture issued moments later carries `frame: N`. The renderer
draws the state it has, which is the step's state; the two messages simply do not share a frame number. A script should
key sensor data by the sensor event's `frame` (N) and treat the state frame as internal to the renderer slot.

**Grouping.** Sensors form a group when they share parent, relative transform, horizontal fov and image size. The group
collects the union of their outputs, the largest `amodal`, the smallest `min_pixels`, and the RGB exposure of any RGB
camera in it. The primary group is sent first: it is the core's view (the spectator when no camera listens), and its
RGB is the tick's own frame, so every per-camera cull already matches its pose. Every other pose is a separate capture;
a renderer keeps its own per-camera history and may need one `dt = 0` frame before the draw.
A group with RGB asks for the beauty frame; a label-only group does not.

**Capture and result.** The hub chooses one renderer per group — the attached client that announces the most of the
group's outputs — and sends `render.capture` with the capture id, sensor ids, outputs, width, height, fov, the API-frame
`transform`, the renderer-frame `camera` (position, quaternion, vertical fov, aspect, near, far), `amodal`, `min_pixels`
and exposure. The renderer answers `render.result` with the planes as blobs in `outputs` order, `labels` in JSON,
`depth_max` where depth exists, and its own timing. The bridge decodes `labels` through `labelsOut`, attaches the
transform, and turns each served output into one sensor event; the events reach the package before the `world.tick`
answer.

**Errors.** A group the chosen renderer cannot fully serve records one row per affected sensor in `timing.sensors`. The
sensors whose outputs were served still deliver. `World.tick` raises `SpatialTwinError('needs_renderer', ...)` by default
for this client's sensors only, after the served sensors delivered; transient codes (`renderer_timeout`,
`renderer_exiting`, `renderer_gone`, `internal`) stay in `last_tick` and log one throttled warning unless
`raise_on_sensor_error=True`. In asynchronous mode there is no tick to raise; the core logs every failure and a failed
capture is retried after its `sensor_tick` or 1 s.

The two implementations diverged mostly in how they produce the planes. The removed Unreal client ran several scene captures per group, kept
per-camera temporal history, pre-renders warm frames on a cut or teleport, computes amodal boxes by drawing the road
users with the scene hidden, and can serve instance, labels, path trace, albedo and normal. Its depth saturates at
`min(far, 1000 m)` and its sky rule is depth-based. The Omniverse client served `rgb`, `depth` and `semantic` from M0/M1,
one RTX render per capture, two subframes by default; it uses `far` (20 km) as `depth_max` and a semantic-label sky
rule. Since M2 it also serves `instance` and `labels` from the same cached product (`README_M2.md`), with codes
`id × 3,635,641 mod 2^24`, static scenery as code 0, and amodal fields only under `--amodal-cuboid`. Outputs it does
not draw, such as `albedo` and `normal`, answer `unsupported_output`. A second
sensor group at full rate cost +400–520 ms in spike S1, and the spike's S4 run saw the depth annotator return the
previous capture once, a dataset-alignment risk that the pre-M2 parity document tracks. The observable contract is identical;
the measurements and the served outputs are not.

![Four API walkers on the Amsterdam Avenue sidewalk, drawn by Omniverse](/img/api/showcase-walkers.png)

*View 2 of `tools/usd/omniverse/valdrada_omni/showcase_client.py`, drawn by the Omniverse Kit client on 2026-12-05:
1.65 m on the west sidewalk, looking along it while four API walkers under `controller.ai.walker` walk toward the
camera. The RGB, semantic and depth cameras share one pose, fov and size, so the tick that produced this frame issued
one `render.capture` for the group and got three planes back.*

The exact setup in that script is the ordinary API, with no renderer-specific call:

```python
    collector = Collector()
    sensors: dict[str, object] = {}
    for key, bp in cam_blueprints.items():
        sensor = world.spawn_actor(bp, poses[0]["pose"])
        sensor.listen(collector)
        sensors[key] = sensor
    rgb_sid, sem_sid, dep_sid = sensors["rgb"].id, sensors["semantic"].id, sensors["depth"].id
```

`Collector` is the script's own callback object; it decodes the newest frame of each sensor and keeps it for the tick.
The tick loop waits for one frame that all three sensors agree on, which is the only safe join when three events arrive
from one capture:

```python
        for attempt in range(3):
            t0 = time.perf_counter()
            frame = world.tick()
            capture_ms = (time.perf_counter() - t0) * 1000.0
            all_tick_ms.append(capture_ms)
            frames = sensor_frames(frame)
            if frames is not None:
                break
```

### get_snapshot

![get_snapshot sequence](/diagrams/api-design-snapshot.svg)

*The snapshot is a read of the core's actor table, not a renderer's frame. It names every API actor except
controllers, with the transform and velocity the core holds.*

`world.get_snapshot()` returns `frame`, `timestamp` and one row per API actor with `id`, `type_id`, `transform` and
`velocity`. Controllers are omitted; sensors and the spectator are included. The package wraps the rows in
`WorldSnapshot`, which supports iteration, `len()` and `find(actor_id)`. Because the answer is computed from the same
table the next tick will simulate, it is the right way to read many actors at one frame; a loop of `Actor.get_transform`
calls reads the same table one round trip at a time and can straddle a tick.

No renderer message is involved, and the answer is identical on every backend: the Omniverse client owns no simulation
and cannot change an id or a transform.

### wait_until_loaded

![wait_until_loaded sequence](/diagrams/api-design-load.svg)

*Time is frozen while the core renders `dt = 0` frames, sends `render.load` when the set changes, and waits for every
attached renderer to report `pending: 0` for the current load sequence.*

`world.wait_until_loaded(timeout=180)` does not advance simulation time. The core loops on zero-delta frames, lets the
streamer and the dresser work, and returns when the ring has been quiet for ten frames and `hub.idle()` holds: every
attached renderer has acknowledged the current load sequence (`seq` is echoed, stale answers are ignored) and reports
`pending: 0`. The answer is `{loaded, seconds, tiles, macro}`; a timeout returns `loaded: false` rather than raising.
The package gives the call `timeout + 30 s` at the transport level so a long stage open is not cut off by the client
timeout.

The implementations meant different things by "loaded". The removed Unreal client streamed cells, chunks, levels and landmarks, counted pending
levels, cell tables, PSOs and shader jobs, and reports a resident block detailed enough to tell what is still compiling.
The Omniverse client's default scene is a 24-tile stage that is already open: it logs the load set and answers Kit's
file and streaming count as `pending` (0 once the files are in), and its resident block names the static stage. In
the opt-in whole-city mode (`--stream`) it also counts the tiles it still has to load or hide, so `wait_until_loaded`
returns when the ring round every camera is in; that takes minutes for a fresh teleport (124 to 214 s with actors drawn in the measured run). In both modes it cannot
reflect texture, PSO or MDL compilation, and the block scene loads no new geography. [API behaviour per backend](/reference/api-per-backend)
keeps the row current, and [How the whole city loads in Omniverse](/explanation/omniverse-streaming) has the stream mode.

### start_take and stop_take

![start_take and stop_take sequence](/diagrams/api-design-take.svg)

*A take is core state: 30 fps camera and body samples recorded from the simulation, independent of any renderer.*

`world.start_take(actor, name)` validates that the actor is a vehicle or a walker, then starts a recorder that samples
the camera and the body after every `dt > 0` step. `world.stop_take(path)` stops it, returns the take
(`version`, `fps`, `frames`, `duration`, `aspect`, `mode`, `kind`, `cam`, `body`) and, with a path, writes it as JSON.
Camera frames are `[x, y, z, qx, qy, qz, qw, fov_y]` and body frames `[x, y, z, heading, speed, flags]` in the client's
internal frame (x east, y up, z south), which is the frame the replay tools consume. The recording is the API's
recording surface, not CARLA's `start_recorder`: it records a run and a view, not the whole world's state.

The flow involves no renderer. A take is later replayed by `tools/ad/record.mjs` and the offline export, which feed a
renderer the same `render.state` and captures a live session would; on the Unreal side a replayed capture could ask for
warm, burst or denoise fields. The Omniverse client has no take replay path yet (M5) and ignores the environment fields
a take carries, so a take recorded here replays identically only on the clients that implement that path.

![A spawned taxi under autopilot, viewed from behind by Omniverse](/img/api/showcase-taxi.png)

*View 5 of the same showcase script: 9 m behind a spawned `vehicle.taxi2`, 3.4 m up, after the default 40 pre-roll
ticks of `set_autopilot(True, route=["straight"])`. The camera is re-centred behind the moving car and the next tick
captures it; the pixels come from the state the core sent, the camera pose from the capture.*

The pre-roll is one control call and a tick loop, with no backend knowledge:

```python
                log(f"taxi       : id {taxi.id} spawned; autopilot straight, {args.taxi_ticks} ticks")
                taxi.set_autopilot(True, route=["straight"])
                pre_ms: list[float] = []
                for _ in range(args.taxi_ticks):
                    t0 = time.perf_counter()
                    world.tick()
                    pre_ms.append((time.perf_counter() - t0) * 1000.0)
```

### Map queries

![Map query sequence](/diagrams/api-design-map.svg)

*Spawn points, waypoints, junctions, walk routes and surface queries are answered from the core's lane graph before any
frame is drawn.*

`world.get_map()` is cheap here: it asks for `map.info` and wraps the map's name and geo origin. `get_spawn_points`
returns transforms on lane centres facing the direction of travel, every `spacing` metres within `radius` of `center`
(the spectator by default). `get_waypoint` returns `road_id`, `lane_id`, `s`, `transform`, `lane_width`, `lanes`,
`is_junction`, `road_class`, `oneway` and `speed_limit`, or `None` when no lane is within `max_distance`.
`get_junctions` returns junctions of three or more arms, nearest first. `plan_walk_route` returns a length and a path
over sidewalks and crosswalks, or fails with `no_route`. `get_surface` returns `{height, kind, road}`, and the two
geolocation calls use the map's WGS84 origin.

No renderer is involved and the answers are the same on both backends, because the map is the core's lane graph rather
than the renderer's scene. That is also the limit of the similarity: a spawn point is guaranteed to be on a lane, not to
be visibly clear of parked cars in a backend that draws a different set of props.

## Design trade-offs

### Synchronous by default

The default is `synchronous_mode=True` with a 0.05 s fixed step, so a dataset is a sequence of explicit ticks and a
sensor event is guaranteed to belong to the tick that produced it. The cost is that throughput is the renderer's, not
the simulation's: the reference measurements in the API reference run from 54 ms per step with no sensors to 219 ms with
RGB, semantic and instance plus eight amodal objects on Unreal; the Omniverse M0 run measured 176 ms p50 and 221 ms p95
for three planes on the Harlem block, and M1 vehicles measured 334 ms p95, accepted as a waiver. Asynchronous mode
exists for interaction and visualisation, not for datasets: there is no tick to raise, ordering between sensors is not
a tick boundary, and failures are logged rather than thrown.

### One capture per sensor group, one renderer per group

Co-locating cameras is the main performance lever because the unit of rendering is the group, not the sensor, and a
group is captured only on the ticks its sensors are due. Several sensors at one pose would otherwise repeat an
identical beauty render and an identical label pass. Three cameras at one pose cost one capture and one beauty render
(plus the passes their outputs need); a second pose costs a second render, and on Omniverse a second render product at
full rate was measured at +400–520 ms. The group also explains a failure mode: the hub gives a group to a single
renderer even when another attached renderer could serve the missing output. Splitting a capture would make the planes
disagree about the frame, so the protocol forbids it; the price is that a mixed group can lose one sensor's event while
the others are delivered.

### Labels are pixels plus simulation state

A label row is assembled from two authorities. The renderer contributes what only pixels can say: the visible box, the
area, the truncation flag, the instance code and, where supported, the amodal box and occlusion. The core owns the
class table a renderer maps into, and contributes what only the simulation knows: the API actor id (from the
`api<id>` key suffix, which the renderer builds from the add record's `api` flag and the id) and the 3D pose converted
from the renderer frame to ENU. `labelsOut` in `bridge.js` does that join; `ObjectLabel` is the result the script sees.

This is why a renderer cannot invent an id and why a label can name an actor that the renderer draws badly, or not at
all: the identity is not inferred from pixels. It is also why a label is only as good as the pairing of the state and
the draw. If the state the renderer applied and the frame it rendered are out of step, the box is still a box of
something, but its id and pose can be wrong. The protocol's answer is to make the pairing explicit — a capture names
its frame, its camera and its sensors, and a label carries the sensor transform and the renderer's camera block — and to
prefer a typed failure over a silently mislabelled frame. The Omniverse depth caveat from S4 (depth possibly one
capture late) is exactly the kind of defect this design makes visible rather than hides.

### Errors are typed, and two kinds are different

`needs_renderer` is a capability statement: this client asks for an output the renderer chosen for the group does not
serve. It is deterministic, so the package raises it by default, after the served sensors have delivered, and names the
sensor, the outputs and what the renderer does serve. `renderer_timeout`, `renderer_exiting`, `renderer_gone` and
`internal` are transient: they stay in `last_tick["timing"]["sensors"]`, log once per five seconds, and do not abort a
run unless `raise_on_sensor_error=True`. The distinction matters for a dataset script: a capability gap should stop the
run at the first tick, while a renderer hiccup should be visible in the timing and retried. The full code list is in
[Errors](/reference/errors).

### Objects are handles, and blobs share the socket

`Actor` methods are round trips, `World` calls are round trips, and apart from caches such as the blueprint library and
the class table nothing is mirrored locally. That keeps the model honest — there is no stale client-side copy to
reconcile — but it makes per-actor loops expensive; `get_snapshot` exists
for that. Sensor payloads are binary frames on the same connection as JSON, which avoids base64 and keeps a 1280 × 720
RGBA frame at 3.5 MB rather than 4.7 MB, at the cost of a reader thread and the rule that callbacks must not call back
into the API. The reader thread dispatches events in arrival order and the protocol guarantees the events of a tick
arrive before its answer, so a callback can hand data to the main thread without racing the tick response.

## What a script author should keep in mind

**The group is the unit.** Cameras meant to describe one view belong at the same pose, fov and size: that gives one
capture, one beauty render and a set of planes that agree. `sensor_tick` lets label passes run less often than the
simulation. RGB renders at the server's `--res` regardless of the requested size, while the label cameras use theirs.

**A frame is read once.** `get_snapshot()` is the bulk read; `Actor.get_transform()` in a loop is a round trip per
actor. Sensor callbacks run on the reader thread, so a callback that needs the world should copy or decode its data and
hand it to its own thread; calling the API from inside the callback waits on the reader that would have to answer. The
sensor event's `frame` is the tick's frame; the `render.state` block a renderer saw is labelled one lower, so the two
are not a join key.

**Synchronous mode is the reproducible one.** In synchronous mode `world.tick()` is the barrier: every listening sensor
that is due has delivered before it returns, and a deterministic capability gap raises. In asynchronous mode the city
free-runs, sensors fire on their own `sensor_tick`, and failures are only logged. A dataset recorded in asynchronous
mode has no per-tick guarantee to recover later.

**`needs_renderer` is a configuration fact, not weather.** It means the attached renderer cannot serve an output the
script asked for; retrying does not change it. Against the headless core, `client.get_server_info()["renderer"]` is the
cheap check before a long run: it lists the attached clients and their outputs, so the sensor set can be kept inside
what they declare and the first tick can fail fast if it is not. A transient code in `last_tick` is the opposite:
worth inspecting, not a capability gap.

**The frame is part of the value.** Coordinates are ENU metres, yaw is counter-clockwise from east, an attached
sensor's transform is relative to its parent (x forward, y left, z up, yaw added), and a label's `location` is the
ground point below the object's centre with half-extents in `extent`. These are the places where a CARLA port is most
likely to be silently wrong, and the [conversion pages](/explanation/conversion/overview) and the
[CARLA comparison](/reference/carla-vs-valdrada) exist to make the differences explicit.

**The renderer is the replaceable half.** A script that names no backend, reads no renderer-specific field and branches
on no client class runs on any renderer; the only thing that changes is which of the
five cameras can deliver which planes. When a script needs an output that only one client serves, that is a deployment
constraint to state, not a code path to hide.

## See also

- [Python API: Client and World](/reference/python-api/client-and-world), [Actors](/reference/python-api/actors),
  [Sensors](/reference/python-api/sensors), [Map](/reference/python-api/map) — the tables this page explains.
- [Wire protocol](/reference/wire-protocol) and [Render protocol](/reference/render-protocol) — the two message
  contracts.
- [API on the core and the Omniverse renderer](/reference/api-per-backend) and
  [Omniverse client Python API](/reference/omniverse-client-api) — the surface-by-surface facts and the client's own
  Python surface.
- [Tick and time](/explanation/tick-and-time) — the clock and the step in more detail.
- [Rendering clients and the alternatives](/explanation/rendering-clients) — the renderer seam, and the browser and
  Unreal stacks this API was first written against.
