---
title: "How to port a CARLA script to Valdrada"
kind: how-to
---

# How to port a CARLA script to Valdrada

Goal: take a CARLA 0.9.15/0.9.16 Python script that spawns a vehicle, attaches RGB and semantic cameras, listens for
frames, ticks in synchronous mode and saves images, and make it run against `spatialtwin` with the same outputs. The
conversion is mostly mechanical, but four things must change: blueprint ids, the body-frame offset of the rig, the
semantic id plane, and the save calls. Everything else either keeps its name or is listed as unsupported on
[CARLA and Valdrada API compared](/reference/carla-vs-valdrada).

Before starting, the Valdrada server must be listening on port 2000 and the package importable (a source checkout plus
`PYTHONPATH=PythonAPI`, or the wheel). The reference client shape is on
[Python API: Client and World](/reference/python-api/client-and-world); the five cameras are on
[Python API: Sensors](/reference/python-api/sensors).

![Porting order](/diagrams/api-port-workflow.svg)

*The order of work. Each step is independent enough to verify before moving on.*

## 1. Inventory what the script actually uses

Search the script for `carla.` and for blueprint ids, then mark each surface against
[CARLA and Valdrada API compared](/reference/carla-vs-valdrada). The CARLA side of that page cites the
[Python API](https://carla.readthedocs.io/en/latest/python_api/) and
[sensor reference](https://carla.readthedocs.io/en/latest/ref_sensors/). A script that stays inside `Client`, `World`,
blueprints, the five cameras, `Vehicle`/`Walker` control and `Map` ports directly. A script that uses lidar, radar, IMU,
GNSS, collision or lane-invasion sensors, the Traffic Manager, traffic-light actors, batch commands, recorder replay,
`load_world`, physics control, walker bones or vehicle lights does not: those surfaces have no Valdrada counterpart, and
no amount of renaming will make them run. Decide up front whether the goal is a reduced script or a different sensor
plan.

The rest of this guide ports the common case: one autopilot vehicle, an RGB camera and a semantic camera on the same
pose, a synchronous loop, PNG output.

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

`Client(host, port, timeout=120.0)` uses `timeout` both to retry the initial TCP connection and as the default answer
timeout of later calls. `get_world()` waits for the page or core to finish loading; the first run compiles shaders and
can take a minute or two. `worker_threads` is accepted for CARLA-shaped call sites and ignored. The client is a
context manager, so `with spatialtwin.Client(...) as client:` also works.

## 3. Apply settings through a fresh `WorldSettings`

CARLA scripts usually mutate the object returned by `get_settings()`. Valdrada's `get_settings()` returns a fresh
`WorldSettings`, and `apply_settings()` sends only `synchronous_mode` and `fixed_delta_seconds`, so construct the
settings instead:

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

Keep `original` for the teardown. The names are the same, but the defaults are not: Valdrada defaults to
`synchronous_mode=True` and `fixed_delta_seconds=0.05`; CARLA defaults to `False` and `0.0`. The server clamps the step
to 0.001–0.5 s. In synchronous mode the world advances only on `world.tick()`; in asynchronous mode `tick()` raises
`not_synchronous`. If the original script relied on an empty map, `world.set_ambient_traffic(vehicles=0, walkers=0)`
removes the city's background population; API-spawned actors are not affected.

## 4. Spawn from a Valdrada spawn point and translate the blueprint id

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

Three differences matter:

- `Map.get_spawn_points()` takes `center`, `radius` and `spacing` and returns lane-centre poses within the loaded area.
  There is no authored whole-map spawn list. Pick a centre with `Map.geolocation_to_location(lat, lon)` — the examples
  use `40.80955, -73.95905` (W 120th St and Amsterdam Ave) — then park the spectator over that centre and call
  `wait_until_loaded()`. Map queries only see streamed tiles; spawning before the tiles arrive can find no spawn point.
- `spawn_actor` raises `unknown_blueprint`, `pool_full`, `no_traffic` or `no_walkers`; `try_spawn_actor` turns any
  `SpatialTwinError` into `None`. CARLA's `spawn_actor` has no equivalent pool cap per kind.
- A CARLA model name is not a Valdrada blueprint id. Query the library and filter at runtime
  (`lib.filter("vehicle.*")`, `lib.filter("walker.pedestrian.*")`) rather than hardcoding a model.

### Blueprint id replacement

Valdrada's documented 0.2.0 fleet has 17 vehicle kinds: `vehicle.taxi`, `vehicle.taxi2`, `vehicle.lincoln`,
`vehicle.suv`, `vehicle.charger`, `vehicle.impala`, `vehicle.mercedes`, `vehicle.mini`, `vehicle.van`,
`vehicle.boxtruck`, `vehicle.police`, `vehicle.ambulance`, `vehicle.minibus`, `vehicle.firetruck`, `vehicle.model3`,
`vehicle.auditt`, `vehicle.mustang`. The server's loaded asset set is authoritative; a kind whose model is missing is
removed from the library.

| CARLA blueprint | Valdrada blueprint | Note |
|---|---|---|
| `vehicle.*` | `vehicle.*` | Same prefix; different model set. |
| `vehicle.tesla.model3` | `vehicle.model3` | Tesla Model 3. |
| `vehicle.lincoln.mkz_2017`, `vehicle.lincoln.mkz_2020` | `vehicle.lincoln` | Both Lincoln generations collapse to one kind. |
| `vehicle.dodge.charger_2020` | `vehicle.charger` | Direct replacement. |
| `vehicle.dodge.charger_police`, `vehicle.dodge.charger_police_2020` | `vehicle.police` | Direct replacement. |
| `vehicle.ford.crown` | `vehicle.taxi` or `vehicle.police` | Crown Victoria is the taxi/police body; pick by livery. |
| `vehicle.mercedes.coupe`, `vehicle.mercedes.coupe_2020` | `vehicle.mercedes` | Direct replacement. |
| `vehicle.mini.cooper_s`, `vehicle.mini.cooper_s_2021` | `vehicle.mini` | Direct replacement. |
| `vehicle.nissan.patrol`, `vehicle.nissan.patrol_2021`, `vehicle.jeep.wrangler_rubicon` | `vehicle.suv` | No 1:1 body; an SUV silhouette. |
| `vehicle.mercedes.sprinter` | `vehicle.van` | Direct replacement. |
| `vehicle.ford.ambulance` | `vehicle.ambulance` | Direct replacement. |
| `vehicle.carlamotors.firetruck` | `vehicle.firetruck` | Direct replacement. |
| `vehicle.audi.tt` | `vehicle.auditt` | Direct replacement. |
| `vehicle.ford.mustang` | `vehicle.mustang` | The 1966 convertible; in traffic it only stands parked. |
| `vehicle.chevrolet.impala` | `vehicle.impala` | Direct replacement. |
| `vehicle.carlamotors.carlacola` | `vehicle.boxtruck` or `vehicle.van` | No branded box truck. |
| `vehicle.tesla.cybertruck` | `vehicle.boxtruck` or `vehicle.suv` | No 1:1 body; choose by silhouette. |
| `vehicle.micro.microlino` | `vehicle.mini` | Small city car. |
| `vehicle.audi.a2`, `vehicle.audi.etron`, `vehicle.bmw.grandtourer`, `vehicle.citroen.c3`, `vehicle.nissan.micra`, `vehicle.seat.leon`, `vehicle.toyota.prius`, `vehicle.volkswagen.t2`, `vehicle.volkswagen.t2_2021` | `vehicle.*` | No 1:1; pick a sedan/van/SUV kind and keep the class. |
| `vehicle.harley`, `vehicle.kawasaki.ninja`, `vehicle.vespa.zx125`, `vehicle.yamaha.yzf`, `vehicle.bh.crossbike`, `vehicle.gazelle.omafiets`, `vehicle.diamondback.century` | none | No motorcycles or bicycles in the API fleet; the `bicycle` semantic class exists but no bicycle blueprint is documented. |
| `walker.pedestrian.*` | `walker.pedestrian.NNNN` | Valdrada has `0000`–`0085` in the default library: 37 photoreal outfits and 49 Rocketbox bodies. No body-to-body mapping; choose randomly or by attributes. With `--pedestrians procedural` the only walker is `walker.pedestrian.procedural`. |
| `controller.ai.walker` | `controller.ai.walker` | Same id; attach to the walker. |
| `sensor.camera.rgb`, `.depth`, `.semantic_segmentation`, `.instance_segmentation` | same ids | Same names, different data classes and encodings. |
| `sensor.camera.normals`, `.dvs`, `.optical_flow`, `*.wide_angle_lens` | none | No such cameras. |
| `sensor.lidar.ray_cast`, `sensor.lidar.ray_cast_semantic`, `sensor.other.radar` | none | No point-cloud sensors. |
| `sensor.other.gnss` | none | Use `Map.transform_to_geolocation(actor.get_location())`. |
| `sensor.other.imu`, `sensor.other.collision`, `sensor.other.lane_invasion` | none | No IMU, collision or lane-invasion events. |
| `sensor.other.obstacle` | none | `Vehicle.get_obstacle_ahead(max_distance=30.0, width=2.2)`. |
| `sensor.other.rss`, `sensor.other.v2x`, `sensor.other.v2x_custom` | none | No RSS or V2X. |
| none | `sensor.camera.bounding_boxes` | Valdrada-only label camera: `BoundingBoxes.labels` without an image. |

Walker `outfit` is a bit mask (1 coat, 2 hoodie, 4 backpack, 8 bag, 16 phone, 32 umbrella); `speed` is m/s. A spawn
beyond a vehicle kind's `capacity` fails with `pool_full`, and a walker pool exhaustion does the same. The photoreal
walker variants carry MetaHuman-derived licensing terms; see [Licensing and data](/reference/licensing-and-data).

## 5. Rebuild the rig in Valdrada's body frame

The sensor pose is body-relative in both APIs, but the body frame is mirrored: CARLA is x forward, **y right**, z up;
Valdrada is x forward, **y left**, z up.

```diff
-offset = carla.Transform(carla.Location(x=2.0, z=1.4))
+offset = Transform(Location(2.0, 0.0, 1.4))     # x forward, y left, z up
```

| CARLA body-relative value | Valdrada value | Rule |
|---|---|---|
| `Location(x=2.0, y=0.0, z=1.4)` | `Location(2.0, 0.0, 1.4)` | x and z unchanged; y = 0 stays 0. |
| `Location(x=0.0, y=0.6, z=1.4)` (camera on the right side) | `Location(0.0, -0.6, 1.4)` | y is negated (right → left). |
| `Location(x=0.0, y=0.0, z=2.0)` (roof) | `Location(0.0, 0.0, 2.0)` | x and z unchanged. |
| `Rotation(pitch=-5, yaw=0, roll=0)` | `Rotation(pitch=-5, yaw=0, roll=0)` | Pitch keeps its sign for a level camera. |
| `Rotation(pitch=0, yaw=10, roll=0)` | `Rotation(pitch=0, yaw=-10, roll=0)` | Yaw is negated. |
| `Rotation(pitch=0, yaw=0, roll=2)` | `Rotation(pitch=0, yaw=0, roll=-2)` | Roll is negated. |

The camera looks along +x in both APIs; after the mirror the image shows the same physical scene, so image arrays are
not flipped. The byte order differs: CARLA is BGRA, Valdrada is RGBA 8-bit. The RGB camera always renders at the
server's `--res`; `image_size_x`/`image_size_y` affect label cameras (depth, semantic, instance, bounding boxes) only. A
port that sets 1280×720 on the RGB camera and then compares its size with the semantic camera's can therefore see two
different sizes. Either leave both at the server resolution or set the size only on the label cameras and compare each
plane with its own `width`/`height`.

Cameras with the same parent, relative transform, `fov` and image size share one capture per tick. Co-locate the rig
where the script does not need parallax. `fov` is horizontal degrees in both. `sensor_tick` keeps its meaning (seconds
between frames; 0 means every tick). CARLA's lens-distortion and RGB post-process attributes have no Valdrada
counterpart; `amodal`, `min_pixels`, `exposure_mode`, `exposure_compensation`, `render_mode` and
`samples_per_pixel` are Valdrada-only.

## 6. Replace the callbacks and the save calls

`listen(callback)` keeps its shape: one `SensorData` subclass per delivery. What arrives is different:

```diff
-rgb.listen(lambda image: image.save_to_disk("out/rgb/%06d.png" % image.frame))
-sem.listen(lambda image: image.save_to_disk("out/sem/%06d.png" % image.frame,
-                                            carla.ColorConverter.CityScapesPalette))
+latest = {}
+rgb.listen(lambda data: latest.__setitem__("rgb", data))
+sem.listen(lambda data: latest.__setitem__("sem", data))
```

| CARLA call | Valdrada call | Note |
|---|---|---|
| `image.save_to_disk(path)` | `image.save_to_disk(path)` | RGB `Image`; RGBA source, PNG written as RGB by default, `alpha=True` for RGBA. |
| `image.save_to_disk(path, carla.ColorConverter.Raw)` | `image.save_to_disk(path)` | No converter argument. |
| `semantic.save_to_disk(path, carla.ColorConverter.CityScapesPalette)` | `semantic.save_to_disk(path)` | `colorize=True` is the default; `colorize=False` writes raw class ids as an 8-bit gray PNG. The palette is Valdrada's 37-class table, not CARLA's. |
| `depth.save_to_disk(path, carla.ColorConverter.Depth)` | `depth.save_to_disk(path)` | `DepthImage` is float32 metres. Choose `.pfm` (exact), `.npy` (numpy) or `.png` (16-bit millimetres, saturating at 65.535 m) by extension. |
| `instance.save_to_disk(path)` | `instance.save_to_disk(path)` | Writes the instance code image as PNG and the labels as JSON next to it; `labels=False` suppresses the JSON. |
| `image.convert(converter)` | none | Consume `raw_data`, `to_numpy()`, `instance_ids()` or `mask()` directly. |
| `image.frame` | `data.frame` | Both are the simulation frame. |
| `image.timestamp` | `data.timestamp` | Both are simulated seconds. |
| `image.transform` | `data.transform` | Sensor world pose. |

A `sensor.camera.bounding_boxes` listener receives `BoundingBoxes`; its `labels` are `ObjectLabel` rows with visible
`bbox` `[x, y, w, h]`, optional `amodal_bbox` and `occlusion` (set `amodal` > 0), `truncated`, `area`, `class_id`,
`class_name`, `actor_id`, and `location`/`yaw`/`extent` for the 3D pose. There is no image in this sensor. See
[How to get bounding boxes](/how-to/get-bounding-boxes).

## 7. Drive the tick loop and save after the tick

Valdrada guarantees that every listening sensor due on a synchronous step has delivered before `world.tick()` returns.
That makes it safe to collect in the callback and save after the tick, which is how the frame numbers stay aligned:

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

`world.tick()` returns the new frame number (CARLA also returns one). Its optional `seconds` bounds the wait; the
default is the client timeout, not CARLA's 10 s. `World.last_tick` keeps the whole answer, including
`last_tick["timing"]["sensors"]`; if a sensor's capture failed, the row names the sensor, its `type_id`, the error and
the outputs that were missing. By default `tick()` raises `SpatialTwinError('needs_renderer')` only for a deterministic
capability gap of this client's sensors and lets transient failures stay in `last_tick`;
`tick(raise_on_sensor_error=True)` raises for every capture failure. A sensor that fails delivers no event for that
frame, so do not assume `latest` has every key on every iteration unless the port has checked for errors. The same
applies when the port sets `sensor_tick`: a sensor is due only on its own interval, so compare `latest[key].frame`
with the tick frame only on the iterations where that sensor delivered.

In asynchronous mode there is no `tick()` to raise: set `synchronous_mode=False`, poll `World.get_snapshot()` or read
state between deliveries, and expect a failed sensor to stay silent until a renderer that serves it attaches.

## 8. Translate coordinates, yaw and controls

The body-frame mirror is step 5. The world frame is a separate problem: CARLA's x/y are map-relative, Valdrada's x/y
are east/north from a fixed origin in New York. Do not transform an absolute CARLA pose into a Valdrada pose. Spawn from
`Map.get_spawn_points()` or from a geographic anchor:

```python
here = world.get_map().geolocation_to_location(40.80955, -73.95905)
pose = Transform(here + Location(0, -20, 8), Rotation(pitch=-12, yaw=90))  # 20 m south, 8 m up, facing north
```

If a CARLA trajectory on a map whose +X is north is being reused deliberately, anchor it and convert:
`east = y_c − y0`, `north = x_c − x0`, `z = z_c − z0`, `yaw = 90° − yaw_c`. That assumption belongs to the source map,
not to CARLA's API. Without it, derive the heading from the Valdrada lane or from the direction of travel.

| Value | CARLA | Valdrada | Conversion |
|---|---|---|---|
| World position | x forward, y right, metres | x east, y north, metres | Re-anchor; the axes are not the same. |
| World yaw | degrees from +X, positive clockwise | degrees from east, positive counter-clockwise | `yaw_v = 90 − yaw_c` only for a north-aligned source map; otherwise recompute. |
| Body offset | x forward, y right, z up | x forward, y left, z up | `(x, −y, z)`. |
| Body rotation | pitch, yaw, roll | pitch, yaw, roll | `(pitch, −yaw, −roll)`. |
| `VehicleControl.steer` | −1 left … 1 right | −1 left … 1 right | No sign change; positive turns right in both. |
| `WalkerControl.direction` | world-frame vector | world-frame vector | Convert the world components; z is ignored. |
| `Actor.get_velocity()` | world-frame m/s | world-frame m/s (ENU) | Convert components if a downstream consumer expects CARLA axes. |
| Camera image | right = +y (body right) | right = −y (body left) | After the y mirror the scene matches; do not flip the array. |
| Depth | packed BGRA, 0–1 normalized × 1000 m | float32 metres | `DepthImage.to_numpy()`, no decode step. |

Rotation order is a subtlety: both constructors take `(pitch, yaw, roll)` in degrees, but CARLA applies them in a
left-handed Unreal frame while Valdrada documents `R = Rz(yaw) · Ry(−pitch) · Rx(roll)` in a right-handed frame. For a
camera with only pitch (the common forward-looking rig), the sign carries over unchanged. For combined yaw/roll, use
the negation rule above rather than copying the numbers and expecting the same orientation.

## 9. Translate the semantic ids

CARLA's semantic camera writes a tag 0–28 into the red channel and `ColorConverter.CityScapesPalette` colours it.
Valdrada writes one class id per pixel from a 37-class table (`0`–`36`) and colours it with its own palette. A CARLA
`CityScapesPalette` image and a Valdrada colourised image are not interchangeable: the ids and several classes differ.
Get the authoritative rows from `World.get_semantic_classes()`; the table is also on
[Semantic classes](/reference/semantic-classes).

| CARLA tag | CARLA name | Valdrada class | Status |
|---:|---|---|---|
| 0 | Unlabeled | `0 unlabeled` | Same meaning, same id. |
| 1 | Roads | `3 road` | Renumbered. |
| 2 | SideWalks | `4 sidewalk` | Renumbered. |
| 3 | Building | `2 building` | Renumbered. |
| 4 | Wall | none | No wall class; free-standing walls are unlabelled, building-attached geometry is `building`. |
| 5 | Fence | none | No fence class. |
| 6 | Pole | `24 traffic_signal`, `26 street_sign`, `27 street_light` | Split by prop kind; no generic pole. |
| 7 | TrafficLight | `24 traffic_signal` | Renamed; includes masts, heads and lenses. |
| 8 | TrafficSign | `26 street_sign` | Renamed. |
| 9 | Vegetation | `17 vegetation` | Renumbered. |
| 10 | Terrain | `15 terrain` | Renumbered. |
| 11 | Sky | `1 sky` | Renumbered. |
| 12 | Pedestrian | `23 pedestrian` | Renumbered. |
| 13 | Rider | none | Riders are not a separate class. |
| 14 | Car | `19 car` | Vans may fall to `21 truck` under the kind-name rule. |
| 15 | Truck | `21 truck` | Renumbered. |
| 16 | Bus | `20 bus` | Only the literal `bus` and `minibus` kinds. |
| 17 | Train | none | No train class; the track is `36 rail_track`. |
| 18 | Motorcycle | none | No motorcycle class. |
| 19 | Bicycle | `22 bicycle` | Where bicycle geometry is present. |
| 20 | Static | `27 street_light`, `28 hydrant`, `29 street_furniture`, `30 bus_shelter`, `31 subway_entrance`, `32 scaffold`, `33 building_appurtenance`, `34 roof_structure` | Split by prop kind; no catch-all static class. |
| 21 | Dynamic | none | No dynamic-prop class. |
| 22 | Other | none | No catch-all; pixels arrive as a specific class or `0 unlabeled`. |
| 23 | Water | `18 water` | Renumbered. |
| 24 | RoadLine | `6 road_marking`, `7 crosswalk`, `8 lane_marking_yellow` | Split by paint colour and crosswalk geometry. |
| 25 | Ground | none | No generic ground class; road, sidewalk, terrain, plaza and footpath are separate. |
| 26 | Bridge | `35 bridge` | Renumbered. |
| 27 | RailTrack | `36 rail_track` | Renumbered. |
| 28 | GuardRail | none | No guard-rail class. |

Two encoding differences go with the table:

- **Semantic plane.** CARLA packs the tag into the red byte of a BGRA image. Valdrada's `SemanticSegmentationImage` is a
  single 8-bit plane: `raw_data[y * width + x]` is the class id, and `to_numpy()` is `(H, W)`.
- **Instance plane.** CARLA packs `red = semantic tag`, `green = low byte`, `blue = high byte` of a 16-bit instance id.
  Valdrada packs a 24-bit code into RGB and decodes `id = code × 5029001 mod 2^24`; `0` is background or stuff.
  `InstanceSegmentationImage.instance_ids()` returns the decoded `(H, W)` ids, and `mask(label_or_id)` returns one
  object's mask. `ObjectLabel.id` is the decoded id; `ObjectLabel.actor_id` is the API actor or 0 for background.

`ColorConverter` itself does not exist. `SemanticSegmentationImage.colorize()` returns palette RGB bytes;
`save_to_disk(path, colorize=True)` writes them, and `colorize=False` writes the raw class ids.

## 10. Handle the error cases

| Situation | What Valdrada does |
|---|---|
| The script resolves or spawns a blueprint that is not in the library (for example `sensor.lidar.ray_cast`) | `BlueprintLibrary.find()` raises a local `KeyError`; `world.spawn_actor()` with a raw id raises `unknown_blueprint`; `try_spawn_actor()` returns `None`. There is no "sensor exists but is unsupported" state. |
| The vehicle kind's `capacity` is exhausted, or the walker pool is full | `pool_full`; `try_spawn_actor` returns `None`. |
| Traffic or pedestrian simulation is not running | `no_traffic` / `no_walkers`. |
| `set_autopilot(True)` on a vehicle more than 12 m from a lane it may drive | `off_road`. |
| `apply_control` or `set_target_velocity` on a vehicle whose autopilot is on | `autopilot`. |
| `world.tick()` in asynchronous mode | `not_synchronous`. |
| A listening sensor needs outputs the chosen renderer does not serve | `sensor.listen()` raises `needs_renderer` on a headless core with no renderer; otherwise `world.tick()` raises it by default for that sensor. The served sensors in the same tick still deliver. `tick(raise_on_sensor_error=True)` also raises transient failures. |
| `Map.get_surface(location)` on a spot whose tile has no surface answer | It does **not** raise. It returns `{height, kind: None, road: None}`; `height` can still be the terrain height. Branch on `kind` before using it as a surface class. This is the only `get_surface` input that is answered rather than refused. |
| `Map.get_surface(None)` (or any method given `None` where a `Location` is expected) | A client-side `TypeError` (`cannot unpack non-iterable NoneType object`); nothing is sent. |
| `Map.get_surface` with a non-finite coordinate (`NaN`, `Inf`) | `ValueError` before anything is sent: `"map.get_surface: params.location.x is not a finite float (nan); NaN and Infinity cannot be sent"`. The same check covers every request, so a non-finite `Transform`, `Location` or `fixed_delta_seconds` never reaches the wire; the message names the offending field. |
| `Map.get_waypoint(location, ...)` finds no loaded lane within `max_distance` | Returns `None`. |
| `Map.plan_walk_route()` or `WalkerAIController.go_to_location()` has no path | Raises `no_route` (usual when the endpoint tiles have not streamed in). |
| `set_weather()` gets a `time_of_day` other than `day`, `golden`, `dusk`, `night` | `bad_weather`. |
| `BlueprintLibrary.find(id)` has no such id | Local `KeyError("no blueprint '<id>'")`, before any server call. |
| `stop_take()` with no recording in progress | `no_take`. |
| The server is gone or a call exceeds its timeout | `ConnectionClosed` or `TimeoutError`. |

The full code list, with the renderer codes, is on [Errors](/reference/errors). An output a renderer does not serve is
reported as `needs_renderer`; which outputs each backend serves is on
[API behaviour per backend](/reference/api-per-backend).

## 11. Verify the port runs

Run the shipped examples as templates and compare their outputs with the port:

```bash
cd PythonAPI/examples
python quickstart.py --frames 5 --out _out/port_check/quickstart
python data_collection/record_sequence.py --frames 5 --out _out/port_check/sequence
python data_collection/sensor_suite.py --out _out/port_check/suite
python generate_traffic.py --seconds 5
```

`quickstart.py` exercises connect, settings, map, spawn, autopilot and one camera. `record_sequence.py` is the closest
template for a data-collection port: one autopilot vehicle, four cameras at one pose, per-frame RGB, depth, semantic and
instance files, `poses.jsonl`, `tracks.json` and `coco.json`. `sensor_suite.py` shows the class-id and instance-id
decoding and the class masks.

A port is done when all of these hold:

- `import carla` is gone and no call passes a `ColorConverter`.
- Every blueprint id resolves through `lib.find()` or `lib.filter()`; unsupported model names have been replaced or
  removed, not left to fail at spawn.
- Every listening sensor's `data.frame` equals the frame returned by the same `world.tick()`, and
  `World.last_tick["timing"]["sensors"]` has no failure row.
- Semantic ids are in `0`–`36` and names come from `World.get_semantic_classes()`, not from CARLA tag numbers.
- Depth values are metres (a road pixel is tens of metres, not a 0–1 fraction or a 24-bit packed integer).
- Image sizes are the server resolution for RGB and the configured size for label cameras, and the two are compared
  per plane.
- The teardown destroys sensors, the vehicle, restores `original` settings and closes the client.
- The error cases in step 10 are handled where the script can hit them, especially `None` from `get_waypoint`,
  `try_spawn_actor` and `get_surface().kind`.

For dataset-shaped ports, the next pages are [How to record a dataset](/how-to/record-a-dataset),
[How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth),
[How to spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle),
[How to control walkers](/how-to/control-walkers) and [How to decode segmentation](/how-to/decode-segmentation).

## 12. The complete conversion

The unified diff of the running example:

```diff
--- carla_collect.py
+++ valdrada_collect.py
@@ -1,47 +1,53 @@
-# carla_collect.py - CARLA 0.9.15/0.9.16
+# valdrada_collect.py
 import os
 
-import carla
+import spatialtwin
+from spatialtwin import Location, Transform
 
-client = carla.Client("127.0.0.1", 2000)
-client.set_timeout(10.0)
+client = spatialtwin.Client("127.0.0.1", 2000)
+client.set_timeout(120.0)
 world = client.get_world()
-settings = world.get_settings()
-original = carla.WorldSettings(synchronous_mode=settings.synchronous_mode,
-                               fixed_delta_seconds=settings.fixed_delta_seconds)
+original = world.get_settings()
 
-settings.synchronous_mode = True
-settings.fixed_delta_seconds = 0.05
+settings = spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)
 world.apply_settings(settings)
 
 lib = world.get_blueprint_library()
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
 
-offset = carla.Transform(carla.Location(x=2.0, z=1.4))
+offset = Transform(Location(2.0, 0.0, 1.4))             # x forward, y left, z up
 rgb_bp = lib.find("sensor.camera.rgb")
-rgb_bp.set_attribute("image_size_x", "1280")
-rgb_bp.set_attribute("image_size_y", "720")
-rgb_bp.set_attribute("fov", "90")
+rgb_bp.set_attribute("fov", 90)                         # RGB renders at server --res
 rgb = world.spawn_actor(rgb_bp, offset, attach_to=vehicle)
 
 sem_bp = lib.find("sensor.camera.semantic_segmentation")
-sem_bp.set_attribute("image_size_x", "1280")
-sem_bp.set_attribute("image_size_y", "720")
 sem = world.spawn_actor(sem_bp, offset, attach_to=vehicle)
 
 os.makedirs("out/rgb", exist_ok=True)
 os.makedirs("out/sem", exist_ok=True)
-rgb.listen(lambda image: image.save_to_disk("out/rgb/%06d.png" % image.frame))
-sem.listen(lambda image: image.save_to_disk("out/sem/%06d.png" % image.frame,
-                                            carla.ColorConverter.CityScapesPalette))
+latest = {}
+rgb.listen(lambda data: latest.__setitem__("rgb", data))
+sem.listen(lambda data: latest.__setitem__("sem", data))
 
 try:
     for _ in range(200):
-        world.tick()
+        frame = world.tick()                             # every due sensor has delivered
+        assert latest["rgb"].frame == latest["sem"].frame == frame
+        latest["rgb"].save_to_disk("out/rgb/%06d.png" % frame)
+        latest["sem"].save_to_disk("out/sem/%06d.png" % frame)   # class palette
 finally:
     sem.destroy()
     rgb.destroy()
     vehicle.destroy()
     world.apply_settings(original)
+    client.close()
```

The same script after conversion, ready to run:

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

For a 1280×720 rig, start the server with its `--res 1280x720` option so RGB and the label planes agree, or accept the
server resolution and leave `image_size_x`/`image_size_y` unset. The server options are on
[CLI and environment](/reference/cli-and-env).
