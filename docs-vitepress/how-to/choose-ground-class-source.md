---
title: How to choose where ground classes come from
kind: how-to
---

# How to choose where ground classes come from

In a semantic capture from the Omniverse renderer, the pixels of roads, sidewalks and grass get their class from one of
two places: the core (default), which assigns them from the simulation's surface map and adds the classes `gutter`,
`bus_lane`, `plaza` and `footpath`; or the renderer, which keeps the labels stored in the USD export. Only the ground
changes. Buildings, vegetation and actors are labelled the same way in both.

```mermaid
flowchart LR
  subgraph dflt["default: core fills"]
    A1["kit_host.py removes the ground labels<br/>(session layer)"] --> A2["renderer draws semantic + depth<br/>ground pixels are class 0"]
    A2 --> A3["core groundClasses()<br/>class 0 pixel + depth to a 3D point,<br/>surface kind there to a class"]
  end
  subgraph rend["with --renderer-ground-labels"]
    B1["kit_host.py keeps the export's labels<br/>hello: ground_classes renderer"] --> B2["renderer draws semantic<br/>ground has road, sidewalk, grass, terrain"]
    B2 --> B3["core adds no depth plane<br/>and fills nothing"]
  end
```

![Two-mode flow: the export labels the ground, then either the core fills or the renderer keeps its labels](/diagrams/howto-hb-ground-labels.svg)

*Who labels what. The export writes coarse ground classes. By default the renderer releases road, sidewalk, grass and
terrain labels in its session layer, and the core re-fills those pixels. `--renderer-ground-labels` skips the release
and the fill. Curb and markings stay labelled either way.*

## Prerequisites

- The Omniverse renderer and a core, started with `tools/usd/omniverse/run_omniverse.py` ([Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer)). The default mode needs nothing; steps 2 and 3 change it.
- Read the mode off the renderer log (step 4) before you compare two semantic captures.

## 1. How the default fill works

1. `kit_host.py` opens the stage and removes the labels from the ground meshes (`/Tile/Ground/*`) and the road meshes
   (`/Tile/Roads/R*`) in the session layer. The files on disk are not changed. `Curb`, `PaintWhite` and `PaintYellow`
   keep their labels (`curb`, `road_marking`, `lane_marking_yellow`).
2. It connects with a `render.hello` that has no `ground_classes` field. For a renderer named `omniverse` the core
   treats that as `core` (`GROUND_DEFAULT` in `core/api/render.mjs`).
3. For each semantic capture the core also requests a depth plane (and drops it again if your sensor did not ask for
   depth).
4. When the renderer returns the planes, the core visits each pixel whose class is 0 and whose depth is a hit. It turns
   pixel and depth into a world point, asks the simulation's tile data for the surface kind under that point, and writes
   the class for that kind. A pixel more than 0.3 m above or below that surface (a roof, a ledge, a prop) stays 0.

| Surface kind from the simulation | Class written |
|---|---|
| `asphalt` | `road` (3) |
| `sidewalk` | `sidewalk` (4) |
| `busred` | `bus_lane` (10) |
| `gutter` | `gutter` (11) |
| `brick`, `plaza` | `plaza` (13) |
| `path`, `gravel` | `footpath` (14) |
| `grass` | `grass` (16) |
| terrain outside the streets | `terrain` (15) |

The kind is an inference from the simulation's surface map, not something the renderer observed: see
[Ground truth](/explanation/ground-truth).

The renderer log confirms it:

```text
[m0] ground     : released grass …, road …, sidewalk …, terrain … on … ground prims (session layer); kept Curb, PaintWhite, PaintYellow labelled; the core fills the released pixels from the simulation's surface
```

![Two semantic captures compared: core fill with gutter and footpath classes, renderer labels without them](/img/howto/hb-ground-core-vs-renderer.jpg)

*Two runs with different cameras. A: `out/showcase/sem_3.png`, default mode, with `gutter` (dark blue-violet) on 32,097
px and `footpath` (pale beige) on 27,899 px. B: `out/spikes/m1/semantic.png` with `--renderer-ground-labels`, both
counts 0. Compare the class lists, not the pixel positions.*

## 2. Keep the renderer's own labels

Pass the flag through the launcher; everything after `--` goes to `kit_host.py`:

```bash
tools/usd/omniverse/run_omniverse.py -- --renderer-ground-labels
```

If a renderer is already running, run `run_omniverse.py --stop` first. For a container you start by hand,
`-e VALDADA_RENDERER_GROUND_LABELS=1` does the same (accepted values `1`, `true`, `yes`, `on`); the command is in
[Without the launcher](/how-to/run-omniverse-renderer#without-the-launcher).

The renderer then logs:

```text
[m0] ground     : --renderer-ground-labels: keeping the renderer's ground classes (the core fills nothing)
```

and its `render.hello` carries `ground_classes: "renderer"`, so the core adds no depth plane and runs no fill. The
semantic plane has `road`, `sidewalk`, `grass` and `terrain` from the export, plus `curb`, `road_marking` and
`lane_marking_yellow`.

A Kit host you wrote yourself needs one more call: after building the `RendererClient`, call
`scene.hello_with_renderer_ground_labels(client)` so the hello says `renderer`.

## 3. Turn the fill off for every renderer

The core reads the environment variable `VALDRADA_GROUND_CLASSES` at start; `0` disables the fill for every renderer,
whatever its hello says.

```bash
VALDRADA_GROUND_CLASSES=0 tools/usd/omniverse/run_omniverse.py
```

`run_omniverse.py` starts the core with your environment. For a core you start by hand, set the variable on that
command. Prefer the renderer flag when only this renderer should change.

## 4. Check which mode is active

| Where | Core fill | Renderer labels |
|---|---|---|
| Renderer log | `ground     : released …` | `ground     : --renderer-ground-labels: …` |
| Hello line in the renderer log | no `ground_classes` | `ground_classes renderer` |

Two scripts under `tools/usd/omniverse/valdrada_omni/` test the modes. `check_ground_classes.py` sends every hello value (core, renderer, booleans, an unknown
value, a renderer with no depth output) to the real core without Kit and prints `N/M checks passed`.
`check_m1.py --ground-labels core` or `--ground-labels renderer` (default) runs the vehicle check in that mode.

## Cost

| Mode | Measurement | Source |
|---|---|---|
| core fill | 1,504 ms for 530,740 filled pixels on the first tick; M0 tick p50 1,276 ms, p95 2,806 ms | `tools/usd/omniverse/valdrada_omni/README_M0.md`, [Measurements](/reference/measurements) |
| renderer labels | M0 tick p50 176 ms, p95 221 ms | [Measurements](/reference/measurements) (the M0 renderer-labelled baseline) |

The two rows were measured with different scenes (the fill row had vehicles drawn, the other had no actors), so the gap is not only the fill.

The fill cost is why `check_m1.py` defaults to the renderer's labels and measures the fill separately. If you need
the finer ground classes under a latency budget, accept the first-tick cost, or keep the renderer labels.

Design background: [Omniverse design](/explanation/omniverse-design). The hello field and the class table:
[Omniverse client modules](/reference/omniverse-client) and [Semantic classes](/reference/semantic-classes).
