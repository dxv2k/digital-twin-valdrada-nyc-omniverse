---
title: How to spawn and drive a vehicle
kind: how-to
---

# How to spawn and drive a vehicle

Goal: put a taxi on a lane with `world.spawn_actor`, drive it with `VehicleControl` (throttle, brake, steer), then hand
it to the traffic simulation with `set_autopilot(True, route=[...])`. The core runs all of this; no renderer is needed
unless you also attach a camera.

```mermaid
stateDiagram-v2
  [*] --> manual: spawn_actor
  manual --> manual: apply_control, then tick
  manual --> autopilot: set_autopilot(True, route)
  autopilot --> manual: set_autopilot(False)
  manual --> manual: set_autopilot(True) fails with off_road
  autopilot --> autopilot: apply_control fails with autopilot
  manual --> [*]: destroy
  autopilot --> [*]: destroy
```

Prerequisites: a core running on port 2000 (`node tools/core/serve.mjs --port 2000`, or `run_omniverse.py`, see
[Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer)) and `spatialtwin` importable
([Migrate to spatialtwin](/how-to/migrate-to-spatialtwin) for the install).

## 1. Connect, load the junction, pick a lane pose

```python
import spatialtwin
from spatialtwin import Location, Transform

client = spatialtwin.Client("127.0.0.1", 2000)
client.set_timeout(120.0)
world = client.get_world()
original, ambient = world.get_settings(), world.get_ambient_traffic()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)       # W 120th St & Amsterdam Ave
world.get_spectator().set_transform(Transform(here + Location(0, 0, 30)))
world.wait_until_loaded()
junction = m.get_junctions(center=here, radius=60)[0]

points = m.get_spawn_points(center=junction.location, radius=80, spacing=20)
if not points:
    raise SystemExit("the lanes around the junction have not loaded")
```

| Call | What the core does |
|---|---|
| `apply_settings(...)` | synchronous mode: time advances only on `world.tick()`, 0.05 s per tick |
| `set_transform` on the spectator | moves the point the core loads tiles around |
| `wait_until_loaded()` | steps the loader, without advancing time, until the tiles, buildings and landmarks around the spectator are in (timeout 180 s) |
| `get_spawn_points(center, radius, spacing)` | one pose per lane every `spacing` metres, on lane centres and facing the direction of travel (`sim/api/bridge.js`, `spawnPoints`) |

`get_waypoint(location, heading=...)` returns the lane at a point when you need a specific road.

![A top-down lane diagram: a car on the eastbound lane centre, x forward and y left, and a left-turn route north up a side street; below, the manual, brake and autopilot timeline](/diagrams/howto-spawn-lane.svg)

*The spawn pose: x is forward along the lane, y is left, yaw is the heading. Below, the three control modes in order:
manual throttle, brake, autopilot with a left turn.*

## 2. Choose and configure the blueprint

```python
lib = world.get_blueprint_library()
bp = lib.find("vehicle.taxi2")                  # list all: [b.id for b in lib.filter("vehicle.*")]
bp.set_attribute("color", "247,181,0")          # r,g,b
taxi = world.spawn_actor(bp, points[0])
print(taxi.id, taxi.get_transform(), "half sizes", taxi.bounding_box.extent)
```

The core puts the vehicle on the ground under the transform's location and takes the heading from the yaw. Each
vehicle model has a fixed number of slots, shown as the blueprint attribute `capacity`; when all are in use,
`spawn_actor` raises `SpatialTwinError` with code `pool_full`, and `world.try_spawn_actor(...)` returns `None` instead.
Vehicle methods are in [Python API: Actors](/reference/python-api/actors); the actor model is in
[Actors](/explanation/actors).

## 3. Drive manually

A spawned vehicle is manual. `apply_control` stores a control that stays in force until the next call.

```python
from spatialtwin import VehicleControl

taxi.apply_control(VehicleControl(throttle=0.6))
for _ in range(40):
    world.tick()
print("speed", round(taxi.get_speed(), 2), "m/s; ahead:", taxi.get_obstacle_ahead(max_distance=40))

taxi.apply_control(VehicleControl(brake=1.0))
for _ in range(20):
    world.tick()
print("after braking", round(taxi.get_speed(), 2), "m/s")
```

Expect a speed of roughly 4 m/s after the first loop (throttle 0.6 gives 0.6 x 3.4 m/s² for 2 s, from the model in
`stepVehicle`, `sim/api/bridge.js`), `ahead: None` on an empty lane, and about 0 m/s after one second of full brake
(8 m/s² of braking). These values are computed from the model, not measured, and hold for the default bicycle model
only: a `hero` car (below) has different dynamics.

| `VehicleControl` field | Range | Effect |
|---|---|---|
| `throttle` | 0..1 | up to 3.4 m/s² forward, fading to 0 at 38 m/s (6 m/s in reverse) |
| `brake` | 0..1 | 8 m/s² at 1.0 |
| `hand_brake` | bool | adds 9 m/s² |
| `steer` | -1..1 | positive turns right; 35° at the wheels at 1.0 |
| `reverse` | bool | negative gear |

A manual car follows no lane and obeys no signal; it moves on a bicycle model on the ground surface. With
`bp.set_attribute("role_name", "hero")` before the spawn the core instead uses the play-mode body: the steering lock falls with speed (34° standing, about 5°
at 30 m/s), and kerbs, buildings, street furniture and other cars and pedestrians stop it.

`get_obstacle_ahead(max_distance=40)` looks into a corridor 2.2 m wide (`width`) in front of the bumper, covers every
vehicle and walker in the city, and returns `{distance, kind, actor_id, speed}` for the nearest one, or `None`.
`actor_id` is 0 for a background road user.

## 4. Hand it to the traffic simulation

```python
taxi.set_autopilot(True, route=["left"])        # turn left at the next junction that offers it
for _ in range(80):
    world.tick()
print("autopilot", round(taxi.get_speed(), 2), "m/s at", taxi.get_location())
```

1. The core finds the lane nearest the car within 12 m and snaps the car onto it. If there is none, `set_autopilot`
   raises code `off_road` and the car stays manual.
2. Each tick the traffic model drives it: lane following, distance to the car ahead, signals, yielding to walkers.
3. `route` is a list of `"left"`, `"straight"` or `"right"`. At each junction the car takes the first entry if the
   junction offers that turn, and drops it from the list. If the junction does not offer it, the car goes straight (or
   picks a random exit when straight is not possible) and keeps the entry for the next junction.

![A chase view behind a yellow taxi on a city street, the taxi in its lane with traffic ahead](/img/howto/drive-chase.jpg)

*A frame from a chase camera behind an autopilot taxi, drawn by the Omniverse renderer. The car is centred in its
lane; the dark vehicle ahead is background traffic.*

## 5. Clean up

```python
taxi.destroy()
world.set_ambient_traffic(vehicles=ambient["vehicles"], walkers=ambient["walkers"])
world.apply_settings(original)
client.close()
```

Put steps 3 to 5 in `try`/`finally`: the core keeps actors after your script disconnects, and the settings are
server-wide.

## Variations

| Goal | Code |
|---|---|
| Spawn on a given road and direction | `wp = m.get_waypoint(points[0].location, heading=61)`, then spawn at `wp.transform`. Avenues in Manhattan run uptown at about yaw 61 |
| Empty streets | `world.set_ambient_traffic(vehicles=0, walkers=0)`. API actors are not counted or removed; restore the counts afterwards |
| Several turns | `taxi.set_autopilot(True, route=["straight", "left", "straight"])` |
| Back to manual | `taxi.set_autopilot(False)` zeroes the control; `apply_control` works again |
| Chase camera | attach a camera with `attach_to=taxi`: [How to move a camera or attach it to an actor](/how-to/move-camera-and-attach) |

## When it fails

| Error | Cause | Fix |
|---|---|---|
| `autopilot` on `apply_control` | the car is on autopilot | `taxi.set_autopilot(False)` first |
| `off_road` on `set_autopilot` | no drivable lane within 12 m | spawn at a pose from `get_spawn_points`, or move the car with `set_transform` first |
| `pool_full` on `spawn_actor` | every slot of that model is in use | destroy an actor, pick another model, or use `try_spawn_actor` |
| `points` is empty | the tiles around the junction have not loaded | call `world.wait_until_loaded()` again |
| `IndexError` on `get_junctions(...)[0]` | no junction within 60 m of `here` | raise `radius` or choose another point |
