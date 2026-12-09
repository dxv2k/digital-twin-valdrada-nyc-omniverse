---
title: What we know about each building
kind: data
---

# What we know about each building

**Short answer.** The public sources hold a **name** for 84 of the block's 5,900 footprints (1.42 %; 0.21 % citywide)
and a **use class** for 5,876 of them (99.6 %). The compiled 5,845 building records keep neither in general: 13 carry a
landmark name, and the use class collapses into a facade-style byte. PLUTO knows a police station (`Y2`, 6 footprints in
the block) and a hospital (`I1`, 7 footprints), but both become style 8, `CIVIC_STONE`, and the tile, the Python API
and USD cannot tell them apart. A name or a use can be recovered by joining BIN/BBL at compile time; the tile itself
has no BIN, BBL or address to join on.

![The 44-byte building record, the raw sources it comes from, and what each consumer receives](/diagrams/data-building-record.svg)

*The raw inputs, the compiled 44-byte record and the three outputs. Look at the field list against the outputs: the
tile, the USD prim and the Python API all carry `floors`, `style`, height and `landmarkId`; none carries a name, an
address, a BIN, a BBL or a PLUTO building class. The raw fields and the counts are measured in
`out/spikes/building_metadata/REPORT.md` against the live sources on 2026-12-08.*

## The fields, stage by stage

| Field | Raw | Compiled tile | API / labels | OpenUSD |
|---|---|---|---|---|
| Footprint ring | footprint polygon, `bin`, `mappluto_bbl` | `bldgXZ` float32 ring; `bldg.start`, `bldg.len` | rendered geometry; no query | mesh points on `/Tile/Buildings/B####` |
| Courtyards | footprint inner rings | `bholes` record + ring in `bldgXZ` | rendered | cut through roof and floor |
| Height | `height_roof` (ft) | `bldg.height` (m) | rendered | `height` |
| Ground datum | `ground_elevation`, carved terrain | `bldg.baseY` | rendered | `baseY` |
| Floors | PLUTO `numfloors`, else height / 3.2 | `bldg.floors` (u8) | rendered window rows | `floors` |
| Year built | `yearbuilt`, `construction_year` | used to choose `style`, `flags`, `roofKind`; **not stored** | — | — |
| Building class | PLUTO `bldgclass` (e.g. `Y2`, `I1`, `W6`) | first letter chooses `style`, `flags`, `storeH`; **string not stored** | — | — |
| Land use | PLUTO `landuse` | chooses storefront / frame-house branch; **not stored** | — | — |
| Wall material | FISP `exterior_wall_material_s_` by BIN | overrides `style` and `r/g/b`; **token not stored** | rendered | `wallFamily`, material tint |
| Address | PLUTO `address` | **not stored** (loaded into the PLUTO map, never read) | — | — |
| Owner | PLUTO `ownername` | **not fetched into the compile map** | — | — |
| BIN | footprint `bin` | **not stored** | — | — |
| BBL | footprint `mappluto_bbl` | **not stored** | — | — |
| OSM gap-fill | `building=*`, `height`, `building:levels`, `name` | a `bldg` record like a city footprint; `building` maps to a class letter, then to `style`; `name` dropped | — | same attributes |
| OSM colour | `building:colour`, matched by centroid ≤ 22 m | `bldg.r/g/b` | rendered wall tint | material tint |
| Historic district | PLUTO `histdist` | gates the outer-borough frame-house rule; **not stored** | — | — |
| Landmark status | PLUTO `landmark` (status string) | **not loaded**; `landmarkSpec.js` supplies ids instead | — | — |
| Name | footprint `NAME` (2,247 of 1,082,964 citywide; 84 of 5,900 here); OSM gap-fill `name`; landmark registry; frontage spec | `bldg.landmarkId` only; footprint and OSM names dropped | — | `landmarkId` only |
| Style | derived | `bldg.style` (0–15) | rendered facade family | `style` |
| Roof | derived | `bldg.roofKind` (shape, membrane, tank, solar, sedum) | rendered | `roofKind`, `roofMembrane`, clutter |
| Facade flags | derived | `bldg.flags` (cornice, fire escape, storefront, stoop, gable, landmark) | rendered | `flags` |
| Window light | derived | `bldg.lit` (night-lighting seed, not use) | rendered | — |
| Floor height, bay, storefront | derived/PLUTO | `floorH`, `winW`, `storeH` | rendered | same attributes |
| Street-facing edge | nearest road | `frontIdx` | used for the hero door | `frontIdx` |
| Area | footprint polygon | `bldg.area` (u16 m², capped at 65,000) | — | `area` |

The record is exactly 44 bytes: `start` u32, `len` u16, `landmarkId` i16, `baseY` f32, `height` f32, `floors` u8,
`style` u8, `r/g/b` u8, `roofKind` u8, `flags` u8, `lit` u8, `floorH` f32, `winW` f32, `storeH` f32, `blind` u32,
`area` u16, `colorVar` u8, `frontIdx` u8. The writer is `compile.mjs:5842-5859`; the reader's dtype is
`tile_to_usd.py:118-127`. `lit` is a per-building night-lighting seed, not an occupancy estimate.

## Use: what PLUTO knows and what the tile keeps

PLUTO's `bldgclass` is the only field that states what a building is for, and it is specific: `Y1` fire department,
`Y2` police department, `I1` hospital/sanitarium, `W1` public school, `M1` church, `K2` multi-storey retail, `O3` office
of 7–19 storeys. `classify.mjs` switches on its **first letter** and produces a look:

| PLUTO class | What it says | Tile style | Can the tile distinguish it? |
|---|---|---|---|
| `Y1`, `Y2` | fire, police | 8 `CIVIC_STONE` | same as `I1`, `W1`, `P7`, `Q1` |
| `I1`–`I9` | hospital and health facilities | 8 `CIVIC_STONE` | same as `Y1`, `Y2`, `W1` |
| `W1`–`W9` | schools and universities | 8 `CIVIC_STONE` | same as a police station |
| `M1`–`M9` | church, synagogue, chapel | 9 `CHURCH` | yes, coarsely |
| `K1`–`K9` | stores; big-box rules split `K` | 10 `RETAIL_STRIP` or 13 `RETAIL_MODERN` | only retail vs big-box |
| `J1`–`J9` | theatres | 8 `CIVIC_STONE` | no |
| `O1`–`O9` | offices, era-driven | 4 `DECO_MASONRY`, 3 `MODERN_GLASS`, 11 blue glass | no |
| `A`, `B`, `C`, `S`, `D`, `R` | housing types | 5 `ROWHOUSE`, 0 `TENEMENT`, 1 `PREWAR_APT`, 2 `POSTWAR_BRICK`, 12 `PROJECT_BRICK` | housing family only |

So the answer to “is this a police station or a hospital?” is: **PLUTO knows, the compiled tile does not**. The class
letter collapses into a facade typology, and the typology is shared by unrelated uses. A hospital and a police station
of the same era, size and borough material can be byte-identical in `style`, `flags` and `roofKind`.

The block's facility classes, counted from the PLUTO join:

| Class | Use | Footprints | Tile style |
|---|---|---:|---|
| `Y1` | fire department | 4 | 8 `CIVIC_STONE` |
| `Y2` | police department | 6 | 8 `CIVIC_STONE` |
| `I1` | hospital | 7 | 8 `CIVIC_STONE` |
| `I5` | clinic / health centre | 11 | 8 `CIVIC_STONE` |
| `W1` | public school | 34 | 8 `CIVIC_STONE` |
| `W5` | city university | 15 | 8 `CIVIC_STONE` |
| `W6` | other college / university | 79 | 8 `CIVIC_STONE` |
| `M1` | church, synagogue, chapel | 132 | 9 `CHURCH` |
| `P7` | museum | 2 | 8 `CIVIC_STONE` |
| `P8` | library | 5 | 8 `CIVIC_STONE` |
| `H8` | dormitory | 24 | 1 `PREWAR_APT` or 3 `MODERN_GLASS` |
| `Z3` | post office | 4 | 0 `TENEMENT` (≤ 60 m) or 3 `MODERN_GLASS` (> 60 m); `classify.mjs` has no `Z` case, so it takes the default branch |

Styles in this table are the class branch of `classify.mjs`. A FISP wall material or an OSM `building:colour` can still
override the style or the tint afterwards, so a particular building's byte can differ.

## The 24-tile block, measured

The block is the 5 × 5 ring around W 120th St and Amsterdam Ave less the absent position `0_-8`: 24 tiles, tile
`2_-6` at its centre.

| Measure | Count | Where it comes from |
|---|---:|---|
| Raw footprints in the block | 5,900 | live BUILDING query, 24 tiles, minus `0_-8` |
| Raw footprints with a `NAME` | 84 (1.42 %) | `NAME` non-blank; 2,247 of 1,082,964 citywide (0.21 %) |
| Raw footprints with a PLUTO BBL | 5,900 | `MPLUTO_BBL` / `BASE_BBL` |
| Raw footprints with a PLUTO `bldgclass` | 5,876 (99.59 %) | PLUTO 26v2 join |
| Raw footprints with a PLUTO `landuse` | 5,873 (99.54 %) | PLUTO 26v2 join |
| Distinct BBLs (lots) | 5,248 | PLUTO join |
| Compiled buildings | 5,845 | sum of `b` in `client/public/tiles/manifest.json` |
| Compiled buildings with a landmark id | 13 (0.22 %) | `bldg.landmarkId ≠ 0` |
| Compiled buildings with a landmark *name* | 13 | `landmarkSpec.js` `LANDMARKS[id].name` |
| Spatially matched compiled → raw footprint | 5,617 (96.1 %) | centroid in footprint, report §6 option B |
| … inheriting a PLUTO class | 5,598 (95.8 %) | the same join |
| … inheriting a raw `NAME` | 81 | the same join |
| Tower records with class + landuse (≥ 30 m) | 371 (6.3 %; 94.9 % of the 391 buildings ≥ 30 m) | `client/public/data/towers/records.json` |
| Roads | 1,428 | sum of `r` |
| Furniture records | 27,729 | sum of `fu` |
| Buildings with a `STOREFRONT` flag | 1,413 | `bldg.flags & 8` |
| Buildings with a `FIRE_ESCAPE` flag | 2,686 | `bldg.flags & 4` |
| Buildings with a `CORNICE` flag | 4,509 | `bldg.flags & 2` |
| Buildings with a `STOOP` flag | 1,628 | `bldg.flags & 64` |
| Mean height | 18.18 m | `bldg.height` |
| Median height | 17.0 m | `bldg.height` |
| Tallest | 124.6 m, 34 floors | tile `4_-4`, record 251 |
| Flat roofs | 5,630 | `roofKind & 7 == 0` |
| Gabled / hipped / other roof shapes | 183 / 27 / 5 | `roofKind & 7` |
| Rooftop tanks (DOB BINs) | 199 | `roofKind & 32` |
| Solar roofs | 145 | `roofKind & 64` |
| Green roofs | 19 | `roofKind & 128` |

Every row of this table, the facade styles below and the flag counts are recomputed by parsing the `bldg` section of the
24 checked-in `t_*.bin` tiles (44-byte records, layout above) and applying the masks shown. The roof bits mean: shape
`& 7`, membrane `& 24`, tank `& 32`, solar `& 64`, green `& 128`. The compiler sets the solar and green bits only on flat
roofs (shape 0). The frontage-spec counts come from importing the seven loaded segment files in `client/src/city/fk/specs/`
(`west`, `bid1`–`bid4`, `east`, `hpt`; the `_kit` test specs and specs marked `skip` are not counted) and testing each
`comp` tile key against the block's 24 tiles.

Facade styles in the same 5,845 records:

| Style | Name | Count |
|---:|---|---:|
| 0 | `TENEMENT` | 2,946 |
| 1 | `PREWAR_APT` | 1,030 |
| 2 | `POSTWAR_BRICK` | 251 |
| 3 | `MODERN_GLASS` | 119 |
| 4 | `DECO_MASONRY` | 58 |
| 5 | `ROWHOUSE` | 749 |
| 6 | `LOFT_CASTIRON` | 0 |
| 7 | `INDUSTRIAL` | 50 |
| 8 | `CIVIC_STONE` | 291 |
| 9 | `CHURCH` | 182 |
| 10 | `RETAIL_STRIP` | 120 |
| 11 | `GLASS_TOWER_BLUE` | 10 |
| 12 | `PROJECT_BRICK` | 35 |
| 13 | `RETAIL_MODERN` | 4 |
| 14 | `FRAME_HOUSE` | 0 |
| 15 | `CONDO_NEW` | 0 |

The last two are the outer-borough typologies; the Manhattan block has none.

### Real raw rows

The same block against the raw sources: ten footprints with every available attribute. `NAME` is blank on four of the
ten sampled rows (and on 5,816 of the block's 5,900) — the name field is the exception, not the norm — while
`bldgclass` states the use in every row. Heights are `HEIGHTROOF` in feet; metres are ft × 0.3048.

| NAME | BIN | BBL | Address (PLUTO) | `bldgclass` | Owner | Year | Floors | Height ft | Tile |
|---|---|---|---|---|---:|---:|---:|---:|---|
| — | 1059516 | 1019630006 | 417 WEST 120 STREET | `D1` elevator apt | SILROB REALTY LLC | 1926 | 6 | 74.01 | `2_-6` |
| — | 1059515 | 1019630001 | 1221 AMSTERDAM AVENUE | `D6` elevator apt with stores | TRUSTEES OF COLUMBIA UNIVERSITY | 1914 | 10 | 130.34 | `2_-6` |
| Plimpton Hall | 1059521 | 1019630030 | 1235 AMSTERDAM AVENUE | `H8` dormitory | BARNARD COLLEGE | 1968 | 15 | 142.16 | `2_-6` |
| Butler Library | 1082165 | 1018860001 | 1100 AMSTERDAM AVENUE | `W6` other college | TRUSTEES OF COLUMBIA UNV | 1912 | 14 | 121.87 | `1_-6` |
| Low Memorial Library | 1084472 | 1019730001 | 530 WEST 120 STREET | `W6` other college | COLUMBIA UNIVERSITY | 1901 | 7 | 134.04 | `1_-6` |
| Casa Italiana | 1059496 | 1019610037 | 1161 AMSTERDAM AVENUE | `W6` other college | REPUBLIC ITALY | 1927 | 5.5 | 102.35 | `1_-6` |
| Cathedral of St. John the Divine | 1082706 | 1018650001 | 1021 AMSTERDAM AVENUE | `M1` church | THE CATHEDRAL CHURCH OF ST JOHN THE DIVINE | 1900 | 9 | 168.63 | `1_-5` |
| — | 1076682 | 1019820038 | 518 WEST 126 STREET | **`Y2` police department** | NYC POLICE DEPARTMENT | 1969 | 2 | 43.65 | `2_-7` |
| — | 1084033 | 1018660001 | 1091 AMSTERDAM AVENUE | **`I1` hospital** | ST LUKE'S/ROOSEVELT HOSPITAL | 1954 | 13 | 119.00 | `1_-5` |
| JHS 119 | 1089094 | 1018300047 | 252 WEST 115 STREET | **`W1` public school** | NYC DEPARTMENT OF EDUCATION | 1992 | 2 | 61.00 | `2_-5` |

Read the two bold rows: both are public facilities, both have no footprint name, and both compile to style 8. The
class is the only difference, and it is not written.

### The compiled landmark rows

These are the block's landmark records, read from the checked-in tiles, with the name from `landmarkSpec.js`. The
name is not in the tile; `landmarkId` is what the tile carries. The style column is the compiled fallback: the landmark
builder replaces or decorates the massing, so a Gothic hall can carry `MODERN_GLASS` here and still render as itself.

| Tile | Index | `landmarkId` | Name (registry) | Height | Floors | Style | Area | RoofKind |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| `1_-6` | 8 | 1 | Low Memorial Library | 40.9 m | 11 | 1 `PREWAR_APT` | 2,997 m² | 18 |
| `1_-6` | 2 | 2 | Butler Library | 37.1 m | 14 | 1 `PREWAR_APT` | 4,044 m² | 2 |
| `1_-6` | 24 | 3 | St. Paul's Chapel (Columbia) | 39.3 m | 7 | 1 `PREWAR_APT` | 786 m² | 10 |
| `1_-6` | 72 | −14 | Whittier Hall (Teachers College) | 44.1 m | 11 | 1 `PREWAR_APT` | 1,637 m² | 0 |
| `1_-7` | 7 | 4 | Riverside Church | 73.9 m | 19 | 9 `CHURCH` | 2,857 m² | 33 |
| `1_-7` | 15 | 5 | General Grant National Memorial | 46.9 m | 1 | 8 `CIVIC_STONE` | 718 m² | 0 |
| `1_-5` | 105 | 6 | Cathedral of St. John the Divine | 51.4 m | 14 | 9 `CHURCH` | 9,189 m² | 1 |
| `3_-8` | 33 | 7 | Shepard Hall (City College) | 50.6 m | 13 | 3 `MODERN_GLASS` | 11,169 m² | 56 |
| `3_-6` | 282 | −8 | Apollo Theater | 20.0 m | 5 | 8 `CIVIC_STONE` | 1,391 m² | 0 |
| `3_-6` | 203 | −9 | Hotel Theresa | 10.4 m | 2 | 10 `RETAIL_STRIP` | 2,074 m² | 0 |
| `3_-6` | 373 | −10 | A. C. Powell Jr. State Office Building | 26.1 m | 7 | 8 `CIVIC_STONE` | 1,080 m² | 16 |
| `4_-7` | 387 | −12 | Schomburg Center | 23.3 m | 6 | 8 `CIVIC_STONE` | 1,386 m² | 16 |
| `4_-8` | 460 | 13 | Abyssinian Baptist Church | 19.7 m | 6 | 1 `PREWAR_APT` | 450 m² | 0 |

Two rows show that the tile's `floors` is not the raw PLUTO value. Low Memorial Library is `numfloors = 7` in PLUTO
but 11 in the tile: the classifier rejects 7 floors for 40.9 m (5.8 m per floor) and re-derives 11 from the height.
Butler Library's 14 survives because 37.1 m / 14 = 2.65 m per floor passes the same sanity check.

Three un-named rows from tile `2_-6`, for contrast:

| Tile | Index | `landmarkId` | Name | Height | Floors | Style | Area | Flags |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| `2_-6` | 105 | 0 | — | 67.96 m | 23 | 2 `POSTWAR_BRICK` | 2,301 m² | 1 |
| `2_-6` | 127 | 0 | — | 53.05 m | 15 | 1 `PREWAR_APT` | 1,253 m² | 19 |
| `2_-6` | 171 | 0 | — | 42.37 m | 12 | 2 `POSTWAR_BRICK` | 1,832 m² | 8 |

::: warning The tile's landmark id is not always on the right footprint
Two of the rows above are visibly the *wrong* building: Hotel Theresa's compiled record is a 10.4 m, two-storey shop
row, and the State Office Building's is a 26.1 m block; `landmarkSpec.js` says the compile points fell beside their
buildings and applies read-time overrides (`ar32cTheresa`, `ar32cStateOffice`) that move the landmark to the correct
ring. The pos/neg sign of the id is the mode: positive = the landmark builder *replaces* the massing; negative = it
*decorates* the compiled massing. The USD export carries the same `landmarkId`, so the wrong footprint travels into USD
until the tiles are recompiled. This is a records bug, not a rendering bug.
:::

## How names and uses can be joined

| Join | Raw key | To | What it yields | How to carry it |
|---|---|---|---|---|
| Tax lot → PLUTO | footprint `mappluto_bbl` (also `base_bbl`) | PLUTO `bbl` | `numfloors`, `yearbuilt`, `bldgclass`, `landuse`, `address`, `histdist`, `ownername` | compile reads it already; write the desired fields to a new section or a sidecar keyed `(tile, index)` |
| Building → facade filing | footprint `bin` | FISP `bin`, water-tank `bin` list, DoITT 3D model BIN | wall material and type, roof tanks, real roof forms | already read for `style`/`roofKind`; the BIN itself is not written |
| Point → landmark | lat/lon | `LANDMARKS` point (96 entries) | a name, a builder, a model | `landmarkId` is written; the name stays in the JS registry |
| Point → frontage spec | lat/lon or `tile:index` | `fk/specs/*.js` `comp` | shop names, addresses, storefront design | runtime only; not a tile field |
| Centroid → OSM colour | 22 m radius | `osm_colours.json` | a literal facade colour | already applied to `r/g/b`; the tag is not written |
| Tower record | `(tile, index)` or centroid | `client/public/data/towers/records.json` | `year`, `cls`, `landuse`, `floors` for buildings ≥ 30 m | runtime only; 371 rows in the block, no name, no address |

The practical recipe is a compile-time sidecar, because `(tile, index)` is the only stable address the tile has:

```text
raw footprint (bin, bbl) ──► join PLUTO by bbl ──► join FISP by bin
        │
        └──► tile record (tile, index) ──► sidecar {tile, index, bin, bbl, bldgclass, address, name}
                                              │
                                              └──► USD buildingId, landmarkId
```

No such sidecar exists today. The tile order is the compiler's `t.bldg.push` order, so recompiling with one added
section reproduces `(tile, index)` exactly; adding it after the fact needs the same source snapshot. The cell sidecar
*specifies* `bin` and `bbl` fields, but the page baker that writes `cell.json` does not fill them
(`client/src/cells/bakeLib.js:580-582`); the headless driver's join reads a raw footprint file that is absent here.

### Measured recovery options

| Option | Coverage on the 24-tile block | What it costs |
|---|---|---|
| **A. Compile-time sidecar** | 100 % BIN/BBL, 99.6 % class/address/owner, 1.42 % name | ~1 day of code plus one recompile; no new data |
| **B. Spatial join to the live footprint, no recompile** | 5,617 / 5,845 = 96.1 % matched; 5,598 inherit a class; 81 inherit a name | 1–2 days for a one-off `buildings.json`; needs the Manhattan footprint export, absent from the checkout |
| **C. OSM `name` + `amenity`/`shop`/`healthcare`** | unmeasured; high on commercial/civic corridors, low on residential | 2–4 days, ODbL |
| **D. NYC Facilities Database / agency layers** | exact for public facilities: 6 police, 4 fire, 7 hospital, 34 school footprints in the block | ~1 day, NYC Open Data terms |

Option B is the only route that works without touching the compiler, and it still recovers a name for only 1.4 % of
buildings. The class, address and owner, however, come back for 95.8 % of the compiled city.

### What the names actually cover

| Name source | Buildings covered in the block | What the name is |
|---|---:|---|
| Footprint `NAME` | 84 of 5,900 (1.42 %); 81 recovered by the spatial join | the mapped building name, often blank |
| `LANDMARKS` registry | 13 of 5,845 (0.22 %) | the building's public name (library, church, theater) |
| `fk/specs/*.js` frontage specs | 163 specs, each keyed to a distinct `tile:index` footprint in the block (216 specs and 214 keyed footprints across all loaded files, which also cover tiles outside the block) | shopfront and address names, not necessarily the building's name |
| OSM gap-fill `name` | unmeasured, and dropped | a mapped name; the compile keeps it in memory and never writes it |
| PLUTO `address` | 99.5 %, and dropped | a street address, not a name |
| `client/public/data/landmarks.json` | 59 names citywide, 5 in the block | a far-LOD geometry sidecar, not a per-building query |

The 163 frontage specs in the block are the largest hand-authored name set, but they describe shopfronts: “Nelson Cleaners”,
“Good Health Family Pharmacy”, “Harlem Fresh Market”. They answer “what is on the ground floor?” better than “what is
this building?”.

## What the API and USD expose

| Surface | Building fields | Name? | Use? |
|---|---|---|---|
| Python API `Map` | none; `Map` exposes waypoints, junctions, walk routes and spawn points | no | no |
| Python API `ObjectLabel` | `id`, `class_id`, `class_name`, `actor_id`, boxes, occlusion, location, yaw, extent | no | no; `class_name` is always `building` |
| Renderer labels | one semantic class `building`; per-instance ids are allocated as `bld:<tile>:<index>` but the key is not in the label dict | no | no |
| Cell sidecar | `key`, `tile`, `bid`, `cx`, `cz`, `height`, `baseY`, `style`, `ring`, `dressed`; `bin`/`bbl` declared but not written | no | no |
| USD building prim | `buildingId`, `floors`, `style`, `roofKind`, `roofMembrane`, `flags`, `landmarkId`, `frontIdx`, `area`, `baseY`, `height`, `courtyards`, `wallFamily`, `floorH`, `winW`, `storeH`, `parapetH`, `facadeVariant`, `atlasPhase`; `semanticData = "building"` | only `landmarkId` | no |
| Tower records | `index`, `cx`, `cz`, `h`, `year`, `cls`, `landuse`, `floors`, `flags` for buildings ≥ 30 m | no | a class, for 371 rows in the block |

The USD check on the real export is blunt: `out/usd/city/2_-6.usda` has 254 wall meshes and 37 `_Store` meshes, zero
attributes named `name`, and 297 `semanticData = "building"` rows, all with `landmarkId = 0`. `1_-6.usda` has exactly
four non-zero `landmarkId`s: 1, 2, 3 and −14. That is the whole name surface in USD.

## Licences of the sources

| Source | Licence | Notice |
|---|---|---|
| NYC Open Data (footprints, PLUTO, FISP, CSCL, trees, hydrants, parks, …) | NYC Open Data terms of use; no use restrictions | none required, courtesy attribution |
| New York State data (MTA entrances, NYSERDA solar) | NYS open data terms | none required |
| OpenStreetMap (colours, gap-fill, campus, Central Park, 125th St, marinas) | ODbL 1.0 | “© OpenStreetMap contributors, ODbL 1.0” with a link to [openstreetmap.org/copyright](https://www.openstreetmap.org/copyright); share-alike on a derived database |
| USGS 3DEP, NAIP; NOAA ENC; FHWA MUTCD | public domain | none |
| CARLA models | CC BY 4.0 | “CARLA Simulator (carla.org), CC BY 4.0” |
| 100STYLE clips | CC BY 4.0 | “100STYLE dataset, Mason, Starke and Komura (2022), CC BY 4.0” |
| Rocketbox avatars | MIT | Microsoft Rocketbox copyright notice |
| Photoreal pedestrians (CARLA + MetaHuman) | CC BY 4.0 and Epic's MetaHuman terms | see [Licensing](/data/licensing) |

::: warning Snapshot caveat
`data/raw/` is not checked in. The raw counts above were measured against the live BUILDING service and the PLUTO 26v2
table on 2026-12-08 (`out/spikes/building_metadata/REPORT.md`), and can differ by a few records from the project's
2026-07 cached export: the live service reports 1,082,964 footprints citywide, while the compiled block has 5,845
records against 5,900 live footprints. The compiled tile counts, landmark ids, tower rows and USD attributes are read
from this checkout and are exact for it.
:::

## Related

- [Data sources and provenance](/data/sources) — the per-dataset table with the same “where it lands” column.
- [Licensing](/data/licensing) — the terms and the MetaHuman restriction.
- [Explanation: tile translation](/explanation/conversion/tiles) — the CTL1 record layout and the converter.
- [Reference: USD scene layout](/reference/usd-scene-layout) — the prim tree and attributes.
