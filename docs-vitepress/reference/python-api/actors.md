---
title: "Python API: Actors"
kind: reference
---

# Python API: Actors

`spatialtwin.actors`: the classes returned by `World.spawn_actor`, `World.get_actors` and `World.get_spectator`. A
freshly spawned vehicle is manual until `set_autopilot(True)`; a walker stands still until `apply_control` or a route.

```python
import spatialtwin

lib = world.get_blueprint_library()
cab = world.spawn_actor(lib.find("vehicle.taxi2"), transform)
cab.apply_control(spatialtwin.VehicleControl(throttle=0.4, steer=0.0))
cab.set_autopilot(True, route=["left", "straight", "right"])
cab.get_obstacle_ahead(max_distance=30, width=2.2)      # None, or {distance, kind, actor_id, speed}

cam = world.spawn_actor(lib.find("sensor.camera.rgb"), relative, attach_to=cab)  # see Sensors
cab.destroy()                                # also destroys attached sensors and controllers

walker = world.spawn_actor(lib.find("walker.pedestrian.0007"), transform)
ai = world.spawn_actor(lib.find("controller.ai.walker"), None, attach_to=walker)
ai.go_to_location(spatialtwin.Location(120, 40, 0))    # ENU: 120 m east, 40 m north; walk over sidewalks and crosswalks
```

![Actor and its five concrete classes, plus the attached-actor transform rule](/diagrams/apiref-actors.svg)

*`spawn_actor` dispatches on the blueprint prefix. An attached actor composes its parent's pose, then its own offset.*

## Spawn and attachment

| Blueprint prefix | Class | Placement |
|---|---|---|
| `vehicle.` | `Vehicle` | On the ground under `transform.location`; yaw from `transform.rotation.yaw` |
| `walker.pedestrian.` | `Walker` | On the ground under `transform.location`; yaw from `transform.rotation.yaw` |
| `sensor.` | `Sensor` | At `transform`; with `attach_to` the transform is relative to the parent |
| `controller.` | `WalkerAIController` | Attached to the walker passed as `attach_to`; `transform` is unused |

An attached actor follows its parent: its location offset is in the parent's body frame (**x forward, y left, z up**)
and turns with the parent's yaw; its yaw adds to the parent's; its pitch and roll are its own. `get_transform()` returns
the composed world pose; `set_transform()` on an attached sensor sets the relative offset.

## `spatialtwin.Actor`

Base class for everything addressable by id, including the spectator (id 1). Built by `World` (`Actor(world, desc)`), never by your code. `repr(actor)` is `Vehicle(id=118, type_id='vehicle.taxi2')`.

| Attribute | Type | Meaning |
|---|---|---|
| `id` | `int` | Server-assigned actor id |
| `type_id` | `str` | Blueprint id, e.g. `vehicle.taxi2` |
| `parent` | `int` | Parent actor id, or 0 |
| `attributes` | `dict` | Attributes the actor was spawned with, as the server reports them |
| `bounding_box` | `BoundingBox` or `None` | Oriented box in the actor's body frame; vehicles and walkers have one |
| `is_alive` | `bool` (property) | Cleared by `destroy()` |

| call | what it does |
|---|---|
| `get_transform() -> Transform` | World pose; for an attached sensor, the composed pose |
| `get_location() -> Location` | `get_transform().location` |
| `set_transform(transform) -> Transform` | Sets the pose and returns the server's new pose |
| `set_location(location) -> Transform` | Sets position and keeps the current rotation |
| `get_velocity() -> Vector3D` | World-frame velocity, m/s |
| `get_speed() -> float` | `get_velocity().length()`, m/s |
| `set_target_velocity(velocity) -> Vector3D` | Sets a target velocity and returns the actor's **current** velocity at the time of the call, not the target; the target takes effect on later steps. On a vehicle with autopilot on it raises `autopilot`; on a walker it sets direction and speed and cancels any route |
| `destroy() -> bool` | Destroys attached sensors and controllers first; a second call returns `False`; the spectator returns `False` but marks its Python object dead. The Python objects of the attached actors keep `is_alive == True`; their calls then raise `no_such_actor` |

Actors compare equal and hash by `id`: `world.get_actor(cab.id) == cab`.

## `spatialtwin.Vehicle`

A car, taxi, van, truck or bus from the loaded fleet.

| call | what it does |
|---|---|
| `apply_control(control: VehicleControl) -> None` | Manual control; raises `autopilot` while the autopilot is enabled |
| `get_control() -> VehicleControl` | The control state last applied |
| `set_autopilot(enabled=True, route=None) -> None` | Hands the vehicle to the traffic simulation: lanes, signals, car following and yielding to walkers. `route` lists turns at the next junctions — `"left"`, `"straight"`, `"right"`; empty or `None` means no turn plan. Raises `off_road` when the vehicle is more than 12 m from a lane it may drive. |
| `get_obstacle_ahead(max_distance=30.0, width=2.2) -> dict` or `None` | Nearest road user in a corridor `width` metres wide ahead of the front bumper; `max_distance` clamps to 1–150 m, `width` to 0.5–8 m. Returns `{distance, kind, actor_id, speed}`: metres from the bumper, `"vehicle"` or `"walker"`, API id or 0 for a background road user, m/s (0 for a walker). |

### `spatialtwin.VehicleControl`

`VehicleControl(throttle=0.0, steer=0.0, brake=0.0, hand_brake=False, reverse=False)`: the three floats are cast with `float()`, the two flags with `bool()`; `repr` is `VehicleControl(throttle=0.40, steer=0.00, brake=0.00, hand_brake=False, reverse=False)`.

| Field | Default | Range and meaning |
|---|---|---|
| `throttle` | `0.0` | 0–1 |
| `steer` | `0.0` | −1 left … 1 right; positive turns right, up to 35° at the wheels |
| `brake` | `0.0` | 0–1 |
| `hand_brake` | `False` | Stronger deceleration than `brake` alone |
| `reverse` | `False` | Drive in reverse |
| `to_dict() -> dict` | — | The five fields as a dict |

A vehicle spawned with `role_name="hero"` or `physics="arcade"` drives with the
play mode's dynamics: the steering lock falls with speed (34° standing, about 5° at 30 m/s), tyre grip caps the yaw
rate, and kerbs, buildings, street furniture and other road users stop it.

## `spatialtwin.Walker`

A pedestrian.

| call | what it does |
|---|---|
| `apply_control(control: WalkerControl) -> None` | Walks in the given world-frame direction; cancels any AI-controller route |

A walker with no route and a zero direction stands still. One spawned with `role_name="hero"` or `physics="arcade"`
uses the play-mode body: it collides with buildings, street furniture and cars, and steps up kerbs.

### `spatialtwin.WalkerControl`

`WalkerControl(direction=None, speed=1.3, jump=False)`: `speed` is cast with `float()`, `jump` with `bool()`.

| Field | Default | Meaning |
|---|---|---|
| `direction` | `None` → `Vector3D(1, 0, 0)` | World-frame direction; only x and y are used |
| `speed` | `1.3` | m/s; manual walking clamps to 0–12 m/s, 0–6 m/s on a hero body |
| `jump` | `False` | Requested jump flag |
| `to_dict() -> dict` | — | `{direction: {x, y, z}, speed, jump}` |

## `spatialtwin.WalkerAIController`

`controller.ai.walker`, attached to a walker at spawn. Routes run over the sidewalk and crosswalk graph; crossing a
carriageway waits for a WALK long enough to finish and for no car in the way.

| call | what it does |
|---|---|
| `start() -> None` | Puts the controller in `idle` |
| `stop() -> None` | Clears the walker's route and sets `stopped` |
| `go_to_location(location, direct=False) -> List[Location]` | Plans and starts a route; `direct=True` walks a straight line. Returns the path including start and end; raises `no_route` when the loaded graph has no connection |
| `set_max_speed(speed=1.4) -> None` | m/s, clamped to 0.1–6; updates an active route |
| `get_state() -> str` | `"stopped"`, `"idle"`, `"walking"` or `"arrived"` |

The active route's speed is the controller's `max_speed`.

## `spatialtwin.Spectator`

The server window's viewpoint and the centre around which the city streams.

| call | what it does |
|---|---|
| `follow(actor, mode=None) -> dict` | Rides the play-mode camera on a vehicle (`"chase"`, `"bonnet"`) or a walker (`"third"`, `"first"`); the default is `"chase"` for a vehicle and `"third"` for a walker. Returns `{following: <id>, mode: <mode>}`. While following, the view, streaming centre and any camera attached to the spectator move every tick. |
| `unfollow() -> dict` | Stops following; the spectator stays where the camera was; returns `{following: 0, mode: ...}` |

**UE5** applies `follow` to its server-window camera; **Omniverse** has no window, so only the spectator pose, the
streaming centre and attached sensors move. Everything else on this page is `SERVED` by the shared `bridge.js` on all
three backends.

## `spatialtwin.Sensor`

An `Actor` subclass for the five camera blueprints, built by `World.spawn_actor` (`Sensor(world, desc)`). Camera attributes, data classes and renderer gaps are on [Sensors](/reference/python-api/sensors).

| call | what it does |
|---|---|
| `listen(callback: Callable[[SensorData], None]) -> None` | Registers the callback, then asks the server to start: it receives one `SensorData` per due frame on the transport reader thread, before the producing `tick()` returns |
| `stop() -> None` | Asks the server to stop and removes the listener |
| `is_listening` | Read-only property: whether a callback is registered |
| `destroy() -> bool` | Removes the listener, then destroys the actor |

## Errors

| Code or exception | Raised by | Meaning |
|---|---|---|
| `no_such_actor` | Any actor call | The id is not in the API actor table; `World.get_actor` turns every `SpatialTwinError`, this one included, into `None` |
| `wrong_actor_type` | `apply_control`, controller methods, `follow`, `start_take` | The actor is not the kind the call needs |
| `autopilot` | `apply_control`, `set_target_velocity` | The vehicle's autopilot is on; call `set_autopilot(False)` first |
| `off_road` | `set_autopilot(True)` | More than 12 m from a lane the vehicle may drive |
| `no_route` | `go_to_location` | The loaded sidewalk graph has no path |
| `pool_full`, `unknown_blueprint` | Spawn | The kind or walker slot is exhausted, or the blueprint id is unknown |
| `ValueError` | Any call with a pose or float | A non-finite float, raised locally before anything is sent |

The full list is in [Errors](/reference/errors); per-backend behaviour is in
[API behaviour per backend](/reference/api-per-backend).
