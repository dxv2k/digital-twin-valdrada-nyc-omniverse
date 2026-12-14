---
title: "How to port a CARLA script to Valdrada"
kind: how-to
---

# How to port a CARLA script to Valdrada

Goal: convert a CARLA 0.9.15/0.9.16 Python script that spawns a vehicle, attaches RGB and semantic cameras, listens for
frames, ticks in synchronous mode and saves images, so that it runs against `spatialtwin` and writes the same files.
Most lines keep their CARLA names. Four things change: blueprint ids, the body-frame offset of the rig, the semantic
class ids and the save calls. Calls with no `spatialtwin` counterpart are listed on
[CARLA and Valdrada API compared](/reference/carla-vs-valdrada).

```mermaid
flowchart TD
  A["1. List the carla.* calls and blueprint ids the script uses"] --> B["2. Client, timeout, import"]
  B --> C["3. WorldSettings: build a new one"]
  C --> D["4. Spawn from Map.get_spawn_points, replace blueprint ids"]
  D --> E["5. Mirror the rig offset: y, yaw, roll change sign"]
  E --> F["6. Replace listen callbacks and save_to_disk calls"]
  F --> G["7. Tick loop: save after world.tick() returns"]
  G --> H["8-9. Convert coordinates and semantic ids"]
  H --> I["10-11. Handle errors, run the examples"]
```

Prerequisites: a core listening on port 2000, started with `tools/usd/omniverse/run_omniverse.py` (core plus renderer) or
with `node tools/core/serve.mjs --port 2000` (core only: no camera output, `listen()` fails with `needs_renderer`;
[Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer)), and the package importable
(`pip install -e PythonAPI`, or `PYTHONPATH=PythonAPI`). Signatures are on
[Python API: Client and World](/reference/python-api/client-and-world) and [Python API: Sensors](/reference/python-api/sensors).

The camera data path that the converted script relies on:

```mermaid
sequenceDiagram
  participant S as your script
  participant C as core (node)
  participant R as renderer (Kit)
  S->>C: world.tick()
  C->>C: advance traffic and pedestrians by fixed_delta_seconds
  C->>R: render.state (actor poses), render.capture (cameras due)
  R->>C: RGB, depth, semantic, instance planes and labels
  C->>S: sensor data, delivered to each listen() callback
  C->>S: tick reply with the new frame number
```

## 1. List what the script uses

Search the script for `carla.` and for blueprint ids, and look each one up on
[CARLA and Valdrada API compared](/reference/carla-vs-valdrada). These port directly: `Client`, `World`, blueprints,
the cameras (RGB, depth, semantic segmentation, instance segmentation, bounding boxes), `Vehicle` and `Walker` control,
and `Map`. These have no counterpart and cannot be renamed into working code: lidar, radar, IMU, GNSS, collision and
lane-invasion sensors, the Traffic Manager, traffic-light actors, batch commands, recorder replay, `load_world`, physics
control, walker bones and vehicle lights. If the script uses any of them, it needs a reduced sensor plan before porting.

The steps below port the common case: one autopilot vehicle, an RGB camera and a semantic camera at the same pose, a
synchronous loop, PNG output.

## 2. Replace the import, client and timeout

```diff
-import carla
+import spatialtwin
+from spatialtwin import Location, Rotation, Transform

-client = carla.Client("127.0.0.1", 2000)
-client.set_timeout(10.0)
+client = spatialtwin.Client("127.0.0.1", 2000)
+client.set_timeout(120.0)
 world = client.get_world()
```

`Client(host, port, timeout=120.0)` uses `timeout` for two things: how long it retries the first TCP connection, and the
default wait for each later call. `get_world()` waits until the core has finished loading the world. The first
camera capture is slow (Kit compiles its materials: 47 s to 3 min in the measured runs, [Omniverse status and risks](/explanation/omniverse-status-and-risks)), so keep the timeout large.
`worker_threads` is accepted and ignored. The client is a context manager: `with spatialtwin.Client(...) as client:`
also works.

## 3. Build a new `WorldSettings`

CARLA scripts mutate the object returned by `get_settings()`. In `spatialtwin`, `get_settings()` returns a new
`WorldSettings` each call, and `apply_settings()` sends only its two fields, `synchronous_mode` and
`fixed_delta_seconds`:

```diff
-settings = world.get_settings()
-original = carla.WorldSettings(synchronous_mode=settings.synchronous_mode,
-                               fixed_delta_seconds=settings.fixed_delta_seconds)
-
-settings.synchronous_mode = True
-settings.fixed_delta_seconds = 0.05
-world.apply_settings(settings)
+original = world.get_settings()
+settings = spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)
+world.apply_settings(settings)
```

Keep `original` for the teardown.

| Setting | CARLA default | `spatialtwin` default | Behaviour |
|---|---|---|---|
| `synchronous_mode` | `False` | `True` | the world advances only on `world.tick()`; in asynchronous mode `tick()` raises `not_synchronous` |
| `fixed_delta_seconds` | `0.0` | `0.05` | the core clamps it to 0.001 to 0.5 s |

If the original script relied on an empty map, `world.set_ambient_traffic(vehicles=0, walkers=0)` removes the city's
background population; actors you spawn through the API are not affected.

## 4. Spawn from a spawn point and replace the blueprint id

```diff
-vehicle = world.spawn_actor(lib.filter("vehicle.*")[0],
-                            world.get_map().get_spawn_points()[0])
+m = world.get_map()
+here = m.geolocation_to_location(40.80955, -73.95905)   # W 120th St and Amsterdam Ave
+world.get_spectator().set_transform(Transform(here + Location(0, 0, 30)))
+world.wait_until_loaded()                               # map queries see loaded tiles
+spawns = m.get_spawn_points(center=here, radius=80)
+if not spawns:
+    raise SystemExit("no spawn point near the anchor")
+vehicle = world.try_spawn_actor(lib.filter("vehicle.*")[0], spawns[0])
+if vehicle is None:
+    raise SystemExit("no free vehicle slot")
 vehicle.set_autopilot(True)
```

- `Map.get_spawn_points(center=None, radius=150.0, spacing=30.0)` returns lane-centre poses inside the area the core has
  loaded; there is no whole-map spawn list. Choose a centre with `Map.geolocation_to_location(lat, lon)`, move the
  spectator over it (the core loads tiles around the spectator) and call `wait_until_loaded()` (default timeout 180 s).
  Called before the tiles arrive, it can return no spawn point.
- `spawn_actor` raises `unknown_blueprint`, `pool_full`, `no_traffic` or `no_walkers`. `try_spawn_actor` returns `None`
  instead of raising any `SpatialTwinError`.
- A CARLA model name is not a blueprint id here. Look ids up at run time with `lib.filter("vehicle.*")` and
  `lib.filter("walker.pedestrian.*")`.

### Blueprint ids

The library holds one `vehicle.<kind>` for each vehicle kind the core loads and one `walker.pedestrian.NNNN` for each
pedestrian variant. The kinds come from `KIND24` in `sim/sim/fleet24.js`, minus the ones `VH36_OUT` leaves out because
their model is below the quality bar (`core/sim/fleet.mjs` applies the same filter). On a default core that leaves 23
kinds:

| Group | Kinds |
|---|---|
| Cars | `taxi`, `taxi2`, `lincoln`, `suv`, `charger`, `mercedes`, `mini`, `taxinv200` (NV200 TLC cab), `nypd` (Ford Police Interceptor Utility), `police` |
| Vans and trucks | `van`, `cargovan`, `stepvan`, `boxtruck`, `boxtruck26`, `ambulance`, `firetruck` |
| Buses | `minibus`, `mtaxd40`, `mtalfs` (locals), `mtaxd60`, `mtalfsa`, `mtalfsal` (articulated) |

`impala`, `model3`, `auditt` and `mustang` are in `KIND24` but listed in `VH36_OUT`, so `vehicle.impala`, `vehicle.model3`,
`vehicle.auditt` and `vehicle.mustang` do not exist on a default core. Print the actual ids with
`[b.id for b in lib.filter("vehicle.*")]`; a kind whose model file is missing from `data/models/fleet24/` is also left
out.

| CARLA blueprint | `spatialtwin` blueprint | Note |
|---|---|---|
| `vehicle.*` | `vehicle.*` | same prefix, different model set |
| `vehicle.lincoln.mkz_2017`, `vehicle.lincoln.mkz_2020` | `vehicle.lincoln` | both Lincoln generations map to one kind |
| `vehicle.dodge.charger_2020` | `vehicle.charger` | direct replacement |
| `vehicle.dodge.charger_police`, `vehicle.dodge.charger_police_2020` | `vehicle.police` | direct replacement |
| `vehicle.ford.crown` | `vehicle.taxi` or `vehicle.police` | the Crown Victoria body is the taxi; pick by livery |
| `vehicle.mercedes.coupe`, `vehicle.mercedes.coupe_2020` | `vehicle.mercedes` | direct replacement |
| `vehicle.mini.cooper_s`, `vehicle.mini.cooper_s_2021` | `vehicle.mini` | direct replacement |
| `vehicle.nissan.patrol`, `vehicle.nissan.patrol_2021`, `vehicle.jeep.wrangler_rubicon` | `vehicle.suv` | no 1:1 body; an SUV silhouette |
| `vehicle.mercedes.sprinter` | `vehicle.van` | direct replacement |
| `vehicle.ford.ambulance` | `vehicle.ambulance` | direct replacement |
| `vehicle.carlamotors.firetruck` | `vehicle.firetruck` | direct replacement |
| `vehicle.tesla.model3`, `vehicle.audi.tt`, `vehicle.ford.mustang`, `vehicle.chevrolet.impala` | `vehicle.mercedes`, `vehicle.charger` or `vehicle.lincoln` | no blueprint of their own on a default core (`VH36_OUT`); pick a car by silhouette |
| `vehicle.carlamotors.carlacola` | `vehicle.boxtruck` or `vehicle.van` | no branded box truck |
| `vehicle.tesla.cybertruck` | `vehicle.boxtruck` or `vehicle.suv` | no 1:1 body; choose by silhouette |
| `vehicle.micro.microlino` | `vehicle.mini` | small city car |
| `vehicle.audi.a2`, `vehicle.audi.etron`, `vehicle.bmw.grandtourer`, `vehicle.citroen.c3`, `vehicle.nissan.micra`, `vehicle.seat.leon`, `vehicle.toyota.prius`, `vehicle.volkswagen.t2`, `vehicle.volkswagen.t2_2021` | `vehicle.*` | no 1:1 body; pick a sedan, van or SUV kind |
| `vehicle.harley`, `vehicle.kawasaki.ninja`, `vehicle.vespa.zx125`, `vehicle.yamaha.yzf`, `vehicle.bh.crossbike`, `vehicle.gazelle.omafiets`, `vehicle.diamondback.century` | none | no motorcycle or bicycle blueprints; the `bicycle` semantic class exists |
| `walker.pedestrian.*` | `walker.pedestrian.NNNN` | one id per variant, no body-to-body mapping; choose randomly or by attributes (`gender`, `age`, `build`). With `serve.mjs --pedestrians procedural` the only walker is `walker.pedestrian.procedural` |
| `controller.ai.walker` | `controller.ai.walker` | same id; attach it to the walker |
| `sensor.camera.rgb`, `.depth`, `.semantic_segmentation`, `.instance_segmentation` | same ids | same names, different data classes and encodings |
| `sensor.camera.normals`, `.dvs`, `.optical_flow`, `*.wide_angle_lens` | none | no such cameras |
| `sensor.lidar.ray_cast`, `sensor.lidar.ray_cast_semantic`, `sensor.other.radar` | none | no point-cloud sensors |
| `sensor.other.gnss` | none | use `Map.transform_to_geolocation(actor.get_location())` |
| `sensor.other.imu`, `sensor.other.collision`, `sensor.other.lane_invasion` | none | no IMU, collision or lane-invasion events |
| `sensor.other.obstacle` | none | `Vehicle.get_obstacle_ahead(max_distance=30.0, width=2.2)` |
| `sensor.other.rss`, `sensor.other.v2x`, `sensor.other.v2x_custom` | none | no RSS or V2X |
| none | `sensor.camera.bounding_boxes` | label camera: `BoundingBoxes.labels`, no image |

Walker `outfit` is a bit mask (1 coat, 2 hoodie, 4 backpack, 8 bag, 16 phone, 32 umbrella); `speed` is in m/s. Each
vehicle kind has a `capacity` attribute, and each walker pool has a size; a spawn beyond either fails with `pool_full`.
The photoreal walker variants carry MetaHuman-derived licensing terms; see
[Licensing and data](/reference/licensing-and-data).

## 5. Rebuild the rig in the body frame

Sensor poses are relative to the parent actor in both APIs, but the body frame is mirrored. CARLA is x forward, y right,
z up; `spatialtwin` is x forward, y left, z up.

```diff
-offset = carla.Transform(carla.Location(x=2.0, z=1.4))
+offset = Transform(Location(2.0, 0.0, 1.4))     # x forward, y left, z up
```

| CARLA body-relative value | `spatialtwin` value | Rule |
|---|---|---|
| `Location(x=2.0, y=0.0, z=1.4)` | `Location(2.0, 0.0, 1.4)` | x and z unchanged; y = 0 stays 0 |
| `Location(x=0.0, y=0.6, z=1.4)` (camera on the right side) | `Location(0.0, -0.6, 1.4)` | y is negated |
| `Location(x=0.0, y=0.0, z=2.0)` (roof) | `Location(0.0, 0.0, 2.0)` | unchanged |
| `Rotation(pitch=-5, yaw=0, roll=0)` | `Rotation(pitch=-5, yaw=0, roll=0)` | pitch keeps its sign |
| `Rotation(pitch=0, yaw=10, roll=0)` | `Rotation(pitch=0, yaw=-10, roll=0)` | yaw is negated |
| `Rotation(pitch=0, yaw=0, roll=2)` | `Rotation(pitch=0, yaw=0, roll=-2)` | roll is negated |

The camera looks along +x in both APIs, and after the mirror it shows the same scene, so do not flip the image arrays.
Pixel bytes differ: CARLA images are BGRA, `spatialtwin` images are RGBA, 8 bits per channel.

Image size: the RGB camera always renders at the core's `--res` (default `1280x720`; `image_size_x` and `image_size_y` are
overwritten), while depth, semantic, instance and bounding-box cameras honour their own `image_size_x` and
`image_size_y`. A script that sets 1280×720 on both cameras and compares sizes can see two different sizes. Either leave
the sizes unset and compare each plane with its own `width` and `height`, or start the core yourself with
`node tools/core/serve.mjs --res 1280x720` and start the renderer with `run_omniverse.py --attach` (the launcher starts
its core at the default 1280×720).

Camera attributes:

| Attribute | Behaviour |
|---|---|
| `fov` | horizontal field of view in degrees, as in CARLA |
| `sensor_tick` | seconds between frames; 0 means every tick, as in CARLA |
| `amodal`, `min_pixels` | label cameras only (not in CARLA) |
| `exposure_mode`, `exposure_compensation`, `render_mode`, `samples_per_pixel` | RGB camera only (not in CARLA) |
| lens distortion and RGB post-process attributes | no counterpart |

Cameras with the same parent, relative transform, `fov` and image size share one capture per tick, so place a rig at one
pose where the script does not need parallax.

## 6. Replace the callbacks and the save calls

`listen(callback)` keeps its shape: one `SensorData` object per delivery. The data classes and save calls differ:

```diff
-rgb.listen(lambda image: image.save_to_disk("out/rgb/%06d.png" % image.frame))
-sem.listen(lambda image: image.save_to_disk("out/sem/%06d.png" % image.frame,
-                                            carla.ColorConverter.CityScapesPalette))
+latest = {}
+rgb.listen(lambda data: latest.__setitem__("rgb", data))
+sem.listen(lambda data: latest.__setitem__("sem", data))
```

| CARLA call | `spatialtwin` call | Note |
|---|---|---|
| `image.save_to_disk(path)` | `image.save_to_disk(path)` | RGB `Image`; the PNG is written as RGB, `alpha=True` writes RGBA |
| `image.save_to_disk(path, carla.ColorConverter.Raw)` | `image.save_to_disk(path)` | no converter argument |
| `semantic.save_to_disk(path, carla.ColorConverter.CityScapesPalette)` | `semantic.save_to_disk(path)` | `colorize=True` is the default; `colorize=False` writes raw class ids as an 8-bit gray PNG. The palette is the 37-class table of `World.get_semantic_classes()` |
| `depth.save_to_disk(path, carla.ColorConverter.Depth)` | `depth.save_to_disk(path)` | `DepthImage` is float32 metres; the extension selects `.pfm` (exact), `.npy` (numpy) or `.png` (16-bit millimetres, clipped at 65.535 m) |
| `instance.save_to_disk(path)` | `instance.save_to_disk(path)` | writes the instance code image as PNG and the labels as JSON next to it; `labels=False` skips the JSON |
| `image.convert(converter)` | none | use `raw_data`, `to_numpy()`, `instance_ids()` or `mask()` |
| `image.frame`, `image.timestamp`, `image.transform` | `data.frame`, `data.timestamp`, `data.transform` | simulation frame, simulated seconds, sensor world pose |

A `sensor.camera.bounding_boxes` listener receives `BoundingBoxes`. Its `labels` are `ObjectLabel` rows with the visible
`bbox` `[x, y, w, h]`, `amodal_bbox` and `occlusion` (set `amodal` > 0), `truncated`, `area`, `class_id`, `class_name`,
`actor_id`, and `location`, `yaw` and `extent` for the 3D pose. See [How to get bounding boxes](/how-to/get-bounding-boxes).

## 7. Tick, then save

When `world.tick()` returns, every listening sensor that was due on that step has already delivered. Collect in the
callback, save after the tick, and the frame numbers match:

```diff
-try:
-    for _ in range(200):
-        world.tick()
+try:
+    for _ in range(200):
+        frame = world.tick()
+        assert latest["rgb"].frame == latest["sem"].frame == frame
+        latest["rgb"].save_to_disk("out/rgb/%06d.png" % frame)
+        latest["sem"].save_to_disk("out/sem/%06d.png" % frame)
 finally:
     sem.destroy()
     rgb.destroy()
     vehicle.destroy()
     world.apply_settings(original)
+    client.close()
```

`world.tick(seconds=None, raise_on_sensor_error=False)` returns the new frame number. `seconds` bounds the wait; the default
is the client timeout (CARLA's is 10 s). `World.last_tick` keeps the whole reply, including `last_tick["timing"]["sensors"]`:
one row per failed sensor with the sensor id, its `type_id`, the error and the outputs it needed.

| Case | Result |
|---|---|
| a listening sensor needs an output the attached renderer does not serve | `tick()` raises `SpatialTwinError('needs_renderer')`; sensors that were served still delivered |
| a transient capture failure (`renderer_timeout`, `renderer_exiting`, `renderer_gone`, `internal`) | `tick()` does not raise; the row stays in `last_tick["timing"]["sensors"]` and that sensor delivers nothing for the frame |
| `tick(raise_on_sensor_error=True)` | raises for every capture failure |
| a sensor with `sensor_tick` > 0 | delivers only on its own interval, so compare `latest[key].frame` with the tick frame only on iterations where it delivered |

So `latest` may lack a key on an iteration unless the script checks `last_tick` first.

In asynchronous mode `world.tick()` raises `not_synchronous`; read state with `World.get_snapshot()` instead.

## 8. Convert coordinates, yaw and controls

Do not convert an absolute CARLA pose. CARLA's x and y are map-relative; `spatialtwin` x and y are metres east and north
of a fixed origin at 40.7831 N, 73.9712 W (the Manhattan grid). Spawn from `Map.get_spawn_points()` or from a
geographic anchor:

```python
here = world.get_map().geolocation_to_location(40.80955, -73.95905)
pose = Transform(here + Location(0, -20, 8), Rotation(pitch=-12, yaw=90))  # 20 m south, 8 m up, facing north
```

To reuse a CARLA trajectory deliberately, from a source map whose +X is north, pick an anchor `(x0, y0, z0)` and convert:
`east = y_c − y0`, `north = x_c − x0`, `z = z_c − z0`, `yaw = 90° − yaw_c`. That assumes the source map's orientation;
without it, derive the heading from the lane or the direction of travel.

| Value | CARLA | `spatialtwin` | Conversion |
|---|---|---|---|
| World position | x forward, y right, metres | x east, y north, metres | re-anchor; the axes differ |
| World yaw | degrees from +X, positive clockwise | degrees from east, positive counter-clockwise | `yaw_v = 90 − yaw_c` only for a north-aligned source map; otherwise recompute |
| Body offset | x forward, y right, z up | x forward, y left, z up | `(x, −y, z)` |
| Body rotation | pitch, yaw, roll | pitch, yaw, roll | `(pitch, −yaw, −roll)` |
| `VehicleControl.steer` | −1 left to 1 right | −1 left to 1 right | no change; positive turns right in both |
| `WalkerControl.direction` | world-frame vector | world-frame vector | convert the world components; z is ignored |
| `Actor.get_velocity()` | world-frame m/s | world-frame m/s (east, north, up) | convert components if a consumer expects CARLA axes |
| Camera image | right = +y (body right) | right = −y (body left) | after the y mirror the scene matches; do not flip the array |
| Depth | packed BGRA, 0–1 normalised × 1000 m | float32 metres | `DepthImage.to_numpy()`, no decode step |

Both constructors take `(pitch, yaw, roll)` in degrees, but CARLA applies them in a left-handed frame and `spatialtwin`
uses `R = Rz(yaw) · Ry(−pitch) · Rx(roll)` in a right-handed frame. Mirroring y reverses the rotation about z (yaw) and
about x (roll) and leaves the rotation about y (pitch) alone, which is why pitch keeps its sign. A pitch-only camera
needs no change; for combined yaw and roll, use the negation rule above rather than copying the numbers.

## 9. Convert the semantic ids

CARLA's semantic camera writes a tag 0–28 into the red channel, and `ColorConverter.CityScapesPalette` colours it.
`spatialtwin` writes one class id per pixel from a 37-class table (`0` to `36`, defined in
`tools/usd/omniverse/semantic_classes.json`) and colours it with that table's palette. The ids and several classes
differ, so a CARLA palette image and a `spatialtwin` colourised image are not interchangeable. Read the rows from
`World.get_semantic_classes()`; the full table is on [Semantic classes](/reference/semantic-classes).

| CARLA tag | CARLA name | `spatialtwin` class | Note |
|---:|---|---|---|
| 0 | Unlabeled | `0 unlabeled` | same id |
| 1 | Roads | `3 road` | renumbered |
| 2 | SideWalks | `4 sidewalk` | renumbered |
| 3 | Building | `2 building` | renumbered |
| 4 | Wall | none | no wall class; free-standing walls are unlabelled, walls attached to a building are `building` |
| 5 | Fence | none | no fence class |
| 6 | Pole | `24 traffic_signal`, `26 street_sign`, `27 street_light` | split by prop kind; no generic pole |
| 7 | TrafficLight | `24 traffic_signal` | masts, heads and lenses; `25 pedestrian_signal` is the pedestrian signal |
| 8 | TrafficSign | `26 street_sign` | renamed |
| 9 | Vegetation | `17 vegetation` | renumbered |
| 10 | Terrain | `15 terrain` | renumbered |
| 11 | Sky | `1 sky` | renumbered |
| 12 | Pedestrian | `23 pedestrian` | renumbered |
| 13 | Rider | none | riders are not a separate class |
| 14 | Car | `19 car` | `vehicle.van`, `vehicle.ambulance`, `vehicle.firetruck` and `vehicle.boxtruck` are class `21 truck` (`vehClass` in `sim/api/bridge.js`) |
| 15 | Truck | `21 truck` | renumbered |
| 16 | Bus | `20 bus` | only the `bus` and `minibus` kinds |
| 17 | Train | none | no train class; the track is `36 rail_track` |
| 18 | Motorcycle | none | no motorcycle class |
| 19 | Bicycle | `22 bicycle` | where bicycle geometry exists |
| 20 | Static | `27 street_light`, `28 hydrant`, `29 street_furniture`, `30 bus_shelter`, `31 subway_entrance`, `32 scaffold`, `33 building_appurtenance`, `34 roof_structure` | split by prop kind; no catch-all static class |
| 21 | Dynamic | none | no dynamic-prop class |
| 22 | Other | none | no catch-all; a pixel is a specific class or `0 unlabeled` |
| 23 | Water | `18 water` | renumbered |
| 24 | RoadLine | `6 road_marking`, `7 crosswalk`, `8 lane_marking_yellow` | split by paint colour and crosswalk geometry |
| 25 | Ground | none | no generic ground class; road, sidewalk, terrain, plaza and footpath are separate |
| 26 | Bridge | `35 bridge` | renumbered |
| 27 | RailTrack | `36 rail_track` | renumbered |
| 28 | GuardRail | none | no guard-rail class |

Two encodings also differ:

- Semantic plane: CARLA packs the tag into the red byte of a BGRA image. `SemanticSegmentationImage` is one 8-bit plane:
  `raw_data[y * width + x]` is the class id, and `to_numpy()` has shape `(H, W)`.
- Instance plane: CARLA packs `red = semantic tag`, `green` and `blue` = low and high byte of a 16-bit instance id.
  `spatialtwin` packs a 24-bit code into RGB, and `id = code × 5029001 mod 2^24`; 0 is background or stuff.
  `InstanceSegmentationImage.instance_ids()` returns the decoded `(H, W)` ids and `mask(label_or_id)` one object's mask.
  `ObjectLabel.id` is the decoded id; `ObjectLabel.actor_id` is the API actor id, or 0 for background.

`ColorConverter` does not exist. `SemanticSegmentationImage.colorize()` returns palette RGB bytes, and
`save_to_disk(path, colorize=True)` writes them.

## 10. Handle the error cases

| Situation | What happens |
|---|---|
| `BlueprintLibrary.find(id)` has no such id (for example `sensor.lidar.ray_cast`) | local `KeyError` before any server call |
| `world.spawn_actor()` with a raw id that is not a blueprint | `unknown_blueprint`; `try_spawn_actor()` returns `None` |
| the vehicle kind's `capacity` or the walker pool is exhausted | `pool_full`; `try_spawn_actor()` returns `None` |
| the traffic or pedestrian simulation is not running | `no_traffic` or `no_walkers` |
| `set_autopilot(True)` on a vehicle more than 12 m from a lane it may drive | `off_road` |
| `apply_control` or `set_target_velocity` on a vehicle whose autopilot is on | `autopilot` |
| `world.tick()` in asynchronous mode | `not_synchronous` |
| a listening sensor needs outputs the renderer does not serve | `sensor.listen()` raises `needs_renderer` when no renderer is attached; otherwise `world.tick()` raises it for that sensor (step 7) |
| `Map.get_surface(location)` where the tile has no surface answer | no exception: returns `{height, kind: None, road: None}`; `height` can still be the terrain height. Test `kind` before using it |
| `Map.get_surface(None)`, or any method given `None` for a `Location` | client-side `TypeError`; nothing is sent |
| a non-finite coordinate (`NaN`, `Inf`) in any request | `ValueError` naming the field, before anything is sent |
| `Map.get_waypoint(location, ...)` finds no loaded lane within `max_distance` | returns `None` |
| `Map.plan_walk_route()` or `WalkerAIController.go_to_location()` finds no path | `no_route` (usually the end tiles are not loaded) |
| `set_weather()` with a `time_of_day` other than `day`, `golden`, `dusk`, `night` | `bad_weather` |
| `stop_take()` with no recording in progress | `no_take` |
| the server is gone, or a call exceeds its timeout | `ConnectionClosed` or `TimeoutError` |

The full code list is on [Errors](/reference/errors); which outputs each backend serves is on
[API on the core and the Omniverse renderer](/reference/api-per-backend).

## 11. Run the shipped examples to check the port

From `PythonAPI/examples`, with a core and renderer running:

```bash
cd PythonAPI/examples
python quickstart.py --frames 5 --out _out/port_check/quickstart
python data_collection/record_sequence.py --frames 5 --out _out/port_check/sequence
python data_collection/sensor_suite.py --out _out/port_check/suite
python generate_traffic.py --seconds 5
```

| Example | What it shows |
|---|---|
| `quickstart.py` | connect, settings, map, spawn, autopilot and one camera |
| `data_collection/record_sequence.py` | the closest template for a data-collection port: one autopilot vehicle, four cameras at one pose, per-frame RGB, depth, semantic and instance files, plus `poses.jsonl`, `tracks.json` and `coco.json` |
| `data_collection/sensor_suite.py` | decoding class ids and instance ids, and class masks |
| `generate_traffic.py` | spawning many vehicles and walkers (no camera) |

The port is done when all of these hold:

- No `import carla` remains and no call passes a `ColorConverter`.
- Every blueprint id resolves through `lib.find()` or `lib.filter()`.
- Each listening sensor's `data.frame` equals the frame returned by the same `world.tick()`, and
  `World.last_tick["timing"]["sensors"]` has no failure row.
- Semantic ids are in `0` to `36`, and names come from `World.get_semantic_classes()`.
- Depth values are metres (a road pixel is tens of metres, not a 0–1 fraction).
- Image sizes are compared per plane (step 5).
- The teardown destroys the sensors and the vehicle, restores `original` settings and closes the client.
- Where the script can hit them, the error cases of step 10 are handled, especially `None` from `get_waypoint` and
  `try_spawn_actor`, and `get_surface()["kind"]`.

Next pages for dataset ports: [How to record a dataset](/how-to/record-a-dataset),
[How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth),
[How to spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle),
[How to control walkers](/how-to/control-walkers) and [How to decode segmentation](/how-to/decode-segmentation).

## 12. The complete conversion

Steps 2 to 7 applied to a CARLA script that spawns one autopilot vehicle, attaches an RGB and a semantic camera at one
offset and saves 200 frames of each. This is the converted script, ready to run:

```python
# valdrada_collect.py
import os

import spatialtwin
from spatialtwin import Location, Transform

client = spatialtwin.Client("127.0.0.1", 2000)
client.set_timeout(120.0)
world = client.get_world()
original = world.get_settings()

settings = spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)
world.apply_settings(settings)

lib = world.get_blueprint_library()
m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)   # W 120th St and Amsterdam Ave
world.get_spectator().set_transform(Transform(here + Location(0, 0, 30)))
world.wait_until_loaded()                               # map queries see loaded tiles
spawns = m.get_spawn_points(center=here, radius=80)
if not spawns:
    raise SystemExit("no spawn point near the anchor")
vehicle = world.try_spawn_actor(lib.filter("vehicle.*")[0], spawns[0])
if vehicle is None:
    raise SystemExit("no free vehicle slot")
vehicle.set_autopilot(True)

offset = Transform(Location(2.0, 0.0, 1.4))             # x forward, y left, z up
rgb_bp = lib.find("sensor.camera.rgb")
rgb_bp.set_attribute("fov", 90)                         # RGB renders at server --res
rgb = world.spawn_actor(rgb_bp, offset, attach_to=vehicle)

sem_bp = lib.find("sensor.camera.semantic_segmentation")
sem = world.spawn_actor(sem_bp, offset, attach_to=vehicle)

os.makedirs("out/rgb", exist_ok=True)
os.makedirs("out/sem", exist_ok=True)
latest = {}
rgb.listen(lambda data: latest.__setitem__("rgb", data))
sem.listen(lambda data: latest.__setitem__("sem", data))

try:
    for _ in range(200):
        frame = world.tick()                             # every due sensor has delivered
        assert latest["rgb"].frame == latest["sem"].frame == frame
        latest["rgb"].save_to_disk("out/rgb/%06d.png" % frame)
        latest["sem"].save_to_disk("out/sem/%06d.png" % frame)   # class palette
finally:
    sem.destroy()
    rgb.destroy()
    vehicle.destroy()
    world.apply_settings(original)
    client.close()
```

The RGB plane is at the core's `--res` (default 1280×720; step 5). Core options are on
[CLI and environment](/reference/cli-and-env).
