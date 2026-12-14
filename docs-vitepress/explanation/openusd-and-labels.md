---
title: OpenUSD scene, primitives and labels
kind: explanation
---

# OpenUSD scene, primitives and labels

The Omniverse renderer opens one OpenUSD stage, `out/usd/scene.usda`: a 24-tile block of upper Manhattan with 99,008
prims, 20,875 meshes and 16.5 million triangles. Most prims carry a class name (`SemanticsAPI`) that Replicator turns
into a class per pixel. Tables are in [Semantic classes](/reference/semantic-classes) and
[USD scene layout](/reference/usd-scene-layout).

## Layers

```mermaid
flowchart TD
  S["scene.usda<br/>18 KB root layer<br/>/Cam /Sun /Sky, time 0 to 1199 at 20 fps"]
  S -- "reference on /World" --> CM["city/city.usda<br/>13.7 KB tile master"]
  CM -- "24 payloads" --> T["city/‹tx›_‹tz›.usda<br/>one tile each, 3.9 to 17.1 MB"]
  T -- "texture inputs" --> TX["textures/"]
  S -- "references on /World/Tiles/T*/Trees and /Furniture" --> TF["trees/‹tile›.usda<br/>furn/‹tile›.usda"]
  S -- "44 references" --> F["far/‹key›.usda<br/>2,048 m shells, 180.7 MB"]
  S -- "reference on /Sim" --> R["sim/sim.usda<br/>recorded take"]
  R -- "references" --> M["models/<br/>vehicle and walker prototypes"]
  P["live pools in kit_host.py"] -. "open at run time" .-> VW["vehicles/ · walkers/"]
```

| Layer group | Count | Size | Mechanism |
|---|---:|---:|---|
| `scene.usda` | 1 | 18.0 KB | root; defines `/Cam`, `/Sun`, `/Sky` |
| `city/city.usda` | 1 | 13.7 KB | tile master: one `/World/Tiles/T<tx>_n<tz>` prim per tile with the tile origin as its only transform |
| `city/<tx>_<tz>.usda` | 24 | 258.4 MB | payload of the tile prim; default prim `/Tile` is identity |
| `trees/`, `furn/` | 24 each | 1.3 MB and 1.8 MB (+35.2 MB and 2.6 MB of models) | references on the `Trees` and `Furniture` children of each tile prim (`/World/Tiles/T*/Trees`, `/Furniture`); they inherit the tile origin |
| `far/` | 45 | 180.7 MB | 44 referenced (`far/0_-2` lies inside the near block); skyline shells, walls, roofs, terrain and water behind the block |
| `sim/sim.usda` | 1 | 18.4 MB | reference on `/Sim`; the recorded take ([Actors](/explanation/conversion/actors)) |
| `models/`, `vehicles/`, `walkers/`, `textures/` | | 385.4 MB, 226.3 MB, 289.2 MB, 77.4 MB | `sim.usda` references `models/` (`models/peds` for walkers), tile layers bind `textures/` in material inputs, the live pools open `vehicles/` and `walkers/` at run time; no layer references those two |

The 24 tiles are a radius-2 block around tile `2_-6` (a 5 × 5 ring without the corner `0_-8`, which is not in the
compiled city). The tile layers are payloads so a tile can be unloaded and its prim, with the origin, stays; the tree
and furniture layers are references on the `Trees` and `Furniture` children of that prim. No layer authors a variant
set, and no prim is `instanceable`: the repeating geometry is `PointInstancer` prototypes. Counting every image under
`out/usd`, there are 1,400 files and 445.9 MB.

The renderer opens the stage once and afterwards edits only the session layer: the exported layers never change. At
start it writes an empty `references` list on `/Sim` so the recorded take does not draw under the live actors, and it
releases labels (below).

## Contents of the stage

Units are metres, y up, x east, z south (`metersPerUnit = 1`, `upAxis = "Y"`). Near tiles are 512 m, far tiles 2,048 m.

![The layer graph measured by usd_census.py](/diagrams/usd-stage-layers.svg)

*Sizes in bytes on disk, from `tools/usd/omniverse/usd_census.py`.*

| Prim group | Prims | What is in it |
|---|---:|---|
| `Buildings` (all tiles) | 7,408 | wall meshes `B####`, storefront bands `B####_Store`, roof membranes `Roof_*` |
| `Roads` | 1,428 | road ribbons `R####` |
| `Ground` | 165 | terrain, asphalt, sidewalk, curb, two paint meshes, grass |
| `RoofClutter` | 157 | labelled `PointInstancer`s; prototypes under `_Prototypes` (406 prims) |
| `Trees` | 6,004 | point instancers, prototype Xforms, looks |
| `Furniture` | 10,347 | per-kind instancers, prototypes, looks |
| far ring | 37,034 | 7,277 wall, 43 roof, 44 terrain and 33 water prims, 29,372 look prims |
| recorded take | 7,158 | 3,461 vehicle, 2,771 pedestrian, 763 prototype, 45 signal, 117 material prims |

![The prim hierarchy with descendant counts](/diagrams/usd-prim-tree.svg)

By type: 20,875 `Mesh`, 17,124 `Material`, 55,601 `Shader`, 1,006 `PointInstancer` holding 118,978 instances, one
`Camera`, one `DistantLight`, one `DomeLight`. Materials and shaders outnumber meshes more than three to one. Every
material is a `UsdPreviewSurface` network with `UsdUVTexture` readers (`tools/usd/usd_tex.py`); no layer authors MDL.
The full type table is in [USD scene layout](/reference/usd-scene-layout#prim-types).

![Prim type distribution, log scale](/diagrams/usd-prim-types.svg)

Prims made after the stage opens are not in this census: a live vehicle is an Xform that references a vehicle prototype
and has `Body`, `BodyDetail`, `Glass`, `Lamps` and `Wheels` children, and a live walker is a `SkelRoot` with `Skeleton`,
`Anim`, `Body` and `Hair`. Their layout is in [USD scene layout](/reference/usd-scene-layout#live-vehicle-prims).

## Where each of the 37 classes comes from

`tools/usd/omniverse/semantic_classes.json` defines 37 rows `[id, name, rgb, isthing]`; 18 are things. The id and name
are what the API returns; the colour is presentation. Each row has one of four sources:

| Source | Classes | How |
|---|---|---|
| the exported USD | 21: `building`, `vegetation`, `roof_structure`, `building_appurtenance`, `traffic_signal`, `street_light`, `street_furniture`, `street_sign`, `hydrant`, `road`, `terrain`, `water`, `scaffold`, `bus_shelter`, `pedestrian_signal`, `subway_entrance`, `curb`, `grass`, `sidewalk`, `road_marking`, `lane_marking_yellow` | `label_semantics.py` ([mapping rules](/explanation/conversion/environment-and-labels)) |
| the core's ground fill | `bus_lane`, `gutter`, `plaza`, `footpath` (and `road`, `sidewalk`, `grass`, `terrain` once the renderer releases them) | surface query on pixels still at class 0 |
| the actor pools | `car`, `bus`, `truck`, `pedestrian` | one `SemanticsAPI` per live actor root |
| the capture code | `unlabeled` (0), `sky` (1) | class 0 where depth is at least 0.999 × 1,000 m becomes `sky` |
| none in this block | `crosswalk`, `bike_lane`, `detectable_warning`, `bicycle`, `bridge`, `rail_track` | the exporter does not split crosswalks from `road_marking`; the tile exporter skips the `gutter`, `path`, `brick`, `busred` and `warn` meshes (`skippedSections`); the others have no geometry in this block |

A vehicle is `bus` only for the kinds named `bus` and `minibus`, `truck` for kinds whose name contains `van`, `truck`,
`sprinter`, `ambulance`, `firetruck`, `carlacola` or `cybertruck`, and `car` otherwise.

![Semantic frame 25 m above the W 120th St and Amsterdam intersection](/img/usd/sem_3.png)

*`out/showcase/sem_3.png`, showcase run of 2026-12-05, view 3, 1280 × 720. The blue-violet `gutter` and pale `footpath`
bands have no USD prim; they come from the core's fill. `roof_structure` is released, so roof clutter shows as class 0.*

![The same view with the class colours blended over RGB](/img/usd/overlay_3.jpg)

*Same run, `out/showcase/overlay_3.png`.*

## From prim to pixel

```mermaid
sequenceDiagram
  participant P as USD prim
  participant R as Replicator (one render product)
  participant C as capture.py / labels.py
  participant K as core
  P->>R: SemanticsAPI:Semantics, semanticType "class", semanticData "building"
  R->>C: semantic_segmentation (class ids + id→label map)
  R->>C: instance_id_segmentation_fast (instance uids + uid→prim path)
  C->>C: class name → 0..36 via semantic_classes.json, class_u8 (1 byte per pixel)
  C->>C: instance uid → actor root → code = id × 3635641 mod 2^24
  C->>K: render.result: class_u8, instance_rgba8, labels block
  K->>K: fill pixels still at class 0 from the ground surface
```

A labelled prim carries one or two `SemanticsAPI` instances. `Semantics` has `semanticType = "class"` and
`semanticData` = the class name. Roof prims also carry `Roof` (`semanticType = "roof"`). The `semantic_segmentation`
annotator is asked for `semanticTypes: ["class"]` only; without the filter the `Roof` instance would be returned too.
The renderer maps the returned class name to its id through `semantic_classes.json`. The class plane is `class_u8`,
921,600 bytes at 1280 × 720.

The instance plane has `code = r + g × 256 + b × 65536` per pixel and `id = code × 5,029,001 mod 2^24`. Only actor roots
get a non-zero code; the labels block has one row per visible actor (`id`, `code`, `class_id`, `class`, `key`, visible
box, area, truncation). The row keys are `veh:<kind>:api<id>` or `ped:api<id>` for API actors, and `bridge.js`
`labelActor()` parses the `api<id>` suffix back into `ObjectLabel.actor_id`. See [Instance codes](/reference/instance-codes).

All five outputs (RGB, depth, semantic, instance, labels) read one cached render product and one `step()`, so a capture's
planes are from the same frame. A second full-rate render product cost +396 to +522 ms over one product in spike S1
(`tools/usd/omniverse/spikes/s1_report.md`), so the renderer serves one sensor group per capture.

S1 did not run with the renderer's current default, FXAA (`--aa fxaa`). Class noise at a fixed pose, from S1:

| Comparison | Semantic pixels that differ |
|---|---:|
| AA on against AA off | 0.38 % |
| two renders in a row, TAA | 0.22 % |
| two renders in a row, AA off | 0.55 % |

Compare labels with a silhouette tolerance and never compare depth bitwise.

## The uid budget

Kit's `SdStageSemanticInstanceMapping` numbers every semantic instance on the stage with a `uint16` uid and stops at
`0xFFFD` = 65,533. A labelled `PointInstancer` is charged one uid per `protoIndices` element although its label is
authored once; an unlabelled instancer under a labelled ancestor is charged the same way. The exported block needs
137,774 uids, 72,241 over the limit. When the table overflows, Kit produces no label map and the annotators write
nothing.

```mermaid
flowchart LR
  A["as exported<br/>137,774 uids"] -- "release roof_structure" --> B["47,368"]
  B -- "release ground labels" --> C["45,845"]
  C -- "add actor pool roots" --> D["46,845<br/>18,688 under the cap"]
```

`scene.fit_semantic_budget()` releases labels in the session layer, and `release_ground_labels()` releases the ground.
The host also keeps 4,096 uids in reserve (`SEMANTIC_UID_RESERVE`).

| State | What changes | Uids | Under the 65,533 cap |
|---|---|---:|---:|
| as exported | nothing released | 137,774 | −72,241 |
| roof released | `roof_structure`, the largest class (314 carriers, 90,406 uids); the geometry stays, the roof clutter renders as class 0 | 47,368 | 18,165 |
| ground released | labels of `Ground/{Asphalt,Sidewalk,Grass,Terrain}` and `Roads/R*` (1,523 prims: road 1,452, terrain 24, grass 24, sidewalk 23); the core fills those pixels instead. `Curb`, `PaintWhite` and `PaintYellow` keep their labels | 45,845 | 19,688 |
| actor pools added | one labelled root per live actor, budgeted at 800 vehicles and 200 walkers | 46,845 | 18,688 |

The block fits; the whole city does not. At 37 resident tiles the same arithmetic gives 62,622 uids at the mean and
96,316 at the 95th percentile (`uid_census.md`). The whole-city export therefore writes class-only labels, one carrier per
class per tile (`city_full_to_usd.py --label-policy class`), and the renderer recreates its render product at 44,000
table entries ([How the whole city loads in Omniverse](/explanation/omniverse-streaming)).

The consequence is that static scenery has a class and no per-object id. Per-instance labels for trees would not give
per-tree ids in any case: spike S2 measured that the tree group's instance ids name the prototype mesh part, not the
tree (90 ids over 24 distinct prototype parts, all 77 `Q_m` trees on one id). Actor ids are unaffected because each
pool root keeps its own `SemanticsAPI`.

| What this page states | Source |
|---|---|
| uid counts, the layer graph | usd-core measurements of the exported stage (`usd_census.py`), not Kit |
| the `uint16` limit, the per-instance charge | M0 work on `omni.syntheticdata` 0.6.10 (Kit 106.5) |
| a labelled parent labels its unlabelled descendants | untested; the export labels both instancers and prototypes instead of relying on it |
| per-tile means for the other 3,532 tiles | not guaranteed: the 24-tile block is a sample |

## Related

- [Semantic classes](/reference/semantic-classes): the 37 rows, colours, `isthing` flags and the USD label mapping.
- [USD scene layout](/reference/usd-scene-layout): layer table, prim paths, stage frame, live-pool authoring.
- [Instance codes](/reference/instance-codes): how the instance plane encodes an actor id.
- [Render protocol](/reference/render-protocol): the `class_u8` plane, the fill and the labels block.
- [Ground truth](/explanation/ground-truth): where labels, depth and boxes come from.
- [Why the Omniverse backend is built this way](/explanation/omniverse-design): the renderer, transport and pool design.
