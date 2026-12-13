---
title: "Conversion: tile translation"
kind: explanation
---

# Tile translation

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

A tile is the unit the browser streams and the cell bake packages: 512 m square, keyed `<tx>_<tz>`, containing 4 x 4
cells of 128 m. The browser assembles one from its binary at stream-in; Unreal's city build bakes the cells once into
kit instances; our exporter
(`tools/usd/tile_to_usd.py`) turns one binary into one OpenUSD layer. This page follows that last translation record by
record, and says where it deliberately stops.

The tile is a rendering product already. It is not an OSM extract with a renderer attached: the compiler has decided
building footprints, floor counts, styles, roof kinds, ground triangles, road ribbons and furniture placements. The
converter's job is to re-express those decisions in USD prims and UsdPreviewSurface materials, not to re-derive them.

## The container

![CTL1 layout, the 44-byte building record, other records and the section table](/diagrams/conv-tiles-source.svg)

*What to notice: the header is JSON, but every section is a raw typed array with a fixed stride. The 44-byte building
record indexes a separate vertex array; it never stores geometry inline. The section table is tile 2_-6's actual
header: 21 sections, 1,551,624 bytes, and eight of them are absent, empty or outside the converter's six ground
soups.*

The file starts with the four bytes `1LTC` — the little-endian encoding of the u32 `0x43544C31` — then a `u32` header
length, the UTF-8
JSON header, zero padding to a 4-byte boundary, then the sections. Each section's metadata records `name`, `type`
(one of `Float32Array`, `Uint8Array`, `Uint32Array`, `Int16Array`, `Uint16Array`), `offset`, `length` and `bytes`.
The reader computes

```
base = 8 + headerLen + ((4 - ((8 + headerLen) % 4)) % 4)
```

and views the buffer at `base + offset` with the matching numpy dtype (`tile_to_usd.parse_tile`, line 197). No section
is compressed and no endianness flag exists: the format is little-endian by construction.

The header carries `v: 1`, `tx`, `tz`, `origin: [x0, z0]`, `names[]`, `nodes` and `res` (the terrain grid resolution),
plus optional `railCuts`. `names` becomes the road prims' `roadName`; `nodes` is the road graph for the simulation and
is not converted to USD. The origin is the tile's minimum corner: tile `2_-6` is `(1024, -3072)`, covering x
1024..1536 and z -3072..-2560.

## The two consumers

Unreal does **not** parse the `.bin` at run time. `tools/ue/city_build.py` enumerates the 4 x 4 cells of every tile in
the manifest (`city_build.py:42-55`), bakes each cell through the simulation's assembly into the shared cell cache, imports
the kit meshes and materials once, and writes a `.vcel` table for each cell's kit instances. At run time `AValdradaCell::Build` reads that
table and calls `AddInstances` with a matrix per instance (`ValdradaCell.cpp:14-16, 57-111`); the twelve floats are the
three scaled basis rows and the location, in Unreal axes and centimetres. `ValdradaStreaming.cpp:2-9` describes the cut:
block levels for the near city, far levels beyond. The cells are the same 128 m squares the tile holds; the tile's own
record layout is consumed offline, by the bake.

Our path consumes the tile directly. `city_to_usd.py` loops the radius, calls `tile_to_usd.build` per tile, and writes
one text layer per tile plus a master that payloads each layer. The tile layer's default prim is `/Tile` with **no**
transform; the master's `/World/Tiles/T<tx>_<tz>` prim carries exactly one `xformOp:translate` (the origin) and the payload.
That is the one rule that keeps the origin from composing twice (`city_to_usd.py:57-105`; `tile_to_usd.py:1848-1860`).

![The source records and the prim tree they become](/diagrams/conv-tiles-prims.svg)

*What to notice: the left column counts what the converter walks; the right column is the tree it writes. Buildings are
one mesh each, roofs merge by membrane, and the 4,060 rooftop items become seven PointInstancers, not 4,060 prims. The
overlay `Trees` and `Furniture` groups are references added by `compose_scene.py`, not by the tile converter.*

![UE5 render under the Riverside Drive viaduct](/img/conv/tiles-ue5-viaduct.jpg)

*What UE5 makes of the same compiled city, source `docs-vitepress/assets/guide/unreal_frame.jpg` — a Movie Render Queue take of
`t7ArchSoffit` (described in [Rendering clients and the alternatives](/explanation/rendering-clients)). It is a
different place from the junction, so compare construction rather than view: repeated structural bays, a brick wall on
the left with a glass curtain wall on the right, and the fleet drawn from the same GLBs. Notice how much of the image
is built from a few shared kit parts and instanced repetitions.*

![Kit roof-level capture over the block](/img/conv/tiles-omni-roof.jpg)

*The Omniverse result from roof height, source `/media/ubuntu_data/self-project/omniverse/new_CamRoof.png` (a Kit GUI
capture). Notice the flat roofs with parapet and coping, the regular window grid and the road paint visible between the
buildings. In this capture the roofs read empty of plant; the current tile layers do carry the rooftop PointInstancers
listed above, so treat this as a capture-age difference, not as evidence that the exporter omits them.*

## Buildings

### Footprint to triangles

Each building record gives a `start` and `len` into `bldgXZ`, a flat array of tile-local `(x, z)` pairs. The converter
reads the outer ring, then appends every courtyard ring whose `bholes` record names this building. Rings are cleaned
first: consecutive duplicates are dropped, a closing duplicate is removed, fewer than three points or near-zero area is
rejected, and the ring is reversed if its signed area has the wrong sign (`clean_ring`, line 225).

A footprint without courtyards is ear-clipped (`earclip`, line 282). A footprint with courtyards is triangulated by a
vertical-slab decomposition (`scanline_triangulate`, line 347): the x coordinates of every edge become slab boundaries,
the active edges are sorted at each slab side, and even-odd parity pairs them into trapezoids. The comment explains why:
a bridge slit for an ear-clipper is fragile on two-hole footprints, while the slab method is exact in area and always
watertight. Both paths drop triangles below `1e-7 m²`; unbuildable records are counted and reported, and in the 24-tile
set there are none.

The triangulation is in `(x, z)` with a positive ring. As the coordinate page explains, that order gives a **-Y**
normal, so the roof deck is emitted as `(a, c, b)` and the base slab as `(a, b, c)`. Wall faces are separate quads, so
the triangulation's winding only matters for floors and ceilings.

### Walls, storefronts and the parapet

The wall mesh is one prim per building, `B####`. Its vertical extent is `baseY` to `wall_top`; a flat roof with a
parapet lifts the wall to `top + parapetH`, so the parapet is the facade continued upward rather than a second skin.
Each ring edge becomes one quad per vertical zone. A storefront band, when the record has `BF.STOREFRONT` and a
`storeH > 1 m`, is a second prim `B####_Store` from `baseY` to `min(wall_top, baseY + storeH)`. The storefront is
separate because it needs a different atlas (`tile_to_usd.py:1384-1410`).

The vertical zones are the core of the facade system:

```
hf    = min(top, wall_top) - (baseY + storeH)
nfl   = max(1, round(hf / floorH))
f     = hf / nfl
ground zone: min(2, nfl-1) floors at v 0 .. g*floor_v
mid zone:    the shaft in 2-floor chunks, starting at the building's floor phase
top zone:    the last floor at v_top .. v_top+floor_v
parapet:     v from max(v_par, 1 - height/Hm) to 1
```

The atlas is `K` bays wide and six rows tall: two ground floors, two mid floors (a repeating chunk), one top floor and
a 1.8 m parapet band (`usd_tex.facade_layout`, line 565). `K = clamp(round(12 / bay_w), 3, 7)`. The wall's floor count
is `round(hf / floorH)` and every floor is stretched to fit, so a building whose record says 3 floors over 9 m maps
three equal bands even if the texture floor is 3.6 m. This is a deliberate equalisation: the client draws one floor per
`floorH`, but the record's height is the authority, and stretching avoids a gap at the roofline.

Faces are split per ring edge. The bay count is `max(1, round(perimeter / winW))` and the actual bay width is
`perimeter / bays`, so **one atlas bay is one real bay** and no window is cut by a corner (`tile_to_usd.py:1482-1500`).
The u coordinate is

```
u = -(s / bay_w + phase_u) / K
```

where `s` is metres along the ring and `phase_u` is a per-building integer offset. The minus sign is the tangent-frame
fix from the coordinate page. The `v` span of a face comes from the zone list, not from its height, so a wall is one
quad per zone per edge and the texture clamps in v. The blind bitmask marks party-wall edges; those sample the atlas's
plain strip at a constant `u = 0.03 / K`, with masonry and weathering but no windows, and cost no extra mesh or
material. Storefronts use a six-bay atlas, their own phase, and two colour variants.

Each building also gets a facade variant from a hash of the tile CRC and building index: three atlas variants weighted
0.5/0.3/0.2 like the client's sash split, plus a bay phase and a mid-floor phase. A curtain wall (styles 3 and 11) does
not use the tint at all; it picks one of the client's four reflectivity families from `colorVar`
(`tile_to_usd.py:1213`; `usd_tex.GLASS_FAMILIES`).

### Roofs

The roof decision is the most branchy part of the converter, and it follows the client's roof engine rather than the
record's `roofKind` alone:

- **Flat roofs** take the client's membrane system. `roofKind` bit 7 (128) means a planted roof (`sedum`). Otherwise
  `fac8Membrane` re-rolls the membrane from `colorVar` and the style, and id 0 ("hash mix") reaches the shader's own
  lottery: 34 % silver, 28 % tar, 23 % gravel, 15 % grey EPDM. The result is one of `silver`, `tar`, `gravel`, `pavers`,
  `epdm`, `sedum`.
- **Pitched roofs** are `roofKind` shape 1, 2 or 3 on a footprint without courtyards whose area fills more than 78 %
  of its minimum-area oriented bounding box. Shape 2 is copper, shapes 1 and 3 are slate, and the rise is
  `min(9 or 6 m, max(1.8, min(w, d) * 0.3 or 0.5))` over an OBB shrunk to 90 %. A ridge runs along the long axis with
  two quads and two triangular hips.
- **Mansards** are the one non-flat pre-war mid-block roof: styles 1/4/5/8, height 14–46 m, shape 0, rectangularity
  above 0.62, and only on convex rings. The chance is 10 % for style 5 and 19 % otherwise. The deck is inset to 80 %
  of the centroid, the walls stop 2.3 m below the top, and one sloped quad per ring edge closes the gap.

![How wall zones, ground UVs and the street grid are laid out](/diagrams/conv-tiles-uv.svg)

*What to notice: the wall's v axis is divided into semantic zones, not floors of a repeating tile, so the ground grime
always lands on the bottom two floors and the parapet band always lands at the coping. The ground's uv is a planar
slice of world metres, with v negated; the sidewalk rotates that map onto the Manhattan grid.*

A flat roof (not pitched and not mansard) gets a parapet when the building is taller than 3.2 m and larger than
26 m². The height is the
client's `fac8Parapet` recipe: tall walk-ups 0.95–1.67 m, others 0.62–1.14 m, big-box 1.15–1.75 m; thickness is
0.26–0.42 m. The coping is a 0.09 m band standing 45 mm proud, with an outer face and an up-facing top, sharing the roof
membrane material so it costs no extra material. Buildings with the cornice flag (value 2, i.e. bit 1) or styles 1/4/8/9 and height
above 6 m also get a projecting cornice band just under the roof: 0.46 m tall and 0.26 m proud for masonry, 0.62 m and
0.36 m for stone/deco. It is merged into the wall mesh; its face samples the top of the parapet band.

Every building's roof and base slab are appended to a **per-tile, per-membrane accumulator**, then flushed as one mesh
per membrane (`_add_roof`, `flush_roofs`, lines 964-1000). Roof UVs are planar world metres at `ROOF["tile"] = 4.55 m`:
`u = (x + ox) / 4.55`, `v = -(z + oz) / 4.55`, with the face normals authored. Because the map is world-anchored, the
merged mesh of 254 buildings keeps one continuous texture across roofs that touch. In tile `2_-6` six membranes are
present, so 254 buildings become six roof meshes. This is where the prim budget goes: one material per membrane per tile instead of one per
building, leaving the budget for the facade materials' normal and roughness nodes.

### Rooftop clutter

Flat roofs without courtyards and above 4 m get a deterministic rooftop programme from
`sim/city/roofEngine.js` densities (`_roof_clutter`, line 1635):

| Class | Count rule (per building) | Placed at |
|---|---|---|
| Bulkhead | one if area > 40 m² | margin 1.15 s + 0.35 m |
| Tank | record bit 5 or the pre-war plumbing rule; area > 120 m² and OBB min > 6 m | margin 2.7 s |
| AC (packaged) | commercial: `served/760`, 1–9; else one on post-1972 roofs > 320 m² | margin 2.3 m |
| AC (split) | `served/380 × era × 0.34` on commercial, max 46, max 5 on small roofs | margin 1.15 m |
| Vent | `area × min(floors,8)/260 × 1.4`, 2–26 | margin 0.8 m |
| Chimney | pre-1946 and area > 80 m², one plus 35 % | margin 0.85 m |
| Skylight | industrial/big-box or 8 % hash | 2–3 |
| Solar | `roofKind` bit 6, an OBB grid up to 3 x 3 | inside 1 m |

Placement is rejection sampling inside the ring with an edge margin and an occupancy list, seeded by
`(building index, colorVar, roofKind)`, so it is deterministic and classes do not interpenetrate. Each class becomes
one PointInstancer per tile under `/Tile/RoofClutter/I_<class>`, with shared prototypes under
`/Tile/_Prototypes/P_<class>`. The prototypes are `def`, not `class`: RTX did not draw instances of an abstract
prototype, a spike finding now encoded at line 1086. Tile `2_-6` has 1,885 AC, 1,616 vent, 234 bulkhead, 240 chimney,
33 tank, 33 solar and 19 skylight instances.

## Ground

The `terrain` section is a `(res+1)²` height grid. `res` is 128 for most tiles and 32 for steep or pier tiles, which is
why the layer metadata says `terrain-grid 129x129` or `33x33`. The converter meshes it as a regular grid:
point `(i,j)` is at `(x_i, g[j,i], x_j)`, triangles are `(a,d,c)` and `(a,c,b)`, and no normals are authored
(`add_terrain_mesh`, line 803). If the array is not exactly `(res+1)²`, it falls back to a flat quad two centimetres
below the minimum height — a path that does not occur in the checked-in 24 tiles, all of which are grids.

Six ground soups follow, each a flat array of nine floats per triangle, all in tile-local metres and absolute y:

| Section | Prim | Texture | Metres per repeat |
|---|---|---|---|
| `asphalt` | `Ground/Asphalt` | asphalt colour, normal, roughness | 6.25 (1/0.16) |
| `sidewalk` | `Ground/Sidewalk` | generated 4 x 4 five-foot flags | 6.096 |
| `curb` | `Ground/Curb` | granite colour, normal, roughness | 2.941 (1/0.34) |
| `paintW` | `Ground/PaintWhite` | flat colour | none |
| `paintY` | `Ground/PaintYellow` | flat colour | none |
| `grass` | `Ground/Grass` | grass colour, normal | 4.545 (1/0.22) |

Soups are welded on rounded four-decimal positions (0.1 mm) before being written, with the stored winding kept and no
authored normals. UVs are generated per triangle (`faceVarying`) from the planar world-metre map; the curb switches to
an along-face/height projection on near-vertical triangles so its texels do not smear into stripes; the sidewalk
rotates the map onto the Manhattan grid (`MG_A`, `MG_B`) so flags and joints run with the streets
(`add_soup_mesh`, line 841; `usd_tex.GROUND`, line 96).

Roads are not the asphalt soup: each road record keeps its own ribbon mesh `Roads/R####`. The converter walks the
record's polyline, offsets it by half the record width on each side, lifts it 2 cm, and emits quads with a +Y normal
and planar asphalt UVs (`road`, line 1706). The prim carries `rclass`, `oneway`, `lanes`, `width`, `segId`, `roadName`
and `level`. A `level` of 255 means "in a cut, below grade"; the ribbon stays where the vertices put it. The record is
24 bytes; `mouthA` and `mouthB` are read by `ROAD_DTYPE` but are not carried onto the prim, because the ribbon geometry
does not use them.

## Furniture and overlays

The `furn` section is 20 bytes per placement: kind, three parameter bytes, and `x, y, z, rot`. The converter groups by
kind, builds one shared prototype per kind (`cube`, `cylinder` or `cone` with the dimensions in `FURN_PROTO`), and
writes one PointInstancer per kind under `/Tile/Furniture/K##_<Name>` with positions and a yaw quaternion; no per-instance scale is authored. The
prototypes are `class` prims, because a PointInstancer prototype does not draw itself. This is a coarse representation:
a hydrant is a cylinder, a scaffold a box, a tree a 4 x 6 m cylinder.

In the checked-in export this path is **off**: the batch used `--no-furniture`, and a separate exporter
(`furniture_to_usd.py`) supplies real models, referenced by `compose_scene.py` as an overlay on the same tile prim.
Every tile layer reports `furniture = 0` in this run; the 10,347 prims the census counts under the tiles' `Furniture`
groups are the overlay.

The same overlay pattern is used for trees: the tile has a `Tree` kind in its furniture records, but the tree exporter
writes the real crowns and trunks. A tile layer is therefore the *static shell* — buildings, ground, roads, roof
clutter — not the whole scene.

## Looks, attributes and merging

Materials live under the tile's `Looks` scope. Their names encode the bucket they serve:

```
W_<family>_<win_b x10>_<floor_b x10>_v<variant>_y<luma>[pm]<cb>[pm]<cr>
W_glass_<win_b>_<floor_b>_<family>
S_<family>_<win_b>_<store_b>_v<variant>_<tint bucket>
R_<membrane>     G_<ground label>     C_<hex>     PaintWhite / PaintYellow
```

The tint bucket is a luma/chroma quantisation (steps of 24 and 10 sRGB units), not independent RGB steps: independent
quantisation moved pale tan walls to olive or mauve. A wall material is a `UsdPreviewSurface` with a
`UsdPrimvarReader_float2` reading `st`, a `UsdUVTexture` albedo whose `scale` is `tint / WALL_LIN`, a raw normal map
with `scale 2 / bias -1`, and a raw roughness/metallic map whose `r` drives roughness and `g` metallic. Walls repeat in
u and clamp in v. Curtain walls switch to the specular workflow with the family's F0 and tint. Ground and roofs use the
same pattern with their own mean-preserving scales (`usd_tex.facade_material`, line 1498; `textured_material`, line
1433).

All textures are referenced by relative asset path `../textures/<file>.jpg` from the tile layer, so one shared folder
serves all 24 tiles. The source JPEGs are downscaled to at most 1024 px and re-encoded at quality 88 (sRGB) or 90
(raw); Kit 106.5 reads JPEG/PNG but not KTX2, which is why the GLB path also converts its textures. The checked-in set
is 19 shared maps (15 source JPEGs plus four generated ground/roof maps) and 457 generated facade maps: 476 files,
77.4 MB. After the batch the exporter resolves every `UsdUVTexture` input against the layer that authored it and raises if
one is missing (`city_to_usd.verify_textures`).

Each wall or storefront prim carries the record's facts as custom attributes: `buildingId`, `floors`, `style`,
`roofKind`, `roofMembrane`, `flags`, `landmarkId`, `frontIdx`, `area`, `baseY`, `height`, `courtyards`, `wallFamily`,
`floorH`, `winW`, `storeH`, `parapetH`, `facadeVariant`, `atlasPhase`. Road prims carry their road fields; instancers
carry `clutterClass`/`instanceCount` or `furnitureKind`/`instanceCount`. The class labels are not in the tile writer:
`label_semantics.py` runs afterwards and writes `SemanticsAPI:Semantics` on buildings, roads, ground, roofs, clutter
and their prototypes, plus the second `Roof` instance for rooftop tooling (`label_semantics.py:246-285`).

There are **no GeomSubsets** in the tile layers and **no native instances**: not one prim is `instanceable`. Repeating
geometry is carried by PointInstancer prototypes (clutter, furniture) and by layer references (trees, furniture). The
only meshes are one per building wall, one per storefront, one per roof membrane, one per road record, and one per
ground section. That is why a tile with 254 buildings and 61 roads is only 364 counted meshes; the prim count is
dominated by materials and shaders, not geometry.

## Counts

| Measure, tile `2_-6` | Value |
|---|---:|
| buildings / storefront bands | 254 / 37 |
| roads | 61 |
| furniture records | 1,510 (omitted in this run) |
| building triangles | 47,858 |
| road triangles | 418 |
| ground soup triangles | 34,532 |
| terrain triangles | 32,768 |
| total triangles | 115,576 |
| roof meshes (membranes present) | 6 |
| rooftop instances | 4,060 in 7 classes |
| materials | 222 |
| counted meshes / with `st` | 364 / 362 |
| layer bytes | 12.85 MB |
| prims in the composed stage | 2,485 |

Per layer on `2_-6`:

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
| `Buildings/B####` + `_Store` | 291 | 47,858 |
| `Buildings/Roof_<m>` | 6 | included above |
| `RoofClutter/I_<class>` | 7 instancers | 4,060 instances, prototype geometry |
| `Looks` | 222 materials | — |

Across the 24 tiles: 5,845 buildings, 1,428 roads, 2,234,242 tile triangles, 270.9 MB of tile layers, 4,808 materials
(they are per tile and not deduplicated across tiles). The composed scene's totals are in the
[overview](/explanation/conversion/overview).

The prim budget in the batch report is 4,000 per tile. The largest tile, `4_-8`, has 4,196 prims and is reported over
budget; `2_-6` is 2,485. The budget is not enforced — it is a warning that the tile's facade material count is growing.

The same translation runs for every tile of the city in the whole-city export (`tools/usd/city_full_to_usd.py`, into
`out/usd_full/`): all 3,532 near tiles and 261 far tiles. The differences from the 24-tile export are in the packaging,
not in the translation of a tile: one payload per near tile that composes the city layer, the trees and the street
furniture (with a `_night` composite that adds the night emission), static scenery labelled by class only, and each
2,048 m far tile written whole, with nothing cut out under the near tiles, and split into 512 m cells (4,176 cells,
listed in `far_cells.json`) so that a far cell can be hidden exactly while its near tile is loaded. The 149 district stages of 10 to 36 tiles are listed in `districts.json`. The
tile counts above are for the 24-tile block; the whole-city counts and sizes are in
[Get the whole-city USD export](/how-to/get-the-whole-city-usd), and the way the tiles are loaded is in
[How the whole city loads in Omniverse](/explanation/omniverse-streaming).

## What is lost

The honest list, measured where possible:

- **Eight source sections never reach USD.** `gutter` (3,498 triangles in `2_-6`), `path` (464), `brick` (600), `warn`
  (152) and `warnIron` (102) are plain soups outside the requested six; `paintG`, `grassU` and `busred` are empty in
  this tile. The bus-lane tint, the gutter grime strip, park paths, brick plazas and detectable-warning pads are
  therefore absent. The exporter lists them in `skippedSections` instead of silently dropping them.
- **Crosswalks are not their own class.** White paint is one soup and one material; the client's per-marking classes
  (crosswalk, stop bar, lane line) are not split, so white paint is labelled `road_marking` and yellow paint `lane_marking_yellow`, with no crosswalk class.
- **Windows are baked.** A window is a normal-mapped reveal in the atlas, not an opening; there is no parallax
  interior, no lit-window emission, no per-window dressing geometry. The three atlas variants and the seeded dressing
  states approximate what the client draws per window.
- **Weathering is compressed.** The client's 14 m street-grime gradient is squeezed onto the bottom two floors; the
  distance-shaped grime and the per-building roof stains are baked at atlas strength.
- **Floors are equalised.** `round(height / floorH)` floors are stretched to the wall; a record whose height and floor
  count disagree loses the disagreement.
- **Parapets are the facade lifted.** There is no inner skin; the coping shares the roof membrane material. Courtyards
  are cut through roof and floor and get no rooftop plant.
- **Pitched and mansard roofs are approximations.** A hip is fitted to an OBB at 90 % and a rise clamp; a mansard is
  only drawn on convex rings and is inset to 80 % of the centroid. A real roof with dormers, multiple ridges or a
  non-convex plan is not reproduced.
- **Roof clutter is instanced primitives.** Each class is one low-poly prototype per tile; a water tank is one leg cylinder,
  a brace box, a body and a cap, not the client's full furniture kit. The counts and placements follow the client's
  densities, but individual silhouettes are approximations.
- **Furniture is off in this export.** The tile's furniture is a primitive per kind, and the checked-in run delegates
  it to `furniture_to_usd.py`. The tile layer's own furniture path is only a fallback.
- **No LOD.** Every tile is one resolution; the only level-of-detail machinery is in the separate far-ring exporter
  and in Unreal's cells/chunks. A tile's terrain grid is 128 or 32 intervals depending on how the compiler sampled it, not on
  the camera.
- **No water, rail cuts, aprons or structural steel.** Sections such as `rsteel`, `rtop`, `rwall`, `apron` and
  `railCuts` are read as unknown and skipped if present; the far-ring exporter owns water, and the rail cuts are not
  cut into the terrain mesh here.

The Unreal client does not lose the same things because it does not use this translation: its cell bake runs the
browser's own assembly with the dresser, keeps the kit's facade parts as instanced meshes, and therefore draws more
detail on the same tile — at the cost of a 15.46 GB table set and a 32.2 GB content install. That is a different
trade, not a better conversion of the same prims.

::: warning What this page could not verify
The rooftop instance counts are read from the checked-in tile layer's `instanceCount` attributes; they are not
re-counted after a fresh export. The claim that no tile uses the flat-quad terrain fallback is checked across the 24
layers (`groundMode`), not proved for every tile ever compiled. The client's exact per-window dressing probabilities
are reported as the exporter implements them; they were not re-derived from a browser session.
:::
