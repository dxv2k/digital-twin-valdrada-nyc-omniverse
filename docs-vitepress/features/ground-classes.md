---
title: Ground classes
kind: feature
---

# Ground classes

Ground classes are the semantic ids of road, sidewalk, gutter, bus lane, plaza, footpath, grass and terrain pixels. By
default the Omniverse renderer leaves those pixels at class 0, and the core fills them after the capture: it computes
the 3D point under each pixel from the frame's depth and looks up which surface the simulation has there
(`groundClasses()` in `core/api/render.mjs`). The result is the ordinary `class_u8` plane your script receives.

```mermaid
flowchart LR
  S["script: world.tick()"] --> C["core: sends render.capture<br/>outputs semantic, plus depth if missing"]
  C --> K["renderer: draws semantic plane and depth plane"]
  K -- "render.result" --> G["core: groundClasses() writes ids into class-0 pixels"]
  G --> D["core: removes the depth plane<br/>if the script did not ask for it"]
  D --> O["script: SemanticSegmentationImage (class_u8)"]
```

![A ground-class map sampled from the live core at W 120th St and Amsterdam Ave](/img/feat/ground-classes-map.png)

*Top-down map, 320 m × 320 m around W 120th St & Amsterdam Ave: one `map.get_surface()` call per metre on the headless
core (seed 1, 102,400 samples, 2026-12-06), coloured with the semantic table. Pale grey is no surface. The thin indigo
lines along the kerbs are `gutter`; the olive paths inside the green are `plaza`. Neither class is in the USD export.*

## Who labels what

| Source | Classes it writes | When |
|---|---|---|
| Renderer, from the USD export | `curb` (5), `road_marking` (6), `lane_marking_yellow` (8) | always |
| Renderer, from the USD export | `road` (3), `sidewalk` (4), `grass` (16), `terrain` (15) | only with `--renderer-ground-labels` |
| Core fill | `road` (3), `sidewalk` (4), `bus_lane` (10), `gutter` (11), `plaza` (13), `footpath` (14), `terrain` (15), `grass` (16) | by default on Omniverse |

At startup the renderer removes the `road`, `sidewalk`, `grass` and `terrain` labels from the ground meshes
(`/World/Tiles/*/Ground/{Asphalt,Sidewalk,Grass,Terrain}` and `Roads/R*`) in the session layer, so those pixels arrive
as class 0 (`release_ground_labels()` in `tools/usd/omniverse/valdrada_omni/scene.py`). The exported USD files on disk
are not changed. `Curb`, `PaintWhite` and `PaintYellow` keep their labels. The renderer's log says
`ground : released …` in this mode and `ground : --renderer-ground-labels: …` in the other.

## Which surface becomes which class

The core's surface query (`streamer.surfaceInfoAt(x, z, 0.3)`, answered by the loaded tiles of the simulation) returns
a surface kind and a height. `KIND_CLASS` in `core/api/render.mjs` maps the kind to a class id:

| Surface kind | Id | Class | Colour (rgb) |
|---|---:|---|---|
| `asphalt` | 3 | `road` | 128, 64, 128 |
| `sidewalk` | 4 | `sidewalk` | 244, 35, 232 |
| `busred` | 10 | `bus_lane` | 180, 80, 20 |
| `gutter` | 11 | `gutter` | 60, 20, 190 |
| `brick`, `plaza` | 13 | `plaza` | 170, 150, 70 |
| `path`, `gravel` | 14 | `footpath` | 230, 200, 180 |
| `grass`, `grassU` | 16 | `grass` | 40, 180, 10 |
| no surface kind, but `terrainAt(x, z)` within 0.3 m | 15 | `terrain` | 152, 251, 152 |

Ids and colours come from `tools/usd/omniverse/semantic_classes.json`; the full table is in
[Semantic classes](/reference/semantic-classes).

## What the core does per pixel

Inputs: the semantic plane, the depth plane, the camera pose (`camera.pos`, `camera.quat`, `fov_y_deg`, `aspect`) and
`depth_max` from the capture. Steps for every pixel:

```mermaid
flowchart TD
  A["pixel (u, v) with class 0?"] -- no --> Z["keep the renderer's class"]
  A -- yes --> B["depth d finite, d > 0, d < 0.999 * depth_max?"]
  B -- no --> Z0["stay 0 (sky, far plane)"]
  B -- yes --> W["world point = camera position + d * ray(u, v)"]
  W --> Q["surfaceInfoAt(x, z): kind and height y0"]
  Q --> T{"|point y - y0| < 0.3 m?"}
  T -- yes --> CL["class of the surface kind"]
  T -- no --> TR{"|point y - terrainAt(x, z)| < 0.3 m?"}
  TR -- yes --> C15["class 15 terrain"]
  TR -- no --> Z1["stay 0 (roof, ledge, prop)"]
```

Details the diagram leaves out:

- Near a tile edge (8 m, `EDGE`) the tile that contains the point may have no answer, because a road laid by one tile can
  overhang the next. The core then asks the tile across the edge, and `across()` searches out to 9 m in 0.5 m steps
  for an answer whose height is within 0.3 m of the pixel's.
- At a kerb the core also probes the four points 0.5 m away (±x, ±z). If one of them holds another surface kind whose
  height is closer by more than `KERB_STEP / 3` = 0.02 m, that kind wins. `KERB_STEP` is 0.06 m.
- `ground_px` counts the pixels written; `ground_ms` is the fill's wall-clock time.

## The cache

The surface answers depend only on the loaded tiles, so the core caches them on a 5 cm lattice (`GCELL` in
`core/api/render.mjs`):

1. A pixel within `dNear` of the camera (where one pixel covers at most 2.5 cm of ground) looks up its 5 cm cell.
2. A new cell is probed once: the cell centre, its four corners and its four neighbours at 0.5 m. If all nine answers
   have the same kind and the heights agree (corners within 2 cm, neighbours within 0.2 m), the cell is marked clean.
   Cells that straddle a tile border are never marked clean.
3. A pixel in a clean cell takes the cell's kind with no further probes, unless its height is within 2 cm of the
   0.3 m tolerance. Every other pixel is probed exactly, as described above.
4. The cache holds at most 262,144 cells (`1 << 18`). It is cleared when the streamer's loaded, unloaded or
   surface-info counts change, and a full cache is cleared at the start of the next capture (never mid-capture).

The cost depends on how many pixels share a cell:

| View (1280 × 720, flat synthetic depth) | Filled pixels | Core, warm p50 | Pre-cache code, warm p50 |
|---|---:|---:|---:|
| 3 m top-down | 921,600 | 65.7 ms | 967.5 ms |
| 25 m top-down | 921,600 | 5,934.2 ms | 5,793 ms |
| 80 m top-down | 858,051 | 8,510.5 ms | 8,338 ms |

Source: `core/api/bench_ground_classes.mjs`, 2026-12-05, `--reps 2` ([Measurements](/reference/measurements#ground-fill)).
Both implementations produce identical pixels. At 25 m and 80 m almost every pixel is a new cell, so the cache does
not help, and a synchronous tick with a high semantic camera takes seconds. In the M0 full-scene run (2026-12-04) the
first fill took 1,504 ms for 530,740 pixels and the run missed its 250 ms p95 bar (`README_M0.md`).

## Measured effect on one frame

Same 1280 × 720 M0 frame, renderer-labelled baseline against core fill (`README_M0.md`, 2026-12-04):

| Class | Baseline | Core fill |
|---|---:|---:|
| `road` | 49.80 % | 46.89 % |
| `sidewalk` | 7.20 % | 7.57 % |
| `gutter` | absent | 2.03 % |
| `plaza` | absent | 0.84 % |
| `terrain` | absent | 0.25 % |
| `footpath` | absent | 0.01 % |

![The renderer's own ground labels in an exported semantic plane](/img/feat/ground-classes-renderer-labels.jpg)

*Renderer-labelled ground: road, sidewalk, curb and white paint only. Different camera from the next image; compare the
class set.*

![The same class table with the core fill on](/img/feat/ground-classes-core-fill.jpg)

*Core fill on (`out/spikes/m0/semantic.png`): a thin gutter band along the kerb, with plaza, footpath and terrain in
small amounts.*

## Choosing the source

The renderer announces its choice in `render.hello`. The core reads `ground_classes` from the hello:

| `ground_classes` in the hello | Core behaviour |
|---|---|
| `"core"` or `true` | adds `depth` to every semantic capture and fills |
| `"renderer"` or `false` | adds nothing, fills nothing |
| absent | fills when `renderer` is `omniverse`; any other name does not fill |
| any other value | the core logs `ignoring ground_classes …` once and uses the renderer's default |

```json
{"method": "render.hello",
 "params": {"protocol": "valdrada.render/0", "renderer": "omniverse",
            "outputs": ["rgb", "depth", "semantic", "instance", "labels"],
            "ground_classes": "renderer"}}
```

The fill also needs the renderer to announce `depth` and the core to have a streamer. If the script did not request
depth, the core adds it to the capture, runs the fill, and deletes the plane before the answer (`dropDepth`).

| Switch | Effect |
|---|---|
| default | `hello` has no `ground_classes`; the renderer releases its ground labels; the core fills |
| `--renderer-ground-labels` on `kit_host.py`, or `VALDADA_RENDERER_GROUND_LABELS=1` in the renderer's environment (spelled `VALDADA`, as in the code; the core's variable below is `VALDRADA`) | the renderer keeps its labels and sends `ground_classes: "renderer"` |
| `VALDRADA_GROUND_CLASSES=0` in the core's environment | no fill for any renderer, whatever the hello says |

Through the launcher, flags for `kit_host.py` go after `--`. `run_omniverse.py` starts the core with your environment
but does not pass `VALDADA_*` variables into the container, so use the flag there:

```bash
tools/usd/omniverse/run_omniverse.py -- --renderer-ground-labels      # renderer's labels, no fill
VALDRADA_GROUND_CLASSES=0 tools/usd/omniverse/run_omniverse.py        # core never fills
```

Python has no switch. A semantic camera returns `class_u8`, `world.get_semantic_classes()` returns the table, and the
fill's cost is in the tick timing:

```python
import spatialtwin

world = spatialtwin.Client("127.0.0.1", 2000).get_world()
cam = world.spawn_actor(world.get_blueprint_library().find("sensor.camera.semantic_segmentation"))
cam.listen(lambda image: print(image.frame, image.classes[0]["name"]))
world.tick()
r = world.last_tick["timing"]["sensors"][0]["renderer"]
print(r.get("ground_ms"), r.get("ground_px"))     # absent when the fill did not run
```

## Pixels that stay class 0

- Unlabelled roof clutter, ledges and props: farther than 0.3 m from every recorded surface. A roof labelled `building`
  keeps that label, because the fill only writes class 0.
- Sky and the far plane: depth at or above `0.999 × depth_max`.
- `roof_structure` (34) on the 24-tile stage. `fit_semantic_budget()` in `scene.py` removes its labels at load because
  the stage needs 137,774 semantic uids and Kit's uid table holds 65,533 (`0xFFFD`). The 314 rooftop AC and vent prims,
  with their 90,092 point instances, take 90,406 of those uids and belong to this class. The fill does not claim them
  because they are not ground. A dataset that needs roof identity cannot use this semantic plane.

## Debugging

| What | Where |
|---|---|
| Did the fill run, and for how long | `timing.sensors[i].renderer.ground_ms` and `ground_px` in `world.last_tick`; both are absent when it did not run |
| Which mode the renderer is in | its log: `ground : released …` (core fills) or `ground : --renderer-ground-labels: …` |
| Which hello the core read | core log `renderer #N: omniverse …` names the renderer; `ignoring ground_classes …` means an invalid hello value |
| Every hello value against the real core, without Kit | `tools/usd/omniverse/valdrada_omni/check_ground_classes.py` (prints `N/M checks passed`) |
| Fill time and identity with the pre-cache code | `node core/api/bench_ground_classes.mjs` |
| M1 vehicle check in either mode | `check_m1.py --ground-labels renderer` (default) or `core` |

Causes of a missing class:

- Gutter, bus lane, plaza and footpath are all absent: the fill did not run. The hello said `"renderer"`,
  `VALDRADA_GROUND_CLASSES=0` is set, or the capture came back without depth.
- Holes along a tile border: no tile answered in the 8 m edge band, and the across-edge search found no height within 0.3 m.
- A slow tick with a high camera: the fill, not the renderer (see the table in the cache section). Use a closer
  camera or `--renderer-ground-labels`.
- A kind boundary off by up to 0.5 m: tiles loaded from the tile cache (`VALDRADA_TILE_CACHE`) store kinds on a 0.5 m
  raster (`core/world/simTile.mjs`).

## Related

- [Semantic segmentation](/features/semantic-segmentation): the 37-class table.
- [The Omniverse renderer](/features/omniverse-renderer): the stage and its uid budget.
- [Renderer backends](/features/renderer-backends)
- [How to choose where ground classes come from](/how-to/choose-ground-class-source)
- [Fix empty semantic captures](/how-to/fix-empty-semantic-captures): uid overflow and other empty-plane failures.
- [Semantic classes](/reference/semantic-classes)
- [Render protocol](/reference/render-protocol#ground-classes)
- [Ground truth](/explanation/ground-truth)
- [Measurements](/reference/measurements#ground-fill)
