# Indoor hospital content and the outdoor ↔ indoor connection

Research note, 2026-12-08. No repository code was changed; no Kit or Docker run. The Isaac Sim 4.5 hospital
asset was inspected with usd-core 26.11 on the host, and the tile records were read with the parser in
`tools/usd/tile_to_usd.py`. Web sources were read on 2026-12-08; licences are stated as the source states them,
with the caveat that the owner's counsel is the authority.

Evidence tags: **[R]** read in this repository, **[M]** measured here (tile bytes, USD bytes, HEAD requests),
**[N]** NVIDIA documentation or release material, **[W]** other web source, **[I]** inference.

---

## 0. Short answer

1. **The only hospital campus inside the 24-tile export is Mount Sinai Morningside (St. Luke's/Roosevelt); its
   largest resolved footprint is tile `1_-5`, building `B0039`.** It is 4,558 m², 58.07 m tall, 13 floors, floor height 4.5 m, base 3.52 m, footprint OBB
   98.94 × 61.52 m at −151.16°, centroid (815.9, −2418.6) m. OSM tags the matching footprint
   `nycdoitt:bin=1084028`, `building=hospital`, `height=58.1`; PLUTO class `I1` (hospital) is the upstream campus record,
   but the compiled tile does not carry name or use. **[R][M]**
2. **The best-looking ready-made interior is NVIDIA's Isaac Sim 4.5 Hospital environment**
   (`/Isaac/Environments/Hospital/hospital.usd`): one hospital floor, 76.65 × 41.83 m, 1,801 prims, 294 prop USD
   files, ~11.0 MB of USD, hospital beds and bedside tables, reception desks, doors, a NavMeshVolume, no semantic labels. It is
   licensed under the **NVIDIA Isaac Sim Additional Software and Materials License** (v. 2025-06-09), which permits
   use with Isaac Sim and sale of rendered outputs but **prohibits modification/derivative works and
   redistribution of the USD**. It is therefore a Kit-only demo asset, not a shippable asset for three.js, UE5 or a
   3D dataset. **[N][M]**
3. **The best shippable real hospital shell is the West Riverside Hospital IFC** (OpenIFC Model Repository,
   **CC BY 3.0**, 80.9 MB architectural IFC4, 8 levels, 15,316 products, no `IfcSpace`). A smaller, easier
   clinic is the buildingSMART **Medical-Dental Clinic** (CC BY 4.0, 13.0 MB, two storeys, real departments).
   Both convert through the Omniverse CAD Converter, which lists IFC (verify IFC4 support in the installed build). **[W][N]**
4. **Matterport3D, HM3D and ScanNet are explicitly non-commercial; Gibson is a custom research agreement.** All four
   are useful for a look, not for a product or a sellable dataset without written permission. **[W]**
5. **Recommended first demo:** place the Isaac hospital floor at `B0039`, cut a 4 m door in the ground-floor
   facade on edge 35 (OSM entrance at (801.16, −2466.29)), add a 6 m glazed lobby, load the interior only within
   ~120 m, and walk/capture a 60 s route from the W 114th sidewalk through the lobby to a corridor and ward.
   Class-merge the interior to stay inside the 65,533-uid cap. This is a Kit-only demo, ~65–95 agent-hours
   (9–13 engineer-days) including review. For a shippable path, use West Riverside IFC instead, at roughly twice
   the cleanup effort. **[I]**

---

## 1. What the repository already says and does about interiors

### 1.1 The fake-interior shader is real, but only in the web client

`docs/interior-mapping.md` specifies a parallax-corrected cubemap room behind each window: one quad per window,
zero extra geometry, a tangent-space ray-box test and a cubemap lookup, with per-window hash rotation/tint and a
cubemap captured from the box centre. The integration plan is to inject it into the glass material with
`onBeforeCompile` and mix interior/reflection/fresnel. **[R]**

That technique is implemented in the three.js client, not merely planned: `client/src/world/materials.js:2022`
onwards contains the "interior-mapped window (ray-marched virtual room)" branch, with room spans of 2–3 window
bays, occupancy/lit-window fractions, warm/cool room light and TV flicker. It is a **visual fake behind glass**:
there is no floor, no door, no walkable volume, and the room is not a hospital room. **[R]**

The USD export explicitly gives it up: `tools/usd/tile_to_usd.py:65` says "windows are baked (normal-mapped
reveal, no parallax interior, no lit-window emission)". So the Omniverse path today has neither the shader fake
nor real interiors. **[R]**

### 1.2 Typology is facade-and-massing knowledge, not floor plans

`docs/typology/*` gives lot widths, floor-to-floor stacks, window modules, storefront subdivisions, lobby heights
and facade materials for ten New York types (brownstone, tenement, loft, pre-war apartment, NYCHA tower, glass
condo, mixed-use strip, vinyl rowhouse, corners, rooftops). It gives floor heights and ground-floor lobby ranges
(e.g. pre-war lobby 3.66–4.57 m, ground-floor retail 4.11–4.57 m), which is exactly what an interior placement
needs, but it contains no room plans, corridors, doors or hospital layouts. **[R]**

### 1.3 The world model: the compiler does not know doors or interiors

`docs-vitepress/explanation/world-model.md:151-152` states the split plainly: the compiler knows footprint, base
height, roof height, floor count, style, palette, roof kind and window width; it does **not** know the final
facade geometry, the punched walls, sills, cornices, storefront glazing, **doors** or parapets. The three.js client
generates those, and the cell bake captures them for other renderers. The USD export likewise generates walls
from a facade atlas; there is no door geometry. **[R]**

The 24-tile Omniverse block is the 5 × 5 radius-2 ring around (1024.1, −2939.6) m, less `0_-8`, so 24 tiles
(`out/usd/city/city.usda`). It is a static export, not a streamed cell set. **[R]**

### 1.4 Omniverse / USD: no interiors, and the uid budget is the constraint

`docs/specs/omniverse-ue5-parity.md:148` marks row 58 "Interiors" **UNKNOWN** and says neither the UE plugin nor the
USD export shows interior geometry; they cannot be relied on for indoor cameras. Section 5 of the same file says
the same. **[R]**

The semantic table has 37 classes, 0–36 (`client/src/perception/segRender.js:56-94`,
`tools/usd/omniverse/semantic_classes.json`), and none describes an interior surface, a door, a bed or medical
equipment. The only shell class is `building`; `street_furniture` and `building_appurtenance` are outdoor props.
**[R]**

The Omniverse proposal already treats a tile as a payload and loads/unloads it with `Usd.Stage.LoadAndUnload`
(`docs/specs/omniverse-renderer-proposal.md:248-300`); an interior should follow the same payload pattern, not a second
scene-opening mechanism. The semantic uid cap is `0xfffd = 65,533`; the exported 24-tile stage needs 137,774 uids as exported, and the live
host's roof release brings it to 47,368 (45,845 with the ground release). Headroom is therefore about 18,000 uids,
not 65,000. The census recommends Strategy 1 route 1: **merge static scenery by class per tile**, one carrier per
class, which takes the stage to 457 uids and makes labels class-only. A per-prim labelled hospital interior of
1,801 prims would fit once but would not scale. **[R]** (`tools/usd/omniverse/uid_census.md:17-58`)

### 1.5 Simulation and API: walkers are outdoor-only

The core's walkable surface kinds are `sidewalk`, `path`, `brick`, `plaza`, `gravel` and `grass`
(`core/world/simTile.mjs:227`); walkers are generated on sidewalk offsets of the road graph
(`client/src/sim/peds.js`). There is no indoor walk graph, no door portal, no floor polygon and no elevator/stair
model. `Map.get_waypoint`, `get_spawn_points`, `get_junctions` and `get_surface` all answer from the outdoor lane and
surface graph (`PythonAPI/spatialtwin/world.py:165-190`). There is no landmark API that could "enter" a building.
**[R]**

### 1.6 UE5 parity

The Unreal lane already uses **one level instance per 128 m cell** at the root translation
(`docs/specs/cell-package.md:202`), and the load set is the union of packages loaded before frame 0. An interior in
UE5 would naturally be a separate level instance/sublevel at the building transform, loaded by distance or a door
trigger. That is a renderer-level mechanism; for parity the interior must be a load-set entry shared by both
renderers, not a Kit-only trick. **[R]**

---

## 2. Which hospital is in the block

### 2.1 Method

The project frame is metres from 40.7831 N, 73.9712 W, x east, z south:

```
x = (lon - (-73.9712)) * (111320 * cos(40.7831°))   // ~84,317 m/deg
z = -(lat - 40.7831) * 111132                        // m/deg
tile = floor(x / 512) + "_" + floor(z / 512)
```

The tile bins are `client/public/tiles/t_<tx>_<tz>.bin`, with a `CTL1` header and typed sections; building records
are 44 bytes (`start, len, landmarkId, baseY, height, floors, style, r, g, b, roofKind, flags, lit, floorH, winW,
storeH, blind, area, colorVar, frontIdx`) and `bldgXZ` holds footprint rings in tile-local metres. Point-in-polygon
against the rings finds the record containing a lat/lon. This is the same record the USD exporter reads. **[R][M]**

### 2.2 Mount Sinai Morningside (St. Luke's/Roosevelt) — tile `1_-5`, building `B0039`

The campus is at 1111 Amsterdam Avenue, 40.8056, −73.9617 (Wikipedia coordinate); the main record is at
40.80486, −73.96152, between W 113th and W 114th. **[W][M]**

| fact | value | source |
|---|---:|---|
| tile | `1_-5` (inside the 24-tile block) | tile floor |
| USD prim | `/World/Tiles/T1_n5/Buildings/B0039` | `out/usd/city/1_-5.usda:1713-1729` |
| footprint area | **4,558 m²** | tile record |
| height | **58.07 m** (190.5 ft) | tile record; OSM way says 58.1 m |
| floors / floor height | **13 / 4.5 m** | tile record |
| base elevation | **3.52 m** | tile record |
| style | **8 = CIVIC_STONE** | tile record |
| footprint bbox | x 757.4–859.5, z −2472.9..−2388.7 | tile record |
| OBB | **98.94 × 61.52 m**, yaw **−151.16°** | min-area rectangle of the ring |
| OBB centre | **(812.14, −2425.29) m** | min-area rectangle |
| OSM match | the way centred (816,−2421) tags `building=hospital`, `nycdoitt:bin=1084028`, `height=58.1` | OSM map query, 2026-12-08 |
| PLUTO use | `I1 Hospital, sanitarium, mental institution`, owner `ST LUKE'S/ROOSEVELT HOSPITAL` | `out/spikes/building_metadata/REPORT.md:151` (sample row is BIN 1084033 at 1091 Amsterdam, 13 floors, 119 ft) |
| OSM entrances on the facade | `yes` at (801,−2466), 0.8 m from edge 35; (778,−2410), 0.8 m from edge 23; (830,−2392), 0.8 m from edge 8 | OSM map query |

The PLUTO row above is a sample from the same campus, not necessarily the same BIN as the OSM 1084028 record; the OSM
way's centroid is the geometric match to B0039. The footprint is complex (51 ring vertices), not a clean rectangle;
the OBB fill ratio is 4,558 / 6,087 = 0.75, so there are notches/courtyards. The OBB is the right placement frame for a rectangular interior, but the interior
must be clipped or hidden at the notches. **[M]**

The block has **7 PLUTO `I1` hospital footprints and 11 `I5` clinic footprints** in total
(`out/spikes/building_metadata/REPORT.md:180`). `B0039` is the largest hospital-tagged footprint we resolved; the
adjacent `B0082` (1,631 m², 41.58 m, 11 floors) and `B0086` (1,867 m², 41.58 m, 14 floors) sit at the same base
elevation near the campus but are not individually use-verified. Use `B0039` for the demo; do not claim it is the
whole campus. **[R][M]**

Caveat: the compiled record has no name/use. The metadata spike recovers use only by joining upstream PLUTO; the
tile itself cannot tell a hospital from an apartment. OSM also has noise: "Mannie L. Wilson Towers" (tile `2_-6`)
is tagged `building=hospital` but is a residential tower, so OSM `building=hospital` alone is not authoritative.
**[R][W]**

### 2.3 The nearest hospital outside the block: Harlem Hospital Center

Harlem Hospital's main compiled record is `B0032` in tile **`5_-7`**: 6,024 m², **70.97 m**, **20 floors**, floor
height 3.6 m, style 8, bbox x 2589.7–2713.3, z −3497.8..−3394.8, centre (2661, −3446). The block's east edge is
x = 2560, so the main building starts **29.7 m outside** the block and its centre is 101 m east. It is not in
`out/usd` (tiles x 0..4 only). **[M]**

Other candidates are much farther and outside the block:

| hospital | approximate world position | tile | distance from block |
|---|---:|---|---|
| Columbia University Irving Medical Center / NYP, 622 W 168th | ~ (2487, −6474) | `4_-13` | ~2.4 km north of the block edge |
| NYC Health + Hospitals/Metropolitan, 1901 1st Ave | ~ (2327, −155) | `4_-1` | ~2.9 km south |
| Mount Sinai West, 1000 10th Ave | ~ (−1610, 1493) | `-4_2` | ~5.4 km southwest |
| NYP Allen, 5141 Broadway | ~ (4933, −9958) | `9_-20` | ~5.9 km north |

Coordinates are approximate from addresses; the tile id is computed with the same formula. **[I]**

**Conclusion:** for a first demo inside the existing 24-tile stage, use **Mount Sinai Morningside `B0039` in tile
`1_-5`**. Harlem Hospital is a better-sized hospital but requires adding tile `5_-7` (and likely `5_-6`) to the
export, which is a separate scope.

---

## 3. Indoor hospital content options

### 3.1 NVIDIA Isaac Sim 4.5 / Omniverse Hospital environment

**What it is.** `/Isaac/Environments/Hospital/hospital.usd`, a single hospital floor with multiple rooms and
shared spaces (NVIDIA's current environment catalogue describes it exactly that way). The 4.5 asset root resolves
the path: an HTTP HEAD on 2026-12-08 returned 200 with 125,626 bytes for
`.../Assets/Isaac/4.5/Isaac/Environments/Hospital/hospital.usd`; the 4.5 documentation page is now retired, so
confirm in the 4.5 Content Browser. **[N][M]**

**Measured contents.** The wrapper is 1,801 prims and composes **294 prop USD files** (the `Props/` folder,
10.98 MB total). It is **Z-up**, metres; bounding box **76.65 × 41.83 × 10.28 m** (one storey; the bounding height includes roof/plant
and tall spaces, not a second storey); it has 23 `Mesh` prims visible to usd-core in the
wrapper, one `NavMeshVolume`, one `Camera`, one `DomeLight` and four `SphereLight`s. The prim names include 14
that contain `Bed` (hospital beds and bedside tables), plus reception desks, med shelves, supply carts,
chairs, computers, 236 prims whose names contain `Door`, 375 wall pieces, 51 floor pieces, 19 window pieces and
33 stair pieces. There are **0 semantic prims**
(no `SemanticsAPI`), so every class label must be added by name/material or by a room authoring pass. **[M]**

**Licence.** NVIDIA Isaac Sim Additional Software and Materials License, current published version v. June 9, 2025
(the 4.5 install carries its own copy — check it): section 2.1 limits use to the Purpose (use with Isaac Sim/Isaac Lab); 2.2 prohibits selling, distributing or
making the Software available; 2.4 prohibits modifying or creating derivative works. The Isaac Sim License FAQ
separately says that selling simulation outputs (videos, reports, **data**) does **not** require an NVIDIA AI
Enterprise licence, and that assets are under the additional materials licence. So: **rendered images/datasets
from a Kit run are fine; shipping the hospital USD, or using it in three.js/UE5, is not.** The asset cannot be
committed to the repo. **[N]**

**Format / size.** OpenUSD crate, Z-up, MDL materials, 1,801 prims, ~11.0 MB of USD plus any material library
textures. The asset is a low-poly blockout (walls/floors are quads); measure triangles in Kit before budgeting
render cost. **[M]**

**Fit.** Footprint 76.65 × 41.83 m fits inside the 98.94 × 61.52 m OBB with ~11 m end margin and ~10 m side
margin. It is generic US hospital, not the 1954 St. Luke's plan; it will read as a plausible interior behind the
facade. The 10.28 m bounding height is taller than the 4.5 m ground floor; add a ceiling plane at 4.5 m and let
the asset's upper parts be hidden inside the second-floor volume, or use only its lobby/ward wing. **[I]**

**Adaptation.** Rotate Z-up to Y-up (`Rx(−90°)`), yaw to the OBB, translate to (812.14, 3.54, −2425.29); override
MDL with a small UsdPreviewSurface set if the target is not Kit; map prim names to classes; merge by class; remove
or cut the wall at the entrance; replace the four tiny SphereLights and the asset DomeLight with controlled
interior lights; add a NavMesh only if indoor simulation is wanted (the volume is there, the bake is not). **[I]**

**Effort.** 3–5 engineer-days for placement, class mapping, merge, door seam and lights, assuming the variant
shell below exists. **[I]**

### 3.2 NVIDIA SimReady / Omniverse content packs

**What it is.** SimReady Central (2026) is a Hugging Face-based catalogue of simulation-ready OpenUSD assets,
with per-dataset licences and validation evidence; only CC-BY-4.0 datasets are included in Isaac Sim browser
experiences and China distribution. It is a distribution channel for props, not a hospital environment. The
Isaac 4.5 Content Browser predates it, so a 4.5 project would download a specific asset from the owner's HF
dataset and reference it. **[N]**

**Fit.** Useful for a permissively licensed hospital bed, wheelchair, cart or monitor if one is registered; the
catalogue is mostly industrial/robotics, and no hospital-specific pack is guaranteed. The 4.5 Hospital asset
already supplies 14 beds, reception desks and medical shelves, so SimReady is a supplement, not the main source.
**[N][I]**

**Licence / format.** Per dataset; verify the package metadata and licence file; CC-BY-4.0 is the recommended
permissive choice. OpenUSD, often with physics/collision metadata. **[N]**

**Effort.** 0.5–2 engineer-days per prop set, mostly licence verification and material conversion. **[I]**

### 3.3 IFC / BIM: real hospital and clinic floor plans

IFC is the strongest **shippable** source because the geometry is real, the licence can be permissive, and the
Omniverse CAD Converter lists IFC (`*.IFC`, `*.IFCZIP`) alongside Revit, STEP, OBJ and glTF. The converter depends
on the HOOPS/DGN/JT extensions; verify it is enabled in the 4.5 build. Outside Kit, IfcOpenShell/BlenderBIM can
read IFC and export glTF/OBJ, which `usd-core` or the repo's converters can turn into USD. **[N][W]**

#### (a) West Riverside Hospital — CC BY 3.0

- **What:** a real multi-storey hospital donated by Wawan Solihin, hosted by the OpenIFC Model Repository
  (University of Auckland). Seven disciplines, IFC2X3 and IFC4. The architectural model is **80,937,122 bytes**
  (80.9 MB), **8 levels** (0–34,000 mm), **15,316 products**; the structural model has 15 levels and the
  mechanical model 59,215 products. There are **no `IfcSpace` elements**, so rooms/spaces must be derived from
  walls/doors or authored. **[W]**
- **Licence:** **CC BY 3.0**, confirmed by Professor Robert Amor on 1 April 2026; commercial use and adaptation
  allowed with attribution. The HF dataset card is CC-BY-4.0 but the source model's own `license.txt` says
  CC BY 3.0 — use the source notice and attribute "Solihin, W. West Riverside Hospital IFC Models. OpenIFC Model
  Repository, University of Auckland." **[W]**
- **Format/size:** IFC4/IFC2X3 STEP text; 80.9 MB for architecture, 73 MB mechanical, 34 MB sprinklers, etc.
- **Fit:** 8 levels/34 m vs our 13 levels/58 m; scale to the footprint, or use levels 1–2 as a 2-storey podium and
  keep the extruded upper floors. A large, real hospital with doors, corridors, wards, imaging and dental suites.
  No room polygons; no furniture.
- **Adaptation:** IFC → USD via CAD Converter (or IfcOpenShell → glTF → USD); add UVs/triplanar materials; remove
  MEP clutter (mechanical/plumbing/sprinkler files are huge and not needed for a visual demo); derive rooms from
  walls/doors; add furniture/beds; label by IFC type (`IfcWall`, `IfcDoor`, `IfcWindow`, `IfcColumn`, etc.) and
  by room polygons; merge by class. **[I]**
- **Effort:** 10–15 engineer-days for a convincing walkable floor, mostly cleanup, UVs, rooms and materials.

#### (b) Medical-Dental Clinic — CC BY 4.0

- **What:** a real two-storey clinic with medical, dental, pediatric and imaging departments, from the
  buildingSMART community sample files; architectural IFC is **13,003,205 bytes** (13.0 MB). It is a real building
  with redacted information. **[W]**
- **Licence:** **CC BY 4.0** (repo contribution terms and the model README); attribution "BSI (2020) Medical-Dental
  Test Files, buildingSMART International" plus the GitHub URL, and indicate changes. Commercial use allowed. **[W]**
- **Fit:** two storeys, clinic scale; better as an outpatient/clinic wing or a first test than as the 13-storey
  hospital. It has rooms, doors, corridors and reception; likely `IfcSpace` (verify). Easier to clean than West
  Riverside.
- **Adaptation:** same IFC path; add a stair/elevator connection if used as a multi-floor interior; materials and
  furniture; label by IFC type/space. **[I]**
- **Effort:** 5–8 engineer-days.

#### (c) Other IFC sources

- OpenIFC Model Repository (host of West Riverside) may have more models; check each model's licence. **[W]**
- Autodesk Revit sample projects are usually under Autodesk terms, not a redistributable asset; do not assume.
- Public hospital floor plans (DOB filings, facility drawings) are public records but not licensed as 3D content;
  using them as a modelling reference is different from redistributing a derived mesh. Get advice before shipping.

### 3.4 Real-scan datasets (Matterport3D, HM3D, Gibson, ScanNet)

These are visually the most realistic and the worst fit for a product because of licence.

| dataset | what / format | size | licence | hospital? | verdict |
|---|---|---|---:|---|---|
| **Matterport3D** | 90 real buildings; `.ply`/`.obj` meshes + RGB-D + textures; iGibson-converted mesh subset is 3.2 GB | 3.2 GB mesh subset; full RGB-D much larger | **Matterport EULA for academic use: non-commercial academic only**, no online experience similar to Matterport, no address extraction (May 18, 2021) | no hospital guarantee | reject for product |
| **HM3D** | 1,000 building-scale scans; Habitat `.glb` + `.navmesh` + semantic annotations | full release multi-TB **[I]** | **academic, non-commercial research only** | commercial/civic spaces, no hospital guarantee | reject for product |
| **Gibson / iGibson** | 572 scenes incl. homes, offices, hotels, museums, **hospitals**; `.obj` + `.mtl` + textures + floor maps | 108 GB full; 106 scenes 2.6 GB; iGibson scenes ~20 GB | custom research licence agreement; BEHAVIOR objects encrypted and only usable inside iGibson | **yes, hospitals** | research look only |
| **ScanNet** | 1,500+ scans, 2.5 M views; `.ply` meshes + semantic labels | multi-TB full **[I]** | **non-commercial research and educational purposes only** (ScanNet TOS) | no hospital guarantee | reject for product |

The practical consequence: a scan can show you what a real hospital corridor looks like, but you cannot ship the
mesh, and often cannot use it to train or test a commercial model. If the owner needs a dataset product, use a
CC-BY IFC or a CC0/CC-BY modelled interior instead. **[W]**

### 3.5 Open marketplaces and prop libraries

| source | what | licence | format | fit | effort |
|---|---|---|---|---|---|
| **Sketchfab** (CC BY) | e.g. "Hospital Room" by Uğur Yakışık, 25.1k tris; "Hospital Ward" by Chenchanchong, 1.8M tris; "Hospital operating room/examination bed", 72.4k tris | **CC BY** (page shows CC Attribution; confirm 4.0 on download); commercial use with attribution | FBX/glTF/OBJ depending on model | room-scale, inconsistent style; high-poly; good for a single vignette | 1–3 days per room (decimate, rebake, relight) |
| **Poly Haven** | 522 models; `wheelchair_01` (40,252 tris, 4K, 0.82 × 1.09 × 1.10 m), medical box/tape, office furniture | **CC0** | glTF/FBX/blend | excellent for props; no hospital bed | 0.5–1 day |
| **Kenney** | Furniture Kit, 140 assets | **CC0** | glTF/FBX/OBJ | low-poly, stylised; good background props | 0.5 day |
| **BlenderKit** | large library, some medical/office props | Royalty-free (commercial use, no resale of the model as a model) or CC0 per asset | .blend/glTF/FBX | good props; check each asset's licence | 0.5–1 day |
| **TurboSquid** | free/paid models | Royalty-free per model; no redistribution of the model; check the free licence | FBX/OBJ/MAX | variable; not a content strategy | 1–2 days |

A CC-BY room is legally the simplest **shippable hero interior** if a single room is enough. It will not connect
to a 13-storey building without a corridor/lobby kit, which the Isaac or IFC assets supply. **[W][I]**

### 3.6 Procedural generators

| tool | what | licence | fit | effort |
|---|---|---|---|---|
| **Infinigen Indoors** | Blender-based procedural photoreal indoor scenes; rooms, furniture, materials | **BSD-3-Clause** code | residential, not hospital; can generate rooms/furniture but no ward/corridor semantics | 5–10 days to adapt; high visual quality |
| **ProcTHOR / AI2-THOR** | procedural houses, 10k layouts; AI2-THOR scenes | code **Apache-2.0**; ProcTHOR-10K **Apache-2.0**; Objaverse **ODC-By 1.0** with per-object licences | houses, not hospitals; object licences must be cleared | 5–10 days; not recommended for a hospital |
| **HOLODECK** | language-guided ProcTHOR scenes | **Apache-2.0** code; Objaverse assets | houses; requires GPT-4o and AI2-THOR; no hospital | 5–10 days; not recommended |
| **Blender + BlenderBIM/IfcOpenShell** | IFC import/edit/export, not a generator | Blender GPL; IfcOpenShell LGPL; check | the practical converter/editor for the IFC options | part of the IFC effort |
| **Houdini** | procedural modelling | commercial | overkill for one interior | not recommended |
| **Blender building add-ons** (Archipack, Building Tools) | modelling helpers for walls/doors/windows, not scene generators | GPL/commercial per add-on | useful for a bespoke ward/lobby kit; no hospital semantics | 2–5 days for a kitbash |
| **Omniverse USD Composer / SimReady / scene construction utils** | assembly and layout, not a hospital generator | Omniverse licence | useful for composing the chosen asset, not for generating wards | 1–2 days |

There is **no turnkey open hospital generator** in this list. The procedural tools are house generators; a hospital
needs corridor/ward/door semantics that none of them model. **[I]**

### 3.7 The repository's own interior-mapping approach

**What it is.** A shader-only fake room behind each window, one quad per window, analytic ray-box intersection and
one cubemap fetch; per-window hash rotation/tint; captured cubemap from the box centre. Implemented in three.js
(`client/src/world/materials.js:2022+`), documented in `docs/interior-mapping.md` and `docs/techniques.md` §2.3.
**[R]**

**Fit.** Excellent for exterior shots and night windows; **zero** walkable interior. It does not solve the
"connect outdoor and indoor" requirement, but it is the cheapest way to make the hospital's upper windows look
occupied at night. For a hospital, the room palette should be clinical white/green, with a higher night occupancy
than apartments (wards are lit), and a few blue-white monitor glows. **[I]**

**Effort.** 2–5 days to add a hospital room palette/variant in three.js; 0 days in USD (not exported). **[I]**

### 3.8 Comparison

| option | licence (commercial / dataset) | format | size | fit with our scale/style | effort |
|---|---|---|---|---|---:|
| **Isaac 4.5 Hospital** | Isaac Additional Materials: Kit-only, no derivatives/redistribution; outputs sellable | USD crate, Z-up, MDL | 1,801 prims, 294 props, ~11 MB; 76.65 × 41.83 m | best ready-made hospital floor; generic US, not St. Luke's; fits B0039 OBB | 3–5 d |
| **SimReady / content packs** | per dataset, CC-BY-4.0 recommended | OpenUSD | per asset | props only | 0.5–2 d |
| **West Riverside Hospital IFC** | **CC BY 3.0** | IFC4/2X3 | 80.9 MB arc; 8 levels; 15,316 products | real hospital, shippable; cleanup heavy; no IfcSpace | 10–15 d |
| **Medical-Dental Clinic IFC** | **CC BY 4.0** | IFC2X3 | 13.0 MB; 2 storeys | real clinic; easier; not a 13-storey hospital | 5–8 d |
| **Sketchfab CC-BY room** | CC BY (confirm 4.0) | FBX/glTF/OBJ | 25k–1.8M tris | room vignette; shippable; style mismatch | 1–3 d/room |
| **Poly Haven / Kenney** | CC0 | glTF/FBX/OBJ | small | props only | 0.5–1 d |
| **Matterport3D** | non-commercial academic only | PLY/OBJ/RGB-D | 3.2 GB subset | realistic; not shippable | 3–6 d, then blocked |
| **HM3D** | academic non-commercial | glb + navmesh | multi-TB | realistic; not shippable | 3–6 d, then blocked |
| **Gibson/iGibson** | research agreement | OBJ + maps | 108 GB full | includes hospitals; not shippable | 3–6 d, then blocked |
| **ScanNet** | non-commercial research/education | PLY + labels | multi-TB | realistic; not shippable | 3–6 d, then blocked |
| **Infinigen Indoors** | BSD-3 code | Blender/OBJ | local generation | residential; no hospital semantics | 5–10 d |
| **ProcTHOR/HOLODECK** | Apache-2.0 code; Objaverse ODC-By + per-asset | JSON/Unity/USD via tools | large asset cache | houses; not hospitals | 5–10 d |
| **Repo interior mapping** | MIT (repo) | GLSL shader | zero geometry | fake rooms only; no walkable interior | 2–5 d |

---

## 4. Outdoor ↔ indoor connection design

### 4.1 Placement transform

Use the building record's ring OBB, not the vertex centroid (the centroid of a U-shaped footprint can fall in a
courtyard). For `B0039`:

```
OBB centre c = (812.14, y, −2425.29) m
OBB long axis yaw θ = −151.16°  (equivalently +28.84° modulo 180°)
ground floor Y = baseY + 0.02 = 3.54 m
floor height = 4.5 m
interior ceiling = 3.54 + 4.5 = 8.04 m
```

For a Z-up interior asset such as the Isaac hospital:

```
M = T(cx, floorY, cz) * Ry(θ) * Rx(−90°) * S(1)
```

If the asset's entrance is not on the side that matches the door, add a local yaw offset of 90°/180° chosen so the
reception/lobby is nearest the door. The 76.65 × 41.83 m interior fits the 98.94 × 61.52 m OBB at scale 1; check
the notches/courtyards (fill ratio 0.75) and clip or hide the interior where it would cross them. **[M][I]**

The same transform is what the API/registry should store: a 4×4 matrix or `{centre, yaw, floorY, scale}` plus the
source asset and a content hash. Do not recompute it in each renderer from a different centroid. The yaw sign and the
asset's local forward must be checked by placing one known room/door corner on the footprint edge; the formula is the
frame, not a surveyed pose.

### 4.2 Cutting the door/lobby opening

Today the facade is a single `Mesh` per building made of quads per zone per edge
(`tools/usd/tile_to_usd.py:1400-1520`); there is no door geometry, and `B0039` has `flags=16` (setbacks), not
`STOREFRONT`, so it has no separate ground-floor storefront band. The ground-floor zone is part of the wall mesh.
**[R]**

Options, best first:

1. **Exporter-side opening in a per-tile variant layer (recommended).**
   Add an `openings` sidecar keyed by `{tile, buildingId, edge, arc, width, height}`. In the wall builder, split the
   ground-zone quad at the opening and emit left/right jambs, a header, a 0.15 m reveal and a threshold; skip the
   opening rectangle. Generate a **replacement** `B0039` mesh (same facade atlas, same upper floors) into
   `out/usd/interiors/1_-5_hospital.usda`, and in that variant layer set the base `B0039` to `active = false`.
   This preserves the silhouette, avoids editing the 24-tile base export, and is reversible by not loading the
   variant layer. The exporter change is local to the wall-span function and needs a geometry/topology test
   (watertight, no T-junctions at the opening, UV continuity on the jambs). **[R][I]**
2. **Separate hospital tile variant composed over the tile via a variant set/payload.**
   Put the replacement shell + interior payload in a variant on `T1_n5` (`interior = "none" | "hospital"`). Use
   a variant set for the look and a separate payload prim for streaming. Validate that a payload arc inside a
   variant is composed only when the variant is selected in Kit's USD; if not, use two sibling prims with
   `active`/`visibility` toggles. **[I]**
3. **Proud overlay band (hack).** Build a 2–5 cm proud ground-floor band with a door hole. It cannot hide the base
   wall behind the opening; only works if the door is in a projecting porch/vestibule that stands outside the
   base wall. Not recommended for a real walk-through.
4. **Boolean cut in the exporter.** A mesh boolean on a 51-vertex footprint is slow and fragile; it produces
   non-manifold edges and breaks the facade UV atlas. Reject.

**Door geometry for `B0039`.** The OSM `entrance=yes` node at (801,−2466) is 0.8 m from ring edge 35. Edge 35
runs from (792.09,−2471.29) to (803.93,−2464.77), length 13.51 m, direction 61.16°; the projection is at arc
10.36 m, point (801.16,−2466.29). Use a 3.6–4.0 m double door, 2.8 m header, a 6 m glazed lobby bay, and a 0.15 m
threshold; keep 1.0 m of wall on each side of the opening (the edge is 13.5 m, so it fits). The other two OSM
entrances (edge 23 at (778.65,−2411.18), edge 8 at (830.23,−2392.42)) are secondary; use one for the demo and
leave the others closed. **[M]**

**Lobby/vestibule.** Place a 2.5 m deep vestibule behind the door with a second opening, or a 6 m glass curtain
wall at the lobby. The vestibule covers the seam between the replacement shell and the interior asset's own
exterior wall; it also gives a place for the door frame, mat, reception sign and a light. **[I]**

### 4.3 Packaging, visibility and LOD

The draw set is per-camera cells, chunks and landmarks with independent radii (`docs-vitepress/explanation/streaming.md`);
an interior is a third payload class with its own distance rule, not a cell and not a landmark. **[R]**

- **Registry.** Add `client/public/data/interiors.json` (or `out/usd/interiors/registry.json`), one entry per
  interior: `{id, tile, buildingId, source, transform, bounds, door, route, classes, licence}`. Do not overload
  `landmarks.json`: landmarks are authored massing replacements with a `mode` and a `top`; an interior is a
  payload with a different lifecycle. **[R][I]**
- **Payload.** `/World/Interiors/T1_n5/Hospital` as a payload prim under `/World/Interiors`, sibling to
  `/World/Tiles`. The payload contains the merged interior, the replacement ground-floor shell (or the shell is in
  the tile variant), lights and the door portal marker. **[I]**
- **Load rule.** Load when any camera is within **120 m** of the interior bounds; unload beyond **180 m** with
  hysteresis; always load when a camera is inside. If the camera is outside but within 120 m, load the lobby only
  (a smaller "lobby" payload) and defer the wards. Report `pending` until textures and the payload are resident.
  **[I]**
- **Base/variant.** When the interior is loaded, `B0039` base is inactive and the replacement shell is active;
  when unloaded, the base is active. Make the replacement shell visually identical above the ground floor so the
  swap is invisible. **[I]**
- **Semantic uids.** Merge static interior geometry **by class per interior** (Strategy 1 route 1): floor, wall,
  ceiling, door, glass, bed, equipment, furniture, desk, sign, stair. That is ~10–11 uids per interior, plus the
  replacement shell's one `building` uid. A per-prim label of 1,801 prims would fit once (stage headroom ~18k) but
  would not scale to several interiors; do not do it. If instance labels for individual beds are required, label
  only the interactive/actor beds, not every prop. **[R][I]**
- **Performance.** The source is 1,801 prims / 294 references; flatten and merge to ~8–12 meshes, bake/trim
  textures to 2K, and decimate if the triangle count exceeds the budget. The asset is a blockout (quads), so the
  triangle count is low; the draw-call/prim count is the risk. Measure in Kit. **[M][I]**

### 4.4 Lighting

- **Day.** The interior gets sun through the glazed door/lobby. Add two low-intensity RectLights at the lobby
  ceiling to fake bounce, or rely on the sun + a bright interior albedo. Kit's dome is global; do not add a second
  dome for the interior. **[I]**
- **Night.** The M3 night pass puts emission on facade windows and lamps, not on the interior. Add emissive ceiling
  panels in the interior material and 4–6 RectLights (lobby, corridor, ward) with intensities tuned so the lobby
  reads through the glass from the street. Disable all interior lights when the payload is unloaded. Keep the
  asset's four SphereLights off (10,000 intensity, 0.1 m radius) unless used as tiny accents; they are not a
  lighting rig. Cap at 8 lights while the interior is resident (RTX many-light cost; S7 is the relevant spike).
  **[N][R][I]**
- **Exterior proxy.** Keep a 2 m emissive "lobby glow" plane behind the door at all times, so a night shot from the
  street reads as an occupied lobby even when the interior payload is unloaded. This is the LOD version of the
  lobby. **[I]**

### 4.5 Simulation: people and doors

The core has no indoor navigation (`core/world/simTile.mjs:227`; `client/src/sim/peds.js`). Three options:

| option | what it takes | fidelity | effort | recommendation |
|---|---|---|---:|---|
| **A. Renderer-only decoration** | static mannequins/beds in the interior; no actor records; camera can be placed inside | no behaviour; no labels for moving people | 0.5–1 d | fallback |
| **B. Scripted indoor routes** | a JSON polyline per interior in world coordinates; spawn API walkers at the door, `walker.set_transform` each tick along the route; door is a portal point (snap Y from sidewalk to floor, or a 1 s fade) | convincing for a 60 s shot; walkers are still core actors with ids/classes; no pathfinding | 1–2 d | **recommended for the demo** |
| **C. Core indoor walk graph** | add interior floor polygons/portals/stairs to the tile/sidecar, extend `simTile`, `map.get_waypoint`, walker AI and streaming; add API | authoritative indoor simulation; walkers route across doors and floors | 3–6 weeks | later, only if the product needs it |

Option B is enough to satisfy "walk from street through the entrance to a lobby/corridor" and to produce labels
for the walkers: spawn two API walkers at the door, give them the same polyline offset by 1 m, and let the core's
walker records carry the class `pedestrian` (23) in semantic captures. Door crossing can be a hard Y snap at the
threshold; for the demo it is invisible if the threshold is 0.15 m. **[R][I]**

### 4.6 API surface and labels

**Current API.** `world.get_map()`, `map.get_waypoint`, `get_spawn_points`, `get_junctions`, `get_surface` are
outdoor; there is no landmark or interior API (`PythonAPI/spatialtwin/world.py:165-190`). **[R]**

**Minimal additive surface for the demo (no core change):**

- `spectator.set_transform(...)` or `view.set_transform(...)` along the route; `spawn_actor` + `walker.set_transform`
  for the scripted walkers. Both already exist.
- A JSON `interiors.json` read by the demo script, not by the core.

**Clean surface if the feature is kept:**

- `world.get_interiors()` → `Interior` objects with `id`, `tile`, `building_id`, `transform`, `door`, `route`,
  `bounds`, `class_ids`.
- `map.get_waypoint(location, indoor=True)` or `map.get_indoor_waypoint(location)` → a waypoint on the interior
  floor/route; `None` outside.
- `world.enter_building(interior_id)` → moves the spectator to the door pose and requests the interior payload;
  `Landmark.enter_building()` if a landmark gets an `interior` key.
- `render.hello` advertises `interiors: true`; `render.load` carries an additive `interiors` array
  (`{id, tile, building_id, payload, transform, bounds}`) and `render.loaded` counts the interior in `pending`.
  This is the protocol change that gives UE5/three.js parity; it should be a separate, tested change, not a
  renderer-local hack. **[R][I]**

**Proposed classes.** Append to `CLASS_ROWS` (`client/src/perception/segRender.js:56-94`) and
`tools/usd/omniverse/semantic_classes.json`; the hello sends the table, and the Omniverse capture maps label names
to ids. Use distinct colours and `isthing` deliberately:

| id | name | rgb | isthing | use |
|---:|---|---|---:|---|
| 37 | `indoor_floor` | 180, 180, 170 | 0 | lobby/ward/corridor floor |
| 38 | `indoor_wall` | 200, 190, 175 | 0 | interior partitions, columns |
| 39 | `indoor_ceiling` | 230, 230, 225 | 0 | ceilings/soffits |
| 40 | `door` | 139, 69, 19 | 0 | hinged/sliding doors, frames |
| 41 | `interior_glass` | 170, 220, 230 | 0 | lobby glazing, partitions |
| 42 | `hospital_bed` | 240, 240, 250 | 1 | beds, gurneys |
| 43 | `medical_equipment` | 0, 150, 200 | 1 | monitors, carts, scanners, wheelchairs |
| 44 | `indoor_furniture` | 160, 120, 80 | 1 | chairs, tables, cabinets |
| 45 | `reception_desk` | 120, 90, 60 | 1 | reception/counter |
| 46 | `indoor_sign` | 255, 215, 0 | 1 | wayfinding, room numbers |
| 47 | `elevator_stair` | 100, 100, 100 | 0 | stairs, lifts, shafts |

If adding 11 classes is too much for one demo, the minimum useful set is **indoor_floor, indoor_wall, door,
hospital_bed, medical_equipment** (5 new ids), with ceilings folded into `indoor_wall` and furniture into
`indoor_furniture`. Do not label beds as `street_furniture`; it makes the semantic plane useless for a hospital
dataset. **[R][I]**

### 4.7 How the UE5 client would do it (parity)

The UE lane already builds one level instance per cell at the root translation and loads the union of the load
set before frame 0 (`docs/specs/cell-package.md:202`, `docs/specs/load-set.md`). For an interior:

1. Add a level instance `LI_<building>_Interior` at the same placement transform as the Omniverse payload; make it
   a separate streamed level or a World Partition data layer.
2. Load it by the same distance rule (120 m / 180 m) and by a door trigger volume; the outdoor cell stays loaded but
   is occluded by the interior shell.
3. Use a portal/teleport at the door: the pawn crosses the threshold, the interior level is visible, the outdoor
   level remains for the view back through the door.
4. Put the interior in the protocol's `interiors` load-set array so the core, not the renderer, decides residency.
   Without that, the Omniverse demo is a renderer-only feature and UE5 parity is not achieved.

This is the same shape as a UE "streaming sublevel" or a level instance; the difference is that the placement
transform and the door/route data come from the shared registry, not from a hand-placed actor.

---

## 5. Recommended first demo

### 5.1 What to build

**Scope:** one hospital interior, one building, one door, one 60 s route, rgb + semantic + depth captures from the
API. Kit-only; no core protocol change for the first cut; no committed NVIDIA asset.

1. **Registry.** `client/public/data/interiors.json` with one entry:
   `{id: "mountSinaiMorningside", tile: "1_-5", buildingId: 39, source: "isaac-hospital-4.5",
   transform: {centre: [812.14, 3.54, -2425.29], yaw: -2.6383, scale: 1}, door: {edge: 35, arc: 10.36, width: 4.0,
   height: 2.8}, bounds: {...}, licence: "NVIDIA Isaac Sim Additional Materials (Kit-only)"}`.
2. **Variant shell.** Generate `out/usd/interiors/1_-5_hospital.usda` from the tile record with a 4 m opening on
   edge 35, a 6 m glazed lobby, a 2.5 m vestibule and a 0.15 m threshold. Set base `B0039` inactive in that layer.
   Do not edit the 24-tile base export.
3. **Interior.** Download the 4.5 Hospital USD + `Props/` (294 files, ~11 MB), place it with
   `T(812.14, 3.54, −2425.29) * Ry(−2.6383) * Rx(−90°)`, merge by class, add the 5–11 classes, add a ceiling at
   8.04 m, remove the asset's dome and sphere lights, and add 2 day / 6 night RectLights plus emissive ceiling
   panels.
4. **Payload/LOD.** `/World/Interiors/T1_n5/Hospital` payload, load 120 m / unload 180 m; base/variant swap; a 2 m
   emissive lobby proxy for night when unloaded.
5. **Route.** A polyline from the sidewalk at (798,−2474) → door (801.16,−2466.29) → lobby (804,−2462) → corridor
   (812,−2452) → ward (822,−2440), at 1.7 m eye height; two API walkers following the same polyline offset by 1 m.
6. **Captures.** Five camera poses on the route (street, threshold, lobby, corridor, ward), rgb + semantic + depth,
   1280×720, day and night; assert the door class, floor class, bed class and a pedestrian class appear in the
   semantic plane.

### 5.2 Work breakdown and effort

| # | work | agent-hours | engineer-days |
|---|---|---:|---:|
| 1 | Registry + placement maths + bounds | 4–6 | 0.5–1 |
| 2 | Acquire/licence-check the Isaac asset; record hashes | 2–3 | 0.5 |
| 3 | Variant shell + door/lobby opening + topology test | 16–24 | 2–3.5 |
| 4 | Interior conversion/merge + class mapping + ceiling clip | 12–18 | 2–2.5 |
| 5 | Payload/LOD/base-variant swap + day/night lights | 10–14 | 1.5–2 |
| 6 | Scripted route + two walkers + five captures | 8–12 | 1–1.5 |
| 7 | Validation, uid count, docs, licence notes | 4–6 | 0.5–1 |
| | **total** | **56–83** | **8–11.5** |

Add 20% contingency for the unknown (the asset's material/prim behaviour in Kit, and the door/ceiling seam):
**~65–95 agent-hours, ~9–13 engineer-days**. A render-only cut (no door cut, no walkers) is ~25–35 agent-hours,
4–5 engineer-days. The estimate excludes the West Riverside/Clinic shippable cleanup (10–15 / 5–8 engineer-days).

### 5.3 Risks

- **Licence (highest).** The Isaac hospital asset is Kit-only: no modification/derivative works, no redistribution;
  rendered outputs are allowed. If the demo must run in three.js/UE5 or ship the USD, stop and use the CC-BY IFC
  or a CC-BY Sketchfab room instead. Do not commit the NVIDIA asset to the repo.
- **UID budget.** The stage is at 47,368 uids with ~18k headroom; a per-prim 1,801-uid interior fits once but not
  at scale. Merge by class; do not label every prop.
- **Performance.** 1,801 prims and 294 references; merge to ~8–12 meshes, 2K textures, ≤8 lights, and cap the
  interior payload to one building. Measure Kit's frame time before adding more interiors.
- **Alignment/visual.** The asset is a generic US hospital floor, not St. Luke's 1954 plan; the footprint has
  notches (OBB fill 0.75). Clip/hide at the notches; the interior is a plausible reconstruction, not ground truth.
- **Door/entrance.** OSM entrance nodes are 0.8 m from the facade; verify on street-level imagery that the public
  entrance is on W 114th (edge 35), not Amsterdam. The door cut changes the silhouette at ground level; keep the
  replacement shell's upper floors identical.
- **Semantics.** The asset has no semantic labels; prim-name mapping is approximate. The new class table must be
  added to both `segRender.js` and `semantic_classes.json`, and the hello must carry it; otherwise indoor labels
  fall back to `unlabeled`.
- **Protocol/API.** `render.load` has no `interiors` field; adding it is an additive protocol change that needs
  core + renderer tests. The demo avoids it, but parity with UE5 does not.
- **Dataset terms.** OSM entrance nodes and the compiled city are ODbL; keep attribution. NVIDIA outputs are
  allowed, but the asset is not; the dataset must not contain the USD.
- **UE5 parity.** Without the load-set entry, the feature is Omniverse-only; UE5 would need its own level
  instance/streaming implementation, which is fine for a demo but not for "one feature, all renderers".

### 5.4 Decisions needed from the owner

1. **Kit-only or shippable?** Is the first demo allowed to use a Kit-only NVIDIA asset, or must the interior be
   redistributable to three.js/UE5 and a dataset? This decides Isaac vs IFC/Sketchfab.
2. **Which hospital?** Mount Sinai Morningside (`1_-5`, in the block) or Harlem Hospital (`5_-7`, 30 m outside,
   better scale, needs tile expansion)?
3. **Real or plausible?** Is the goal a plausible hospital interior for visual/API demos, or a reconstruction of
   the real St. Luke's plan? The latter needs the real plan/IFC or a site survey; the Isaac asset is generic.
4. **Classes and API?** Add indoor classes 37–47 (or the minimum 5) and an indoor API/load-set field, or keep the
   interior renderer-only with existing classes?
5. **People:** none, scripted routes (recommended), or a core indoor nav graph?
6. **Door policy:** cut the opening in a per-tile hospital variant layer (recommended), or change the shared tile
   exporter for all buildings? The variant is reversible and keeps the base export stable.
7. **Shippable fallback budget:** if the ISAAC demo is rejected on licence, is 10–15 engineer-days for West
   Riverside IFC (or 5–8 for the clinic) acceptable?

---

## 6. Sources

**Repository**

- `docs/interior-mapping.md` — fake-interior shader.
- `client/src/world/materials.js:2022` — three.js interior-mapped window.
- `tools/usd/tile_to_usd.py:65` — USD windows baked, no parallax interior; `:1400-1520` — wall spans, no doors.
- `client/src/perception/segRender.js:56-94` — 37-class table.
- `tools/usd/omniverse/uid_census.md:17-58` — 65,533 cap, 47,368 stage uids, Strategy 1 route 1.
- `core/world/simTile.mjs:227` — walkable kinds; `client/src/sim/peds.js` — walkers on sidewalks.
- `docs/specs/omniverse-ue5-parity.md:148` — Interiors UNKNOWN.
- `docs/specs/cell-package.md:202` — UE one level instance per cell.
- `docs-vitepress/explanation/world-model.md:151-152` — compiler does not know doors.
- `out/spikes/building_metadata/REPORT.md:151,180` — PLUTO `I1` hospital, 7 I1 / 11 I5 in the block.
- `out/usd/city/1_-5.usda:1713-1729` — `B0039` record.
- `client/public/tiles/t_1_-5.bin`, `t_5_-7.bin` — tile records measured 2026-12-08.

**Web (accessed 2026-12-08 unless noted)**

- NVIDIA, *Environment Assets* (current catalogue), Hospital path and description:
  https://docs.isaacsim.omniverse.nvidia.com/latest/assets/usd_assets_environments.html
- NVIDIA, *Environment Assets* 6.1, last updated 2026-09-18:
  https://docs.isaacsim.omniverse.nvidia.com/6.1.0/assets/usd_assets_environments.html
- NVIDIA, Isaac Sim 4.5 Hospital asset (HTTP HEAD 200, 125,626 bytes):
  https://omniverse-content-production.s3-us-west-2.amazonaws.com/Assets/Isaac/4.5/Isaac/Environments/Hospital/hospital.usd
- NVIDIA, *Accessing assets* (offline asset packs, `ISAACSIM_ASSET_ROOT`):
  https://docs.isaacsim.omniverse.nvidia.com/latest/installation/accessing_assets.html
- NVIDIA, *NVIDIA Isaac Sim Additional Software and Materials License* (v. 2025-06-09):
  https://docs.isaacsim.omniverse.nvidia.com/6.0.1/common/license-isaac-sim-additional.html
- NVIDIA, *License FAQ* (selling outputs; assets under additional licence):
  https://docs.isaacsim.omniverse.nvidia.com/6.0.1/common/license-faq.html
- NVIDIA, *SimReady Central Library* (per-dataset licences, CC-BY-4.0 for Isaac browser):
  https://docs.omniverse.nvidia.com/simready/latest/simready-central.html
- NVIDIA, *CAD Converter user manual* (IFC supported):
  https://docs.omniverse.nvidia.com/extensions/latest/ext_cad-converter/manual.html
- West Riverside Hospital IFC, CC BY 3.0 model card and licence:
  https://huggingface.co/datasets/sylvainHellin/ifc-bench/blob/main/projects/west_riverside_hospital/model_card.md
  and https://huggingface.co/datasets/sylvainHellin/ifc-bench/blob/main/projects/west_riverside_hospital/license.txt ;
  source https://openifcmodel.cs.auckland.ac.nz/
- buildingSMART community, *Medical-Dental Clinic* (CC BY 4.0, 13,003,205 bytes):
  https://github.com/buildingsmart-community/Community-Sample-Test-Files/tree/main/IFC%202.3.0.1%20(IFC%202x3)/Medical-Dental%20Clinic
- Matterport, *EULA for Academic Use of Model Data* (May 18, 2021):
  https://matterport.com/legal/matterport-end-user-license-agreement-academic-use-model-data
- AI Habitat, *HM3D* (academic, non-commercial):
  https://aihabitat.org/datasets/hm3d
- iGibson, *Datasets* (Gibson 108 GB; licence agreement; hospitals):
  https://stanfordvl.github.io/iGibson/dataset.html
- ScanNet, *Terms of Use* (non-commercial research/education):
  https://kaldir.vc.cit.tum.de/scannet/ScanNet_TOS.pdf
- Poly Haven, *License* (CC0) and `wheelchair_01` (40,252 tris):
  https://polyhaven.com/license , https://polyhaven.com/a/wheelchair_01
- Kenney, *Furniture Kit* (CC0, 140 assets): https://kenney.nl/assets/furniture-kit
- BlenderKit/Blendkit, *Licenses*: https://www.blendkit.com/docs/licenses/
- TurboSquid, *3D Model License*: https://www.turbosquid.com/licensing
- Sketchfab, *Hospital Room* (25.1k tris, CC Attribution):
  https://sketchfab.com/3d-models/hospital-room-39d5f1555a26402ab1a54ffbaa8afec1
- Sketchfab, *Hospital Ward* (1.8M tris, CC Attribution):
  https://sketchfab.com/3d-models/hospital-ward-0de8c1194e2244509a7f971f2471d3d7
- Infinigen (BSD-3): https://github.com/princeton-vl/infinigen
- ProcTHOR (Apache-2.0): https://github.com/allenai/procTHOR ; ProcTHOR-10K: https://github.com/allenai/procthor-10k ;
  Objaverse (ODC-By 1.0): https://huggingface.co/datasets/allenai/objaverse
- HOLODECK (Apache-2.0): https://github.com/allenai/Holodeck
- OpenStreetMap copyright/ODbL: https://www.openstreetmap.org/copyright
- Wikipedia, *Mount Sinai Morningside* (coordinate 40°48′20″N 73°57′42″W):
  https://en.wikipedia.org/wiki/Mount_Sinai_Morningside

---

## Appendix A — Tile/record probe used here

The numbers in §2 come from the tile parser in `tools/usd/tile_to_usd.py` (`BLDG_DTYPE`, `parse_tile`) applied to
`client/public/tiles/t_1_-5.bin` and `t_5_-7.bin`. Building records are 44 bytes; the `bldgXZ` section is a float32
array of `[x, z]` pairs in tile-local metres; add the tile origin from the header. Point-in-polygon uses the ring
in world metres. The OBB is the minimum-area edge-aligned rectangle over the ring. The USD prim attributes
(`buildingId`, `area`, `height`, `floors`, `floorH`, `baseY`, `style`) match the tile record. The hospital USD was
opened with usd-core 26.11; its stage is `upAxis = Z`, `metersPerUnit = 1`, default prim `/Root`.

## Appendix B — Minimum class set if the owner wants fewer ids

If 11 new classes are too many, add only:

| id | name | isthing |
|---:|---|---:|
| 37 | `indoor_floor` | 0 |
| 38 | `indoor_wall` | 0 |
| 39 | `door` | 0 |
| 40 | `hospital_bed` | 1 |
| 41 | `medical_equipment` | 1 |

Fold ceilings into `indoor_wall`, glass into `door` (or keep `building` for the shell), furniture into
`medical_equipment` only if it is clinical; otherwise use `street_furniture`. The five-class set is enough to
prove the semantic pipeline, but a hospital dataset will want the full set.
