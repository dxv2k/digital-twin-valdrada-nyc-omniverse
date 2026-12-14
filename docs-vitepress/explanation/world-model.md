---
title: The world model
kind: explanation
---

# The world model

The world model is the set of binary tile files in `data/tiles/`. `tools/pipeline/compile.mjs` writes them once from
public datasets (NYC Open Data, OpenStreetMap, USGS elevation). The core reads them for roads, ground surfaces and
building footprints; the converters in `tools/usd/` turn them into the OpenUSD export that the Omniverse renderer draws.

```mermaid
flowchart LR
  SRC["public datasets<br/>cached by tools/pipeline/fetch.mjs"] --> COMP["tools/pipeline/compile.mjs"]
  COMP --> NEAR["data/tiles/t_*.bin<br/>3,532 near tiles, 512 m"]
  COMP --> FAR["data/tiles/far_*.bin<br/>261 far tiles, 2,048 m"]
  NEAR --> SIM["core/world/simTile.mjs<br/>lanes, ground, footprints"]
  SIM --> CORE["core (tools/core/serve.mjs)"]
  NEAR --> META["tools/metadata/build_building_meta.py"]
  META --> BM["data/data/buildings_meta/<br/>one shard per tile"]
  BM --> CORE
  NEAR --> USD["tools/usd/*.py"]
  FAR --> USD
  USD --> OUT["out/usd (24 tiles)<br/>out/usd_full (whole city)"]
  OUT --> REND["Omniverse renderer"]
```

The compiler runs once per data release, not at simulation time. A run needs no network: the same tiles plus a seed
and a sequence of API calls give the same simulation ([The simulation core](/explanation/simulation-core#reproducing-a-run)).

## Frames

| Where | x | y | z | Units |
|---|---|---|---|---|
| Tiles, the core, the USD export, `render.state` | east | up | south | metres from the anchor 40.7831 N, 73.9712 W (`LAT0`, `LON0` in `sim/shared/geo.js`) |
| `spatialtwin` API | east | north | up | metres from the same anchor |

The API converts at the boundary (`fromThree` / `toThree` in `sim/api/bridge.js`). Latitude and longitude appear only
in `world.get_map().geolocation_to_location(...)` and its inverse. North is negative z in the tile frame. The USD
stages use the tile frame with Y up and 1 metre per unit; a tile prim is a translate plus its payload, and the layer
inside holds tile-local coordinates.

## Near tiles

A near tile is one file `data/tiles/t_<tx>_<tz>.bin`, a square of 512 m. `data/tiles/manifest.json` lists all 3,532 with
their building, road and furniture counts; they hold 1,085,937 buildings in total.

File layout: magic `CTL1` (`0x43544c31`, little-endian), the length of a JSON header, the header, then typed arrays.
`parseTile` in `sim/world/tiledata.js` reads it. The header holds `origin` (the tile's corner in metres), `nodes` (the
road-graph junctions, each with a `signal` flag) and `sections`, the table of arrays. The tile `2_-6` (1.5 MB) has
these sections:

| Section | Content | Used by |
|---|---|---|
| `bldg`, `bldgXZ`, `bholes` | one 44-byte record per building (first-vertex index, ring length, base height, height, floors, style, colour, roof kind, window width, storefront height, frontage); footprint rings; light-court rings | core (colliders), `tile_to_usd.py` (walls, windows, roofs) |
| `roads`, `roadVerts` | one 24-byte record per road segment (first vertex, vertex count, class, one-way flag, width, lane count, parking lanes, level, speed, name index, segment id) pointing into the centreline vertices in `roadVerts` | core (lane graph, sidewalk graph), `tile_to_usd.py` |
| `furn` | 20-byte records: kind, three parameter bytes, x, y, z, rotation. Kinds: trees, lamps, hydrants, signal masts (5), pedestrian signal heads (6), signs, benches ... (`FURN` in `sim/shared/geo.js`) | `furniture_to_usd.py`, `trees_to_usd.py` |
| `terrain` | 129 x 129 height grid | core (ground height), `tile_to_usd.py` |
| `asphalt`, `sidewalk`, `curb`, `grass`, `path`, `brick`, `gutter`, `busred`, ... | triangle lists of ground surfaces by kind | core (surface kind under a point), `tile_to_usd.py` |
| `paintW`, `paintY`, `paintG`, `warn`, `warnIron` | triangle lists of road paint and warning strips | `tile_to_usd.py` |

A tile holds no facade meshes. Walls, windows, roofs and storefronts are built from the `bldg` records by
`tools/usd/tile_to_usd.py` (with textures from `tools/usd/usd_tex.py`).

## Far tiles

`data/tiles/far_<fx>_<fz>.bin` (261 files, 2,048 m each) hold a triangle list of simplified building walls and roofs with
a colour per vertex, and a 33 x 33 ground-height grid (64 m cells). They have no roads and no per-building data.
`tools/usd/far_to_usd.py` converts them; the renderer draws them beyond the near tiles, within 8 km of a camera in stream
mode ([How the whole city loads in Omniverse](/explanation/omniverse-streaming)).

![Every building of the five boroughs shaded by height, with the full-detail area around W 125th St and Lenox Ave in yellow](/img/exA/coverage.jpg)

*Coverage of the compiled city (`docs-vitepress/assets/figures/coverage.jpg`): buildings of the five boroughs shaded by
height; yellow is the full-detail block around W 125th St and Lenox Ave, blue the far-tile skyline.*

## What each program reads

| Program | Reads | Builds from it |
|---|---|---|
| Core, `core/world/streamer.mjs` and `simTile.mjs` | near tiles within 1,000 m of the spectator (unloaded past 1,320 m), measured to the tile centre plus a 0.7-tile margin | lane graph for traffic, sidewalk graph for walkers, ground surface kind and height, building footprints as obstacles |
| Core, `core/api/buildings.mjs` | `data/data/buildings_meta/<tile>.json`, read when a query first reaches that tile | name, use, PLUTO class, BIN, BBL, address, year, floors, height of each building (`map.get_buildings`) |
| `tools/usd/*.py` | near and far tiles | `.usd` layers per tile, labelled by semantic class ([USD scene layout](/reference/usd-scene-layout)) |
| Omniverse renderer | the USD export only | the frames; it never reads `data/tiles/` |

`tools/metadata/build_building_meta.py` produces the metadata shards. A tile record carries no building identity, so
the script matches each compiled footprint in space against the NYC building footprint layer (name, BIN, BBL, year)
and joins the footprint's lot to MapPLUTO (class, land use, address). A building that came from OpenStreetMap gap-fill
takes the PLUTO lot that contains it, without BIN.

## The 24-tile block and the whole city

| Export | Folder | Tiles | Opened by |
|---|---|---|---|
| Harlem block | `out/usd/` | 24 near tiles (a 5 x 5 ring of 512 m around W 120th St and Amsterdam Ave; tile `0_-8` is not in the compiled city), plus the far ring | `run_omniverse.py` (default) |
| Whole city | `out/usd_full/` | 3,532 near tiles, 261 far tiles, 149 district stages | `run_omniverse.py --stream` |

Tile keys are `<tx>_<tz>`; north is negative z, so row `-8` is the northernmost. The block is the 5 × 5 ring of 512 m
tiles (2.56 km across) around the junction, minus `0_-8`, which is not in the compiled city:

| z \ x | 0 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|
| -8 | absent | `1_-8` | `2_-8` | `3_-8` | `4_-8` |
| -7 | `0_-7` | `1_-7` | `2_-7` | `3_-7` | `4_-7` |
| -6 | `0_-6` | `1_-6` | **`2_-6`** | `3_-6` | `4_-6` |
| -5 | `0_-5` | `1_-5` | `2_-5` | `3_-5` | `4_-5` |
| -4 | `0_-4` | `1_-4` | `2_-4` | `3_-4` | `4_-4` |

W 120th St and Amsterdam Ave is at (1024.2, -2939.6) m, 0.2 m inside tile `2_-6`. Beyond the block the stage shows far
tiles (2,048 m each, 261 in the whole city) within 8 km: simplified shells and a coarse ground grid, not simulated.

![A frame from the Omniverse renderer, 55 m above a corner in the block](/img/exA/omni-aerial-rgb-6.jpg)

*Omniverse capture, 55 m above a corner in the block (`valdrada_omni/showcase.py`, view 6): the junction, its turn
lanes and four blocks of roofs.*

## What the compiler knows and what the exporter builds

The compiler writes facts that trace to a record: footprint, base and roof height, floor count, style, palette, roof kind,
window width, road centrelines and widths, furniture positions and kinds, ground polygons. It does not write the shape of a
cornice, a sill, a storefront or a parapet. `tile_to_usd.py` and `furniture_to_usd.py` build those from the records, so a
change to a record reaches the next USD export, and a change to how a facade looks is a change to the exporter.

## Licences

The code is MIT. The compiled tiles contain OpenStreetMap-derived data and are released under ODbL 1.0; a redistributed
copy keeps the attribution. The CARLA-converted pedestrian bodies carry Epic MetaHuman terms that forbid building
datasets from them, so the public USD sets leave them out and the Omniverse renderer draws Rocketbox bodies (MIT). The
terms are in [Licensing and data](/reference/licensing-and-data).

## Known gaps

- Records are incomplete. Some footprints come from OpenStreetMap gap-fill, some heights are inferred, and some areas
  (Columbia campus, Central Park, Times Square plaza and others) are patched with hand-written overrides in `sim/city/`.
- Far tiles carry no roads, so the simulation never uses them.
- The core builds its lane graph from the tile every time it loads one; nothing precomputes it.

[The simulation core](/explanation/simulation-core) describes the program that reads these files;
[The USD scene layout](/reference/usd-scene-layout) lists the exported files.
