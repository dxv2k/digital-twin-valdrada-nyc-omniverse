---
title: Semantic segmentation
kind: feature
---

# Semantic segmentation

`sensor.camera.semantic_segmentation` returns one class id per pixel as a uint8 array. The Omniverse renderer writes the
ids from the labels on the USD scene, the core then fills in the ground pixels the renderer left at 0, and
`SemanticSegmentationImage` in `spatialtwin` gives your script the array and the class table.

```mermaid
flowchart LR
  USD["out/usd/*.usda<br/>class label on each prim<br/>(export/label_semantics.py)"] --> ANN["Kit semantic annotator<br/>valdrada_omni/capture.py"]
  POOL["actor pool roots<br/>veh:kind:id, ped:id<br/>(pools.py, walker_pool.py)"] --> ANN
  ANN -->|"class_u8 + depth_f32<br/>sky: class 0 and depth >= 0.999 x depth_max"| RES["render.result"]
  RES --> FILL["core/api/render.mjs<br/>groundClasses()<br/>fills class-0 ground pixels"]
  FILL --> BR["sim/api/bridge.js"]
  BR -->|"semantic event"| PY["SemanticSegmentationImage<br/>to_numpy(), colorize()"]
```

![A semantic capture of the intersection from the 25 m oblique camera](/img/feat/semantic-segmentation-planes.jpg)

*A semantic capture from the 2026-12-05 showcase run (`renderer/tests/acceptance/showcase.py`, view 3 "25 m oblique", frame 30,
Omniverse Kit), coloured with the class table's RGB values: road purple, sidewalk magenta, building grey, vegetation
olive, sky blue, vehicles dark navy, pedestrians red. The white lane paint and crosswalk bars are all `road_marking`
(6), because the export labels `PaintWhite` as one class.*

## The plane

| Property | Value |
|---|---|
| Format | `class_u8`: one uint8 per pixel, row-major, top row first, `width × height` of the capture |
| Values | `0` unlabelled, `1` sky, `2`–`36` the other classes of the table |
| Python type | `SemanticSegmentationImage`; `to_numpy()` returns an `(H, W)` uint8 array |
| Event fields | `frame`, `timestamp`, `transform`, `width`, `height`, `fov`, `classes` |
| `classes` | the table `world.get_semantic_classes()` returns; the first `listen()` of a semantic camera fills it in |
| `colorize(classes=None)` | RGB bytes: each id replaced by its `rgb` from the table |
| `save_to_disk(path, colorize=True)` | an RGB PNG; with `colorize=False` an 8-bit grey PNG of the raw ids |

The table has 37 rows and is stored in `renderer/semantic_classes.json`. The core reads that file and returns it
in its reply to the renderer's `render.hello` and to your script through `map.get_semantic_classes`, so all three use the
same ids. Each row is `{id, name, rgb, isthing}`; 18 rows have `isthing` true. Only a class with `isthing` true can get instance ids
([Instance segmentation](/features/instance-segmentation-and-labels)). The RGB values are in
[Semantic classes](/reference/semantic-classes).

| Group | Ids and names |
|---|---|
| Unlabelled and sky | `0 unlabeled`, `1 sky` |
| Ground and surface (`isthing` false) | `3 road`, `4 sidewalk`, `5 curb`, `6 road_marking`, `7 crosswalk`, `8 lane_marking_yellow`, `9 bike_lane`, `10 bus_lane`, `11 gutter`, `12 detectable_warning`, `13 plaza`, `14 footpath`, `15 terrain`, `16 grass`, `18 water`, `35 bridge`, `36 rail_track` |
| Things (`isthing` true) | `2 building`, `17 vegetation`, `19 car`, `20 bus`, `21 truck`, `22 bicycle`, `23 pedestrian`, `24 traffic_signal`, `25 pedestrian_signal`, `26 street_sign`, `27 street_light`, `28 hydrant`, `29 street_furniture`, `30 bus_shelter`, `31 subway_entrance`, `32 scaffold`, `33 building_appurtenance`, `34 roof_structure` |

## Where each class comes from

A pixel's class is written by one of three steps, in this order. A later step never overwrites a non-zero class.

```mermaid
flowchart LR
  A["1. Kit semantic annotator<br/>reads the labels on the stage<br/>and on the actor pools"] --> B["2. sky rule<br/>class_plane() in capture.py"]
  B --> C["3. core ground fill<br/>groundClasses() in render.mjs"]
```

1. **Labels on the scene.** `export/label_semantics.py` writes a class name onto the prims of every tile layer in
   `out/usd` (Omniverse `SemanticsAPI`, `semanticType = "class"`). The vehicle and walker prims the renderer creates
   for the core's actors get the class of their kind (`car`, `bus`, `truck`, `pedestrian`) when the pool is built
   (`pools.py`, `walker_pool.py`). Kit's semantic annotator reads both in one pass and `class_plane()` in `capture.py`
   turns each label name into the table's id.
2. **The sky rule.** `class_plane()` sets a class-0 pixel to `1` when its depth is at least `0.999 × depth_max`
   (`depth_max` is `min(far, 1000 m)`).
3. **The core's ground fill.** For class-0 pixels that are not sky, `groundClasses()` in `core/api/render.mjs` looks up
   the surface under the pixel in the simulation's tiles.

What the export labels (from `export/label_semantics.py`):

| Prim in the tile layer | Class |
|---|---|
| `Buildings/B####`, `B####_Store`, `Roof_*` | `building` |
| `Roads/R####`, `Ground/Asphalt` | `road` |
| `Ground/Sidewalk`, `Ground/Curb` | `sidewalk`, `curb` |
| `Ground/PaintWhite`, `Ground/PaintYellow` | `road_marking`, `lane_marking_yellow` |
| `Ground/Grass`, `Ground/Terrain` | `grass`, `terrain` |
| `RoofClutter/I_*` | `roof_structure` |
| `Trees/*` | `vegetation` |
| `Furniture/<kind>` | by kind: signal mast `traffic_signal`, pedestrian signal head `pedestrian_signal`, street sign and sign pole `street_sign`, lamp `street_light`, hydrant `hydrant`, bus shelter and food cart `bus_shelter`, subway entrance `subway_entrance`, scaffold and viaduct pier `scaffold`, awning, stoop, fire escape and standpipe `building_appurtenance`, everything else `street_furniture` |
| `Far/Walls`, `Far/Roofs`, `Far/Terrain`, `Far/Water` | `building`, `building`, `terrain`, `water` |

No labeller writes `crosswalk`, `bike_lane`, `detectable_warning`, `bridge`, `rail_track` or `bicycle` on this branch,
so those ids do not occur in a capture. Trains are drawn without a class, so they read 0.

## The ground fill

By default the renderer removes its own labels from `Asphalt`, `Sidewalk`, `Grass`, `Terrain` and the `Roads/R*` prims
when the stage opens (`release_ground_labels()` in `valdrada_omni/scene.py`, written to the session layer; the files
on disk are unchanged). Those pixels arrive as 0, and the core classifies them:

1. When a semantic camera is captured, the core adds `depth` to the request if it is not already there, and drops it
   from the reply afterwards.
2. For each pixel with class 0 and `0 < depth < 0.999 × depth_max`, the core builds the pixel's ray from the camera
   pose, field of view and aspect, and multiplies it by the depth to get a point in the world.
3. It asks the streamer for the ground surface at that point's `x, z`: a surface kind and a height.
4. If the point is within 0.3 m of the surface height, the pixel gets the class of the kind. The core also compares four
   neighbours 0.5 m away so that a kerb step takes the kind whose surface the point lies on, and it asks the tile on the
   other side when the point is within 8 m of a tile edge and its own tile has no answer.
5. Where no surface matches, a point within 0.3 m of the measured terrain height gets `terrain` (15).
6. The core stores the answers on a 5 cm grid (at most 262,144 cells, cleared when tiles load or unload) and reuses a
   cell only where its own and its neighbours' kinds agree. Pixels near a kind boundary are looked up exactly.

| Surface kind in the tile | Class |
|---|---|
| `asphalt` | `3 road` |
| `sidewalk` | `4 sidewalk` |
| `busred` | `10 bus_lane` |
| `gutter` | `11 gutter` |
| `brick`, `plaza` | `13 plaza` |
| `path`, `gravel` | `14 footpath` |
| `grass`, `grassU` | `16 grass` |
| measured terrain | `15 terrain` |

A pixel farther than 0.3 m from the surface (a roof, a ledge, a prop) keeps class 0. The reply's `timing` carries
`ground_ms` and `ground_px`, the time and the number of pixels written. `curb`, the paint classes and everything above
the ground keep the renderer's labels, because the fill only touches class 0.

## What 0 and 1 mean

| Value | Cause |
|---|---|
| `0` | No label on the prim, or the label was released to fit the uid table (`roof_structure`), or the pixel is a roof, ledge or prop that is not on the simulation's ground, or a train |
| `1` | Class 0 and depth at least `0.999 × depth_max` |

Rooftop AC and vent clutter (`roof_structure`, released at load), unlabelled props and trains all read 0, so 0 is not one
class. Count it separately in a dataset.

## Read a class histogram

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

For showcase view 3 (`out/showcase/manifest.json`, 2026-12-05) the run recorded road 29.85 %, building 24.16 %,
sidewalk 18.51 %, road_marking 11.12 %, vegetation 6.92 %, gutter 3.48 %, footpath 3.03 %, and vehicles and furniture
below 1 % each. The shares depend on the camera pose.

## Choose who labels the ground

By default the renderer releases the ground labels and the core fills them; two switches turn that off. The switches,
their environment variables and the `render.hello` values are in [Ground classes](/features/ground-classes#choosing-the-source).

## Check the labels visually

`showcase.py` writes `overlay_N.png`, a 50 % blend of the RGB frame and the coloured class plane. It shows whether a
label sits on the right geometry. The blend has lost the ids, so keep the semantic plane for data.

![The class overlay of the same capture](/img/feat/semantic-segmentation-overlay.jpg)

*`overlay_3.png` of the same run (view 3, frame 30). The tint follows the crosswalk stripes and the tree canopies.*

## Debugging

| Symptom | Where to look | Cause |
|---|---|---|
| The plane is all 0 | renderer log; `ground_ms` / `ground_px` in the timing | the renderer wrote no labels, or the uid table overflowed |
| The capture is empty, not just unlabelled | renderer log: `number of semantics is greater than the maximum number of uids` | the stage needs more than 65,533 semantic uids and Kit returns no annotator data; see [Fix empty semantic captures](/how-to/fix-empty-semantic-captures) |
| Black patches on roofs | renderer log: `semantic: releasing roof_structure labels` | `roof_structure` was released at load |
| No `gutter`, `bus_lane`, `plaza` or `footpath` | `ground_px`; whether `--renderer-ground-labels` or `VALDRADA_GROUND_CLASSES=0` is set | the fill did not run, had no depth, or the camera is beyond the loaded tiles |
| A class id outside the table | `classes` on the image | the table was not received; call `world.get_semantic_classes()` |

The renderer log line `semantic: releasing <class> labels (...)` appears once per run for each class released to fit the
uid table.

## Limits

- The table is fixed at 37 classes, 18 of them things. There is no per-run remapping and no per-pixel probability.
- The semantic annotator allocates uids in a uint16 space, 65,533 ids (`SEMANTIC_UID_LIMIT = 0xFFFD`), and the renderer
  keeps 4,096 in reserve for actors. The default 24-tile stage does not fit, so `fit_semantic_budget()` removes the
  labels of the class with the most instances first: on this stage `roof_structure` (90,406 uids: 90,092 instances in 314
  prims, of the stage's 137,774; `docs/reports/uid_census.md`), which then reads 0. A larger stage releases more classes, or loses the annotator.
- A semantic camera may ask for up to 8192 pixels per side. The renderer draws a side above 4096 as tiles of at most
  4096 and stitches them. In the recorded run, 8192 × 8192 semantic agreed with a direct 2048² capture of the same view
  on 99.993 % of pixels (`check_outputs_parity.py`, 97 of 97 checks, `--aa off`).
- The default stage is the 24-tile block. A camera that leaves it sees no near geometry. With `--stream` the renderer
  loads tiles around each camera; static scenery has class labels only ([World and coverage](/features/world-and-coverage)).

| Setting | Default | Where |
|---|---|---|
| Plane format | `class_u8` | `render.result` |
| Sky rule | class 0 and depth ≥ 0.999 × `depth_max` | `capture.py` `SKY_FRACTION` |
| `depth_max` | `min(far, 1000 m)` | `capture.py` `DEPTH_MAX_M` |
| Semantic uid table | 65,533, reserve 4,096 | `scene.py` |

Ground fill defaults (on, 0.3 m tolerance, 5 cm cache): [Ground classes](/features/ground-classes).

## Related

- [How to decode segmentation planes](/how-to/decode-segmentation): colour and raw-id output.
- [How to fix empty semantic captures](/how-to/fix-empty-semantic-captures): the uid overflow.
- [How to choose where ground classes come from](/how-to/choose-ground-class-source): the ground-label setting.
- [Semantic classes](/reference/semantic-classes): the full table with RGB values.
- [Ground classes](/features/ground-classes): the fill and its limits.
- [Instance segmentation and object labels](/features/instance-segmentation-and-labels): the instance plane.
- [Explanation: OpenUSD and labels](/explanation/openusd-and-labels): how the export carries classes.
