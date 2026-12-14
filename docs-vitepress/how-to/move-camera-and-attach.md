---
title: How to move a camera or attach it to an actor
kind: how-to
---

# How to move a camera or attach it to an actor

Goal: put a `sensor.camera.rgb` camera at a world pose, move it between ticks, or mount it on a vehicle so the core
recomputes its pose from the vehicle's pose every tick. The core stores each camera as either a world pose or an offset
from a parent actor, and sends the resulting world pose to the renderer with every capture.

```mermaid
flowchart LR
  A["your script<br/>spawn_actor(bp, pose, attach_to=taxi)<br/>camera.set_transform(offset)"] -->|"API"| B["core (sim/api/bridge.js)<br/>stores the offset"]
  B -->|"each tick: parent pose + offset"| W["world pose of the camera"]
  W -->|"render.capture"| R["Omniverse renderer<br/>draws from that pose"]
  R -->|"image"| A
```

## Before you start

The core and the renderer are running and `client.wait_for_renderer()` has returned ([Install and
start](/how-to/install-and-start)).

## 1. Place a camera in the world

```python
import math

import spatialtwin
from spatialtwin import Location, Rotation, Transform

def look_at(eye, target):
    d = target - eye
    return Transform(eye, Rotation(
        pitch=math.degrees(math.atan2(d.z, math.hypot(d.x, d.y))),
        yaw=math.degrees(math.atan2(d.y, d.x))))

client = spatialtwin.Client("127.0.0.1", 2000)
client.set_timeout(120.0)
world = client.get_world()
original = world.get_settings()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)
junction = m.get_junctions(center=here, radius=60)[0]
pose = look_at(junction.location + Location(-30, -25, 8), junction.location)

world.get_spectator().set_transform(pose)      # the core simulates around the spectator
world.wait_until_loaded()

lib = world.get_blueprint_library()
bp = lib.find("sensor.camera.rgb")
bp.set_attribute("fov", 75)
camera = world.spawn_actor(bp, pose)           # no attach_to: the pose is in world coordinates
```

A camera spawned without `attach_to` keeps the world pose you give it, and `camera.set_transform(pose)` replaces it.
`map.geolocation_to_location` returns height 0, which is underground at this intersection; take the height from a
junction's location or from `m.get_surface(here)["height"]`.

## 2. Move it along a path

```python
import queue

frames = queue.Queue()
camera.listen(frames.put)

for i in range(60):
    t = i / 59
    p = look_at(junction.location + Location(-30 + 40 * t, -25 + 30 * t, 8 + 6 * t), junction.location)
    camera.set_transform(p)
    world.get_spectator().set_transform(p)      # keep the simulated area under the camera
    frame = world.tick()
    frames.get(timeout=30).save_to_disk(f"_out/fly/{frame:06d}.png")
```

Each loop iteration sets the pose, then `world.tick()` advances 0.05 s and returns after the camera has delivered the frame
for that pose. `save_to_disk` creates `_out/fly/`. Expected output: nothing printed, and 60 PNG files in `_out/fly/`, one per tick, each named by its server frame number (consecutive numbers).

The spectator marks where the core simulates: it loads the tiles around the spectator so traffic has lanes and walkers have
sidewalks, and `wait_until_loaded()` waits for those tiles. The core sends the renderer every actor within 300 m of the
view or of any listening camera (`RADIUS` in `core/api/render.mjs`; the environment variable `VALDRADA_RENDER_RADIUS`
changes it), but the actors themselves come from the simulation around the spectator. A camera that flies away from the
spectator has no traffic near it to draw, so the street is empty: move the spectator with it, as above.

## 3. Attach it to a vehicle

An attachment offset is in the parent's frame: x forward, y left, z up. Negative x is behind the car.

```python
sp = m.get_spawn_points(center=junction.location, radius=80, spacing=20)[0]
taxi = world.spawn_actor(lib.find("vehicle.taxi2"), sp)
taxi.set_autopilot(True)

chase_bp = lib.find("sensor.camera.rgb")
chase_bp.set_attribute("fov", 90)
chase = world.spawn_actor(chase_bp,
                          Transform(Location(-7.0, 0.0, 3.0), Rotation(pitch=-12)),
                          attach_to=taxi)
dash_bp = lib.find("sensor.camera.rgb")
dash_bp.set_attribute("fov", 100)
dash = world.spawn_actor(dash_bp,
                         Transform(Location(0.9, 0.0, 1.55), Rotation(pitch=-3)),
                         attach_to=taxi)
```

The core composes the world pose each tick (`compose` in `sim/api/bridge.js`):

| Part of the pose | Rule |
|---|---|
| location | parent location plus the offset's x and y rotated by the parent's yaw; z is added without rotation |
| yaw | parent yaw plus offset yaw |
| pitch, roll | the offset's own values; the parent's pitch and roll are not applied |

`chase.get_transform()` returns the composed world pose. `chase.set_transform(offset)` sets the offset; it is not a world
pose.

![Two views of the attached cameras: top-down offsets with x forward and y left, and a side view with the 3.0 m chase height and 1.55 m dash height](/diagrams/howto-camera-attach.svg)

*The two mounts of this recipe in the parent frame. The chase camera is 7 m behind the taxi and 3 m up; the dash camera is
0.9 m ahead of the taxi's origin and 1.55 m up.*

![A chase view behind a yellow taxi on a city street, the taxi in its lane with traffic ahead](/img/howto/drive-chase.jpg)

*A chase camera 6.5 m behind and 3 m above an autopilot taxi, frame 73 of the Omniverse
`tools/usd/omniverse/valdrada_omni/tutorial_drive_record.py` run. The recipe above uses 7.0 m behind.*

## 4. Make the spectator follow an actor

```python
world.get_spectator().follow(taxi, mode="chase")     # "chase" or "bonnet" for a vehicle
for _ in range(60):
    world.tick()
world.get_spectator().unfollow()                     # stays where the follow left it
```

For a walker the modes are `"third"` and `"first"`. While following, the spectator moves with the actor every tick, so the
simulated area and any camera attached to the spectator move with it.

## 5. Clean up

```python
camera.destroy()
chase.destroy()
dash.destroy()
taxi.destroy()
world.apply_settings(original)
client.close()
```

In a script put this in a `finally` block: cameras and vehicles stay in the world after the client disconnects.

## When it fails

| Symptom | Cause | Fix |
|---|---|---|
| `needs_renderer` from `world.tick()` | no renderer is attached | `client.wait_for_renderer()` |
| the frame shows the city but no traffic | the camera is far from the spectator | move the spectator with the camera, or call `world.wait_until_loaded()` at the new place |
| the camera is under the ground | the height comes from `geolocation_to_location` (always 0) | use `junction.location` or `m.get_surface(here)["height"]` |
| an attached camera looks level on a hill | the parent's pitch and roll are not applied | set the pitch in the offset |
| `frames.get(timeout=30)` raises `queue.Empty` | the camera is not listening or no tick happened | call `camera.listen(...)` before the first `tick()` |

## Variations

- A fixed viewpoint: spawn with no `attach_to`, tick once, then call `camera.get_transform()` to record the pose.
- Another field of view: `bp.set_attribute("fov", N)` before spawning; `fov` is horizontal degrees.
- Capture less often: `bp.set_attribute("sensor_tick", 0.5)` captures every 0.5 simulated seconds while the world still
  steps at 0.05 s.
- Label cameras: any of the five camera blueprints can be attached. Label cameras accept `image_size_x` and `image_size_y`;
  RGB cameras always use the core's resolution (`--res`, default 1280x720).
- A camera on a walker: the same offset rules apply.

Every camera blueprint and attribute is in [Python API: Sensors](/reference/python-api/sensors); the frame conventions are in
[Reference](/reference/).
