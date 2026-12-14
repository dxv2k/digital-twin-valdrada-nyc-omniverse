---
title: Licensing and data
kind: reference
---

# Licensing and data

Every part of Valdrada keeps its own licence: the code is MIT, the documentation and original media are CC BY 4.0, the compiled city is ODbL 1.0 because it contains OpenStreetMap data, and third-party models, motion clips and fonts keep theirs. `LICENSING.md` states the licence of each part with a link to each licence; the notices next to the assets are `data/models/peds24/NOTICE.md`, `data/models/peds24/rb27/NOTICE.md`, `data/models/landmarks/NOTICE_liberty.md`, `out/usd/walkers/NOTICE.md` and `ACKNOWLEDGEMENTS.md`. When this page and `LICENSING.md` disagree, follow `LICENSING.md`.

```mermaid
flowchart LR
  OSM["OpenStreetMap + NYC/NYS open data"] -- "ODbL 1.0" --> City["compiled city<br/>data/tiles, data/data, cityao bake"]
  City --> Sim["core simulation<br/>sim/, core/"]
  City --> Export["OpenUSD export<br/>out/usd, out/usd_full"]
  Export --> Frame["rendered images and labels<br/>© OpenStreetMap contributors"]
  CARLA["CARLA 0.10.0 vehicles and walkers"] -- "CC BY 4.0 + MetaHuman terms" --> Models["data/models/carla, CARLA-derived fleet24 models, data/models/peds24"]
  Rocket["Rocketbox avatars"] -- "MIT" --> Walkers["out/usd/walkers"]
  Style["100STYLE motion clips"] -- "CC BY 4.0" --> Walkers
  Models --> Sim
  Models -- "CARLA vehicles exported to out/usd/vehicles" --> Export
  Walkers --> Export
```

## Repository parts

| Part | Location | Licence | Terms |
|---|---|---|---|
| source code | everything in the repository not listed below | MIT (`LICENSE`) | |
| documentation, figures and original media | `docs-vitepress/`, READMEs, `data/luts/` | CC BY 4.0 | attribution; `LICENSING.md` names `docs/` and `docs-vitepress/assets/figures/` for the documentation |
| compiled city: tiles, derived data, sky-occlusion bake | `data/tiles/`, `data/data/`, `data/textures/cityao.bin` and `cityao.json` | ODbL 1.0 | contains OpenStreetMap data; share-alike, attribution |
| OSM-derived data modules | `sim/city/cpLandData.js`, `cpFloraData.js`, `cpReliefData.js`, `cpLandmarks.js`, `cpLandmarksKit.js`, `cpBethesdaKit.js`, `w125eData.js`, `w125wData.js`, `hptSignData.js`, `hptSignSouth.js`, `hptShoreData.js`, `bryantParkData.js`, `sim/world/vg37Data.js` | ODbL 1.0 for the data; MIT for the code around it | |
| vehicle and prop models | `data/models/carla/`, the CARLA-derived models in `data/models/fleet24/` | CC BY 4.0, CARLA Simulator | attribution "CARLA Simulator (carla.org), CC BY 4.0"; changes listed under [Changes made to CC BY assets](#changes-made-to-cc-by-assets) |
| vehicle bodies from Sketchfab | `data/models/fleet24/taxinv200.glb`, `boxtruck26_vh36.glb` | CC BY 4.0: "Dhl delivery van" by memoov (Nissan NV200) and "Isuzu FFR" by mekanismo | author, title, licence and link in `ACKNOWLEDGEMENTS.md`; both modified |
| original NYC buses, service and delivery vehicles, street trees | `data/models/fleet24/` (`mtalfs`, `mtalfsa`, `mtalfsal`, `mtaxd40`, `mtaxd60`, `nypd`, `uspsllv`, `uspsngdv`, `dsny`, `schoolbus`, `stepvan`, `cargovan`, `boxtruck26`, `foodtruck`, `icecream`), `data/models/trees36/`, `data/models/bxtrees/` | CC BY 4.0, M. K. Turkcan; leaf and bark textures CC0 1.0 | attribution |
| Bethesda Fountain figures | `data/models/cp33/bethesda/` | `angel.glb` CC BY 4.0, "Engel" by noe-3d.at; `cherub.glb` CC0 1.0, "Putto auf Fisch" by noe-3d.at | |
| Central Park boulders | `data/models/cp33/rocks/` | CC0 1.0, Poly Haven scans | |
| pedestrian models, CARLA bank | `data/models/peds24/`, the rowboat passengers baked from them in `data/models/cp33/lakeside/people/` | CC BY 4.0, CARLA Simulator, and Epic Games' MetaHuman terms | see [MetaHuman notice](#metahuman-notice) |
| pedestrian models, Rocketbox set | `data/models/peds24/rb27/` | MIT, Microsoft Rocketbox Avatar Library (`rb27/NOTICE.md`) | Copyright (c) 2020 Microsoft; keep the licence text with the files; citation under [Attribution list](#attribution-list) |
| pedestrian motion clips | `data/models/peds24/clips_gen2.bin`, `clips_gen3.bin` | CC BY 4.0, 100STYLE | attribution "100STYLE dataset, Mason, Starke and Komura (2022), CC BY 4.0"; Zenodo record 8127870 |
| bag and backpack models | baked into `data/models/peds24/` | CC BY 4.0, individual authors | the five titles and authors under [Attribution list](#attribution-list) |
| textures and sky HDRIs | `data/textures/` except `cityao.*` | CC0 1.0, Poly Haven and ambientCG | |
| Alma Mater statue | `data/models/landmarks/alma_mater.glb` | CC BY 4.0, M. K. Turkcan, photogrammetry scan | doi:10.5281/zenodo.10312053 |
| Statue of Liberty | `data/models/landmarks/liberty_statue_l0.glb` to `liberty_statue_l3.glb` | CC BY 4.0, "Statue Of Liberty Bronze Model" by jerryfisher (Sketchfab, obtained via Objaverse 1.0) | author, title and link in `ACKNOWLEDGEMENTS.md`; changes in `data/models/landmarks/NOTICE_liberty.md` |
| Inter and Times Square display typefaces | `data/fonts/`, `data/fonts/ta31/` | SIL Open Font License 1.1 | copyright holders listed in `data/fonts/ta31/FONTS.txt`; each family's licence text is beside its files |
| 125th Street and Hunters Point sign typefaces | `data/fonts/ar33/` | SIL OFL 1.1; Apache License 2.0 for Roboto Slab and Yellowtail | copyright holders listed in `data/fonts/ar33/FONTS.txt`; each licence is beside its files |
| Basis Universal transcoder | `data/basis/basis_transcoder.js`, `basis_transcoder.wasm` | Apache-2.0 | KTX2 texture transcoding; tracked in the repository and bundled in the built client |
| JavaScript libraries installed with npm | `node_modules/` after `npm install` | three.js MIT, earcut ISC, pngjs MIT | installed by the user, not redistributed |
| libraries bundled in the built client | the built client's `Content/assets/` | three.js MIT, postprocessing Zlib, n8ao ISC, ez-tree MIT, meshoptimizer MIT, Basis Universal Apache-2.0 | |
| Electron and Chromium runtime | release builds | MIT (`LICENSE.electron.txt`) and the Chromium licences (`LICENSES.chromium.html`) | |

## Compiled city data

The tiles combine NYC Open Data and New York State open data with OpenStreetMap data: building colours, footprints the city file lacks, the Columbia campus map and the elevated-rail alignments. The data modules above carry further OpenStreetMap data (Central Park, 125th Street, Hunters Point, Bryant Park, hedges and beds) into the simulation.

A database derived from OpenStreetMap must be shared under the Open Database License, so the compiled city is ODbL 1.0. Redistributions and derived databases must carry "© OpenStreetMap contributors" (available under the Open Database Licence, <https://www.openstreetmap.org/copyright>) and remain under the ODbL. The notice must accompany any distribution of the compiled city or imagery rendered from it.

Images, videos and labels rendered from the compiled city are Produced Works under the ODbL. They may be licensed as the producer chooses, provided they carry "© OpenStreetMap contributors". Where vehicles or pedestrians appear they must also carry "CARLA Simulator (carla.org), CC BY 4.0". The MetaHuman notice still applies to the photoreal pedestrians.

Labels and other vector exports are not covered by that statement. Labels that carry per-object world `location`, `extent` or footprint geometry can let the OpenStreetMap-derived geometry be rebuilt, which makes the label set a possible Derived Database under the ODbL. Share such a dataset under the ODbL with the same attribution unless you have checked that it contains no OpenStreetMap-derived geometry; the compiled tiles mix NYC Open Data and OpenStreetMap geometry, so a box cannot be assumed to come from the unrestricted source (`docs-vitepress/data/licensing.md`).

## MetaHuman notice

The photoreal pedestrians are converted from the CARLA 0.10.0 walkers, distributed by CARLA under CC BY 4.0. Their asset names indicate components created with Epic Games' MetaHuman: all 25 bodies have material instances with an `_MH` suffix (128 of 249 material slots) and use MetaHuman-style eye materials (`MI_EyeRefractive`, `MI_EyeOcclusion`). Which meshes and textures derive from MetaHuman cannot be established from the assets, so the whole pedestrian bank is flagged:

- `data/models/peds24/manifest.json` carries `"metahuman": true` in its `license` block;
- `data/models/peds24/NOTICE.md` repeats the notice next to the assets.

MetaHuman-derived components are subject to Epic's MetaHuman licence (<https://www.metahuman.com/license>), which operates through the Unreal Engine EULA, in addition to CC BY 4.0. On artificial intelligence the licence states:

> You can use MetaHuman characters and animation in workflows that incorporate artificial intelligence technology.
> However, you may not use MetaHuman characters or animation curves to build or enhance any database or train or test
> artificial intelligence, machine learning, deep learning, neural networks, or similar technologies (as further
> detailed in the Unreal Engine EULA). This includes the use of rendered output from MetaHuman digital characters and
> animation curves, if created to replicate the functionality of MetaHuman.

The Unreal Engine EULA gives the full terms. Read Epic's current terms before relying on this notice.

In practice:

| Use | The photoreal bank |
|---|---|
| exploring, rendering, publishing images or video, workflows that incorporate AI technology | the photoreal pedestrians may be used, with the attributions above |
| building or enhancing a dataset, training or testing a model | covers the simulator's main uses: recording labelled frames, and training or evaluating perception, prediction or driving models on such frames or in closed loop. Do not use the MetaHuman-derived assets for these unless Epic's terms permit your use; use the procedural pedestrians instead |

Start the simulation server with `--pedestrians procedural`: it replaces the bank with the built-in procedural pedestrians, which use no third-party assets and are MIT-licensed like the rest of the code, and it exposes one walker blueprint, `walker.pedestrian.procedural`. In the browser client, the URL parameter `?crowd=0` does the same. See [How to record a dataset](/how-to/record-a-dataset) and [Control walkers](/how-to/control-walkers).

## Omniverse walker export

`out/usd/walkers/` is a derived work with its own notice (`out/usd/walkers/NOTICE.md`):

| Part | Files | Licence |
|---|---|---|
| Rocketbox bodies, materials, textures | 49 `<body>.usda` layers and `textures/` | MIT, Microsoft Rocketbox Avatar Library |
| motion clips, retargeted and resampled | `clips.npz` | CC BY 4.0, 100STYLE |
| CARLA peds24 bodies and their `AS_*` clips | not included | CC BY 4.0, CARLA Simulator, and Epic Games' MetaHuman terms |
| manifest, README, notice | `manifest.json`, `README.md`, `NOTICE.md` | MIT (repository code and media terms) |

`clips.npz` holds the 100STYLE walk, idle and run clips (`s_*` names; 39 clips, `clip_kind` values `walk`, `idle`, `run`). Changes made for the export: retargeting to the Rocketbox gen2 skeleton, resampling to 30 fps, the +X-forward root turn, loop centring of the hips' horizontal path, per-body hips scaling and a per-body per-frame ground offset.

The CARLA peds24 bodies and their `AS_*` animation clips remain in `data/models/peds24/` under CARLA's CC BY 4.0 and the MetaHuman flag. They are not exported or redistributed in `out/usd/walkers/`. The `AS_*` clips were removed because their provenance could not be established: `clips.json` names them `AS_*` while `LICENSING.md` credits only 100STYLE for motion clips, and MetaHuman animation curves cannot be cleared of the MetaHuman provenance. The 100STYLE clips contain no child-proportioned locomotion; children are drawn with the adult neutral pair.

The live Omniverse pool never references a CARLA body: `WalkerPool` substitutes a CARLA variant with a Rocketbox body (`manifest.substitutions`), and the procedural blueprint maps uniformly over the 49 Rocketbox bodies. No CARLA or MetaHuman asset is drawn in the renderer.

## Changes made to CC BY assets

CC BY 4.0 requires an indication of changes. Where the changes are listed:

| Asset | Changes |
|---|---|
| CARLA vehicles, props and walkers (`data/models/carla/` from CARLA 0.9.15, `fleet24/` 16 vehicle models and `peds24/` 25 pedestrian bodies in 37 outfit variants from CARLA 0.10.0) | converted from CARLA; NYC-specific edits: taxi and police liveries, New York licence plates, a plain white box-truck body, removed CARLA lettering and recalibrated skin tones |
| Alma Mater scan | cut to the bronze, its throne and the stone die and simplified by `tools/assets/alma_mater.mjs` |
| Statue of Liberty scan | scaled and fitted to the Historic American Engineering Record's drawings (HAER NY-138, 44.93 m from the statue's base to the flame), the scan's base removed, retextured and decimated by `tools/assets/liberty_bake.py` and `tools/assets/liberty_statue.mjs`; the full list is in `data/models/landmarks/NOTICE_liberty.md` |
| Sketchfab vehicle bodies (NV200, Isuzu FFR) and "Kanken backpack" | modified; "Kanken backpack" recoloured |
| 100STYLE clips | retargeted onto the pedestrian skeleton (`peds24/clips_gen2.bin`); further changes for the walker export under [Omniverse walker export](#omniverse-walker-export) |

## Attribution list

Every external source named in `ACKNOWLEDGEMENTS.md`, with the credit its licence requires. The Sketchfab links for the authors named below are in `ACKNOWLEDGEMENTS.md` and [Acknowledgements](/data/acknowledgements).

### City data

| Source | What it supplies | Terms and credit |
|---|---|---|
| City of New York, NYC Open Data | Building Footprints (`5zhs-2jue`); PLUTO (`64uk-42ks`); DOB NOW: Safety – Facades Compliance Filings (`xubg-57si`); Street Centerline, CSCL (`inkn-q76z`); 2015 Street Tree Census (`uvpi-gqnh`); NYCDEP Citywide Hydrants (`5bgh-vtsn`); Parks Properties (`enfh-gkve`); Borough Boundaries (`gthc-hcne`); Bus Stop Shelters (`t4f2-8md7`); LinkNYC Kiosks (`s4kf-3yrf`); DOT Bicycle Parking (`592z-n7dk`); Bus Lanes – Local Streets (`ycrg-ses3`); Planimetric Database: Sidewalk (`52n9-sdep`), Roadbed (`i36f-5ih7`), Median (`ees7-4ufv`), Parking Lot (`7cgt-uhhz`), Public Plazas (`ue2e-9jm2`) and Open Space, Parks (`y6ja-fw4f`) and Other (`b7j8-z8a7`); drinking-water tank inspection records (building identification numbers only); the DoITT NYC 3D Building Model (CityGML LOD2, 2014) | NYC Open Data terms of use |
| New York State, data.ny.gov | MTA Subway Entrances and Exits, 2024 (`i9wp-a4ja`); NYSERDA Statewide Distributed Solar Projects (locations, module counts) | NYS open data terms |
| OpenStreetMap contributors | `building:colour` tags, gap-fill building footprints, the Columbia University campus micro-map and elevated-rail alignments; contained in the compiled tiles and in `data/data/` | © OpenStreetMap contributors, Open Database Licence (ODbL 1.0), <https://www.openstreetmap.org/copyright>; the attribution must accompany any distribution of the compiled city or imagery rendered from it |
| U.S. Geological Survey | 3DEP elevation (via AWS Terrain Tiles) for park relief | public domain |
| M. L. Treglia et al., The Nature Conservancy (2016) | green-roof footprints for New York City (Zenodo 1469674); the tiles carry a derived one-bit roof flag, not the footprints | the record's own terms of use, not an open licence: the authors are acknowledged as data contributors, and sale, distribution or loan of the data itself needs The Nature Conservancy's approval; credit Treglia et al. and The Nature Conservancy |
| A. Wu and F. Biljecki, *Roofpedia: automatic mapping of green and solar roofs for an open roofscape registry and evaluation of urban sustainability*, Landscape and Urban Planning 214 (2021), <https://github.com/ualsg/Roofpedia> | detected green and solar roofs, read into two roof bits | code MIT; the data's licence is on its figshare record (doi:10.6084/m9.figshare.19314422) and is not recorded in the repository; cite the paper |
| Federal Highway Administration | pavement-arrow outlines (MUTCD 2009, Figure 3B-24) and the Standard Alphabets for Traffic Control Devices (Series C) glyph outlines, extracted from the official PDFs | public domain |

`docs-vitepress/data/licensing.md` also records NOAA Electronic Navigational Charts and USGS NAIP (public domain), USFS and MRLC NLCD 2021 Tree Canopy Cover (public domain; courtesy credit), and the far backdrop chunks built from OSM land polygons, Geofabrik extracts and Microsoft Global ML Building Footprints (ODbL; "Microsoft Global ML Building Footprints (ODbL)").

### 3D models and animation

| Source | What it supplies | Terms and credit |
|---|---|---|
| CARLA Simulator (<https://carla.org>) | `data/models/carla/`: vehicles and about 180 street, construction and trash props, converted from CARLA 0.9.15; `data/models/fleet24/`: 16 vehicle models, converted from CARLA 0.10.0; `data/models/peds24/`: 25 pedestrian bodies in 37 outfit variants, converted from CARLA 0.10.0 | CC BY 4.0; *Vehicle and pedestrian models: CARLA Simulator (carla.org), CC BY 4.0.* Edits are listed under [Changes made to CC BY assets](#changes-made-to-cc-by-assets). The pedestrian bank also falls under Epic's MetaHuman licence (see [MetaHuman notice](#metahuman-notice) and `--pedestrians procedural`) |
| Microsoft Rocketbox Avatar Library (<https://github.com/microsoft/Microsoft-Rocketbox>) | `data/models/peds24/rb27/`: 49 pedestrian bodies (45 adults, 4 children), re-bound to the pedestrian skeleton | MIT licence, Copyright (c) 2020 Microsoft; the licence text travels with the files in `rb27/NOTICE.md`; cite M. Gonzalez-Franco et al., *The Rocketbox Library and the Utility of Freely Available Rigged Avatars*, Frontiers in Virtual Reality 1, 2020, doi:10.3389/frvir.2020.561558 |
| Alma Mater photogrammetry scan by M. K. Turkcan (<https://doi.org/10.5281/zenodo.10312053>) | `data/models/landmarks/alma_mater.glb`, the statue on the Low Library steps (Daniel Chester French, 1903) | CC BY 4.0 |
| "Statue Of Liberty Bronze Model" by jerryfisher (Sketchfab, obtained via Objaverse 1.0) | `data/models/landmarks/liberty_statue_l0.glb` to `_l3.glb`, a photogrammetry scan of a 19th-century bronze model of the statue | CC BY 4.0, <http://creativecommons.org/licenses/by/4.0/>; changes in `NOTICE_liberty.md` beside the models |
| 100STYLE locomotion dataset: I. Mason, S. Starke and T. Komura, *Real-Time Style Modelling of Human Locomotion via Feature-Wise Transformations and Local Motion Phases*, 2022, Zenodo record 8127870 | sixteen styles (walk and idle) and four further walks, retargeted onto the pedestrian skeleton (`peds24/clips_gen2.bin`) | CC BY 4.0; "100STYLE dataset, Mason, Starke and Komura (2022), CC BY 4.0" |
| Bag and backpack models (Sketchfab, obtained via Objaverse 1.0) | "Retreat Herschel bag" by alban; "Kanken backpack" by Modelified (recoloured); "Sling Bag" by Hydro3D Solution; "Feuerwear Shoulder Bag Walter UK" by Feuerwear; "Worn leather handbag" by Lassi Kaukonen | each CC BY 4.0 |

### Textures, skies and fonts

| Source | What it supplies | Terms and credit |
|---|---|---|
| Poly Haven (<https://polyhaven.com>) | PBR sets `asphalt_02`, `dirty_concrete`, `leafy_grass`, `concrete_pavement_03`, `red_bricks_04`, `brown_brick_02`, `white_bricks`, `sandstone_blocks_04`, `plastered_wall_05`, `stone_wall_03`, `sandstone_blocks_08`, `concrete_floor_worn_001` (the Columbia campus stone), `asphalt_pit_lane`, `aerial_asphalt_01`, `gravel_floor_02` (the ground's asphalt and crushed stone); eight 4K sky HDRIs | CC0 1.0 |
| ambientCG (<https://ambientcg.com>) | Asphalt025C, Asphalt031, Concrete031, Concrete037, Concrete048, Grass004, PavingStones128, Bricks090 | CC0 1.0 |
| Inter by Rasmus Andersson | `data/fonts/` | SIL Open Font License 1.1 (`data/fonts/OFL.txt`) |
| Google Fonts display families on the Times Square boards and shop signs | twenty families in `data/fonts/ta31/` | each under the SIL Open Font License 1.1; `data/fonts/ta31/FONTS.txt` lists them with their copyright holders, and each family's licence text is beside its files |
| colour-grade LUTs and storefront signage | `data/luts/` and generated in this repository | original media, CC BY 4.0 |

### Software

| Component | Licence | Use |
|---|---|---|
| three.js 0.185 | MIT | renderer (bundled) |
| postprocessing 6.39 | Zlib | post-processing passes (bundled) |
| n8ao 2.0 | ISC | ambient occlusion (bundled) |
| ez-tree 1.1 (Dan Greenheck) | MIT | parametric trees (bundled) |
| earcut 3.2 | ISC | polygon triangulation (bundled, compiler) |
| meshoptimizer decoder | MIT | mesh decompression (bundled) |
| Basis Universal transcoder | Apache-2.0 | KTX2 texture transcoding (bundled; `data/basis/`) |
| Electron 44 (Chromium, Node.js) | MIT; Chromium licences in `LICENSES.chromium.html` | simulation server runtime (release builds) |
| Vite 8, pngjs | MIT | build and tooling |
| @electron/packager | BSD-2-Clause | release packaging |
| Playwright, puppeteer-core | Apache-2.0 | headless render harnesses (tooling only) |
| ffmpeg-static | GPL-3.0-or-later | video tooling only; not bundled or distributed |
| Turbo colour map, polynomial fit (Anton Mikhailov, Google) | Apache-2.0 | depth visualisation in `tools/figures/` |

Design references, both MIT-licensed: BuildingGeneratorThreeJS by achrefelouafi for the precipitation and wet-surface model and the window air-conditioner kit, and Threejs-Awesome-Graphics-Agent-Skills for the precipitation-surface conventions.

### Reference imagery and earlier work

During development, Google Street View panoramas and web photographs of New York buildings were viewed as visual references for comparison renders. They are not contained in this repository, the compiled city or any release. No such image has been used as a texture, as a source of geometry or as training data.

The project was published as BoundlessNYC up to version 0.3.0 and renamed Valdrada in version 0.3.1, to avoid confusion with the earlier Boundless project, which is a separate work. Valdrada acknowledges that earlier work: M. K. Turkcan, Y. Li, C. Zang, J. Ghaderi, G. Zussman and Z. Kostic. *Boundless: Generating photorealistic synthetic data for object detection in urban streetscapes.* arXiv:2409.03022, 2024, <https://arxiv.org/abs/2409.03022>. To cite Valdrada itself, use `CITATION.cff`.

## Attribution summary

| Use | Attribution |
|---|---|
| code | MIT notice |
| documentation and original media | CC BY 4.0 |
| compiled city, derived databases, produced images of the city | "© OpenStreetMap contributors", ODbL 1.0, linked to <https://www.openstreetmap.org/copyright> |
| CARLA-derived vehicles or pedestrians | "CARLA Simulator (carla.org), CC BY 4.0" |
| NV200 taxi and box-truck bodies | CC BY 4.0, "Dhl delivery van" by memoov and "Isuzu FFR" by mekanismo |
| Statue of Liberty | CC BY 4.0, "Statue Of Liberty Bronze Model" by jerryfisher |
| Rocketbox walkers | MIT, Copyright (c) 2020 Microsoft, Microsoft Rocketbox Avatar Library; Gonzalez-Franco et al., Frontiers in Virtual Reality 1, 2020, doi:10.3389/frvir.2020.561558 |
| 100STYLE clips | "100STYLE dataset, Mason, Starke and Komura (2022), CC BY 4.0", Zenodo record 8127870 |
| green-roof data | credit Treglia et al. and The Nature Conservancy (2016) |
| Roofpedia data | cite Wu and Biljecki (2021) |
| MetaHuman-derived pedestrians | the attributions above plus Epic's MetaHuman terms |

## Related

- [Explanation: ground truth](/explanation/ground-truth) — how labels and assets are separated.
- [Explanation: Omniverse status and risks](/explanation/omniverse-status-and-risks) — the walker-export constraint.
- [Control walkers](/how-to/control-walkers) and [Record a dataset](/how-to/record-a-dataset).
