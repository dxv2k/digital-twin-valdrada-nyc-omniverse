---
title: Renderers
kind: feature
---

# Renderers

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

A renderer backend is the client that turns the core's state into images. The simulation — the clock, traffic,
pedestrians, signals, the actor table, the map, weather decisions and takes — runs once in the core; a backend owns
content and pixels and answers camera captures. This branch ships one renderer client, the Omniverse Kit client, and
the core can also run alone. They share one Python API: the choice is made by which process you start and attach, not
by a flag on a script.

![An Omniverse Kit capture of a street in the 24-tile block](/img/omni/showcase-view3-rgb.jpg)

*A real capture from the 2026-12-05 showcase run (`valdrada_omni/showcase.py`, view 3, 1280 × 720), a live Python-API
frame from the default 24-tile block. The buildings are the exported tile content; the vehicles and walkers are the
core's actors.*

![The core and the renderer separated by the render protocol](/diagrams/feat-renderer-backends-hub.svg)

*The seam in one picture. The core owns the simulation and the render hub; the Omniverse client attaches over
`valdrada.render/0`. With no client attached, the core answers sensor calls with `needs_renderer`. Look at the outputs
column: it is the part a script can observe, and the part that changes when the renderer does.*

## General features

**Backend selection.** There is no `--renderer` flag in the Python API and no runtime switch in `World`. The backend is
whichever client is attached to the API port when a sensor is captured. The core starts with none; a sensor call then
fails with `needs_renderer` instead of returning a frame. Starting a second client on the same port adds it to the set
of attached renderers.

**`renderer` name in the hello.** A client identifies itself in `render.hello`; the core logs it and uses it for the
ground-class default (`unreal` and `omniverse` fill from the core). The Omniverse client announces `omniverse`.

**`outputs`.** The set of planes the client can draw, announced once. The protocol names `rgb`, `depth`, `semantic`,
`instance` and `labels`. The core routes each sensor group only to a renderer that announces the outputs the group
asks for; an unannounced output is a capability gap, not a delayed frame.

**`max_size`.** The largest capture the client accepts. The core reports its own draw size for RGB cameras, so the
practical ceiling is reached by depth, semantic, instance and label cameras with an explicit `image_size_x`/
`image_size_y`. The Omniverse client declares 3840 × 2160 and accepts up to 8192 per axis, rendering a non-RGB side
above 4096 as tiles of at most 4096 and stitching them.

**`tier`.** A quality/load-set hint: `low`, `medium`, `high` or `cinematic`, default `high`. The Omniverse client's
`--quality` announces it and sets its RTX ambient occlusion, indirect diffuse, reflections, texture-resolution
ceiling, streaming budget and subframe count (`high` is Kit's own state and writes nothing; the effect of the tiers on
the image and the tick time is unmeasured). The tier also selects the core's streaming parameters, so it changes what
is loaded even when a renderer ignores the look.

**`ground_classes`.** Who labels ground pixels: `"core"` (the core fills them from depth and its surface query),
`"renderer"` (the client keeps its own labels), or the booleans `true`/`false`. With no field, `omniverse` defaults to
the core. The feature is described on [Ground classes](/features/ground-classes).

**`amodal`.** Whether the client can measure a box behind an occluder. The Omniverse client announces `false` by
default and `true` only with `--amodal-cuboid`. A script that asks for amodal boxes on a renderer that does not
announce them gets visible-only rows, not invented ones.

**Several renderers on one core.** The hub admits any number of clients. `serving()` in `core/api/render.mjs` gives
each capture to exactly one of them — the one that announces the most of that group's outputs; ties go to the first
attached. A group is never split across clients. `world.wait_until_loaded()` returns only when every attached renderer
has the current load set in and reports `pending: 0`; a renderer's `pending` is its `compiling` count, so a slow client
delays the call. A disconnect is reported as `renderer_gone`, distinct from a missing capability.

**Start commands.** The Omniverse client starts through `python3 tools/usd/omniverse/run_omniverse.py`, which starts
the core and the Kit container together and prints the address your script uses. The core alone starts with
`node tools/core/serve.mjs`. Exact flags are in [How to run the Omniverse
renderer](/how-to/run-omniverse-renderer) and [How to build from source](/how-to/build-from-source).

## The two routes

| Route | What it is | Start | Outputs | Coverage and status |
|---|---|---|---|---|
| **Core only** | The simulation, the API, the map, actors, traffic, signals, building records and takes. No GPU, no content, no pixels | `node tools/core/serve.mjs` | None; sensors answer `needs_renderer` | Complete for its scope and used in CI |
| **Omniverse Kit** | USD-ecosystem client: a static 24-tile block by default, or the whole city with the opt-in `--stream`; pooled vehicles (a box for a kind without a model), train boxes, Rocketbox walkers, one cached render product | `run_omniverse.py` inside the launcher, or `kit_host.py` in Isaac Sim 4.5 | RGB, depth, semantic, instance, labels; path-traced RGB; unannounced albedo and normal guides | M0–M3, S4 and the replay look measured; one sensor group per capture; four presets and night emission since M3; captures tiled above 4096 (8192² run on Kit); lamps by day, one open night item; no lit signal lenses or rain; whole-city teleports of minutes. See [The Omniverse renderer](/features/omniverse-renderer) |

The core is also what serves the Python API's building records, road graph and 2D map; those calls never need a
renderer and fail with `needs_renderer` on no backend.

## Pick one

| Job | Use | Why |
|---|---|---|
| Run map, actor, traffic, signal or building logic in CI | Core only | No GPU, no renderer, no content |
| Capture RGB, semantic, instance and depth from a script | Omniverse Kit | The only shipped renderer, on the block or the whole city |
| Work in USD or Isaac Sim, or inspect the exported city | Omniverse Kit outside the API | One block or the whole-city export opened in the GUI |
| Deliver a hero frame or a high-quality sequence | Export to USD, then a USD renderer of your choice | The export is the contract; no live API |

## Several renderers at once

Attaching two clients is supported by the protocol. Start the core once, then attach each client to the same API
port. `get_server_info()["renderer"]` lists what is attached:

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
print(client.get_server_info()["renderer"])
# [{'renderer': 'omniverse', 'version': '0.1.0', 'outputs': ['rgb', 'depth', 'semantic', 'instance', 'labels'],
#   'tier': 'high', 'pending': 0}]
```

Each row carries `renderer`, `version`, `outputs`, `tier`, `pending`, `gpu` and `max_size`; this example shortens them.
`client.get_renderer_info(name="omniverse")` reads one of them as a typed object (name, gpu, outputs, max size, tier,
pending), and `client.wait_for_renderer(name="omniverse")` blocks until that one has attached; without `name` they use
the first renderer.

With two attached, a group that asks for all five outputs goes to the first renderer that announced all five; a
group that asks only for RGB also goes to the first, because both tie on coverage. If one client serves RGB and depth
and the other serves only RGB, an RGB+depth group goes to the first. There is no per-camera renderer selector and no
splitting: to force a backend, attach only that one, or use a second core on another port. `world.wait_until_loaded()`
waits for both, so a slow client delays the call even when the chosen renderer is ready.

## The removed clients

This branch used to ship three more routes: a three.js browser page (also packaged in an Electron server), an Unreal
Engine 5 client, and Blender Cycles for offline takes. They are gone. Their comparison material remains where it
explains the design the Omniverse client kept — [How the whole city loads in
Omniverse](/explanation/omniverse-streaming), [Where the Omniverse client still differs from
Unreal](/explanation/omniverse-status-and-risks) and the parity spec (`docs-vitepress/specs/omniverse-ue5-parity.md`) — but none of them
is a callable backend here. A pipeline written for one of them does not run on this branch; port it to the
Omniverse outputs above or to the core-only calls.

## The wire contract

A minimal hello, which a custom client implements:

```json
{"method": "render.hello",
 "params": {"protocol": "valdrada.render/0", "renderer": "my-client", "version": "0.1.0",
            "outputs": ["rgb", "depth"], "max_size": [1280, 720], "tier": "high",
            "ground_classes": "core", "amodal": false}}
```

The core answers with the class table, vehicle kinds, walker variants, environment, view, load set and output formats,
then sends `render.load`, `render.state` and `render.capture`. The full message set is in [Render
protocol](/reference/render-protocol); the class table is in [Semantic classes](/reference/semantic-classes).

## Debugging

Start with the core log. Each attach prints one line:

```text
[core-api] renderer #1: omniverse valdrada_omni 0.1.0 (rgb, semantic, instance, depth, labels; tier high)
```

That line is the set the hub will route against. `get_server_info()["renderer"]` gives the same list, with `pending`.
If it is absent, no client is attached and every sensor fails `needs_renderer`; the message names the outputs the
group wanted and what the attached clients serve.

| Symptom | What it means | Where to look |
|---|---|---|
| `needs_renderer` | No attached renderer serves any of the group's outputs, or the chosen one lacks some | The error message's `unserved`/`available`; the core's `renderer #N` line |
| `renderer_timeout` | No `render.result` within 180 s (plus `spp` seconds for a path-traced request) | Renderer process alive? Kit compiling shaders? |
| `renderer_gone` | The client disconnected mid-capture, or mid-tick between two sensor groups (the later groups report it too, not `internal`) | Core log `renderer #N (<kind>) detached`; restart the client |
| `unsupported_output` | A client rejected a capture output it does not draw (usually turned into `needs_renderer`) | The client's log; the hello's `outputs` |
| A black or empty frame | Kit returns an empty buffer instead of failing when its semantic uid table overflows (the M0 failure) | Omniverse renderer log: `overflow`, `annotators returned no pixels`; see [Fix empty semantic captures](/how-to/fix-empty-semantic-captures) |
| Two clients, unexpected backend | Ties go to the first attached; groups are never split | `get_server_info()["renderer"]` order; attach only the backend you want |

Per-tick timing is in `World.last_tick["timing"]`; the renderer's own timing object is under
`timing.sensors[i]["renderer"]`. [Diagnostics and timing](/features/diagnostics-and-timing) explains the fields.

## Limits and availability

| Capability | Core only | Omniverse Kit |
|---|:---:|:---:|
| RGB, depth, semantic | No | Yes |
| Instance + labels | No | Road users (M2) |
| Streaming the whole city | N/A | Opt-in `--stream` (tile payloads, newer, measured at seven places); the default is the static 24-tile block |
| Path-traced RGB | No | Yes, through `render_mode="pathtrace"` and `samples_per_pixel` (RTX path tracer, OptiX denoiser) |
| Day/golden/dusk/night, rain | State only | Four presets, night emission, per-camera exposure; no rain (M3) |
| Attach to the headless core | It is the core | Yes |
| Several sensor groups per tick | No | One full-rate group |
| Typical first frame | — | Minutes of PSO/MDL compile |

The Omniverse client serves no lidar, radar, IMU, GNSS, collision or lane-invasion sensors; those are absent from the
API entirely, not renderer gaps. Albedo and normal are served unannounced. Traffic-light lens state is not drawn live;
trains are drawn as boxes with no class and no label row.

## Default conditions

| Setting | Default | Notes |
|---|---|---|
| Attached renderer | None | The core is simulation-only; sensors fail `needs_renderer` |
| Backend choice | By process, not API | No runtime selector; attach the one you want |
| Tier | `high` | Omniverse `--quality`, announced in the hello |
| Capture timeout | 180 s | `VALDRADA_CAPTURE_TIMEOUT_MS`; path tracing adds `spp` seconds |
| Group routing | One renderer, most outputs, first on a tie | Never split across clients |
| `wait_until_loaded` | All attached renderers at `pending: 0` | A slow client delays the call |
| Ground classes | Core fill for `omniverse` | See [Ground classes](/features/ground-classes) |
| Amodal | Off unless announced | Omniverse needs `--amodal-cuboid` |
| RGB size | The core's view size | Label cameras may request their own size up to the client's `max_size` |

::: warning Images from different runs are not pixel-comparable
A 1280 × 720 capture from the block and one from the streaming mode come from different cameras, loaded tile sets and
compile states. Use them to judge treatment and coverage; use the same script, camera and tick for a measurement. The
[measurements](/reference/measurements) page states the scene and the run behind every number.
:::

## Related

- [The Omniverse renderer](/features/omniverse-renderer) — the Kit client in detail, with milestones and limits.
- [Ground classes](/features/ground-classes) — who labels the ground.
- [Cameras and sensors](/features/cameras-and-sensors) — the five outputs and how a group is formed.
- [Diagnostics and timing](/features/diagnostics-and-timing) — where a tick's milliseconds went.
- [How to run the Omniverse renderer](/how-to/run-omniverse-renderer) — the container and compose commands.
- [How to build from source](/how-to/build-from-source) — the core, the exporters and the wheel.
- [Render protocol](/reference/render-protocol) — every message and the routing rules.
- [API on the core and the Omniverse renderer](/reference/api-per-backend) — the surface-by-surface availability table.
