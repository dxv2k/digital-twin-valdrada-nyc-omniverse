# spatialtwin: the Python API of the Valdrada simulator

`spatialtwin` (formerly `valdrada`; `import valdrada` and `import boundless` still work as aliases) drives a running **Valdrada** server (the Valdrada
digital twin of New York City, packaged as a
desktop simulator) over TCP, the way the `carla` package drives a CARLA server:

- spawn vehicles from the NYC fleet and pedestrians (37 outfit variants);
- control vehicles directly (throttle, steer, brake) or hand them to the traffic simulation, with optional turn plans;
- walk pedestrians directly, or send them across the city with an AI controller that routes over sidewalks and
  crosswalks;
- attach cameras for RGB, semantic segmentation, instance segmentation (masks plus visible and amodal boxes, with
  occlusion and the actor id of every object), depth, and bounding boxes;
- step the world in synchronous mode and get every sensor's data for each step;
- query lanes, junctions, spawn points and signal states, and change the time of day, the rain and the amount of
  background traffic.

The package is pure Python (3.8+) with no dependencies. numpy is optional; it enables `to_numpy()` and a few
helpers.

## Install

```sh
pip install dist/spatialtwin-0.3.0-py3-none-any.whl      # from a release (the wheel in the release folder)
pip install -e PythonAPI                                # from a source checkout
```

The package is not published on PyPI: install the release wheel or the checkout. Upgrading from `valdrada` 0.2.x: run
`pip uninstall valdrada` first, then install `spatialtwin` (a wheel install shares the `valdrada/` folder with the old
package, so uninstalling it afterwards would delete the alias); editable installs need `pip install -e PythonAPI` again.
Without installing, `uv run --with-editable /path/to/valdrada/PythonAPI --with numpy script.py` puts `spatialtwin` on the
path of one run.

## Release notes

### 0.3.0

The package is now `spatialtwin` (`import spatialtwin`; install the wheel or `pip install -e PythonAPI`, see Install). `import valdrada` keeps working as an
alias that re-exports everything and emits one `DeprecationWarning`; `import boundless` is repointed to `spatialtwin` the
same way. The error base class is `SpatialTwinError`; `ValdradaError` and `BoundlessError` are the same class.

A renderer that detaches between two sensor groups of one tick now reports `renderer_gone` for the groups not yet sent, in
`World.last_tick["timing"]["sensors"]` (and as a raised error with `raise_on_sensor_error=True`); the core used to report
`internal: P.group is not a function` for them. `examples/data_collection/first_frame.py` takes `--host` and `--port`
(defaults `127.0.0.1` and `2000`).

### 0.2.1

A request carrying a non-finite float (`NaN`, `Infinity`) is now refused by the client before it reaches the wire, with
a `ValueError` that names the offending field:

```
ValueError: map.get_surface: params.location.x is not a finite float (nan); NaN and Infinity cannot be sent
```

JSON has no `NaN`/`Infinity` tokens, so such a frame used to be rejected by the server as `bad_json` and the call then
waited for its timeout (120 s with the default `Client`). The check lives in the transport request encoder and therefore
covers every call — `Map.get_surface`, `World.spawn_actor`, `Actor.set_transform`, camera transforms, `apply_settings`
and the rest. The core (`core/api/server.mjs`) also echoes the request `id` on a `bad_json` reply when the frame's
integer `id` is still readable, so a protocol-level client that does send such a frame gets the error instead of
waiting; the Electron host still answers `id: null`.

### 0.2.0

`World.tick()` now raises `SpatialTwinError("needs_renderer", ...)` when a sensor this client listens to needs outputs the
renderer chosen for its group does not serve (a deterministic capability gap, docs/specs/render-protocol.md 8). This is a
behaviour change for scripts that listened to a camera their renderer could not serve and previously received no frame
silently (or waited):

- Omniverse before M2: `instance` and `labels` are not served, so an instance-segmentation or bounding-box camera now
  fails its tick instead of staying silent.
- Unreal when the `IdMat` or `SemanticMat` material fails to load: the same cameras fail their tick.
- The browser page and a renderer that serves every output are unaffected; the served sensors deliver the same frame
  before any exception.

Transient capture failures (`renderer_timeout`, `renderer_exiting`, `renderer_gone`, `internal`) stay in
`World.last_tick["timing"]["sensors"]` and log one throttled core warning instead of raising. Pass
`World.tick(raise_on_sensor_error=True)` to raise for every capture failure of this client's listening sensors.

Compatibility: a 0.2.0 client with a 0.1.0 core still raises the `needs_renderer` rows that core records (its
`timing.sensors` entries carry no `outputs`/`type_id` details); transient rows from that core are not raised unless
asked for. A 0.1.0 client with a 0.2.0 core never raises (it ignores the added rows), and asynchronous mode still only
logs: there is no `tick()` to raise from.

## Five lines

```python
import spatialtwin
client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()
here = world.get_map().geolocation_to_location(40.80955, -73.95905)    # W 120th St & Amsterdam Ave
print(world.get_map().get_junctions(center=here, radius=60)[0])
```

## Sensors need a renderer

The core simulates and draws nothing; a renderer process (Omniverse, Unreal) attaches to the same address and serves the
cameras. Start both, whichever applies to you: from a source checkout `tools/usd/omniverse/run_omniverse.py` (Omniverse), from
the packaged Unreal build `ValdradaUE.sh` (Windows: `ValdradaUE.ps1` or `.bat`; `--renderer-only --core-host H --port P` attaches
it to a core that already runs), or on Windows the release's `Valdrada.exe`, which draws for itself. Then in the script:

```python
client = spatialtwin.Client("127.0.0.1", 2000)
info = client.wait_for_renderer(timeout=900)   # blocks until one attaches; raises needs_renderer, saying what to start, on timeout
print(info)                                    # e.g. omniverse valdrada_omni 0.1.0 on <GPU> at 127.0.0.1:2000: serves rgb, depth, semantic, ...
```

`client.get_renderer_info()` never waits: it returns a `RendererInfo` (`name`, `gpu`, `outputs`, `max_size`; name `none` when
nothing is attached).

## Frames and units

| | |
|---|---|
| world | ENU metres from 40.7831 N, 73.9712 W: **x east, y north, z up** |
| `Rotation(pitch, yaw, roll)` | degrees; yaw counter-clockwise from east, pitch nose-up positive, roll right-side-down positive |
| attachments (`attach_to=`) | the child's transform is in the parent's body frame: **x forward, y left, z up** |
| images | top-down rows; boxes are `[x, y, w, h]` pixels from the top-left |
| `VehicleControl.steer` | -1 .. 1, positive turns **right** (as in CARLA) |

## Examples

| script | what it shows |
|---|---|
| `examples/omniverse_quickstart.py` | against the Omniverse (or Unreal) renderer: connect, `client.wait_for_renderer()`, spawn rgb + depth + semantic cameras at one pose, save one frame of each. Start the core and renderer first with `tools/usd/omniverse/run_omniverse.py` |
| `examples/quickstart.py` | connect, stream the tiles in, spawn a taxi on autopilot with a chase camera, save frames |
| `examples/intersection_120_amsterdam.py` | a scripted scenario at W 120th St & Amsterdam Ave: a taxi under direct control that stops for the light, autopilot cars with planned turns, pedestrians crossing with AI routes, a pole-mounted camera writing RGB, semantic, instance and COCO boxes, and a dashcam |
| `examples/generate_traffic.py` | fill an area with autopilot vehicles and wandering pedestrians |
| `examples/benchmark.py` | seconds per tick for common sensor setups on your machine |
| `examples/tutorials/` | the scripts of the [tutorials](https://mkturkcan.github.io/valdrada/tutorials/): first steps, cameras, segmentation, depth, bounding boxes, recording a dataset, controlling actors |

The full reference is `Docs/python_api.md`, and the wire protocol is `Docs/protocol.md`.
