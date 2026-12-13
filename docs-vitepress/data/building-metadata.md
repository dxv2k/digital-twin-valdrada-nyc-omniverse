---
title: What we know about each building
kind: data
---

# What we know about each building

**Short answer.** Every one of the **1,085,937** compiled buildings of the city's 3,532 tiles can be asked what it is. The
building sidecar, `client/public/data/buildings_meta/` (an `index.json` and one shard `<tile>.json` per tile), joins each
compiled building to the city's own records (the official NYC building footprint layer and MapPLUTO): **1,081,184
(99.56 %)** match a NYC building footprint and so carry a **BIN**, **BBL**, address, year and, for most of the 2,274 named ones,
the footprint's **name**; **4,657** match only the tax lot that holds them (a BBL and the PLUTO facts, no BIN); **96** match
nothing. PLUTO supplies the **building class** and the plain-words **use** for **1,085,521 (99.96 %)**. The Harlem block's
5,845 buildings keep their figures below (99.64 %; 92 named). The core serves it as `map.get_buildings`
(`World.get_buildings`, `get_building`, `get_building_at` in Python, see [Reference: Python API, Map](/reference/python-api/map#buildings)),
reading a tile's shard when a query reaches that tile, and `tile_to_usd.py` writes five of the fields onto each building prim.

The shards are **300 MB** for the city, so git carries only `index.json` and the 24 Harlem block shards (2.2 MB). The rest are
[downloaded](#get-the-whole-city) (86 MB, one command, no account) or [built](#rebuild-the-sidecar) (about 20 minutes to pull
the two layers, 5 minutes to join them). A tile whose shard is not installed answers `no_building_metadata`, never an empty
match.

The compiled 44-byte **tile record still carries none of this**, and it should not: the tile is a rendering format with
no BIN, BBL or address to join on, so the identity lives beside it, keyed by `(tile, index)`. [Why the tile has no
such fields](#why-the-tile-has-no-such-fields) says why; [How to find buildings](/how-to/query-buildings) shows the queries.

![The 44-byte building record, the raw sources it comes from, and what each consumer receives](/diagrams/data-building-record.svg)

*The raw inputs and the compiled 44-byte record, as the compiler writes them. The record's outputs (the tile, the USD
prim's geometry attributes, the renderers) carry `floors`, `style`, height and `landmarkId` and no name, address, BIN, BBL
or class. The sidecar is the route around that: it is built after the tiles, from the same two city layers, and is read
by the core and the USD exporter.*

## The fields

Each field of a `Building` (`PythonAPI/spatialtwin/world.py`), what it is, and where it comes from. Counts are over the
5,845 buildings of the Harlem block; the city's counts are in [the city table](#the-whole-city-measured).

| Field | What it is | Source | Present on |
|---|---|---|---:|
| `id`, `tile`, `index` | `<tile>:<index>`, the compiled record's position; the USD prim is `/Tile/Buildings/B<index:04d>` | the compiled tiles | 5,845 |
| `name` | The building's name (`"Plimpton Hall"`) | NYC footprint layer `NAME` (`name_source` = `footprint`); else the landmark registry `client/src/shared/landmarkSpec.js` (`landmark`) | 92 (84 + 8) |
| `bldgclass` | PLUTO building class (`I1`, `Y2`, `W1`) | MapPLUTO `BldgClass`, through the footprint's BBL or, failing that, the lot under the building (`pluto_join`) | 5,837 |
| `class_description` | The class's official text (`Hospital, sanitarium, mental institution`) | NYC Planning's building classification codes, `tools/metadata/pluto_classes.py` | 5,837 |
| `use` | A plain-words use: `hospital`, `police station`, `church, synagogue or chapel` | derived from the class: full code first, then its first letter | 5,837 |
| `landuse`, `landuse_label` | PLUTO land-use code (`08`) and name (`Public facilities and institutions`) | MapPLUTO `LandUse` | 5,834 |
| `bin` | NYC Building Identification Number | footprint `BIN`; a borough's placeholder `x000000` becomes none | 5,824 |
| `bbl` | Borough-block-lot tax lot number | footprint `MAPPLUTO_BBL`, else `BASE_BBL`; for a lot-only match, the lot that holds the building | 5,843 |
| `address` | Street address as PLUTO writes it | MapPLUTO `Address` | 5,832 |
| `year` | Year built | footprint `CONSTRUCTION_YEAR`, else MapPLUTO `YearBuilt` | 5,784 |
| `floors`, `height`, `base_height` | Floors, roof height and base elevation as the renderers draw them | the compiled record (`floors`, `height`, `baseY`) | 5,845 |
| `location`, `transform`, `bounding_box`, `area` | Footprint centroid, the same point as a `Transform`, axis-aligned box in world coordinates, footprint area in m² | the compiled footprint, in the API's ENU metres | 5,845 |
| `footprint`, `holes` | The outer ring and the courtyard rings (only on request; rings are not closed) | the compiled footprint | 5,845 (125 with courtyards) |
| `match` | `footprint`, `lot` or none: how the identity was found | the join below | 5,845 |
| `pluto_join` | `bbl`, `lot` or none: how the PLUTO facts were joined | the join below | 5,845 |

`floors` and `height` are the compiled values, not PLUTO's: Low Memorial Library is `numfloors = 7` in PLUTO and 11 here,
because the compiler rejects 7 floors for 40.9 m and re-derives the count from the height.

### Coverage, measured

The Harlem block's figures, from the block tiles of `out/spikes/building_metadata/match_report.json` (`block`); they are the same
in the whole-city build as in the 24-tile one, and are re-derived from the live core with `World.get_buildings(tile=<the 24 tiles>)`.

| Measure | Count | Share |
|---|---:|---:|
| Compiled buildings | 5,845 | 100 % |
| Matched to a city footprint (`match = "footprint"`) | 5,824 | 99.64 % |
| Matched to a tax lot only (`match = "lot"`) | 19 | 0.33 % |
| Unmatched (`match` is none) | 2 | 0.03 % |
| With a PLUTO building class | 5,837 | 99.86 % |
| … PLUTO facts joined by the footprint's BBL (`pluto_join = "bbl"`) | 5,819 | |
| … joined through the lot under the building (`pluto_join = "lot"`) | 19 | |
| … no PLUTO lot (`pluto_join` is none) | 7 | |
| With a BIN | 5,824 | 99.64 % |
| With a BBL | 5,843 | 99.97 % |
| With a name | 92 | 1.57 % |
| … name from the footprint layer | 84 | |
| … name from the landmark registry | 8 | |
| With courtyards (`holes`) | 125 | |
| Distinct tax lots (BBLs) | 5,195 | |
| Raw footprints pulled, with a 100 m margin round the block | 6,468 | |
| MapPLUTO lots pulled | 6,091 | |

Names are rare because the city rarely names a building: the footprint layer's `NAME` is set on 2,247 of 1,082,964
footprints citywide (0.21 %) and on 84 of the block's 5,845 compiled buildings (1.4 %). A building with no name still
has a use, an address and a BIN, which is what most queries need.

### The whole city, measured

From `out/spikes/building_metadata/match_report.json` (the report of the whole-city run, built 2026-12-12 from the footprint
layer edited 2026-12-06, 1,082,865 footprints, and MapPLUTO `26v3`, 856,677 lots). A borough is the first digit of the
building's BBL; a building with no BBL takes the borough of the tax lot within 50 m of it.

| Borough | Compiled buildings | Matched to a footprint | Rate | Lot only |
|---|---:|---:|---:|---:|
| Manhattan | 45,623 | 45,144 | 98.95 % | 443 |
| Bronx | 104,213 | 103,960 | 99.76 % | 252 |
| Brooklyn | 332,612 | 329,713 | 99.13 % | 2,856 |
| Queens | 461,349 | 460,339 | 99.78 % | 1,001 |
| Staten Island | 142,133 | 142,028 | 99.93 % | 105 |
| No tax lot within 50 m | 7 | 0 | 0 % | 0 |
| **City** | **1,085,937** | **1,081,184** | **99.56 %** | **4,657** |

Unmatched: 96. With a BIN 1,081,177, a BBL 1,085,841, a PLUTO class 1,085,521; PLUTO joined by BBL 1,080,535, by the lot under
the building 5,091, none 311. With courtyards 1,624.

**174 tiles are under 95 %** (7,054 buildings, 995 of them not matched to a footprint); 103 of those tiles hold fewer than 30
buildings (coast and water-edge tiles, where the compiled set is a few gap-fill structures). The unmatched share is almost
all *lot-only* buildings (the compiled footprint overlaps no city footprint but lies in a tax lot): small (median 55 m², 5.7 m
high), the OpenStreetMap gap-fill. The big low tiles are places where the city footprint layer is thin and PLUTO's class says
why: Governors Island (`-9_20`, 54 buildings, 7 %, every lot-only one class `Y`, government), the cemeteries (Green-Wood
`-4_27` 66 %, `-4_28` 0 %, `-3_29` 84 %; Queens `13_19`, `14_19`, `17_14`: the lot-only ones are class `Z`, miscellaneous,
mausoleums and sheds), Staten Island industrial yards (`-34_33`, `-38_38`: classes `G`, `F`) and the new-build districts of
Long Island City (`4_5` 93 %, `5_6` 94 %: hotel and vacant-lot classes, footprints newer or older than the layer). The cause is
read from the class of the lot-only buildings and the tile's location, not checked against another source. The full list,
with each tile's counts, is `tiles_under_95_percent` in the report.

### The 2 unmatched and the 19 lot-only (Harlem block)

| Group | Count | What the building has | What it lacks |
|---|---:|---|---|
| `match = "footprint"` | 5,824 | BIN, BBL, name where mapped; address 5,813, class 5,818, year 5,774 | class on 6, land use on 9, address on 11 and year on 50: MapPLUTO has no lot or a blank field there |
| `match = "lot"` | 19 | BBL, class, land use, address; year on 10 | BIN and name: the compiled footprint comes from the OpenStreetMap gap-fill, not the city layer, so it overlaps no city footprint, but its representative point lies inside a lot |
| none | 2 | floors, height, base elevation, centroid, box, area | everything else |

The two unmatched buildings are `4_-4:255` (a 1,056 m², 12.2 m, 4-floor building at 40.797085 N, 73.944857 W) and
`4_-4:256` (996 m², 6.5 m, 2 floors, at 40.799676 N, 73.942972 W), both in the block's north-east tile `4_-4`. They
overlap no city footprint and no MapPLUTO lot holds their representative point, so `name`, `bldgclass`, `use`, `bin`, `bbl`,
`address` and `year` are all `None`. They keep every geometry field. Why the city layers have nothing there was not
investigated.

## How the join works

The tiles are the only thing a runtime sees, so the sidecar matches them in space (`tools/metadata/build_building_meta.py`):

1. Read every compiled building's footprint from `client/public/tiles/t_<ix>_<iz>.bin` (the `bldg`, `bldgXZ` and `bholes`
   sections) and move it into world metres.
2. Pull the city's building footprints (the official OTI `BUILDING_view` layer) and MapPLUTO lots, every page of both layers,
   cached once; the raw features are binned into 2,048 m cells (with a 128 m margin) so a join reads one cell, never the city.
3. For each compiled building, pick the footprint that overlaps it most. It matches when the overlap is at least 30 % of
   the compiled footprint or 50 % of the raw one (`match = "footprint"`); take BIN, BBL, name and construction year from it.
4. Join its BBL to MapPLUTO for class, land use, address and, when the footprint has no year, `YearBuilt`
   (`pluto_join = "bbl"`). When the footprint's BBL is not a MapPLUTO lot, as with a condominium's billing BBL, the lot
   under the building's representative point supplies those facts (`pluto_join = "lot"`); the BBL stays the footprint's.
5. A building with no footprint match takes the MapPLUTO lot that holds its representative point (`match = "lot"`): BBL and
   PLUTO facts, no BIN, no name.
6. A building with a landmark id and no footprint name takes the registry's name (`name_source = "landmark"`).
7. Write the centroid, the box, the outer ring and the courtyard rings in the API's ENU frame (x east, y north, from
   40.7831 N, 73.9712 W; `z` is the base elevation), keyed `<tile>:<index>`. Rings are not closed, and a point is in the
   building when it is inside an odd number of rings, so a courtyard is outside it.

The key is the compiler's `t.bldg.push` order, the same key `segRender` and the cell sidecar use, so `1_-5:39` is record 39
of tile `1_-5` and USD prim `B0039`. Tiles are joined independently (a cell's 4 x 4 tiles in one worker, a pool of three),
and a tile whose shard exists is not joined again, so an interrupted run resumes.

## Use: what PLUTO says and what the tile style hides

PLUTO's `bldgclass` is the field that states what a building is for, and it is specific: `Y1` fire department, `Y2`
police department, `I1` hospital, `W1` public school, `M1` church, `K2` multi-storey retail, `O3` office of 7 to 19
storeys. `classify.mjs` switches on its first letter to choose a facade look, and several unrelated uses share one:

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

A hospital and a police station of the same era and size can be byte-identical in `style`, `flags` and `roofKind`, so the
tile alone cannot tell them apart; the sidecar can. The block's facility classes, counted from the sidecar:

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
| `H8` | dormitory | 24 | 1 `PREWAR_APT` or 3 `MODERN_GLASS` |
| `Z3` | post office | 4 | 0 `TENEMENT` (up to 60 m) or 3 `MODERN_GLASS` (above); `classify.mjs` has no `Z` case |

Styles are the class branch of `classify.mjs`; a FISP wall material or an OSM `building:colour` can still override a
particular building's style or tint. The counts are of compiled buildings, a few fewer than the raw footprints
(`W1` 31 here, 34 footprints) because the compiler merges and drops some.

`use` is derived and coarse by design. `use="hospital"` is a substring of the label and also returns the building whose use is
`hospital staff housing` (class `I4`): 7 buildings against 6 for `bldgclass="I1"`. Filter on the class for an exact kind.

### Real rows

Buildings read back from the running core. Heights are the compiled roof heights in metres.

| Name | id | BIN | BBL | Address | Class | Year | Floors | Height m |
|---|---|---:|---:|---|---|---:|---:|---:|
| Plimpton Hall | `2_-6:14` | 1059521 | 1019630030 | 1235 AMSTERDAM AVENUE | `H8` dormitory | 1968 | 15 | 43.3 |
| Butler Library | `1_-6:2` | 1082165 | 1018860001 | 1100 AMSTERDAM AVENUE | `W6` college or university | 1912 | 14 | 37.1 |
| Low Memorial Library | `1_-6:8` | 1084472 | 1019730001 | 530 WEST 120 STREET | `W6` college or university | 1901 | 11 | 40.9 |
| Casa Italiana | `1_-6:89` | 1059496 | 1019610037 | 1161 AMSTERDAM AVENUE | `W6` college or university | 1927 | 6 | 31.2 |
| Cathedral of St. John the Divine | `1_-5:105` | 1082706 | 1018650001 | 1021 AMSTERDAM AVENUE | `M1` church, synagogue or chapel | 1900 | 14 | 51.4 |
| JHS 119 | `2_-5:109` | 1089094 | 1018300047 | 252 WEST 115 STREET | `W1` public school | 1992 | 5 | 18.6 |
| none | `2_-7:19` | 1076682 | 1019820038 | 518 WEST 126 STREET | `Y2` police station | 1969 | 4 | 13.3 |
| none | `1_-5:39` | 1090071 | 1018660001 | 1091 AMSTERDAM AVENUE | `I1` hospital | 1954 | 13 | 58.1 |

The last two have no footprint name and are public facilities; the class is what says so.

## Names

| Name source | Buildings in the block | What the name is |
|---|---:|---|
| Footprint layer `NAME` | 84 | the mapped building name, usually blank |
| Landmark registry (`landmarkSpec.js`) | 8 | the building's public name (Apollo Theater, Hotel Theresa, Schomburg Center) |
| `fk/specs/*.js` frontage specs | 163 specs keyed to distinct footprints (216 across all loaded files) | shopfront names, not the building's; runtime only, not in the sidecar |
| OSM gap-fill `name` | unmeasured | not used: the compiler drops it and the sidecar does not read OSM |
| `client/public/data/landmarks.json` | 59 citywide, 5 in the block | a far-LOD geometry sidecar, not a per-building query |

The frontage specs describe ground floors (“Nelson Cleaners”, “Good Health Family Pharmacy”) and answer “what is on the
ground floor?” better than “what is this building?”.

## What the API and USD expose

| Surface | Building identity fields | Name | Use |
|---|---|---|---|
| Python `World.get_buildings`, `get_building`, `get_building_at` | every field above, as `Building` | yes | yes |
| Core request `map.get_buildings` | the same fields, plus `footprint` on request | yes | yes |
| USD building prim `/Tile/Buildings/B<index:04d>` (the wall mesh, or the `_Store` mesh when it has no wall) | custom attributes `valdrada:name`, `valdrada:bldgclass`, `valdrada:use`, `valdrada:bin`, `valdrada:bbl` (strings, `""` where the city has none), beside the un-namespaced `buildingId`, `landmarkId`, `floors`, `style`, `roofKind`, `flags`, `height`, `baseY`, `area` and the facade attributes | yes | yes |
| USD roof meshes `/Tile/Buildings/Roof_<membrane>` | roofs are merged per membrane, so each carries a per-face integer primvar `primvars:valdrada:buildingId`, the building index that resolves a roof hit to `/Tile/Buildings/B<id>` | no | no |
| Python `Map` | none: waypoints, junctions, routes and spawn points | no | no |
| Python `ObjectLabel` | `class_name` is always `building` | no | no |
| Cell sidecar | `key`, `tile`, `bid`, `style`, `ring`...; `bin`/`bbl` declared but not written | no | no |
| Tower records | `year`, `cls`, `landuse`, `floors` for 371 buildings of 30 m or more | no | a class |

`tile_to_usd.py` reads the sidecar by default (`--building-meta ""` omits it), and a tile exported before the sidecar
existed has no `valdrada:*` building attributes. The older un-namespaced attributes stay as they were, because
`label_semantics.py` and the Omniverse client read them. The core and the USD exporter read the same file, so a prim's
`valdrada:bbl` equals `Building.bbl` for the same `<tile>:<index>`.

The whole-city USD export (`out/usd_full/`, [Get the whole-city USD export](/how-to/get-the-whole-city-usd)) joins the same
sidecar while converting, so its building prims carry `valdrada:bin` on 99.56 % of the 1,085,937 buildings and
`valdrada:bbl` on 99.99 %, the BIN and BBL counts of [the city table](#the-whole-city-measured). Static scenery in that
export is class-labelled only, so a building's identity in a stream-mode capture comes through `get_building_at` and
`get_buildings`, not through the instance plane.

## Why the tile has no such fields

The compiled `bldg` record is exactly 44 bytes: `start` u32, `len` u16, `landmarkId` i16, `baseY` f32, `height` f32,
`floors` u8, `style` u8, `r/g/b` u8, `roofKind` u8, `flags` u8, `lit` u8, `floorH` f32, `winW` f32, `storeH` f32,
`blind` u32, `area` u16, `colorVar` u8, `frontIdx` u8. The writer is `compile.mjs:5842-5859`; the reader's dtype is
`tile_to_usd.py:118-127`. `lit` is a per-building night-lighting seed, not an occupancy estimate.

The compiler reads the building class, land use, year, address, BIN and BBL while it builds a record, then spends them on
`style`, `flags`, `roofKind` and `storeH` and discards the strings:

| Field | Raw | Compiled tile | Rendered |
|---|---|---|---|
| Height | `height_roof` (ft) | `bldg.height` (m) | yes |
| Ground datum | `ground_elevation`, carved terrain | `bldg.baseY` | yes |
| Floors | PLUTO `numfloors`, else height / 3.2 | `bldg.floors` (u8) | window rows |
| Year built | `yearbuilt`, `construction_year` | chooses `style`, `flags`, `roofKind`; **not stored** | no |
| Building class | PLUTO `bldgclass` | first letter chooses `style`, `flags`, `storeH`; **string not stored** | no |
| Land use | PLUTO `landuse` | chooses the storefront or frame-house branch; **not stored** | no |
| Wall material | FISP `exterior_wall_material_s_` by BIN | overrides `style` and `r/g/b`; **token not stored** | tint |
| Address, owner | PLUTO `address`, `ownername` | **not stored** (the owner is not even fetched) | no |
| BIN, BBL | footprint `bin`, `mappluto_bbl` | **not stored** | no |
| Name | footprint `NAME`, OSM `name` | `bldg.landmarkId` only | no |
| OSM colour | `building:colour`, matched by centroid within 22 m | `bldg.r/g/b` | wall tint |
| Historic district | PLUTO `histdist` | gates the outer-borough frame-house rule; **not stored** | no |
| Style, roof, flags, window light | derived | `style` (0 to 15), `roofKind`, `flags`, `lit` | yes |
| Street-facing edge | nearest road | `frontIdx` | hero door |
| Area | footprint polygon | `bldg.area` (u16 m², capped at 65,000) | no |

The record is a fixed-size layout read by the compiler, `tile_to_usd.py`, the web client and the renderers, and nothing in
it holds a string, so the identity is kept beside the tile and the tile format does not change. The sidecar is keyed by
`(tile, index)`, which stays valid only while the tile's record order does: recompile a tile and rebuild the sidecar with it. The cell sidecar *specifies* `bin` and `bbl` fields but the page baker that writes
`cell.json` does not fill them (`client/src/cells/bakeLib.js:580-582`).

## The 24-tile block, measured (compiled tiles)

The block is the 5 x 5 ring around W 120th St and Amsterdam Ave less the absent position `0_-8`: 24 tiles, tile `2_-6`
at its centre. These rows are recomputed by parsing the `bldg` section of the 24 checked-in `t_*.bin` tiles and applying
the masks shown.

| Measure | Count | Where it comes from |
|---|---:|---|
| Compiled buildings | 5,845 | sum of `b` in `client/public/tiles/manifest.json` |
| Compiled buildings with a landmark id | 13 (0.22 %) | `bldg.landmarkId ≠ 0` |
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

## Get the whole city

A fresh clone has `index.json` (which lists every tile of the city) and the 24 block shards. Install the other 3,508 shards
from the public dataset [`visionq-anon-2026/valdrada-nyc-building-meta`](https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc-building-meta)
(86 MB: one `cells/<cx>_<cz>.tar.gz` per 2,048 m cell group, 273 archives, and a `MANIFEST.json` with the size and sha256 of
every archive and every shard):

```bash
uv run --with huggingface_hub python tools/metadata/fetch_building_meta.py               # every tile
uv run --with huggingface_hub python tools/metadata/fetch_building_meta.py --tiles -3_7   # the archive that holds one tile
python3 tools/metadata/fetch_building_meta.py --check [--deep]                            # verify what is installed
```

The download is resumable (staged in `out/cache/building_meta_hf/`), checked against the manifest, then extracted into
`client/public/data/buildings_meta/`. `--tiles` takes tile keys or `block` and installs every shard of the archives that
hold them. The maintainers publish with `tools/metadata/push_building_meta.py`, which packs the shards and uploads the
folder. Restart a running core afterwards: it counts the installed shards at start (a shard that appears later is read
on the next query that reaches its tile).

What an uninstalled tile does: a query that **names** the tile (`tile=`, an id), or whose `near` point or
`get_building_at` location lies **inside** it, fails with `no_building_metadata` and the fetch command in its message.
Every other uninstalled tile the query would have searched (a neighbour that only reaches the query through the box of its
buildings, or a loaded tile when the query names nothing) is skipped and listed in the answer's `missing`; the Python calls
warn. So on a fresh clone every query inside the Harlem block answers, and a query beyond it says what is missing. One query
reaches at most **64 tiles** (a `near` radius of about 2 km in the dense city, or a list of 64 tiles): more is a
`bad_request` that names the cap, so a stray `radius=50000` cannot read the city's 300 MB. `tile_to_usd.py` prints a note and writes no `valdrada:*` identity for such a tile.

## Rebuild the sidecar

Build the shards yourself when the tiles are recompiled, so that `(tile, index)` still points at the same footprint, or when you want a newer MapPLUTO release. It
needs `numpy` and `shapely` and network access to NYC's ArcGIS feature services; run it outside the repository tree on
this workstation, like the other `uv` tools
([How to export the city to USD](/how-to/export-usd#start-the-exporters-outside-the-repository-tree)):

```bash
cd /tmp
nice -n 10 ~/.local/bin/uv run --no-config --no-project --with shapely --with numpy \
    python -u /media/ubuntu_data/self-project/valdrada/tools/metadata/build_building_meta.py --jobs 3
```

That is every tile of `client/public/tiles/manifest.json`; `--tiles block` builds the 24 Harlem tiles only (the unit tests'
block expectations hold for either). It runs four stages, each resumable:

| Stage | What it does | Where it keeps its work |
|---|---|---|
| `fetch` | both layers whole, 2,000 features a page keyed on `OBJECTID`, one request at a time per layer with `--pause` (0.3 s) between: about 540 footprint and 430 MapPLUTO pages, 20 minutes | `out/cache/building_metadata/city/*.json.gz`; a cached page is never requested again |
| `bin` | the pages binned into 2,048 m cells | `.../city/cells/*.pkl` |
| `join` | per cell, in `--jobs` processes, one shard per tile | `client/public/data/buildings_meta/<tile>.json`, stats in `.../city/stats/` |
| `index` | `index.json` and the match report from the stats of every shard present | `index.json`, `match_report.json` |

| Option | Default | Meaning |
|---|---|---|
| `--tiles` | `all` | `all`, `block`, or comma-separated tile keys |
| `--stage` | `all` | one of `fetch`, `bin`, `join`, `index` |
| `--jobs` | 3 | join processes |
| `--pause` | 0.3 | seconds between two page requests of a layer |
| `--force` | off | join tiles that already have a shard again |
| `--refresh` | off | pull the raw layers again instead of using the cache |
| `--tiles-dir` | `client/public/tiles` | the compiled `t_<ix>_<iz>.bin` tiles to read |
| `--cache` | `out/cache/building_metadata` | raw pages and binned cells; never committed |
| `--footprint-layer` | `auto` | `auto` and `oti` read the official OTI layer; `mirror` selects the old third-party mirror (`services2` `NYC_Building_Footprint`, owner unverified), whose attribute names differ. Use `oti` unless the service is unreachable |
| `--out` | `client/public/data/buildings_meta` | the shard directory the core and the USD exporter read |
| `--report` | `out/spikes/building_metadata/match_report.json` | city, borough and block totals, the tiles under 95 %, class counts, the unmatched list |

The two layers are NYC's public ArcGIS feature services: the official OTI layer `BUILDING_view` (`services6.arcgis.com/yG5s3afENB5iO9fj`,
organisation `maps.nyc.data`) for footprints, and NYC Department of City Planning's own `MAPPLUTO` service
(`services5.arcgis.com/GfwWNkhOj9bNBqoJ`) for the lots. They publish the datasets that Socrata also serves (`5zhs-2jue` and
PLUTO); the Socrata endpoints answer `403` from this workstation. The tool resolves hosts to IPv4 only: this workstation's
IPv6 route to ArcGIS Online does not answer, and the default resolution waits minutes for it. A run from the cache (all stages
done) joins nothing and ends with the index line:

```text
index: 3532 tiles, 1085937 buildings, shards 299.9 MB; footprint match 1081184/1085937 = 99.56 %; lot only 4657; unmatched 96
```

A fresh pull or a newer MapPLUTO release moves the figures by a few records.

A partial rebuild (`--tiles block`, or a list) **merges into the existing `index.json`**: the entries of the tiles it did not
rebuild, including tiles whose shard is not installed, and the class rows of their buildings are kept; only the rebuilt
tiles' entries are replaced, and the totals are recomputed over all entries. (`match_report.json` covers the tiles joined
in that run.)

The index (`version` 3, 338 KB) holds the row's field names, the class and land-use tables for the classes that occur, the
totals, per tile the building count, match counts and the buildings' bounding box (the core's spatial lookup), and a
`sources` block that records, for each service, its URL, layer, `lastEditDate`, feature count and owner, the MapPLUTO
release (`26v3`), DCP's disclaimer, the licence line and the build date. A shard is `{"tile": "1_-5", "rows": [[...]]}`,
the rows in the index's field order, 85 KB on average. The core reads the index when a session starts and logs
`building metadata: 1085937 buildings in 3532 tile shards (read on demand)`; a tile's shard is read when a query reaches it,
and the last 256 stay in memory. A query that names no tile or place searches the tiles the core has loaded (its streamer's
near ring), so `World.get_buildings(use="hospital")` is the hospitals round the spectator; `tile=[...]`, `near=` and
`get_building_at` reach any tile. After a rebuild, restart the core and re-export any USD tile whose `valdrada:*`
attributes you need to refresh.

## Licences and attribution of the two sources

| Source | Provider | Licence | Notice |
|---|---|---|---|
| NYC Building Footprints (`5zhs-2jue`): `NAME`, `BIN`, `BASE_BBL`, `MAPPLUTO_BBL`, `CONSTRUCTION_YEAR`, outlines | NYC Office of Technology and Innovation (OTI, formerly DoITT), layer `BUILDING_view` on the `maps.nyc.data` ArcGIS organisation; last edited 2026-12-06, 1,082,865 features | NYC Open Data terms of use; no use restrictions | attribute the City of New York |
| MapPLUTO, release 26v3: `BldgClass`, `LandUse`, `Address`, `YearBuilt`, `NumFloors` | NYC Department of City Planning (Information Technology Division), service `MAPPLUTO`; last edited 2026-11-23, 856,677 features | NYC Open Data terms of use; no use restrictions | attribute the City of New York; DCP's disclaimer below |

DCP's disclaimer, recorded in the sidecar: “MapPLUTO is provided by the NYC Department of City Planning for informational
purposes only; DCP does not warrant its completeness, accuracy, content or fitness for any purpose.” The completeness
and accuracy figures on this page are Valdrada's own join statistics, not a statement about the city data.

The sidecar says so in its own `sources.licence` field: “NYC Open Data terms of use; attribution to the City of New
York”. A suggested credit line: “Building data: City of New York, Office of Technology and Innovation (Building
Footprints) and Department of City Planning (MapPLUTO), NYC Open Data.” The class descriptions in `class_description`
are the department's published building classification codes; the plain-words `use` labels and the landmark-registry
names are this project's. The landmark names are from the project's own registry (see [Licensing](/data/licensing)).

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
`data/raw/` is not checked in. The sidecar was built on 2026-12-10 from the live ArcGIS layers: footprints last edited
2026-12-06, MapPLUTO release 26v3 last edited 2026-11-23. Another pull can differ by a few records, and so can a BIN: the
BIN of the hospital `1_-5:39` is 1090071 in the official layer, where the earlier third-party mirror gave 1084028. The
earlier raw-source survey (`out/spikes/building_metadata/REPORT.md`, 2026-12-08, PLUTO 26v2) counted 5,900 live footprints
in the 24 tiles against the 5,845 compiled records; the sidecar is keyed to the compiled records. The compiled tile counts,
landmark ids, tower rows and USD attributes are read from this checkout and are exact for it.
:::

## Related

- [How to find buildings](/how-to/query-buildings): queries, the nearest building, the building under a pixel, and the USD attributes.
- [Reference: Python API, Map](/reference/python-api/map#buildings): every call, parameter and attribute.
- [Data sources and provenance](/data/sources): the per-dataset table with the same “where it lands” column.
- [Licensing](/data/licensing): the terms and the MetaHuman restriction.
- [Explanation: tile translation](/explanation/conversion/tiles): the CTL1 record layout and the converter.
- [Reference: USD scene layout](/reference/usd-scene-layout): the prim tree and attributes.
