---
title: Asset translation
kind: explanation
---

# Asset translation: vehicles, crowds, trees, furniture and the far city

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

The most persistent misunderstanding about this repository is that the Omniverse content is converted from Unreal. It
is not. Both the UE5 client and the OpenUSD exporters read the **same compiled Valdrada sources**: the tile banks under
`data/tiles/`, the GLB model banks under `data/models/` (`fleet24`, `peds24`, `bxtrees`, `trees25`,
`carla/Static`), the texture banks under `data/textures/`, and the core's actor tracks on `valdrada.render/0`.
The UE5 client turns those bytes into Unreal assets at run time or through its own editor scripts; `tools/usd/*.py`
turns the same bytes into OpenUSD layers under `out/usd/`; the live Omniverse client turns the core's per-tick state into
attribute writes on those layers. No step in the USD path opens a `.uasset`, a cell package or an Unreal scene, and no
step in the Unreal path opens a `.usda`.

That matters for reading this page. When a rule below looks arbitrary — a wheel pivot, a normal-map convention, a
1024 px texture cap — the first question is not "what did Unreal do?" but "what did the shared source contain, and what
does the next consumer require?" The two consumers answer the second question differently, and the differences are
listed honestly per asset class.

![The two consumers of one set of compiled sources: the UE5 import path and the OpenUSD export path](/diagrams/conv-assets-pipeline.svg)

*Notice the shared source column on the left and the two independent right-hand paths. The arrows are reads, not
conversions: no arrow crosses between the Unreal assets and `out/usd`.*

## What is actually shared

| source | form | who reads it |
|---|---|---|
| near tiles | `data/tiles/t_<tx>_<tz>.bin`, 512 m, JSON header plus typed sections (`buildings`, `furn`, `terrain`, `roads`, …) | the browser client, the cell baker behind the UE5 build, and every `tools/usd` tile reader |
| far tiles | `far_<fx>_<fz>.bin`, 2048 m: `pos` Int16 (1/8 m) + `col` Uint8 RGBA triangle soup, `terr` Float32 33×33 | browser far pass, UE5 far chunks, `far_to_usd.py` |
| fleet | `data/models/fleet24/*.glb` — 33 kinds, 159 MB, glTF 2.0 + `EXT_meshopt_compression` + `KHR_texture_basisu` | browser fleet, UE5 fleet import, `vehicles_to_usd.py` |
| pedestrians | `peds24/manifest.json` + 25 CARLA bodies, `peds24/rb27/manifest.json` + 49 Rocketbox bodies, `clips_gen2.bin` | browser crowd, UE5 crowd import, `walkers_to_usd.py` / `peds_to_usd.py` |
| trees | `bxtrees/*.bin` (gzip web packs) and `trees25.bin`; placements are `furn` records in the tiles | browser tree layer, the cell baker, `trees_to_usd.py` |
| street furniture | `furn` records plus procedural geometry in `sim/city/furnitureKit.js` and three CARLA static GLBs | browser furniture layer, the cell baker, `furniture_to_usd.py` |
| pixels | `data/textures/*.jpg` (35 files, 749 MB), `peds24/tex` KTX2 arrays | browser materials, UE5 material scripts, `usd_tex.py` |
| dynamic state | `valdrada.render/0` hello/state, ATRK vehicle, walker, signal and environment blocks | every live renderer |

The compiled city is not a neutral interchange format. It is the browser's own runtime format, chosen for streaming and
for the browser's shaders. Both consumers therefore have to reconstruct meaning the compiler did not have to store:
a GLB does not say which side a wheel is on or which material is glass, the far soup has no building records, and a
tile `furn` record does not say which species a tree is. Each converter re-derives what the source implies, cites the client rule it reproduces, and
records the derivation in a manifest so a later reader can audit it.

## The fleet: one GLB anatomy, two importers

### What the source contains

A fleet GLB is authored **+Y up, +Z forward, +X left**, metres, footprint centre at the origin, wheels on `y = 0`
(`tools/usd/vehicles_to_usd.py:11-20`; the same frame is stated in `out/usd/vehicles/README.md`). Its node tree carries
a `LOD0` and usually a `LOD1` subtree; the root node's `extras` carry `size`, `hubs` (each hub's `p`, radius `r` and
width `w`), axle and turntable data. Geometry is split across material primitives, and two **per-vertex** attributes
carry the semantics that the material names do not:

* `_WHEEL` — an integer per vertex: 0 body, 1 front-left, 2 front-right, 3 rear-left, 4 rear-right, 5–6 a bus's second
  rear axle, up to 8 (`vehicles_to_usd.py:58-61`, the client's `WHEEL_VERT_PARS`).
* `_LAMP` — an integer per vertex: 0 unclassified, 1 head, 2 front-left blinker, 3 front-right blinker, 4 tail,
  5 rear-left blinker, 6 rear-right blinker, 7 reverse, 8 red siren, 9 blue siren (`vehicles_to_usd.py:47-56`).

The fleet's GLBs carry **no wheel or lamp nodes** (the one exception is `nypd`, a Blender build whose node names merely
corroborate the attributes). That is why a USD converter cannot simply import the node hierarchy: the wheel rig has to
be cut out of the vertex stream. The UE5 path reached the same conclusion and does the same cut in `fleet_glb.mjs`.

![One fleet GLB primitive and how its vertex attributes route into the USD prototype tree](/diagrams/conv-assets-glb.svg)

*Notice that the split is per triangle, not per node: a triangle whose three `_WHEEL` values agree belongs to that
wheel, and a triangle that straddles a wheel and the body stays in the body. The same rule is why the layer's part
attribute exists.*

### Reading the GLB, including its compressed containers

`glb_to_usd.read_glb` parses the GLB chunks (`glb_to_usd.py:105-122`). `view_bytes` decodes
`EXT_meshopt_compression` (`:125-156`): attribute buffers go through meshoptimizer's vertex decoder and then, when the
extension names a filter, through `decode_filter_oct`, `decode_filter_quat` or `decode_filter_exp`; index buffers call
the C `meshopt_decodeIndexBuffer` directly, because the Python wrapper's destination type is wrong for 16-bit indices.
`accessor` then handles component types, `byteStride`, `normalized` integers and the cache (`:159-178`).

Images are decoded separately. Fleet images are UASTC KTX2 under `KHR_texture_basisu`, which Kit 106.5 cannot read and
for which no Python decoder is installed, so `decode_ktx2` shells out to `tools/usd/ktx2_to_rgba.mjs` (`:300-312`), a
small Node program that loads three.js's vendored Basis transcoder and transcodes **level 0 of one array layer** to
straight RGBA32 (`ktx2_to_rgba.mjs:64-70`). `load_image` deduplicates by SHA-1 of the source bytes, downscales the long
side to at most 1024 px with Lanczos, and writes an optimised PNG (`glb_to_usd.py:332-364`). That cap is a Kit-era
decision, not a source property of the GLB.

The LOD rule is a node-name rule. `select_lod` finds the topmost nodes whose name carries `LOD0` or `LOD1`
(`:218-230`); `subtree_meshes` collects their mesh nodes. If the LOD0 subtree is at most 150,000 triangles, LOD0 is used;
otherwise LOD1 (`:504-516`). The live converter keeps the LOD0 lamp shells when LOD1 has fewer than half their triangles
or has lost roles, provided the lamp shell still fits the budget (`vehicles_to_usd.py:290-321`). The result is recorded
per kind as `lod`, `lampSource`, `lod0Triangles`, `lod1Triangles` in `vehicles.json`.

### Classifying materials by name

glTF has no "paint", "glass" or "lamp" class. The client's shaders infer it from material names, and the converter
repeats the same regular expressions: paint, glass, lamp/lens/siren, otherwise detail (`glb_to_usd.py:89-92,388-395`).
This is a heuristic and is documented as one. Its consequences are visible: a body material named `interior` is detail,
a lens named `lampInner` is a lamp, and a glass material that does not contain "glass" would be treated as opaque detail.

### Routing triangles to parts

`vehicles_to_usd.route` reads one primitive, transforms positions and normals to model space, and splits its triangles
(`vehicles_to_usd.py:197-230`). A triangle is a wheel triangle only when all three `_WHEEL` values are equal and
non-zero; the wheel id is that value. Every other triangle is routed by material class: lamp-class triangles are split
again by `_LAMP`, with a mixed triangle falling into role 0 (`Other`); glass triangles are grouped per material; paint
triangles form the single Body bucket; everything else is detail. Triangles that mix a wheel vertex and a body vertex
stay in the body (`out/usd/vehicles/README.md`, "the 44 in the box truck's LOD1"). The UE5 importer makes the same cut
at the triangle level (`fleet_glb.mjs:84-95`) and then repeatedly measures each wheel's mesh against its hub, failing the
run when a wheel is not centred (`make_fleet.py:98-113`).

Positions and normals are transformed by the node's world matrix; normals by the inverse transpose and renormalised
(`glb_to_usd.py:278-297`). UVs are flipped in V (`v → 1 − v`) exactly once, when the mesh is written, because glTF's
origin is top-left and USD's `st` origin is bottom-left (`:657-660`). Wheel geometry is additionally shifted by its own
pivot so the Xform origin is the axle centre (`vehicles_to_usd.py:591-597`).

### The prototype layout

Every kind becomes one layer with `/Vehicle` as the default prim (`vehicles_to_usd.py:427-433`):

```
/Vehicle                         Xform (defaultPrim)
  /Vehicle/Body                  Mesh, paint (displayColor-driven)
  /Vehicle/BodyDetail/<Mat>      Mesh, opaque detail incl. interior, trim, plates
  /Vehicle/Glass/<Mat>           Mesh, glass
  /Vehicle/Lamps/<Role>          Mesh, emissive lens per lamp role
  /Vehicle/Wheels/W_FL|W_FR|W_RL|W_RR|W_RL2|W_RR2
      Xform: translate = axle centre, rotateY (steer), rotateX (spin)
      /Mesh[_<Mat>]              wheel geometry, pivoted at the Xform origin
  /Vehicle/Materials/*
```

Each geometry prim carries `valdrada:part = body|glass|lamp|wheel` (`:394-402`), `doubleSided` when the source material
was double-sided, and `primvars:st` when any primitive had UVs. Meshes are indexed triangles, `subdivisionScheme =
none`, vertex-interpolated normals and UVs, with an authored `extent` (`:377-403`). The stage is metres per unit and
Y-up (`:429-430`); unlike `glb_to_usd.py`, the body is **not** re-oriented, because an ATRK vehicle record already faces
`+Z` with its left at `+X` (`vehicles_to_usd.py:11-15`). `glb_to_usd.py`, the recording exporter, does rotate the model so
its length lies along `+X`, because the recorded scene needs that convention (`glb_to_usd.py:568-591`). This is a good
example of two consumers of one source choosing different frames for their own reasons.

Wheels are grouped into axles by measured `z`, with a 0.45 m gap splitting axles, then ordered front-to-back using the
lamp-derived front direction (`:549-568`). Names come from the measured side (`x > 0` is left) rather than from the
`_WHEEL` id: the SUV's GLB labels its rear wheels with swapped sides, so the protocol id is kept as `protocolWheelId`
and the positional name wins (`:572-580`). Each wheel Xform authors `xformOp:translate`, then `xformOp:rotateY`, then
`xformOp:rotateX` (`:581-584`), i.e. `T · Ry · Rx`. Spin therefore happens in the steered frame and steering turns
about the vertical through the axle centre. Only the front axle pair is marked steerable (`:613`).

Wheel radius and width come from the GLB `hubs` extras when present, otherwise from the wheel's bounding box
(`:605-608`); the pivot is always the measured bounding-box centre, and the delta against the hub metadata is written to
the manifest. On the current fleet every wheel's bbox centre is 0.0 cm from its pivot, spin/steer drift is 0.000 mm on
all 140 wheels, the rotated-bbox wobble is at most 1.4 cm, and the wheel bottom is at most 1.8 cm above `y = 0`
because the tyres are decimated
(`out/usd/vehicles/README.md`, "Verification"). Those are measured by reopening the layers and transforming vertices,
not by assertion (`vehicles_to_usd.py:702-764`).

### Paint, liveries and lamps

A vehicle is painted by one material, not by a texture: `/Vehicle/Materials/Paint` is a `UsdPreviewSurface` whose
`diffuseColor` is connected to a `UsdPrimvarReader_float3` reading `displayColor` (`:244-254`). The Body mesh authors a
constant `color3f[] primvars:displayColor`; a client tints an actor by writing that primvar. The default is the source
paint colour, or white when the source paint has a baked livery texture (`:441-495`).

The livery trade-off is worth stating plainly. A baked livery is a base-colour texture on the paint material; USD
PreviewSurface cannot multiply that texture by a per-actor `displayColor` without a more complex network, so the livery
is preserved as an **unbound** material (`paint.liveryMaterial`, `paint.liveryTexture`) and the Body stays tintable.
A client that wants the livery rebinds the material and loses per-actor tint. Eighteen kinds have such a material,
including the MTA buses, USPS, school bus, taxi, NYPD, food truck and ice-cream truck (`vehicles.json`; README "Painting
and lamps"). This is a documented trade-off, not a failed conversion.

Lamps use the same pattern with `emissiveColor`: every role mesh has an emissive `UsdPreviewSurface` fed by a
`displayColor` reader, and its default primvar is the role colour (head warm white, blinkers amber, tail dark red,
reverse white, sirens red/blue, `vehicles_to_usd.py:52-56,257-269,521-533`). A client sets a lamp state by writing that
primvar. Brake shares the `tail` role because the GLBs carry no separate brake role (`:671`). Missing roles are not
invented: the box truck, Charger and Model 3 lack some blinkers in the source, the Charger's LOD0 has no lamp geometry at
all, and the manifest lists the gaps (`:1102-1125`).

### What the UE5 client does with the same GLBs

The UE5 client does not read KTX2 or meshopt either. `Tools/fleet_glb.mjs` decompresses each model with `meshoptimizer`,
unpacks Basis textures to PNG with the `basisu` CLI, drops the LOD1+ nodes, merges the remaining primitives into one
`LOD0` mesh through their world matrices, and cuts the wheels by `_WHEEL` into `<kind>__w<n>.glb` files
(`fleet_glb.mjs:1-10,39-57,84-95`). `Tools/make_fleet.py` imports those into `/Game/Client/Fleet/<kind>/SM_<kind>` and
`SM_<kind>_w<n>`, reads the hubs from the body's root extras, re-centres each wheel on its hub, and records a bad wheel
rather than silently accepting it (`make_fleet.py:26-113`). It then **disables Nanite on every fleet mesh** because the
models' glass is translucent and Nanite does not draw translucent materials, and marks every material instance for
instanced static meshes (`make_fleet.py:162-185`). The runtime draws one `InstancedStaticMeshComponent` per kind and one
per wheel, spins about the model's X, steers the front pair about Y at the hub, and swaps the models' glass and lamp
slots for `M_client_glass` and `M_client_lamp` (`ValdradaActors.cpp:196-240,347-358`; materials loaded in
`ValdradaClient.cpp:98-102`). It never uses the USD layers.

The two paths therefore agree on the source model frame and on the wheel cut, and disagree on everything downstream: Unreal gets
static and skeletal meshes plus material instances; Omniverse gets UsdPreviewSurface networks, one mesh per part, wheel
Xforms and primvars the live client can overwrite.

## Pedestrians: a bank of bodies, a bank of clips, and a licensing fork

### What the source contains

`data/models/peds24/` holds two populations. `manifest.json` describes 25 CARLA bodies (37 variants,
`gen2` and `gen3` skeletons; the bank is 311 MB). `rb27/manifest.json` describes 49 Rocketbox bodies re-bound to the
CARLA **gen2** 66-joint skeleton. A body is a GLB with three LOD nodes (a CARLA body's LOD0 is 32k–60k triangles and its
LOD2 1.9k–6.2k; the Rocketbox bodies are 25.7k–36.7k), each with an `opaque` and a `hair` primitive in bind space, carrying
`JOINTS_0`, `WEIGHTS_0` and the per-vertex `_SLOT`, `_CLS`, `_PART` attributes (`peds_to_usd.py:9-15,289-330`). The look
is a **variant**: a slot-to-layer table indexing four KTX2 2-D array atlases per set — albedo, normal, ORM, hair. A face
on UDIM tile `u` samples layer plus `floor(u)`; `_SLOT >= 100` is a fixed prop layer
(`peds_to_usd.py:355-370`).

Clips live in `clips.json` and `clips_gen2.bin`: rows of per-bone local quaternion `xyzw`, translation `xyz` and a valid
flag, at 30.0–30.44 fps. The bank has 54 clips across gen2/gen3. Only the 100STYLE clips (`S100_*` sources) are exported
to the live path: 38 walk/idle clips, 5,010 frames at a uniform 30 fps (`walkers_to_usd.py:51-64,110-141`; measured
`manifest.json`). The CARLA `AS_*` walk/idle clips are deliberately excluded, not lost by accident: the peds24 bank is
flagged for Epic's MetaHuman terms, and the provenance of those curves could not be established for dataset use
(`walkers_to_usd.py:59-64,793-835`; `data/models/peds24/NOTICE.md`).

### The prototype

`walkers_to_usd.write_layer` writes one SkelRoot per Rocketbox body (`walkers_to_usd.py:247-357`):

```
/Walker                     SkelRoot, component, xformOp:scale = client height scale
  /Walker/Skeleton          joints (66), bindTransforms, restTransforms
  /Walker/Anim              SkelAnimation: rest rotations/translations, NO time samples
  /Walker/Body              skinned Mesh: st, 4 joint influences, UsdPreviewSurface looks
  /Walker/Hair              skinned Mesh, doubleSided, alpha-cutout look
  /Walker/Looks/*
```

Bind transforms are the inverse bind matrices with the `+X` forward turn baked in; rest transforms are the body's
reference pose; the root joint's rotation already carries the turn (`:262-282`). The mesh keeps the body's bind-space
positions and four normalised skin influences (`:311-319`). Hair is double-sided; the look uses the hair atlas layer as
`opacity` with `opacityThreshold 0.35` (`peds_to_usd.py:441-449`). The rest of the skin uses a per-class network: skin
roughness is `mix(0.5, 0.68, orm.g)`, cloth `clamp(orm.g, 0.35, 1)`, cloth metal `orm.b * 0.8`, eyes a fixed wet 0.08
(`peds_to_usd.py:451-476`). There is no garment recolouring; the atlas layers are the outfit.

The prototype's `xformOp:scale` is the blueprint's client height scale. A live walker's root authors
`xformOp:scale = (sxz, sy, sxz)` from its 44-byte record every tick, which overrides the layer's scale because it is the
same composed attribute (`out/usd/walkers/README.md`, "Layer contract"). The clip is not baked into the layer: the
client writes only `/Walker/Anim.rotations` and `.translations` (66 values each), samples `clips.npz` at phase, and
keeps translations for every joint except the hips at the rest value, with
`translations[hips] = clip_t * (body.hipsH / clip.hipsH)` and a per-body per-frame ground offset that puts the lowest
skinned sole on `y = 0` (`walkers_to_usd.py:686-820`; `out/usd/walkers/README.md` steps 3–4). Without that ground track the feet float
2–4 cm at phase 0.25.

The frame is `+X` forward, feet on `y = 0`. The core's walker faces `+Z` at yaw 0, so an instance is placed with
`R_y(yaw − 90°)`. The 49 layers and the clip bank are the entire crowd; 150 walkers are 150 instances with per-instance
Anim overrides, not 150 copied meshes.

### The peds24 static path, and why it is not the live path

`peds_to_usd.py` is the earlier **recording** exporter. It opens the CARLA peds24 bodies, takes LOD0, drops carried
props (`_PART >= 10`), and decimates with `meshopt_simplify` only when a body exceeds 40k triangles — dropping to the coarse
LOD (about 6k triangles) would lose the outfit detail (`peds_to_usd.py:289-352`). It writes one SkelRoot `/Ped` with a time-sampled walk loop
(`:578-690`). Its output exists under `out/usd/models/peds`: 42 layers, of which 14 are CARLA `BP_*` prototypes and 28 are
Rocketbox `RB_*` prototypes, 1.34M triangles, 248 MB. It is **not** what the live Omniverse client draws.

The live path is `walkers_to_usd.py`, and it draws Rocketbox bodies only. If the core sends a CARLA blueprint
`walker.pedestrian.0000..0036`, the renderer substitutes a Rocketbox body: bucket the 49 bodies by gender and height
class (adult m/f, child m/f), pick `bucket[variant % bucket.length]`, and use that body's own manifest entry unchanged
(`walkers_to_usd.py:580-593,793-805`). The procedural blueprint hashes the skin fraction with the actor id to choose
uniformly among all 49, never through the CARLA substitution path (`:807-819`). This is a licensing decision expressed
as a runtime rule, and it is the clearest place where the Omniverse client intentionally differs from the UE5 client:
Unreal's own crowd uses the peds24 bodies (`Tools/make_crowd.py:1-10,109-150`; `ValdradaCrowd.cpp:53-90`), while the
dataset-oriented USD path refuses them. A page about "the same assets" must not blur that.

![Two walkers from the live Omniverse showcase frame, a man in a striped shirt in profile and a woman in pink at the left edge](/img/conv/assets-om-ped.jpg)

*A crop of the Omniverse Kit showcase frame `out/showcase/rgb_2.png` (2026-12-05, view 2, W 120th St and Amsterdam
Ave). The man in the striped shirt stands at the corner; a second walker in pink is partly cut at the left edge. The
shadows are in the capture; faces are soft at this capture resolution, and the body is a 25–36k-triangle Rocketbox
mesh. This is not a MetaHuman or peds24 body — the live Omniverse path does not draw those.*

## Trees: from 20-byte records to 10,376 instances

### What the source contains

A tree is not a model reference in the tile. It is a 20-byte `furn` record: `u8 kind, u8 p0, u8 p1, u8 p2, f32 x, f32 y,
f32 z, f32 rot` (`furniture_to_usd.py:1325-1326`). Kind 1 is `FURN.TREE`. `x` and `z` are tile-local metres; `y` is the
**absolute** pavement datum, `terrain + 0.28 m` in all 24 tiles of the block (`trees_to_usd.py:19-24`). `p0` is the
census species class, `p1` the DBH in inches, `p2` the flags (bit 0 a census tree, which also enables the young form
when its DBH is at most 4 in; bit 1 a rear-yard volunteer; bit 2 a planted median or traffic island), `rot` the yaw.
There is no trees section in the tile.

The client then applies three data files at run time, and the exporter reproduces those rules rather than reading a
"final" tree list (`trees_to_usd.py:26-39`):

* `tree_forestry.json` — the Parks inventory. A compiled census tree takes the class/DBH of the nearest inventory point
  within 0.5 m, then within 5 m; an unmatched compiled street tree is dropped as felled since 2015; an inventory point
  with nothing within 3 m that stands on sidewalk is added in its own tile.
* `tree_overlay.json` — remove / move / set / add rows, matched to the nearest live street tree within 1.5 m in world
  metres.
* `tree_species_extra.json` — a class-0 tree whose tile could not name it takes the class of an extra record within
  0.35 m.

A tree whose final point falls inside a solid building footprint (outer ring minus the `bholes` light courts) is
dropped, as the client's `placeGuard` does (`trees_to_usd.py:38-39,186-240`).

### Sizing and species

The client's `TREE_FORM_MIX` turns census class `p0` into a form letter (P, H, R, Q, G, L, M, S, Y, X, W, Z) with fixed
weights; a sapling (`p2 & 1`, DBH ≤ 4 in) uses the form's young variant (`trees_to_usd.py:101-114,369-402`). Species
also carry a stature and spread relative to the form (`TREE_SPECIES`) and one of three canopy envelopes
(`TREE_ARCH` A 12.6/10.8 m, B 10.6/9.2 m, C 8.0/6.0 m).

The allometry is worth quoting because it is the difference between "a tree model" and "the tree the simulation means":

```
dbh_n = dbh + 4 if census sapling else dbh
hf    = 0.46 + 0.80 * sqrt(dbh_n / 24)
s_h   = clamp(hf * species_stature, 0.55, 1.52)
s_w   = clamp(s_h * species_spread * (0.80 + 0.40 * min(1, dbh_n / 26)), 0.45, 1.42)
jitter = 0.9 + ((x * 13.7 + z * 7.3) mod 1) * 0.2
median cap: s_h <= 7.2 / arch_h, s_w <= 4.6 / arch_w, s_w <= 1.1 * s_h
rear yard:  s_h <= 1.12, s_w <= 1.15
```

(`trees_to_usd.py:369-402`; the `+4 in` is the growth since the 2015 census.) The instance scale is
`(s_w, s_h * jitter, s_w)` (`:889`), so a prototype is squeezed onto its design box once
(`normalize_proto`, `:415-441`) and every instance scale then means the same envelope the client's code means.

### Prototypes and instancing

The 21 used prototypes come from the client's `bxtrees` set (`w1` LOD: limbs to the secondaries, 1,800 leaf cards,
11,694–15,114 triangles) plus the ginkgo `G`, which is absent from that set and comes from the `trees25` pool (2,194
triangles) with its leaf-atlas cell (`trees_to_usd.py:50-55,904-936`). Each prototype layer `/Tree` has a `Leaves` mesh (double-sided, alpha
cutout, `opacityThreshold 0.5` fed by the leaf atlas alpha) and a `Bark` mesh (single-sided, bark scan), with
UsdPreviewSurface materials (`:608-656`). Leaf atlases are RGBA PNGs per form; bark scans are JPEG ≤ 1024 px.

A tile layer has no tree meshes of its own. It references each prototype and writes one PointInstancer per prototype
(`:659-705`):

```
/Trees/Prototypes/<id>      Xform, references ./models/<id>.usda
/Trees/<id>                 PointInstancer
    positions      float3[N]   (x, y, z) tile-local, y absolute
    orientations   quath[N]    rotation about +Y by rot/2
    scales         float3[N]   (s_w, s_h * jitter, s_w)
    protoIndices   int[N]      all 0
    prototypes     rel         /Trees/Prototypes/<id>
```

That is the whole contract. The master scene applies the tile origin; the tile layer itself is tile-local because the
same prototype can be used in many tiles.

![A 20-byte furn record, the prototype layer it resolves to, and the PointInstancer arrays that place it](/diagrams/conv-assets-instancing.svg)

*Notice that neither the tree nor the furniture writer stores geometry in the tile layer: the prototype is referenced,
and the tile contributes only four arrays and a transform. The far tile at the bottom right is the exception, because
it has no repeated asset to instance.*

On this block: 21 prototypes, 10,376 instances, 254,812 unique prototype
triangles, and **127.0 M expanded triangles** if every instance is drawn (`out/usd/trees/trees.json`, `totals`). The
instancing is not a rendering optimisation that changes the content; it is how the content stays auditable: one tree
model can be checked once and placed 564 times.

![Street trees in the Omniverse Kit capture, with taxis, a bus and signal heads](/img/conv/assets-om-trees.jpg)

*`omniverse/new_CamGround.png`, a Kit capture at street level. The tree rows are the 21 `bxtrees` prototypes placed by
the tile's `furn` records; the canopies read as dense clumps rather than individual leaves because the prototypes are
card-based and drawn at the source LOD. The taxis, bus and yellow signal heads are part of the recorded `/Sim` playback
in the same Kit GUI view, not separate assets.*

### UE5's tree path

Unreal does not read `furn` records. The cell baker behind the UE5 build packages trees as instanced nodes with a
prototype in a shared library, `EXT_mesh_gpu_instancing` attributes and a prototype hash, so a tree used in sixteen cells
is stored once (`docs-vitepress/specs/cell-package.md:51-63`). The UE5 runtime streams the cell and block levels and draws those
instanced sets; the tree geometry is Nanite-rendered, unlike the fleet, which is explicitly non-Nanite
(`docs/ue-client.md:152-156`; `ValdradaStreaming.cpp:230-260`). So both paths instance trees, but one instances USD
PointInstancers over 21 hand-picked prototypes and the other instances glTF nodes over the cell baker's own prototype
library.

## Street furniture: a procedural kit, not a model bank

### What the source contains

Furniture is the `furn` section of the near tile, the same 20-byte records: `kind` 2–39 and 72, parameters `p0..p2`,
`x/y/z`, `rot`. The geometry is **not** in the tile and mostly not in a GLB: it is procedural code in
`sim/city/furnitureKit.js`, ported function by function into `tools/usd/furniture_to_usd.py` (kinds 2–39, 72;
`furniture_to_usd.py:61-70,679-1273`). Three kinds are the exception and are replaced by CARLA static GLBs in the
client — litter, dumpster and cone2 — and the exporter imports those GLBs, scales them to the client's `bakeGeo`
height and tints them (`:1312-1321,635-676`).

The record's `rot` is the three.js yaw the client's instancer applies, and it is copied straight into the USD
`rotateY`: three.js `rotateY(t)` maps local `+Z` to `(sin t, cos t)`, and USD `xformOp:rotateY` does the same
(`furniture_to_usd.py:24-31`). The converter verifies this against a real record — a lamp on tile `2_-6` whose local
`+Z` points at the road centreline. `y` is the absolute furniture base (terrain plus curb) and is copied unchanged;
`x/z` are already tile-local.

### From record to prototype and instance

The exporter writes one prototype layer per kind (some with several variants: hydrant colours, awning colours, stoop
tints, newsbox colours, fire-escape floor counts, sign poles) under `/Model/<Variant>`, with the base at the ground and
`+Z` the client's model front (`furniture_to_usd.py:494-513`). A tile layer then references the prototype variants and
writes **one PointInstancer per kind**, with multiple prototypes, `protoIndices` selecting the variant, per-instance
scale (scaffold height, awning width, viaduct pier height), an authored `extent` and a `kindId` attribute
(`:1538-1588`). Colour variants are chosen by the client's own hashes: hydrant `(int(world z) % 4)` when `x % 4 == 0`,
stoop from a hash of world position, newsbox from `p0 % 5`, awning from `p0 % 6` (`:1465-1531`).

Materials are flat `UsdPreviewSurface` colours with roughness and metallic, converted from the kit's sRGB hex through
the client's colour management (`furniture_to_usd.py:83-92,418-451`). Only sign, kiosk, poster and shelter faces carry a
texture (`out/usd/furn/textures`, 7 PNGs); the rest is geometry and colour. That is a faithful port of the client's
procedural kit, not a photogrammetric asset.

On the 24-tile block the converter placed **18,510 instances** across 26 prototype layers, which expand to 6,990,660
triangles (`out/usd/furn`, measured by multiplying each instance by its prototype's triangle count). The largest groups
are signal masts (2,964 prims across pole, arm and two heads per record), cobra lamps (2,728), awnings (2,694) and
standpipes (2,326). The traffic-signal *semantics* (which head is red, the aim of a mast arm, the wire) belong to
[Traffic signals](/explanation/conversion/traffic-signals); this page only records that the signal **geometry** is part
of the furniture kit and is instanced here.

![A street corner in the Omniverse Kit capture: hydrant, benches, tree trunks, a sunken areaway](/img/conv/assets-om-furn.jpg)

*`omniverse/f_CamPed.png`, a Kit capture. The faceted black hydrant, the three slatted benches across the road and the
tree trunks are furniture/tree prototypes placed by `furn` records; the dark rectangular void beside the building is a
sidewalk cut-out in the source geometry, visible here because nothing fills it. The hydrant's low polygon count is the
procedural kit's own budget, not a decimation introduced by USD.*

### UE5's furniture path

The UE5 client receives furniture the same way it receives trees: as instanced nodes in a cell package, with the pool
name preserved for the renderer that wants its own prototype (`docs-vitepress/specs/cell-package.md:54-63`). It does not port the
procedural kit; the cell baker has already run it. This is the cleanest division of labour in the repository: the
browser and the baker run the JavaScript kit, while the USD converter ports the kit to Python so an offline USD scene
can be built without a browser. The two implementations are kept in step by citing the same client line numbers, not by
sharing code.

## The far city: a triangle soup with no building records

`data/tiles/far_<fx>_<fz>.bin` is a 2048 m macro tile. It holds:

* `pos`, Int16 at 1/8 m, and `col`, Uint8 RGBA, as a **non-indexed triangle soup**. Per building, in order, there are
  `n` wall quads (6 vertices each, indices 0,1,2,0,2,3 of `[a@yB, a@yT, b@yT, b@yB]`) for the footprint ring, then an
  `(n−2)`-triangle roof fan at `yT`. Wall RGB is the building colour times a baked sun shade (0.62–1.0); roof RGB is
  colour × 0.5; alpha is the lit byte (`far_to_usd.py:7-21`).
* `terr`, Float32 33×33 over the tile (64 m cells): ground height, `max(1.2, terrain)` on land and `−3.5` where the
  compiler's `onLand()` is false (water).
* No roads, no water polygons, no per-building attributes.

The converter re-segments the soup into buildings by the layout itself: it reads wall quads until `b` returns to the
first ring vertex and a roof triangle follows, consumes exactly `n−2` roof triangles, and raises if the tile is not
consumed exactly (`far_to_usd.py:94-145`). Roofs are ear-clipped rather than fanned when the ring is concave, and a
negative-shoelace ring is flipped (`:236-275,333`). The client's `xz × 0.996` pull toward the tile corner, the
skyscraper-crown pass, the LF39 extra boxes and the opt-in `HA_P1` relief are **not** reproduced (`:21-25`).

The output is tile-local, Y-up, one layer per tile with `/Far` as the default prim (`:27-36`). Walls are merged per
24/10-quantised tint bucket into `/Far/Walls/W_<bucket>` meshes with face-varying `st`; roofs are one
`/Far/Roofs/Roofs` mesh with a flat colour and no texture; terrain is the 33×33 grid as indexed triangles; water is flat
`y = 0` quads on every cell with a water corner (`:285-420`). The wall UV is `u = perimeter metres / 12`,
`v = y / 15.2`, the client's `far_windows_fw14` repeat (4 bays × 4 floors = 12 × 15.2 m, i.e. a 3 m bay and a 3.8 m
floor, `:35-37,65`). Building heights are lowered by 0.6 m, terrain by 0.5 m and water sits at 0, matching the client's
vertex shader (`:68-70`). Buildings whose footprint centre falls in the near block (grown by 64 m) are dropped; terrain
and water triangles inside the near rectangle are dropped or lowered, though on this data the 64 m grid means the
lowering never fires (`:38-44`).

On this export: 45 tiles, 129,301 buildings kept, 1,844,968 triangles, 37,045 prims, 7,397 meshes, 189 MB
(`out/usd/far/far.json`). There is no instancing here: each tile's walls, roofs, terrain and water are plain meshes,
because the far city is a unique low-detail shell, not repeated assets.

There is also one far level: every far tile is the same 2048 m soup, with no per-distance mesh swap, and the near
block is the only finer LOD. The one distance rule is a budget fallback, not a visual one. If the estimated soup plus
`4096 × tiles` exceeds `--max-tris` (default 8,000,000), or a rebuilt layer exceeds `--max-layer-mb` (default 40), the
converter drops buildings under 6 m whose footprint centre is more than 4 km from the block centre
(`far_to_usd.py:327-328,562-580`). On this data the estimate is about 2.0 M triangles, the fallback is off, and
`buildingsDroppedLow` is 0 in all 45 tiles.

Tile `2_2` is a worked example from `out/usd/far`: 223,512 soup vertices re-segment into 5,606 buildings, all kept
because the tile lies outside the near rectangle; they produce 57,090 wall triangles in 219 tint buckets, 17,314 roof
triangles, 2,048 terrain triangles and no water — 76,452 triangles in 221 meshes and 7.8 MB
(`out/usd/far/far.json`, `2_2.usda`). No building was dropped, flipped or found degenerate, and
`terrainVerticesLowered` is 0. The roof count is the check that re-segmentation consumed the soup exactly: each
building contributes `n−2` roof triangles, and the converter raises rather than guessing if a tile is not consumed
exactly (`far_to_usd.py:94-145`).

## Textures and materials: what is regenerated and what is merely resized

### Source conversion

`usd_tex.py` is the shared texture/material module for the tile-based city. It converts 15 named source JPEGs into
`out/usd/textures/` (asphalt colour/normal/roughness, concrete, curb granite, grass, five wall bricks/stone/plaster),
downscaling the long side to 1024 px and writing JPEG at quality 88 for colour and 90 for raw maps (`usd_tex.py:57-92,
324-371`). It records each texture's linear mean so a material can multiply the texture by `tint / mean` and preserve
the client's average colour (`:1433-1486`). It also generates three sidewalk maps (5 ft flags, a 4×4 panel per texture),
one roof detail map, and the facade atlases (`:1297-1310`).

### Facade atlases

The client's building facades are shader work: wall family by building style, window fractions, sash schemes, AC units,
blinds, weathering, soot, splash, storefronts. USD cannot ship that shader, so the converter **bakes representative
atlases** rather than pretending a single photo tile is the facade. Each atlas is 1024×1024 and covers `K` bays
(3–7, about 12 m of wall), two ground floors, two mid floors repeated in two-floor chunks, one top floor and a 1.8 m
parapet band (`usd_tex.py:191-205,565-581`). It writes three maps per bucket: albedo in sRGB, tangent-space normal in
raw, and roughness/metallic in raw with R = roughness, G = metallic (`:657-665,1317-1333,1336-1357`). Three albedo
variants share one normal and one roughness/metallic map because the variant changes dressing, sash scheme, glass tint
and weathering, but not window geometry (`:657-665`). The variant weights are the client's 50/30/20 sash split
(`:199-201`). Curtain walls are a separate glass atlas with the four reflectivity families bronze/bluegreen/silver/gold
(`:224-231`).

For this block the atlas set is 337 files: 191 albedo variants, 112 normal maps and 107 roughness/metallic maps
(`out/usd/textures/fac_*`). The mismatch is expected: a bucket may have fewer variants than three, and the glass atlas
has its own naming. The materials multiply the albedo by `tint / mean`, remap the normal with scale 2 / bias −1, and
drive roughness from the R channel (`usd_tex.py:1433-1486`). The facade material additionally uses the atlas layout to
map each wall zone (ground, mid, top, parapet) to the right storeys (`:1498-1554`).

### Ground, roofs, far windows

Ground uses five keys — Asphalt, Sidewalk, Curb, Grass, Terrain — each with a colour, roughness, repeat and optional
normal/roughness map (`usd_tex.py:96-113`). Roofs use eight membrane colours from the client's shader (silver, tar,
gravel, pavers, EPDM, sedum, slate, copper) plus a shared weathering detail map (`:114-136,1555-1566`). The far city
uses one `far_windows_fw14.png` at a 12 × 15.2 m repeat, multiplied by each wall tint bucket (`far_to_usd.py:65-73,
178-210`). Apart from the generated sidewalk and roof-detail maps, these are the client's own source images or constants,
resized and rewired.

![Before and after the facade atlas bake: flat one-tile facades versus zone atlases with normal and roughness maps](/img/conv/assets-facade-atlas.jpg)

*`out/usd/preview/facade_preview.png`, the converter's own comparison sheet (not a Kit render). Left: the old
single-bay × single-floor tile repeated, every window identical. Right: three atlas variants of one wall bucket, with
storefronts, AC units, varied dressing and grime; the top row is a close-up with the normal/roughness effect. Notice
that the atlas is a *representative* facade, not a per-building photograph.*

### The GLB materials

The fleet converter uses this glTF → UsdPreviewSurface mapping (`glb_to_usd.py:403-497`); the walkers take only the
geometry from their GLB and build the look from the atlas, described above.

| glTF input | USD output |
|---|---|
| `baseColorFactor` | `diffuseColor`; its alpha also sets `opacity` when blended |
| `baseColorTexture` (sRGB, repeat) | `UsdUVTexture` → `diffuseColor`; its alpha → `opacity` |
| `metallicFactor`, `roughnessFactor` | `metallic`, `roughness` |
| `metallicRoughnessTexture` (raw) | G → `roughness`, B → `metallic` |
| `normalTexture` (raw) | `normal` |
| `emissiveFactor` × `KHR_materials_emissive_strength` | `emissiveColor` |
| `alphaMode = BLEND` | `opacity = baseColorFactor.a` |
| material name contains glass | `opacity` clamped to 0.05–0.30, roughness 0.06, metallic 0 |
| `KHR_materials_specular.specularFactor < 0.5` | `useSpecularWorkflow = 1` |
| `doubleSided` | Mesh `doubleSided` |

Everything else is dropped: clearcoat, sheen, transmission, IOR, anisotropy, the client's dirt/snow layers, the wheel
spin shader and the runtime NYPD/TLC decals (`glb_to_usd.py:22-26`). The walkers add a second, hand-built mapping for
skin/cloth/eyes/hair rather than using the glTF material as-is, because the bank's materials are slot placeholders and
the look lives in the atlas layers (`peds_to_usd.py:415-476`).

::: warning Normal-map convention differs between writers
`glb_to_usd.py` connects the normal texture's raw RGB directly to `inputs:normal` (`glb_to_usd.py:476-480`), while
`usd_tex.py` and `peds_to_usd.py` author the usual `scale 2 / bias −1` remap (`usd_tex.py:1467-1473`;
`peds_to_usd.py:454-456`). The fleet layers therefore depend on the renderer's normal-map convention and may show
weaker or biased relief than the city and walker layers, which do remap. This was not measured in a Kit render; it is a code-level
inconsistency, recorded here rather than silently "fixed" in the documentation.
:::

## What is lost, approximated or deliberately not converted

| class | kept | lost or approximated |
|---|---|---|
| vehicles | 33 kinds, body/detail/glass/lamps/wheels, 1.59 M triangles, 140 wheels, paint tint, lamp roles, livery as a switchable material | clearcoat, dirt, snow, wheel-spin shader, runtime NYPD/TLC decals; brake has no separate role; glass is a simplified opacity, not transmission; LOD1 on 17 kinds; 15 kinds borrow LOD0 lamp shells; mixed wheel/body triangles stay in the body; articulated buses are one merged body with pivot/tow metadata |
| walkers | 49 Rocketbox bodies, 66-joint gen2 skeleton, 38 100STYLE clips / 5,010 frames, 4-influence skinning, per-body ground offsets | no CARLA peds24 bodies or `AS_*` clips (licensing), no child-proportioned clips, no props, no garment recolour, no foot IK, no seated poses, no crossfade beyond `amp`; the per-instance Anim override path was checked on the host with `usd-core` skinning, not by a timed Kit stress test (the 2026-12-05 showcase did draw 120 ambient walkers) |
| trees | 21 prototypes, 10,376 instances, species/allometry/forestry fixes, leaf alpha cards, bark scans | only the forms present in this block; no conifers; no seasonal variation; card canopies; the prototype is normalised to a design box, so crown detail is an approximation of the client's per-form envelope; 127 M expanded triangles is a lot of overdraw for card foliage |
| furniture | 26 prototype layers, 18,510 instances, procedural kit geometry, colour variants, 7 face textures | flat-colour materials, no baked grunge/AO, no night-only glow pools, no rooftop clutter (kinds 22–25/40–77) and no trees in this writer; the UE5 cell package has the client's own copy instead |
| far city | 45 tiles, 129,301 buildings, walls/roofs/terrain/water, tint buckets, 12 × 15.2 m window repeat | no crowns, no LF39 boxes, no `xz × 0.996` pull, no `HA_P1` relief, no roads or water polygons, flat roof colour, no per-building material |
| textures | source JPGs, facade atlases, ground/roof/far maps, all ≤ 1024 px | lossy JPEG, a 1024 px cap, facade atlases are representative bakes rather than the client's per-building shader, normal/roughness shared per bucket, no parallax/interior geometry |

The measured output is the honest summary: `out/usd/vehicles` 237 MB for 33 layers and 1.59 M triangles (the
converter records 121 s for the 33 layers in `vehicles.json`);
`out/usd/walkers` 303 MB for 49 layers and 1.47 M triangles plus a 2.4 MB clip bank; `out/usd/trees` 46 MB for 21
prototypes and 10,376 instances; `out/usd/furn` 4.9 MB for 26 prototypes and 18,510 instances; `out/usd/far` 189 MB for
45 tiles and 1.84 M triangles; `out/usd/textures` 81 MB for 477 files. These are the numbers a renderer pays for the
static city, and they are why the live client streams tile layers and instances rather than opening one monolithic
scene.

![The browser reference frame at W 120th St and Amsterdam Ave, the same place the Kit showcase captured](/img/conv/assets-web-first-frame.jpg)

*`docs-vitepress/assets/guide/first_frame.jpg`, the quickstart's browser three.js frame (W 120th St and Amsterdam Ave, south-west
corner). The bronze SUV in the right foreground, the taxi and white van, the pedestrians on the left corner, the tree
pits, the yellow signal heads and the scaffold are all present in the source; the next image is the Omniverse result of
the same block.*

![The Omniverse Kit result at the same intersection, with the live fleet, walkers and trees](/img/conv/assets-om-rgb1.jpg)

*`out/showcase/rgb_1.png`, the Omniverse Kit showcase run of 2026-12-05, view 1 ("Street level, Amsterdam northbound"),
the same W 120th St and Amsterdam Ave block. The white box truck, the parked dark sedans, the walkers on the right
sidewalk, the tree rows, the bike racks and the signal heads are drawn from the USD layers described on this page.
Compare the assets, not the pixels: the Kit capture is darker at street level and the walkers are smaller at this
camera distance; this is a 1280 × 720 live capture, not a path-traced still.*

::: warning What was not measured
The full-scene 150-walker Kit acceptance run (`tools/usd/omniverse/valdrada_omni/check_m1_walkers.py`) is written but
has not produced a passing run yet (`README_M1_walkers.md`); the walker numbers here are host `usd-core` checks plus the
2026-12-05 showcase capture. The facade atlases and the far city were not compared pixel-by-pixel with the browser
shaders; their counts are file and prim measurements, not image diffs.
:::

## Where to go next

The tile-level rules (how a near tile becomes walls, ground and labels) are on
[Tile translation](/explanation/conversion/tiles); the frame and unit conventions shared by every asset are on
[Coordinate frames and units](/explanation/conversion/coordinate-frames); the actor records that drive these prototypes
are on [Actors](/explanation/conversion/actors). The exhaustive per-kind mapping tables (every vehicle kind, every lamp
role, every furniture kind and variant) belong in [Conversion tables](/reference/conversion-tables), and the overall
pipeline is summarised on [Conversion: overview](/explanation/conversion/overview). To regenerate any folder, see
[Export USD](/how-to/export-usd).
