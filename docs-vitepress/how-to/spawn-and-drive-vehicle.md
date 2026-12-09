---
title: How to spawn and drive a vehicle
kind: how-to
---

# How to spawn and drive a vehicle

Goal: spawn a car on a lane, drive it with throttle and brake, then hand it to the traffic simulation with a planned
turn.

## 1. Connect, load the junction, and pick a lane pose

```python
import spatialtwin
from spatialtwin import Location, Transform

client = spatialtwin.Client("127.0.0.1", 2000)
client.set_timeout(120.0)
world = client.get_world()
original, ambient = world.get_settings(), world.get_ambient_traffic()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)
world.get_spectator().set_transform(Transform(here + Location(0, 0, 30)))
world.wait_until_loaded()
junction = m.get_junctions(center=here, radius=60)[0]

points = m.get_spawn_points(center=junction.location, radius=80, spacing=20)
if not points:
    raise SystemExit("the lanes around the junction have not loaded")
```

`get_spawn_points` returns transforms on lane centres, facing the direction of travel. `get_waypoint(location,
heading=...)` gives one lane at a point when you need a specific road.

![A top-down lane diagram: a car on the eastbound lane centre, x forward and y left, and a left-turn route north up a side street; below, the manual, brake and autopilot timeline](/diagrams/howto-spawn-lane.svg)

*The frame the spawn pose uses: x is forward along the lane, y is left, and yaw is the heading. The route in step 4 is a
left turn at the junction, so the plan is a direction, not a waypoint list. The timeline is the three control modes in
order: manual throttle, brake, then the traffic simulation.*

## 2. Choose and configure the blueprint

```python
lib = world.get_blueprint_library()
bp = lib.find("vehicle.taxi2")                  # enumerate: [b.id for b in lib.filter("vehicle.*")]
bp.set_attribute("color", "247,181,0")          # r,g,b
bp.set_attribute("role_name", "hero")           # play-mode dynamics: collisions and speed-dependent steering
taxi = world.spawn_actor(bp, points[0])
print(taxi.id, taxi.get_transform(), "half sizes", taxi.bounding_box.extent)
```

Vehicles are placed on the ground under the transform's location; the rotation's yaw sets the heading. A spawn beyond
the blueprint's `capacity` fails with `pool_full`; use `world.try_spawn_actor(...)` to get `None` instead of an
exception. Vehicle methods and fields are in [Python API: Actors](/reference/python-api/actors); the actor model is
[Actors](/explanation/actors).

## 3. Drive manually

A freshly spawned vehicle is manual. `apply_control` stores a control that stays in force until the next call.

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

`throttle` and `brake` are 0–1, `steer` is −1..1 (positive turns right, up to 35° at the wheels), and
`reverse`/`hand_brake` are booleans. A manually driven car follows no lane and obeys no signal.

`get_obstacle_ahead(max_distance=40)` returns a corridor query ahead of the bumper:
`{distance, kind, actor_id, speed}` or `None`. `actor_id` is `0` for a background road user.

## 4. Hand it to the traffic simulation

```python
taxi.set_autopilot(True, route=["left"])        # turn left at the next junction that offers it
for _ in range(80):
    world.tick()
print("autopilot", round(taxi.get_speed(), 2), "m/s at", taxi.get_location())
```

`route` lists the turns to take at the next junctions (`"left"`, `"straight"`, `"right"`). At a junction without the
planned turn the car chooses its own way and keeps the plan for later.

![A chase view behind a yellow taxi on a city street, the taxi in its lane with traffic ahead](/img/howto/drive-chase.jpg)

*The autopilot result from the Omniverse `tutorial_drive_record.py` run, frame 73. The script spawns `vehicle.taxi2` at a
lane pose, calls `set_autopilot(True, route=["straight", "right"])`, and records from a chase camera 6.5 m behind and 3 m
above. Look at the lane position: the car is centred in its lane and the dark vehicle ahead is traffic, not part of
the ego car. This is the handoff in step 4, not a manual throttle frame.*

## 5. Clean up

```python
taxi.destroy()
world.set_ambient_traffic(vehicles=ambient["vehicles"], walkers=ambient["walkers"])
world.apply_settings(original)
client.close()
```

Wrap steps 3–5 in `try`/`finally` in a script: actors stay in the world after the client disconnects, and the settings
are server-wide and outlive the client.

## Adapt it

- **A specific direction from a specific point.** `wp = m.get_waypoint(point, heading=61)`, then spawn at
  `wp.transform`. Manhattan's avenues run uptown at about yaw 61.
- **A clean scene.** `world.set_ambient_traffic(vehicles=0, walkers=0)` removes the background population; API actors
  are never counted or removed, so restore the counts afterwards.
- **A route of several turns.** `taxi.set_autopilot(True, route=["straight", "left", "straight"])`.
- **Back to manual.** `taxi.set_autopilot(False)` returns a zeroed `VehicleControl`; then `apply_control` works again.
- **A chase view.** Attach a camera with `attach_to=taxi`; see
  [How to move a camera or attach it to an actor](/how-to/move-camera-and-attach).

::: warning Two ways to lose control
`apply_control` on an autopilot car raises `SpatialTwinError` with code `autopilot`; call `set_autopilot(False)` first.
`set_autopilot(True)` fails with `off_road` when the car is more than 12 m from a lane it can drive, and leaves the
car manual. Keep `try_spawn_actor` for pool and placement failures.
:::
