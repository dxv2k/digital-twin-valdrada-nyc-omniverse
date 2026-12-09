---
title: Data sources and provenance
kind: data
---

# Data sources and provenance

Every dataset the pipeline ingests, what we take from it, and where it lands. Fetches are cached under `data/raw/`
(re-run `npm run fetch -- --boro 1,2,3,4,5` to refresh; cached files are skipped). The compiled near city is
`client/public/tiles/`; runtime-only data is `client/public/data/`. Each row's last column names the tile field, the
runtime file or the USD attribute the dataset becomes; `—` means the dataset never reaches that stage.

![The data trail: public records, the raw cache, the compiled banks, and the consumers](/diagrams/data-overview.svg)

*Four stages and two worked records. Look at the keys: a public record is addressed by BIN or BBL, a tile record by
`(tile, index)`, a USD prim by `buildingId` inside a tile layer. The raw cache is the only stage that still holds the
tax lot.*

## How a field travels

| Stage | What it is | What it keeps | What it loses |
|---|---|---|---|
| Raw cache | one file per dataset under `data/raw/` | every fetched column, feature and geometry | nothing; it is the archive |
| Compiled tile | `CTL1` binary, 512 m, 21 sections for `2_-6` | 44-byte building records, rings, road records, furniture, ground soups, road names | no name, BIN, BBL, address, owner, building class, year or land use: these live in the building sidecar `client/public/data/buildings_meta.json`, joined to the tile by `(tile, index)`; see [what we know about each building](/data/building-metadata) |
| Cell package | 128 m glTF + `cell.json` sidecar, content-addressed | kit instances, material ids, per-cell metadata | the same record context, baked into instances |
| Runtime data | `client/public/data/*.json`, `gf38/*.bin` | overlays the tile does not carry: forestry, campus, marinas | nothing extra by construction; loaded by URL |
| OpenUSD | `tile_to_usd.py` → `/Tile/...` | building and road attributes, materials, furniture instances | species, trunk diameter, owner, address and year; the building's name, class, use, BIN and BBL are the `valdrada:*` string attributes from the sidecar |

## NYC Open Data

Socrata, `data.cityofnewyork.us`; the NYC Open Data terms of use place no restrictions on use.

| Dataset | ID | Cache file | What we use | Where it lands |
|---|---|---|---|---|
| **Building Footprints (BUILDING)** | `5zhs-2jue` | `buildings_<boro>.geojson` | footprint ring, `height_roof` (ft), `ground_elevation`, `construction_year`, `bin`, `mappluto_bbl`, `name` (filled for 0.21 % citywide) | `bldgXZ` ring; `bldg.height`, `bldg.baseY`, `bldg.area`; USD `/Tile/Buildings/B####` `height`, `area`, `baseY`. `name`, `bin`, `mappluto_bbl` and `construction_year` are read at compile time and are not written to the tile; the building sidecar (`client/public/data/buildings_meta.json`) reads them from the city's own footprint layer and keeps them, see [what we know about each building](/data/building-metadata) |
| **PLUTO** | `64uk-42ks` | `pluto_<boro>.csv` | `numfloors`, `yearbuilt`, `bldgclass`, `landuse`, `histdist`, `address`; also fetches `ownername`, `landmark`, `lotarea`, `bldgarea`, `unitsres`, `unitstotal`, `numbldgs`, `bldgfront`, `builtfar`, `zonedist1` | `bldg.floors`, `bldg.style`, `bldg.flags`, `bldg.storeH`, `bldg.roofKind`; USD `floors`, `style`, `flags`, `storeH`, `roofMembrane`. `yearbuilt`, `address`, `histdist` and the class string are read and dropped; `ownername`, `landmark` and the remaining fetched columns are never loaded into the compile map. The building sidecar re-joins `bldgclass`, `landuse`, `address` and `yearbuilt` from MapPLUTO by BBL and keeps them |
| **DOB NOW: Safety – Facades Compliance Filings (FISP/LL11)** | `xubg-57si` | `fisp.csv` | `bin`, `exterior_wall_material_s_`, `exterior_wall_type_s_`, `filing_date`; latest filing per BIN wins | `bldg.style` and `bldg.r/g/b` through the real-wall override; USD `wallFamily`. The material token and filing date are not carried |
| **Street Centerlines (CSCL)** | `inkn-q76z` | `streets_<boro>.geojson` | geometry, `streetwidth`, `number_travel_lanes`, `number_park_lanes`, `trafdir`, `posted_speed`, `bike_lane`, `rw_type`, `from/to_level_code`, names | `roadVerts`; `roads.start/len/rclass/oneway/width/lanes/park/level/speed/nameIdx`; `header.names[]`; `header.nodes` lane graph; ground soups for asphalt, sidewalks, lane paint; USD `/Tile/Roads/R####` `rclass`, `oneway`, `lanes`, `width`, `segId`, `roadName`, `level`; Python API `Map` waypoints |
| **2015 Street Tree Census** | `uvpi-gqnh` | `trees_<boro>.csv` | `spc_common`, `tree_dbh`, lat/lon of living street trees | `furn` kind 1 (`Tree`), `p0` species archetype, `p1` trunk diameter, `p2` bit 0 = census tree; USD `/Tile/Furniture/K01_Tree` PointInstancer (species and diameter are not USD attributes) |
| **Forestry Tree Points** | `hn5i-inap` | `forestry/forestry_<box>.json` | living street trees in the 125th Street and Hunters Point boxes | runtime only: `public/data/tree_forestry.json`, matched against the census at stream-in; no tile and no USD |
| **NYCDEP Citywide Hydrants** | `5bgh-vtsn` | `hydrants.geojson` | positions | `furn` kind 4; USD `/Tile/Furniture/K04_Hydrant` |
| **Parks Properties** | `enfh-gkve` | `parks_<boro>.geojson` | park polygons | `grass` triangle soup, park tree scatter; USD `/Tile/Ground/Grass` |
| **Borough Boundaries** | `gthc-hcne` | `boundaries.geojson` | land polygons | water mask for the `terrain` grid; USD `/Tile/Ground/Terrain` |
| **Bus Stop Shelters** | `t4f2-8md7` | `shelters.geojson` | positions and orientation | `furn` kind 10; USD `/Tile/Furniture/K10_BusShelter` |
| **LinkNYC Kiosks** | `s4kf-3yrf` | `linknyc.geojson` | kiosk positions | `furn` kind 12; USD `/Tile/Furniture/K12_LinkNYC` |
| **Planimetric Database: Railroad Line** | `anc7-97cy` | `rail_lines.geojson` | one centreline per track; feature codes 2400 at grade, 2410 elevated, 2420 embankment, 2430 viaduct, 2440 open cut | `rsteel`, `rbal`, `rtop`, `rtopA`, `rwall` sections; `header.railCuts`. The USD converter skips these sections; the browser and Unreal draw them |
| **Topobathymetric LiDAR (2017): bare-earth hydroflattened DEM** | `7sc8-jtbz` | `terrain/nyc_dem_2017/bh_NYC.tif` (15.6 GB zip; 154,859 × 153,378 cells) | 1 ft bare earth, float32 US survey feet NAVD88, NY State Plane EPSG:2263; surveyed 2017-05-03 to 05-17 | not read by the compiler; reserved for terrain in revision 5. `terrain` section and `/Tile/Ground/Terrain` remain the 3DEP/road-carved grid |
| **DOT Bicycle Parking (CityRacks)** | `592z-n7dk` | `bikeracks.geojson` | 47,267 rack positions | `furn` kind 17; USD `/Tile/Furniture/K17_BikeRack`; the browser leans bicycles on ~60 % of racks |
| **Bus Lanes – Local Streets** | `ycrg-ses3` | `bus_lanes.json` (optional) | red-lane segments, matched geometrically to CSCL roads | `busred` ground soup (and lane colour); the USD converter exports only asphalt, sidewalk, curb, white paint, yellow paint and grass, so red lanes do not reach USD |
| **Planimetric: Sidewalk, Roadbed, Median, Parking Lot, Public Plazas, Open Space** | `52n9-sdep`, `i36f-5ih7`, `ees7-4ufv`, `7cgt-uhhz`, `ue2e-9jm2`, `y6ja-fw4f`, `b7j8-z8a7` | `planimetric/*.geojson` | polygons of walks, roadbeds, medians, lots, plazas and open space | baked per tile into `public/data/gf38/<tile>.bin`, applied at stream-in; no tile section and no USD |
| **Drinking-water tank inspections** | — | `watertanks_bins.json` (optional) | building identification numbers with rooftop tanks | `bldg.roofKind` bit 5; USD `roofKind` and `/Tile/RoofClutter` water tanks |

## New York State

`data.ny.gov`.

| Dataset | ID | Cache file | What we use | Where it lands |
|---|---|---|---|---|
| **MTA Subway Entrances and Exits (2024)** | `i9wp-a4ja` | `subway.csv` | entrance stair positions | `furn` kind 11; USD `/Tile/Furniture/K11_SubwayEntrance` |
| **NYSERDA Statewide Distributed Solar Projects** | — | `solar_nyserda.json` (optional) | locations and module counts | `bldg.roofKind` bit 6 when the point falls on the roof; USD `roofKind` and solar panels under `/Tile/RoofClutter` |

## OpenStreetMap

ODbL 1.0, © OpenStreetMap contributors. Attribution is required on any distribution of the compiled city or imagery.

| Data | Endpoint | Cache file | What we use | Where it lands |
|---|---|---|---|---|
| **`building:colour` tags** | Overpass API (`overpass.kumi.systems`, fallbacks in `fetch.mjs`) | `osm_colours.json` | literal facade colours, ~2.2k tagged buildings in the NYC bbox, matched to footprints by centroid ≤ 22 m | `bldg.r/g/b`; USD material tint. The tag is not carried as a name |
| **Columbia campus micro-map** | Main OSM API `api.openstreetmap.org/api/0.6/map`, bbox `-73.9648,40.8045,-73.9575,40.8112` | `osm_columbia.xml` → `data/columbia_campus.json` → `public/data/columbia_campus.json` | lawns, footways and surfaces, steps, individual trees, walls, fences, hedges, monuments by name | runtime: `src/city/` campus builders and `public/data/columbia_campus.json`; the tile keeps only the generic ground and trees |
| **Building footprints (gap-fill)** | Overpass via `tools/osm_fetch.mjs <boro>`, banded bbox | `osm_buildings_<boro>.json` | footprints the DOITT file lacks; `height`, `building:levels`, `building` tags; 761 Manhattan + 6,417 Brooklyn added in v13 | `bldgXZ` + `bldg` record, like a city footprint; `name` is read into the compile object and dropped |
| **Central Park, 125th Street, Hunters Point, Bryant Park extracts** | Overpass bbox extracts, 2026-09-28 to 2026-10-02 | baked into `src/city/*.js` data modules (`cpLandData`, `cpFloraData`, `cpReliefData`, `cpLandmarks*`, `cpBethesdaKit`, `w125eData`, `w125wData`, `hptSignData`, `hptShoreData`, `bryantParkData`) | land cover, water, paths, drives, pitches, mapped trees, landmark outlines, bridge decks, piers, lawns, ferry routes | runtime modules with their ODbL notice; not tile sections and not USD |
| **Hedges, planted beds, scrub** | Overpass via `client/tools/ar35/veg/osm_vg37.mjs` | `src/world/vg37Data.js` | `barrier=hedge`, `landuse=flowerbed`, `natural=scrub` outlines in Central Park, Columbia and Gantry Plaza | runtime walker/bench exclusion and vegetation placement; no tile and no USD |
| **Docks and marinas** | Geofabrik `new-york-latest.osm.pbf` through `tools/pipeline/marinas/extract_docks.py` | `osm_docks.json` → `public/data/marinas/marinas.json` | `man_made=pier` lines and areas, `floating`, `leisure=marina`, mooring points | runtime marina kit (`src/city/marinaKit.js`); no tile and no USD |
| **Bridge landings and Gateway parkland** | Main OSM API `map` calls via `tools/pipeline/fetch_osm_extras.mjs` | `osm_extras/`, `osm_landings.json`, `osm_gateway.json` | four New Jersey bridge alignments and their shore; Gateway units with their land cover | landing terrain and bridge geometry in `terrain`/`roads`; Gateway cover laid as `grass` and trees in the tile |
| **Backdrop extracts of New Jersey, New York and Connecticut** | Geofabrik `.osm.pbf`, md5-checked, plus OSM land polygons (osmdata.openstreetmap.de) and Microsoft Global ML Building Footprints (ODbL 1.0) | `backdrop/osm/*.osm.pbf`, `backdrop/coast/`, `backdrop/footprints/` | buildings and parts, land use, water, piers, roads, railways, waterways, runways, trees; the city's administrative line; footprints no OSM building covers | far LoD chunks `BD<lv>_<i>_<j>.bin` outside the repository, not near tiles and not USD; the chunks are ODbL |

## Research inventories, elevation and federal standards

| Data | Cache file | What we use | Where it lands |
|---|---|---|---|
| **Green-roof footprints for NYC** (Treglia et al., The Nature Conservancy, 2016) | `greenroofs_tnc.csv` (optional) | building identification numbers | `bldg.roofKind` bit 7 (sedum); USD `roofKind` and roof membrane |
| **Roofpedia** (Wu & Biljecki, *Landscape and Urban Planning* 214, 2021) | `roofpedia_NY_{green,solar}.geojson` (optional) | detected green and solar roofs, deduplicated within 25 m | the two roof bits above |
| **USGS 3DEP elevation** via AWS Terrain Tiles (public domain) | `park_elev_<boro>.json` (optional) | park relief samples on a ~14 m grid | `terrain` grid when compiling with `TERRAIN=real`; USD `/Tile/Ground/Terrain` |
| **FHWA MUTCD 2009 Figure 3B-24; Standard Alphabets Series C** (public domain) | constants in `compile.mjs` | pavement-arrow and lettering outlines | `paintW` and `paintY` soups; USD `/Tile/Ground/PaintWhite` and `PaintYellow` |
| **USGS NAIP orthoimagery** (public domain) | not cached | Central Park tree crowns from the near-infrared band, segmented by watershed | runtime `src/city/cpFloraData.js`; no tile and no USD |
| **NYS ITS orthoimagery** | not cached | measurements of Bethesda Terrace, the Lake and the park landmarks in plan | reference only; no data product |
| **Central Park published tree composition** (Conservancy 1982 survey as tabulated by Loeb, 1993) | constants in `tools/cp/flora_species.py` | park-wide shares of 33 species groups | runtime `cpFloraData.js`; no tile and no USD |

### USGS and the backdrop

| Data | Endpoint | Cache file | What we use | Where it lands |
|---|---|---|---|---|
| **3DEP 1 m DEM, NJ_NE6County_B23** | The National Map API; tiles from `prd-tnm.s3.amazonaws.com` | `terrain/usgs_1m_nj/*.tif` (7 tiles, 2.0 GB) | bare-earth 1 m elevation round the four New Jersey landings | not read by the compiler yet; reserved for revision 5 terrain |
| **NLCD 2021 Tree Canopy Cover** (USFS/MRLC) | MRLC web coverage service | `data/canopy/tcc2021_nj.tif` (30 m percent cover) | tree crowns on the Unreal city's backdrop packages | `tools/ue/bd_cover.py`; Unreal backdrop only, not near tiles |
| **NOAA Electronic Navigational Charts** (public domain) | ENC Direct | `enc_water.json` → `water_l6.json`, `water_l6.wkb` | far water at harbour, approach and coastal scales | backdrop far levels only |

## Hand-authored

| Source | What it is | Where it lands |
|---|---|---|
| `src/shared/landmarkSpec.js` | 96 landmark lat/lons, 4 style districts, read-time building overrides (wall, stone base, roof) | `bldg.landmarkId` (positive = replace, negative = decorate); USD `landmarkId`; the name stays in the JS registry, not in the tile |
| `BRIDGE_DEFS` in `tools/pipeline/compile.mjs` | per-bridge type, clearance and tower parameters; alignments come from CSCL | `roads` and bridge meshes; USD road prims |
| `EXTRA_LAWNS` in `compile.mjs` | private Columbia grounds absent from Parks data | `grass` soup |
| `client/src/city/fk/specs/*.js` | 216 hand-authored frontage specs loaded by the client (`west`, `bid1`–`bid4`, `east`, `hpt`), 214 of them keyed to a distinct `tile:index` footprint; counted by importing each file and skipping `skip: true` entries and the `_kit` test specs | runtime facades and shop signs; `name` and `addr` are for authoring, not tile fields |
| Palettes and probabilities in `classify.mjs` | fallback facade appearance where no FISP or OSM colour exists | `bldg.style`, `bldg.r/g/b`, `bldg.flags` |

## Assets and textures

| Bank | Source and licence | Where it lands |
|---|---|---|
| Road, facade and ground textures | ambientCG and Poly Haven, CC0 1.0 | `client/public/textures/`, KTX2 at run time; USD looks under `/Tile/Looks` |
| Sky HDRIs | Poly Haven, CC0 1.0 | `client/public/textures/hdri/`; the browser's sky and the Omniverse dome |
| Vehicles and street props | CARLA Simulator, CC BY 4.0 | `client/public/models/`; USD vehicle prototypes; not tile records |
| Walkers | CARLA bank CC BY 4.0 + MetaHuman terms; Rocketbox MIT; 100STYLE clips CC BY 4.0 | `client/public/models/peds24/`; `out/usd/walkers/` exports Rocketbox and 100STYLE only |
| Trees and park models | original, CC BY 4.0 M. K. Turkcan; leaf and bark textures CC0 | `client/public/models/trees36/`, `bxtrees/`, `cp33/` |
| Sign typefaces | Google Fonts, SIL OFL 1.1; Apache 2.0 for Roboto Slab and Yellowtail | `client/public/fonts/`; outlines in generated sign meshes |

## Evaluated and not used

| Source | Why not |
|---|---|
| **Google Street View** | the ideal facade reference; the licence prohibits extraction. Panoramas were viewed for visual comparison only and are not redistributed |
| **Mapillary** (CC BY-SA street imagery) | a viable future path for per-building facade colour, but a heavy pipeline; not implemented |
| **NYC 3D Building Model (DoITT), CityGML LOD2** | partially used: real roof forms for three landmark BINs in `public/data/landmark_meshes.json`; LOD2 walls are blank planes, so it cannot supply facades |
| **LPC designation reports** | facade material descriptions exist only as unstructured PDFs |
| **CARLA photoreal walkers in datasets** | the MetaHuman terms forbid building a database or training/testing a model; see [Licensing](/data/licensing) |

::: warning What this page cannot verify
The per-dataset counts quoted in `DATA_SOURCES.md` (e.g. 47,267 bike racks, 2.2k colour-tagged buildings, 761 + 6,417
OSM gap-fills) are properties of the fetched snapshot. `data/raw/` is not checked in, so they cannot be re-counted from
this repository. The file names, dataset IDs, field lists and destination code paths above are verified against
`fetch.mjs`, `compile.mjs`, `tile_to_usd.py` and the checked-in 24-tile block.
:::

## Related

- [What we know about each building](/data/building-metadata) — the building sidecar, its sources and coverage, and what the tile drops.
- [Licensing](/data/licensing) — the terms behind each row.
- [Explanation: tile translation](/explanation/conversion/tiles) — the CTL1 sections in full.
- [Reference: licensing and data](/reference/licensing-and-data) — the per-asset reference table.
