---
title: Spectator and camera control
kind: feature
---

# Spectator and camera control

Two kinds of object set what you see. The spectator (actor 1, `world.get_spectator()`) is the point the core centres its simulation on: tiles load, and traffic and pedestrians run, around it. A camera is a `sensor.camera.*` actor with its own pose,
fixed in the world or attached to a vehicle or walker; the renderer draws each capture from that pose. A script moves
either one with `set_transform()` each tick, or makes the spectator follow a vehicle or walker with `follow()`.

```mermaid
flowchart LR
  S["your script"] -- "spectator.set_transform / follow" --> SP["spectator (actor 1)"]
  S -- "spawn_actor(sensor.camera.*, attach_to)" --> CAM["camera actors"]
  SP -- "x, z" --> L["core: loads tiles, runs traffic and walkers"]
  L -- "render.state: actors near the cameras" --> R["renderer"]
  CAM -- "render.capture: pose, fov, size" --> R
  SP -. "render.state view, only while no camera exists" .-> R
```

## What is centred on what

| What | Centred on | Radius | Where |
|---|---|---|---|
| Simulated tiles (lanes, sidewalks, surfaces), traffic, pedestrians | the spectator | tiles whose centre is within 1,000 m + 0.7 tile are loaded, unloaded beyond 1,320 m + 0.7 tile (tile size 512 m) | `core/world/streamer.mjs`, `core/sim/world.mjs` |
| Actors in `render.state` | the view and every listening camera, plus the spectator when it is more than 50 m from the view | 300 m (`VALDRADA_RENDER_RADIUS`); parked vehicles 50 m farther | `core/api/render.mjs` `cameras()` |
| Stage tiles in the renderer with `--stream` | every camera the core lists in `render.load` | 512 m tile payloads | `tools/usd/omniverse/valdrada_omni/stream.py` |
| Stage without `--stream` | none; the 24-tile block is loaded once | | `out/usd/scene.usda` |

The view is the pose of the first listening RGB camera, else the first listening camera of any kind, else the first RGB
camera, else the spectator (`primarySensor()` in `sim/api/bridge.js`). The renderer stores the `view` it receives and logs
it; every capture carries its own camera, so the view does not change what a capture shows.

Because the simulation is centred on the spectator, a camera that flies more than the tile ring away from the spectator
sees an empty city. Move the spectator with the camera.

![Taxi, chase camera and scripted fly path plotted from the Python API](/img/feat/spectator-camera-paths.png)

*Positions read back through the Python API on port 2140 (2026-12-06): a taxi driven for 600 ticks at 20 Hz (teal), the
spectator's chase follow (blue dashes, about 7 m behind), and a five-key scripted spectator path (orange, 15 ticks per
key), over `map.get_surface()` sampled every 2 m. The inset shows tick 500.*

## The spectator

| Call | Effect |
|---|---|
| `world.get_spectator()` | the actor with id 1 |
| `get_transform()`, `get_location()` | the current pose. After a follow it is where the follow camera put the spectator, not the followed actor's pose |
| `set_transform(Transform)` | moves it. The wire call also accepts a partial `location` or `rotation` and keeps the other part; `set_location()` uses that |
| `follow(actor, mode=None)` | the follow camera rides on a vehicle (`"chase"` default, `"bonnet"`) or a walker (`"third"` default, `"first"`). The spectator's pose is rewritten every step after the actor moved. Any other actor type fails with `wrong_actor_type` |
| `unfollow()` | stops the rewriting. The spectator stays where it was; the earlier pose is not restored |

Start pose: at `--start-lat`/`--start-lon` (default 40.80955, −73.95905), height z = 60 m, pitch −14°, yaw 90°.

The follow cameras are `FollowCam` in `sim/game/control.js`. Values below are for a landscape view (aspect ≥ 1):

| Mode | Camera position | Looks at |
|---|---|---|
| `chase` | behind the car by half its length + 5.4 m, at roof height + 1.05 m; the heading it uses lags the car's with a 0.35 s time constant, so a turn shows the car's side | a point 2.5 m ahead of the car at 0.75 × roof height |
| `bonnet` | 0.42 × half-length ahead of the centre, roof height + 0.08 m | forward, pitched −0.035 rad plus the car's pitch, rolling with it |
| `third` | 3.3 m behind and 0.35 m to the right of a point 1.55 m above the walker's feet; the yaw eases toward the walker's heading (0.9 s) once it moves faster than 0.3 m/s | that point |
| `first` | 0.12 m ahead of the walker's position, 1.63 m up; the walker's body is hidden | forward |

`chase` and `third` pull the camera in front of a building that sits between camera and target (never closer than
0.5 m to the target) and keep it at least 0.35 m above the ground.

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
client.set_timeout(120)
world = client.get_world()
lib = world.get_blueprint_library()
m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)
taxi = world.spawn_actor(lib.find("vehicle.taxi2"), m.get_spawn_points(center=here, radius=100)[0])
taxi.set_autopilot(True)

world.get_spectator().follow(taxi, mode="chase")     # or "bonnet"
for _ in range(60):
    world.tick()
world.get_spectator().unfollow()
```

A follow changes the spectator, not any sensor. To capture from the car, attach a camera.

## Cameras

Blueprints: `sensor.camera.rgb`, `.depth`, `.semantic_segmentation`, `.instance_segmentation`, `.bounding_boxes`. Attributes
(set with `bp.set_attribute`):

| Attribute | Default | Meaning |
|---|---|---|
| `image_size_x`, `image_size_y` | the server's `--res` (1280 × 720) | pixels; an RGB camera is always forced to the server `--res` |
| `fov` | 90 | horizontal degrees; the core derives the vertical field from `width / height` for the renderer |
| `sensor_tick` | 0 | simulated seconds between captures; 0 captures on every tick |
| `amodal` | 0 | a positive value asks for amodal label fields |
| `min_pixels` | 30 | label rows with fewer visible pixels are dropped |
| `exposure_mode`, `exposure_compensation` (RGB) | `auto`, 0 | `manual` uses the time of day's fixed exposure; compensation in EV |
| `render_mode`, `samples_per_pixel` (RGB) | `raster`, 64 | `pathtrace` asks the renderer for a path-traced RGB plane |

Placement:

- World camera: `world.spawn_actor(bp, transform)`. `camera.set_transform(pose)` moves it; the pose is the camera's own.
- Attached camera: `world.spawn_actor(bp, offset, attach_to=parent)` with a vehicle or walker as parent. The offset is in
  the parent's frame, x forward, y left, z up, so negative x is behind. `camera.get_transform()` returns the composed
  world pose; `camera.set_transform(offset)` changes the offset.

How the world pose of an attached camera is computed at every capture (`compose()` in `sim/api/bridge.js`):

| Component | Result |
|---|---|
| location | parent location + the offset rotated by the parent's yaw only |
| yaw | parent yaw + offset yaw |
| pitch, roll | the offset's own; the parent's pitch and roll are not applied |

So an attached camera follows its parent each tick with no extra calls and keeps its own pitch.

```python
from spatialtwin import Location, Rotation, Transform

bp = world.get_blueprint_library().find("sensor.camera.rgb")
bp.set_attribute("fov", 90)
cam = world.spawn_actor(bp, Transform(Location(-7.0, 0.0, 3.0), Rotation(pitch=-12)), attach_to=taxi)
cam.listen(lambda image: image.save_to_disk(f"_out/{image.frame:06d}.png"))
for _ in range(30):
    world.tick()
print(cam.get_transform().location)                  # composed world pose
```

`listen(callback)` makes the core group the camera with others of the same parent, offset, `fov` and size, and send one
`render.capture` per group each tick it is due. It needs a renderer attached; otherwise it fails with `needs_renderer`.
`stop()` ends the stream and `destroy()` removes the actor. With `sensor_tick=0.5` a camera captures every tenth step at
the default 0.05 s step. `attach_to` accepts any actor, the spectator included: such a camera is composed onto the spectator's pose like any other parent.

A camera path in Python is a loop of `set_transform()` calls, one per tick. Move the spectator with the camera:

```python
for i in range(60):
    t = i / 59
    pose = Transform(Location(here.x - 30 + 40 * t, here.y - 25 + 30 * t, here.z + 8 + 6 * t),
                     Rotation(pitch=-10, yaw=90))
    cam.set_transform(pose)                          # a world camera
    world.get_spectator().set_transform(pose)        # the simulation follows it
    world.tick()
world.wait_until_loaded()
```

`core/sim/pathcam.mjs` has a keyframed path (lon/lat/alt keys, look points, Catmull-Rom with tension and ease) for the
core's own recording tools. It is not reachable from Python.

## Recording a take

`world.start_take(actor, name)` records the actor and the core's view camera, every tick, resampled to 30 fps. `world.stop_take(path=None)`
returns the take (`cam` = `[x, y, z, qx, qy, qz, qw, fov_y]` and `body` per frame) and writes it as JSON to `path`.
The recorded camera is the spectator's view only while no camera actor exists; with a camera actor it is the primary camera's pose, so moving the spectator then does not change the take. See [Recording takes and datasets](/features/recording).

## Debugging

| Symptom | Cause | Check |
|---|---|---|
| `wrong_actor_type` | `follow()` was given a sensor, controller or the spectator | follow a vehicle or walker |
| `needs_renderer` | no renderer is attached, or it does not serve an output the camera needs | `get_server_info()["renderer"]` and the error's `available` list |
| A frame shows an empty street or no traffic | the camera is farther from the spectator than the tile ring | move the spectator with the camera, then `wait_until_loaded()` |
| An attached camera points the wrong way | `set_transform()` set the offset, not a world pose | read `camera.get_transform()`; check the x forward / y left / z up frame |
| The follow does not move | the actor was destroyed, or nothing is ticking | `actor.is_alive`; `world.tick()` |
| New tiles missing right after a spectator move | tiles load during the next step | `world.tick()` or `world.wait_until_loaded()` |

The core prints `renderer #N: …` when a renderer attaches. Per-tick timing is in `World.last_tick`
([Diagnostics and timing](/features/diagnostics-and-timing)).

## Not available

- Keyboard and mouse flying: there is no window. A script drives the spectator.
- A Python camera-path object: there is none; use a loop.
- Lens distortion, depth of field and motion blur: not attributes of the camera actor.

## Related

- [Cameras and sensors](/features/cameras-and-sensors)
- [Renderer backends](/features/renderer-backends)
- [Recording takes and datasets](/features/recording)
- [How to move a camera or attach it to an actor](/how-to/move-camera-and-attach)
- [How to spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle)
- [Python API: actors](/reference/python-api/actors)
- [Python API: sensors](/reference/python-api/sensors)
- [Tick and time](/explanation/tick-and-time)
