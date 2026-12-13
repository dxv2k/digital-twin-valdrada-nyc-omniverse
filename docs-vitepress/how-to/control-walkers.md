---
title: How to control walkers
kind: how-to
---

# How to control walkers

Goal: spawn a pedestrian, walk it to a point along sidewalks and crosswalks with the AI controller, and switch it to
direct control when you need an exact heading and speed.

![Four API walkers approaching on a west sidewalk at pedestrian height, with ambient pedestrians and a fire hydrant](/img/howto/walkers-showcase.jpg)

*The goal from the Omniverse showcase run, view 2 ("Sidewalk, pedestrian height"), frame 18. Four API walkers are
walking toward the camera; the ambient crowd and the man standing by the wall are not under script control. Look at the
feet: API and ambient walkers meet the pavement the same way, because they arrive in the same walker record. Kit draws
these bodies from the Rocketbox set, not the photoreal peds24 bodies. Only the API ones carry an actor id a script can
call.*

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
walker_bp = list(lib.filter("walker.pedestrian.*"))[0]      # variants depend on --pedestrians
corner = junction.location + Location(12, -12, 0)
walker = world.spawn_actor(walker_bp, Transform(corner, Rotation(yaw=61)))
```

Walkers are placed on the ground under the transform's location. With `--pedestrians procedural` there is one
blueprint, `walker.pedestrian.procedural`; with the photoreal bank there are many variants. `Walker` and
`WalkerAIController` are documented in [Python API: Actors](/reference/python-api/actors).

## 2. Give it a route

`controller.ai.walker` is a separate actor attached to the walker. It plans over the sidewalk and crosswalk graph.

```python
ai = world.spawn_actor(lib.find("controller.ai.walker"), Transform(), attach_to=walker)
ai.start()
ai.set_max_speed(1.4)                                  # m/s
target = junction.location + Location(-14, 14, 0)      # the opposite corner
path = ai.go_to_location(target)
print("route", len(path), "points, state", ai.get_state())

for _ in range(200):
    world.tick()
print("state", ai.get_state(), "at", walker.get_location())
```

`get_state()` is `stopped`, `idle`, `walking` or `arrived`. After 200 ticks (10 simulated seconds) the walker is
usually still en route; loop until `arrived` if you need the destination. At each crossing it waits at the kerb until
the walk signal leaves enough time and no car is in the way.

![A top-down corner: a walker route from the start corner along the sidewalk, across the crosswalk, and east to the target corner; boxes for the controller, state and direct control](/diagrams/howto-walkers-route.svg)

*The shape of `go_to_location`: plan on the sidewalk, cross at the crosswalk, continue on the far sidewalk. The planner
is the separate `controller.ai.walker` actor; direct `WalkerControl` replaces its route and sets the state to
`stopped`.*

![The original project's top-down path drawing: green and pink pedestrian routes on sidewalks and through a crosswalk, with yellow and blue vehicle paths](/img/howto/walkers-paths.jpg)

*The original project's path drawing (`docs-vitepress/assets/tutorials/actors_paths.jpg`), not this run. The green and pink lines
are pedestrian routes over the same sidewalk-and-crosswalk graph; the yellow and blue lines are vehicle paths. Look at
the green crossing: that is the kind of leg `go_to_location` plans, while a `direct=True` walk would cut straight
across.*

## 3. Re-route when it arrives

```python
if ai.get_state() == "arrived":
    ai.go_to_location(junction.location + Location(14, -14, 0))
```

`go_to_location(location, direct=True)` skips the graph and walks a straight line. If there is no sidewalk route it
raises `SpatialTwinError` with code `no_route`; that usually means the tiles around the start or end are not loaded.

## 4. Take direct control

```python
from spatialtwin import WalkerControl

walker.apply_control(WalkerControl(direction=target - walker.get_location(), speed=1.4))
for _ in range(40):
    world.tick()
walker.apply_control(WalkerControl(speed=0.0))          # stand still
```

Only the direction's x and y matter; the server normalises it. Direct control cancels the AI route and sets the
controller's state to `stopped`.

## 5. Clean up

```python
ai.destroy()
walker.destroy()
world.apply_settings(original)
client.close()
```

Destroying the walker destroys its controller, but destroying them explicitly keeps the order clear. Put step 5 in a
`finally` in a script: walkers stay in the world after the client disconnects.

## Adapt it

- **A route between two arbitrary points.** `length, points = m.plan_walk_route(start, end)` returns the sidewalk
  path; follow `points` with `WalkerControl` if you want frame-by-frame control.
- **Many walkers.** Spawn a walker, attach a controller, call `start()`, then `go_to_location(rng.choice(corners))`;
  see `PythonAPI/examples/tutorials/record_dataset.py`.
- **Procedural bodies for datasets.** Start the server with `--pedestrians procedural`. The photoreal walkers contain
  MetaHuman-derived components that the licence forbids using in datasets or model tests; see
  [Licensing and data](/reference/licensing-and-data).
- **A different speed.** `ai.set_max_speed(1.2)`; a manual walker's speed is the `speed` field of `WalkerControl`.

::: warning The walk graph needs loaded tiles
`go_to_location` plans over the map around the spectator. If it raises `no_route`, move the spectator near the start
and end points, call `world.wait_until_loaded()`, and try again. A walker spawned inside a building has no route out.
:::
