---
title: OpenUSD scene, primitives and labels
kind: explanation
---

# OpenUSD scene, primitives and labels

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

The Omniverse client does not build a city. It opens one. The scene is an OpenUSD stage at `out/usd/scene.usda`: a
composed 24-tile sample of upper Manhattan, 99,008 prims, 20,875 meshes and 16.5 million triangles, plus the semantic
labels that let a camera return a class per pixel. That stage is the meeting point of three separate designs — the
compiler that turns public records into tiles, the 37-class perception table, and Kit's semantic-instance table — and
most of the surprising behaviour of the Omniverse backend comes from their disagreement.

This page explains what the stage is made of, how a label travels from a prim to a pixel, and why the stage cannot
carry all 37 classes and an id for every object at the same time. The tables live in
[Semantic classes](/reference/semantic-classes) and [USD scene layout](/reference/usd-scene-layout); this is the
argument behind them.

## A stage is a composition, not a file

An OpenUSD stage is not a scene file that contains everything. It is a composition of layers, each contributing
opinions at prim paths, and the composed result is what a renderer sees. `scene.usda` is the root layer: 18 KB that
declares `/World`, `/Cam`, `/Sun` and `/Sky`, then references the city master, the tree and furniture overlays, the far
ring and the recorded take. The city master `city/city.usda` is 13.7 KB and payloads one 3.9–17.1 MB layer per tile. The
24 tile payloads total 258.4 MB; they are a radius-2 block around the centre tile `2_-6`, with `0_-8` the one position
that is not in the compiled city. The far ring is 44 references totalling 180.7 MB. The tree and furniture layers are
small themselves (1.3 MB and 1.8 MB) but bring 35.2 MB and 2.6 MB of prototype models.

![The layer graph: root stage, 24 tile payloads, overlays, far ring, recorded take and shared asset libraries](/diagrams/usd-stage-layers.svg)

*The layer graph measured by `tools/usd/omniverse/usd_census.py` on 2026-12-06. Sizes are bytes on disk. Notice the
difference between a payload and a reference: the tile payloads can be unloaded without removing the
`/World/Tiles/T*` prim that gives them their world position, while the tree and furniture layers are references that
overlay that same prim.*

The payload/reference split is the load-bearing decision. Each `/World/Tiles/T<tx>_n<tz>` prim carries exactly one
transform — the tile origin — and payloads `./<key>.usda` by relative path. The tile layer's default prim `/Tile` is
identity, so the origin composes once. A tile can therefore leave the composition without leaving a hole in the tile
index. The `Trees` and `Furniture` groups are the opposite: they are references on an existing tile prim, inheriting
its origin, so a tree layer never needs to know where its tile sits.

The far ring uses references rather than payloads: 44 layers of 2,048 m shells, walls, roofs, far terrain and water.
They are not streamed; they are the skyline behind the block. `/Sim` references the recorded take — 100 vehicles, 60
pedestrians and 44 signals with 1,200 frames of time samples — and the live host removes that reference with an
explicit empty `references` list in the session layer before the pools create their own actors. The exported files
never change; every release in this design is a session-layer opinion.

The shared libraries are the last group. `models/` holds 385.4 MB of converted glTF and USD layers; `vehicles/` holds
33 live vehicle prototypes (226.3 MB); `walkers/` holds 49 Rocketbox UsdSkel layers and their clips (289.2 MB); and
`textures/` holds 477 shared tile images (77.4 MB). Counting every image under `out/usd` — including model textures —
gives 1,400 files and 445.9 MB. These libraries are not composed by the root stage. They become reachable when a
prototype or a live pool references them.

On this host, usd-core opens and composes the whole stage in about 3 seconds. That is fast enough to make the stage a
build artefact rather than an interactive document: the client opens it once, then edits only the session layer.

## The shape of the stage

The composed stage has four levels that explain almost all of it: `/World`, the 24 tile nodes, one group node per
content kind inside a tile, and the prims under those groups. Everything is in metres, Y up, x east and z south; near
tiles are 512 m, far tiles are 2,048 m. The stage metadata is `metersPerUnit = 1`, `upAxis = "Y"` and
`timeCodesPerSecond = 20` with `scene.usda` spanning 0–1199; no layer authors a variant set, so composition is
references and payloads only. The census counts descendants, not just direct children, which is why `/World` reads
91,847 prims while `/World/Tiles` reads 54,812.

![The prim hierarchy with descendant counts and prim types](/diagrams/usd-prim-tree.svg)

*Census of `out/usd/scene.usda`, 2026-12-06. Counts are descendant prims; the group cards are summed over all 24
tiles. Notice that `Looks` is larger than `Buildings` and `Furniture` combined: the export's material graph, not its
geometry, is the bulk of the prim count.*

A tile is mostly ordinary prims. `Buildings` holds 7,408 prims across the block: per-building wall meshes (`B####`),
storefront-band meshes where the record has one, and roof-membrane meshes (`Roof_*`). `Roads` holds 1,428 road ribbons;
`Ground` holds 165 meshes (terrain, asphalt, sidewalk, curb, two paint soups and grass); `RoofClutter` holds 157
labelled PointInstancers, whose prototypes sit under `_Prototypes` (406 prims: Cube, Cylinder, Cone and their Xform/Geo
children). `Trees` is 6,004 prims — the point instancers, their prototype Xforms and looks — and `Furniture` is 10,347
prims of per-kind instancers, prototypes and looks.

The far ring adds 37,034 prims: 7,277 wall prims, 43 roof prims, 44 terrain meshes, 33 water meshes and 29,372 look
prims. The recorded take adds 7,158: 3,461 vehicle prims, 2,771 pedestrian prims (including 60 SkelRoots, 60
Skeletons and 60 SkelAnimations), 763 prototype prims, 45 signal spheres and 117 material prims. At the top level,
`/Cam` is one Camera, `/Sun` one DistantLight and `/Sky` one DomeLight.

The static census also excludes the live pools. A live vehicle is an `Xform` root that references a vehicle prototype and
carries `Body`, `BodyDetail`, `Glass`, `Lamps` and `Wheels` children; a live walker is a `SkelRoot` with `Skeleton`,
`Anim`, `Body` and `Hair`. Those prims are created after the stage opens, so their labelled roots count in the semantic
uid budget and none of them appears in the 99,008-prim census; their authoring is in
[USD scene layout](/reference/usd-scene-layout#live-vehicle-prims).

The prim types follow from that division: 20,875 Mesh prims against 17,124 Materials and 55,601 Shaders, 1,006
PointInstancers holding 118,978 instances, and exactly one Camera and one DomeLight beside one DistantLight. No prim is
authored `instanceable`: the stage uses PointInstancer rather than USD native instancing, so the repeating trees and
furniture are instances of prototypes, not native instances of prims. The full type table is in
[USD scene layout](/reference/usd-scene-layout#prim-types).

![Prim type distribution on a log scale](/diagrams/usd-prim-types.svg)

*The same census. A log axis is necessary: five prim types account for 97,009 of the 99,008 prims, while the camera
and both lights occur once. Notice that Materials and Shaders outnumber Meshes by more than three to one.*

That ratio is the first cost of the export, and it is not a labelling cost. The export carries a `Looks` scope
and a material graph beside the prototypes and far shells. The stage is a material graph with geometry attached. It
loads slowly enough that the client opens it once, and it is why the census reports 55,601 Shader prims for 20,875
meshes. Every material in that graph is a `UsdPreviewSurface` network: a `UsdShade.Material` binding a
`UsdPreviewSurface` shader, with `UsdUVTexture` albedo, normal and roughness readers where the source has textures
(`tools/usd/usd_tex.py`, `tile_to_usd.py`, `vehicles_to_usd.py`, `walkers_to_usd.py`). No layer authors MDL and no `.mdl`
file is exported: `usd_tex.py` stays inside the node set Kit 106.5 reads (`UsdPreviewSurface`, `UsdUVTexture`,
`UsdPrimvarReader_float2`, `UsdTransform2d`), so Kit renders the UsdShade graph as authored.

The semantic table is a much smaller structure on top of it: 18,796 prims carry a class label.

## The 37 classes, and which of them this stage can draw

The class table is the contract. It is defined once in `sim/perception/segRender.js` as 37 rows of
`[id, name, r, g, b, isthing]`, exported to `semantic_classes.json`, and read by the core, the three.js client, the
Unreal plugin and the Omniverse client. Eighteen rows are things. The colour is presentation; the id and the name are
the contract. The full table is in [Semantic classes](/reference/semantic-classes), so this page only asks where each
row comes from in the Omniverse scene.

![The 37 classes grouped by label source, with the table's own colours and measured uid counts](/diagrams/usd-class-swatches.svg)

*The table's 37 rows, grouped by who writes the label in this pipeline. Counts are semantic uids in the composed stage:
labelled prims plus PointInstancer instances. Notice that 21 rows are carried by USD, four only by the core's ground
fill, four only by the actor pools, and eight carry no USD label (two of them are written by the conversion).*

Twenty-one rows are labelled by USD geometry. `building` (14,728 uids) covers near and far walls and roofs;
`vegetation` (11,296) is the tree instancers; `roof_structure` (90,406) is the rooftop clutter; `building_appurtenance`
(8,166), `traffic_signal` (3,056), `street_light` (2,774), `street_furniture` (1,852), `street_sign` (1,769) and
`hydrant` (1,475) are the furniture kinds; `road` (1,452) is road ribbons and asphalt; `terrain` (68) is measured tile
and far terrain; `water` (33) is the far ring; `scaffold`, `bus_shelter`, `pedestrian_signal`, `subway_entrance`,
`curb`, `grass`, `sidewalk`, `road_marking` and `lane_marking_yellow` fill out the list. These are the classes the USD
export labels; the live host later releases `roof_structure` and the ground labels (asphalt, sidewalk, grass, terrain
and the road ribbons), as the budget below explains.

Four rows are not in the USD labels at all: `gutter`, `bus_lane`, `plaza` and `footpath`. The tile exporter lists the
`gutter`, `path`, `brick`, `busred` and `warn` soups in `skippedSections`; `brick` and `busred` have geometry in 4 and
5 of the 24 tiles, so they are skipped by the export rather than absent from the data. They appear only when the core
fills class-0 pixels from the simulation's surface: `asphalt → 3`, `busred → 10`, `gutter → 11`, `brick/plaza → 13`,
`path/gravel → 14`, `grass → 16`, measured terrain `→ 15`. This is why the semantic frames show blue-violet gutters and
pale footpaths that no USD prim carries.

Four rows belong to the actor pools, not the static stage: `car`, `bus`, `truck` and `pedestrian`. `VehiclePool`
classifies a fleet kind with the same rule as `segRender.js`: literal `bus` and `minibus` are `bus`; names containing
`van`, `truck`, `sprinter`, `ambulance`, `firetruck` and similar are `truck`; everything else is `car`. Each live actor
root gets one `SemanticsAPI`, and the walkers all get `pedestrian`. The census budgets 800 vehicle and 200 walker slots,
so the pools' own budget is 1,000 uids, not a per-frame count; the host's stage-wide budget pass reserves a separate
4,096 uids (`SEMANTIC_UID_RESERVE`, `scene.py:190`).

Eight rows carry no USD label. Two of them occur anyway, written by the conversion rather than by a prim: `unlabeled`
(id 0, background over geometry) and `sky` (id 1, background with no geometry behind it). The other six never occur in
this block: `crosswalk` is not split from `road_marking` by the exporter; `bike_lane` is a three.js paint material with
no USD equivalent here; `detectable_warning` is a dome-plate material that the export skips; `bicycle`, `bridge` and
`rail_track` have no geometry in this block. The table still defines them, and other renderers or other blocks can use
them.

This places the Omniverse client between the other two renderers. The browser client's material-override pass gives
every `isthing` class an instance code, including static buildings, trees and street furniture; that is what supports
the Python API's per-instance rows for static scenery. The Unreal client labels road users per actor, classes the city
content per mesh or package, and leaves the ground to the core fill; it has no curb or marking class. Omniverse keeps
more static class detail than Unreal — curb, white paint and yellow paint survive — but, by the uid budget below, it
gives static scenery a class and no per-object id, like Unreal and unlike three.js.

### The palette on a real frame

The showcase run of 2026-12-05 is the Omniverse client serving the Python API through Kit 106.5 on one RTX 3090, at
1280×720, with the core fill on. These are the client's own `sem_*` and `overlay_*` captures, not a recolouring.

![Semantic frame at 25 m oblique: the class palette on the W 120th St and Amsterdam intersection](/img/usd/sem_3.png)

*Showcase run 2026-12-05, view 3 ("25 m oblique"), from `out/showcase/sem_3.png`; the camera is 25 m above the avenue
looking down the intersection. Notice the purple road, magenta sidewalk, grey building, olive vegetation, white
markings and yellow lane lines — and the blue-violet `gutter` and pale `footpath` bands that no USD prim carries, so
they can only have come from the core fill. `roof_structure` is not in this frame's palette: the host releases it at
load, so roof clutter renders as class 0.*

![The same view with a translucent semantic overlay](/img/usd/overlay_3.jpg)

*Same run and view, `out/showcase/overlay_3.png`. The semantic colours are blended over RGB rather than replacing it.
Notice that the queued cars stay dark navy (`car`, 0,0,142), the box truck reads darker (`truck`, 0,0,70), and the
class boundaries follow object silhouettes even where the paint is textured.*

![Semantic frame at pedestrian height on the west sidewalk](/img/usd/sem_2.png)

*Showcase run 2026-12-05, view 2 ("Sidewalk, pedestrian height"), from `out/showcase/sem_2.png`; 1.65 m on the west
sidewalk, looking toward the junction. Notice the crimson pedestrians (four API walkers plus the ambient crowd), the
navy cars and dark truck, the olive tree canopy, the steel-blue sky gap, and the thin lavender `street_furniture` and
salmon `hydrant` blobs. Curb and paint stay labelled because they are not in the core's surface query.*

![The sidewalk view with the semantic overlay](/img/usd/overlay_2.jpg)

*Same run and view, `out/showcase/overlay_2.png`. The overlay makes the class assignment legible against the
photoreal facade: sidewalk magenta, pedestrian crimson, vegetation olive, car navy. Notice that building pixels stay
close to their natural grey because the `building` colour (70,70,70) is itself a dark grey.*

## How a pixel gets its class

The label is authored as an attribute, not as a material colour. A labelled prim carries one or two Omniverse
`SemanticsAPI` instances. The first is always named `Semantics` and has `semanticType = "class"` and `semanticData` =
the table name. Roof prims carry a second instance named `Roof` with `semanticType = "roof"` and `semanticData` =
`rooftop` or `rooftop_equipment`. The instance name is part of the attribute namespace, so a prim can describe more
than one semantic axis without the class label being overwritten.

![The label path from a USD prim through the annotators to the API](/diagrams/usd-pixel-path.svg)

*The label path in the Omniverse client. Notice that the class is a name-to-id lookup performed after the renderer
returns a semantic id, and that the instance plane is a second annotator over the same render product, not a second
render.*

Replicator's `semantic_segmentation` annotator is asked for `semanticTypes: ["class"]`. That filter matters: without it,
the second `Roof` instance would also be returned and the class label would be ambiguous. The annotator returns a
per-pixel semantic id and an `idToLabels` map from id to a label record. For this annotator that record is a dict whose
`class` key names the label, and the client maps that name through `semantic_classes.json` to the 0–36 class id; only
the instance annotator's map goes from uid to a prim path. `BACKGROUND` becomes sky (1), `BACKGROUND` over geometry
becomes 0, and an unknown label becomes 0. The result is `class_u8`, one byte per pixel, 921,600 bytes at 1280×720.

The instance path is separate. `instance_id_segmentation_fast` returns a per-pixel SyntheticData instance uid and an
`idToLabels` map from uid to prim path. The client keeps only uids present in the frame, resolves each path to the
nearest ancestor that is an actor root, and uses that root's `valdrada:key` and class. The protocol's instance plane is
`instance_rgba8`: `code = r + g·256 + b·65536`, `id = code·5,029,001 mod 2²⁴`, and 0 for everything that is not an
actor root. The labels block then carries one row per visible actor, with `id`, `code`, `class_id`, `class`, `key`,
visible box, area and truncation. Static scenery is not a row; its pixels are class-only. The row keys are
`veh:<kind>:api<id>` or `ped:api<id>` for API actors, and `bridge.js`'s `labelActor()` parses the `api<id>` suffix back
into `ObjectLabel.actor_id`.

The core's ground fill runs after the renderer and only on pixels still at class 0. It never overwrites a non-zero
class, which is why curb, white paint and yellow paint can keep their own labels while asphalt, sidewalk, grass and
tile terrain are released first. The surface query is the same one the simulation uses; the fill is not a second
renderer.

Two measured facts constrain this path. All five outputs — RGB, depth, semantic, instance and the labels block — read
one cached render product and one `step()`, so a capture's planes agree on the frame. A second full-rate render
product costs +396 to +522 ms over the single product, which is why the client serves one sensor group per capture
rather than several. These measurements are from M0 to M2, before FXAA became the renderer's default (`--aa fxaa`; see
[Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer)): AA-on versus AA-off changed 0.38 % of pixels' class in a fixed-pose test,
and two consecutive fixed-pose renders differ on 0.22 % of semantic pixels with TAA and 0.55 % with AA off. Labels are
therefore compared with a silhouette tolerance; depth is never compared bitwise.

## The budget that shapes the design

The semantic table is not free. `omni.syntheticdata`'s `SdStageSemanticInstanceMapping` numbers every semantic instance
on the stage with a uint16 uid and stops at `0xfffd` = 65,533. The exported block needs 137,774: 18,796 labelled prims
plus 118,978 PointInstancer instances. A labelled PointInstancer is charged once per `protoIndices` element even
though the label is authored once, and an unlabelled PointInstancer under a labelled ancestor inherits the class and
is charged the same way. The stage overflows by 72,241 uids.

![The uid budget: exported, roof released, ground released and actor pools](/diagrams/usd-uid-budget.svg)

*The four states measured by the census. Notice that `roof_structure` alone is 90,406 uids — two-thirds of the exported
total — and that the live host's two releases bring the stage to 45,845, with 18,688 uids of headroom under the cap
after the actor pools.*

The live host's first response is to release the largest class. `fit_semantic_budget()` removes `roof_structure`'s
labels in the session layer: 314 carriers and 90,092 instances, 90,406 uids, taking the stage to 47,368. The geometry
stays; the roof clutter renders as class 0. The second response is `release_ground_labels()`: it removes the labels of
`Ground/{Asphalt,Sidewalk,Grass,Terrain}` and `Roads/R*` so the core can fill those pixels from the simulation's
surface. That is 1,523 labels (road 1,452, terrain 24, grass 24, sidewalk 23) and takes the stage to 45,845. `Curb`,
`PaintWhite` and `PaintYellow` keep their labels because the surface query has no curb or marking class.

The actor pools then add their budgeted 1,000 uids, one labelled root per live vehicle or walker. The resulting stage is
46,845 uids, 18,688 below the hard cap and 13,155 below the 60,000 design target. The stage fits; the *city* does not.
The same arithmetic at 37 resident tiles is 62,622 uids at the mean and 96,316 at p95, so a streaming ring cannot
hold the block's per-instance static labels. The census's strategies are the answer: merge each class's static
instances into one carrier per tile (457 uids for this block), keep per-actor ids for the pools, or replace the
annotator with a class-id texture/AOV. The first is the current recommendation, and the whole-city export took it:
static scenery carries class labels only, one carrier per class per tile. A render-product recycle at 44,000 table
entries handles the entries that tile unloads do not give back
([How the whole city loads in Omniverse](/explanation/omniverse-streaming)). The third is not implemented in this pipeline.

This is an owner decision, not a free win. Class-only static scenery means this pipeline can never serve the Python
API's documented per-instance rows for trees, street furniture and buildings, even though the browser client can and
does. The API's actor ids are unaffected: every pool root keeps its own `SemanticsAPI`, so vehicle and walker ids stay
intact. What the per-instance static labels would buy today is also limited: the S2 spike measured that the tree
group's instance ids identify the prototype mesh part, not the tree — 90 ids over 24 distinct prototype parts, with
all 77 `Q_m` trees sharing one id. Paying 10,376 tree instance uids would not produce 10,376 tree identities.

::: warning What this page could not verify
The uid counts and the composition graph are usd-core measurements of the exported stage, not Kit measurements. The
uint16 limit, the overflow symptom and the per-instance charge are quoted from the M0 work on `omni.syntheticdata`
0.6.10 and Kit 106.5; Kit was not available for this census. The 1,000 actor uids are a code-level budget (one labelled
root per live actor at 800 + 200 slots), not a count of a live stage; the host's budget pass reserves 4,096 uids for
actors and probes (`SEMANTIC_UID_RESERVE`). Semantic inheritance from a labelled parent to
unlabelled descendants is untested; the current export labels both instancers and prototypes rather than relying on
it. Texture sizes are bytes on disk, not GPU-resident memory after Kit's compression. The 24-tile block is a sample:
per-tile means and p95 values are not a guarantee for the other 3,532 tiles.
:::

## What to carry away

The stage is two graphs at once. The first is a composition graph of layers: a small root, a tile master, 24 payloads,
overlays, a far ring and a recorded take, with shared model libraries at the edges. The second is a semantic graph of
instances: 18,796 labelled prims and 118,978 PointInstancer instances, counted by a uint16 table that stops at 65,533.
The first graph is why the stage can be opened and streamed at all; the second is why the live host must release two
classes before it can draw a single labelled frame.

The 37-class table is the stable contract across all of it. The browser client, the Unreal plugin, the core's fill and
the Omniverse client all read the same rows; what differs is which rows each can afford to carry. Omniverse carries 21
of them through USD, four more through the core's surface fill, four through the actor pools, and leaves the remaining
eight without a USD label (two of them written by the conversion). That is the honest description of the semantic
output: a class per pixel, an id for actors, and a deliberate gap where static per-object identity would have cost more
uids than the table can hold.

## Related

- [Semantic classes](/reference/semantic-classes) — the 37 rows, colours, `isthing` flags and the USD label mapping.
- [USD scene layout](/reference/usd-scene-layout) — the layer table, prim paths, stage frame and live-pool authoring.
- [Instance codes](/reference/instance-codes) — how the instance plane encodes an actor id.
- [Render protocol](/reference/render-protocol) — the `class_u8` plane, the fill and the labels block.
- [Ground truth](/explanation/ground-truth) — why labels, depth and boxes come from the simulation state.
- [Rendering clients and the alternatives](/explanation/rendering-clients) — what each client owns and what it must not do.
- [Why the Omniverse backend is built this way](/explanation/omniverse-design) — the renderer, transport and pool design.
