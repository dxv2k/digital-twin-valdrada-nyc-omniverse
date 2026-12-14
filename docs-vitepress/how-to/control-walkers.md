---
title: How to control walkers
kind: how-to
---

# How to control walkers

Goal: spawn a pedestrian with `world.spawn_actor`, make it walk to a point along sidewalks and crosswalks with a
`controller.ai.walker` attached to it, then take over with `WalkerControl` for an exact heading and speed. The core
(`sim/api/bridge.js`) moves the walker; the renderer only draws it.

```mermaid
stateDiagram-v2
  [*] --> stopped: spawn controller.ai.walker with attach_to=walker
  stopped --> idle: ai.start()
  idle --> walking: ai.go_to_location(target)
  stopped --> walking: ai.go_to_location(target)
  walking --> walking: go_to_location again
  walking --> arrived: within 0.35 m of the last route point
  arrived --> walking: go_to_location again
  walking --> stopped: walker.apply_control(...) or ai.stop()
  arrived --> stopped: walker.apply_control(...)
```

![Four API walkers approaching on a west sidewalk at pedestrian height, with ambient pedestrians and a fire hydrant](/img/howto/walkers-showcase.jpg)

*Omniverse showcase run, view 2 ("Sidewalk, pedestrian height"), frame 18. Four walkers spawned through the API walk
toward the camera; the other pedestrians are the core's ambient crowd, which has no actor id a script can call. Kit
draws Rocketbox bodies.*

## Prerequisites

The core is running on port 2000 (`node tools/core/serve.mjs --port 2000`, or `tools/usd/omniverse/run_omniverse.py`
if you want to see the walker) and `spatialtwin` is installed. Walking needs no renderer.

## 1. Spawn on a corner

```python
import spatialtwin
from spatialtwin import Location, Rotation, Transform

client = spatialtwin.Client("127.0.0.1", 2000)
client.set_timeout(120.0)
world = client.get_world()
original = world.get_settings()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)
world.get_spectator().set_transform(Transform(here + Location(0, 0, 30)))
world.wait_until_loaded()
junction = m.get_junctions(center=here, radius=60)[0]

lib = world.get_blueprint_library()
walker_bp = list(lib.filter("walker.pedestrian.*"))[0]
corner = junction.location + Location(12, -12, 0)
walker = world.spawn_actor(walker_bp, Transform(corner, Rotation(yaw=61)))
```

`spawn_actor` puts the walker on the ground under `corner` and returns a `Walker`. The blueprint ids are
`walker.pedestrian.0000`, `0001` and so on, one id per CARLA pedestrian variant in the core's pedestrian table
(`variants` in `sim/api/bridge.js`; the renderer draws a Rocketbox body for each), or the single
`walker.pedestrian.procedural` when the core runs with `--pedestrians procedural`. Expected: no output.

## 2. Give it a route

```python
ai = world.spawn_actor(lib.find("controller.ai.walker"), Transform(), attach_to=walker)
ai.start()
ai.set_max_speed(1.4)                                  # m/s, clamped to 0.1 .. 6
target = junction.location + Location(-14, 14, 0)      # the opposite corner
path = ai.go_to_location(target)
print("route", len(path), "points, state", ai.get_state())

for _ in range(200):
    world.tick()
print("state", ai.get_state(), "at", walker.get_location())
```

`ai.start()` only sets the state to `idle`; `go_to_location` sets `walking` whether or not `start()` was called. It
plans in `walkRoute` (`sim/api/bridge.js`):

1. Build a graph from every sidewalk edge of the pedestrian simulation (`sim/sim/peds.js`), plus a crossing link from
   each edge end to the two nearest other edge ends 5 to 34 m away.
2. Snap the walker's position and `target` to the nearest sidewalk edge.
3. Run A* and return the polyline. `go_to_location` returns it as a list of `Location`.

Each tick the walker moves along the polyline at the controller's speed. A leg that crosses the carriageway starts only
when the walk signal leaves enough time to finish it (the crossing time plus 5 s) and no car is in the way.

Expected output: `route <n> points, state walking`. The two corners are about 37 m apart in a straight line and 200 ticks
(10 simulated seconds) at 1.4 m/s cover at most 14 m of the route, so the second line is `state walking at` followed by
a location within 14 m of the start corner (less if the walker waits at a signal). Loop `world.tick()` until
`ai.get_state() == "arrived"` to reach the target.

## 3. Send it somewhere else

```python
if ai.get_state() == "arrived":
    ai.go_to_location(junction.location + Location(14, -14, 0))
```

`go_to_location(location, direct=True)` skips the graph and walks a straight line to the point, over anything in
between. `m.plan_walk_route(start, end)` returns `(length_m, points)` for any two points without moving anyone.

## 4. Take direct control

```python
from spatialtwin import WalkerControl

walker.apply_control(WalkerControl(direction=target - walker.get_location(), speed=1.4))
for _ in range(40):
    world.tick()
walker.apply_control(WalkerControl(speed=0.0))          # stand still
```

Only the x and y of `direction` are used; the core normalises them. `speed` is metres per second (default 1.3).
`apply_control` discards the controller's route and sets its state to `stopped`. The walker then walks every tick in
that direction until you send another control; nothing stops it at buildings or kerbs unless it was spawned with
`role_name` `hero`, which adds collisions with buildings, street furniture and cars.

## 5. Clean up

```python
ai.destroy()
walker.destroy()
world.apply_settings(original)
client.close()
```

Put this in a `finally`: walkers stay in the world after the client disconnects.

## When it fails

| Symptom | Cause | Fix |
|---|---|---|
| `SpatialTwinError: no_route` from `go_to_location` or `plan_walk_route` | no sidewalk edges are loaded near the start or the end | move the spectator near the points, call `world.wait_until_loaded()`, try again |
| `SpatialTwinError: unknown_blueprint` when spawning | the blueprint id does not exist in this core (`--pedestrians procedural` has only `walker.pedestrian.procedural`) | take the id from `lib.filter("walker.pedestrian.*")` |
| `SpatialTwinError: pool_full` | every walker slot is in use | destroy walkers you no longer need |
| `ai.get_state()` is `stopped` after a route was set | a `WalkerControl` or `ai.stop()` came after `go_to_location`; both clear the route | call `go_to_location` again |
| The walker stands still at a kerb | it is waiting for a walk signal or for a car to pass | keep ticking |

## Variations

| Goal | How |
|---|---|
| Many walkers | spawn a walker, attach a controller, `start()`, then `go_to_location(rng.choice(corners))`; see `PythonAPI/examples/tutorials/record_dataset.py` |
| Walk the route yourself | `length, points = m.plan_walk_route(start, end)`, then send a `WalkerControl` toward each point |
| Different speed | `ai.set_max_speed(1.2)` for a routed walker; `speed` in `WalkerControl` for a controlled one |
| Which bodies are drawn | the Omniverse renderer draws Rocketbox bodies (MIT) for every walker blueprint and never the CARLA-derived peds24 bodies ([Licensing and data](/reference/licensing-and-data)); `--pedestrians procedural` on the core leaves one blueprint, `walker.pedestrian.procedural` |
| Follow the walker with the spectator | `world.get_spectator().follow(walker, "third")` (`"first"` for the walker's eyes) |

`Walker` and `WalkerAIController` are documented in [Python API: Actors](/reference/python-api/actors).
