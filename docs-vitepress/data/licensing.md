---
title: Licensing
kind: data
---

# Licensing

Valdrada combines original code, original documentation, data compiled from public records and third-party assets.
Each part carries its own licence: code is MIT, documentation and original media are CC BY 4.0, the compiled city is
ODbL 1.0 because it contains OpenStreetMap data, and third-party assets keep their licences. The photoreal pedestrians
additionally fall under Epic Games' MetaHuman terms.

```mermaid
flowchart LR
  CODE["repository code<br/>LICENSE"] --> MIT["MIT"]
  DOCS["docs-vitepress, READMEs,<br/>figures, LUTs"] --> CCBY["CC BY 4.0"]
  CITY["data/tiles, data/data,<br/>data/textures/cityao.*"] --> ODBL["ODbL 1.0<br/>© OpenStreetMap contributors"]
  ASSETS["models, textures, fonts"] --> PER["per bank<br/>CARLA CC BY, Rocketbox MIT,<br/>100STYLE CC BY, CC0, OFL"]
  PEDS["data/models/peds24<br/>CARLA photoreal bank"] --> MH["CC BY 4.0<br/>plus MetaHuman terms"]
  ODBL --> PROD["rendered image or video"]
  MH --> PROD
  PROD --> NOTICE["always the OSM notice;<br/>the CARLA notice if vehicles or walkers appear;<br/>the MetaHuman terms if the photoreal bank appears"]
```

`LICENSING.md` at the repository root is authoritative. This page is the data and asset view; the
[reference page](/reference/licensing-and-data) carries the same terms beside the rest of the reference.

## Repository parts

| Part | Location | Licence | Terms |
|---|---|---|---|
| Source code | everything in the repository not listed below | MIT (`LICENSE`) | keep the notice |
| Documentation, figures and original media | `docs-vitepress/`, the READMEs, `docs-vitepress/assets/figures/`, `data/luts/` | CC BY 4.0 | attribution |
| Compiled city: tiles, derived data, sky-occlusion bake | `data/tiles/`, `data/data/`, `data/textures/cityao.*` | ODbL 1.0 | contains OpenStreetMap data; share-alike, attribution |
| Backdrop chunks (far levels outside the city) | `BD<lv>_<i>_<j>.bin`, built by `tools/lod/build_backdrop.mjs`; not in the repository and not near tiles | ODbL 1.0 | built from OpenStreetMap, OSM land polygons and Microsoft Global ML Building Footprints (ODbL); a published chunk set carries the same notice |
| OSM-derived data modules | `sim/city/cpLandData.js`, `cpFloraData.js`, `cpReliefData.js`, `cpLandmarks*.js`, `cpBethesdaKit.js`, `w125eData.js`, `w125wData.js`, `hptSignData.js`, `hptSignSouth.js`, `hptShoreData.js`, `bryantParkData.js`, `sim/world/vg37Data.js` | ODbL 1.0 for the data; MIT for the code around it | each file's header carries the notice |
| Vehicle and prop models | `data/models/carla/`, the CARLA-derived models in `data/models/fleet24/` | CC BY 4.0, CARLA Simulator | “CARLA Simulator (carla.org), CC BY 4.0” |
| Vehicle bodies from Sketchfab | `data/models/fleet24/taxinv200.glb`, `boxtruck26_vh36.glb` | CC BY 4.0: "Dhl delivery van" by memoov (Nissan NV200) and "Isuzu FFR" by mekanismo | author, title, licence and link in [Acknowledgements](/data/acknowledgements#_3d-models-and-animation); both modified |
| Statue of Liberty | `data/models/landmarks/liberty_statue_l0.glb` to `_l3.glb` | CC BY 4.0, "Statue Of Liberty Bronze Model" by jerryfisher (Sketchfab, via Objaverse 1.0) | author, title and link in [Acknowledgements](/data/acknowledgements#_3d-models-and-animation); changes in `NOTICE_liberty.md` |
| Original NYC buses, service and delivery vehicles, tree sets | `data/models/fleet24/` (`mtalfs`, `mtalfsa`, `mtalfsal`, `mtaxd40`, `mtaxd60`, `nypd`, `uspsllv`, `uspsngdv`, `dsny`, `schoolbus`, `stepvan`, `cargovan`, `boxtruck26`, `foodtruck`, `icecream`), `data/models/trees36/`, `data/models/bxtrees/` | CC BY 4.0, M. K. Turkcan; leaf and bark textures CC0 1.0 | attribution |
| Bethesda Fountain figures | `data/models/cp33/bethesda/` | `angel.glb` CC BY 4.0, “Engel” by noe-3d.at; `cherub.glb` CC0 1.0, “Putto auf Fisch” by noe-3d.at | |
| Central Park boulders | `data/models/cp33/rocks/` | CC0 1.0, Poly Haven scans | |
| Pedestrian models, CARLA bank | `data/models/peds24/`; rowboat passengers baked from them in `data/models/cp33/lakeside/people/` | CC BY 4.0, CARLA Simulator, **and Epic Games' MetaHuman terms** | see [MetaHuman notice](#metahuman-notice) |
| Pedestrian models, Rocketbox set | `data/models/peds24/rb27/` | MIT, Microsoft Rocketbox Avatar Library (`rb27/NOTICE.md`) | keep the licence text with the files |
| Pedestrian motion clips | `data/models/peds24/clips_*.bin` | CC BY 4.0, 100STYLE | “100STYLE dataset, Mason, Starke and Komura (2022), CC BY 4.0” |
| Bag and backpack models | baked into `data/models/peds24/` | CC BY 4.0, individual authors | [Acknowledgements](/data/acknowledgements) |
| Textures and sky HDRIs | `data/textures/` except `cityao.*` | CC0 1.0, Poly Haven and ambientCG | |
| Alma Mater statue | `data/models/landmarks/alma_mater.glb` | CC BY 4.0, M. K. Turkcan, photogrammetry scan | doi:10.5281/zenodo.10312053 |
| Inter and Times Square display typefaces | `data/fonts/`, `data/fonts/ta31/` | SIL Open Font License 1.1 | copyright holders in `FONTS.txt` |
| 125th Street and Hunters Point sign typefaces | `data/fonts/ar33/` | SIL OFL 1.1; Apache License 2.0 for Roboto Slab and Yellowtail | `FONTS.txt`, each licence beside its files |
| Libraries and binaries installed for the code and the asset tools | `node_modules/` after `npm install`; `tools/assets/node_modules/` after `npm install` there | three.js MIT, earcut ISC, pngjs MIT, @gltf-transform MIT, meshoptimizer MIT, Basis Universal Apache-2.0, sharp Apache-2.0 | installed by the user, not redistributed |

### Listed in LICENSING.md, not present on this branch

The root `LICENSING.md` still lists the rows below. Their directories or bundles are not in this branch (no `docs/` or
`Blender/` directory, no Electron or browser client build), so nothing here ships under them today. They are kept because
the terms stay in force for any release or earlier checkout that contains those files.

| Part | Location in `LICENSING.md` | Licence |
|---|---|---|
| Documentation, figures and other original media | `docs/` | CC BY 4.0 (on this branch the documentation is `docs-vitepress/`, listed above) |
| Original models: the Blender tree sets | `Blender/bxtrees/`, `Blender/bxtrees2/` | CC BY 4.0, M. K. Turkcan; leaf and bark textures CC0 1.0 |
| Textures and sky HDRIs | `Blender/bxwin/` | CC0 1.0, Poly Haven and ambientCG |
| Libraries bundled in the built client | dataset `Content/assets/` | three.js MIT, postprocessing Zlib, n8ao ISC, ez-tree MIT, meshoptimizer MIT, Basis Universal Apache-2.0 |
| Electron and Chromium runtime | release builds | MIT (`LICENSE.electron.txt`) and the Chromium licences (`LICENSES.chromium.html`) |

## Data terms

| Source | What we use | Licence | What it obliges |
|---|---|---|---|
| NYC Open Data (Socrata) | footprints, PLUTO, FISP, CSCL, trees, hydrants, parks, boundaries, shelters, kiosks, racks, rail, planimetric, bus lanes | NYC Open Data terms of use (no use restrictions) | none; courtesy attribution |
| New York State, `data.ny.gov` | MTA subway entrances, NYSERDA solar | NYS open data terms | none |
| OpenStreetMap | building colours, gap-fill footprints, Columbia campus, Central Park, 125th Street, Hunters Point, Bryant Park, hedges, marinas, backdrop | **ODbL 1.0** | “© OpenStreetMap contributors, ODbL 1.0”, linked to <https://www.openstreetmap.org/copyright>; a derived database published is ODbL |
| USGS | 3DEP elevation, NAIP orthoimagery | public domain | none |
| NOAA | Electronic Navigational Charts | public domain | none |
| FHWA | MUTCD 2009 Figure 3B-24, Standard Alphabets Series C | public domain | none |
| CARLA Simulator | vehicles, props, photoreal walkers | CC BY 4.0 | “CARLA Simulator (carla.org), CC BY 4.0” |
| 100STYLE | walk and idle motion clips | CC BY 4.0 | dataset citation |
| Microsoft Rocketbox | 49 rigged avatars | MIT | copyright notice |
| Sketchfab authors via Objaverse | bags, Statue of Liberty, NV200 and box-truck bodies | CC BY 4.0 (the models used) | author and model attribution |
| Poly Haven, ambientCG | textures, HDRIs, boulders | CC0 1.0 | none |
| Google Fonts | sign and display typefaces | SIL OFL 1.1; Apache 2.0 for Roboto Slab and Yellowtail | licence text with the files |
| The Nature Conservancy (Treglia et al., 2016, Zenodo 1469674) | building identification numbers of green roofs, read into one roof bit; the cached file is not in the repository | the record's own terms of use, not an open licence: authors acknowledged as data contributors; sale, distribution or loan of the data itself needs the Conservancy's approval | credit Treglia et al. and The Nature Conservancy; the tiles carry a derived one-bit flag, not the footprints |
| Roofpedia (Wu and Biljecki, 2021) | detected green and solar roofs, read into two roof bits; the cached file is not in the repository | code MIT; the data's licence is on its figshare record (doi:10.6084/m9.figshare.19314422) and is not recorded in the repository | cite the paper |
| USFS and MRLC NLCD 2021 Tree Canopy Cover | percent cover for tree crowns; no tool in this repository reads it | U.S. federal data, public domain | none; courtesy credit to USFS and MRLC |
| OSM land polygons (osmdata.openstreetmap.de) and Geofabrik extracts | backdrop coastline, buildings, land use, roads, docks and marinas | **ODbL 1.0** | “© OpenStreetMap contributors, ODbL 1.0” |
| Microsoft Global ML Building Footprints | backdrop footprints no OSM building covers | ODbL 1.0 | “Microsoft Global ML Building Footprints (ODbL)” |

## The compiled city

The near tiles in `data/tiles/` combine NYC Open Data and New York State open data with OpenStreetMap data: building
colours, footprints the city file lacks, the Columbia campus map and the elevated-rail alignments. The backdrop is not
in them: its far chunks (`BD<lv>_<i>_<j>.bin`) are built outside the repository from OpenStreetMap extracts, OSM land
polygons and Microsoft Global ML Building Footprints, and are ODbL as well. The data modules listed above carry further
OpenStreetMap data (Central Park, 125th Street, Hunters Point, Bryant Park, hedges and beds) into the running
simulation. A database derived from OpenStreetMap must be shared under the Open Database License, so the compiled city
is released under **ODbL 1.0**. Redistributions and derived databases must carry “© OpenStreetMap contributors, ODbL
1.0” (with a link to <https://www.openstreetmap.org/copyright>) and remain under the ODbL.

Images, videos and labels rendered from the compiled city are **Produced Works** under the ODbL. They may be licensed as
the producer chooses, provided they carry “© OpenStreetMap contributors, ODbL 1.0” with a link to
<https://www.openstreetmap.org/copyright>. Where vehicles or pedestrians appear they must also carry “CARLA Simulator
(carla.org), CC BY 4.0”. The MetaHuman notice still applies to the photoreal pedestrians.

Labels and other vector exports are not covered by that statement. Labels that carry per-object world `location`,
`extent` or footprint geometry can let the OpenStreetMap-derived geometry be rebuilt, which makes the label set a
possible Derived Database under the ODbL. Share such a dataset under the ODbL with the same attribution unless you have
checked that it contains no OpenStreetMap-derived geometry. The compiled tiles mix NYC Open Data and OpenStreetMap
geometry, so a box cannot be assumed to come from the unrestricted source.

## MetaHuman notice

The photoreal pedestrians are converted from the CARLA 0.10.0 walkers, distributed by CARLA under CC BY 4.0. Their
asset names indicate components created with Epic Games' MetaHuman: all 25 bodies have material instances with an `_MH`
suffix (128 of 249 material slots) and use MetaHuman-style eye materials (`MI_EyeRefractive`, `MI_EyeOcclusion`). Which
meshes and textures derive from MetaHuman cannot be established from the assets, so the whole pedestrian bank is
flagged:

- `data/models/peds24/manifest.json` carries `"metahuman": true` in its `license` block;
- `data/models/peds24/NOTICE.md` repeats the notice next to the assets.

MetaHuman-derived components are subject to Epic's MetaHuman licence (<https://www.metahuman.com/license>), which
operates through the Unreal Engine EULA, in addition to CC BY 4.0. On artificial intelligence the licence states:

> You can use MetaHuman characters and animation in workflows that incorporate artificial intelligence technology.
> However, you may not use MetaHuman characters or animation curves to build or enhance any database or train or test
> artificial intelligence, machine learning, deep learning, neural networks, or similar technologies (as further
> detailed in the Unreal Engine EULA). This includes the use of rendered output from MetaHuman digital characters and
> animation curves, if created to replicate the functionality of MetaHuman.

The Unreal Engine EULA gives the full terms. Read Epic's current terms before relying on this notice.

In practice:

| Use | The photoreal bank |
|---|---|
| exploring, rendering, publishing images or video, workflows that incorporate AI | permitted with the attributions above |
| building or enhancing a dataset, training or testing a model: recording labelled frames, and training or evaluating perception, prediction or driving models on such frames or in closed loop | not permitted unless Epic's terms permit the use; use the procedural pedestrians instead |

Dataset work must not use the MetaHuman-derived bank unless Epic's terms permit the use. Start the simulation core with
`--pedestrians procedural`: it replaces the bank with built-in procedural pedestrians (no third-party assets, MIT
like the rest of the code) and exposes one walker blueprint, `walker.pedestrian.procedural`. The Omniverse renderer's
walker pool never loads the MetaHuman-derived bank: it draws the 49 Rocketbox bodies and substitutes one of them for any
CARLA variant the API asks for. See [How to record a dataset](/how-to/record-a-dataset) and
[Control walkers](/how-to/control-walkers).

## Omniverse walker export

`out/usd/walkers/` is a derived work with its own notice (`out/usd/walkers/NOTICE.md`):

| Part | Files | Licence |
|---|---|---|
| Rocketbox bodies, materials, textures | 49 `<body>.usda` layers and `textures/` | MIT, Microsoft Rocketbox Avatar Library |
| Motion clips, retargeted and resampled | `clips.npz` | CC BY 4.0, 100STYLE |
| CARLA peds24 bodies and their `AS_*` clips | **not included** | CC BY 4.0, CARLA Simulator, and Epic Games' MetaHuman terms |
| Manifest, README, notice | `manifest.json`, `README.md`, `NOTICE.md` | MIT (repository code and media terms) |

`clips.npz` holds only the 100STYLE walk and idle clips (`s_*`; every source in `clips.json` begins `S100_`). Changes
made for the export: retargeting to the Rocketbox gen2 skeleton, resampling to 30 fps, the +X-forward root turn, loop
centring of the hips' horizontal path, per-body hips scaling and a per-body per-frame ground offset.

The CARLA peds24 bodies and their `AS_*` animation clips remain in `data/models/peds24/` under CARLA's CC BY 4.0
and the MetaHuman flag. They are not exported or redistributed in `out/usd/walkers/`. The `AS_*` clips were removed
because their provenance could not be established: `clips.json` names them `AS_*` while `LICENSING.md` credits only
100STYLE for motion clips, and MetaHuman animation curves cannot be cleared of the MetaHuman provenance. The 100STYLE
clips contain no child-proportioned locomotion; children are drawn with the adult neutral pair.

The live Omniverse pool never references a CARLA body: a CARLA variant request is substituted with a Rocketbox body
(`manifest.substitutions`), and the procedural blueprint maps uniformly over the 49 Rocketbox bodies. This is a licence
constraint as well as a renderer design choice.

## Attribution summary

| Use | Attribution |
|---|---|
| code | MIT notice |
| documentation and original media | CC BY 4.0 |
| compiled city, derived databases (including label or vector datasets that can rebuild its geometry) | “© OpenStreetMap contributors, ODbL 1.0”, linked to <https://www.openstreetmap.org/copyright>; share-alike |
| produced images and video of the city | “© OpenStreetMap contributors, ODbL 1.0”, linked to <https://www.openstreetmap.org/copyright> |
| CARLA-derived vehicles or pedestrians | “CARLA Simulator (carla.org), CC BY 4.0” |
| NV200 taxi and box-truck bodies | CC BY 4.0, "Dhl delivery van" by memoov and "Isuzu FFR" by mekanismo, with the Sketchfab links in Acknowledgements |
| Statue of Liberty | CC BY 4.0, "Statue Of Liberty Bronze Model" by jerryfisher, with the Sketchfab link in Acknowledgements |
| Rocketbox walkers | MIT, Microsoft Rocketbox Avatar Library |
| 100STYLE clips | “100STYLE dataset, Mason, Starke and Komura (2022), CC BY 4.0” |
| MetaHuman-derived pedestrians | the attributions above plus Epic's MetaHuman terms |

## Related

- [Acknowledgements](/data/acknowledgements) — every source and the full attribution text.
- [Data sources and provenance](/data/sources) — which dataset lands where.
- [Explanation: ground truth](/explanation/ground-truth) — why labels and assets are separated.
- [Explanation: Omniverse status and risks](/explanation/omniverse-status-and-risks) — the walker-export constraint.
