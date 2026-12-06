---
title: Ground classes
kind: feature
---

# Ground classes

Ground classes decide which semantic id a pixel of road, pavement, plaza, path or lawn receives. Valdrada can do this
two ways: the renderer labels its own ground meshes, or the core fills the ground from the frame's depth and the
simulation's surface query. The fill lives in `core/api/render.mjs` (`groundClasses` and `groundFill`); the decision is
announced by the renderer in `render.hello`; the result is the ordinary `class_u8` semantic plane a Python script
already receives. The core fill adds the finer street classes the exports lack — gutter, bus lane, plaza and footpath —
but it is not free, and it cannot meet a synchronous tick on a high or far camera.

![A ground-class map sampled from the live core at W 120th St and Amsterdam Ave](/img/feat/ground-classes-map.png)

*A real top-down map, not a render: 320 m × 320 m centred on W 120th St & Amsterdam Ave, sampled by a host script on
2026-12-06 with one `map.get_surface()` call per metre on the headless core (seed 1, port 2140, 102,400 samples). Road, sidewalk, gutter, plaza, footpath and grass
are shown with the semantic table's colours; pale grey is no surface (building interiors and other off-street space).
Look at the narrow indigo gutter lines along the kerbs and the olive plaza paths inside the green: these are exactly
the classes the core fill adds and the USD export does not carry. Bus lane and terrain are in the legend but absent
from this view.*

![The renderer's own ground labels in an exported semantic plane](/img/feat/ground-classes-renderer-labels.jpg)

*The USD export's semantic plane (`docs-vitepress/public/img/usd/sem_2.png`), a sidewalk-level view inside the exported
block. This is the renderer-labelled case: road, sidewalk, curb and white paint, with no gutter, bus lane, plaza or
footpath. It is a different camera from the M0 frame below, so compare the class set, not pixels.*

![The same class table with the core fill on](/img/feat/ground-classes-core-fill.jpg)

*The semantic plane of the M0 full-scene run, 2026-12-04, with the core fill (`out/spikes/m0/semantic.png`). This is a
forward-facing street-level view in that run. The road shrinks slightly relative to the baseline and the gutter appears
as a thin blue-violet band along the kerb; plaza, footpath and terrain are present in small amounts. The measured
shares are in the chart below. The frame is 1280 × 720 and the camera is not the exact view of the previous figure.*

![Measured class shares with and without the core fill](/img/feat/ground-classes-shares.png)

*The same 921,600-pixel M0 frame, measured (`README_M0.md`, 2026-12-04): renderer-labelled baseline in grey, core fill in
blue. Road falls 49.80% → 46.89%, sidewalk rises 7.20% → 7.57%, and gutter appears at 2.03%, plaza at 0.84%,
footpath at 0.01%, terrain at 0.25%. The shown rows sum to 99.35% with the fill and 97.70% in the baseline; the rest is
sky and classes outside the table. A dash means the class was absent in that run.*

![A red bus lane in the browser's own semantic pass](/img/feat/ground-classes-bus-lane.jpg)

*A browser composite from the original tutorials (`docs/assets/figures/controls.jpg`): RGB, semantic and depth of a
125th Street view. The red "BUS" lane in the RGB panel is the `busred` surface kind; the core fill maps it to
`bus_lane` (id 10). That class did not appear in the M0 view. This is the page's own labels, shown because it is the
clearest picture of the surface the fill is naming.*

## The classes

The fill resolves a surface kind into one of seven street classes, with measured terrain as a fallback:

| Id | Class | Surface kinds | What it means |
|---:|---|---|---|
| 3 | `road` | `asphalt` | carriageway; the renderer's own paint keeps a marking class |
| 4 | `sidewalk` | `sidewalk` | the footway along a street |
| 10 | `bus_lane` | `busred` | red-painted bus lane |
| 11 | `gutter` | `gutter` | the narrow drainage strip at the kerb |
| 13 | `plaza` | `brick`, `plaza` | pavers, plazas, bricked footways |
| 14 | `footpath` | `path`, `gravel` | park and off-street paths |
| 16 | `grass` | `grass`, `grassU` | lawns and planted ground |
| 15 | `terrain` | measured terrain | the fallback when no street surface answers within tolerance |

The renderer's own `curb` (5), `road_marking` (6) and `lane_marking_yellow` (8) keep their labels; the fill never
writes them. Class 0 means unlabelled and is the only value the fill is allowed to overwrite. Roof clutter, ledges and
props stay 0 because they are more than 0.3 m from the simulation's surface.

![How the fill decides and what it changes](/diagrams/feat-ground-classes-flow.svg)

*The decision path: a renderer returns sem and depth; the core back-projects a class-0 pixel, asks the streamer's
surface query, and accepts a class only within 0.3 m of that surface. The 5 cm cell cache makes a clean cell answer a
whole pixel run. The right-hand box is the class table; the bottom panels are the two switches and the measured
effect. Look at the cost note: a close camera is cheap because its pixels share 5 cm cells; a far one is not.*

## General features

**Two modes.** `renderer` means the client's own ground meshes keep their class labels. `core` means the client
releases some or all of those labels and the core fills the class-0 pixels from the frame. The default is `core` for
the `unreal` and `omniverse` renderer names; the browser page labels its own and does not use the protocol field.

**The hello field.** A client declares `ground_classes: "core"`, `"renderer"`, `true` or `false`. An unrecognised value
warns once and falls back to that renderer's default. With no field, the core uses its default table; a custom
renderer should send the field explicitly.

**Eligible pixels.** Only `sem == 0` is a candidate. A non-zero class from the renderer is never overwritten. A pixel
whose depth is zero, non-finite, or at/past `depth_max × 0.999` is skipped (sky and the far plane). The world point must
lie within 0.3 m (`GROUND_TOL`) of the queried surface; otherwise the pixel stays 0.

**The depth requirement.** The fill needs the frame's depth. If a semantic capture did not request depth and the
renderer serves it, the core adds `depth` to the capture, runs the fill, and drops the depth plane from the answer
(`timing.ground_ms` still records the cost). A renderer that does not serve depth cannot use the core fill.

**The surface query.** The core asks the streamer (`surfaceInfoAt`) for the kind and height under the pixel. A tile
edge band 8 m wide has no answer of its own; the fill probes across the edge on the pixel's surface. Cached kinds are
0.5 m cells with interpolated heights, so a kind boundary is resolved with a 0.06 m kerb step and a 5 cm cache gate.

**The cache.** Answers are a function of the tile set, not of the frame, so they are cached on a 5 cm lattice across
captures, keyed by the streamer's loaded/unloaded counters. A cell enters the fast path only when its own answer, its
four corners and its four 0.5 m neighbours agree on kind and height; a cell near a kind boundary or a step is probed
exactly. The cache holds up to 262,144 cells and is cleared when the tile set changes.

**The master switch.** `VALDRADA_GROUND_CLASSES=0` on the core disables the fill for every renderer, whatever the hello
says. It is the blunt instrument; prefer the renderer flag when only one backend should change.

**Per-renderer labels.** Unreal's semantic material labels its own ground where it can; its ground meshes hold road,
sidewalk and grass in one piece, so those pixels are the ones the core fills. Omniverse releases road, grass, sidewalk
and terrain labels in the session layer and keeps curb, white paint and yellow paint. The browser labels its own
meshes and has no core-fill seam.

## Notable options

### The default: let the core fill

Do nothing. An Unreal or Omniverse client opens with `ground_classes` absent or `"core"`; the core treats it as opted
in, asks for depth with every semantic capture, and returns the finer classes. In Python the only visible change is the
semantic plane and the timing:

```python
import valdrada

client = valdrada.Client("127.0.0.1", 2000)
world = client.get_world()
cam = world.spawn_actor(world.get_blueprint_library().find("sensor.camera.semantic_segmentation"))
cam.listen(lambda image: print(image.frame, image.classes[0]["name"]))
world.tick()
print(world.last_tick["timing"]["sensors"][0]["renderer"].get("ground_ms"),
      world.last_tick["timing"]["sensors"][0]["renderer"].get("ground_px"))
```

### Keep the renderer's own labels

Pass `--renderer-ground-labels` to `kit_host.py`, or set `VALDADA_RENDERER_GROUND_LABELS=1` in the renderer's
environment. The hello then says `"renderer"`, the core adds no depth and runs no fill, and the semantic plane keeps
the export's road, sidewalk, grass and terrain plus curb and paint. The measured M1 vehicle check uses this mode by
default (`check_m1.py --ground-labels renderer`); `--ground-labels core` runs the same check with the fill and reports
its cost.

```bash
docker run --rm --network host --runtime nvidia --ipc host \
  -e OMNI_KIT_ACCEPT_EULA=YES -e VALDADA_RENDERER_GROUND_LABELS=1 \
  -v "$PWD":/workspace/valdrada:ro valdrada-omniverse:4.5.0 \
  /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py --port 2000
```

### Turn the fill off everywhere

```bash
env -u DISPLAY VALDRADA_GROUND_CLASSES=0 node tools/core/serve.mjs --port 2000 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
```

The semantic plane then carries only what the renderer labelled, for every backend.

### A high camera changes the cost, not the classes

The fill is a function of pixels and surfaces, so a top-down camera makes nearly every pixel a new 5 cm cell. On the
bench (1280 × 720, flat synthetic depth planes, 2026-12-05) the cached path costs 65.7 ms p50 at a 3 m top-down view,
5,934.2 ms at 25 m and 8,510.5 ms at 80 m. The 3 m view is the case where pixels share cells; the 25 m and 80 m views
are almost all new cells, and the cache barely helps. A close semantic camera is fine; a high or far one cannot meet a
synchronous budget with the fill on.

### What stays unlabelled

Roofs, ledges and props are more than 0.3 m from the surface query, so they remain class 0. On Omniverse the
`roof_structure` class is released at load for the 65,533-uid budget and its pixels arrive as 0; the fill does not
claim them because they are not ground. Class 0 is a valid answer, not a missing fill.

## The other routes to the same feature

The Python API exposes the result, not a switch: a semantic camera returns `class_u8`, and
`world.get_map().get_semantic_classes()` returns the table (`id`, `name`, `rgb`). The only way to change the source is
the renderer's hello or the core's environment before startup.

The protocol field:

```json
{"method": "render.hello",
 "params": {"protocol": "valdrada.render/0", "renderer": "omniverse",
            "outputs": ["rgb", "depth", "semantic", "instance", "labels"],
            "ground_classes": "renderer"}}
```

A `render.capture` that asks for `semantic` may receive a `depth` plane added by the core for the fill; the result's
`timing.ground_ms` and `timing.ground_px` say what the fill cost and how many pixels it wrote. The protocol's section
on ground classes is in [Render protocol](/reference/render-protocol#ground-classes).

The command-line routes are `--renderer-ground-labels` on `kit_host.py`, `--ground-labels core|renderer` on
`check_m1.py`, and `VALDRADA_GROUND_CLASSES=0` or `VALDADA_RENDERER_GROUND_LABELS=1` in the environment. The full
surface-kind mapping is in [Semantic classes](/reference/semantic-classes).

## Debugging

| Surface | What to read |
|---|---|
| `timing.ground_ms`, `timing.ground_px` | The fill's own wall clock and pixel count for that capture; absent when the fill did not run |
| Core log | `renderer #N: … (…; tier high)` gives the renderer name the default keys on; a warning `ignoring ground_classes …` means the hello value was invalid |
| Omniverse log | `ground : released …` means core fill; `ground : --renderer-ground-labels: …` means the export's labels |
| `check_ground_classes.py` | Exercises every hello value (core, renderer, booleans, unknown, no depth) against the real core without Kit; prints `N/M checks passed` |
| `check_m1.py --ground-labels core` / `renderer` | Runs the same vehicle check under each mode and reports the fill's cost |
| `bench_ground_classes.mjs` | The fill's time and bit-identity against the pre-cache reference on the real tile set |

Common causes of a missing class:

- **Gutter, bus lane, plaza and footpath absent.** The fill did not run: the renderer said `"renderer"`,
  `VALDRADA_GROUND_CLASSES=0` is set, or the capture did not return depth. Check the renderer log and `ground_px`.
- **Holes along a tile seam.** The surface query had no answer in the 8 m edge band; the across-edge probe may have
  failed on a height mismatch. Check the tile set and the `ground_px` count.
- **A class boundary is one pixel off.** The 0.5 m cached cells and the 0.06 m kerb step are approximations; a close
  camera can show the lattice. Compare with the renderer's own labels if exact edges matter.
- **The frame is slow only when the camera is high.** That is the fill's cell cost, not a renderer regression. Use the
  renderer's labels or a closer camera.
- **Classes change between two otherwise identical ticks.** A depth plane that lags the colour frame changes the world
  points, so it changes ground classes. Use the semantic plane for frame-exact comparisons and investigate depth.

## Limits and availability

| Question | Browser three.js | Unreal 5 | Omniverse Kit |
|---|---|---|---|
| Who labels the ground | The page's own meshes | Renderer, then the core fills unlabelled ground by default | Renderer releases four ground sets, then the core fills by default |
| Gutter, bus lane, plaza, footpath | The page's own perception pass | From the core fill | From the core fill |
| Can the core fill be used | No; there is no protocol seam | Yes, default; the 0.7.1 plugin sends no opt-out | Yes, default; `--renderer-ground-labels` opts out |
| Fill's depth requirement | Not applicable | Served | Served |
| Cost on a close camera | In-process; not measured as a separate fill | 1,504 ms for 530,740 px on the M0 first tick; cached close views are 65.7 ms in the bench | Same core-side cost |
| Cost on a high camera | In-process | Seconds; 5.9 s at 25 m, 8.5 s at 80 m | Seconds |
| What the fill cannot name | Curb, white/yellow paint, roofs, ledges | Same | Same, plus the released `roof_structure` |

The fill is not a geometry change and not a classifier: it reads the simulation's surface records, not the image. A
pixel whose depth does not land on a recorded surface keeps class 0. That is why a roof, a ledge or a prop is never
relabelled as sidewalk.

## Default conditions

| Setting | Default | Notes |
|---|---|---|
| Mode, `unreal` / `omniverse` | `core` | No hello field means the default table |
| Mode, page | Its own labels | Not applicable to the core fill |
| Master switch | On | `VALDRADA_GROUND_CLASSES=0` disables every fill |
| Tolerance | 0.3 m | `GROUND_TOL`; a pixel farther from the surface stays 0 |
| Kerb step | 0.06 m | `KERB_STEP`; a boundary is resolved at the kerb |
| Edge band | 8 m | `EDGE`; probes across a tile edge |
| Cache | 5 cm cells, up to 262,144 | Cleared when the tile set changes |
| Depth at `depth_max × 0.999` | Skipped | Sky and the far plane |
| Class 0 only | Yes | Non-zero classes are never overwritten |
| Unreal default | Fill | `ground_classes` absent |
| Omniverse default | Fill | Releases road, grass, sidewalk, terrain; keeps curb and paint |
| Check default | Renderer labels for M1 | `check_m1.py --ground-labels renderer` |

::: warning The fill is an inference, and it costs
It names the ground from the simulation's surface records and the frame's depth. A depth plane that lags the colour
frame, a missing tile, or a surface kind that is not in the table changes the answer. The M0 run that turned the fill on
paid 1,504 ms on its first tick and missed its 250 ms p95 bar. Use it when the finer classes matter and the camera is
close; use the renderer's labels when the tick budget comes first.
:::

::: warning Roofs are not ground, and Omniverse drops roof labels
The fill will not label a roof. On the Omniverse stage the `roof_structure` class is released to fit the 65,533-uid
table, so those pixels are class 0 even with the renderer's own labels. A dataset that needs roof identity cannot use
this backend's semantic plane as it stands.
:::

## Related

- [Semantic segmentation](/features/semantic-segmentation) — the full 37-class table and the class legend.
- [The Omniverse renderer](/features/omniverse-renderer) — the Kit stage, uid budget and ground flag.
- [Renderer backends](/features/renderer-backends) — which backend serves what.
- [How to choose where ground classes come from](/how-to/choose-ground-class-source) — the command-line path, step by step.
- [Fix empty semantic captures](/how-to/fix-empty-semantic-captures) — the uid overflow and other empty-plane failures.
- [Semantic classes](/reference/semantic-classes) — every id, colour and assignment rule.
- [Render protocol](/reference/render-protocol#ground-classes) — the hello field and the fill's contract.
- [Ground truth](/explanation/ground-truth) — why the class table is the contract and where the fill is an inference.
- [Measurements](/reference/measurements#ground-fill) — the bench and the M0 numbers.
