---
title: "Python API: Actors"
kind: reference
---

# Python API: Actors

`valdrada.actors`: the actor classes returned by `World.spawn_actor`, `World.get_actors` and
`World.get_spectator`. `Sensor` is documented on [Sensors](/reference/python-api/sensors); it is also an `Actor`
subclass.

## Spawn and attachment

`World.spawn_actor(blueprint, transform, attach_to)` dispatches on the blueprint id:

| Blueprint prefix | Class | Placement |
|---|---|---|
| `vehicle.` | `Vehicle` | On the ground under `transform.location`, yaw from `transform.rotation.yaw` |
| `walker.pedestrian.` | `Walker` | On the ground under `transform.location`, yaw from `transform.rotation.yaw` |
| `sensor.` | `Sensor` | At `transform`; when `attach_to` is an actor, `transform` is relative to it |
| `controller.` | `WalkerAIController` | Attached to the walker passed as `attach_to`; `transform` is unused |

For an attached actor, the relative location is in the parent's body frame (**x forward, y left, z up**), the
relative yaw adds to the parent's yaw, and relative pitch and roll are its own. `get_transform()` returns the composed
world pose; `set_transform()` on an attached sensor updates the relative offset.

## `valdrada.Actor`

Base class for everything addressable by id.

| Name | Type | Default | Meaning |
|---|---|---|---|
| `id` | `int` | — | Server-assigned actor id; the spectator is id 1 |
| `type_id` | `str` | `""` | Blueprint id, e.g. `vehicle.taxi2` |
| `parent` | `int` | `0` | Parent actor id, or 0 |
| `attributes` | `dict` | `{}` | Attributes the actor was spawned with, as the server reports them |
| `bounding_box` | `BoundingBox` or `None` | `None` | Oriented box in the actor's body frame; vehicles and walkers have one |
| `is_alive` | `bool` (property) | `True` | Cleared by `destroy()` |

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `get_transform` | `()` | `Transform` | World pose; an attached sensor's composed pose |
| `get_location` | `()` | `Location` | `get_transform().location` |
| `set_transform` | `(transform: Transform)` | `Transform` | Sets the pose and returns the server's new pose |
| `set_location` | `(location: Location)` | `Transform` | Sets position, keeps the current yaw/rotation |
| `get_velocity` | `()` | `Vector3D` | World-frame velocity, m/s |
| `get_speed` | `()` | `float` | `get_velocity().length()`, m/s |
| `set_target_velocity` | `(velocity: Vector3D)` | `Vector3D` | Sets a target velocity and returns the resulting velocity; on a vehicle this raises `autopilot` if autopilot is on |
| `destroy` | `()` | `bool` | Destroys attached sensors and controllers first; a second call returns `False` |

Actors compare equal and hash by `id`. `destroy()` on the spectator returns `False`; its Python object still marks
itself dead.

Server errors: `no_such_actor`, `wrong_actor_type`, and on a vehicle `autopilot` for `set_target_velocity` or
`apply_control`.

## `valdrada.VehicleControl`

| Name | Type | Default | Meaning |
|---|---|---|---|
| `throttle` | `float` | `0.0` | 0–1 |
| `steer` | `float` | `0.0` | −1 left … 1 right; positive turns right, up to 35° at the wheels |
| `brake` | `float` | `0.0` | 0–1 |
| `hand_brake` | `bool` | `False` | Stronger deceleration than `brake` alone |
| `reverse` | `bool` | `False` | Drive in reverse |

| Name | Signature | Returns |
|---|---|---|
| `to_dict` | `()` | `{throttle, steer, brake, hand_brake, reverse}` |

## `valdrada.Vehicle`

A car, taxi, van, truck or bus from the loaded fleet. A freshly spawned vehicle is manual until
`set_autopilot(True)`.

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `apply_control` | `(control: VehicleControl)` | `None` | Manual control; raises `autopilot` while the autopilot is enabled |
| `get_control` | `()` | `VehicleControl` | The control state last applied |
| `set_autopilot` | `(enabled: bool = True, route: Optional[Sequence[str]] = None)` | `None` | Hands the vehicle to the traffic simulation; `route` lists turns at the next junctions: `"left"`, `"straight"`, `"right"` |
| `get_obstacle_ahead` | `(max_distance: float = 30.0, width: float = 2.2)` | `dict` or `None` | Nearest road user in a corridor `width` metres wide ahead of the front bumper |

`set_autopilot(True)` raises `off_road` when the vehicle is not within 12 m of a lane it may drive. The route values
are lower-cased by the server; an empty/`None` route means no turn plan.

`get_obstacle_ahead` looks at both background and API vehicles and walkers, clamps `max_distance` to 1–150 m and
`width` to 0.5–8 m, and returns:

| Key | Type | Meaning |
|---|---|---|
| `distance` | `float` | Metres from the front bumper to the nearest point of the road user |
| `kind` | `str` | `"vehicle"` or `"walker"` |
| `actor_id` | `int` | API actor id, or 0 for a background road user |
| `speed` | `float` | m/s; 0 for a walker |

```python
control = valdrada.VehicleControl(throttle=0.4, steer=0.0)
car.apply_control(control)
```

## `valdrada.WalkerControl`

| Name | Type | Default | Meaning |
|---|---|---|---|
| `direction` | `Vector3D` | `Vector3D(1, 0, 0)` | World-frame direction; only x and y are used |
| `speed` | `float` | `1.3` | m/s; the server clamps manual walking to 0–12 m/s (0–6 m/s for a hero body) |
| `jump` | `bool` | `False` | Requested jump flag |

| Name | Signature | Returns |
|---|---|---|
| `to_dict` | `()` | `{direction: {x, y, z}, speed, jump}` |

## `valdrada.Walker`

A pedestrian.

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `apply_control` | `(control: WalkerControl)` | `None` | Walks in the given direction; cancels any AI-controller route |

A walker with no route and a zero direction stands still. A walker spawned with `role_name="hero"` (or
`physics="arcade"`) uses the play-mode body: it collides with buildings, street furniture and cars, and steps up kerbs.

## `valdrada.WalkerAIController`

`controller.ai.walker`, attached to a walker at spawn. Routes run over the sidewalk and crosswalk graph; crossing a
carriageway waits for a WALK long enough to finish and for no car in the way.

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `start` | `()` | `None` | Puts the controller in `idle` |
| `stop` | `()` | `None` | Clears the walker's route and sets `stopped` |
| `go_to_location` | `(location: Location, direct: bool = False)` | `List[Location]` | Plans a route and starts walking; `direct=True` uses a straight line. Raises `no_route` when no path exists |
| `set_max_speed` | `(speed: float = 1.4)` | `None` | m/s, clamped to 0.1–6; updates an active route |
| `get_state` | `()` | `str` | `"stopped"`, `"idle"`, `"walking"` or `"arrived"` |

The returned path includes the start and end points; the walker's `route` speed is the controller's `max_speed`.

## `valdrada.Spectator`

The server window's viewpoint and the centre around which the world streams.

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `follow` | `(actor: Actor, mode: Optional[str] = None)` | `dict` | Rides the play-mode camera on a vehicle (`"chase"`, `"bonnet"`) or walker (`"third"`, `"first"`) |
| `unfollow` | `()` | `dict` | Stops following; the spectator stays where the camera was |

`follow` returns `{following: <actor id>, mode: <mode>}`; `unfollow` is the same call with id 0. An unknown mode falls
back to `"chase"` for a vehicle and `"third"` for a walker. While following, the spectator's view, the streaming
centre and any camera attached to the spectator move every tick. Following anything other than a vehicle or walker
raises `wrong_actor_type`.

## Related

- [Sensors](/reference/python-api/sensors) for `Sensor`, camera attributes and sensor data.
- [Map](/reference/python-api/map) for lane and junction queries used with vehicles and walkers.
- [Explanation: Actors](/explanation/actors) for the simulation model behind these classes.
