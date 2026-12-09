---
title: Spectator and camera control
kind: feature
---

# Spectator and camera control

Camera control is two separate things in Valdrada. The **spectator** (actor 1) is the window's viewpoint and the centre
the city streams around: moving it or making it follow an actor changes what the page shows and what the core keeps in
memory. A **camera** is a sensor actor with its own pose, spawned in the world or attached to a vehicle or walker; its
pose is what a renderer draws into a capture. The spectator lives in `client/src/api/bridge.js` and the core's world;
attached-camera composition is in the same bridge; camera paths have two implementations, `PathCam` in
`client/src/main.js` for shots and recordings and `core/sim/pathcam.mjs` for the headless tools. There is no Python
camera-path object — a script moves a camera or the spectator each tick — and the spectator itself never appears in a
sensor capture.

![A chase camera following a taxi in the browser client](/img/feat/spectator-camera-chase.jpg)

*A real browser frame from the original camera tutorial (`docs/assets/tutorials/cameras_chase_2.jpg`): a chase camera
mounted behind and above a taxi, with the taxi's roof sign and rear light bar in the lower frame and the street ahead.
This is the look of `spectator.follow(taxi, mode="chase")` and of an attached camera at a negative x offset. The frame
is the page's own render; the same pose is what a live renderer receives in a capture.*

![A hood-mounted camera on the same taxi](/img/feat/spectator-camera-bonnet.jpg)

*The bonnet view from the same tutorial set (`docs/assets/tutorials/cameras_dashcam.jpg`): the camera sits just above
the hood, with the yellow body at the bottom and no cabin interior. This is the `mode="bonnet"` follow camera, or an
attached camera at `Location(0.9, 0, 1.55)`, `Rotation(pitch=-3)` in the body frame.*

![Taxi, chase camera and scripted fly path plotted from the Python API](/img/feat/spectator-camera-paths.png)

*Real positions read back from the Python API on port 2140 by a host script (2026-12-06): a taxi driven for 600 ticks at 20 Hz (teal, arrows show
time), the spectator chase camera that followed it (blue dashes, about 7 m behind), and a five-key scripted spectator
fly path (orange, keys 1–5 held 15 ticks each). The background is `map.get_surface()` sampled every 2 m, in muted
colours. The inset zooms on tick 500 and shows the chase offset directly. Look at the blue camera path: it lies on the
car's line because it trails the car along the same road; the inset is what makes the 7 m separation visible.*

## General features

**The spectator actor.** `world.get_spectator()` returns the actor with id 1. It has a location and a rotation
(pitch, yaw, roll) and is the centre of tile streaming. Its transform is also the page's camera view in server mode.

**`set_transform()`.** Moves the spectator to a world pose. Partial dictionaries merge: a location alone keeps the
current rotation, and a rotation alone keeps the location. The call updates the page camera when the page is not busy.

**`get_transform()`, `get_location()`.** Read the current pose. After a follow, `get_transform()` returns where the
follow camera left the spectator, not the followed actor's pose.

**`follow(actor, mode=None)`.** Rides the play mode's follow camera on a vehicle (`"chase"` or `"bonnet"`) or a walker
(`"third"` or `"first"`). The default is `chase` for a vehicle and `third` for a walker. The view, the streaming centre
and any camera attached to the spectator move with the actor every tick. Only a vehicle or a walker can be followed;
anything else fails `wrong_actor_type`.

**`unfollow()`.** Stops following. The spectator stays where the follow left it; it does not return to its earlier
pose.

**Camera blueprints.** `sensor.camera.rgb`, `sensor.camera.depth`, `sensor.camera.semantic_segmentation`,
`sensor.camera.instance_segmentation` and `sensor.camera.bounding_boxes`. Their shared attributes are `image_size_x`,
`image_size_y`, `fov` (horizontal degrees, default 90), `sensor_tick` (seconds between captures, 0 = every tick),
`amodal` (0 off) and `min_pixels` (30). An RGB camera adds `exposure_mode` (`auto` by default) and
`exposure_compensation` (0). `render_mode` and `samples_per_pixel` are in the blueprint, but the core's spawn path
currently drops `render_mode`; see [Python API: sensors](/reference/python-api/sensors).

**Spawn in the world.** `world.spawn_actor(bp, transform)` with no `attach_to` gives a camera a fixed world pose.
`camera.set_transform(pose)` moves it; the pose is the camera's own, not the spectator's.

**Attach to an actor.** `world.spawn_actor(bp, offset, attach_to=parent)` mounts the camera on a vehicle or walker. The
offset is in the parent's body frame: **x forward, y left, z up**. Negative x is behind the car. The parent's yaw turns
the offset and the offset's yaw adds to the parent's yaw; the parent's pitch and roll are not composed, so an attached
camera keeps its own pitch. The pose is recomposed at capture time, so a chase camera follows every tick with no extra
calls. `camera.get_transform()` returns the composed **world** pose; `camera.set_transform(offset)` sets the offset
while attached, not a world pose.

**Listen.** `camera.listen(callback)` streams frames once per `world.tick()` in synchronous mode, before the tick
returns. `camera.stop()` stops the stream; `camera.destroy()` removes the actor. `listen` is what makes the core group
sensors and ask a renderer for a capture.

**Free-fly and browser controls.** The page has keyboard and mouse controls (W A S D, mouse, Shift/Ctrl, Tab, 1–6, T,
R, G, P, L, O, H) and URL parameters (`spawn`, `x/y/z/yaw/pitch`, `time`, `rain`, `hud`, `api`). These are page
features, not API methods; a Python script cannot drive the free-fly camera.

**Camera paths (`pathcam`).** The page's `PathCam` (client/src/main.js) takes keys in lon/lat/alt with look points, a
FOV, a tension and `easeEnds`, and follows the terrain; the recorder injects one with `window.__SET_PATH(path)`. The
headless core has the same camera in `core/sim/pathcam.mjs`, used by the take recorder and load-set tools. Neither is a
Python API object. In a Python script a "path" is a loop of `camera.set_transform()` or `spectator.set_transform()`
calls, one per tick.

**The server view, per backend.** In the page, the spectator is the camera. In Unreal, `render.state`'s `view` moves
the server-window camera; it does not affect a sensor capture. In Omniverse the process is headless, so the view is
ignored. In every case a capture carries the camera pose the renderer must draw, so a scripted camera is renderer
independent.

## Notable options

### Chase or bonnet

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
world.get_spectator().unfollow()                     # stays where the follow left it
```

The mode is a view choice, not a sensor: no capture changes because the spectator followed. To capture from the car,
attach a camera as below.

### An attached camera at a body-frame offset

```python
from spatialtwin import Location, Rotation, Transform

bp = world.get_blueprint_library().find("sensor.camera.rgb")
bp.set_attribute("fov", 90)                          # horizontal degrees
chase = world.spawn_actor(bp, Transform(Location(-7.0, 0.0, 3.0), Rotation(pitch=-12)), attach_to=taxi)
chase.listen(lambda image: image.save_to_disk(f"_out/{image.frame:06d}.png"))
for _ in range(30):
    world.tick()
print(chase.get_transform().location)                # composed world pose
```

`fov` is horizontal; the renderer receives the vertical field derived from the image's aspect. `sensor_tick=0.5`
captures every 0.5 simulated seconds while the world still steps at 0.05 s.

### A scripted camera path and the spectator

```python
from spatialtwin import Location, Rotation, Transform

for i in range(60):
    t = i / 59
    pose = Transform(Location(here.x - 30 + 40 * t, here.y - 25 + 30 * t, here.z + 8 + 6 * t),
                     Rotation(pitch=-10, yaw=90))
    cam.set_transform(pose)
    world.get_spectator().set_transform(pose)        # keep the streaming centre with the camera
    world.tick()
world.wait_until_loaded()
```

Move the spectator with a travelling camera. Tiles unload around a spectator left behind, and the next frame can lack
the city. If the camera stays near the spectator, only the camera needs to move.

### Following and capturing at the same time

A follow moves the spectator; an attached camera moves with its parent. They are independent and can run together: a
chase look for the window and a dashboard camera for the dataset. A camera attached to the spectator also moves with a
follow, because the follow updates the spectator's pose. Use `camera.get_transform()` after a tick to see the composed
pose, not the offset you passed.

### Recording a take

`world.start_take(actor, name)` records the actor and the view every tick, resampled to 30 fps; `world.stop_take()`
returns the take. The camera stored in the take is the view path, so moving the spectator during the take changes what
the offline export renders. Takes are the browser/offline route, not a live renderer output.

## The other routes to the same feature

The Python route is the one above: spectator transforms and follows, camera spawn/attach, `fov`/`sensor_tick`, listen
and tick. A minimal follow and read-back:

```python
import spatialtwin

world = spatialtwin.Client("127.0.0.1", 2000).get_world()
spectator = world.get_spectator()
print(spectator.get_transform())
spectator.set_transform(spatialtwin.Transform(location=spatialtwin.Location(1024, 2939, 30),
                                            rotation=spatialtwin.Rotation(pitch=-20, yaw=90)))
world.wait_until_loaded()
```

The wire route is `render.state`'s `view` and `render.capture`'s `camera` block. A capture names the pose, FOV, aspect,
near and far; a renderer draws exactly that pose:

```json
{"event": "render.capture", "frame": 1521, "capture": 42,
 "camera": {"pos": [1024.1, 8.0, 2939.4], "quat": [0, 0, 0, 1],
            "fov_y_deg": 55.0, "aspect": 1.7778, "near": 0.1, "far": 20000}}
```

The browser route is `window.__SET_PATH(path)` in shot/record mode, or the URL parameters for a fixed start pose. The
command-line route is the server's `--start-lat`, `--start-lon` and `--time`; the camera itself is always a Python
actor.

## Debugging

| Symptom | Likely cause | What to read |
|---|---|---|
| `wrong_actor_type` | `follow()` was given a sensor, controller or the spectator | Follow only a vehicle or walker |
| `needs_renderer` | The camera listens but no renderer is attached, or it asks for an output the renderer lacks | `get_server_info()["renderer"]`; the error's `available` list |
| A camera frame is empty or lacks the city | The camera moved but the spectator stayed behind; tiles unloaded | Move the spectator too, or call `wait_until_loaded()` at the destination |
| The attached camera points the wrong way | `set_transform()` on an attached camera sets the offset, not a world pose | Read `camera.get_transform()`; check the x forward/y left/z up frame |
| The follow camera does not move | The actor is destroyed, or no ticks are stepping | `world.tick()`; check `actor.is_alive` |
| `set_transform` seems ignored | In synchronous mode the view updates on the next frame/tick | Tick once, then read the transform |
| The page looks one way, the capture another | The page view and a sensor camera are different actors | Compare the camera's `get_transform()` with the spectator's |

Logs: the core prints `renderer #N` when a client attaches; the Python exception carries `code`; a take records the
view path in its JSON. Per-tick timing is in `World.last_tick` (see [Diagnostics and
timing](/features/diagnostics-and-timing)).

## Limits and availability

| Capability | Browser three.js | Unreal 5 | Omniverse Kit |
|---|---|---|---|
| Spectator transform and follow | Yes | Yes (core-side) | Yes (core-side) |
| Attached cameras | Yes | Yes | Yes |
| Server-window view follows `render.state.view` | The page camera is the spectator | Yes | Ignored; headless |
| Free-fly keyboard controls | Yes | No | No |
| `PathCam` / `__SET_PATH` | Yes, in shot/record mode | Not applicable | Not applicable |
| Python camera-path object | No | No | No |
| A camera on a walker | Yes | Yes | Yes (Rocketbox body) |
| Camera output | All five | All five for road users | All five |

The spectator is a core actor on every live backend, but the *window* it drives exists only in the page and in Unreal.
Omniverse has no window, and a capture is unaffected by any window view. There is no lens distortion, depth of field,
motion blur or exposure control in the camera actor; those belong to a renderer's look or to an offline take.

## Default conditions

| Setting | Default | Notes |
|---|---|---|
| Spectator id | 1 | `world.get_spectator()` |
| Spectator start | 60 m above the start point, pitch −14°, yaw 90° | Read it rather than assuming; `--start-lat`/`--start-lon` move the ground point |
| Follow mode | `chase` (vehicle), `third` (walker) | `bonnet` and `first` are the alternatives |
| `unfollow()` | Stays at the last follow pose | It does not restore the previous spectator pose |
| Camera `fov` | 90° horizontal | The renderer receives the vertical FOV from the aspect |
| `sensor_tick` | 0 (every tick) | Seconds between captures |
| `amodal` | 0 (off) | A positive value asks for amodal fields on that many rows where the renderer serves them |
| `min_pixels` | 30 | Label rows smaller than this are filtered |
| `image_size_x` / `y` | The server's `--res` | RGB always renders at the server size |
| `exposure_mode` | `auto` | RGB only; `manual` uses the time of day's fixed exposure |
| Attached-camera frame | x forward, y left, z up | Negative x is behind; parent pitch/roll are not composed |
| Camera path in Python | None | A loop of `set_transform()` calls |
| Streaming centre | The spectator and every listening camera | Actors within 300 m of the spectator or a camera are sent to renderers |

::: warning The spectator is not a camera in the capture
Moving the spectator changes the page view and the streaming centre; it does not move a sensor camera. A script that
flies a camera across the city must move the spectator too, or the city will not be loaded where the camera looks. The
[how-to](/how-to/move-camera-and-attach) shows both patterns; the [camera reference](/reference/python-api/sensors) has
every attribute.
:::

::: warning A path is not a renderer feature
`PathCam` exists in the page and in the core's tools; there is no `world.follow_path()` or camera-path blueprint.
Every live renderer receives only the pose for a capture, so a per-tick `set_transform()` works on all of them. If a
script depends on `__SET_PATH`, it is a browser-record script, not a Python-API script.
:::

## Related

- [Cameras and sensors](/features/cameras-and-sensors) — the five camera blueprints, groups and outputs.
- [Renderer backends](/features/renderer-backends) — which backend draws a capture and what it serves.
- [Recording takes and datasets](/features/recording) — recording an actor and its view.
- [How to move a camera or attach it to an actor](/how-to/move-camera-and-attach) — the step-by-step patterns.
- [How to spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle) — the actor side of a chase.
- [Python API: actors](/reference/python-api/actors) — `Spectator`, `Sensor`, transforms and follow.
- [Python API: sensors](/reference/python-api/sensors) — every camera attribute.
- [Tick and time](/explanation/tick-and-time) — why a pose is recomposed at capture time.
