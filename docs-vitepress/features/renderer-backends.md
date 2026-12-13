---
title: Renderer backends
kind: feature
---

# Renderer backends

A renderer backend is the client that turns the core's state into images. The simulation — the clock, traffic,
pedestrians, signals, the actor table, the map, weather decisions and takes — runs once in the core; a backend owns
content and pixels and answers camera captures. Valdrada ships four routes: the browser three.js client, the Unreal
Engine 5 renderer, the Omniverse Kit client, and Blender Cycles for offline frames. They differ in startup cost,
coverage, sensor outputs and image quality, but they share one Python API. The choice is made by which process you
start and attach, not by a flag on a script; a script that stays within the outputs its backend serves does not change
when the backend does. The two attachable live clients speak `valdrada.render/0` (`core/api/render.mjs`); the page
runs its own in-process API, and Blender consumes a recorded take's USD instead.

![Four real frames: browser three.js, Unreal Engine 5, Omniverse Kit and Blender Cycles](/img/feat/renderer-backends-four.jpg)

*Top left: the browser reference frame from the quickstart (`docs/assets/guide/first_frame.jpg`). Top right: an Unreal
Engine 5.8 Movie Render Queue take of `t7ArchSoffit` (`docs/assets/guide/unreal_frame.jpg`), an offline cinematic rather
than a live tick. Bottom left: an Omniverse Kit capture of view 1 in the 2026-12-05 showcase (`out/showcase/rgb_1.png`,
`valdrada_omni/showcase.py`), a live Python-API frame. Bottom right: Blender Cycles frame 54 of the same `t7ArchSoffit`
take (`docs/assets/guide/cycles_frame.jpg`). Unreal and Cycles share that shot and camera; the browser and Omniverse
frames are different scenes, so compare material and lighting treatment, not pixels.*

![One core and four renderers, with the outputs each serves](/diagrams/feat-renderer-backends-hub.svg)

*The seam in one picture. The core owns the simulation and the render hub; the three live clients attach over
`valdrada.render/0`, and Blender reads a take's USD from disk (dashed). The browser box has no arrow because the page
has no `render.hello` path: it runs its own simulation and API inside the Electron server, and cannot be attached to
the headless core. Look at the outputs column before choosing a backend: it is the part a script can observe.*

## General features

**Backend selection.** There is no `--renderer` flag in the Python API and no runtime switch in `World`. The backend is
whichever client is attached to the API port when a sensor is captured. The core starts with none; a sensor call then
fails with `needs_renderer` instead of returning a frame. Starting a second client on the same port adds it to the set
of attached renderers.

**`renderer` name in the hello.** A client identifies itself in `render.hello`; the core logs it and uses it for the
ground-class default (`unreal` and `omniverse` fill from the core; the page labels its own). A custom client should use
a name the core recognises if it wants the same defaults.

**`outputs`.** The set of planes the client can draw, announced once. The live protocol names `rgb`, `depth`,
`semantic`, `instance` and `labels`. The core routes each sensor group only to a renderer that announces the outputs
the group asks for; an unannounced output is a capability gap, not a delayed frame.

**`max_size`.** The largest capture the client accepts. The core reports its own draw size for RGB cameras, so the
practical ceiling is reached by depth, semantic, instance and label cameras with an explicit `image_size_x`/
`image_size_y`. Both live renderers declare 3840 × 2160 and accept up to 8192 per axis. Unreal renders a larger
non-RGB capture as one product; Omniverse renders a side above 4096 as tiles of at most 4096 and stitches them, so a
larger request no longer fails the group unless one tile cannot be allocated.

**`tier`.** A quality/load-set hint: `low`, `medium`, `high` or `cinematic`, default `high`. Unreal applies it to
streaming pools, shadows, Lumen and ray tracing. Omniverse has `--quality` and announces it; the tier sets its RTX
ambient occlusion, indirect diffuse, reflections, texture-resolution ceiling, streaming budget and subframe count (`high`
is Kit's own state and writes nothing; the effect of the tiers on the image and the tick time is unmeasured). The tier
also selects the core's streaming parameters, so it changes what is loaded even when a renderer ignores the look.

**`ground_classes`.** Who labels ground pixels: `"core"` (the core fills them from depth and its surface query),
`"renderer"` (the client keeps its own labels), or the booleans `true`/`false`. With no field, `unreal` and
`omniverse` default to the core and the page is not applicable. The feature is described on
[Ground classes](/features/ground-classes).

**`amodal`.** Whether the client can measure a box behind an occluder. Unreal announces it when its id material is
present; Omniverse announces `false` by default and `true` only with `--amodal-cuboid`. A script that asks for amodal
boxes on a renderer that does not announce them gets visible-only rows, not invented ones.

**Several renderers on one core.** The hub admits any number of clients. `serving()` in `core/api/render.mjs` gives each
capture to exactly one of them — the one that announces the most of that group's outputs; ties go to the first attached. A group is never split across
clients. `world.wait_until_loaded()` returns only when every attached renderer has the current load set in and reports
`pending: 0`; a renderer's `pending` is its `compiling` count, so a slow client delays the call. A disconnect is
reported as `renderer_gone`, distinct from a missing capability.

**Start commands.** The browser runs from `client/` with `npm run dev` (or inside the Electron server); Unreal starts
with `./ValdradaUE.sh`; Omniverse starts `kit_host.py` inside Isaac Sim; Blender runs its own render script against a
harvested take. Exact commands and flags are in the table below and in [How to install and start the
simulator](/how-to/install-and-start), [How to run the Omniverse renderer](/how-to/run-omniverse-renderer) and
[How to build from source](/how-to/build-from-source).

## The four routes

| Route | What it is | Start | Outputs | Coverage and status |
|---|---|---|---|---|
| **Browser three.js** | The authoring and reference client: three.js r185/WebGL2, the whole compiled city in 512 m tiles, in-process traffic and perception | `cd client && npm run dev`, or the Electron server (`server/main.js`) | RGB, depth, semantic, instance, labels; all at the window/server size | Complete for its own world. Not attachable to the headless core: no `render.hello`/`render.state` path. The Electron server exposes the page's API over TCP |
| **Unreal Engine 5** | Production live renderer, release 0.7.1: cells and 1–8 km far chunks, Nanite, Lumen, virtual shadow maps, hardware ray tracing | `./ValdradaUE.sh` (or `--core-only` / `--renderer-only`) | RGB and depth always; semantic when the material loads; instance and labels for road users; path-traced RGB on request; albedo and normal unannounced | Widest live set. First tick 2.4–2.5 s with RGB and depth at 1280 × 720 (`--quality low`), then 0.14–0.26 s; 52.9 GB installed |
| **Omniverse Kit** | USD-ecosystem client and second protocol implementation: a static 24-tile block by default, or the whole city with the opt-in `--stream`; pooled vehicles (a box for a kind without a model), train boxes, Rocketbox walkers, one cached render product | `kit_host.py` in Isaac Sim 4.5, normally through the container, or the one-command launcher | RGB, depth, semantic, instance, labels; path-traced RGB; unannounced albedo and normal guides | M0–M3, S4 and the replay look measured; one sensor group per capture; four presets and night emission since M3; captures tiled above 4096 (8192² run on Kit); lamps by day, one open night item; no lit signal lenses or rain; whole-city mode newer, teleports of minutes. See [The Omniverse renderer](/features/omniverse-renderer) |
| **Blender Cycles 4.5** | Offline quality path: renders a recorded take's USD with Cycles and writes frames and depth to disk | `tools/ad` harvest → USD writer → `blender -b` | RGB JPEG and depth, per frame; no labels or instance plane | No API, no tick and no sensor event; the contract is the take folder, not `valdrada.render/0` |

The Cycles route is documented in the repository's `docs/blender-cycles.md`, not on this site: it is the offline
take pipeline, so it has no API page here.

## Pick one

| Job | Use | Why |
|---|---|---|
| Author a building, material, weather look or a shot | Browser | The full city, all five planes and the simulation in one process; fastest feedback |
| Record a take in the city and inspect labels while authoring | Browser / Electron server | Same API surface as the live clients, no separate renderer to start |
| Serve a production Python API with streaming, path tracing and the widest sensor set | Unreal 5 | Cells and far chunks, all five outputs, quality tiers, 0.7.1 release |
| Work in USD or Isaac Sim, check the protocol against a second implementation, or need Rocketbox-only walkers | Omniverse Kit | All five outputs on a static block (default) or, opt-in, the whole city, with a measured scope |
| Deliver a hero frame or a high-quality offline sequence with depth | Blender Cycles | Path-traced quality without a tick budget; RGB and depth only |
| Run map, actor, traffic or signal logic in CI | Core only | No GPU or renderer needed; sensors answer `needs_renderer` by design |

## Several renderers at once

Attaching two clients is supported and is the intended way to compare implementations. Start the core once, then
attach each client to the same API port. `get_server_info()["renderer"]` lists what is attached:

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
print(client.get_server_info()["renderer"])
# [{'renderer': 'unreal', 'version': '0.7.1', 'outputs': ['rgb', 'depth', 'semantic', 'instance', 'labels'],
#   'tier': 'high', 'pending': 0},
#  {'renderer': 'omniverse', 'version': '0.1.0', 'outputs': ['rgb', 'depth', 'semantic', 'instance', 'labels'],
#   'tier': 'high', 'pending': 0}]
```

Each row carries `renderer`, `version`, `outputs`, `tier`, `pending`, `gpu` and `max_size`; this example shortens them.
`client.get_renderer_info(name="unreal")` reads one of them as a typed object (name, gpu, outputs, max size, tier,
pending), and
`client.wait_for_renderer(name="omniverse")` blocks until that one has attached; without `name` they use the first renderer.

With both attached, a group that asks for all five outputs goes to the first renderer that announced all five; a
group that asks only for RGB also goes to the first, because both tie on coverage. If one client serves RGB and depth
and the other serves only RGB, an RGB+depth group goes to the first. There is no per-camera renderer selector and no
splitting: to force a backend, attach only that one, or use a second core on another port. `world.wait_until_loaded()`
waits for both, so a slow client delays the call even when the chosen renderer is ready.

## The other routes to the same feature

The Python API exposes the renderer set but does not choose it:

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
info = client.get_server_info()
print(info["renderer"])          # attached renderers, or None
print(info["sensors"])           # 'served by the renderer client' or 'need a renderer client'
```

The wire protocol is the contract a custom client implements. A minimal hello:

```json
{"method": "render.hello",
 "params": {"protocol": "valdrada.render/0", "renderer": "my-client", "version": "0.1.0",
            "outputs": ["rgb", "depth"], "max_size": [1280, 720], "tier": "high",
            "ground_classes": "core", "amodal": false}}
```

The core answers with the class table, vehicle kinds, walker variants, environment, view, load set and output formats,
then sends `render.load`, `render.state` and `render.capture`. The full message set is in [Render
protocol](/reference/render-protocol); the class table is in [Semantic classes](/reference/semantic-classes).

Command-line and environment routes are per client: `--quality`, `--time`, `--pedestrians` and `--res` on the Electron
server and Unreal launcher; `--host`, `--port`, `--quality`, `--gpu`, `--quality-flag`, `--scene`, `--repo`, `--width`,
`--height`, `--subframes`, `--aa`, `--dlss`, `--state-every`, `--load-timeout`, `--no-scene`, `--no-actors`,
`--no-walkers`, `--glass`/`--no-glass`, `--writer`, `--renderer-ground-labels`, `--label-source`, `--instance-readout`,
`--instance-label-budget`, `--amodal-cuboid`, the cull flags (`--cull-union`, `--cull-frustum`, `--cull-distance`,
`--cull-margin`), `--no-env`, `--env-report`, `--default-aerial`/`--no-default-aerial`, `--exposure-k`,
`--no-night-emission`, `--night-lights-flag`, `--pt-warmup` and `--dev-session` on `kit_host.py`; the harvest, USD and
Blender flags in the Cycles guide. [Command lines and environment](/reference/cli-and-env) is the full reference.

## Debugging

Start with the core log. Each attach prints one line:

```text
[core-api] renderer #2: omniverse valdrada_omni 0.1.0 (rgb, semantic, instance, depth, labels; tier high)
```

That line is the set the hub will route against. `get_server_info()["renderer"]` gives the same list, with `pending`.
If it is absent, no client is attached and every sensor fails `needs_renderer`; the message names the outputs the
group wanted and what the attached clients serve.

| Symptom | What it means | Where to look |
|---|---|---|
| `needs_renderer` | No attached renderer serves any of the group's outputs, or the chosen one lacks some | The error message's `unserved`/`available`; the core's `renderer #N` line |
| `renderer_timeout` | No `render.result` within 180 s (plus `spp` seconds for a path-traced request) | Renderer process alive? Kit compiling shaders? Unreal first tick? |
| `renderer_gone` | The client disconnected mid-capture, or mid-tick between two sensor groups (the later groups report it too, not `internal`) | Core log `renderer #N (<kind>) detached`; restart the client |
| `unsupported_output` | A client rejected a capture output it does not draw (usually turned into `needs_renderer`) | The client's log; the hello's `outputs` |
| A black or empty frame | Some clients return an empty buffer instead of failing when their semantic uid table overflows (the M0 failure) | Omniverse renderer log: `overflow`, `annotators returned no pixels`; see [Fix empty semantic captures](/how-to/fix-empty-semantic-captures) |
| Two clients, unexpected backend | Ties go to the first attached; groups are never split | `get_server_info()["renderer"]` order; attach only the backend you want |

Per-tick timing is in `World.last_tick["timing"]`; the renderer's own timing object is under
`timing.sensors[i]["renderer"]`. [Diagnostics and timing](/features/diagnostics-and-timing) explains the fields.

## Limits and availability

| Capability | Browser three.js | Unreal 5 | Omniverse Kit | Blender Cycles |
|---|:---:|:---:|:---:|:---:|
| RGB, depth, semantic | Yes | Yes | Yes | RGB + depth |
| Instance + labels | Yes | Road users | Road users (M2) | No |
| Streaming the whole city | Yes (512 m tiles) | Yes (cells/chunks) | Opt-in `--stream` (tile payloads, newer, measured at seven places); the default is the static 24-tile block | No; a frozen take |
| Path-traced RGB | No | Yes, through `render_mode="pathtrace"` and `samples_per_pixel` | Yes, through the same two camera attributes (RTX path tracer, OptiX denoiser) | Yes (Cycles) |
| Day/golden/dusk/night, rain | Yes | Four presets; no rain | Four presets, night emission, per-camera exposure; no rain (M3) | The take's baked light |
| Attach to the headless core | No | Yes | Yes | No |
| Several sensor groups per tick | Yes | Yes | One full-rate group | Not applicable |
| Typical first frame | Page boot, 1–2 min cold | 2.4–2.5 s first tick | Minutes of PSO/MDL compile | Seconds to a minute per frame |

None of the live clients serves lidar, radar, IMU, GNSS, collision or lane-invasion sensors; those are absent from the
API on every backend, not renderer gaps. Albedo and normal are served unannounced by both live renderers. Traffic-light
lens state is not drawn live on either renderer; trains are drawn rigid in Unreal and as boxes in Omniverse, with no
class and no label row on either.

## Default conditions

| Setting | Default | Notes |
|---|---|---|
| Attached renderer | None | The core is simulation-only; sensors fail `needs_renderer` |
| Backend choice | By process, not API | No runtime selector; attach the one you want |
| Tier | `high` | Unreal `--quality`; Omniverse `--quality`, announced in the hello |
| Capture timeout | 180 s | `VALDRADA_CAPTURE_TIMEOUT_MS`; path tracing adds `spp` seconds |
| Group routing | One renderer, most outputs, first on a tie | Never split across clients |
| `wait_until_loaded` | All attached renderers at `pending: 0` | A slow client delays the call |
| Ground classes | Core fill for `unreal` and `omniverse` | Page labels its own; see [Ground classes](/features/ground-classes) |
| Amodal | Off unless announced | Unreal needs its id material; Omniverse needs `--amodal-cuboid` |
| RGB size | The server's `--res` | Label cameras may request their own size up to the client's `max_size` |
| Blender output | JPEG + depth per frame | No labels, no instance, no API |

::: warning The browser is a route, not an attachable renderer
`client/src` has no `render.hello` or `render.state` handling. Running the page in a browser or under the Electron
server gives you the full city and all five planes, but it will not answer a headless core's captures. Do not plan a
pipeline that starts the core on one machine and expects the page to attach over the protocol.
:::

::: warning Images from different backends are not pixel-comparable
The four frames at the top come from different scenes, cameras and lighting paths. Use them to judge treatment and
coverage; use the same script, camera and tick for a measurement. The [measurements](/reference/measurements) page
states the scene and the run behind every number, and the [UE/Omniverse parity table](/explanation/omniverse-status-and-risks)
separates what is code-verified, measured and extrapolated.
:::

## Related

- [The Omniverse renderer](/features/omniverse-renderer) — the Kit client in detail, with milestones and limits.
- [Ground classes](/features/ground-classes) — who labels the ground on each backend.
- [Cameras and sensors](/features/cameras-and-sensors) — the five outputs and how a group is formed.
- [Diagnostics and timing](/features/diagnostics-and-timing) — where a tick's milliseconds went.
- [How to install and start the simulator](/how-to/install-and-start) — the Electron and core start paths.
- [How to run the Omniverse renderer](/how-to/run-omniverse-renderer) — the container and compose commands.
- [How to build from source](/how-to/build-from-source) — the client, the core and the Unreal plugin.
- [Render protocol](/reference/render-protocol) — every message and the routing rules.
- [API per backend](/reference/api-per-backend) — the surface-by-surface availability table.
- [Rendering clients and the alternatives](/explanation/rendering-clients) — why there are four routes.
