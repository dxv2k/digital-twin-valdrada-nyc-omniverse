---
title: How to move a camera or attach it to an actor
kind: how-to
---

# How to move a camera or attach it to an actor

Goal: put an RGB camera where you want it, move it during a run, or mount it on a vehicle so the pose follows the
parent every tick.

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

world.get_spectator().set_transform(pose)      # the city streams in around the spectator
world.wait_until_loaded()

lib = world.get_blueprint_library()
bp = lib.find("sensor.camera.rgb")
bp.set_attribute("fov", 75)
camera = world.spawn_actor(bp, pose)           # no attach_to: the pose is in world coordinates
```

A camera spawned without `attach_to` keeps the world pose you give it; `camera.set_transform(pose)` moves it.
`map.geolocation_to_location` returns height 0, which is underground at this intersection: use a junction's location
or `m.get_surface(here)["height"]` for the ground.

## 2. Move it along a path

```python
import queue

frames = queue.Queue()
camera.listen(frames.put)

for i in range(60):
    t = i / 59
    p = look_at(junction.location + Location(-30 + 40 * t, -25 + 30 * t, 8 + 6 * t), junction.location)
    camera.set_transform(p)
    world.get_spectator().set_transform(p)      # keep the streaming centre with the camera
    frame = world.tick()
    frames.get(timeout=30).save_to_disk(f"_out/fly/{frame:06d}.png")
```

Move the spectator whenever the camera travels: tiles unload around a spectator you left behind, and the frame then
lacks the city.

## 3. Attach it to a vehicle

Attachment offsets are in the parent's frame: **x forward, y left, z up**. Negative x is behind the car.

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

`chase.get_transform()` returns the composed **world** pose. `chase.set_transform(offset)` sets the offset while
attached; it is not a world pose. The offset location turns with the parent's yaw and the offset yaw adds to the
parent's yaw; the parent's pitch and roll are not composed, so an attached camera keeps its own pitch.

![Two views of the attached camera geometry: top-down offsets with x forward and y left, and a side view with the 3.0 m chase height and 1.55 m dash height](/diagrams/howto-camera-attach.svg)

*The two mounts this recipe uses, drawn in the parent frame. Top-down: the chase camera is 7 m behind the taxi and the
dash camera is 0.9 m ahead of the origin, inside the body. Side view: the heights are to scale, and the note matters —
an attached camera keeps its own pitch; the parent's pitch and roll are not composed.*

![The original project's chase-camera example: a dark car seen from above and behind, following a yellow taxi down a multi-lane street](/img/howto/camera-chase.jpg)

*The original project's chase camera (`docs-vitepress/assets/tutorials/cameras_chase_1.jpg`), not this run. It is the shape the
`(-7, 0, 3)` offset produces: the parent car is in the lower frame and the road ahead is visible over its roof. Use it
to judge your offset: too far back shows mostly road; too high loses the car.*

![The original project's dashcam example: a yellow hood at the bottom of the frame, looking down a turn lane toward a black car and a crosswalk](/img/howto/camera-dashcam.jpg)

*The original project's dash camera (`docs-vitepress/assets/tutorials/cameras_dashcam.jpg`), not this run. It is the shape of the
`(0.9, 0, 1.55)` offset with a 100° field of view: the hood is visible, the horizon is high, and the lane markings stay
readable. A dash camera that shows no hood is mounted too far forward.*

The pose is recomposed at capture time, so a chase camera follows the taxi every tick without extra calls.

## 4. Make the server window follow an actor

```python
world.get_spectator().follow(taxi, mode="chase")     # "chase" or "bonnet" for a vehicle
for _ in range(60):
    world.tick()
world.get_spectator().unfollow()                     # stays where the follow left it
```

For a walker the modes are `"third"` and `"first"`. Following also moves the streaming centre and any camera attached
to the spectator.

## 5. Clean up

```python
camera.destroy()
chase.destroy()
dash.destroy()
taxi.destroy()
world.apply_settings(original)
client.close()
```

Put step 5 in a `finally` in a script: cameras and vehicles stay in the world after the client disconnects.

## Adapt it

- **A fixed viewpoint.** Spawn with no `attach_to`, tick once, then call `camera.get_transform()` to record the pose.
- **A different field of view.** `bp.set_attribute("fov", N)` before spawning; `fov` is horizontal degrees.
- **Capture less often.** `bp.set_attribute("sensor_tick", 0.5)` captures every 0.5 simulated seconds while the world
  still steps at 0.05 s.
- **Label cameras too.** Any of the five camera blueprints can be attached; label cameras accept
  `image_size_x`/`image_size_y`, RGB cameras always use the server resolution.
- **A camera on a walker.** The same offset rules apply; a walker's yaw follows its heading.

Every camera blueprint and attribute is in [Python API: Sensors](/reference/python-api/sensors); the frame
conventions are in [Reference](/reference/).

::: warning Keep the spectator near a flying camera
`world.wait_until_loaded()` only loads what is near the spectator. If a scripted path leaves it behind, move the
spectator with the camera or call `wait_until_loaded()` again at the destination.
:::
