---
title: Renderers
kind: feature
---

# Renderers

A renderer is a program that connects to the core's TCP port, announces which image planes it can draw in a
`render.hello` message, receives actor poses in `render.state`, and answers each `render.capture` with pixels. This
branch ships one, the Omniverse renderer (`renderer/`, Isaac Sim 4.5 in Docker). The core draws no pixels itself: with no renderer attached, `listen()` on a camera fails with `needs_renderer`, and everything else still runs.

```mermaid
sequenceDiagram
  participant S as your script
  participant C as core (core/api/render.mjs)
  participant K as renderer (valdrada_omni/kit_host.py)
  K->>C: render.hello: renderer, outputs, max_size, tier, ground_classes, amodal
  C-->>K: class table, vehicle kinds, walker variants, env, view, load set, formats
  C->>K: render.load: what to load around the cameras
  K-->>C: render.loaded: pending count
  S->>C: world.tick()
  C->>K: render.state: actor poses (ATRK block)
  C->>K: render.capture: one per sensor group, with outputs
  K-->>C: render.result: planes, labels, timing
  C-->>S: sensor data events
```

![An Omniverse Kit capture of a street in the 24-tile block](/img/omni/showcase-view3-rgb.jpg)

*A capture from the 2026-12-05 showcase run (`renderer/tests/acceptance/showcase.py`, view 3, 1280 × 720) on the default 24-tile
block. The buildings are the exported tile content; the vehicles and walkers are the core's actors.*

## The two setups

| Setup | Start | Outputs | Use |
|---|---|---|---|
| Core only | `node core/serve.mjs` | none; sensors answer `needs_renderer` | map, actors, traffic, signals, building records and takes without a GPU; CI |
| Core and Omniverse | `python3 renderer/run_omniverse.py` (starts both and prints the address), or `kit_host.py` inside Isaac Sim 4.5 | `rgb`, `depth`, `semantic`, `instance`, `labels`; path-traced RGB; albedo and normal guides (served, not announced) | images and labels from a script |

The map, road graph, `render_2d` and building queries are answered by the core and never need a renderer. There is no
`--renderer` option in the Python API: the renderer is whichever program is attached to the port when a sensor is
captured. Flags and commands are in [How to run the Omniverse renderer](/how-to/run-omniverse-renderer) and
[How to build from source](/how-to/build-from-source). The renderer itself is described in
[The Omniverse renderer](/features/omniverse-renderer).

## What `render.hello` announces

| Field | Meaning | Omniverse renderer |
|---|---|---|
| `renderer` | name; the core logs it and uses it for the ground-class default | `omniverse` |
| `outputs` | planes it can draw: `rgb`, `depth`, `semantic`, `instance`, `labels` | all five |
| `max_size` | largest capture it accepts | declares 3840 × 2160, accepts 1 to 8192 per side; a non-RGB side above 4096 is drawn as tiles of at most 4096 and stitched |
| `tier` | `low`, `medium`, `high` or `cinematic`; default `high` | `--quality`; sets RTX ambient occlusion, indirect diffuse, reflections, texture mip and streaming budget and subframes (`high` leaves Kit's own values; the tiers' effect on image and tick time is not measured) |
| `ground_classes` | who labels ground pixels: `"core"` or `true` (the core fills them), `"renderer"` or `false` | omitted, so the core fills (default for `omniverse`); `--renderer-ground-labels` sends `"renderer"` |
| `amodal` | whether it can measure the box behind an occluder | `false`; `true` with `--amodal-cuboid` |
| `gpu`, `version` | shown in `get_server_info()` | `valdrada_omni 0.1.0` |

The core uses `tier` to build the load set it sends in `render.load`: `tierParams` in `core/streaming/stream.mjs` takes the screen-space error (`sse`), the LOD byte and node budgets (`maxBytes`, `maxNodes`), the cell grid size and `viewFar` from `data/data/tiers.json` (built-in defaults for an unknown file or name; an unknown name falls back to `low`). The whole message set is in [Render protocol](/reference/render-protocol).

## Which renderer serves a capture

The script's sensors are grouped by pose (same parent, relative transform, field of view and image size); each group is
one `render.capture`. For a group, `serving()` in `core/api/render.mjs` picks one renderer:

1. For each attached renderer, count how many of the group's outputs it announces.
2. The renderer with the highest count serves the group; on a tie the first attached wins.
3. Outputs that renderer does not announce are reported as unserved, even if another renderer could draw them. A group is
   never split between renderers.
4. If no renderer announces any of the outputs, the capture fails with `needs_renderer`, and the message lists what the
   attached renderers do serve.

`world.wait_until_loaded()` returns when every attached renderer has the current load set and reports `pending: 0`, so
a slow renderer delays it. There is no per-camera renderer choice: to force one, attach only that one, or run a second
core on another port.

## Attaching and inspecting renderers

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
print(client.get_server_info()["renderer"])
# [{'renderer': 'omniverse', 'version': 'valdrada_omni 0.1.0', 'outputs': ['rgb', 'semantic', 'instance', 'depth', 'labels'],
#   'tier': 'high', 'pending': 0, 'max_size': [3840, 2160], 'gpu': ...}]
```

`get_server_info()["renderer"]` is `null` when nothing is attached. `client.get_renderer_info(name="omniverse")` returns
one row as a typed object (`"none"` if absent). `client.wait_for_renderer(name="omniverse", timeout=900)` blocks until
that renderer has attached; the Omniverse cold start takes 10 to 13 minutes because Kit opens the stage first and attaches
last. Without `name` both calls use the first renderer.

## Writing a renderer

A minimal hello:

```json
{"method": "render.hello",
 "params": {"protocol": "valdrada.render/0", "renderer": "my-client", "version": "0.1.0",
            "outputs": ["rgb", "depth"], "max_size": [1280, 720], "tier": "high",
            "ground_classes": "core", "amodal": false}}
```

The core answers with the class table, vehicle kinds, walker variants, train kinds, environment, view, load set and
output formats. It then sends `render.load`, `render.state` and `render.capture`. The renderer must send back:

| Message | When | Required content |
|---|---|---|
| `render.loaded` | after each `render.load` | `frame` and `seq` echoed from the load, `pending` (packages still in flight; `world.wait_until_loaded` waits for 0) |
| `render.result` | after each `render.capture` | `capture` id and `frame` echoed, `width`, `height`, `outputs` in blob order, one binary blob per plane (`rgba8`, `class_u8`, `instance_rgba8`, `depth_f32`), `labels` for `instance` and `labels`, optional `timing`; or `error: {code, message}` (`unsupported_output` becomes `needs_renderer`) |

Message layouts and error codes are in [Render protocol](/reference/render-protocol); the class table is in [Semantic classes](/reference/semantic-classes).

## Debugging

Each attach prints one line in the core log. It is the set the core routes against:

```text
[core-api] renderer #1: omniverse valdrada_omni 0.1.0 (rgb, semantic, instance, depth, labels; tier high)
```

| Symptom | Meaning | Where to look |
|---|---|---|
| `needs_renderer` | no attached renderer announces any of the group's outputs, or the chosen one lacks some | the error's `unserved` and `available`; the core's `renderer #N` line |
| `renderer_timeout` | no `render.result` within 180 s (plus `spp` seconds for a path-traced request) | is the renderer alive; is Kit compiling shaders |
| `renderer_gone` | the renderer disconnected mid-capture, or between two sensor groups of one tick | core log `renderer #N (omniverse) detached`; restart the renderer |
| `unsupported_output` | the renderer rejected an output it does not draw (usually reported as `needs_renderer`) | the renderer's log; the hello's `outputs` |
| A black or empty frame | Kit returned an empty buffer because the semantic uid table overflowed | renderer log: `annotators returned no pixels`; [Fix empty semantic captures](/how-to/fix-empty-semantic-captures) |
| Two renderers, the wrong one answers | ties go to the first attached; groups are not split | order of `get_server_info()["renderer"]` |

Per-tick timing is in `World.last_tick["timing"]`; the renderer's own timing is under `timing.sensors[i]["renderer"]`
([Diagnostics and timing](/features/diagnostics-and-timing)).

## Capabilities

| Capability | Core only | Omniverse |
|---|:---:|---|
| RGB, depth, semantic | no | yes |
| Instance and labels | no | actor pools only ([Instance segmentation](/features/instance-segmentation-and-labels)) |
| Whole city | not applicable | opt-in `--stream`; default is the static 24-tile block ([World and coverage](/features/world-and-coverage)) |
| Path-traced RGB | no | `render_mode="pathtrace"` and `samples_per_pixel` on the RGB camera (RTX path tracer, OptiX denoiser) |
| Time of day and rain | state only | four presets, night emission, per-camera exposure; no rain |
| Sensor groups per tick | none | one at full rate |
| First frame | none | minutes of shader compilation |

The API has no lidar, detection radar, IMU, GNSS, collision or lane-invasion sensors. The UWB radar `sensor.radar.uwb` needs
the separate radio renderer ([Run the radio renderer](/how-to/run-the-radio-renderer)); neither setup above serves it. Traffic-light lenses are not drawn live, and
trains are boxes with no class and no label row.

## Defaults

| Setting | Default | Notes |
|---|---|---|
| Attached renderer | none | sensors fail `needs_renderer` |
| Tier | `high` | `--quality` |
| Capture timeout | 180 s | `VALDRADA_CAPTURE_TIMEOUT_MS`; path tracing adds `spp` seconds |
| Group routing | most announced outputs, first on a tie | never split |
| `wait_until_loaded` | all renderers at `pending: 0` | |
| Ground classes | core fill for `omniverse` | [Ground classes](/features/ground-classes) |
| RGB size | the core's view size | label cameras may ask for their own size up to `max_size` |

Captures from the block and from `--stream` mode differ in camera, loaded tiles and shader-compile state, so compare
images only for the same script, camera and tick. [Measurements](/reference/measurements) states the scene behind each
number.

## Related

- [The Omniverse renderer](/features/omniverse-renderer): the Kit client, milestones and limits.
- [Ground classes](/features/ground-classes): who labels the ground.
- [Cameras and sensors](/features/cameras-and-sensors): the five outputs and how a group is formed.
- [Diagnostics and timing](/features/diagnostics-and-timing): where a tick's milliseconds went.
- [How to run the Omniverse renderer](/how-to/run-omniverse-renderer) and [How to build from source](/how-to/build-from-source).
- [Render protocol](/reference/render-protocol): every message and the routing rules.
- [API on the core and the Omniverse renderer](/reference/api-per-backend): availability per call.
