---
title: Semantic classes
kind: reference
---

# Semantic classes

The 37-class segmentation table. Ids 0–36, Cityscapes-compatible names and colours. The table is defined once in
`client/src/perception/segRender.js` (`CLASS_ROWS`, exported as `CLASSES`); the core parses the same rows for
`map.get_semantic_classes` and `render.hello`; `tools/usd/label_semantics.py` exports them verbatim to
`tools/usd/omniverse/semantic_classes.json`, which the Omniverse client and its checks read.

`isthing` is the table's own flag: 18 of the 37 classes are things. The core's ground fill and the renderers write only
these ids; class 0 means unlabelled.

| Id | Name | RGB (r, g, b) | isthing | Assigned by |
|---:|---|---|:--:|---|
| 0 | `unlabeled` | 0, 0, 0 | no | renderer: no label; the core fill only reads class 0 |
| 1 | `sky` | 70, 130, 180 | no | renderer: background with no geometry behind it |
| 2 | `building` | 70, 70, 70 | yes | renderer: building and roof meshes |
| 3 | `road` | 128, 64, 128 | no | renderer: road/asphalt meshes; or core fill for `asphalt` |
| 4 | `sidewalk` | 244, 35, 232 | no | renderer: sidewalk mesh; or core fill for `sidewalk` |
| 5 | `curb` | 170, 0, 180 | no | renderer: curb mesh; never core-filled |
| 6 | `road_marking` | 255, 255, 255 | no | renderer: white paint; the Omniverse export maps `PaintWhite` here |
| 7 | `crosswalk` | 0, 250, 250 | no | renderer: the three.js paint pass splits crosswalk bars; the Omniverse export does not |
| 8 | `lane_marking_yellow` | 250, 255, 100 | no | renderer: yellow paint (`PaintYellow`) |
| 9 | `bike_lane` | 0, 230, 60 | no | renderer: green-paint ground material |
| 10 | `bus_lane` | 180, 80, 20 | no | core fill for `busred` |
| 11 | `gutter` | 60, 20, 190 | no | core fill for `gutter` |
| 12 | `detectable_warning` | 200, 140, 0 | no | renderer: dome-plate ground materials |
| 13 | `plaza` | 170, 150, 70 | no | renderer: brick/paver materials; or core fill for `brick`/`plaza` |
| 14 | `footpath` | 230, 200, 180 | no | renderer: park paths; or core fill for `path`/`gravel` |
| 15 | `terrain` | 152, 251, 152 | no | renderer: terrain mesh and far terrain; or core fill for the measured ground |
| 16 | `grass` | 40, 180, 10 | no | renderer: grass mesh; or core fill for `grass` |
| 17 | `vegetation` | 107, 142, 35 | yes | renderer: tree instancers |
| 18 | `water` | 30, 80, 160 | no | renderer: water meshes |
| 19 | `car` | 0, 0, 142 | yes | renderer: vehicle pools and instances |
| 20 | `bus` | 0, 60, 100 | yes | renderer: vehicle pools: only the literal `bus` and `minibus` kinds |
| 21 | `truck` | 0, 0, 70 | yes | renderer: vehicle pools: the van/truck kind-name rule |
| 22 | `bicycle` | 119, 11, 32 | yes | renderer: bicycle geometry, where present |
| 23 | `pedestrian` | 220, 20, 60 | yes | renderer: walker pools and crowd instances |
| 24 | `traffic_signal` | 250, 170, 30 | yes | renderer: signal masts, heads and lenses |
| 25 | `pedestrian_signal` | 210, 90, 190 | yes | renderer: pedestrian signal heads |
| 26 | `street_sign` | 220, 220, 0 | yes | renderer: sign and sign-pole pools |
| 27 | `street_light` | 153, 153, 153 | yes | renderer: lamp pools |
| 28 | `hydrant` | 230, 110, 80 | yes | renderer: hydrant props |
| 29 | `street_furniture` | 140, 100, 250 | yes | renderer: furniture pools not in a more specific class |
| 30 | `bus_shelter` | 90, 220, 220 | yes | renderer: bus shelters, newsstands, food carts |
| 31 | `subway_entrance` | 110, 0, 250 | yes | renderer: subway entrances |
| 32 | `scaffold` | 210, 180, 90 | yes | renderer: scaffolding and viaduct piers |
| 33 | `building_appurtenance` | 120, 70, 0 | yes | renderer: awnings, stoops, fire escapes, standpipes |
| 34 | `roof_structure` | 120, 160, 210 | yes | renderer: rooftop clutter; the Omniverse client releases this label at load |
| 35 | `bridge` | 20, 170, 120 | no | renderer: bridge geometry |
| 36 | `rail_track` | 230, 150, 140 | no | renderer: the rail layer's bed, sleepers, rails and cut walls |

"Core fill" means the `groundClasses` pass in `core/api/render.mjs`, which writes a class only into pixels the renderer
returned as 0 and only when the renderer opted in (`ground_classes: "core"` or a defaulted `unreal`/`omniverse`). See
[Render protocol: ground classes](/reference/render-protocol#ground-classes) and
[How to choose where ground classes come from](/how-to/choose-ground-class-source). The surface kinds and their ids are
`asphalt → 3`, `sidewalk → 4`, `busred → 10`, `gutter → 11`, `brick`/`plaza → 13`, `path`/`gravel → 14`,
`grass`/`grassU → 16`, measured terrain → 15.

## Notes on the table

- Colours for the Cityscapes-canonical entries (sky, building, road, sidewalk, terrain, vegetation, car, bus, truck,
  bicycle, pedestrian, traffic light, traffic sign) are the published ones; the other colours were chosen to keep
  the minimum L1 distance between palette entries at 80 or more, except the two canonical pairs (unlabeled/truck 70,
  car/truck 72).
- `roof_structure` is still a table class even when a renderer cannot draw its label: the Omniverse stage exceeds the
  semantic-instance uid budget and releases that class at load, so its pixels arrive as class 0; they are not ground,
  so the core's fill leaves them unlabelled. See [Measurements](/reference/measurements#semantic-instance-budget).
- The table an API client receives from `map.get_semantic_classes` has `{id, name, rgb}` per row; `render.hello` and
  the labels' `classes` array add `isthing`.

## Sources

| File | Role |
|---|---|
| `client/src/perception/segRender.js` | `CLASS_ROWS`, `CLASSES`, `CLASS_BY_ID`, `encodeId`/`decodeCode`; the perception pass's material and pool mapping |
| `core/api/session.mjs` | parses `CLASS_ROWS` for the headless core without importing a renderer module |
| `tools/usd/omniverse/semantic_classes.json` | the exported table the Omniverse client and checks read |
| `tools/usd/label_semantics.py` | exports the table and writes the class labels onto the USD layers; mapping per prim below |

The USD label mapping (`label_semantics.py`): buildings, store bands and roofs → `building`; `Roads/R*` and
`Ground/Asphalt` → `road`; `Ground/Sidewalk` → `sidewalk`; `Ground/Curb` → `curb`; `PaintWhite` → `road_marking`;
`PaintYellow` → `lane_marking_yellow`; `Grass` → `grass`; `Terrain` → `terrain`; roof clutter → `roof_structure`; trees →
`vegetation`; furniture by kind (`SignalMast` → `traffic_signal`, `SignalPed` → `pedestrian_signal`, `LampCobra` →
`street_light`, `Hydrant` → `hydrant`, `Scaffold`/`ViaductPier` → `scaffold`, and so on); far walls and roofs →
`building`, far terrain → `terrain`, far water → `water`.

## Related

- [Instance codes](/reference/instance-codes) — ids on the instance plane.
- [Render protocol](/reference/render-protocol) — the `class_u8` plane and the fill.
- [Explanation: ground truth](/explanation/ground-truth) — why the table is the contract.
