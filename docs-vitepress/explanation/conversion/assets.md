---
title: Asset translation
kind: explanation
---

# Asset translation: vehicles, walkers, trees, furniture and the far city

The scripts in `tools/usd/` turn the city's compiled data (tiles, GLB model banks, texture banks) into OpenUSD layers under `out/usd/`. Each script handles one class of asset: `vehicles_to_usd.py`, `walkers_to_usd.py`, `trees_to_usd.py`, `furniture_to_usd.py`, `far_to_usd.py` and `usd_tex.py` for textures. This page lists, per class, what the script reads, what rule it applies, what it writes, and what it drops.

Vehicles and walkers:

```mermaid
flowchart LR
  M1["data/models/fleet24/*.glb"] --> VE["vehicles_to_usd.py"]
  M2["data/models/peds24/rb27 + clips_gen2.bin"] --> WA["walkers_to_usd.py"]
  VE --> O1["out/usd/vehicles/ (33 layers)"]
  WA --> O2["out/usd/walkers/ (49 layers + clips.npz)"]
```

Tiles, trees, furniture, far city and textures:

```mermaid
flowchart LR
  T["data/tiles/t_*.bin (furn records)"] --> TR["trees_to_usd.py"]
  T --> FU["furniture_to_usd.py"]
  F["data/tiles/far_*.bin"] --> FA["far_to_usd.py"]
  M3["data/models/bxtrees, trees25"] --> TR
  X["data/textures/*.jpg"] --> UT["usd_tex.py"]
  TR --> O3["out/usd/trees/ (per-tile layers + models/)"]
  FU --> O4["out/usd/furn/ (per-tile layers + models/)"]
  FA --> O5["out/usd/far/ (45 tile layers)"]
  UT --> O6["out/usd/textures/ (477 files)"]
```

Vehicle and walker layers are prototypes: the renderer's pools (`valdrada_omni/pools.py`, `walker_pool.py`) open them and write per-tick attributes onto copies. Tree, furniture and far layers are placed once by `tools/usd/compose_scene.py`, which references them from `out/usd/scene.usda` (trees and furniture under each tile prim, far tiles under `/World/Far`). The same GLB, tile and texture files are read by the core's simulation and by the `tools/usd` scripts; no step converts one output into another.

## What the compiled data gives the scripts

| Source | Format | Read by |
|---|---|---|
| near tiles | `data/tiles/t_<tx>_<tz>.bin`, 512 m, JSON header plus typed sections (`buildings`, `furn`, `terrain`, `roads`, ...) | `tile_to_usd.py`, `trees_to_usd.py`, `furniture_to_usd.py` |
| far tiles | `far_<fx>_<fz>.bin`, 2048 m: `pos` Int16 (1/8 m) and `col` Uint8 RGBA triangle soup, `terr` Float32 33 x 33 | `far_to_usd.py` |
| fleet | `data/models/fleet24/*.glb`, 33 kinds, 153 MB on disk, glTF 2.0 with `EXT_meshopt_compression` and `KHR_texture_basisu` | `vehicles_to_usd.py` (through `glb_to_usd.py`) |
| pedestrians | `peds24/rb27/manifest.json` (49 Rocketbox bodies), `peds24/clips_gen2.bin` | `walkers_to_usd.py` |
| trees | `bxtrees/*.bin`, `trees25.bin`; placements are `furn` records in the tiles | `trees_to_usd.py` |
| street furniture | `furn` records, procedural geometry in `sim/city/furnitureKit.js`, three CARLA static GLBs | `furniture_to_usd.py` |
| pixels | `data/textures/*.jpg` (716 MB on disk) | `usd_tex.py` |

The compiled data is the format the core's simulation reads. It leaves out facts the USD scripts need, so each script re-derives them: a fleet GLB does not say which side a wheel is on or which material is glass, the far soup has no building records, and a `furn` record does not say which species a tree is. Every script records its derivation in a manifest next to its output.

## Vehicles

### The GLB anatomy

A fleet GLB uses +Y up, +Z forward, +X left, metres, footprint centre at the origin, wheels on `y = 0`. Its node tree has a `LOD0` subtree and usually a `LOD1` subtree. The root node's `extras` carry `size`, `hubs` (each hub's position `p`, radius `r`, width `w`), axle and turntable data. Two per-vertex attributes carry what material names do not:

| Attribute | Values |
|---|---|
| `_WHEEL` | 0 body, 1 front-left, 2 front-right, 3 rear-left, 4 rear-right, 5-6 a bus's second rear axle |
| `_LAMP` | 0 other, 1 head, 2 front-left blinker, 3 front-right blinker, 4 tail, 5 rear-left blinker, 6 rear-right blinker, 7 reverse, 8 red siren, 9 blue siren |

The GLBs have no wheel or lamp nodes (the `nypd` GLB has node names that match the attributes), so `vehicles_to_usd.py` cuts the wheels out of the vertex stream.

### Conversion steps

```mermaid
flowchart TD
  A["glb_to_usd.read_glb: parse GLB chunks"] --> B["decode meshopt buffers (view_bytes)"]
  B --> C["select_lod: LOD0 if <= 150,000 triangles, else LOD1"]
  C --> D["vehicles_to_usd.route: split each triangle by _WHEEL, _LAMP and material class"]
  D --> E["group wheels into axles, name by measured side, shift pivot to axle centre"]
  D --> F["decode_ktx2: Node ktx2_to_rgba.mjs, downscale to 1024 px PNG"]
  E --> G["write out/usd/vehicles/kind.usda and vehicles.json"]
  F --> G
```

1. `glb_to_usd.read_glb` parses the GLB chunks. `view_bytes` decodes `EXT_meshopt_compression`: vertex buffers go through meshoptimizer's vertex decoder and then the named filter (`decode_filter_oct`, `decode_filter_quat` or `decode_filter_exp`); index buffers call the C function `meshopt_decodeIndexBuffer`.
2. Fleet images are UASTC KTX2 (`KHR_texture_basisu`). Kit 106.5 cannot read them and no Python decoder is installed, so `decode_ktx2` runs `tools/usd/ktx2_to_rgba.mjs`, which transcodes level 0 of one array layer to RGBA. `load_image` deduplicates by SHA-1 of the source bytes, scales the long side to at most 1024 px (Lanczos) and writes a PNG.
3. `select_lod` picks the topmost nodes named `LOD0` or `LOD1`. LOD0 is used when it has at most 150,000 triangles (`--max-tris`), otherwise LOD1. The converter keeps LOD0's lamp meshes when LOD1 has fewer than half their triangles or has lost roles, if they fit the budget. `vehicles.json` records `lod`, `lampSource`, `lod0Triangles`, `lod1Triangles` per kind. Result: LOD1 for 17 kinds, LOD0 for 16; the lamps come from LOD0 for 31 kinds.
4. `route` transforms positions and normals to model space (normals by the inverse transpose) and sorts each triangle into a bucket:

| Triangle | Bucket |
|---|---|
| three equal, non-zero `_WHEEL` values | that wheel |
| lamp-class material | `Lamps/<Role>` by `_LAMP`; a triangle with mixed roles goes to role 0 (`Other`) |
| glass-class material | `Glass/<material>` |
| paint-class material | `Body` |
| anything else, including a triangle that mixes wheel and body vertices | `BodyDetail/<material>` or `Body` |

The material class comes from regular expressions on the material name (paint, glass, lamp/lens/siren, otherwise detail). A glass material whose name does not contain "glass" is treated as opaque detail. V is flipped once (`v -> 1 - v`) when the mesh is written, because glTF's UV origin is top-left and USD's `st` origin is bottom-left.

### The prototype layer

Each kind is one layer with `/Vehicle` as default prim, metres per unit, Y up. The body keeps the GLB frame, because a vehicle record in the actor tracks already faces +Z with its left at +X. (`glb_to_usd.py`, the exporter for recorded scenes, rotates the model so its length lies along +X.)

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

- Every geometry prim carries `valdrada:part = body|glass|lamp|wheel`. Meshes are indexed triangles with `subdivisionScheme = none`, vertex-interpolated normals and UVs, and an authored `extent`.
- Wheels are grouped into axles by measured `z` (a gap over 0.45 m starts a new axle) and ordered front to back using the lamp-derived front direction. Names come from the measured side (`x > 0` is left), not from the `_WHEEL` id: the SUV's GLB labels its rear wheels with swapped sides, so the id is kept as `protocolWheelId`.
- Each wheel Xform authors `xformOp:translate`, `xformOp:rotateY`, `xformOp:rotateX` in that order. Spin therefore happens in the steered frame. Only the front axle is marked steerable.
- Wheel radius and width come from the GLB `hubs` extras, or from the wheel's bounding box when there are none. The pivot is the bounding-box centre; the difference from the hub data goes into the manifest.
- The converter reopens the written layers and measures the wheels (per-kind `verify` in `vehicles.json`; `out/usd/vehicles/README.md`, "Verification"): every wheel's bounding-box centre is 0.0 cm from its pivot, spin and steer drift is 0.000 mm on all 140 wheels, the rotated-box wobble is at most 1.4 cm, and the wheel bottom is at most 1.8 cm above `y = 0` because the tyres are decimated.

### Paint, liveries and lamps

| Item | How it is built | Who writes the per-actor value |
|---|---|---|
| paint | `/Vehicle/Materials/Paint` is a `UsdPreviewSurface` whose `diffuseColor` reads the primvar `displayColor` through `UsdPrimvarReader_float3`; `Body` authors a constant `primvars:displayColor` | the renderer's vehicle pool writes the primvar |
| livery | a baked livery texture stays an unbound material (`paint.liveryMaterial`, `paint.liveryTexture`); `Body` stays tintable and its default colour is white | nobody: the pool paints livery kinds white |
| lamps | each role mesh has an emissive `UsdPreviewSurface` fed by a `displayColor` reader; defaults: head warm white, blinkers amber, tail dark red, reverse white, sirens red and blue | the pool writes the primvar per lamp state |

`UsdPreviewSurface` cannot multiply a livery texture by a per-actor colour without a larger shader network, so a kind with a livery is either tinted or liveried, and the pool chooses tint. 18 kinds have a livery material, among them the MTA buses, USPS, school bus, taxi, NYPD, food truck and ice-cream truck. Brake lights share the `tail` role because the GLBs have no brake role. Roles the source lacks are not invented: the box truck, Charger and Model 3 lack some blinkers, the Charger's LOD0 has no lamp geometry, and `vehicles.json` lists the gaps.

## Walkers

### Source

`peds24/rb27/manifest.json` lists 49 Rocketbox bodies on the CARLA gen2 66-joint skeleton. A body is a GLB with three LOD nodes (the Rocketbox bodies have 25.7k-36.7k triangles), each with an `opaque` and a `hair` primitive in bind space, carrying `JOINTS_0`, `WEIGHTS_0` and the per-vertex `_SLOT`, `_CLS`, `_PART` attributes. The look is a variant: a table from slot to layer in four KTX2 array atlases (albedo, normal, ORM, hair). A face on UDIM tile `u` samples layer + `floor(u)`; `_SLOT >= 100` is a fixed prop layer.

Clips are rows of per-bone local quaternion (`xyzw`), translation and a valid flag. Only the 100STYLE clips (`S100_*`) are exported: 38 walk and idle clips plus the run clip `s_rushed_run`, 39 in all, 5,033 frames at 30 fps (`out/usd/walkers/manifest.json`, `clips`). The CARLA `AS_*` clips are excluded because the peds24 bank carries Epic's MetaHuman terms and the origin of those curves could not be established for dataset use (`data/models/peds24/NOTICE.md`).

### Layer and per-tick data

`walkers_to_usd.write_layer` writes one SkelRoot per body:

```
/Walker                     SkelRoot, xformOp:scale = height scale
  /Walker/Skeleton          66 joints, bindTransforms, restTransforms
  /Walker/Anim              SkelAnimation: rest rotations/translations, no time samples
  /Walker/Body              skinned Mesh: st, 4 joint influences, UsdPreviewSurface looks
  /Walker/Hair              skinned Mesh, doubleSided, alpha-cutout look (opacityThreshold 0.35)
  /Walker/Looks/*
```

```mermaid
sequenceDiagram
  participant Core as core
  participant Pool as walker_pool.py
  participant Stage as USD stage in Kit
  Core->>Pool: walker record, 44 bytes (x y z yaw phase hz v amp pace sxz sy)
  Pool->>Pool: pick clip (walk if amp > 0.5, run above 2.6 m/s) and advance the clip clock
  Pool->>Stage: root translate and orient R_y(yaw - 90 deg)
  Pool->>Stage: /Walker/Anim rotations and translations (66 values each)
```

The bind transforms carry a turn that puts the model's forward axis on +X; the core's walker faces +Z at yaw 0, so the instance rotation is `R_y(yaw - 90 deg)`. The pool samples `clips.npz` at the clip clock. Hips translation is `clip_t * (body.hipsH / clip.hipsH)`; every other joint keeps the rest translation; a per-body, per-frame ground offset puts the lowest sole on `y = 0` (without it the feet float 2-4 cm at phase 0.25). The layer holds no baked clip, so 150 walkers are 150 instances of 49 layers with their own `Anim` values.

Skin roughness is `mix(0.5, 0.68, orm.g)`, cloth `clamp(orm.g, 0.35, 1)`, cloth metal `orm.b * 0.8`, eyes a fixed 0.08. There is no garment recolouring: the atlas layers are the outfit.

### CARLA walkers are drawn as Rocketbox

The core sends 86 walker variants: 37 CARLA peds24 blueprints (`walker.pedestrian.0000` to `0036`) and the 49 Rocketbox bodies. The live renderer draws Rocketbox bodies only. For a CARLA blueprint, `walkers_to_usd.py` and `walker_pool.py` bucket the 49 bodies by gender and height class (adult m/f, child m/f) and pick `bucket[variant % len(bucket)]`; with an empty bucket they use `variant % 49`. The procedural blueprint hashes the skin fraction with the actor id to pick uniformly among all 49. This is a licence rule: dataset use of the peds24 bodies is not allowed.

`peds_to_usd.py` is an older exporter for recordings. It writes `/Ped` prototypes (decimated with `meshopt_simplify` when a body exceeds 40k triangles) with a time-sampled walk loop under `out/usd/models/peds` (42 layers: 14 CARLA `BP_*`, 28 Rocketbox `RB_*`). The live renderer does not use them.

![Two walkers from the Omniverse showcase frame, a man in a striped shirt in profile and a woman in pink at the left edge](/img/conv/assets-om-ped.jpg)

*A crop of the Omniverse showcase frame `out/showcase/rgb_2.png` (2026-12-05, W 120th St and Amsterdam Ave). Both bodies are Rocketbox meshes of 25-36k triangles; faces are soft at this resolution.*

## Trees

A tree in a tile is a 20-byte `furn` record: `u8 kind, u8 p0, u8 p1, u8 p2, f32 x, f32 y, f32 z, f32 rot`. Kind 1 is a tree. `x` and `z` are tile-local metres, `y` is the absolute pavement height (`terrain + 0.28 m`), `rot` is the yaw.

| Field | Meaning for a tree |
|---|---|
| `p0` | census species class |
| `p1` | trunk diameter at breast height (DBH), inches |
| `p2` bit 0 | census tree; also enables the young form when DBH is 4 in or less |
| `p2` bit 1 | rear-yard volunteer |
| `p2` bit 2 | planted median or traffic island |

```mermaid
flowchart LR
  R["tile furn records, kind 1"] --> F["tree_forestry.json: Parks inventory"]
  F --> O["tree_overlay.json: remove, move, set, add"]
  O --> S["tree_species_extra.json: species for class 0"]
  S --> G["drop if inside a building footprint (bholes courts excluded)"]
  G --> Z["form, size and jitter per tree"]
  Z --> P["PointInstancer per prototype per tile"]
```

The exporter applies three data files before sizing:

- `tree_forestry.json`: a compiled census tree takes the class and DBH of the nearest inventory point within 0.5 m, then within 5 m. A compiled street tree with no match is dropped (felled since 2015). An inventory point with no tree within 3 m, standing on sidewalk, is added in its own tile.
- `tree_overlay.json`: remove, move, set and add rows, matched to the nearest live street tree within 1.5 m.
- `tree_species_extra.json`: a class-0 tree takes the class of an extra record within 0.35 m.

A tree whose final point is inside a solid building footprint (outer ring minus the `bholes` light courts) is dropped.

Sizing (`trees_to_usd.instance_size`): `TREE_FORM_MIX` maps class `p0` to a form letter by fixed weights (the young variant of the form for a sapling). Each species has a stature and spread relative to its form and one of three envelopes in `TREE_ARCH` (height/crown: A 12.6/10.8 m, B 10.6/9.2 m, C 8.0/6.0 m).

```
dbh_n = dbh + 4 if census else dbh        (growth since the 2015 census)
hf    = 0.46 + 0.80 * sqrt(dbh_n / 24)
s_h   = clamp(hf * species_stature, 0.55, 1.52)
s_w   = clamp(s_h * species_spread * (0.80 + 0.40 * min(1, dbh_n / 26)), 0.45, 1.42)
jitter = 0.9 + ((x * 13.7 + z * 7.3) mod 1) * 0.2
median (p2 bit 2): s_h <= 7.2 / arch_h, s_w <= 4.6 / arch_w, s_w <= 1.1 * s_h
rear yard (bit 1): s_h <= 1.12, s_w <= 1.15
```

`normalize_proto` scales each prototype once onto its design box, so an instance scale `(s_w, s_h * jitter, s_w)` gives the tree's height and crown directly.

There are 21 prototypes: the `w1` LOD of the `bxtrees` forms (limbs to the secondaries, 1,800 leaf cards, 11,694-15,114 triangles) and the ginkgo `G` from the `trees25` pool (2,194 triangles). Each prototype layer `/Tree` has a `Leaves` mesh (double-sided, alpha cutout, `opacityThreshold 0.5` from the leaf atlas alpha) and a `Bark` mesh. A tile layer holds no tree geometry; it references each prototype and writes one PointInstancer per prototype:

```
/Trees/Prototypes/<id>      Xform, references ./models/<id>.usda
/Trees/<id>                 PointInstancer
    positions      float3[N]   (x, y, z) tile-local, y absolute
    orientations   quath[N]    rotation about +Y by rot/2
    scales         float3[N]   (s_w, s_h * jitter, s_w)
    protoIndices   int[N]      all 0
    prototypes     rel         /Trees/Prototypes/<id>
```

`compose_scene.py` references the tile layer under its tile prim, which supplies the tile origin.

![A 20-byte furn record, the prototype layer it resolves to, and the PointInstancer arrays that place it](/diagrams/conv-assets-instancing.svg)

*Trees and furniture write the same structure: a prototype layer and one PointInstancer per tile.*

| Measured on the 24-tile block (`out/usd/trees/trees.json`, `totals`) | Value |
|---|---|
| prototypes | 21 |
| instances | 10,376 |
| unique prototype triangles | 254,812 |
| triangles if every instance is drawn | 127,027,980 |

![Street trees in an Omniverse capture, with taxis, a bus and signal heads](/img/conv/assets-om-trees.jpg)

*`omniverse/new_CamGround.png`, an Omniverse capture at street level. The canopies read as clumps because the prototypes are leaf cards drawn at the source LOD.*

## Street furniture

Furniture is the `furn` section of the near tile, with the same 20-byte records: kinds 2-39 and 72. The geometry is not in the tile: it is procedural code in `sim/city/furnitureKit.js`, ported function by function into `furniture_to_usd.py`. Three kinds (litter, dumpster, cone2) use CARLA static GLBs; the exporter imports them, scales them to the kit's height and tints them.

`rot` is copied to USD `rotateY`: three.js `rotateY(t)` and USD `xformOp:rotateY` both map local +Z to `(sin t, cos t)`. The converter checks this on a lamp record whose local +Z must point at the road centreline. `y` is the absolute base (terrain plus curb); `x`, `z` are tile-local.

The script writes one prototype layer per kind under `/Model/<Variant>`, base at the ground and +Z the front. Some kinds have variants: hydrant colours, awning colours, stoop tints, newsbox colours, fire-escape floor counts, sign poles. A tile layer references the variants and writes one PointInstancer per kind: `protoIndices` select the variant, `scales` carry per-instance size (scaffold height, awning width, viaduct pier height), and a `kindId` attribute holds the kind. Variant choice reuses the kit's own hashes: hydrant `int(world z) % 4` when `x % 4 == 0`, stoop from a hash of world position, newsbox `p0 % 5`, awning `p0 % 6`.

Materials are flat `UsdPreviewSurface` colours with roughness and metallic. Only sign, kiosk, poster and shelter faces carry a texture (`out/usd/furn/textures`, 7 files).

On the 24-tile block the script wrote 18,510 instances in 26 prototype layers, 6,990,660 triangles when expanded (`out/usd/furn`). The largest groups are signal masts (2,964 prims across pole, arm and two heads per record), cobra lamps (2,728), awnings (2,694) and standpipes (2,326). Signal head states are on [Traffic signals](/explanation/conversion/traffic-signals).

![A street corner in an Omniverse capture: hydrant, benches, tree trunks, a sunken areaway](/img/conv/assets-om-furn.jpg)

*`omniverse/f_CamPed.png`. The hydrant, benches and tree trunks come from `furn` records; the dark void beside the building is a sidewalk cut-out in the source geometry. The hydrant's low polygon count is the procedural kit's own.*

## The far city

`data/tiles/far_<fx>_<fz>.bin` is a 2048 m tile with three sections:

| Section | Content |
|---|---|
| `pos` | Int16 at 1/8 m, a non-indexed triangle soup. Per building: `n` wall quads (6 vertices each, from the ring points at ground and top height), then an `(n-2)`-triangle roof fan |
| `col` | Uint8 RGBA. Wall RGB is the building colour times a baked sun shade (0.62-1.0); roof RGB is colour times 0.5; alpha is the lit byte |
| `terr` | Float32 33 x 33 over the tile (64 m cells): `max(1.2, terrain)` on land, `-3.5` where the compiler's `onLand()` is false |

There are no roads, water polygons or per-building attributes.

```mermaid
flowchart TD
  A["far_fx_fz.bin: pos, col, terr"] --> B["re-segment soup into buildings: read wall quads until the ring closes, then n-2 roof triangles"]
  B --> C["drop buildings whose footprint centre is inside the near block grown by 64 m"]
  C --> D["walls merged per tint bucket (24/10 quantised) into /Far/Walls/W_bucket"]
  C --> E["roofs: one mesh, ear-clipped if concave"]
  A --> F["terrain: 33 x 33 grid as indexed triangles; water: flat y = 0 quads"]
  D --> G["layer 2048 m tile-local, default prim /Far"]
  E --> G
  F --> G
```

`far_to_usd.py` re-segments the soup by its layout and raises an error if the tile is not consumed exactly. A negative-shoelace ring is flipped. Wall UVs are `u = perimeter metres / 12`, `v = y / 15.2`, the repeat of `far_windows_fw14.png` (4 bays x 4 floors, a 3 m bay and 3.8 m floor). Building heights are lowered by 0.6 m and terrain by 0.5 m. There is no instancing: each tile has its own walls, roofs, terrain and water meshes.

There is one far level. If the estimated soup plus `4096 x tiles` triangles exceeds `--max-tris` (default 8,000,000) or a layer exceeds `--max-layer-mb` (default 40), the script drops buildings under 6 m whose centre is more than 4 km from the block centre. On this data the estimate is about 2.0 M triangles and `buildingsDroppedLow` is 0 in all 45 tiles.

| Measured (`out/usd/far/far.json`) | Whole export | Tile `2_2` |
|---|---|---|
| tiles | 45 | 1 |
| buildings kept | 129,301 | 5,606 (all in the file) |
| triangles | 1,844,968 | 76,452 (57,090 wall, 17,314 roof, 2,048 terrain, 0 water) |
| meshes | 7,397 | 221 |
| bytes | 188,164,477 | 7,863,599 |

The 17,314 roof triangles confirm the re-segmentation: each building adds `n-2` of them.

## Textures and materials

`usd_tex.py` writes `out/usd/textures/` (477 files):

| Group | Files | Source |
|---|---|---|
| ground, curb, wall and grass maps | 15 (asphalt colour/normal/roughness, curb granite, concrete, grass, five wall materials) | `data/textures/*.jpg`, long side reduced to 1024 px, JPEG quality 88 (colour) or 90 (raw maps) |
| generated | 4 (3 sidewalk maps from 5 ft flags, `roof_detail.jpg`) | generated |
| facade atlases `fac_*` | 337 files (191 albedo variants, 73 normal, 73 roughness/metallic) | baked |
| curtain-wall atlases `gls_*` | 18 files (6 each) | baked |
| storefront atlases `sft_*` | 102 files (46 albedo, 28 normal, 28 roughness/metallic) | baked |
| other | `manifest.json` | |

USD cannot carry a procedural facade shader (wall family by building style, window fractions, sash schemes, AC units, blinds, weathering, storefronts), so `usd_tex.py` bakes representative atlases:

| Property | Value |
|---|---|
| Size | 1024 x 1024 per atlas |
| Layout | `K` bays (3-7, about 12 m of wall); rows: two ground floors, two mid floors repeated in two-floor chunks, one top floor, a 1.8 m parapet band |
| Maps per bucket | albedo (sRGB), tangent-space normal (raw), roughness/metallic (raw; R = roughness, G = metallic) |
| Variants | up to three albedo variants (weights 50/30/20 for the sash scheme) share one normal and one roughness/metallic map, because variants change dressing, glass tint and weathering, not window geometry |
| Curtain walls | a glass atlas in four families: bronze, bluegreen, silver, gold |

A material multiplies its texture by `tint / mean`, using the texture's recorded linear mean, so the average colour matches the original. Normals are remapped with scale 2 and bias -1; roughness reads the R channel. The facade material maps each wall zone (ground, mid, top, parapet) to the right storeys of the atlas.

Ground has five keys (Asphalt, Sidewalk, Curb, Grass, Terrain) with colour, roughness, repeat and optional maps. Roofs have eight membrane colours (silver, tar, gravel, pavers, EPDM, sedum, slate, copper) plus one shared weathering map. The far city uses `far_windows_fw14.png` times each wall tint.

![Before and after the facade atlas bake: flat one-tile facades versus zone atlases with normal and roughness maps](/img/conv/assets-facade-atlas.jpg)

*`out/usd/preview/facade_preview.png`, the converter's own comparison sheet (not an Omniverse render). Left: one bay and one floor repeated. Right: three atlas variants of one wall bucket with storefronts, AC units and grime.*

### glTF materials to USD

`glb_to_usd.py` converts the fleet's glTF materials as follows. Walkers take only geometry from their GLB; their materials come from the atlas layers.

| glTF input | USD output |
|---|---|
| `baseColorFactor` | `diffuseColor`; its alpha also sets `opacity` when blended |
| `baseColorTexture` (sRGB, repeat) | `UsdUVTexture` into `diffuseColor`; its alpha into `opacity` |
| `metallicFactor`, `roughnessFactor` | `metallic`, `roughness` |
| `metallicRoughnessTexture` (raw) | G into `roughness`, B into `metallic` |
| `normalTexture` (raw) | `normal` |
| `emissiveFactor` times `KHR_materials_emissive_strength` | `emissiveColor` |
| `alphaMode = BLEND` | `opacity = baseColorFactor.a` |
| material name contains "glass" | `opacity` clamped to 0.05-0.30, roughness 0.06, metallic 0 |
| `KHR_materials_specular.specularFactor < 0.5` | `useSpecularWorkflow = 1` |
| `doubleSided` | Mesh `doubleSided` |

Everything else is dropped: clearcoat, sheen, transmission, IOR, anisotropy, the dirt and snow layers, the wheel-spin shader, runtime NYPD/TLC decals.

::: warning Normal maps differ between writers
`glb_to_usd.py` connects the normal texture's raw RGB straight to `inputs:normal`. `usd_tex.py` and `peds_to_usd.py` apply the scale 2 / bias -1 remap. Fleet layers therefore depend on the renderer's normal-map convention and may show weaker or biased relief than city and walker layers. This is read from the code; no Kit render compared them.
:::

## What is lost or approximated

| Class | Kept | Lost or approximated |
|---|---|---|
| vehicles | 33 kinds, body/detail/glass/lamps/wheels, 1,587,891 triangles, 140 wheels, paint tint, lamp roles | clearcoat, dirt, snow, wheel-spin shader, decals; no brake role; glass is a plain opacity, not transmission; LOD1 for 17 kinds; 15 kinds borrow LOD0 lamp meshes; mixed wheel/body triangles stay in the body; articulated buses are one merged body with pivot metadata; livery not applied |
| walkers | 49 Rocketbox bodies, 66-joint skeleton, 39 100STYLE clips (5,033 frames), 4-influence skinning, per-body ground offsets | no CARLA bodies or `AS_*` clips (licence), no props, no garment recolour, no foot IK, no seated poses |
| trees | 21 prototypes, 10,376 instances, species and size rules, leaf cards, bark | forms present in this block only; no conifers; no seasons; card canopies; each prototype scaled to a design box |
| furniture | 26 prototypes, 18,510 instances, colour variants, 7 face textures | flat colours, no baked dirt or ambient occlusion, no night glow pools, no rooftop clutter (kinds 22-25, 40-77) |
| far city | 45 tiles, 129,301 buildings, walls/roofs/terrain/water, 12 x 15.2 m window repeat | no skyscraper crowns, no extra boxes, no `xz x 0.996` pull toward the tile corner, no optional relief, no roads, flat roof colour |
| textures | source maps, facade atlases, ground/roof/far maps, all at most 1024 px | lossy JPEG, 1024 px cap, atlases are representative bakes, normal and roughness shared per bucket, no parallax |

| Output (`du -sh`) | Size | Content |
|---|---|---|
| `out/usd/vehicles` | 227 MB | 33 layers, 1.59 M triangles; the converter recorded 121 s (`vehicles.json`, `buildSeconds`) |
| `out/usd/walkers` | 290 MB | 49 layers, clip bank `clips.npz` |
| `out/usd/trees` | 45 MB | 21 prototypes, 10,376 instances |
| `out/usd/furn` | 4.8 MB | 26 prototypes, 18,510 instances |
| `out/usd/far` | 181 MB | 45 tiles, 1.84 M triangles |
| `out/usd/textures` | 79 MB | 477 files |

![The Omniverse result at W 120th St and Amsterdam Ave, with the live fleet, walkers and trees](/img/conv/assets-om-rgb1.jpg)

*`out/showcase/rgb_1.png`, the Omniverse showcase run of 2026-12-05, view 1 ("Street level, Amsterdam northbound"): 1280 x 720, a live capture, not path traced. The box truck, parked sedans, walkers, tree rows, bike racks and signal heads are drawn from the layers on this page.*

::: warning Not measured
The facade atlases and the far city were not compared pixel by pixel with a reference render; their counts are file and prim measurements.
:::

## Where to go next

[Tile translation](/explanation/conversion/tiles) covers how a near tile becomes walls, ground and labels. [Coordinate frames and units](/explanation/conversion/coordinate-frames) covers the frames. [Actors](/explanation/conversion/actors) covers the records that drive these prototypes. [Conversion tables](/reference/conversion-tables) has the per-kind tables, [Conversion: overview](/explanation/conversion/overview) the whole pipeline, and [Export USD](/how-to/export-usd) the commands.
