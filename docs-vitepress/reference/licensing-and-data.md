---
title: Licensing and data
kind: reference
---

# Licensing and data

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

Each part of Valdrada carries its own licence. The authoritative file is `LICENSING.md`; this page is the per-asset view
and the data terms that follow from the compiled city.

## Repository parts

| Part | Location | Licence | Terms |
|---|---|---|---|
| source code | everything in the repository not listed below | MIT (`LICENSE`) | |
| documentation, figures and original media | `docs/`, READMEs, `docs-vitepress/assets/figures/`, `data/luts/` | CC BY 4.0 | attribution |
| compiled city: tiles, derived data, sky-occlusion bake | `data/tiles/`, `data/data/`, `data/textures/cityao.*`, `data/data/` | ODbL 1.0 | contains OpenStreetMap data; share-alike, attribution |
| OSM-derived data modules | the files under `sim/` whose header carries the ODbL notice: `city/cpLandData.js`, `cpFloraData.js`, `cpReliefData.js`, `cpLandmarks.js`, `cpLandmarksKit.js`, `cpBethesdaKit.js`, `w125eData.js`, `w125wData.js`, `hptSignData.js`, `hptSignSouth.js`, `hptShoreData.js`, `bryantParkData.js`, `world/vg37Data.js` | ODbL 1.0 for the data; MIT for the code around it | |
| vehicle and prop models | `data/models/carla/`, the CARLA-derived models in `data/models/fleet24/` | CC BY 4.0, CARLA Simulator | attribution "CARLA Simulator (carla.org), CC BY 4.0" |
| vehicle bodies from Sketchfab | `data/models/fleet24/taxinv200.glb`, `boxtruck26_vh36.glb` | CC BY 4.0, memoov and mekanismo | see `ACKNOWLEDGEMENTS.md` |
| original NYC buses, service and delivery vehicles, street trees, Blender tree sets | `data/models/fleet24/` (`mtalfs`, `mtalfsa`, `mtalfsal`, `mtaxd40`, `mtaxd60`, `nypd`, `uspsllv`, `uspsngdv`, `dsny`, `schoolbus`, `stepvan`, `cargovan`, `boxtruck26`, `foodtruck`, `icecream`), `data/models/trees36/`, `data/models/bxtrees/`, `Blender/bxtrees/`, `Blender/bxtrees2/` | CC BY 4.0, M. K. Turkcan; leaf and bark textures CC0 1.0 | attribution |
| Bethesda Fountain figures | `data/models/cp33/bethesda/` | `angel.glb` CC BY 4.0, "Engel" by noe-3d.at; `cherub.glb` CC0 1.0, "Putto auf Fisch" by noe-3d.at | |
| Central Park boulders | `data/models/cp33/rocks/` | CC0 1.0, Poly Haven scans | |
| pedestrian models, CARLA bank | `data/models/peds24/`, the rowboat passengers baked from them in `data/models/cp33/lakeside/people/` | CC BY 4.0, CARLA Simulator, **and Epic Games' MetaHuman terms** | see [MetaHuman notice](#metahuman-notice) |
| pedestrian models, Rocketbox set | `data/models/peds24/rb27/` | MIT, Microsoft Rocketbox Avatar Library (`rb27/NOTICE.md`) | |
| pedestrian motion clips | `data/models/peds24/clips_*.bin` | CC BY 4.0, 100STYLE | attribution "100STYLE dataset, Mason, Starke and Komura (2022), CC BY 4.0" |
| bag and backpack models | baked into `data/models/peds24/` | CC BY 4.0, individual authors | `ACKNOWLEDGEMENTS.md` |
| textures and sky HDRIs | `data/textures/` except `cityao.*`; `Blender/bxwin/` | CC0 1.0, Poly Haven and ambientCG | |
| Alma Mater statue | `data/models/landmarks/alma_mater.glb` | CC BY 4.0, M. K. Turkcan, photogrammetry scan | doi:10.5281/zenodo.10312053 |
| Inter and Times Square display typefaces | `data/fonts/`, `data/fonts/ta31/` | SIL Open Font License 1.1 | copyright holders listed in `FONTS.txt` |
| 125th Street and Hunters Point sign typefaces | `data/fonts/ar33/` | SIL OFL 1.1; Apache License 2.0 for Roboto Slab and Yellowtail | `FONTS.txt` |
| Bundled JavaScript libraries | `node_modules/` after `npm install` | three.js MIT, earcut ISC, meshoptimizer MIT, Basis Universal Apache-2.0 | installed by the user, not redistributed |

## Compiled city data

The tiles combine NYC Open Data and New York State open data with OpenStreetMap data: building colours, footprints the
city file lacks, the Columbia campus map and the elevated-rail alignments. The data modules above carry further
OpenStreetMap data (Central Park, 125th Street, Hunters Point, Bryant Park, hedges and beds) into the client.

A database derived from OpenStreetMap must be shared under the Open Database License, so the compiled city is ODbL 1.0.
Redistributions and derived databases must carry "© OpenStreetMap contributors" and remain under the ODbL.

Images, videos and labels rendered from the compiled city are **Produced Works** under the ODbL. They may be licensed as
the producer chooses, provided they carry "© OpenStreetMap contributors". Where vehicles or pedestrians appear they must
also carry "CARLA Simulator (carla.org), CC BY 4.0". The MetaHuman notice still applies to the photoreal pedestrians.

## MetaHuman notice

The photoreal pedestrians are converted from the CARLA 0.10.0 walkers, distributed by CARLA under CC BY 4.0. Their asset
names indicate components created with Epic Games' MetaHuman: all 25 bodies have material instances with an `_MH`
suffix (128 of 249 material slots) and use MetaHuman-style eye materials (`MI_EyeRefractive`, `MI_EyeOcclusion`). Which
meshes and textures derive from MetaHuman cannot be established from the assets, so the whole pedestrian bank is
flagged:

- `data/models/peds24/manifest.json` carries `"metahuman": true` in its `license` block;
- `data/models/peds24/NOTICE.md` repeats the notice next to the assets.

MetaHuman-derived components are subject to Epic's MetaHuman licence (<https://www.metahuman.com/license>), which
operates through the Unreal Engine EULA, in addition to CC BY 4.0. The licence permits MetaHuman characters and
animation in workflows that incorporate artificial intelligence, but forbids using them to build or enhance a database
or to train or test artificial intelligence, machine learning, deep learning, neural networks or similar technologies,
including rendered output created to replicate MetaHuman functionality.

In practice:

| Use | The photoreal bank |
|---|---|
| exploring, rendering, publishing images or video, workflows that incorporate AI | permitted with the attributions above |
| building or enhancing a dataset, training or testing a model | not permitted unless Epic's terms permit the use; use the procedural pedestrians instead |

Dataset work must not use the MetaHuman-derived bank unless Epic's terms permit the use; the recorded datasets use Rocketbox or procedural walkers. The server flag `--pedestrians procedural` replaces the bank
with built-in procedural pedestrians (no third-party assets, MIT like the rest of the code) and exposes one walker
blueprint, `walker.pedestrian.procedural`; the browser client's `?crowd=0` does the same. See
[How to record a dataset](/how-to/record-a-dataset) and [Control walkers](/how-to/control-walkers).

## Omniverse walker export

`out/usd/walkers/` is a derived work with its own notice (`out/usd/walkers/NOTICE.md`):

| Part | Files | Licence |
|---|---|---|
| Rocketbox bodies, materials, textures | 49 `<body>.usda` layers and `textures/` | MIT, Microsoft Rocketbox Avatar Library |
| motion clips, retargeted and resampled | `clips.npz` | CC BY 4.0, 100STYLE |
| CARLA peds24 bodies and their `AS_*` clips | **not included** | CC BY 4.0, CARLA Simulator, and Epic Games' MetaHuman terms |
| manifest, README, notice | `manifest.json`, `README.md`, `NOTICE.md` | MIT (repository code and media terms) |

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
| compiled city, derived databases, produced images of the city | "© OpenStreetMap contributors", ODbL 1.0 |
| CARLA-derived vehicles or pedestrians | "CARLA Simulator (carla.org), CC BY 4.0" |
| Rocketbox walkers | MIT, Microsoft Rocketbox Avatar Library |
| 100STYLE clips | "100STYLE dataset, Mason, Starke and Komura (2022), CC BY 4.0" |
| MetaHuman-derived pedestrians | the attributions above plus Epic's MetaHuman terms |

## Related

- [Explanation: ground truth](/explanation/ground-truth) — why labels and assets are separated.
- [Explanation: Omniverse status and risks](/explanation/omniverse-status-and-risks) — the walker-export constraint.
- [Control walkers](/how-to/control-walkers) and [Record a dataset](/how-to/record-a-dataset).
