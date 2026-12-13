---
title: Semantic segmentation
kind: feature
---

# Semantic segmentation

`sensor.camera.semantic_segmentation` returns one class id per pixel: a uint8 plane in which 0 means unlabelled, 1
means sky, and 2–36 name the 37-class table shared by the renderers, the core and the Omniverse export. The pixels come
from the attached renderer's own labelling pass; the core can then fill unlabelled ground pixels from the simulation's
surface, and the Python client can colour the ids with the table it receives from
`world.get_semantic_classes()`. This page describes the plane, the class set, who assigns each class, and where the
backend sets diverge.

![A semantic capture of the intersection from the 25 m oblique camera](/img/feat/semantic-segmentation-planes.jpg)

*A real semantic capture from the 2026-12-05 showcase run (`valdrada_omni/showcase.py`, view 3 "25 m oblique", frame
30, Omniverse Kit). The palette is the class table's: road purple, sidewalk magenta, crosswalk white, building grey,
vegetation olive, sky blue, vehicles dark navy, pedestrians red. Look at the four crosswalks and the white lane paint:
the paint is its own class (`road_marking`, 6) here because the Omniverse export keeps `PaintWhite` labelled; the export
does not split the crosswalk bars into class 7. The image is flat colour by design — it is an id plane, not a shaded
render.*

## General features

### The plane

| Property | Value |
|---|---|
| Format | `class_u8`: one uint8 per pixel |
| Values | `0` unlabelled, `1` sky, `2–36` the table's classes |
| Layout | Row-major, top to bottom; the capture's `width × height` |
| Python type | `SemanticSegmentationImage`; `to_numpy()` returns `(H, W) uint8` |
| Colour | A palette applied for people; ids are the identity |
| Table | 37 rows, 18 of them `isthing`, Cityscapes-compatible where a class is shared |
| Event fields | `frame`, `timestamp`, `transform`, `width`, `height`, `fov`; `classes` is filled on the first `listen()` |

`SemanticSegmentationImage.classes` is populated from `World.get_semantic_classes()` on the first `listen()` of a
semantic camera if the class attribute is still empty. `colorize(classes=None)` maps each id to its RGB with a
256-entry lookup per channel; `save_to_disk(path, colorize=False)` writes the raw ids as an 8-bit grey PNG.

### The 37 classes

Ids and names, grouped by the table's own `isthing` flag. The colour swatches are in the legend below; the canonical
RGB values and each class's owner are in [Semantic classes](/reference/semantic-classes).

| Group | Ids and names |
|---|---|
| Unlabelled and sky | `0 unlabeled`, `1 sky` |
| Ground and surface stuff | `3 road`, `4 sidewalk`, `5 curb`, `6 road_marking`, `7 crosswalk`, `8 lane_marking_yellow`, `9 bike_lane`, `10 bus_lane`, `11 gutter`, `12 detectable_warning`, `13 plaza`, `14 footpath`, `15 terrain`, `16 grass`, `18 water`, `35 bridge`, `36 rail_track` |
| Things | `2 building`, `17 vegetation`, `19 car`, `20 bus`, `21 truck`, `22 bicycle`, `23 pedestrian`, `24 traffic_signal`, `25 pedestrian_signal`, `26 street_sign`, `27 street_light`, `28 hydrant`, `29 street_furniture`, `30 bus_shelter`, `31 subway_entrance`, `32 scaffold`, `33 building_appurtenance`, `34 roof_structure` |

`isthing` is the table's flag, not a judgement about the scene: `building` and `vegetation` are things in this table, so
the reference instance pass gives them ids and label rows; `road`, `sidewalk`, `terrain` and the other stuff classes do
not. A renderer may still serve fewer things than the flag allows — Omniverse serves instance ids only for its actor
pools. A thing's pixels carry a class on the semantic plane and, where the renderer assigns one, a code on the instance
plane; a stuff class has no instance code.

![The 37-class colour legend](/img/feat/semantic-segmentation-legend.png)

*The legend generated from `client/src/perception/segRender.js` `CLASS_ROWS`, the single source of truth the core
parses for `map.get_semantic_classes` and the Omniverse export reads from `semantic_classes.json`. Read the id and name,
not the swatch alone: 19 car, 20 bus and 21 truck are three very dark navies, and 13 plaza and 32 scaffold are close
tans. The `thing` / `stuff` line under each name is the `isthing` flag that decides whether the class can own an
instance id.*

![Renderer labels, the core ground fill and the client](/diagrams/feat-semantic-segmentation.svg)

*The three writers of a semantic pixel: the renderer labels what it drew, the core fills only class-0 pixels that lie
on the simulation's ground, and the client reads ids or applies the palette. The fill never overwrites a renderer's
label, which is why an Omniverse capture can contain curb and paint classes the Unreal fill cannot produce.*

### Who assigns a class

Three passes can write the plane, in this order:

1. **The renderer's labelling pass.** The browser page, Unreal and Omniverse each write a class for the geometry they
   labelled. What they label differs: the browser labels every drawn thing and its own ground; Unreal labels components
   through a stencil and leaves whole ground meshes unlabelled; Omniverse labels semantic prims and releases some of
   them at load.
2. **The core's ground fill.** When a renderer opts in (`ground_classes: "core"` or the default for `unreal` and
   `omniverse`), the core reads pixels whose class is still 0, unprojects each through the frame's depth, asks the
   streamer for the surface at that point, and writes the surface's class if the point is within 0.3 m of the surface.
   It never overwrites a renderer's non-zero class. The browser page is not a renderer client and labels its own ground
   in-process, so this pass does not run for it.
3. **Nothing else.** A pixel that neither pass labels stays 0. The client receives 0; it is not an error code and it is
   not "background" in a single sense.

The ground fill's surface mapping is `asphalt → 3 road`, `sidewalk → 4`, `busred → 10 bus_lane`, `gutter → 11`,
`brick`/`plaza → 13`, `path`/`gravel → 14 footpath`, `grass`/`grassU → 16`, measured terrain → `15`. Sky is not ground:
the fill skips a pixel at or beyond `0.999 × depth_max`, which is why the depth plane must be present and current for a
semantic capture that uses the fill.

### What 0 and 1 mean

| Value | Meaning | How it arises |
|---|---|---|
| `0 unlabeled` | The pixel has no class from any pass | The renderer did not label it and the ground fill had no answer; or the renderer deliberately released the label; or the geometry is a roof, ledge or prop that is not on the simulation's ground |
| `1 sky` | Background with no geometry behind it | Browser: the sky/background is labelled; Unreal and Omniverse: class 0 **and** depth at least `0.999 × depth_max` |

Class 0 is therefore ambiguous. A roof pixel, a released `roof_structure` instance, a tree canopy above the ground and a
genuinely unlabelled wall all read 0. Do not treat 0 as a single semantic class in a dataset without checking the
backend and the capture's history.

## Notable options

### Read a class histogram

```python
import numpy as np

sem = latest["semantic"]
ids = sem.to_numpy()
counts = np.bincount(ids.ravel(), minlength=256)
for row in sem.classes:
    n = int(counts[row["id"]])
    if n:
        print(row["id"], row["name"], f"{100.0 * n / ids.size:.2f}%")
```

The showcase run records the same histogram for each view. In view 3 it reports road 29.85 %, building 24.16 %,
sidewalk 18.51 %, road_marking 11.12 %, vegetation 6.92 %, gutter 3.48 %, footpath 3.03 %, then vehicles and furniture
in fractions of a percent. Those shares are a property of the pose and the renderer's class set, not a fixed scene
budget.

### Choose who labels the ground

Omniverse releases `Asphalt`, `Sidewalk`, `Grass`, `Terrain` and `Roads/R*` in the session layer by default and lets the
core fill them. To keep the renderer's own ground labels instead:

```bash
kit_host.py --renderer-ground-labels        # or VALDADA_RENDERER_GROUND_LABELS=1
```

The hello then sends `ground_classes: "renderer"` and the core adds no depth and runs no fill. To disable the core fill
globally, set `VALDRADA_GROUND_CLASSES=0`; renderers that fill themselves are unaffected. The trade-off is the feature of
[Ground classes](/features/ground-classes): the fill produces finer surface kinds (gutter, bus lane, plaza, footpath)
but infers them from the simulation surface, while the renderer's own labels know the material it drew.

### Use the debug overlay

The browser perception pass can bake an RGB + class tint overlay (`overlay_*.png` in the showcase). It is a reading aid,
not a sensor output: the tinted image has lost the ids. Keep the semantic plane when the ids matter.

![The class overlay of the same capture](/img/feat/semantic-segmentation-overlay.jpg)

*The showcase run's debug overlay for view 3, frame 30. The RGB texture is visible under the class tint: look at the
crosswalk stripes and the tree canopies to see how the tint follows the geometry. This is the fastest way to spot a
misaligned or missing label; it is not a substitute for the id plane.*

## Other ways to reach the same feature

- **Python API:** `sensor.camera.semantic_segmentation`; `SemanticSegmentationImage.to_numpy()`,
  `colorize()`, `save_to_disk(colorize=False)`, `World.get_semantic_classes()`. The full table is
  [Python API: Sensors](/reference/python-api/sensors).
- **Render protocol:** request `semantic`; the result plane is `class_u8`. A renderer declares its ground ownership
  with `ground_classes` in `render.hello` (`"core"`, `"renderer"`, `true` or `false`). The core's fill reads the
  capture's `depth` and `depth_max` and reports `ground_ms` and `ground_px` in the timing. See
  [Render protocol](/reference/render-protocol).
- **Command line / environment:** `--renderer-ground-labels` or `VALDADA_RENDERER_GROUND_LABELS=1` keeps the
  renderer's ground labels; `VALDRADA_GROUND_CLASSES=0` disables the core fill. There is no flag to select a class set:
  the 37 rows are the contract. See [CLI and environment](/reference/cli-and-env).

## Debugging

| Symptom | What to read | Likely cause |
|---|---|---|
| The plane is all 0 | the renderer's log, the hello's `outputs`, `ground_ms`/`ground_px` | The renderer did not label; the semantic uid table overflowed; or the fill had no depth / no ground answer |
| The capture is empty, not just unlabelled | renderer log for the semantic uid error | The stage exceeded the 65,533-uid table and the annotator produced no data at all; see [Fix empty semantic captures](/how-to/fix-empty-semantic-captures) |
| Large black patches | the backend's class set | `roof_structure` released on Omniverse; unlabelled ground on Unreal; a prop off the ground |
| Ground classes are missing or coarse | `ground_ms`/`ground_px`, the streamer's load state | Fill disabled, depth missing, or the camera is far from the loaded tiles; see [Ground classes](/features/ground-classes) |
| Sky share differs from another backend | `depth_max` and the sky rule | Both live renderers use class 0 + depth ≥ 0.999 × `depth_max`; the values differ when a camera's `far` is below 1000 m |
| A class id is outside the table | `classes` on the sensor, `map.get_semantic_classes()` | A stale or foreign class table; the client did not receive the hello's table |

The core log's `semantic: releasing <class> labels (...)` line is the direct evidence for a released class. The
`ground: released ...` line names the ground prims the core will fill. Both are per run, not per tick.

## Limits and availability

- **37 classes, 18 things.** No user-defined classes, no per-run remapping. The table is the contract.
- **One class per pixel.** No probability, no top-k, no logits. Compose your own uncertainty from depth and instance
  geometry if you need it.
- **Semantic ids are uint8.** A renderer that writes an id outside 0–255 is outside the protocol.
- **Omniverse's uid budget.** The 24-tile stage exceeds the 65,533-uid semantic table; `roof_structure` is released and
  its pixels are 0. A larger stage can lose more classes, or lose the annotator entirely.
- **Omniverse coverage is the static block by default.** Classes outside the 24 tiles are not in the default stage; a camera
  that leaves the block sees no near geometry. With the opt-in `--stream` the whole city is covered, with class labels only
  on static scenery (no per-building instance ids; building identity comes through the metadata API).
- **Omniverse capture size.** A semantic camera may ask for up to 8192 per axis. A side above 4096 is rendered as tiles
  of at most 4096 and stitched, with the labels rebuilt from the stitched instance plane, so a vehicle crossing a tile
  border is one row. This is host-tested and was run on Kit: 8192 × 8192 semantic agrees with a direct 2048² capture of the same view on 99.993 % of pixels (cold start, quiet GPU, `check_outputs_parity.py` 97/97, `--aa off`).

### The per-backend class sets

| Class or group | Browser three.js | Unreal 5 | Omniverse Kit |
|---|---|---|---|
| `road`, `sidewalk`, `terrain`, `grass` | renderer's own | core fill | core fill (released at load) |
| `gutter`, `bus_lane`, `plaza`, `footpath` | renderer's own | core fill from surface kind | core fill from surface kind |
| `curb` (5) | yes | no class; reads as ground | yes (`Curb` kept) |
| `road_marking` (6) | yes | paint reads as `road` | yes (`PaintWhite` kept) |
| `lane_marking_yellow` (8) | yes | paint reads as `road` | yes (`PaintYellow` kept) |
| `crosswalk` (7) | yes, split from paint | no | no (`PaintWhite` maps to `road_marking`) |
| `roof_structure` (34) | where the drawn content has it | where the content has it | released: pixels arrive as 0 |
| Sky (1) | labelled background | class 0 + depth ≥ 0.999 × `depth_max` | class 0 + depth ≥ 0.999 × `depth_max` |
| Other things (vehicles, pedestrians, furniture) | every drawn thing | components it labels | actor-pool roots only; trains are not instances |

The sets are not identical, so a histogram is comparable only within one backend and one class-ownership setting.
Omniverse is the one that can hand ground labelling back with `--renderer-ground-labels`; Unreal always takes the core
fill; the browser always labels its own ground.

::: warning Do not compare histograms across backends
The same pose on Unreal and Omniverse can differ by several percent in `road` or `sidewalk` share because one fill is
inferred from the surface and the other keeps the export's labels; the sky rules use different `depth_max`. A model
trained on one backend's histograms needs the same backend at inference.
:::

::: warning Class 0 is not "background"
It can mean unlabelled geometry, a released class, a roof or a prop off the simulation's ground. Count it, inspect the
backend, and do not map it to a background class without a rule.
:::

::: warning A released class is silent
Omniverse releases `roof_structure` to fit the uid table; there is no per-pixel error. The only evidence is the
renderer log line and the class histogram. If a rooftop dataset matters, check the log before trusting class 34.
:::

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| Plane format | `class_u8` | one uint8 per pixel |
| Class table | 37 rows, 18 things | `client/src/perception/segRender.js` `CLASS_ROWS` |
| `0` | unlabelled | no pass wrote a class |
| `1` | sky | backend-specific rule |
| Ground fill | on for `unreal` and `omniverse` | a renderer can opt out with `ground_classes`; the browser labels its own ground |
| Ground tolerance | 0.3 m | a pixel farther from the surface keeps class 0 |
| Fill input | the capture's `depth` and `depth_max` | the core adds depth to a semantic capture and drops it again |
| Fill cache | 5 cm lattice | `GROUND_CACHE_MAX = 262,144` entries |
| `VALDRADA_GROUND_CLASSES` | on | `0` disables the core fill |
| Omniverse semantic uid table | 65,533 | `roof_structure` released on the 24-tile stage |
| Omniverse ground labels | released | `--renderer-ground-labels` opts out |

## Related

- [How to decode segmentation planes](/how-to/decode-segmentation) — colour and raw-id output.
- [How to fix empty semantic captures](/how-to/fix-empty-semantic-captures) — the uid overflow.
- [How to choose where ground classes come from](/how-to/choose-ground-class-source) — the ownership choice.
- [Semantic classes](/reference/semantic-classes) — the full RGB/isthing table and each class's owner.
- [Ground classes](/features/ground-classes) — the fill and its limits.
- [Instance segmentation and object labels](/features/instance-segmentation-and-labels) — the other plane.
- [Explanation: ground truth](/explanation/ground-truth) — why labels are simulation state.
- [Explanation: OpenUSD and labels](/explanation/openusd-and-labels) — how the export carries classes.
