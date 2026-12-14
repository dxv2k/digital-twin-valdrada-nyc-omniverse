---
title: Semantic classes
kind: reference
---

# Semantic classes

The semantic plane carries one class id per pixel, 0–36. The 37 rows live in
`tools/usd/omniverse/semantic_classes.json` as `{id, name, rgb, isthing}`; the core, the Omniverse renderer and the
USD labelling tool all read that file.

```mermaid
flowchart LR
  J["tools/usd/omniverse/semantic_classes.json<br/>37 rows"]
  J --> S["core/api/session.mjs<br/>map.get_semantic_classes"]
  J --> R["valdrada_omni/capture.py<br/>class ids and names"]
  J --> L["tools/usd/label_semantics.py<br/>USD class labels"]
  J --> P["pools.py, walker_pool.py<br/>actor class names"]
  S --> A["your script"]
  L --> E["out/usd export"]
  E --> R
  R --> C["class_u8 plane"]
  G["core/api/render.mjs<br/>ground fill"] --> C
  C --> A
```

![A semantic capture with the palette applied](/img/feat/semantic-segmentation-planes.jpg)

*The `class_u8` plane colourised with the palette below (showcase run, 25 m oblique camera).*

| Id | Name | RGB (r, g, b) | isthing | Written by |
|---:|---|---|:--:|---|
| 0 | `unlabeled` | 0, 0, 0 | no | a pixel no label covers; the ground fill reads only these |
| 1 | `sky` | 70, 130, 180 | no | the renderer: class 0 and depth ≥ 0.999 × `depth_max` becomes sky |
| 2 | `building` | 70, 70, 70 | yes | USD labels on `Buildings`, `Roof_*` and the far `Walls`/`Roofs` |
| 3 | `road` | 128, 64, 128 | no | core ground fill for `asphalt`; the export's `Roads/R*` and `Ground/Asphalt` when kept |
| 4 | `sidewalk` | 244, 35, 232 | no | core ground fill for `sidewalk`; the export's `Ground/Sidewalk` when kept |
| 5 | `curb` | 170, 0, 180 | no | USD label on `Ground/Curb` (the ground release keeps it) |
| 6 | `road_marking` | 255, 255, 255 | no | USD label on `Ground/PaintWhite` (all white paint, crosswalk bars included) |
| 7 | `crosswalk` | 0, 250, 250 | no | none on this branch |
| 8 | `lane_marking_yellow` | 250, 255, 100 | no | USD label on `Ground/PaintYellow` |
| 9 | `bike_lane` | 0, 230, 60 | no | none on this branch |
| 10 | `bus_lane` | 180, 80, 20 | no | core ground fill for `busred` |
| 11 | `gutter` | 60, 20, 190 | no | core ground fill for `gutter` |
| 12 | `detectable_warning` | 200, 140, 0 | no | none on this branch |
| 13 | `plaza` | 170, 150, 70 | no | core ground fill for `brick` and `plaza` |
| 14 | `footpath` | 230, 200, 180 | no | core ground fill for `path` and `gravel` |
| 15 | `terrain` | 152, 251, 152 | no | core ground fill for measured ground; the far `Terrain` |
| 16 | `grass` | 40, 180, 10 | no | core ground fill for `grass` and `grassU`; the export's `Ground/Grass` when kept |
| 17 | `vegetation` | 107, 142, 35 | yes | USD labels on the tree instancers |
| 18 | `water` | 30, 80, 160 | no | USD labels on the far `Water` collection |
| 19 | `car` | 0, 0, 142 | yes | the renderer's vehicle pools: a fleet kind that is neither bus nor truck |
| 20 | `bus` | 0, 60, 100 | yes | the renderer's vehicle pools: only the kinds `bus` and `minibus` |
| 21 | `truck` | 0, 0, 70 | yes | the renderer's vehicle pools: a kind name containing `sprinter`, `ambulance`, `vwvan`, `van`, `truck`, `firetruck`, `carlacola` or `cybertruck` |
| 22 | `bicycle` | 119, 11, 32 | yes | none on this branch (no bicycle actor or prim) |
| 23 | `pedestrian` | 220, 20, 60 | yes | the renderer's walker pool |
| 24 | `traffic_signal` | 250, 170, 30 | yes | USD labels on furniture kinds `signalmast` |
| 25 | `pedestrian_signal` | 210, 90, 190 | yes | USD labels on `signalped` |
| 26 | `street_sign` | 220, 220, 0 | yes | USD labels on `signpole`, `streetsign` |
| 27 | `street_light` | 153, 153, 153 | yes | USD labels on `lampcobra` |
| 28 | `hydrant` | 230, 110, 80 | yes | USD labels on `hydrant` |
| 29 | `street_furniture` | 140, 100, 250 | yes | USD labels on `bench`, `bikerack`, `cone2`, `linknyc`, `litter`, `dumpster`, `mailbox`, `newsbox`, and any unmatched furniture kind |
| 30 | `bus_shelter` | 90, 220, 220 | yes | USD labels on `busshelter` and `foodcart` |
| 31 | `subway_entrance` | 110, 0, 250 | yes | USD labels on `subwayentrance` |
| 32 | `scaffold` | 210, 180, 90 | yes | USD labels on `scaffold` and `viaductpier` |
| 33 | `building_appurtenance` | 120, 70, 0 | yes | USD labels on `awning`, `fireescape`, `standpipe`, `stoop` |
| 34 | `roof_structure` | 120, 160, 210 | yes | USD labels on `RoofClutter`; the block stage releases the class at load (see below) |
| 35 | `bridge` | 20, 170, 120 | no | none on this branch |
| 36 | `rail_track` | 230, 150, 140 | no | none on this branch |

18 of the 37 rows are `isthing`; the rest are ground, structure and background. Class 0 means no label and is the only
value the core's ground fill overwrites.

## Where each id comes from

The export labels prims with `tools/usd/label_semantics.py`, reading the same JSON and checking that every name in its
mapping exists in the table. Its mapping is: `Buildings/B*` and `Roof_*` → `building`; `Roads/R*` → `road`;
`Ground/Asphalt` → `road`, `Ground/Sidewalk` → `sidewalk`, `Ground/Curb` → `curb`, `Ground/PaintWhite` → `road_marking`,
`Ground/PaintYellow` → `lane_marking_yellow`, `Ground/Grass` → `grass`, `Ground/Terrain` → `terrain`; roof clutter →
`roof_structure`; trees → `vegetation`; furniture by kind as the table above lists; the far `Walls` and `Roofs` →
`building`, far `Terrain` → `terrain`, far `Water` → `water`. The whole-city export
(`tools/usd/city_full_to_usd.py`, whose default `--label-policy class` covers the `out/usd_full` stage the renderer opens
with `--stream`) writes class-only labels: one `building` on the `Buildings` container and one `road` on `Roads`, the
ground meshes as above, and the instancers' prototypes only.

The ground meshes are the exception. Which labels survive depends on how the renderer starts:

| Situation | Who writes classes 3, 4, 15, 16 | Who writes 10, 11, 13, 14 |
|---|---|---|
| Block stage, default (`kit_host.py` calls `scene.fit_semantic_budget`) | core ground fill: the labels on `Asphalt`, `Sidewalk`, `Grass`, `Terrain` and `Roads/R*` are removed from the session layer | core ground fill only |
| Block stage with `--renderer-ground-labels` or `VALDADA_RENDERER_GROUND_LABELS=1` | the export's labels stand; the hello says `ground_classes: "renderer"`, so the core fills nothing | not written |
| `--stream` | core ground fill: `stream_usd.py` calls `scene.release_ground_labels` for each loaded near tile, so the labels on its `Ground/{Asphalt,Sidewalk,Grass,Terrain}` and `Roads` are removed from the session layer (unless `--renderer-ground-labels` is set, which keeps them). No whole-stage `fit_semantic_budget` runs | core ground fill only |

The core fill is `groundClasses` in `core/api/render.mjs`. Per pixel:

```mermaid
flowchart TD
  P["pixel with class 0"] --> W["world point from the frame's depth and the camera"]
  W --> G{"streamer ground surface within 0.3 m?"}
  G -- "no" --> Z["class stays 0: roofs, ledges, props"]
  G -- "yes" --> K["surface kind of that tile cell"]
  K --> M{"kind in KIND_CLASS?"}
  M -- "yes" --> C["class from the table below"]
  M -- "no, measured terrain off the streets" --> T["15 terrain"]
```

It runs only on pixels whose class is 0 and maps the streamer's kind through `KIND_CLASS`:

| Ground kind | Class |
|---|---|
| `asphalt` | 3 `road` |
| `sidewalk` | 4 `sidewalk` |
| `busred` | 10 `bus_lane` |
| `gutter` | 11 `gutter` |
| `brick`, `plaza` | 13 `plaza` |
| `path`, `gravel` | 14 `footpath` |
| `grass`, `grassU` | 16 `grass` |
| the measured terrain, off the streets | 15 `terrain` |

A pixel farther than 0.3 m from that ground keeps its class 0, so roofs, ledges and props stay unlabelled. A renderer
that wants no fill says `ground_classes: "renderer"` in `render.hello`; a renderer that names neither mode gets the
default in `GROUND_DEFAULT` (`omniverse`: fill). `VALDRADA_GROUND_CLASSES=0` turns the fill off for every renderer.

## `roof_structure` and the uid table

Kit's semantic-instance annotator allocates uids in a uint16 space (`SEMANTIC_UID_LIMIT = 0xFFFD`, 4,096 reserved).
`scene.fit_semantic_budget` counts the stage's labelled instances and, when they exceed the budget, releases the
largest class first. On the 24-tile block that class is `roof_structure`: 314 prims and 90,092 instances, released in
the session layer, so its pixels arrive as class 0. The class stays in the table for exports that fit. The labels
released this way are the static stage's; actor pools are authored later under `/Sim` and keep their uids.

## What a client receives

`map.get_semantic_classes` returns the rows as they are in the JSON, `{id, name, rgb, isthing}`. `render.hello` carries
the same array as `classes`, and each capture's `labels` block carries it again.

## Sources

| File | Role |
|---|---|
| `tools/usd/omniverse/semantic_classes.json` | the 37 rows, one per id from 0 |
| `core/api/session.mjs` | reads the JSON and serves `map.get_semantic_classes` |
| `tools/core/replay.mjs` | reads the JSON for replayed captures |
| `tools/usd/label_semantics.py` | reads the JSON, writes the USD class labels, checks every mapped name exists |
| `tools/usd/city_full_to_usd.py` | class-only labels for the whole-city export |
| `tools/usd/omniverse/valdrada_omni/capture.py` | reads the JSON; class ids and names; the sky rule |
| `tools/usd/omniverse/valdrada_omni/pools.py`, `walker_pool.py` | actor class names |
| `tools/usd/omniverse/valdrada_omni/scene.py` | `fit_semantic_budget`, `release_ground_labels` |
| `core/api/render.mjs` | `groundClasses`, `KIND_CLASS`, `GROUND_DEFAULT` |
| `PythonAPI/spatialtwin/sensor_data.py` | `SemanticSegmentationImage.colorize` applies the palette |

The Cityscapes-canonical colours (sky, building, road, sidewalk, terrain, vegetation, car, bus, truck, bicycle,
pedestrian, traffic light, traffic sign) are the published values; the others keep the smallest L1 distance between two
rows at 90, except `unlabeled`/`truck` (70) and `car`/`truck` (72).

## Related

- [Instance codes](/reference/instance-codes): ids on the instance plane.
- [Render protocol](/reference/render-protocol): the `class_u8` plane and the fill.
- [How to choose where ground classes come from](/how-to/choose-ground-class-source).
