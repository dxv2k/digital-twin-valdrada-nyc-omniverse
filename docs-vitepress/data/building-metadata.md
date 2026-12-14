---
title: What we know about each building
kind: data
---

# What we know about each building

The compiled tile has no building name, class, address or lot; the sidecar adds them by matching each compiled footprint
against the City of New York's footprint layer and MapPLUTO.

```mermaid
flowchart LR
  T["data/tiles/ compiled tile<br/>bldg, bldgXZ, bholes"]
  F["OTI BUILDING_view<br/>footprint, NAME, BIN, BBL, year"]
  P["MapPLUTO 26v3<br/>BldgClass, LandUse, Address, YearBuilt"]
  B["build_building_meta.py<br/>match and join"]
  S["tile shard .json<br/>one row per building"]
  X["index.json<br/>totals, class tables, per-tile box"]
  C["core/api/buildings.mjs<br/>map.get_buildings"]
  U["tools/usd/tile_to_usd.py<br/>valdrada:name, bldgclass, use, bin, bbl"]
  T --> B
  F --> B
  P --> B
  B --> S
  B --> X
  X --> C
  S --> C
  S --> U
```

Each compiled building has one row in the building sidecar: `data/data/buildings_meta/index.json` plus one shard
`<tile>.json` per tile, the row addressed by `<tile>:<index>` (the compiled record's index, which is also the USD prim
`/Tile/Buildings/B<index:04d>`). `tools/metadata/build_building_meta.py` builds the rows by matching each compiled
footprint to the City of New York's footprint layer and joining its lot to MapPLUTO; `core/api/buildings.mjs` serves
them as `map.get_buildings` with no renderer attached, and `tools/usd/tile_to_usd.py` copies five fields onto each
building prim.

The sidecar was built on 2026-12-12 from the footprint layer last edited 2026-12-06 (1,082,865 features) and MapPLUTO
release 26v3 last edited 2026-11-23 (856,677 lots). Totals from `out/spikes/building_metadata/match_report.json`:

| Measure | City | 24-tile block |
|---|---:|---:|
| Compiled buildings | 1,085,937 | 5,845 |
| Matched to a city footprint (`match = "footprint"`) | 1,081,184 (99.56 %) | 5,824 (99.64 %) |
| Matched to a tax lot only (`match = "lot"`) | 4,657 | 19 |
| Unmatched (`match` is none) | 96 | 2 |
| With a PLUTO building class | 1,085,521 (99.96 %) | 5,837 (99.86 %) |
| With a BIN | 1,081,177 | 5,824 |
| With a BBL | 1,085,841 | 5,843 |
| With a name | 2,274 | 92 |
| With courtyards (`holes`) | 1,624 | 125 |

A borough is the first digit of the building's BBL; an unmatched building (no footprint match, so no BBL from the
footprint) takes the borough of the tax lot within 50 m of it. The seven buildings with no lot within 50 m are listed as "outside the city layers".

| Borough | Compiled buildings | Matched to a footprint | Rate | Lot only |
|---|---:|---:|---:|---:|
| Manhattan | 45,623 | 45,144 | 98.95 % | 443 |
| Bronx | 104,213 | 103,960 | 99.76 % | 252 |
| Brooklyn | 332,612 | 329,713 | 99.13 % | 2,856 |
| Queens | 461,349 | 460,339 | 99.78 % | 1,001 |
| Staten Island | 142,133 | 142,028 | 99.93 % | 105 |
| No tax lot within 50 m | 7 | 0 | 0 % | 0 |
| **City** | **1,085,937** | **1,081,184** | **99.56 %** | **4,657** |

PLUTO joined by the footprint's BBL on 1,080,535 buildings, by the lot under the building on 5,091, and not at all on
311. 174 tiles are under 95 % matched (7,054 buildings, 995 of them not matched to a footprint); 103 of those tiles hold
fewer than 30 buildings. The unmatched share is almost all lot-only buildings: small (median 55 m², 5.7 m high) from
the OpenStreetMap gap-fill. The large low tiles are places where the footprint layer is thin: Governors Island
(`-9_20`, 54 buildings, 7 %, lot-only class `Y`), the cemeteries (`-4_27`, `-4_28`, `-3_29`; the lot-only buildings are
class `Z`), Staten Island industrial yards (`-34_33`, `-38_38`; classes `G`, `F`) and Long Island City's new-build
districts (`4_5` 93 %, `5_6` 94 %). The full list with each tile's counts is `tiles_under_95_percent` in the report; the
cause is read from the lot-only buildings' class and the tile's location, not checked against another source.

## How the join works

```mermaid
flowchart TD
  A["compiled building"] --> B{"city footprint overlap<br/>at least 30 % of its area<br/>or 50 % of the city footprint?"}
  B -- "yes" --> C["match = footprint<br/>NAME, BIN, BBL, year"]
  B -- "no" --> D["match = lot<br/>MapPLUTO lot at its representative point<br/>BBL and PLUTO facts, no BIN"]
  C --> E{"footprint BBL is a MapPLUTO lot?"}
  E -- "yes" --> F["pluto_join = bbl"]
  E -- "no" --> G["pluto_join = lot<br/>lot under the building"]
  C --> H{"footprint has a NAME?"}
  H -- "yes" --> K["name from the footprint<br/>name_source = footprint"]
  H -- "no" --> I{"landmark id?"}
  I -- "yes" --> J["name from landmarkSpec.js<br/>name_source = landmark"]
  D --> I
```

`tools/metadata/build_building_meta.py` reads the compiled tiles and matches them in space; it never trusts a shared
name or address, because the tile has none.

1. Read every compiled building's footprint from `data/tiles/t_<ix>_<iz>.bin` (the `bldg`, `bldgXZ` and `bholes`
   sections) and move it into world metres.
2. Pull both city layers whole, 2,000 features a page keyed on `OBJECTID`, and cache every page as gzip under
   `out/cache/building_metadata/city/`. Bin the cached features into 2,048 m cells (4 × 4 tiles) with a 128 m margin, so
   a join worker reads one cell instead of the city.
3. For each compiled building, take the city footprint with the largest overlap. It counts as a match when the overlap
   is at least 30 % of the compiled footprint's area or 50 % of the city footprint's area (`match = "footprint"`), and
   supplies `NAME`, `BIN`, the BBL (`MAPPLUTO_BBL`, else `BASE_BBL`) and `CONSTRUCTION_YEAR`. A BIN of the form
   `x000000` is the borough's placeholder and becomes empty.
4. Join the footprint's BBL to MapPLUTO for class, land use, address and, when the footprint has no year, `YearBuilt`
   (`pluto_join = "bbl"`). When that BBL is not a MapPLUTO lot (a condominium's billing BBL, for example), the lot under
   the building's representative point supplies those facts (`pluto_join = "lot"`); the BBL stays the footprint's.
5. A building with no footprint match takes the MapPLUTO lot that holds its representative point (`match = "lot"`): BBL
   and PLUTO facts, no BIN, no footprint name.
6. A building with a landmark id and no footprint name takes the registry name from `sim/shared/landmarkSpec.js`
   (`name_source = "landmark"`).
7. Write the centroid, the axis-aligned box, the outer ring and the courtyard rings in the API frame (ENU metres: x east,
   y north from 40.7831 N, 73.9712 W; z is the base elevation), keyed `<tile>:<index>`. Rings are not closed: a point is
   inside the building when it is inside an odd number of rings, so a courtyard point is outside.

Tiles are joined independently: one cell's 4 × 4 tiles go to one worker, in a pool of `--jobs` (default 3). A tile whose
shard and its stats file already exist is skipped, so an interrupted run resumes (`--force` joins it again). The key is the compiler's `t.bldg.push` order, which is
also the USD prim's building index.

## The fields

Each field of a `Building` (`PythonAPI/spatialtwin/world.py`; the class also carries `name_source` and `distance`, which have no row here: `name_source` says where `name` came from, `distance` is set only by a `near` query), its source, and how many of the block's 5,845 buildings
carry it.

| Field | What it is | Source | Present |
|---|---|---|---:|
| `id`, `tile`, `index` | `<tile>:<index>` and its parts | the compiled tiles | 5,845 |
| `name` | The building's name (`"Plimpton Hall"`) | footprint layer `NAME` (`name_source = "footprint"`), else the landmark registry (`"landmark"`) | 92 (84 + 8) |
| `bldgclass` | PLUTO building class (`I1`, `Y2`, `W1`) | MapPLUTO `BldgClass`, by the footprint's BBL or the lot under the building | 5,837 |
| `class_description` | The class's official text (`Hospital, sanitarium, mental institution`) | NYC Planning's classification codes, held in `tools/metadata/pluto_classes.py` and copied into `index.json` | 5,837 |
| `use` | A plain-words use: `hospital`, `police station`, `church, synagogue or chapel` | derived from the class code: exact code first, then its first letter | 5,837 |
| `landuse`, `landuse_label` | PLUTO land-use code (`08`) and name (`Public facilities and institutions`) | MapPLUTO `LandUse` | 5,834 |
| `bin` | NYC Building Identification Number | footprint `BIN` | 5,824 |
| `bbl` | Borough-block-lot tax lot number | footprint BBL; for a lot-only match, the lot that holds the building | 5,843 |
| `address` | Street address as PLUTO writes it | MapPLUTO `Address` | 5,832 |
| `year` | Year built | footprint `CONSTRUCTION_YEAR`, else MapPLUTO `YearBuilt` | 5,784 |
| `floors`, `height`, `base_height` | Floors, roof height and base elevation as the renderer draws them | the compiled record (`floors`, `height`, `baseY`) | 5,845 |
| `location`, `transform`, `bounding_box`, `area` | Footprint centroid, the same point as a `Transform`, axis-aligned box in world coordinates, footprint area in m² | the compiled footprint | 5,845 |
| `footprint`, `holes` | Outer ring and courtyard rings, only with `footprint=True`; rings are not closed | the compiled footprint | 5,845 (125 with courtyards) |
| `match` | `footprint`, `lot`, or none | the join above | 5,845 |
| `pluto_join` | `bbl`, `lot`, or none | the join above | 5,845 |

`floors` is not PLUTO's value. `tools/pipeline/classify.mjs` rejects a floor count that gives more than 5.5 m or less
than 2.3 m per floor and re-derives it: Low Memorial Library is `numfloors = 7` in PLUTO and 11 here, because 40.9 m
over 7 floors is 5.8 m per floor and 40.9 / 3.6 rounds to 11. Butler Library keeps 14 because 37.1 / 14 = 2.65 m passes
the same check.

The two unmatched buildings are `4_-4:255` (1,056 m², 12.2 m, 4 floors at 40.797085 N, 73.944857 W) and `4_-4:256`
(996 m², 6.5 m, 2 floors at 40.799676 N, 73.942972 W), both in the block's north-east tile `4_-4`. No city footprint
overlaps them and no MapPLUTO lot holds their representative point, so `name`, `bldgclass`, `use`, `bin`, `bbl`,
`address` and `year` are `None`; every geometry field is present. The 19 lot-only buildings have a BBL, class, land use
and address, no BIN and no name, and a year on 10 of them. Of the 5,824 footprint matches, MapPLUTO supplies no class
for 6, no land use for 9, no address for 11 and no year for 50.

## Use: what PLUTO says and what the tile style hides

`bldgclass` states what a building is for, and the compiler turns its first letter into a facade style in
`tools/pipeline/classify.mjs`. Several unrelated uses share one style:

| PLUTO class | What it says | Tile style |
|---|---|---|
| `Y1`, `Y2` | fire, police | 8 `CIVIC_STONE` |
| `I1` to `I9` | hospital and health facilities | 8 `CIVIC_STONE` |
| `W1` to `W9` | schools and universities | 8 `CIVIC_STONE` |
| `M1` to `M9` | church, synagogue, chapel | 9 `CHURCH` |
| `K1` to `K9` | stores | 10 `RETAIL_STRIP` or 13 `RETAIL_MODERN` |
| `J1` to `J9` | theatres | 8 `CIVIC_STONE` |
| `O1` to `O9` | offices, era-driven | 4 `DECO_MASONRY`, 3 `MODERN_GLASS`, 11 `GLASS_TOWER_BLUE` |
| `A`, `B`, `C`, `S`, `D`, `R` | housing types | 5 `ROWHOUSE`, 0 `TENEMENT`, 1 `PREWAR_APT`, 2 `POSTWAR_BRICK`, 12 `PROJECT_BRICK` |

A hospital and a police station of the same era and size can therefore be identical in `style`, `flags` and `roofKind`;
only the sidecar tells them apart. The block's facility classes, counted from the shards:

| Class | Use | Buildings | Tile style |
|---|---|---:|---|
| `Y1` | fire station | 4 | 8 `CIVIC_STONE` |
| `Y2` | police station | 6 | 8 `CIVIC_STONE` |
| `I1` | hospital | 6 | 8 `CIVIC_STONE` |
| `I5` | clinic | 11 | 8 `CIVIC_STONE` |
| `W1` | public school | 31 | 8 `CIVIC_STONE` |
| `W5` | city university | 14 | 8 `CIVIC_STONE` |
| `W6` | college or university | 81 | 8 `CIVIC_STONE` |
| `M1` | church, synagogue or chapel | 128 | 9 `CHURCH` |
| `P7` | museum | 2 | 8 `CIVIC_STONE` |
| `P8` | library | 5 | 8 `CIVIC_STONE` |
| `H8` | dormitory | 24 | 1 `PREWAR_APT` on 20; 2, 3 or 11 on the rest |
| `Z3` | post office | 4 | 0 `TENEMENT`; `classify.mjs` has no `Z` case |

A FISP wall material or an OpenStreetMap `building:colour` can still override a particular building's style or tint. The
counts are of compiled buildings and are a few below the raw footprints (`W1` 31 here, 34 footprints) because the
compiler merges and drops some.

`use` is coarse: `use="hospital"` matches the label as a substring, so it also returns the one building whose use is
`hospital staff housing` (class `I4`): 7 buildings against 6 for `bldgclass="I1"`. Filter on the class for an exact
kind.

Buildings read back from the running core; heights are the compiled roof heights in metres.

| Name | id | BIN | BBL | Address | Class | Year | Floors | Height |
|---|---|---:|---:|---|---|---:|---:|---:|
| Plimpton Hall | `2_-6:14` | 1059521 | 1019630030 | 1235 AMSTERDAM AVENUE | `H8` dormitory | 1968 | 15 | 43.3 |
| Butler Library | `1_-6:2` | 1082165 | 1018860001 | 1100 AMSTERDAM AVENUE | `W6` college or university | 1912 | 14 | 37.1 |
| Low Memorial Library | `1_-6:8` | 1084472 | 1019730001 | 530 WEST 120 STREET | `W6` college or university | 1901 | 11 | 40.9 |
| Casa Italiana | `1_-6:89` | 1059496 | 1019610037 | 1161 AMSTERDAM AVENUE | `W6` college or university | 1927 | 6 | 31.2 |
| Cathedral of St. John the Divine | `1_-5:105` | 1082706 | 1018650001 | 1021 AMSTERDAM AVENUE | `M1` church, synagogue or chapel | 1900 | 14 | 51.4 |
| JHS 119 | `2_-5:109` | 1089094 | 1018300047 | 252 WEST 115 STREET | `W1` public school | 1992 | 5 | 18.6 |
| none | `2_-7:19` | 1076682 | 1019820038 | 518 WEST 126 STREET | `Y2` police station | 1969 | 4 | 13.3 |
| none | `1_-5:39` | 1090071 | 1018660001 | 1091 AMSTERDAM AVENUE | `I1` hospital | 1954 | 13 | 58.1 |

## Names

| Name source | Buildings in the block | What it is |
|---|---:|---|
| Footprint layer `NAME` | 84 | the mapped building name; blank on most buildings |
| Landmark registry (`sim/shared/landmarkSpec.js`) | 8 | the building's public name (Apollo Theater, Hotel Theresa, Schomburg Center) |
| `sim/city/fk/specs/*.js` frontage specs | 163 of the block's buildings (214 specs in the seven loaded files) | shopfront names ("Nelson Cleaners"), not the building's; runtime only, not in the sidecar |
| OpenStreetMap gap-fill `name` | not used | the compiler drops it and the sidecar does not read OpenStreetMap |
| `data/data/landmarks.json` | 5 of 59 citywide | a far-LOD geometry sidecar, not a per-building query |

Names are rare: the footprint layer has `NAME` set on 2,242 of its 1,082,865 features (0.21 %), 2,236 compiled
buildings take that name, and the other 38 named buildings citywide take a landmark registry name. The frontage specs answer
"what is on the ground floor?", not "what is this building?".

## What the API and USD expose

| Path | Building identity | Name | Use |
|---|---|---|---|
| Python `World.get_buildings`, `get_building`, `get_building_at` | every field above, as `Building` | yes | yes |
| Core request `map.get_buildings` (`core/api/buildings.mjs`) | the same fields, plus `footprint` on request | yes | yes |
| USD building prim `/Tile/Buildings/B<index:04d>` | `valdrada:name`, `valdrada:bldgclass`, `valdrada:use`, `valdrada:bin`, `valdrada:bbl` (strings, `""` where the city has none), beside `buildingId`, `landmarkId`, `floors`, `style`, `roofKind`, `flags`, `height`, `baseY`, `area` and the facade attributes | yes | yes |
| USD roof meshes `/Tile/Buildings/Roof_<membrane>` | roofs are merged per membrane, so each carries a per-face integer primvar `primvars:valdrada:buildingId` that resolves a roof hit to `/Tile/Buildings/B<id>` | no | no |
| Python `Map` | none: waypoints, junctions, routes, spawn points | no | no |
| Python `ObjectLabel` | `class_name` is always `building` | no | no |
| Tower records (`data/data/towers/records.json`) | `year`, `cls`, `landuse`, `floors` for 371 of the block's 391 buildings of 30 m or more | no | a class |

`tile_to_usd.py` reads the sidecar by default (`--building-meta ""` omits it), so a prim's `valdrada:bbl` equals
`Building.bbl` for the same `<tile>:<index>`. A tile exported before the sidecar existed has no `valdrada:*` building
attributes; the older un-namespaced attributes stay because `tools/usd/label_semantics.py` and the Omniverse renderer read
them.

The whole-city export (`out/usd_full/`, [Get the whole-city USD export](/how-to/get-the-whole-city-usd)) joins the same
sidecar while converting, so its building prims carry `valdrada:bin` on 1,081,177 of 1,085,937 buildings (99.56 %) and
`valdrada:bbl` on 1,085,841 (99.99 %). Its label policy (`--label-policy class`, the default) puts the `building` class
on the `/Tile/Buildings` container and on each roof mesh, not on individual buildings, so a stream-mode capture
identifies a building by unprojecting a pixel and calling `get_building_at` / `get_buildings`, not from the instance
plane.

## Why the tile has no such fields

The compiled `bldg` record is exactly 44 bytes, written by `tools/pipeline/compile.mjs`. The sidecar builder and
`tools/usd/tile_to_usd.py` (`BLDG_DTYPE`) read it at these offsets:

| Offset | Field | Type | Meaning |
|---:|---|---|---|
| 0 | `start` | u32 | first vertex pair in `bldgXZ` |
| 4 | `len` | u16 | outer ring length |
| 6 | `landmarkId` | i16 | registry id; the sign selects replace or decorate |
| 8 | `baseY` | f32 | base elevation, m |
| 12 | `height` | f32 | roof height, m |
| 16 | `floors` | u8 | floor count, after the sanity check |
| 17 | `style` | u8 | facade style 0 to 15 |
| 18–20 | `r`, `g`, `b` | u8 | wall tint |
| 21 | `roofKind` | u8 | roof bits |
| 22 | `flags` | u8 | facade flags |
| 23 | `lit` | u8 | night-lighting seed |
| 24, 28, 32 | `floorH`, `winW`, `storeH` | f32 | floor height, window bay, storefront height, m |
| 36 | `blind` | u32 | party-wall mask |
| 40 | `area` | u16 | footprint area, m², capped at 65,000 |
| 42 | `colorVar` | u8 | tint variation |
| 43 | `frontIdx` | u8 | street-facing edge |

No field holds a string. The compiler reads all of the identity below while building a record, spends it on geometry
and appearance, and keeps none of it in the tile:

| Field | Raw | Compiled tile | Rendered |
|---|---|---|---|
| Height | `height_roof` (ft) | `bldg.height` (m) | yes |
| Ground datum | `ground_elevation`, carved terrain | `bldg.baseY` | yes |
| Floors | PLUTO `numfloors`, else height / 3.2 | `bldg.floors` (u8) | window rows |
| Year built | `yearbuilt`, `construction_year` | chooses `style`, `flags`, `roofKind`; not stored | no |
| Building class | PLUTO `bldgclass` | first letter chooses `style`, `flags`, `storeH`; string not stored | no |
| Land use | PLUTO `landuse` | `'4'` (mixed residential and commercial) adds a storefront; not stored | no |
| Wall material | FISP `exterior_wall_material_s_` by BIN | overrides `style` and `r/g/b`; token not stored | tint |
| Address, owner | PLUTO `address`, `ownername` | not stored; the owner is not fetched into the compile map | no |
| BIN, BBL | footprint `bin`, `mappluto_bbl` | not stored | no |
| Name | footprint `NAME`, OSM `name` | `bldg.landmarkId` only | no |
| OSM colour | `building:colour`, matched by centroid within 22 m | `bldg.r/g/b` | wall tint |
| Historic district | PLUTO `histdist` | gates the outer-borough frame-house rule; not stored | no |
| Style, roof, flags, window light | derived | `style` (0 to 15), `roofKind`, `flags`, `lit` | yes |
| Street-facing edge | nearest road | `frontIdx` | hero door |
| Area | footprint polygon | `bldg.area` (u16 m²) | no |

The record's size is fixed and its readers use these offsets, so identity is kept beside the tile in the sidecar, keyed
`(tile, index)`. The key follows the tile's record order: recompile a tile and rebuild the sidecar with it.

## The 24-tile block, measured

The block is the 5 × 5 ring around W 120th St and Amsterdam Ave less the absent position `0_-8`: 24 tiles, tile `2_-6`
at its centre. These rows are recomputed by parsing the `bldg` section of the block's 24 `t_*.bin` tiles and applying
the masks shown.

| Measure | Count | Where it comes from |
|---|---:|---|
| Compiled buildings | 5,845 | sum of `b` in `data/tiles/manifest.json` |
| Compiled buildings with a landmark id | 13 (0.22 %) | `bldg.landmarkId ≠ 0` |
| Tower records with class + land use (≥ 30 m) | 371 (6.3 %; 94.9 % of the 391 buildings ≥ 30 m) | `data/data/towers/records.json` |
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

The roof bits mean shape `& 7`, membrane `& 24`, tank `& 32`, solar `& 64`, green `& 128`; the compiler sets the solar
and green bits only on flat roofs. Facade styles in the same records:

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

The block's landmark records, read from the tiles. The name is the sidecar's; 8 come from the registry and 5
from the footprint layer. The style is the compiled fallback: the landmark builder replaces or decorates the massing, so
a Gothic hall can carry `MODERN_GLASS` here and still draw as itself.

| Tile | Index | `landmarkId` | Name | Height | Floors | Style | Area | `roofKind` |
|---|---:|---:|---|---:|---:|---|---:|---:|
| `1_-6` | 8 | 1 | Low Memorial Library | 40.9 m | 11 | 1 `PREWAR_APT` | 2,997 m² | 18 |
| `1_-6` | 2 | 2 | Butler Library | 37.1 m | 14 | 1 `PREWAR_APT` | 4,044 m² | 2 |
| `1_-6` | 24 | 3 | St. Paul's Chapel (Columbia) | 39.3 m | 7 | 1 `PREWAR_APT` | 786 m² | 10 |
| `1_-6` | 72 | −14 | Whittier Hall (Teachers College) | 44.1 m | 11 | 1 `PREWAR_APT` | 1,637 m² | 0 |
| `1_-7` | 7 | 4 | Interchurch Center (id 4 is the Riverside Church point) | 73.9 m | 19 | 1 `PREWAR_APT` | 2,857 m² | 33 |
| `1_-7` | 15 | 5 | General Grant National Memorial | 46.9 m | 1 | 8 `CIVIC_STONE` | 718 m² | 0 |
| `1_-5` | 105 | 6 | Cathedral of St. John the Divine | 51.4 m | 14 | 9 `CHURCH` | 9,189 m² | 1 |
| `3_-8` | 33 | 7 | Shepard Hall (City College) | 50.6 m | 13 | 3 `MODERN_GLASS` | 11,169 m² | 56 |
| `3_-6` | 282 | −8 | Apollo Theater | 20.0 m | 5 | 8 `CIVIC_STONE` | 1,391 m² | 0 |
| `3_-6` | 203 | −9 | Hotel Theresa | 10.4 m | 2 | 10 `RETAIL_STRIP` | 2,074 m² | 0 |
| `3_-6` | 373 | −10 | A. C. Powell Jr. State Office Building | 26.1 m | 7 | 8 `CIVIC_STONE` | 1,080 m² | 16 |
| `4_-7` | 387 | −12 | Schomburg Center | 23.3 m | 6 | 8 `CIVIC_STONE` | 1,386 m² | 16 |
| `4_-8` | 460 | 13 | Abyssinian Baptist Church | 19.7 m | 6 | 1 `PREWAR_APT` | 450 m² | 0 |

Two rows show that the tile's `floors` is not the raw PLUTO value. Low Memorial Library is `numfloors = 7` in PLUTO but
11 here, because the classifier rejects 7 floors for 40.9 m (5.8 m per floor) and re-derives 11 from the height. Butler
Library's 14 survives because 37.1 m / 14 = 2.65 m per floor passes the same check.

::: warning Three landmark points are on the wrong footprint
Hotel Theresa's compiled record is a 10.4 m, two-storey shop row and the State Office Building's a 26.1 m block, because
`landmarkSpec.js` placed ids 9 and 10 beside their buildings; the registry's read-time overrides `ar32cTheresa` and
`ar32cStateOffice` move the landmark to the correct ring. Id 4 (Riverside Church, 40.81110 N, 73.96420 W) falls inside
the Interchurch Center's footprint `1_-7:7` (73.9 m, 19 floors); the church's own record is `1_-7:80` (118.0 m, 481
Riverside Drive) with `landmarkId` 0. A positive id replaces the massing, a negative id decorates it, so the renderer
draws the Riverside massing on the Interchurch Center and leaves the church as compiled. The USD export carries the same
`landmarkId`, so the wrong footprint travels into USD until the tiles are recompiled.
:::

## Get the whole city

The repository carries `index.json` and the 24 block shards (2.2 MB). The other 3,508 shards are published as the
Hugging Face dataset [`visionq-anon-2026/valdrada-nyc-building-meta`](https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc-building-meta),
one `cells/<cx>_<cz>.tar.gz` per 2,048 m cell group plus a `MANIFEST.json` with the size and sha256 of every archive and
shard:

```bash
uv run --with huggingface_hub python tools/metadata/fetch_building_meta.py                # every tile
uv run --with huggingface_hub python tools/metadata/fetch_building_meta.py --tiles=-3_7   # the archive that holds one tile
python3 tools/metadata/fetch_building_meta.py --check [--deep]                            # verify what is installed
```

The download is resumable (staged in `out/cache/building_meta_hf/`), checked against the manifest, then extracted into
`data/data/buildings_meta/`. `--tiles` takes tile keys or `block` and installs every shard of the archives that hold
them; the tile key after `--tiles` needs `=`, because it starts with `-`. `tools/metadata/push_building_meta.py` packs
and uploads the folder.

A query fails with `no_building_metadata` when it names a tile without an installed shard (`tile`, `id`/`ids`, or the
tile that holds a `center` or `contains` point); the message carries the fetch command. Any other tile the query would
have searched (a loaded tile, or a neighbour reached only through its buildings' box) is skipped and listed in the
answer's `missing`, and the Python calls raise a warning. One query reaches at most 64 tiles (`MAX_QUERY_TILES`); more
is a `bad_request`. `tile_to_usd.py` prints a note and writes no `valdrada:*` identity for a tile without a shard.

## Rebuild the sidecar

Rebuild when the tiles are recompiled, so `(tile, index)` still points at the same footprint, or when a newer MapPLUTO
release is wanted. The builder needs `numpy` and `shapely` and access to NYC's ArcGIS feature services; it runs outside
the repository tree on this workstation, like the other `uv` tools
([How to export the city to USD](/how-to/export-usd#start-the-exporters-outside-the-repository-tree)):

```bash
cd /tmp
nice -n 10 ~/.local/bin/uv run --no-config --no-project --with shapely --with numpy \
    python -u /media/ubuntu_data/self-project/valdrada/tools/metadata/build_building_meta.py --jobs 3
```

That is every tile of `data/tiles/manifest.json`; `--tiles block` builds the 24 Harlem tiles only. A fresh run takes
about 25 minutes. It runs four stages, each resumable:

| Stage | What it does | Where it keeps its work |
|---|---|---|
| `fetch` | both layers whole, 2,000 features a page keyed on `OBJECTID`, one request at a time per layer with `--pause` between: about 540 footprint and 430 MapPLUTO pages | `out/cache/building_metadata/city/*.json.gz`; a cached page is never requested again |
| `bin` | the cached pages binned into 2,048 m cells | `.../city/cells/*.pkl` |
| `join` | per cell, in `--jobs` processes, one shard per tile | `data/data/buildings_meta/<tile>.json`, stats in `.../city/stats/` |
| `index` | `index.json` and the match report from the stats of every shard present | `index.json`, `match_report.json` |

| Option | Default | Meaning |
|---|---|---|
| `--tiles` | `all` | `all`, `block`, or comma-separated tile keys |
| `--stage` | `all` | one of `fetch`, `bin`, `join`, `index` |
| `--jobs` | 3 | join processes |
| `--pause` | 0.3 | seconds between two page requests of a layer |
| `--force` | off | join tiles that already have a shard again |
| `--refresh` | off | pull the raw layers again instead of using the cache |
| `--tiles-dir` | `data/tiles` | the compiled `t_<ix>_<iz>.bin` tiles to read |
| `--cache` | `out/cache/building_metadata` | raw pages and binned cells; never committed |
| `--footprint-layer` | `auto` | `auto` and `oti` read the official OTI layer; `mirror` selects an older third-party mirror (`services2` `NYC_Building_Footprint`, owner unverified) whose attribute names differ |
| `--out` | `data/data/buildings_meta` | the shard directory the core and the USD exporter read |
| `--report` | `out/spikes/building_metadata/match_report.json` | city, borough and block totals, the tiles under 95 %, class counts, the unmatched list |

The two layers are NYC's public ArcGIS feature services: the official OTI layer `BUILDING_view`
(`services6.arcgis.com/yG5s3afENB5iO9fj`, organisation `maps.nyc.data`) for footprints, and the Department of City
Planning's `MAPPLUTO` service (`services5.arcgis.com/GfwWNkhOj9bNBqoJ`) for the lots. The same datasets are on Socrata
(`5zhs-2jue` footprints, `64uk-42ks` PLUTO), whose endpoints answer 403 from this workstation. The tool resolves hosts to IPv4 only. A run from
a complete cache joins nothing and ends with:

```text
index: 3532 tiles, 1085937 buildings, shards 299.9 MB; footprint match 1081184/1085937 = 99.56 %; lot only 4657; unmatched 96
```

A partial rebuild (`--tiles block`, or a list) merges into the existing `index.json`: the entries of the tiles it did not
rebuild, including tiles whose shard is not installed, and the class rows of their buildings are kept; only the rebuilt
tiles' entries are replaced, and the totals are recomputed over all entries. `match_report.json` covers the tiles joined
in that run.

The index (`version` 3, 338 KB) holds the row field names, the class and land-use tables, the totals and, per tile, the
building count, the match counts and the buildings' bounding box (the core's spatial lookup). Its `sources` block
records each service's URL, layer, `lastEditDate`, feature count and owner, the MapPLUTO release, DCP's disclaimer, the
licence line and the build date. A shard is `{"tile": "1_-5", "rows": [[...]]}`, rows in the index's field order, 85 KB
on average.

The core reads `index.json` when a session starts and logs the totals with `building metadata: … buildings indexed in …
tiles, … shards installed (read on demand)`. A tile's shard is read on the first query that reaches it; the last 256
shards stay in memory (`MAX_SHARDS`). A query that names no tile or place searches the tiles the core has loaded (its
streamer's near ring), so `World.get_buildings(use="hospital")` returns the hospitals round the spectator;
`tile=[...]`, `near=` and `get_building_at` reach any tile. After a rebuild, restart the core so it reloads
`index.json`, and re-export any USD tile whose `valdrada:*` attributes you need to refresh.

## Licences and attribution of the two sources

| Source | Provider | Licence | Notice |
|---|---|---|---|
| NYC Building Footprints (`5zhs-2jue`): `NAME`, `BIN`, `BASE_BBL`, `MAPPLUTO_BBL`, `CONSTRUCTION_YEAR`, outlines | NYC Office of Technology and Innovation (OTI, formerly DoITT), layer `BUILDING_view` on the `maps.nyc.data` ArcGIS organisation; last edited 2026-12-06, 1,082,865 features | NYC Open Data terms of use; no use restrictions | attribute the City of New York |
| MapPLUTO, release 26v3: `BldgClass`, `LandUse`, `Address`, `YearBuilt`, `NumFloors` | NYC Department of City Planning (Information Technology Division), service `MAPPLUTO`; last edited 2026-11-23, 856,677 features | NYC Open Data terms of use; no use restrictions | attribute the City of New York; DCP's disclaimer below |

DCP's disclaimer, recorded in the sidecar: “MapPLUTO is provided by the NYC Department of City Planning for informational
purposes only; DCP does not warrant its completeness, accuracy, content or fitness for any purpose.” The completeness
and accuracy figures on this page are Valdrada's join statistics, not a statement about the city data. The sidecar's
`sources.licence` field says: “NYC Open Data terms of use; attribution to the City of New York”. A suggested credit
line: “Building data: City of New York, Office of Technology and Innovation (Building Footprints) and Department of City
Planning (MapPLUTO), NYC Open Data.” The `class_description` strings are the department's published classification
codes; the plain-words `use` labels and the landmark-registry names are this project's.

Every other source of the project, for context:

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
`raw/` is not checked in. The two layers were pulled on 2026-12-10 and the index built on 2026-12-12: footprints last
edited 2026-12-06, MapPLUTO release 26v3 last edited 2026-11-23. Another pull can differ by a few records, and so can a BIN: the
BIN of the hospital `1_-5:39` is 1090071 in the official layer, where an earlier third-party mirror gave 1084028. The
earlier survey (`out/spikes/building_metadata/REPORT.md`, 2026-12-08, PLUTO 26v2) counted 5,900 live footprints in the
24 tiles against the 5,845 compiled records; the sidecar is keyed to the compiled records. The compiled tile counts,
landmark ids, tower rows and USD attributes above are read from this checkout and are exact for it.
:::

## Related

- [How to find buildings](/how-to/query-buildings): queries, the nearest building, the building under a pixel, and the USD attributes.
- [Reference: Python API, Map](/reference/python-api/map#buildings): every call, parameter and attribute.
- [Data sources and provenance](/data/sources): the per-dataset table with the same “where it lands” column.
- [Licensing](/data/licensing): the terms and the MetaHuman restriction.
- [Explanation: tile translation](/explanation/conversion/tiles): the CTL1 record layout and the converter.
- [Reference: USD scene layout](/reference/usd-scene-layout): the prim tree and attributes.
