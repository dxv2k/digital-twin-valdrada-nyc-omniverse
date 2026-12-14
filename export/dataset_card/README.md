---
license: other
license_name: mixed-odbl-1.0-cc-by-4.0-mit-cc0
license_link: https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc/blob/main/LICENSES/licensing.md
pretty_name: Valdrada NYC
tags:
- digital-twin
- new-york-city
- openusd
- omniverse
- isaac-sim
- urban
- simulation
- synthetic-data
- building-footprints
- 3d
size_categories:
- 10K<n<100K
---
# Valdrada NYC: a digital twin of New York City as OpenUSD scenes, building records and simulator data

The data of the Valdrada NYC digital twin in one dataset: the five boroughs compiled from public municipal records
(1,085,937 buildings, streets, trees, street furniture), as OpenUSD scenes for NVIDIA Omniverse / Isaac Sim, as one record
per building, and as the binary tiles, models and textures that the simulation core streams. **This dataset is derived from
[Valdrada](https://github.com/mkturkcan/valdrada) by Mehmet Kerem Turkcan (MIT): if you use it, cite Valdrada
([below](#sources-licences-and-citation)).** The code that fetches, verifies and uses it is
<https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse>.

```text
visionq-anon-2026/valdrada-nyc
 |
 |-- usd-block/       OpenUSD scene, the 24-tile Harlem block       --> out/usd/       ./fetch scene
 |-- usd-city/        OpenUSD scene, the whole city (149 districts) --> out/usd_full/  ./fetch city [--district NAME]
 |-- building-meta/   one record per building, packed per cell      --> data/data/buildings_meta/   ./fetch buildings
 |-- core-data/       tiles, models, textures for the core          --> data/tiles, data/models, data/textures   ./fetch core
 |
 |-- README.md  CITATION.cff  LICENSES/     this card, how to cite Valdrada, the licence texts
```

Every folder has its own `MANIFEST.json` (path, size and sha256 of every file, the commit of the code repository that
produced it, the date), so one folder, or one district of the city, can be downloaded and verified on its own.

| Folder | What | Files | Size | Read by | Fetch it (from a checkout of the code repository) |
|---|---|---:|---:|---|---|
| `usd-block/` | OpenUSD scene of 24 tiles of 512 m around W 120th St and Amsterdam Ave (Morningside Heights, Harlem; 5,845 buildings), the far skyline ring, vehicles, pedestrians with clips, street furniture, trees, sky domes, the night layer. Entry stage `scene.usda`. | @@usd-block.files@@ | @@usd-block.size@@ | the Omniverse renderer (`./start`, `docker compose up`), Isaac Sim, any OpenUSD viewer | `./fetch scene` |
| `usd-city/` | OpenUSD export of the whole city: 3,532 near tiles, 261 far tiles, 149 district stages, the master stages `scene_full.usda` and `scene_full_night.usda`. One district is 0.2 to 0.6 GB. | @@usd-city.files@@ | @@usd-city.size@@ | the streaming renderer (`./start --stream`), Isaac Sim | `./fetch city` or `./fetch city --district manhattan_010` (list: `./fetch city --list-districts`) |
| `building-meta/` | name, BIN, BBL, address, NYC building class and land use, construction year, floors, height, footprint of all 1,085,937 buildings, as `cells/<cx>_<cz>.tar.gz` plus `index.json`. | @@building-meta.files@@ | @@building-meta.size@@ | the core (`World.get_buildings`, `get_building`, `get_building_at`), the USD exporter | `./fetch buildings` (or `./fetch buildings --tiles block`) |
| `core-data/` | the simulation core's compiled tiles, models and textures: a byte-for-byte mirror of `Content/tiles`, `Content/models`, `Content/textures` of the upstream dataset [`mehmetkeremturkcan/valdrada`](https://huggingface.co/datasets/mehmetkeremturkcan/valdrada) at revision v0.7.1. | @@core-data.files@@ | @@core-data.size@@ | the core (`core/serve.mjs`, `docker compose up -d core`) | `./fetch core` |

`./fetch all` fetches the four folders (about 17 GB). No account and no token is needed: the dataset is public.

## Get it and verify it

```bash
git clone https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse.git valdrada && cd valdrada
./fetch core            # 1. what the core reads: data/tiles, data/models, data/textures
./fetch scene           # 2. what the renderer opens: out/usd/scene.usda
docker compose up -d    # 3. both programs
```

Each `./fetch` command downloads (resumable: run it again after an interruption), then checks every file against the
folder's `MANIFEST.json` and prints `N/N files, ... bytes: OK`. To repeat the check later without a network:

```bash
./fetch scene --check            # sizes and counts; add --deep for the sha256 of every file
./fetch city --check --district manhattan_010
./fetch buildings --check
./fetch core --check
```

Without the code repository, `huggingface_hub` works too (the folder's files keep their paths under the folder name):

```bash
hf download visionq-anon-2026/valdrada-nyc --repo-type dataset --include "usd-block/*" --local-dir valdrada-nyc
```

## Sources, licences and citation

This dataset contains data and models from many sources. Each keeps its licence, and the attributions below travel with
the files (`LICENSES/` is at the root of the dataset and inside `usd-block/` and `usd-city/`; the notices of the models are
beside them in `core-data/models/`). The full per-part table is `LICENSES/licensing.md`, the full attribution list
`LICENSES/acknowledgements.md`.

| Part | Where in this dataset | Licence |
|---|---|---|
| Compiled city: tiles, derived data, geometry in the USD scenes, building records for gap-filled buildings | `core-data/tiles`, `usd-block/`, `usd-city/`, `building-meta/` | ODbL 1.0 (contains OpenStreetMap data), plus the terms of NYC Open Data |
| Vehicle and prop models, pedestrian bodies (CARLA) | `core-data/models/carla`, `fleet24`, `peds24`; `usd-*/models` | CC BY 4.0, CARLA Simulator; the pedestrian bodies also fall under Epic Games' MetaHuman terms (below) |
| Rocketbox pedestrians | `core-data/models/peds24/rb27`; `usd-*/walkers`, `usd-*/models/peds/RB_*` | MIT, Microsoft Rocketbox Avatar Library |
| Pedestrian motion clips | `core-data/models/peds24/clips_*.bin`; `usd-*/walkers/clips.npz` | CC BY 4.0, 100STYLE |
| Landmarks, vehicle bodies, bags, original models | `core-data/models/landmarks`, `fleet24`, `trees36`, `bxtrees`, `cp33`, `peds24` | CC BY 4.0 (authors below), CC0 where stated |
| Textures and sky HDRIs | `core-data/textures`, `usd-*/textures`, `usd-*/sky` | CC0 1.0, Poly Haven and ambientCG |
| Code and documentation around the data | the code repository | MIT; documentation CC BY 4.0 |

### Valdrada: the project this dataset is derived from (please cite it)

Valdrada is developed and maintained by Mehmet Kerem Turkcan (Columbia University). The compiled city, the models, the
USD exporters and the building-records pipeline come from it: `core-data/` is its published data at version 0.7.1, and
the other three folders are produced from that compiled city by the code repository above, which is derived from
Valdrada. If you use this dataset, the compiled city or imagery rendered with it, cite Valdrada itself (the
[`CITATION.cff`](CITATION.cff) at the root of this dataset is Valdrada's, unchanged):

```bibtex
@software{turkcan2026valdrada,
  author  = {Turkcan, Mehmet Kerem},
  title   = {{Valdrada}: a real-data, real-time digital twin of New York City},
  year    = {2026},
  version = {0.7.1},
  url     = {https://github.com/mkturkcan/valdrada}
}
```

Releases up to 0.3.0 were published as BoundlessNYC; the earlier, separate work it acknowledges is M. K. Turkcan, Y. Li,
C. Zang, J. Ghaderi, G. Zussman and Z. Kostic, *Boundless: Generating photorealistic synthetic data for object detection in
urban streetscapes*, arXiv:2409.03022, 2024. Valdrada's code is MIT-licensed; the upstream dataset is
<https://huggingface.co/datasets/mehmetkeremturkcan/valdrada>. To cite this dataset as the distribution you used, add:

```bibtex
@misc{valdradanyc2026dataset,
  title        = {Valdrada NYC: OpenUSD scenes, building records and core data (dataset derived from Valdrada)},
  year         = {2026},
  howpublished = {Hugging Face dataset, visionq-anon-2026/valdrada-nyc},
  url          = {https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc},
  note         = {Derived from Turkcan, M. K., Valdrada, https://github.com/mkturkcan/valdrada}
}
```

### City data (NYC Open Data and others)

The city is compiled from public records. Each dataset is listed with its NYC Open Data / data.ny.gov id.

- **City of New York, NYC Open Data** (NYC Open Data terms of use: no use restrictions; attribution to the City of New York):
  Building Footprints (`5zhs-2jue`, published by the NYC Office of Technology and Innovation, OTI; footprint, name, BIN, BBL,
  construction year), PLUTO (`64uk-42ks`; the building records use MapPLUTO release 26v3 of the NYC Department of City
  Planning: building class, land use, address, year built, floors), DOB NOW: Safety, Facades Compliance Filings (`xubg-57si`),
  Street Centerline, CSCL (`inkn-q76z`), 2015 Street Tree Census (`uvpi-gqnh`), NYCDEP Citywide Hydrants (`5bgh-vtsn`),
  Parks Properties (`enfh-gkve`), Borough Boundaries (`gthc-hcne`), Bus Stop Shelters (`t4f2-8md7`), LinkNYC Kiosks
  (`s4kf-3yrf`), DOT Bicycle Parking (`592z-n7dk`), Bus Lanes, Local Streets (`ycrg-ses3`), Planimetric Database: Sidewalk
  (`52n9-sdep`), Roadbed (`i36f-5ih7`), Median (`ees7-4ufv`), Parking Lot (`7cgt-uhhz`), Public Plazas (`ue2e-9jm2`), Open
  Space, Parks (`y6ja-fw4f`) and Other (`b7j8-z8a7`), the drinking-water tank inspection records (building identification
  numbers only) and the DoITT NYC 3D Building Model (CityGML LOD2, 2014).
- **MapPLUTO disclaimer** (NYC Department of City Planning): MapPLUTO is provided for informational purposes only; DCP does
  not warrant its completeness, accuracy, content or fitness for any purpose.
- **New York State, data.ny.gov:** MTA Subway Entrances and Exits, 2024 (`i9wp-a4ja`); NYSERDA Statewide Distributed Solar
  Projects (locations, module counts).
- **U.S. Geological Survey:** 3DEP elevation (via AWS Terrain Tiles) for park relief. Public domain.
- **Federal Highway Administration:** pavement-arrow outlines (MUTCD 2009, Figure 3B-24) and the Standard Alphabets for
  Traffic Control Devices (Series C) glyph outlines. Public domain.
- **Rooftop inventories** (they decide which roofs are drawn green or with solar panels):
  - M. L. Treglia et al., green-roof footprints for New York City, The Nature Conservancy (2016), Zenodo record 1469674.
    The record has its own terms of use, not an open licence: the authors are acknowledged as data contributors, and sale,
    distribution or loan of the data itself needs the Conservancy's approval. This dataset carries a derived one-bit flag per
    roof (sedum green roof), not the footprints. Credit Treglia et al. and The Nature Conservancy.
  - A. Wu and F. Biljecki, *Roofpedia: automatic mapping of green and solar roofs for an open roofscape registry and
    evaluation of urban sustainability*, Landscape and Urban Planning 214 (2021), <https://github.com/ualsg/Roofpedia> (code
    MIT; the data's licence is on its figshare record, doi:10.6084/m9.figshare.19314422, and is not recorded here). Their
    detected green and solar roofs extend the two inventories above as roof bits. Cite the paper.
- **Backdrop outside the city.** Sources the upstream project lists for the area around the five boroughs; they apply to any
  far-field content derived from them: NOAA Electronic Navigational Charts, USGS NAIP orthoimagery (public domain);
  OSM land polygons (osmdata.openstreetmap.de) and Geofabrik extracts, and Microsoft Global ML Building Footprints for
  footprints no OSM building covers: ODbL 1.0, "Microsoft Global ML Building Footprints (ODbL)".
- Reference imagery: Street View panoramas and web photographs were viewed during development only; no such image is in this
  dataset, and none was used as a texture, a source of geometry or training data.

### OpenStreetMap (ODbL 1.0) and what it means for the compiled city

**© OpenStreetMap contributors**, available under the Open Database License (ODbL 1.0), <https://www.openstreetmap.org/copyright>,
<https://opendatacommons.org/licenses/odbl/1-0/>. The compiled city uses OpenStreetMap `building:colour` tags, building
footprints the city file lacks (they are gap-filled in `building-meta/` as geometry-only records), the Columbia University
campus micro-map, elevated-rail alignments and the park, street and shore extracts baked into the tiles. A database derived
from OpenStreetMap must be shared under the ODbL, so the compiled city (`core-data/tiles`, the geometry in `usd-block/` and
`usd-city/`, and the gap-filled records of `building-meta/`) is released under **ODbL 1.0**: redistributions and derived databases must
carry the notice "© OpenStreetMap contributors" and stay under the ODbL (share-alike). Images, videos and labels rendered
from it are Produced Works: you may license them as you choose, provided they carry the attribution "© OpenStreetMap
contributors", and, where vehicles or pedestrians appear, "CARLA Simulator (carla.org), CC BY 4.0". Labels that carry
per-object world `location`, `extent` or footprint geometry can let the OpenStreetMap-derived geometry be rebuilt, which
makes such a label set a possible Derived Database: share it under the ODbL with the same attribution unless you have
checked that it contains no OpenStreetMap-derived geometry.

### CARLA Simulator assets (CC BY 4.0)

Vehicle models and about 180 street, construction and trash props (`core-data/models/carla`, converted from CARLA 0.9.15),
16 vehicle models (`core-data/models/fleet24`, from CARLA 0.10.0) and 25 pedestrian bodies in 37 outfit variants
(`core-data/models/peds24`, from CARLA 0.10.0), and their USD conversions in `usd-block/` and `usd-city/`, are from the
CARLA Simulator (<https://carla.org>), **CC BY 4.0**. Attribution: *Vehicle and pedestrian models: CARLA Simulator
(carla.org), CC BY 4.0.* **Changes:** converted to glTF and then to OpenUSD; NYC-specific edits: taxi and police liveries,
New York licence plates, a plain white box-truck body, removed CARLA lettering and recalibrated skin tones.

### Epic Games MetaHuman notice: `core-data/models/peds24`

The text below is `core-data/models/peds24/NOTICE.md`, verbatim.

> # Notice: pedestrian models (peds24)
>
> These pedestrian bodies, outfits and textures are converted from the CARLA 0.10.0 walkers. CARLA distributes them
> under CC BY 4.0. Attribution: "CARLA Simulator (carla.org), CC BY 4.0". The walk, run and idle clips are retargeted
> from the 100STYLE dataset (Mason, Starke and Komura, 2022; CC BY 4.0). The bags are CC BY 4.0 Sketchfab models; their
> authors are listed in ACKNOWLEDGEMENTS.md.
>
> **MetaHuman.** All 25 bodies carry material instances with an `_MH` suffix and MetaHuman-style eye materials, which
> indicate components created with Epic Games' MetaHuman. MetaHuman-derived components are subject to Epic's
> MetaHuman licence (https://www.metahuman.com/license), which operates through the Unreal Engine EULA, in addition to
> CC BY 4.0. On artificial intelligence the licence states:
>
> > You can use MetaHuman characters and animation in workflows that incorporate artificial intelligence technology.
> > However, you may not use MetaHuman characters or animation curves to build or enhance any database or train or test
> > artificial intelligence, machine learning, deep learning, neural networks, or similar technologies (as further
> > detailed in the Unreal Engine EULA). This includes the use of rendered output from MetaHuman digital characters and
> > animation curves, if created to replicate the functionality of MetaHuman.
>
> Do not use these assets to build or enhance a dataset, or to train or test a model, unless Epic's terms permit your
> use. That includes recording labelled frames and evaluating a model in the simulator. For such work, render with the
> built-in procedural pedestrians instead: `--pedestrians procedural` on the simulation server, or `?crowd=0` in the
> browser client.
>
> `manifest.json` in this folder carries the same flag in its `license` block (`"metahuman": true`).

**What this restricts.** The CARLA pedestrian bank in `core-data/models/peds24/` (and the rowboat passengers baked from it
in `core-data/models/cp33/lakeside/people/`) may be explored, rendered and published as images or video, and used in
workflows that incorporate AI. It may **not** be used to build or enhance a dataset (recording labelled frames, for
example) or to train or test AI, machine-learning or similar models, unless Epic's terms permit your use; read Epic's current
terms before relying on this notice. The USD scenes in `usd-block/` and `usd-city/` do not contain the CARLA pedestrians
(`models/peds/BP_*`, their clips and textures are left out of the published files): their pedestrians are the Microsoft
Rocketbox bodies, and the Omniverse renderer draws Rocketbox bodies only. `sim/sim.usda` in those scenes still names some
CARLA walkers; those prims load empty. The core's `--pedestrians procedural` option replaces the CARLA bank with built-in
pedestrians that use no third-party assets.

### Microsoft Rocketbox Avatar Library (MIT)

Pedestrian bodies in `core-data/models/peds24/rb27/` (49: 45 adults, 4 children) and the USD pedestrians in
`usd-block/walkers/` and `usd-city/walkers/` are converted from the Microsoft Rocketbox Avatar Library
(<https://github.com/microsoft/Microsoft-Rocketbox>), **MIT licence, Copyright (c) 2020 Microsoft**; M. Gonzalez-Franco et
al., *The Rocketbox Library and the Utility of Freely Available Rigged Avatars*, Frontiers in Virtual Reality 1, 2020,
doi:10.3389/frvir.2020.561558. **Changes:** FBX to glTF (FBX2glTF), the Biped skeleton re-bound to the CARLA GEN2 walker
skeleton so the clips drive it, level-of-detail meshes, textures resized and packed into KTX2 texture arrays, bags and phones
fitted to each body; in the USD scenes re-exported as UsdSkel prototypes with PNG atlas slices and a flat 30 fps clip bank.
The licence text travels with the files: `core-data/models/peds24/rb27/NOTICE.md`, `LICENSES/ROCKETBOX_NOTICE.md`,
`usd-block/walkers/NOTICE.md`.

### 100STYLE motion clips (CC BY 4.0)

Walk, idle and run clips are from the **100STYLE** locomotion dataset: I. Mason, S. Starke and T. Komura, *Real-Time Style
Modelling of Human Locomotion via Feature-Wise Transformations and Local Motion Phases*, 2022 (Proceedings of the ACM on
Computer Graphics and Interactive Techniques), Zenodo record 8127870, **CC BY 4.0**
(<https://creativecommons.org/licenses/by/4.0/>). Attribution: "100STYLE dataset, Mason, Starke and Komura (2022), CC BY
4.0". **Changes:** sixteen styles (walk and idle) and four further walks retargeted onto the pedestrian skeleton
(`core-data/models/peds24/clips_gen2.bin`); in the USD scenes retargeted to the Rocketbox gen2 skeleton, resampled to a
uniform 30 fps, with loop centring of the hips path, per-body hips scaling and a per-body per-frame ground offset
(`walkers/clips.npz`).

### Models by CC BY 4.0 authors

- **"Statue Of Liberty Bronze Model"** by jerryfisher (Sketchfab, obtained via Objaverse 1.0),
  <https://sketchfab.com/3d-models/statue-of-liberty-bronze-model-5b9aa58d51624f01b9009b52379bf18a>, **CC BY 4.0**
  (<http://creativecommons.org/licenses/by/4.0/>): `core-data/models/landmarks/liberty_statue_l0.glb` to `_l3.glb`.
  Changes: scaled to the Historic American Engineering Record's measurements (HAER NY-138; 44.93 m from the base to the
  flame), the scan's base removed, retextured and decimated; the notice is `NOTICE_liberty.md` beside the models.
- **Alma Mater** photogrammetry scan by M. K. Turkcan, <https://doi.org/10.5281/zenodo.10312053>, **CC BY 4.0**:
  `core-data/models/landmarks/alma_mater.glb`, cut to the bronze, its throne and the stone die and simplified.
- **Vehicle bodies from Sketchfab (via Objaverse 1.0), CC BY 4.0, both modified:** **"Dhl delivery van"** (Nissan NV200) by
  memoov, <https://sketchfab.com/3d-models/6f952a34d1f44905af42c803cba2805f> (`core-data/models/fleet24/taxinv200.glb`), and
  **"Isuzu FFR"** by mekanismo, <https://sketchfab.com/3d-models/29931659dfe84909a226a625cf5a8f75>
  (`core-data/models/fleet24/boxtruck26_vh36.glb`), and their USD conversions.
- **Bag and backpack models** (Sketchfab, via Objaverse 1.0), each CC BY 4.0, baked into `peds24`: "Retreat Herschel bag" by
  alban; "Kanken backpack" by Modelified (recoloured); "Sling Bag" by Hydro3D Solution; "Feuerwear Shoulder Bag Walter UK" by
  Feuerwear; "Worn leather handbag" by Lassi Kaukonen.
- **Bethesda Fountain figures** by noe-3d.at (Sketchfab, via Objaverse 1.0), cut and simplified: `angel.glb` ("Engel"), CC BY
  4.0, <https://sketchfab.com/3d-models/15edd1e0e422482586dd4dd4aebe8d55>; `cherub.glb` ("Putto auf Fisch"), CC0 1.0,
  <https://sketchfab.com/3d-models/8ba656b736a54a24904d163c7097c3c9>; both in `core-data/models/cp33/bethesda/`.
- **Original models** (the NYC buses, service and delivery vehicles, the street trees, the Blender tree sets): CC BY 4.0,
  M. K. Turkcan; their leaf and bark textures are CC0 1.0 (`core-data/models/fleet24`, `trees36`, `bxtrees`). The trees take
  parts of the ez-tree package (MIT, Copyright (c) Daniel Greenheck) as stated in `core-data/models/trees25/NOTICE.md`.

### Textures, HDRIs, fonts, Basis Universal

- **Poly Haven** (<https://polyhaven.com>) and **ambientCG** (<https://ambientcg.com>), **CC0 1.0**: the PBR texture sets
  (`core-data/textures`, `usd-*/textures`), the Central Park boulder scans (`core-data/models/cp33/rocks`), leaf and bark maps
  of the trees, and eight 4K sky HDRIs (`core-data/textures/hdri`; the four clamped sky EXRs of `usd-block/sky`, `usd-city/sky`
  are derived from them). CC0 needs no attribution; the sources are named in `LICENSES/acknowledgements.md`.
- **Typefaces:** Inter by Rasmus Andersson and the Google Fonts display families used for signs and boards are SIL Open Font
  License 1.1 (Roboto Slab and Yellowtail: Apache 2.0). The font files are in the code repository (`data/fonts/`, each licence
  beside its files) and are not part of this dataset.
- **Basis Universal** (Binomial LLC), Apache-2.0: the KTX2 textures in `core-data/` are transcoded with its transcoder, which the
  code repository bundles in `data/basis/` (Apache-2.0).
- The colour-grade LUTs and the storefront signage are generated in the code repository.
