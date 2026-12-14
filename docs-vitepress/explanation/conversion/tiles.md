---
title: "Conversion: tile translation"
kind: explanation
---

# Tile translation

A tile is a 512 m square file, `data/tiles/t_<tx>_<tz>.bin` (key `<tx>_<tz>`), compiled earlier by `tools/pipeline`. It already holds the decisions: building footprints, heights, floor counts, styles, roof kinds, ground triangles, road polylines and furniture placements. `tools/usd/tile_to_usd.py` reads one tile and writes one OpenUSD layer from those records; `tools/usd/city_to_usd.py` runs it for every tile and writes a master stage that payloads the layers.

```mermaid
flowchart LR
  B["data/tiles/t_2_-6.bin<br/>CTL1 file"]
  P["parse_tile()<br/>typed numpy sections"]
  BL["Builder.building()<br/>walls, roofs, clutter"]
  RD["Builder.road()"]
  GR["add_terrain_mesh()<br/>add_soup_mesh()"]
  L["out/usd/city/2_-6.usda<br/>defaultPrim /Tile"]
  M["out/usd/city/city.usda<br/>/World/Tiles/T2_n6"]
  S["label_semantics.py<br/>writes SemanticsAPI"]
  B --> P
  P --> BL --> L
  P --> RD --> L
  P --> GR --> L
  L -- "payload" --> M
  S -- "edits layers" --> L
```

## The tile file

The file starts with the bytes `1LTC` (the little-endian u32 `0x43544C31`), a `u32` header length `h`, the UTF-8 JSON header, zero padding to a 4-byte boundary, then the sections. Everything is little-endian and nothing is compressed. `parse_tile` computes

```
base = 8 + h + ((4 - ((8 + h) % 4)) % 4)
```

and reads each section as a numpy array of its declared type at `base + offset`. The header holds `v`, `tx`, `tz`, `origin` (the tile's minimum corner: `[1024, -3072]` for tile `2_-6`, covering x 1024 to 1536 and z -3072 to -2560), `names[]` (road names, copied to the road prims as `roadName`), `nodes` (the road graph for the simulation, not converted), `res` (the terrain grid resolution), `sections[]` (`name`, `type`, `offset`, `length`, `bytes`) and, in 553 of the 3,532 tiles, `railCuts` (not read by the converter).

Sections of tile `2_-6` (21 sections, 1,551,624 bytes):

| Section | Type, count | Record | Becomes |
|---|---|---|---|
| `bldg` | 254 records | 44 bytes: table below | `Buildings/B####` walls, roofs, clutter |
| `bldgXZ` | float32, 4,958 | `(x, z)` pairs, tile-local metres | footprint rings, indexed by `start`/`len` |
| `bholes` | 15 records | 12 bytes: `b` u32, `start` u32, `len` u16, `flags` u8, `area4` u8 | courtyard rings of building `b` |
| `roads` | 61 records | 24 bytes: `start`, `len`, `rclass`, `oneway`, `width`, `lanes`, `park`, `level`, `speed`, `nameIdx`, `mouthA`, `mouthB`, `segId` | `Roads/R####` |
| `roadVerts` | float32, 810 | `(x, y, z)` triples | road polylines |
| `furn` | 1,510 records | 20 bytes: kind u8, 3 parameter bytes, `x, y, z, rot` f32 | `Furniture` instancers (off in the checked-in export) |
| `terrain` | float32, 16,641 | `(res+1)²` heights | `Ground/Terrain` |
| `asphalt`, `sidewalk`, `curb`, `paintW`, `paintY`, `grass` | float32 | 9 floats per triangle | `Ground/<name>` meshes |
| `paintG`, `grassU`, `busred` | empty here | | skipped |
| `gutter`, `path`, `brick`, `warn`, `warnIron` | float32 soups | 9 floats per triangle | skipped, listed in `skippedSections` |

(`bholes` count: 180 bytes / 12 = 15.) The 44-byte building record:

| Offset | Field | Type | Offset | Field | Type |
|---|---|---|---|---|---|
| 0 | `start` | u32 | 21 | `roofKind` | u8 |
| 4 | `len` | u16 | 22 | `flags` | u8 |
| 6 | `landmarkId` | i16 | 23 | `lit` | u8 |
| 8 | `baseY` | f32 | 24 | `floorH` | f32 |
| 12 | `height` | f32 | 28 | `winW` | f32 |
| 16 | `floors` | u8 | 32 | `storeH` | f32 |
| 17 | `style` | u8 | 36 | `blind` | u32 |
| 18, 19, 20 | `r`, `g`, `b` | u8 | 40 | `area` | u16 |
| | | | 42, 43 | `colorVar`, `frontIdx` | u8 |

The `res` value is 128 in 12 of the 24 tiles of the block and 32 in the other 12; across all 3,532 near tiles it is 128 in 58 and 32 in 3,474.

## From tiles to the master stage

`city_to_usd.py` loops over the tiles in the radius, calls `tile_to_usd.build` for each, and writes `city.usda`. Each tile layer has the default prim `/Tile` with no transform. The master has one prim per tile, `/World/Tiles/T<tx>_<tz>`, carrying exactly one `xformOp:translate` (the tile origin) and a payload of the layer. A negative component is written with an `n` prefix, because USD identifiers cannot contain `-`: tile `2_-6` is `/World/Tiles/T2_n6`. Because the origin is applied only by the master, it cannot be applied twice. After writing, the script reopens the master with `LoadNone`, loads every payload and checks the origins, the bounding box, the shared edges of neighbouring tiles, and that every `UsdUVTexture` input resolves to a file (`verify_textures`).

```mermaid
flowchart TD
  W["/World/Tiles/T2_n6<br/>translate (1024, 0, -3072), payload ./2_-6.usda"]
  T["/Tile (identity)"]
  W --> T
  T --> B["Buildings: B####, B####_Store, Roof_membrane"]
  T --> R["Roads: R####"]
  T --> G["Ground: Asphalt, Sidewalk, Curb, PaintWhite, PaintYellow, Grass, Terrain"]
  T --> C["RoofClutter: I_class (PointInstancer)"]
  T --> PR["_Prototypes: P_class"]
  T --> LK["Looks: materials"]
  T --> F["Furniture (empty in this export)"]
```

![The source records and the prim tree they become](/diagrams/conv-tiles-prims.svg)

*Tile `2_-6`: what the converter walks on the left, the tree it writes on the right. The 4,060 rooftop items become seven PointInstancers, not 4,060 prims. The `Trees` and `Furniture` overlays are added by `trees_to_usd.py`, `furniture_to_usd.py` and `compose_scene.py`, not by the tile converter.*

![Kit roof-level capture over the block](/img/conv/tiles-omni-roof.jpg)

*A Kit GUI capture from roof height (older export): flat roofs with parapet and coping, the window grid and the road paint. The roofs look empty of plant in this capture; the current tile layers carry the rooftop PointInstancers described below.*

## Buildings

### Footprint to triangles

A building record gives `start` and `len` into `bldgXZ`. The converter reads the outer ring and appends every courtyard ring of `bholes` whose `b` is this building. `clean_ring` drops consecutive duplicates and a closing duplicate, rejects rings with fewer than 3 points or near-zero area, and reverses a ring with the wrong sign.

| Footprint | Method | Function |
|---|---|---|
| no courtyard | ear clipping | `earclip` |
| with courtyards | vertical slabs: the x of every edge is a slab boundary, the active edges are sorted at each slab side and paired by even-odd parity into trapezoids; exact in area and watertight | `scanline_triangulate` |

Triangles below `1e-7 m²` are dropped. Unbuildable records are counted in `unbuildable`; the 24 tiles have none. In `(x, z)` with a positive ring the triangle normal points to -Y, so the roof deck is emitted as `(a, c, b)` and the base slab as `(a, b, c)`.

### Walls

One mesh per building, `B####`, from `baseY` to `wall_top`. A flat roof with a parapet lifts `wall_top` to `top + parapetH`. When the record has the storefront flag (`flags & 8`) and `storeH > 1 m`, the ground band is a second mesh `B####_Store` from `baseY` to `min(wall_top, baseY + storeH)`, because it uses a different atlas. Each ring edge becomes one quad per vertical zone:

```
hf    = min(top, wall_top) - (baseY + storeH)
nfl   = max(1, round(hf / floorH))
f     = hf / nfl
ground zone: min(2, nfl-1) floors at v 0 .. g*floor_v
mid zone:    the shaft in 2-floor chunks, starting at the building's floor phase
top zone:    the last floor at v_top .. v_top + floor_v
parapet:     v from max(v_par, 1 - height/Hm) to 1
```

The facade atlas (`usd_tex.facade_layout`) is `K` bays wide and 6 rows tall: 2 ground floors, 2 mid floors (a repeating chunk), 1 top floor and a 1.8 m parapet band, with `K = clamp(round(12 / bay_w), 3, 7)`. The wall's floor count is `round(hf / floorH)` and every floor is stretched to fit, so a record of 3 floors over 9 m gets three equal bands even if the texture floor is 3.6 m.

Per ring edge: the bay count is `max(1, round(perimeter / winW))` and the bay width is `perimeter / bays`, so one atlas bay is one real bay and no window is cut by a corner. The u coordinate is

```
u = -(s / bay_w + phase_u) / K
```

with `s` the metres along the ring and `phase_u` a per-building integer. The minus sign keeps the tangent frame from mirroring the normal map. `v` comes from the zone list, so the texture clamps in v. Party-wall edges (bits of `blind`) sample the atlas's plain strip at constant `u = 0.03 / K`: masonry and weathering without windows, on the same mesh and material. Storefronts use a 6-bay atlas, their own phase and two colour variants.

A hash of the tile seed (`crc32(key) % 100003`) and the building index picks the facade variant (weights 0.5, 0.3, 0.2), the bay phase and the mid-floor phase. Curtain walls (styles 3 and 11) ignore the tint and pick one of `usd_tex.GLASS_FAMILIES` from `colorVar`.

![How wall zones, ground UVs and the street grid are laid out](/diagrams/conv-tiles-uv.svg)

*Walls use zones, not repeating floors, so the ground grime always lands on the bottom two floors and the parapet band at the coping. Ground and roof UVs are a planar map of world metres with v negated; the sidewalk map is rotated onto the Manhattan street grid. "Rules carried from the client" in the picture means the removed browser facade shader; the rules themselves are `usd_tex.py` and `tile_to_usd.py`.*

### Roofs

| Roof | Condition | Geometry |
|---|---|---|
| Flat | the default | roof deck; membrane from `roofKind & 128` = `sedum`, otherwise `fac8_membrane` from `colorVar` and style; id 0 draws from 34 % silver, 28 % tar, 23 % gravel, 15 % grey EPDM; result is one of `silver`, `tar`, `gravel`, `pavers`, `epdm`, `sedum` |
| Pitched | `roofKind` shape 1, 2 or 3, no courtyard, footprint fills more than 78 % of its oriented bounding box | oriented box shrunk to 90 %, ridge on the long axis, two quads and two triangular hips; shape 2 copper, shapes 1 and 3 slate; rise `min(9 or 6 m, max(1.8, min(w, d) * 0.3 or 0.5))` |
| Mansard | styles 1, 4, 5, 8; height 14 to 46 m; shape 0; rectangularity above 0.62; convex ring; chance 10 % for style 5, 19 % otherwise | deck inset to 80 % of the centroid, walls stop 2.3 m below the top, one sloped quad per ring edge |

A flat roof taller than 3.2 m and larger than 26 m² gets a parapet. Its height comes from `parapet_height`: 0.95 to 1.67 m for a tall walk-up (height over 11 m, styles 0, 1, 4, 5, 6), 0.62 to 1.14 m otherwise, 1.15 to 1.75 m for style 13; thickness is 0.26 to 0.42 m. The coping is a 0.09 m band, 45 mm proud of the wall, with an outer face and an up-facing top, using the roof membrane material. A building with the cornice flag (`flags & 2`) or styles 1, 4, 8, 9, taller than 6 m, and not pitched or mansard, also gets a cornice just under the roof on its non-party edges: 0.46 m tall and 0.26 m proud (0.62 and 0.36 for styles 4, 8, 9), merged into the wall mesh.

Roofs and base slabs of all buildings go into one accumulator per membrane (`_add_roof`, `flush_roofs`) and are written as one mesh per membrane, `Buildings/Roof_<membrane>`, with a per-face primvar `valdrada:buildingId` that points a roof hit back to `/Tile/Buildings/B<idx>`. Roof UVs are planar world metres at 4.55 m: `u = (x + ox) / 4.55`, `v = -(z + oz) / 4.55`, so the texture continues across touching roofs. Tile `2_-6` has 6 membranes, so its 254 buildings give 6 roof meshes and 6 roof materials.

### Rooftop clutter

A building that is not pitched or mansard, has no courtyard and is taller than 4 m gets a rooftop programme from `_roof_clutter` (densities from `sim/city/roofEngine.js`):

| Class | Count per building | Edge margin |
|---|---|---|
| Bulkhead | 1 if area > 40 m² | 1.15 s + 0.35 m (`s` is a random scale 0.90 to 1.14) |
| Tank | 1 if `roofKind` bit 5 (`(roofKind >> 5) & 1`) or the pre-war plumbing rule, area > 120 m² and oriented-box minimum > 6 m | 2.7 s |
| AC, packaged | commercial styles: `served/760`, 1 to 9; otherwise 1 on roofs from 1972 with area > 320 m² | 2.3 m |
| AC, split | `served/380 × era × 0.34` (commercial) or `× 1`, at most 46, at most 5 when area < 185 m² | 1.15 m |
| Vent | `area × min(floors, 8) / 260 × 1.4`, 2 to 26 | 0.8 m |
| Chimney | pre-1946 and area > 80 m²: 1, plus a second with 35 % | 0.85 m |
| Skylight | styles 7 and 13: 2 or 3; otherwise 1 with an 8 % hash | 1.1 m |
| Solar | `(roofKind >> 6) & 1`: a grid of up to 3 × 3 panels on the oriented box | 1.0 m |

(`served = area × min(floors, 14)`.) Positions come from rejection sampling inside the ring, with the edge margin and an occupancy list so classes do not overlap, seeded by `(building index, colorVar, roofKind)`: the same tile always gives the same roof. Each class is one PointInstancer, `/Tile/RoofClutter/I_<class>`, over one shared prototype `/Tile/_Prototypes/P_<class>`. The prototypes are `def`, not `class`, because RTX does not draw instances of an abstract prototype (spike S2). Tile `2_-6` has 1,885 AC, 1,616 vent, 234 bulkhead, 240 chimney, 33 tank, 33 solar and 19 skylight instances.

## Ground

The `terrain` section is a `(res+1)²` height grid. `add_terrain_mesh` puts point `(i, j)` at `(x_i, g[j,i], x_j)` and triangulates each cell as `(a, d, c)`, `(a, c, b)` with no authored normals. A grid of the wrong size falls back to a flat quad 2 cm below the lowest height (`groundMode = "flat-quad fallback ..."`); all 24 checked-in tiles are grids (12 × `129x129`, 12 × `33x33`).

Six triangle soups follow (9 floats per triangle, tile-local metres, absolute y):

| Section | Prim | Texture | Metres per repeat |
|---|---|---|---|
| `asphalt` | `Ground/Asphalt` | colour, normal, roughness | 6.25 |
| `sidewalk` | `Ground/Sidewalk` | generated 4 × 4 five-foot flags | 6.096 |
| `curb` | `Ground/Curb` | granite colour, normal, roughness | 2.941 |
| `paintW` | `Ground/PaintWhite` | flat colour | none |
| `paintY` | `Ground/PaintYellow` | flat colour | none |
| `grass` | `Ground/Grass` | colour, normal | 4.545 |

`add_soup_mesh` welds the points at 4 decimals (0.1 mm), keeps the stored winding, authors no normals, and writes per-triangle `faceVarying` UVs from the planar world-metre map. The curb switches to an along-face/height projection on near-vertical triangles so its texels do not smear; the sidewalk rotates the map onto the Manhattan grid (`MG_A`, `MG_B`) so flags and joints follow the streets.

Roads are not part of the asphalt soup. Each road record is its own ribbon `Roads/R####`: the polyline is offset by half the width on each side, lifted 2 cm, and meshed as quads with a +Y normal and planar asphalt UVs (`Builder.road`). The prim carries `rclass`, `oneway`, `lanes`, `width`, `segId`, `roadName` and `level`. `mouthA` and `mouthB` are read but not written to the prim.

## Furniture, trees and overlays

`Builder.furniture` groups the `furn` records by kind, builds one primitive prototype per kind (`cube`, `cylinder` or `cone` sized by `FURN_PROTO`, as `class` prims) and writes one PointInstancer per kind, `Furniture/K##_<Name>`, with positions and a yaw quaternion. A hydrant is a cylinder, a scaffold a box, a tree a 4 × 6 m cylinder. The checked-in export was built with `--no-furniture` (`furniture = 0` in every tile layer; tile `2_-6` omits its 1,510 records), and `furniture_to_usd.py` and `trees_to_usd.py` write real models that `compose_scene.py` references under the same tile prim. A tile layer is therefore the static shell: buildings, ground, roads and roof clutter.

## Materials, attributes and labels

Materials live under the tile's `Looks` scope; the name encodes the bucket:

```
W_<family>_<win_b x10>_<floor_b x10>_v<variant>_y<luma>[pm]<cb>[pm]<cr>   wall
W_glass_<win_b x10>_<floor_b x10>_<glass family>                          curtain wall
S_<family>_<win_b x10>_<store_b x10>_v<variant>_y<luma>[pm]<cb>[pm]<cr>   storefront
R_<membrane>   G_<ground label>   C_<hex>   PaintWhite   PaintYellow
```

The tint bucket quantises luma in steps of 24 and Cb and Cr in steps of 10 sRGB units; quantising R, G and B independently moved pale tan walls to olive or mauve. A wall material (`usd_tex.facade_material`) is a `UsdPreviewSurface` with a `UsdPrimvarReader_float2` reading `st`, a `UsdUVTexture` albedo whose scale is the tint divided by the atlas's mean colour, a raw normal map (scale 2, bias -1) and a raw map whose `r` is roughness and `g` metallic. Walls repeat in u and clamp in v. Curtain walls use the specular workflow with the glass family's F0. Ground and roof materials follow the same pattern.

Textures are referenced as `../textures/<file>.jpg`, one folder for all tiles. Source JPEGs are downscaled to at most 1024 px and re-encoded at quality 88 (sRGB) or 90 (raw); Kit 106.5 reads JPEG and PNG but not KTX2. `out/usd/textures` holds 477 files, 79 MB. 

| Written by | On | Attributes |
|---|---|---|
| `tile_to_usd.py` | each wall or storefront prim | `buildingId`, `floors`, `style`, `roofKind`, `roofMembrane`, `flags`, `landmarkId`, `frontIdx`, `area`, `baseY`, `height`, `courtyards`, `wallFamily`, `floorH`, `winW`, `storeH`, `parapetH`, `facadeVariant`, `atlasPhase` |
| `tile_to_usd.py`, from the building sidecar `data/data/buildings_meta/` | the same prims | `valdrada:name`, `valdrada:bldgclass`, `valdrada:use`, `valdrada:bin`, `valdrada:bbl` |
| `tile_to_usd.py` | instancers | `clutterClass` or `furnitureKind`, and `instanceCount` |
| `label_semantics.py`, run afterwards | buildings, roads, ground, roofs, clutter and their prototypes | `SemanticsAPI:Semantics`, plus a second `Roof` instance on roofs |

The tile layers contain no GeomSubsets and no native instances: no prim is `instanceable`. Repeated geometry is carried by PointInstancer prototypes, and by layer references for trees and furniture. The meshes are one per building wall, one per storefront, one per roof membrane, one per road record and one per ground section, so a tile with 254 buildings and 61 roads has 364 meshes and the prim count is mostly materials and shaders.

## Counts

Tile `2_-6` (from the layer's `customLayerData`):

| Measure | Value |
|---|---:|
| buildings / storefront bands | 254 / 37 |
| roads | 61 |
| building triangles | 47,858 |
| road triangles | 418 |
| ground soup triangles | 34,532 |
| terrain triangles | 32,768 |
| total triangles | 115,576 |
| roof meshes | 6 |
| rooftop instances | 4,060 in 7 classes |
| materials | 222 |
| meshes / with `st` | 364 / 362 |
| layer size | 12.85 MB |
| prims in the composed stage | 2,485 |

| Layer | Prims | Triangles |
|---|---:|---:|
| `Ground/Asphalt` | 1 | 2,087 |
| `Ground/Sidewalk` | 1 | 5,806 |
| `Ground/Curb` | 1 | 1,312 |
| `Ground/PaintWhite` | 1 | 6,981 |
| `Ground/PaintYellow` | 1 | 500 |
| `Ground/Grass` | 1 | 17,846 |
| `Ground/Terrain` | 1 | 32,768 |
| `Roads/R####` | 61 | 418 |
| `Buildings/B####` and `_Store` | 291 | 47,858 (roofs included) |
| `RoofClutter/I_<class>` | 7 instancers | 4,060 instances |
| `Looks` | 222 materials | |

The 24 tiles together: 5,845 buildings, 1,428 roads, 2,234,242 triangles, 270.9 MB of layers, 4,808 materials (per tile, not shared). `city_to_usd.py` prints a warning when a tile layer alone holds 4,000 prims or more (`PRIM_BUDGET`); it counts only the tile layer's own prims. The composed census counts more per tile because it adds trees and furniture (`4_-8`: 4,196 descendants), so the two numbers are not comparable. The totals of the composed scene are in the [overview](/explanation/conversion/overview).

### The whole-city export

`tools/usd/city_full_to_usd.py` runs the same translation for every tile into `out/usd_full/`: 3,532 near tiles and 261 far tiles. Packaging differs: layers are binary `.usdc`, each near tile has one payload that composes the city layer, trees and street furniture (plus a `_night` composite with night emission), static scenery is labelled by class only, and each 2,048 m far tile is written whole and split into 512 m cells (4,176, listed in `far_cells.json`) so a far cell can be hidden exactly while its near tile is loaded. The 149 district stages of 10 to 36 tiles are in `districts.json`. See [Get the whole-city USD export](/how-to/get-the-whole-city-usd) and [How the whole city loads in Omniverse](/explanation/omniverse-streaming).

## What the translation leaves out

| Left out | Detail |
|---|---|
| Source sections | `gutter` (3,498 triangles in `2_-6`), `path` (464), `brick` (600), `warn` (152), `warnIron` (102) are plain soups outside the six converted; `paintG`, `grassU`, `busred` are empty there; `apron`, `rsteel`, `rbal`, `rtop`, `rtopA`, `rwall` occur in 922 to 1,146 tiles. The bus-lane tint, gutter strip, park paths, brick plazas and warning pads are therefore absent; the exporter lists them in `skippedSections` |
| Marking classes | white paint is one mesh labelled `road_marking`, yellow paint `lane_marking_yellow`; there is no crosswalk, stop-bar or lane-line class |
| Window geometry | a window is a normal-mapped reveal in the atlas, with no interior and no opening; the tile layer has no emission. `night_windows.py` adds a separate emissive-window overlay |
| Weathering | the street-grime gradient is squeezed onto the bottom two floors; roof stains are baked at atlas strength |
| Floor count | `round(height / floorH)` floors are stretched to the wall; a record whose height and floor count disagree loses the disagreement |
| Parapets | the facade is lifted; there is no inner skin; courtyards are cut through roof and floor and get no rooftop plant |
| Roof shapes | the pitched hip is fitted to an oriented box at 90 % with a rise clamp; mansards only on convex rings; dormers, multiple ridges and non-convex plans are not drawn |
| Clutter shapes | one low-poly prototype per class per tile (a water tank is a leg cylinder, a brace box, a body and a cap) |
| Level of detail | one resolution per tile; the terrain grid is 128 or 32 intervals depending on the tile, not on the camera. Far geometry is the separate far-tile exporter |
| Water, rail cuts, steel | no water in tile layers (the far exporter writes it), `railCuts` is not cut into the terrain, and the `rsteel`/`rtop`/`rwall`/`apron` sections are skipped |

::: warning What this page could not verify
The rooftop instance counts are read from the checked-in layer's `instanceCount` attributes, not re-counted after a fresh export. The statement that no checked-in tile uses the flat-quad terrain fallback is checked on the 24 layers (`groundMode`), not on every tile. The checked-in layers were exported before the building-sidecar attributes were added; a fresh export carries them. The per-window dressing probabilities are those of `tile_to_usd.py` and `usd_tex.py`; they were not re-derived independently.
:::
