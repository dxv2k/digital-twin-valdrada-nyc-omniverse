---
title: Data sources and provenance
kind: data
---

# Data sources and provenance

Every dataset enters through a cache file under `raw/` and leaves as a tile section, a runtime file or a USD attribute.

```mermaid
flowchart LR
  A["public records<br/>NYC Open Data, New York State, OSM, USGS"]
  F["tools/pipeline/fetch.mjs<br/>npm run fetch"]
  R["raw/<br/>one cache file per dataset"]
  C["tools/pipeline/compile.mjs"]
  T["data/tiles/ binary tiles<br/>CTL1 sections"]
  B["tools/metadata/build_building_meta.py"]
  M["data/data/buildings_meta<br/>per-building sidecar"]
  D["data/data/<br/>campus, marinas, forestry, gf38"]
  W["gf38_bake.py, extract_docks.py,<br/>tree_forestry.mjs"]
  U["tools/usd/tile_to_usd.py<br/>out/usd"]
  K["core: tools/core/serve.mjs"]
  O["Omniverse renderer"]
  A --> F
  F --> R
  R --> C
  C --> T
  C -- "columbia_campus.json" --> D
  A --> W
  W --> D
  T --> B
  A -- "ArcGIS layers" --> B
  B --> M
  T --> K
  M --> K
  D --> K
  T --> U
  M --> U
  U --> O
  K --> O
```

`npm run fetch` (that is, `node tools/pipeline/fetch.mjs`) writes each dataset it fetches to a file under `raw/`, and
`tools/pipeline/compile.mjs` reads those files and writes the binary tiles in `data/tiles/` and, of the runtime overlays
in `data/data/`, `columbia_campus.json`. The other overlays come from their own tools: the ground fill
(`data/data/gf38/`) from `tools/ar34/ground/gf38_bake.py`, the marinas from `tools/pipeline/marinas/extract_docks.py`,
the forestry trees (`tree_forestry.json`) from `tools/pipeline/tree_forestry.mjs`, and the sidecar
(`buildings_meta/`) from `tools/metadata/build_building_meta.py`. `tools/usd/tile_to_usd.py` writes the OpenUSD scene in
`out/usd/`. The core (`tools/core/serve.mjs`) reads the tiles and the overlays; the Omniverse renderer reads the USD
export, never the raw cache.

`npm run fetch -- --boro 1,2,3,4,5` pulls the borough files (footprints, PLUTO, CSCL, trees, parks) and the shared
Socrata and OpenStreetMap files (rail, hydrants, boundaries, shelters, kiosks, bike racks, FISP, subway entrances,
`building:colour`); a file that is already cached is skipped. Other files (planimetric, bus lanes, solar, roof tanks,
green roofs, Roofpedia, park elevation) are read when present and are fetched by their own tools or by hand. Each row's
last column names the tile section, the runtime file or the USD attribute the dataset becomes; `—` means the dataset
never reaches that stage.

## How a field travels

| Stage | What it is | What it keeps | What it loses |
|---|---|---|---|
| Raw cache | one file per dataset under `raw/` | every fetched column, feature and geometry | nothing; it is the archive |
| Compiled tile | `CTL1` binary, 512 m, 21 sections for `2_-6` | 44-byte building records, rings, 24-byte road records, furniture, ground soups, road names | name, BIN, BBL, address, owner, building class, year and land use; these live in the building sidecar `data/data/buildings_meta/`, joined by `(tile, index)` ([what we know about each building](/data/building-metadata)) |
| Runtime data | `data/data/*.json`, `data/data/gf38/*.bin` | overlays the tile does not carry: campus, marinas, forestry, ground fix | nothing beyond what it holds; the core reads it at stream-in |
| OpenUSD | `tile_to_usd.py` → `/Tile/...` | building and road attributes, materials, furniture instances | species, trunk diameter, owner, address and year; the building's name, class, use, BIN and BBL are the `valdrada:*` string attributes from the sidecar |

## NYC Open Data

Socrata, `data.cityofnewyork.us`; the NYC Open Data terms of use place no restrictions on use. Cache names use the
borough number `b` (1 Manhattan, 2 Bronx, 3 Brooklyn, 4 Queens, 5 Staten Island).

| Dataset | ID | Cache file | What we use | Where it lands |
|---|---|---|---|---|
| **Building Footprints (BUILDING)** | `5zhs-2jue` | `buildings_<b>.geojson` | footprint ring, `height_roof` (ft), `ground_elevation`, `construction_year`, `bin`, `mappluto_bbl`, `name` (set on 0.21 % citywide) | `bldgXZ` ring; `bldg.height`, `bldg.baseY`, `bldg.area`; USD `/Tile/Buildings/B####` `height`, `area`, `baseY`. `name`, `bin`, `mappluto_bbl` and `construction_year` are read at compile time and not written to the tile; the sidecar reads them from the city's own layer and keeps them |
| **PLUTO** | `64uk-42ks` | `pluto_<b>.csv` | `numfloors`, `yearbuilt`, `bldgclass`, `landuse`, `histdist`, `address`; the fetch also asks for `ownername`, `landmark`, `lotarea`, `bldgarea`, `unitsres`, `unitstotal`, `numbldgs`, `bldgfront`, `builtfar`, `zonedist1` | `bldg.floors`, `bldg.style`, `bldg.flags`, `bldg.storeH`, `bldg.roofKind`; USD `floors`, `style`, `flags`, `storeH`, `roofMembrane`. `yearbuilt`, `address`, `histdist` and the class string are read and dropped; `ownername`, `landmark` and the other fetched columns are never loaded into the compile map. The sidecar re-joins `bldgclass`, `landuse`, `address` and `yearbuilt` from MapPLUTO by BBL |
| **DOB NOW: Safety – Facades Compliance Filings (FISP/LL11)** | `xubg-57si` | `fisp.csv` | `bin`, `exterior_wall_material_s_`, `exterior_wall_type_s_`, `filing_date`; the latest filing per BIN wins | `bldg.style` and `bldg.r/g/b` through the real-wall override; USD `wallFamily`. The material token and filing date are not carried |
| **Street Centerlines (CSCL)** | `inkn-q76z` | `streets_<b>.geojson` | geometry, `streetwidth`, `number_travel_lanes`, `number_park_lanes`, `trafdir`, `posted_speed`, `bike_lane`, `rw_type`, `from/to_level_code`, names | `roadVerts`; `roads.start/len/rclass/oneway/width/lanes/park/level/speed/nameIdx`; `header.names[]`; `header.nodes` lane graph; asphalt, sidewalk, curb and paint soups; USD `/Tile/Roads/R####` `rclass`, `oneway`, `lanes`, `width`, `segId`, `roadName`, `level`; Python `Map` waypoints |
| **2015 Street Tree Census** | `uvpi-gqnh` | `trees_<b>.csv` | `spc_common`, `tree_dbh`, latitude, longitude of living street trees | `furn` kind 1 (`Tree`): `p0` species archetype 0–12, `p1` trunk diameter, `p2` bit 0 = census tree; USD `/Tile/Furniture/K01_Tree` PointInstancer (species and diameter are not USD attributes) |
| **Forestry Tree Points** | `hn5i-inap` | `forestry/forestry_<box>.json` | living street trees (structure Full, not Dead) in the 125th Street and Hunters Point boxes | `data/data/tree_forestry.json`, read by `tools/usd/trees_to_usd.py`: a census tree takes the class and diameter of the nearest inventory point (0.5 m, then 5 m), an unmatched census tree is dropped, an inventory point on a sidewalk with no tree within 3 m is added |
| **NYCDEP Citywide Hydrants** | `5bgh-vtsn` | `hydrants.geojson` | positions | `furn` kind 4; USD `/Tile/Furniture/K04_Hydrant` |
| **Parks Properties** | `enfh-gkve` | `parks_<b>.geojson` | park polygons | `grass` triangle soup, park tree scatter; USD `/Tile/Ground/Grass` |
| **Borough Boundaries** | `gthc-hcne` | `boundaries.geojson` | land polygons | water mask for the `terrain` grid; USD `/Tile/Ground/Terrain` |
| **Bus Stop Shelters** | `t4f2-8md7` | `shelters.geojson` | positions and orientation | `furn` kind 10; USD `/Tile/Furniture/K10_BusShelter` |
| **LinkNYC Kiosks** | `s4kf-3yrf` | `linknyc.geojson` | kiosk positions | `furn` kind 12; USD `/Tile/Furniture/K12_LinkNYC` |
| **Planimetric Database: Railroad Line** | `anc7-97cy` | `rail_lines.geojson` | one centreline per track; feature codes 2400 at grade, 2410 elevated, 2420 embankment, 2430 viaduct, 2440 open cut | `rsteel`, `rbal`, `rtop`, `rtopA`, `rwall` sections and `header.railCuts`, for the at-grade, embankment and open-cut runs. The USD converter does not export these sections |
| **DOT Bicycle Parking (CityRacks)** | `592z-n7dk` | `bikeracks.geojson` | rack positions | `furn` kind 17; USD `/Tile/Furniture/K17_BikeRack` |
| **Bus Lanes – Local Streets** | `ycrg-ses3` | `bus_lanes.json` (optional) | red-lane segments, matched geometrically to CSCL roads | `busred` ground soup; the USD converter exports asphalt, sidewalk, curb, white paint, yellow paint and grass only, so red lanes do not reach USD |
| **Planimetric: Sidewalk, Roadbed, Median, Parking Lot, Public Plazas, Open Space** | `52n9-sdep`, `i36f-5ih7`, `ees7-4ufv`, `7cgt-uhhz`, `ue2e-9jm2`, `y6ja-fw4f`, `b7j8-z8a7` | `planimetric/*.geojson` | polygons of walks, roadbeds, medians, lots, plazas and open space | baked per tile into `data/data/gf38/<tile>.bin` by `tools/ar34/ground/gf38_bake.py`, applied at stream-in; no tile section and no USD |
| **Drinking-water tank inspections** | — | `watertanks_bins.json` (optional) | building identification numbers with rooftop tanks | `bldg.roofKind` bit 5 (32); USD `roofKind` and `/Tile/RoofClutter` water tanks |

## New York State

`data.ny.gov`.

| Dataset | ID | Cache file | What we use | Where it lands |
|---|---|---|---|---|
| **MTA Subway Entrances and Exits (2024)** | `i9wp-a4ja` | `subway.csv` | entrance stair positions | `furn` kind 11; USD `/Tile/Furniture/K11_SubwayEntrance` |
| **NYSERDA Statewide Distributed Solar Projects** | — | `solar_nyserda.json` (optional) | locations and module counts | `bldg.roofKind` bit 6 (64) when a solar point lies within `max(14, √area × 0.7)` m of the building centre; USD `roofKind` and solar panels under `/Tile/RoofClutter` |

## OpenStreetMap

ODbL 1.0, © OpenStreetMap contributors. Attribution is required on any distribution of the compiled city or imagery.

| Data | Endpoint | Cache file | What we use | Where it lands |
|---|---|---|---|---|
| **`building:colour` tags** | Overpass API (`overpass.kumi.systems`) | `osm_colours.json` | literal facade colours, matched to footprints by centroid ≤ 22 m | `bldg.r/g/b`; USD material tint. The tag itself is not stored |
| **Columbia campus micro-map** | Main OSM API `api.openstreetmap.org/api/0.6/map`, bbox `-73.9648,40.8045,-73.9575,40.8112` | `osm_columbia.xml` → `data/columbia_campus.json` → `data/data/columbia_campus.json` | lawns, footways and surfaces, steps, individual trees, walls, fences, hedges, monuments by name | runtime: `sim/city/` campus builders and `data/data/columbia_campus.json`; the tile keeps only the generic ground and trees |
| **Building footprints (gap-fill)** | Overpass via `tools/osm_fetch.mjs <boro>`, banded bbox | `osm_buildings_<boro>.json` | footprints the city file lacks; `height`, `building:levels`, `building` tags | `bldgXZ` + `bldg` record, like a city footprint; `name` is read into the compile object and dropped |
| **Central Park, 125th Street, Hunters Point, Bryant Park extracts** | Overpass bbox extracts, 2026-09-28 to 2026-10-02 | baked into `sim/city/*.js` data modules (`cpLandData`, `cpFloraData`, `cpReliefData`, `cpLandmarks*`, `cpBethesdaKit`, `w125eData`, `w125wData`, `hptSignData`, `hptSignSouth`, `hptShoreData`, `bryantParkData`) | land cover, water, paths, drives, pitches, mapped trees, landmark outlines, bridge decks, piers, lawns, ferry routes | runtime modules with their ODbL notice; not tile sections and not USD |
| **Hedges, planted beds, scrub** | Overpass via `tools/ar35/veg/osm_vg37.mjs` | `sim/world/vg37Data.js` | `barrier=hedge`, `landuse=flowerbed`, `natural=scrub` outlines in Central Park, Columbia and Gantry Plaza | runtime walker and bench exclusion and vegetation placement; no tile and no USD |
| **Docks and marinas** | Geofabrik `new-york-latest.osm.pbf` through `tools/pipeline/marinas/extract_docks.py` | `osm_docks.json` → `data/data/marinas/marinas.json` | `man_made=pier` lines and areas, `floating`, `leisure=marina`, mooring points | runtime marina kit (`sim/city/marinaKit.js`); no tile and no USD |
| **Bridge landings and Gateway parkland** | Main OSM API `map` calls via `tools/pipeline/fetch_osm_extras.mjs` | `osm_extras/`, `osm_landings.json`, `osm_gateway.json` | four New Jersey bridge alignments and their shore; Gateway units with their land cover | landing terrain and bridge geometry in `terrain`/`roads`; Gateway cover laid as `grass` and trees in the tile |
| **Backdrop extracts of New Jersey, New York and Connecticut** | Geofabrik `.osm.pbf`, md5-checked, plus OSM land polygons (osmdata.openstreetmap.de) and Microsoft Global ML Building Footprints (ODbL 1.0) | `backdrop/osm/*.osm.pbf`, `backdrop/coast/`, `backdrop/footprints/` | buildings and parts, land use, water, piers, roads, railways, waterways, runways, trees; the city's administrative line; footprints no OSM building covers | far chunks `BD<lv>_<i>_<j>.bin` built by `tools/lod/build_backdrop.mjs` outside the repository; not near tiles and not in the USD export; the chunks are ODbL |

## Research inventories, elevation and federal standards

| Data | Cache file | What we use | Where it lands |
|---|---|---|---|
| **Green-roof footprints for NYC** (Treglia et al., The Nature Conservancy, 2016) | `greenroofs_tnc.csv` (optional) | building identification numbers | `bldg.roofKind` bit 7 (128, sedum); USD `roofKind` and roof membrane |
| **Roofpedia** (Wu & Biljecki, *Landscape and Urban Planning* 214, 2021) | `roofpedia_NY_{green,solar}.geojson` (optional) | detected green and solar roofs, deduplicated within 25 m of the NYSERDA solar points | the tank, solar and green roof bits above |
| **USGS 3DEP elevation** via AWS Terrain Tiles (public domain) | `park_elev_<b>.json` (optional) | park relief samples on a ~14 m grid | `terrain` grid when compiling with `TERRAIN=real`; USD `/Tile/Ground/Terrain` |
| **FHWA MUTCD 2009 Figure 3B-24; Standard Alphabets Series C** (public domain) | `tools/pipeline/data/mutcd_arrows.json` and the Series C glyph data | pavement-arrow and lettering outlines | `paintW` and `paintY` soups; USD `/Tile/Ground/PaintWhite` and `PaintYellow` |
| **USGS NAIP orthoimagery** (public domain) | not cached | Central Park tree crowns from the near-infrared band, segmented by watershed (`tools/cp/flora_*.py`) | runtime `sim/city/cpFloraData.js`; no tile and no USD |
| **Central Park published tree composition** (Conservancy 1982 survey, tabulated by Loeb, 1993) | constants in `tools/cp/flora_species.py` | park-wide shares of 33 species groups | runtime `cpFloraData.js`; no tile and no USD |
| **NOAA Electronic Navigational Charts** (public domain) | `enc_water.json` → `water_l6.json`, `water_l6.wkb` | far water at harbour, approach and coastal scales | backdrop far levels only (`tools/lod/water_l6.py`) |

### Fetched or measured, not read by the compiler

These sources are listed in the root `DATA_SOURCES.md` and `LICENSING.md`. No compile step on this branch consumes them.

| Data | Cache path in `DATA_SOURCES.md` | What it is for |
|---|---|---|
| **Topobathymetric LiDAR Data (2017): bare-earth topographic hydroflattened DEM** (`7sc8-jtbz`) | `terrain/nyc_dem_2017/bh_NYC.tif` | the city's 1 ft bare-earth model, 154,859 × 153,378 cells, EPSG:2263; surveyed and hillshaded by `tools/pipeline/dem_tools.py`; not read by the compiler |
| **USGS 3DEP 1 m DEM, project NJ_NE6County_B23** (public domain) | `terrain/usgs_1m_nj/` | bare-earth elevation round the four New Jersey bridge landings; not read by the compiler |
| **NYS ITS orthoimagery** (orthos.its.ny.gov, public) | not cached in the repository | measurements of Bethesda Terrace, the Lake's edges and park landmarks in plan |

## Hand-authored

| Source | What it is | Where it lands |
|---|---|---|
| `sim/shared/landmarkSpec.js` | 96 landmark lat/lons, 4 style districts, per-building overrides (wall, stone base, roof) | `bldg.landmarkId` (positive replaces the massing, negative decorates it); USD `landmarkId`; the name stays in the JS registry, not in the tile |
| `BRIDGE_DEFS` in `tools/pipeline/bridges.mjs` | per-bridge type, clearance and tower parameters; alignments come from CSCL | `roads` and bridge meshes; USD road prims |
| `EXTRA_LAWNS` in `tools/pipeline/compile.mjs` | private Columbia grounds absent from Parks data | `grass` soup |
| `sim/city/fk/specs/*.js` | 217 entries in the seven loaded spec files (216 not marked `skip: true`), 214 keyed to a distinct `tile:index` footprint (163 of them on the block's 24 tiles); counted by importing each file and skipping the `_kit` test specs | runtime facades and shop signs, loaded by `sim/city/fk/facades.js`; `name` and `addr` are for authoring, not tile fields |
| `tools/pipeline/classify.mjs` | palettes and probabilities where no FISP or OSM colour exists | `bldg.style`, `bldg.r/g/b`, `bldg.flags` |

## Assets and textures

| Bank | Source and licence | Where it lands |
|---|---|---|
| Road, facade and ground textures | ambientCG and Poly Haven, CC0 1.0 | `data/textures/`, KTX2 at run time; USD looks under `/Tile/Looks` |
| Sky HDRIs | Poly Haven, CC0 1.0 | `data/textures/hdri/`; the Omniverse sky dome |
| Vehicles and street props | CARLA Simulator, CC BY 4.0 | `data/models/`; USD vehicle prototypes; not tile records |
| Walkers | CARLA bank CC BY 4.0 + MetaHuman terms; Rocketbox MIT; 100STYLE clips CC BY 4.0 | `data/models/peds24/`; `out/usd/walkers/` exports Rocketbox and 100STYLE only |
| Trees and park models | original, CC BY 4.0 M. K. Turkcan; leaf and bark textures CC0 | `data/models/trees36/`, `bxtrees/`, `cp33/` |
| Sign typefaces | Google Fonts, SIL OFL 1.1; Apache 2.0 for Roboto Slab and Yellowtail | `data/fonts/`; outlines in generated sign meshes |

## Evaluated and not used

| Source | Why not |
|---|---|
| **Google Street View** | the licence prohibits extraction. Panoramas were viewed for visual comparison only and are not redistributed |
| **Mapillary** (CC BY-SA street imagery) | a possible route to per-building facade colour, but a heavy pipeline; not implemented |
| **NYC 3D Building Model (DoITT), CityGML LOD2** | partially used: real roof forms for three landmark BINs in `data/data/landmark_meshes.json`, built by `tools/pipeline/extract3d.mjs`; LOD2 walls are blank planes, so it cannot supply facades |
| **LPC designation reports** | facade material descriptions exist only as unstructured PDFs |
| **CARLA photoreal walkers in datasets** | the MetaHuman terms forbid building a database or training/testing a model; see [Licensing](/data/licensing) |
| **NLCD 2021 Tree Canopy Cover** (USFS/MRLC) | no tool in this repository reads it; `LICENSING.md` and `DATA_SOURCES.md` list it for the Unreal backdrop packages (`tools/ue/bd_cover.py`), which are not on this branch. Its credit stays in [Acknowledgements](/data/acknowledgements) |

::: warning What this page cannot verify
`raw/` is not checked in. The per-dataset counts quoted above (for example 47,267 bike racks, 2.2k colour-tagged
buildings, 761 + 6,417 OSM gap-fills) are properties of the fetched snapshot and cannot be re-counted from this
repository. The file names, dataset IDs, field lists and destination paths are checked against `fetch.mjs`,
`compile.mjs`, `tile_to_usd.py` and the block's 24 tiles in the working tree.
:::

## Related

- [What we know about each building](/data/building-metadata) — the building sidecar, its sources and coverage, and what the tile drops.
- [Licensing](/data/licensing) — the terms behind each row.
- [Explanation: tile translation](/explanation/conversion/tiles) — the CTL1 sections in full.
- [Reference: licensing and data](/reference/licensing-and-data) — the per-asset reference table.
