---
title: Conversion tables
kind: reference
---

# Conversion tables

This page maps each source a USD exporter reads — the near and far tile binaries in `data/tiles`, the models in `data/models`, the tree correction files in `data/data`, a recorded core take — to the file and prim the exporter writes, and lists the constants that decide the result. It covers the 24-tile block in `out/usd` that the renderer opens by default, the full city in `out/usd_full` (opened with `--stream`), the prototype layers the live pools draw from, and the ATRK record fields the pools write each tick. Values were read from the code and the files under `out/usd` and `out/usd_full` on 2026-12-14; a value the code does not state is marked **UNKNOWN**.

```mermaid
flowchart LR
  tiles["data/tiles/*.bin<br/>3,532 near + 261 far (24 near in the block)"] --> city["city_to_usd.py"]
  tiles --> trees["trees_to_usd.py"]
  tiles --> furn["furniture_to_usd.py"]
  tiles --> far["far_to_usd.py"]
  rec["recorded take<br/>sim_recording.npz"] --> sim["sim_to_usd.py"]
  fleet["data/models"] --> veh["vehicles_to_usd.py"]
  fleet --> walk["walkers_to_usd.py"]
  city --> compose["compose_scene.py"]
  trees --> compose
  furn --> compose
  far --> compose
  sim --> compose
  compose --> scene["out/usd/scene.usda"]
```

The static exporters write text `.usda` layers; `city_full_to_usd.py` writes binary `.usdc` under `out/usd_full`. `compose_scene.py` references the five static groups and adds `/Cam`, `/Sun` and `/Sky`; the renderer opens the result with `run_omniverse.py --scene out/usd/scene.usda`.

Related pages: [USD scene layout](/reference/usd-scene-layout), [Actor track format](/reference/actor-tracks),
[Semantic classes](/reference/semantic-classes), [Export the city to USD](/how-to/export-usd), and the
[conversion overview](/explanation/conversion/overview).

## 1. Script catalogue

Static exporters write the stage the renderer opens (`scene.usda`); prototype exporters write the layers the live pools bind per actor; the `renderer/` scripts consume both. All Python runs on `usd-core`; none of these needs Kit.

| Script | Purpose | Inputs | Outputs (measured) | CLI (defaults) | Extra deps | Build order | Consumed by |
|---|---|---|---|---|---|---|---|
| `export/hdr_to_exr.py` | Resize one sky HDR to 2048x1024 and clamp it to EXR | `data/textures/hdri/kloofendal_48d_partly_cloudy_puresky.hdr` | `out/usd/sky/partly_cloudy_clamped.exr`, 2048x1024, 6.4 MB | `--src <repo>/data/textures/hdri/kloofendal_48d_partly_cloudy_puresky.hdr`; `--out out/usd/sky/partly_cloudy_clamped.exr`; `--clamp 20.0` | `opencv-python-headless<5`, numpy | 1 (independent) | `sky_presets.py`, `load_scene.py`, `scene.setup_look` |
| `export/sky_presets.py` | Build the four sky-dome EXRs and their azimuth sidecars | `data/textures/hdri`, `sim/world/night11.js` glow values | `out/usd/sky/{partly_cloudy,golden,dusk}_clamped.exr` + `night_glow.exr` + four `.json` sidecars, 8 files, 17.4 MB | `--force` off; `--only` preset | `opencv-python-headless<5`, numpy | 1 (independent) | `scene.setup_look`, `env.dome_file` |
| `export/ktx2_to_rgba.mjs` | Transcode one KTX2/Basis image to raw RGBA for the GLB readers | `data/models/fleet24` and peds KTX2 | raw `w*h*4` bytes plus a JSON size line, consumed by `glb_to_usd.py`/`peds_to_usd.py` | `--in`, `--out`, `--layer 0` | Node, three's Basis transcoder | inside the GLB exporters | `glb_to_usd.py`, `peds_to_usd.py` |
| `export/usd_tex.py` | Shared texture converter/material library, imported, not run | `data/textures/*.jpg`, generated facade/ground maps | `out/usd/textures/` 477 files, 81.1 MB, `manifest.json` | none (`configure(tex_dir, src_dir)`) | pillow, numpy | inside city/tile | `tile_to_usd.py` |
| `export/tile_to_usd.py` | One tile bin to one tile layer | `data/tiles/t_<tx>_<tz>.bin`, textures, `data/data/buildings_meta/<key>.json` | `<out>/<tx>_<tz>.usda` (~10.8 MB mean over 24) | `--tile` required; `--out out/usd`; `--textures None`; `--tiles data/tiles`; `--texture-src data/textures`; `--building-meta` default `data/data/buildings_meta` (empty string for none); `--no-furniture` off | usd-core, numpy, pillow | 2, per tile | `city_to_usd.py`, `compose_scene.py` |
| `export/city_to_usd.py` | Batch tiles plus the payloading master | tile bins, `data/tiles/manifest.json` | `out/usd/city/city.usda` + 24 tile layers, 25 files, 270.9 MB | `--center-lat 40.80955`; `--center-lon -73.95905`; `--radius-tiles 2`; `--out out/usd/city`; `--textures None`; `--texture-src data/textures`; `--tiles data/tiles`; `--manifest None`; `--no-furniture` off | usd-core, numpy, pillow | 2 | `compose_scene.py` |
| `export/city_full_to_usd.py` | Every manifest tile and every far tile to `out/usd_full`, in a process pool; resumable | `data/tiles/manifest.json`, tiles, far tiles, `out/usd` shared assets | `out/usd_full/` 3,532 near tiles + 261 far tiles + 149 district stages, `scene_full.usda`, `scene_full_night.usda`, 10.2 GB | `--out out/usd_full`; `--workers 8`; `--only` tiles; `--bbox S,W,N,E`; `--limit N`; `--pilot N` (N tiles spread over the five boroughs); `--no-far`; `--far-only`; `--stages-only`; `--no-stages`; `--only-layer furn` (rewrite the furniture layer of finished tiles only); `--label-policy class`; `--building-meta-dir None` (default `data/data/buildings_meta`); `--meta-only` (write the `valdrada:*` building metadata onto existing layers); `--uid-budget 60000`; `--shared-from out/usd`; `--link-shared` (symlink the shared folders, for tests); `--force` off | usd-core, numpy, pillow | 2, whole city | Kit `--stream`, district stages |
| `export/trees_to_usd.py` | Tree furniture records plus the corrections in `data/data` to 21 prototypes and tile instancers | `furn` kind 1, `data/data/tree_forestry.json`, `tree_overlay.json`, `tree_species_extra.json`, `bxtrees`, `trees25` | `out/usd/trees/` 45 layers, 66 files, 46.2 MB, 10,376 instances | `--center-lat 40.80955`; `--center-lon -73.95905`; `--radius-tiles 2`; `--out out/usd/trees`; `--tiles data/tiles` | usd-core, numpy, pillow | 3 | `compose_scene.py` |
| `export/furniture_to_usd.py` | Street furniture records to procedural/CARLA prototypes and tile instancers | `furn`, `roads`/`roadVerts`, CARLA prop GLBs, fonts | `out/usd/furn/` 50 layers, 57 files, 4.9 MB, 18,510 instances | `--tiles data/tiles`; `--out out/usd/furn`; `--tx 0..4`; `--tz -8..-4`; `--models-only`; `--tiles-only` | usd-core, numpy, pillow | 3 | `compose_scene.py` |
| `export/far_to_usd.py` | Far macro soup to walls/roofs/terrain/water | `data/tiles/far_<fx>_<fz>.bin`, `far_windows_fw14.png` | `out/usd/far/` 45 layers + `far.json`, 47 files, 189.5 MB, 1,844,968 tris | `--tiles data/tiles`; `--out out/usd/far`; `--radius-m 8000`; `--center-x 1024.1`; `--center-z -2939.4`; `--margin-m 64`; `--near-lower-m 1.0`; `--max-tris 8e6`; `--max-layer-mb 40`; `--only None` | usd-core, numpy, pillow | 3 | `compose_scene.py` |
| `export/night_windows.py` | Bake emissive window atlases for one tile, a block or the live session layer; add one SphereLight per street lamp | city tile layer, furniture layer with its lamp instances | `out/usd/night/` 110 files, 6.4 MB: `block_night.usda`, `block/block.usda`, `lamps.json`, `tex/` | subcommands `build` (`--tile 2_-6`; `--src`; `--furn`; `--out`; `--preset night`; `--cap`), `block`, `masks`, `session` (`--stage`; `--night 1.0`), `verify` | usd-core, numpy, pillow | 3 | `city_full_to_usd.py`, live `--stream` night stages |
| `export/label_semantics.py` | Write SemanticsAPI labels onto the four zone layers in place | `out/usd/{city,trees,furn,far}/*.usda`, `renderer/semantic_classes.json` | edits the layers, no new file | `--city out/usd/city`; `--trees out/usd/trees`; `--furn out/usd/furn`; `--far out/usd/far`; `--classes-json renderer/semantic_classes.json`; `--zones city,trees,furn,far`; `--limit 0`; `--dry-run` off | usd-core | 4 (after every city/trees/furn/far run) | renderer, `usd_census.py`, `uid_census.py` |
| `export/glb_to_usd.py` | Recorded fleet GLBs to static prototype layers | `sim_recording.npz`, `data/models/fleet24/*.glb`, KTX2 | `out/usd/models/` 17 layers + textures, 144 USD layers total | `--npz out/usd/sim/sim_recording.npz`; `--kinds ""`; `--out out/usd/models`; `--max-tris 150000` | usd-core, numpy, pillow, meshoptimizer, Node (KTX2) | 5 | `sim_to_usd.py` |
| `export/peds_to_usd.py` | Recorded walkers to UsdSkel prototypes and gait clips | `sim_recording.npz`, `data/models/peds24` (bodies, KTX2 atlases, clips) | `out/usd/models/peds/` 42 layers + 84 clip layers + manifest + textures, 238 MB | `--npz out/usd/sim/sim_recording.npz`; `--out out/usd/models/peds`; `--force` off; `--preview ""` | usd-core, numpy, pillow, meshoptimizer, Node | 5, inside `sim_to_usd.py` | `sim_to_usd.py` |
| `export/sim_to_usd.py` | A recorded core run to a time-sampled `/Sim` stage | live core on `127.0.0.1:2011` or `sim_recording.npz`, `models.json` | `out/usd/sim/sim.usda` + `sim_recording.npz`, 20.7 MB | `--host 127.0.0.1`; `--port 2011`; `--lat 40.80955`; `--lon -73.95905`; `--radius 400`; `--vehicles 100`; `--walkers 60`; `--warmup 100`; `--ticks 1200`; `--dt 0.05`; `--seed 7`; `--out out/usd/sim`; `--tiles data/tiles`; `--keep-ambient` off; `--recycle-after 21.0`; `--from-npz ""`; `--models out/usd/models/models.json` | usd-core, numpy, pillow, meshoptimizer | 6 | `compose_scene.py` |
| `export/vehicles_to_usd.py` | Every fleet kind to a live prototype with split wheels and lamps | `data/models/fleet24`, `glb_to_usd` tables | `out/usd/vehicles/` 33 layers, 182 files, 237.3 MB, 1,587,891 tris, 147 PNGs, build 121 s | `--out out/usd/vehicles`; `--fleet <repo>/data/models/fleet24`; `--max-tris 150000`; `--only ""` | usd-core, numpy, pillow, meshoptimizer, Node | 6 | live `VehiclePool` |
| `export/walkers_to_usd.py` | Rocketbox bodies to UsdSkel prototypes and a CPU clip bank | `peds24/rb27`, gen2 skeleton, 100STYLE clips | `out/usd/walkers/` 49 layers, 378 files, 303.2 MB, 1,468,059 tris, 38 clips / 5,010 frames | `--out out/usd/walkers`; `--force` off | usd-core, numpy, pillow, meshoptimizer, Node | 6 | live `WalkerPool` |
| `export/compose_scene.py` | Compose the scene stage and add camera and lights | city, trees, furn, far, sim | `out/usd/scene.usda`, 18,401 bytes | none | usd-core | 7 | Kit, censuses, the live renderer's static stage |
| `export/drone_to_usd.py` | Procedural drone with a 60 s flight loop | none (built from code) | `out/usd/drone/drone.usda` | `--out`; `--scale 1.4`; `--radius 120.0`; `--altitude 110.0`; `--center-x 1024.125`; `--center-z -2939.441` | usd-core, numpy | independent | manual inspection only (not referenced by `scene.usda`) |
| `export/props_to_usd.py` | True-size delivery drones, pads, charging stations, rack, carts, shelter and fence as separate asset files | none (built from code, reuses `drone_to_usd.py`) | `out/props/<model>.usda` (15 models) + `out/props/models.json` (sizes, bay and slot positions) | `--out out/props` | usd-core, numpy | independent | scene builders that reference the files |
| `export/fetch_usd.py` (`./fetch scene`, `./fetch city`) | Download a prebuilt export from the public Hugging Face dataset `visionq-anon-2026/valdrada-nyc` and verify it against its `MANIFEST.json` | the folder `usd-block/` or `usd-city/` of the dataset | `out/usd/` (set `block`, entry `scene.usda`) or `out/usd_full/` (set `full`, entry `scene_full.usda`) | `--set block`; `--repo`; `--revision`; `--dest`; `--only` folders; `--district`; `--night`; `--list-districts`; `--check` (no download); `--deep` (sha256) | huggingface_hub (or the `hf` command) | instead of steps 1 to 7 | Kit, the renderer |
| `export/push_dataset.py` | Publish the four folders of the dataset (`usd-block/`, `usd-city/`, `building-meta/`, `core-data/`) and the root card, or write the block as a zip | `out/usd`, `out/usd_full`, `data/data/buildings_meta`, `data/tiles`, `data/models`, `data/textures` | the staging tree `out/hf_staging/valdrada-nyc/` (hard links, one `MANIFEST.json` per folder: path, size, sha256 of every file), the upload, optionally the zip | `--repo`; `--stage`; `--only` folders; `--block`/`--city`/`--meta`/`--data`/`--licenses` sources; `--tag`; `--dry-run` (no network); `--zip PATH` (block only) | huggingface_hub 1.x | after step 7 | `fetch_usd.py`, `core/fetch_data.py`, `metadata/fetch_building_meta.py` |
| `export/usd_manifest.py` | Build and verify `MANIFEST.json` and resolve which files one district stage needs; imported, not run | a dataset folder | the manifest dict, verification results | none | standard library only | inside `push_dataset.py` and the fetch tools | `push_dataset.py`, `fetch_usd.py` |

Live-side modules (not export scripts but part of the conversion at run time):

| Module | Purpose | Inputs | Outputs / effects | Entry point |
|---|---|---|---|---|
| `renderer/valdrada_omni/actors.py` | Decode ATRK frame blocks and merge actor records | `render.state` blobs, hello tables | `FrameBlock`, `ActorTable.latest`, `ActorDiff` | imported by `kit_host` |
| `.../pools.py` | Vehicles: add/remove, names, class labels, paint, lamps, cull | `ActorTable` + `vehicles.json` | prims under `/Sim/Vehicles`, session-layer overrides | `VehiclePool.update` |
| `.../writers.py` | Pose/attribute writes for vehicles | pool batches | `xformOp:translate`/`orient`, wheel angles, `displayColor` | `UsdWriter`, `FabricWriter` |
| `.../trains.py` | Train cars: the 72-byte records drawn as rigid cars, no class and no instance id | `ActorTable` + the hello's `train_kinds` | prims under `/Sim/Trains` (the kind's model, or a 15.5 x 2.6 x 3.6 m box) | `TrainPool.update` |
| `.../rigid.py` | Plain-USD boxes, cylinders and referenced models at a pose, shared by trains, box vehicles and capsule walkers | pool batches | one Xform root per drawn thing, pose ops written once and on change | `RigidDrawer` |
| `.../walker_pool.py` | Walkers: body selection, gait clock, scale, class label | `ActorTable` + `walkers/manifest.json`, `clips.npz` | prims under `/Sim/Walkers`, 66-joint poses | `WalkerPool.update` |
| `.../walker_writers.py` | Root pose, scale and UsdSkel attribute writes | pool batches | root ops, `/Walker/Anim` overrides | `UsdSkelWriter`, `FabricSkelWriter` |
| `.../scene.py` | Open the static stage; looks; label and uid release | `scene.usda`, sky EXR | Kit dome, RTX settings, session-layer label removals | `kit_host.py` |
| `.../capture.py` | Camera and image planes | capture request | USD camera focal/aperture, rgb/depth/semantic/instance planes | `Capturer.__call__` |
| `.../labels.py` | Instance uids to protocol label rows | pools + `ActorTable.latest` | label block, instance plane | `kit_host.on_state` |
| `.../kit_host.py` | Kit host and CLI | core on 2000 | runs everything above inside Kit | `entrypoint.sh renderer` runs it in the container (`python -m valdrada_omni` is the Kit-free stub renderer) |

Supporting read-only tools: `renderer/scripts/usd_census.py` writes `docs/reports/usd_census.md`; `renderer/scripts/uid_census.py` counts semantic
uids; `renderer/tests/unit/check_pools_host.py`, `check_walkers_host.py`, `check_m1.py`, `check_m2.py`,
`check_against_core.py`, `conformance_api.py` and `renderer/experiments/spikes/spike_instance_cost.py` run checks against the live pools and
capture. They change no exported layer.

`renderer/`, `renderer/tests/`, `renderer/experiments/` and `renderer/scripts/` also hold the Kit-facing scripts and launchers, which
consume the export rather than write it:

| Script | Purpose | Inputs | Outputs / effects | CLI or env |
|---|---|---|---|---|
| `renderer/load_scene.py` | Kit start-up script: open the stage, set sun/dome/RTX, play the timeline | `scene.usda`, sky EXR | Kit stage and look | `VALDRADA_SCENE`, `VALDRADA_SKY`, `VALDRADA_CMD` |
| `renderer/scripts/semantic_mask.py` | Render the current camera's semantic mask through Replicator | Kit stage, `/Cam` | `<OUT>_rgb.png`, `_mask.png`, `_labels.txt` | constants `CAMERA`, `OUT`, `RES` in the file |
| `renderer/scripts/highlight_roofs.py` | Toggle emissive roof-class highlight | `semantic:Roof:params:semanticData` | session-layer materials under `/Highlight` | run twice to toggle |
| `renderer/scripts/uid_census.py` | Count semantic uids and the streamer ring budget | `scene.usda`, tile manifest | optional JSON, stdout | `--scene out/usd/scene.usda`; `--json None`; `--tile-m 512`; `--near-r 1000`; `--unload-r 1320`; `--margin-tiles 0.7`; `--target-cap 60000`; `--actor-reserve 5000` |
| `renderer/scripts/usd_census.py` | Read-only stage census | `scene.usda` | `docs/reports/usd_census.md`, optional JSON | `--repo`; `--scene`; `--out`; `--json` |
| `renderer/tests/acceptance/showcase.py` | Build and run the showcase capture set | core, container/Kit, stage | `out/showcase/` | `--port 2012`; `--container showcase`; `--out out/showcase`; `--width 1280`; `--height 720`; `--fov 70`; `--vehicles 60`; `--walkers 120`; `--warmup 4`; `--between 10`; `--taxi-ticks 40`; `--core-timeout 900`; `--renderer-timeout 3600`; `--load-timeout 300`; `--client-timeout 1800`; `--scene`; `--build-only` |
| `renderer/tests/acceptance/check_*.py` (`check_m0/m1/m1_walkers/m2/step0/...`) | Acceptance checks against the real core and/or Kit | core, stage, manifests | PASS/FAIL logs, optional JSON under `out/spikes/` | `--port 2012`; `--ticks`; `--container`; timeouts |
| `renderer/experiments/spikes/s1..s4_*.py` | Measurement harnesses for capture, instancing, pose throughput and skinning | Kit, stage | reports `docs/reports/s1_report.md`..`docs/reports/s4_report.md` | none |
| `renderer/scripts/install.sh` | Install Isaac Sim 4.5 / Kit 106.5 locally | wheel index | `~/omniverse` | `OMNI_DIR`, `OMNI_PYTHON`, `ISAACSIM_VERSION` |
| `renderer/scripts/launch.sh` | Open a stage on the host's X display | stage path or `out/usd/scene.usda` | Kit process | `OMNI_DIR`, `DISPLAY`, `VALDRADA_SKY`, `VALDRADA_CMD` |
| `renderer/docker/run.sh`, `entrypoint.sh`, `Dockerfile`, `docker-compose.yml` | Containerised Kit | stage path | container | `--build`, `--shell`, stage path |

## 2. Build order

| Step | Command | Reads | Writes | Why this order |
|---:|---|---|---|---|
| 1 | `hdr_to_exr.py`, `sky_presets.py` | HDRIs | four sky EXRs + sidecars | Independent; `setup_look` needs them at Kit start |
| 2 | `city_to_usd.py --no-furniture` | tiles, textures | city layers + master | `tile_to_usd` populates the shared texture folder first |
| 3 | `trees_to_usd.py`, `furniture_to_usd.py`, `far_to_usd.py` | tiles, models, data | trees, furn, far | Trees/furn layers are referenced onto the master's tile prims; far is referenced by each far prim |
| 4 | `label_semantics.py` | the four zones | labels in place | A rerun of steps 2-3 rewrites the layers and drops the labels |
| 5 | `sim_to_usd.py` (live) then `glb_to_usd.py`, then `sim_to_usd.py --from-npz` | core, npz, fleet GLBs | npz, models, sim.usda | The recording names the kinds; the models must exist before `/Sim/Prototypes` references resolve |
| 6 | `vehicles_to_usd.py`, `walkers_to_usd.py` | fleet, peds24 | live prototype layers | Only the live pools read them |
| 7 | `compose_scene.py` | steps 2-6 | `scene.usda` | References every static layer; adds `/Cam`, `/Sun`, `/Sky` |
| 8 | `city_full_to_usd.py` | every manifest tile, every far tile | `out/usd_full` stages and district stages | Independent of steps 1-7; it copies the shared assets from `out/usd` and needs `--stream` at the renderer |

The exported how-to budgets about 12 minutes for the near block and 270 MB of texture, and roughly 15 minutes for the
whole export (`docs/how-to/export-usd.md`); the vehicle exporter's manifest records a 121 s build
(`out/usd/vehicles/vehicles.json` `buildSeconds`). Per-step times for trees, furniture, far and walkers are **UNKNOWN**
(not recorded in their manifests).

## 3. Coordinates, units and constants

Every USD stage sets `metersPerUnit = 1` and `upAxis = "Y"`. The shared world frame is metres, x east, y up, z south
(north is −z); the tiles, the ATRK records and the USD layers all use it (`sim/shared/geo.js` `project`;
`docs/specs/actor-tracks.md`). No exporter applies an axis swap to the static city. The Python API uses x
east, y north, z up; `actors.api_to_tile` converts `(x, y, z)` to `(x, z, -y)` and `tile_to_api` converts back.

| Constant | Value | Where | Meaning |
|---|---:|---|---|
| `TILE_SIZE` | 512.0 m | `tile_to_usd.py:89` | near tile edge; also `trees_to_usd.py:78` |
| `MACRO` | 2048.0 m | `far_to_usd.py:62` | far tile edge |
| near centre | x 1024.1, z −2939.4 | `far_to_usd.py:63` | W 120th St & Amsterdam Ave for the far ring |
| `NEAR_RECT` | x 0..2560, z −4096..−1536 | `far_to_usd.py:64` | the 24 near tiles (tx 0..4, tz −8..−4) |
| `LAT0`, `LON0` | 40.7831, −73.9712 | `tile_to_usd.py:105-106` | project origin; tile origin to lon/lat in layer data |
| `M_PER_DEG_LAT` | 111132.0 | `tile_to_usd.py:107` | origin latitude conversion |
| `M_PER_DEG_LON` | 111320·cos(LAT0) | `tile_to_usd.py:108` | origin longitude conversion |
| time codes/s | 20 | `city_to_usd.py:61`, `compose_scene.py:20` | one tick = one time code |
| static stage range | 0..1199 | `compose_scene.py:21` | 60 s recorded take |
| master range | 0..0 | `city_to_usd.py:62-63` | static city has no animation |
| walker layer tcps | 30 | `walkers_to_usd.py:54,370-371` | only walker layers and clips use 30 |
| `Y_BLDG` | −0.6 m | `far_to_usd.py:68` | far walls and roofs lowered |
| `Y_TERR` | −0.5 m | `far_to_usd.py:69` | far terrain lowered |
| `WATER_Y` | 0.0 | `far_to_usd.py:70` | far water plane |
| road lift | +0.02 m | `tile_to_usd.py:1732` | road ribbon over the ground soup |
| pavement datum | +0.28 m | `trees_to_usd.py:80` | tree y when missing/edited |
| flat ground fallback | min(terrain) − 0.02 | `tile_to_usd.py:1930-1935` | if terrain is not a grid; `groundMode` records it |
| `EPS` | 1e-9 | `tile_to_usd.py:213` | ring/triangle predicates |
| weld precision | 1e-4 m | `tile_to_usd.py:842-895` | soup/mesh point key |
| origin tolerance | 1e-5 m | `city_to_usd.py:149` | master verification |
| tint quantisation | Y 24, C 10 (sRGB units) | `tile_to_usd.py:83-84` | shared wall tint buckets |
| wall width ladder | 1.8, 2.4, 3.0, 3.6, 4.2, 4.8 m | `tile_to_usd.py:85` | `winW` snapped |
| storey ladder | 2.4..5.4 m | `tile_to_usd.py:86` | storefront height snapped |
| floor texture ladder | 2.4..5.4 m | `usd_tex.py:205` | atlas floor proportion |
| `TEXTURE_MAX` | 1024 px | `usd_tex.py:58` | every exported image's max side |
| source texture sizes | ground 4096, wall 1024 | `usd_tex.py:61-64` | source JPEGs |
| facade atlas | 1024x1024, K = 3..7 bays | `usd_tex.py:195,565-581` | K = clamp(round(12/bayW),3,7) |
| atlas rows | 2 ground + 2 mid + 1 top floors, 1.8 m parapet | `usd_tex.py:192-194` | v zones |
| storefront atlas | 1024x512, 6 bays | `usd_tex.py:196-197` | shop band |
| facade variants | 3, weights 0.5/0.3/0.2 | `usd_tex.py:198-201` | sash scheme split |
| `WALL_LIN` | 0.40 linear | `usd_tex.py:171` | neutral wall value in detail maps |
| blind/plain u | 0.03 / 0.07 bay | `usd_tex.py:206-207` | party-wall strip |
| sidewalk flag | 1.524 m; 4x4 panel = 6.096 m | `usd_tex.py:85-86` | generated flags |
| Manhattan grid | A (0.8744,0.4853), B (−0.4853,0.8744) | `usd_tex.py:89-90` | sidewalk uv rotation |
| asphalt tile | 6.25 m (1/0.16) | `usd_tex.py:99` | texture repeat |
| grass/terrain tile | 4.545 m (1/0.22) | `usd_tex.py:109-112` | texture repeat |
| granite kerb tile | 2.941 m (1/0.34) | `usd_tex.py:106` | texture repeat |
| roof tile | 4.55 m | `usd_tex.py:126` | weathering uv |
| far wall texture | 12.0 x 15.2 m | `far_to_usd.py:65` | 4 bays x 4 floors |
| far terrain cell | 64 m | `far_to_usd.py:363` | 2048/32 |
| vehicle LOD budget | 150,000 tris | `vehicles_to_usd.py:921`, `glb_to_usd.py:712` | LOD0 else LOD1 |
| walker LOD budget | 40,000 tris | `walkers_to_usd.py:55`, `peds_to_usd.py:59` | meshoptimizer decimation |
| far budget | 8e6 tris, 40 MB/layer | `far_to_usd.py:528-529` | drop-low fallback |
| far drop rule | < 6 m high and > 4 km from centre | `far_to_usd.py:330` | only under budget |
| semantic uid limit | 65,533 (0xFFFD) | `scene.py:217` | SyntheticData uint16 table |
| uid reserve | 4,096 | `scene.py:220` | headroom for actors |
| actor pool budget | 800 vehicles + 200 walkers | `docs/reports/usd_census.md:223` | uid accounting, not a hard cap |
| pose epsilon | 1 mm; 0.01° | `pools.py:98-99` | skip unchanged live poses |
| lamp off scale | 0.04 | `writers.py:67` | unlit lamp emissive fraction |
| blinker/siren | 1.5 Hz / 2.3 Hz | `pools.py:860-873` | pool flash clock |
| walker hips ref | 1.05008 m | `walker_pool.py:84` | gait scale |
| walk amp threshold | 0.5 | `walker_pool.py:85` | walk vs idle |
| clip rate clamp | 0.5..2.3 | `walker_pool.py:874` | speed-matched play rate |
| body scale clamp | 0.7..1.1 | `walker_pool.py:94,720` | uniform K from body height; only the capsule stand-in uses the record's `sxz`/`sy` |
| live dt clamp | 0..0.1 s | `walker_pool.py:266,875` | gait clock step |
| camera aperture | 20.955 mm | `capture.py:48` | horizontal aperture |
| capture defaults | 1280x720, near 0.1, far 20,000 | `capture.py:49-51` | protocol camera |
| conformance dims | 0.55 x 1.75 x 0.4 m walker; 1.9 x 1.5 x 4.6 m vehicle fallback | `labels.py:44-45` | label cuboids |
| PSU xform order | translate, orient, scale | `walker_writers.py:164` | T·R·S |
| vehicle wheel order | W_FL, W_FR, W_RL, W_RR, W_RL2, W_RR2 | `writers.py:45-46` | axle 1..3 |

## 4. Source containers

### 4.1 Near tile (`t_<tx>_<tz>.bin`)

Little-endian. `u32 magic = 0x43544C31`, `u32 headerLen`, JSON header, then sections at `8 + align4(headerLen) +
offset` (`tile_to_usd.py:197-211`). The header of `t_2_-6.bin` carries `v=1, tx=2, tz=-6, origin=[1024,-3072],
res=128, names[15], nodes[]` and 21 sections.

| Section | Type | Record | Conversion |
|---|---|---|---|
| `bldg` | Uint8 | 44-byte `BLDG_DTYPE` | §5.1 |
| `bldgXZ` | Float32 | x,z pairs, outer rings addressed by `start`/`len` | triangulated walls/roof |
| `bholes` | Uint8 | 12-byte `HOLE_DTYPE` (`b` = building index) | courtyard holes, cut through roof and floor |
| `roads` | Uint8 | 24-byte `ROAD_DTYPE` | §5.4 |
| `roadVerts` | Float32 | x,y,z per vertex | road ribbon centreline |
| `furn` | Uint8 | 20-byte `FURN_DTYPE` | furniture §5.5, trees §7.3 |
| `terrain` | Float32 | (res+1)² heights, row j = z, column i = x | `/Tile/Ground/Terrain` |
| `asphalt` | Float32 | 9 floats per triangle | `/Tile/Ground/Asphalt` |
| `sidewalk` | Float32 | 9 floats per triangle | `/Tile/Ground/Sidewalk` |
| `curb` | Float32 | 9 floats per triangle | `/Tile/Ground/Curb` |
| `paintW` | Float32 | 9 floats per triangle | `/Tile/Ground/PaintWhite` |
| `paintY` | Float32 | 9 floats per triangle | `/Tile/Ground/PaintYellow` |
| `grass` | Float32 | 9 floats per triangle | `/Tile/Ground/Grass` |
| `paintG`, `grassU`, `path`, `brick`, `gutter`, `busred`, `warn`, `warnIron` | Float32 | other triangle soups | **not converted** (§11) |

`bldg`, `bldgXZ`, `roads`, `roadVerts`, `furn` and `terrain` are required; a missing one aborts
(`tile_to_usd.py:1878-1880`). `bholes` and all ground soups are optional. Sections absent or empty, and triangle soups
outside the converted set, are listed in `customLayerData.skippedSections` (`tile_to_usd.py:1966-1982,2041`).

### 4.2 Far macro tile (`far_<fx>_<fz>.bin`)

Same magic/header layout; header `v=1, mx, mz, origin=[fx*2048, fz*2048], scale=0.125`. Three sections
(`far_to_usd.py:61-77,94-146`):

| Section | Type | Layout | Conversion |
|---|---|---|---|
| `pos` | Int16 | 3 per vertex, 1/8 m, tile-local x,y,z | re-segmented into buildings |
| `col` | Uint8 | 4 per vertex, RGB + lit alpha | roof colour = `min(255, 2·byte+1)` back to the building colour; lit ignored |
| `terr` | Float32 | 33x33, 64 m cells, `< 0` = water | `/Far/Terrain/Terrain` + `/Far/Water/Water` |

No building records: the soup is parsed by geometry. Per building the file holds n wall quads (6 vertices, order
`a@yB, a@yT, b@yT, b@yB` per quad) then an (n−2) roof fan; the converter re-segments by the ring closing and roof-plane
test (`far_to_usd.py:94-146`). There are no roads, no courtyards, no per-building attributes.

### 4.3 ATRK frame block

`docs/specs/actor-tracks.md:30-72`; decoded with numpy dtypes in `actors.py:30-66`. One blob per `render.state`:
`u16 V,P,S,C`, then V×52-byte vehicle records, P×44-byte walkers, S signal bytes padded to 4, C×72-byte train cars.
`sim_to_usd.py` records the same fields into npz arrays with `np.savez_compressed` (`sim_to_usd.py:790`) and reads them
back for `--from-npz` (`sim_to_usd.py:551-552`).

## 5. Near tile → USD

![Record layout to prim mapping: tile sections at the top, ATRK records at the bottom](/diagrams/conv-tables-record-map.svg)

The tile layer sits at the origin and the master supplies each tile's translate; the live ATRK records become
transforms on prims the pools create.

### 5.1 Building record (44 bytes)

Fields in declaration order; dtype `tile_to_usd.py:113-121`. Each building becomes one wall `Mesh` under
`/Tile/Buildings/B####`, an optional storefront `Mesh` at `B####_Store`, and its part of the merged roof meshes.

| Field | Type | Meaning | USD destination / rule |
|---|---|---|---|
| `start`, `len` | u32, u16 | outer ring in `bldgXZ` | triangulated (ear clip; scanline when holes) |
| `landmarkId` | i16 | landmark flag/id | `landmarkId` attribute |
| `baseY` | f32 | base height (m) | wall start; `baseY` attribute; base slab at y = baseY |
| `height` | f32 | height (m) | top = baseY + height; `height` attribute |
| `floors` | u8 | storey count | `floors`; clutter density |
| `style` | u8 | style 0..15 | wall family; roof/mansard/cornice rules; `style` |
| `r`,`g`,`b` | u8 | facade colour | `palette_rgb` → cvar → `pow 1.22 * 0.88` → `wall_tint`; quantised material tint |
| `roofKind` | u8 | shape bits 0-2, membrane bits 3-4 (not read; the membrane is re-rolled from `colorVar`), tank 5, solar 6, sedum 7 | roof shape/membrane/clutter; `roofKind`, `roofMembrane` |
| `flags` | u8 | `WATERTOWER=1, CORNICE=2, FIRE_ESCAPE=4, STOREFRONT=8, SETBACKS=16, LANDMARK=32, STOOP=64, GABLE=128` (`sim/shared/geo.js:99-100`) | storefront needs 8; cornice uses 2; others mostly unread (§11) |
| `lit` | u8 | lit-window flag | **not used** in USD |
| `floorH` | f32 | floor height (m) | min 0.6; atlas floor zone; `floorH` |
| `winW` | f32 | bay width (m) | min 0.6; snapped to `WF_LADDER`; whole bays per face |
| `storeH` | f32 | storefront height (m) | used only if flags&8 and > 1.0; `storeH` |
| `blind` | u32 | party-wall edge bitmask | those edges sample the plain atlas strip at constant u |
| `area` | u16 | footprint area (m²) | parapet/clutter thresholds; `area` |
| `colorVar` | u8 | per-building variation seed | tint cvar, variants, phases, membranes, tank/parapet rolls |
| `frontIdx` | u8 | front edge index | `frontIdx` attribute; no geometry effect |

The mesh carries 19 custom attributes: `buildingId, floors, style, roofKind, roofMembrane, flags, landmarkId,
frontIdx, area, baseY, height, courtyards, wallFamily, floorH, winW, storeH, parapetH, facadeVariant, atlasPhase`
(`tile_to_usd.py:1605-1626`).

Each building prim also gets the identity row for its record index from the tile's shard
`data/data/buildings_meta/<key>.json`: `valdrada:name`, `valdrada:bldgclass`, `valdrada:use`, `valdrada:bin` and
`valdrada:bbl` strings, empty where the shard has no value (`tile_to_usd.py:1634-1641,1842-1860`). A tile without a
shard gets no `valdrada:*` attributes.

### 5.2 Colour chain

`palette_rgb` computes the wall colour from the record's `r,g,b` (`tile_to_usd.py:515-540`). Glass styles 3/11 clamp
saturation to 0.16 and multiply lightness by 0.55. Clad styles 14/15 clamp saturation to 0.22, multiply lightness by
0.94 and compress anything above 0.52 to 60 % of the excess. Any other style with hue outside 8..46° gets saturation
≤ 0.05 and a cool hue: 214° for hues between 46 and 330, otherwise 18°. An in-family hue keeps saturation up to
0.30 − 0.22·(L−0.30)/0.45, with the same ×0.94 and highlight compression. `building_tint` multiplies by
(0.92 + 0.16·colorVar/255), applies pow(·, 1.22)·0.88 and returns a linear albedo (`tile_to_usd.py:541-555`).
`wall_tint` caps blue and green at red so a cool grey does not turn blue under the dome (`tile_to_usd.py:556-566`). The
material tint is quantised on the Y/Cb/Cr grid (24 luma, 10 chroma) so neighbouring buildings share materials
(`tile_to_usd.py:421-451`).

The wall texture is a neutral detail map with plain wall at linear `WALL_LIN = 0.40`; the material's albedo scale is
`tint / WALL_LIN` (or the glass family albedo / `GLASS_PANE_LIN`), so the photo grain cannot amplify a channel
(`usd_tex.py:1498-1552`). Openings, sashes and signs are
authored in absolute linear albedo and divided by the family's median tint. Facade uv: `u = −(metres/bay_w + phase)/K`
per ring, `v` zone by zone (2 ground floors, 2-floor mid chunks, last floor top, parapet band) (`tile_to_usd.py:
1430-1512`).

### 5.3 Roof system

| Condition | Result | Code |
|---|---|---|
| `roofKind & 128` | sedum membrane `sedum` | `tile_to_usd.py:619-628` |
| otherwise membrane from `colorVar` | silver / hash mix / gravel / tar / pavers; the hash mix picks silver .34, tar .28, gravel .23, epdm .15 | `tile_to_usd.py:590-630` |
| shape 1/2/3, no holes, OBB fill > 0.78 | pitched hip: slate (1/3) or copper (2), rise factor 0.3 (0.5 for 3), capped at 1.8..6 m (1.8..9 m for shape 3) | `tile_to_usd.py:1231-1234,1330-1355` |
| shape 0, styles 1/4/5/8, height 14..46 m, fill > 0.62, convex, hash < 0.10/0.19 | mansard, depth 2.3, inset crown at 0.8 | `tile_to_usd.py:1237-1248` |
| not pitched/mansard, height > 3.2, area > 26 | parapet, height 0.62..1.75 m, thickness 0.26..0.42, 45 mm coping | `tile_to_usd.py:1253-1254,1360-1385` |
| flags&2 or style 1/4/8/9, height > 6, not pitched/mansard | 3D cornice: projection 0.26..0.36, band 0.46..0.62 | `tile_to_usd.py:1540-1585` |
| flat roof, no holes, height > 4 | rooftop clutter §5.3.1 | `tile_to_usd.py:1635-1705` |

All roofs of a tile sharing one membrane become one `Mesh /Tile/Buildings/Roof_<membrane>` (`tile_to_usd.py:951-965`);
pitched/mansard roofs join the `Roof_slate`/`Roof_copper` mesh. Pitched roofs use the minimum-area OBB at 0.9 scale;
the roof deck is the triangle up-facing winding; the base slab is the same footprint at `baseY` with −Y normals.
Courtyards are cut through both deck and base slab and get no rooftop plant.

#### 5.3.1 Roof clutter

One `PointInstancer` per class under `/Tile/RoofClutter/I_<Class>` (plus `clutterClass`, `instanceCount`), prototypes
under `/Tile/_Prototypes/P_<Class>`: `Tank`, `Bulkhead`, `AC`, `Vent`, `Skylight`, `Chimney`, `Solar`
(`tile_to_usd.py:1000-1067`). Placement is rejection sampling inside the ring with an edge margin and a per-building
occupancy list, seeded by `(building index, colorVar, roofKind)` (`tile_to_usd.py:1002-1041,1640-1702`).

| Class | Prototype geometry | Count rule |
|---|---|---|
| `Bulkhead` | 2.6 x 2.4 x 2.2 box + 2.78 x 0.12 x 2.38 cap | 1 if area > 40 m², scale 0.90..1.14 |
| `Tank` | legs + brace + r1.28 h3.0 cylinder + r1.42 h1.10 cone | real bit 5 or pre-1961 17..60 m with area > 170; placement needs area > 120 and OBB min > 6; scale 0.85..1.25 |
| `AC` | 1.4 x 0.9 x 1.1 box (RTU scaled 2.1), 0.9 footprint | `served/760` RTU 1..9 on commercial, 1..; splits `served/380·era·0.34`, ≤5 small roof, ≤46 |
| `Vent` | r0.13 h0.90 cylinder | `area·min(floors,8)/260·1.4`, 2..26 |
| `Chimney` | r0.36 h1.40 cylinder | pre-1946 and area > 80: 1 + 35 % chance of a second |
| `Skylight` | 1.2 x 0.34 x 0.92 box | styles 7/13: 2-3; otherwise 8 % chance: 1 |
| `Solar` | 3.2 x 0.07 x 1.7 box tilted −22° | `roofKind` bit 6; grid ≤3x3 on the OBB, 3.7 x 2.2 m spacing |

### 5.4 Road record (24 bytes)

| Field | Type | USD |
|---|---|---|
| `start`, `len` | u32, u16 | run in `roadVerts`, tile-local metres |
| `rclass` | u8 | `rclass` |
| `oneway` | i8 | `oneway` (int) |
| `width` | f32 | half-width ribbon; `width` |
| `lanes` | u8 | `lanes` |
| `park` | u8 | **not converted** |
| `level` | u8 | `level` |
| `speed` | u8 | **not converted** |
| `nameIdx` | u16 | resolved through header `names`, written as `roadName` |
| `mouthA`, `mouthB` | u8 | **not converted** |
| `segId` | u32 | `segId` |

Each segment becomes a quad (2 triangles) offset `width/2` to either side, lifted `+0.02` m, asphalt material with
planar world-metre uv (`tile_to_usd.py:1707-1780`). One `Mesh /Tile/Roads/R####` per record.

### 5.5 Furniture record (20 bytes)

`k` (kind 1..77), `p0,p1,p2` (kind-specific), `x,y,z` (x/z tile-local, y absolute), `rot` (radians about +Y).
Placement copies the record into a PointInstancer instance; the model faces +Z, and USD `rotateY(t)` maps local +Z to
`(sin t, cos t)` like the source rotation, so `rot` is copied unchanged (`furniture_to_usd.py:1-40,1460-1536`). `y` is
copied unchanged.

| Kind | Name | USD prototype (stem / variants) | Placement rule |
|---:|---|---|---|
| 1 | Tree | separate: `/Trees` (§7.3) | not in furniture layer |
| 2 | LampCobra | `lampCobra/V0` | translate, yaw |
| 3 | LampCrook | `lampCrook/V0` | translate, yaw |
| 4 | Hydrant | `hydrant/V0..V3` | variant `wz%4` when `wx%4==0`, else V0 |
| 5 | SignalMast | `signalMast/{Pole,Arm,Head}` | 4 instances: pole, arm Z-scaled to reach, two heads; reach 3.6..7.4 m = 1.8+0.30·p0; arm aimed 45° off the corner bisector against road segments |
| 6 | SignalPed | `signalPed/V0` | yaw aimed across the roadway |
| 7 | StreetSign | `streetSign/V0` | translate, yaw |
| 8 | Litter | `litter/V0` (CARLA GLB) | translate, yaw |
| 9 | Mailbox | `mailbox/V0` | translate, yaw |
| 10 | BusShelter | `busShelter/V0` | translate, yaw |
| 11 | SubwayEntrance | `subway/V0` | translate, yaw |
| 12 | LinkNYC | `linknyc/V0` | translate, yaw |
| 13 | Newsstand | `newsstand/V0` | translate, yaw |
| 14 | Scaffold | `scaffold/V0` | uniform X/Y/Z scale `max(0.4, p0/10)` |
| 15 | Bench | `bench/V0` | translate, yaw |
| 16 | Awning | `awning/A0..A5` | variant `p0%6`, scale X `max(0.5,(p1/10)/3.6)` |
| 17 | BikeRack | `bikeRack/V0` | translate, yaw |
| 18 | Phone | — | **not placed** (`place` has no branch) |
| 19 | Planter | — | **not placed** |
| 20 | Stoop | `stoop/S0..S2` | variant `abs(wx·7.3+wz·3.1)%3` |
| 21 | FireEscape | `fireEscape/{F3,F4,F5}` | skip if `p0≤3` or `p0·p1/20 < 11`; floors = clamp(p0−1,2,6) |
| 22-25 | WaterTower/RoofAC/RoofBulkhead/ChimneyPot | **not placed** by this exporter | only the `tile_to_usd.py` fallback would draw `FURN_PROTO` shapes; current clutter is generated from building records (§5.3.1) |
| 26 | Standpipe | `standpipe/V0` | translate, yaw |
| 27 | Cone | — | **not placed** |
| 28 | Flag | — | **not placed** |
| 29 | Marquee | — | **not placed** |
| 30 | ChurchTower | — | **not placed** |
| 31 | CrossingBeacon | — | **not placed** |
| 32 | ParkingMeter | — | **not placed** |
| 33 | ViaductPier | `viaductPier/V0` | Y scale `max(0.5,p0/7)` |
| 34 | SignPole | `signPole/{Park,OneWay}` | variant `OneWay` if `p1&1` |
| 35 | Bollard | prototype exists | **not placed** (no branch) |
| 36 | Newsbox | `newsbox/N0..N4` | variant `p0%5` |
| 37 | Cone2 | `cone2/V0` (CARLA GLB) | translate, yaw |
| 38 | Dumpster | `dumpster/V0` (CARLA GLB) | translate, yaw |
| 39 | Foodcart | `foodcart/V0` | translate, yaw |
| 40-77 | roof/props kinds | — | skipped (`place` ignores `k>=40`) |

This table is `furniture_to_usd.py`, the export that writes `out/usd/furn`. `tile_to_usd.py` has a second, coarser
furniture path: unless `--no-furniture` is given, it reads the same 20-byte records and writes one class prototype
`/Tile/_Prototypes/P<##>_<Name>` from `FURN_PROTO` (a cube, cylinder or cone; kinds 1-38, and a 0.8 x 1.0 x 0.8 cube
for anything else) plus one PointInstancer `/Tile/Furniture/K<##>_<Name>` per kind, copying the record transform
(`tile_to_usd.py:139-207,1758-1810`). The committed city export passes `--no-furniture`, so those fallback prims are
not in `out/usd/city`; the separate `furn/` layers supply the detailed models instead.

Prototype layer structure: `/Model` (defaultPrim, component) → `/Model/<Variant>` (subcomponent) → one `Mesh` per
material group under the variant with `Looks/`; glTF-derived props are baked to `/Model/V0` with world-space vertices
scaled to the target height and grounded (`furniture_to_usd.py:494-521,606-679`). Tile layer: `/Furniture` →
`/Furniture/Prototypes/<kind>_<variant>` (reference `models/<stem>.usda` at `/Model/<variant>`) and one
`PointInstancer /Furniture/<kind>` with `kindId` and instance ids 1..n (`furniture_to_usd.py:1538-1591`).

### 5.6 Ground sections

| Section | Prim | Material | uv |
|---|---|---|---|
| `asphalt` | `/Tile/Ground/Asphalt` | `G_Asphalt`, asphalt jpg/nrm/rgh, tile 6.25 m | planar `(x+ox)/6.25, -(z+oz)/6.25` |
| `sidewalk` | `/Tile/Ground/Sidewalk` | generated 4x4 flags, 6.096 m | rotated onto MG_A/MG_B |
| `curb` | `/Tile/Ground/Curb` | granite, 2.941 m | planar, near-vertical faces switch to (along-face, height) |
| `paintW` | `/Tile/Ground/PaintWhite` | flat 0.720,0.720,0.700, rough 0.70 | none |
| `paintY` | `/Tile/Ground/PaintYellow` | flat 0.580,0.420,0.060, rough 0.70 | none |
| `grass` | `/Tile/Ground/Grass` | grass jpg/nrm, 4.545 m | planar |
| `terrain` | `/Tile/Ground/Terrain` | grass jpg/nrm, 4.545 m, vertex uv | planar; 2 triangles/cell; no authored normals |

Soups are welded at 1e-4 m; the stored winding is kept because the emitter is +Y up (`tile_to_usd.py:841-895`). A
terrain that is not exactly `(res+1)²` falls back to a flat quad at `min(terrain) − 0.02` and `groundMode` records it
(`tile_to_usd.py:1930-1939`).

## 6. Far ring → USD

| Source | Prim | Rule |
|---|---|---|
| wall quads | `/Far/Walls/W_<bucket>` | one mesh per tint bucket; `u = perimeter/12 m`, `v = y/15.2 m`; walls lowered 0.6 m |
| roof fan | `/Far/Roofs/Roofs` | ear-clipped; +Y winding; flat colour (0.18,0.18,0.19), rough 0.85; lowered 0.6 m |
| `terr` | `/Far/Terrain/Terrain` | 33x33 indexed grid; y = terr − 0.5; 2 triangles/cell |
| water cells | `/Far/Water/Water` | vertices of cells with any corner < 0, flat y = 0; colour (0.04,0.085,0.1), rough 0.05, spec 0.6 |
| building colour | `Wall_<bucket>` | tint bucket 24/10 on sRGB bytes; `lin = (byte/255)²`; texture scale = lin / texture linear mean |
| texture | `textures/far_windows_fw14.png` | copied, asserted ≤1024 px |

Tint buckets follow the same Y/Cb/Cr grid as near buildings (`far_to_usd.py:151-168`). A building whose ring mean lies in
`NEAR_RECT` grown by 64 m is dropped; terrain/water triangles with all three vertices inside the unexpanded rectangle
are dropped; a kept triangle's vertices strictly inside are lowered by 1.0 m (the run reports 0; the 64 m grid aligns
with the rectangle) (`far_to_usd.py:319-337,389-408`). Negative-area rings are reversed. Budget fallbacks drop buildings
under 6 m beyond 4 km only when the estimated soup exceeds 8e6 triangles or a layer exceeds 40 MB; neither fired in the
committed run (`out/usd/far/far.json`: `buildingsDroppedLow: 0`, max layer 14.15 MB).

## 7. Models and prototypes

### 7.1 GLB node → USD prim

| Source GLB element | Static fleet (`glb_to_usd.py`) | Live vehicle (`vehicles_to_usd.py`) | Pedestrian (`peds_to_usd.py`) |
|---|---|---|---|
| scene nodes/meshes | merged per glTF material | bucketed by material class + `_WHEEL`/`_LAMP` | body GLB LOD0/LOD1 opaque + hair |
| frame | length +X, front +X, footprint centre at 0, wheels y=0; rotate Y 90° if source +Z on +X long axis | keeps GLB frame +Z forward, +X left, y=0 | rotated `R_FWD` +90° about Y to front +X |
| root prim | `/Model` | `/Vehicle` | `/Ped` (SkelRoot) |
| geometry prim | `/Model/Geo/<sanitized material>` | `/Vehicle/Body`, `/BodyDetail/*`, `/Glass/*`, `/Lamps/<Role>`, `/Wheels/W_*` | `/Ped/Body`, `/Ped/Hair` |
| materials | `/Model/Materials/<name>` | `/Vehicle/Materials/*` | `/Ped/Looks/mat_L###_c#`, `hair_L###_c#` |
| LOD | LOD0 if ≤150k else LOD1 | same | decimated index-only if >40k |
| uv | glTF v flipped: `v = 1-v` | kept, vertex st | `u -= floor(u)`, `v = 1-v`; UDIM tile is the layer |
| texture | PNG ≤1024 under `models/textures` | PNG ≤1024 under `vehicles/textures` | PNG/JPG ≤1024 under `models/peds/textures` |
| normals | vertex | vertex | vertex |

GLB parsing uses `EXT_meshopt_compression` through the `meshoptimizer` wheel and `KHR_texture_basisu` through
`export/ktx2_to_rgba.mjs` (`glb_to_usd.py:1-35`). Facing is read from `_LAMP` roles 1 head / 4 tail, cross-checked
with `_WHEEL` 1/2 front and 3/4 rear; the chosen rotation and source are recorded in `models.json`
(`glb_to_usd.py:520-607`). If the long horizontal axis is X, no turn is applied; otherwise ±90°/180°.

### 7.2 Material property → UsdPreviewSurface

| glTF property | USD input | Rule |
|---|---|---|
| `baseColorFactor` | `diffuseColor` | constant; paint materials default white so `displayColor` can tint |
| `baseColorTexture` | `UsdUVTexture` rgb → `diffuseColor` | sRGB, repeat, `st` from `UsdPrimvarReader_float2`; alpha → opacity if alphaMode BLEND |
| `metallicFactor` / `roughnessFactor` | `metallic` / `roughness` | clamped 0..1 |
| `metallicRoughnessTexture` | G → roughness, B → metallic | raw, repeat |
| `normalTexture` | `normal` | raw, no scale/bias in static; tile materials use 2/−1 |
| `emissiveFactor` (+ `KHR_materials_emissive_strength`) | `emissiveColor` | lamp class gets (0.02,0.02,0.02) when absent |
| `alphaMode` | `opacity` | glass clamped 0.05..0.30, roughness 0.06, metallic 0; BLEND uses base alpha |
| `KHR_materials_specular` | `useSpecularWorkflow` | 1 if specularFactor < 0.5 |
| `doubleSided` | custom `doubleSided` bool | static fleet; tile meshes set `doubleSided` on leaf/hair only |

Tile and facade materials are built in `usd_tex`: albedo/normal/roughness through `UsdUVTexture` driven by the mesh
`st` primvar (`usd_tex.py:1405-1555`). Roof membranes are final linear albedos
(no wall pow calibration) times one shared weathering detail map, tile 4.55 m (`usd_tex.py:126-138,1555-1562`).
Curtain walls use the specular workflow with the family's F0 and tint (`usd_tex.py:226-233,1498-1553`).

### 7.3 Trees

Source: `furn` kind 1 records, 20 bytes; `p0` census class, `p1` DBH inches, `p2` flags (bit 0 census street tree, bit
1 rear yard, bit 2 planted median). x/z are tile-local, y is the absolute pavement height
(`trees_to_usd.py:1-50,718-750`). Three files in `data/data` and one geometry guard correct the compiled records before
export:

| Fix | Source | Rule |
|---|---|---|
| forestry inventory | `data/data/tree_forestry.json` | match census tree to nearest point ≤0.5 m then ≤5 m; unmatched compiled tree dropped; inventory point with no tree within 3 m and on sidewalk added |
| overlay | `tree_overlay.json` | remove/move/set/add rows matched to the nearest live tree ≤1.5 m |
| species extra | `tree_species_extra.json` | class-0 census tree takes the class within 0.35 m |
| place guard | building solids | a tree inside a solid footprint (outer ring minus courtyards) is dropped |

Allometry (`trees_to_usd.py:369-414`): form from `TREE_FORM_MIX` at the world xz; young form for
a census sapling with DBH ≤4 in; height/spread from DBH (+4 in growth), `TREE_ARCH` A 12.6/10.8, B 10.6/9.2, C 8.0/6.0,
planted-median caps 7.2/4.6 m, rear-yard caps 1.12/1.15; jitter 0.9..1.1; instance scale `(sW, sH·jitter, sW)`.
Prototypes: 21 (bxtrees `w1` LOD; ginkgo from trees25 pool G with atlas cell 7), leaf cards doubleSided with
opacityThreshold 0.5, bark single-sided (`trees_to_usd.py:608-657`). Tile layer: `/Trees/Prototypes/<id>` references
`models/<id>.usda`; `/Trees/<id>` is a PointInstancer with positions/rotations/scales and `prototype`/`count`
customData (`trees_to_usd.py:659-707`). Tallies: 10,376 instances, 254,812 prototype triangles
(`out/usd/trees/trees.json` `totals`).

### 7.4 Walkers (live and static)

| Source | Live layer (`walkers_to_usd.py`) | Static take (`peds_to_usd.py`) |
|---|---|---|
| bodies | 49 rb27 Rocketbox bodies, `walker.pedestrian.0037..0085` | 42 variants used by the recording (CARLA peds24 and Rocketbox) |
| layer root | `/Walker` SkelRoot, `xformOp:scale = (k,k,k)` | `/Ped` SkelRoot, same |
| skeleton | `/Walker/Skeleton`, 66 gen2 joints, bind + rest | `/Ped/Skel` |
| animation | `/Walker/Anim` rest pose only; the live pool overwrites it every tick | `/Ped/Skel/Anim` one walk loop, time-sampled at 30 fps |
| meshes | `/Walker/Body`, `/Walker/Hair` with 4 influences | `/Ped/Body`, `/Ped/Hair`, same |
| textures | atlas slices → PNG ≤1024, per set | same |
| clips | `clips.npz`: 38 walk/idle clips, 5,010 frames at 30 fps, rotations `[F,66,4]`, translations `[F,66,3]`, valid mask, per-body ground offset | per-actor `anim/<variant>__<clip>.usda` + value clips |
| frame | front +X, feet y=0 at rest, metres | front +X, feet y=0 |
| licence | bodies MIT, clips CC BY 4.0 (100STYLE only) | CARLA bodies are included in the static take (MetaHuman terms) |

CARLA variant indices 0000..0036 are substituted at run time by gender/height bucket, `variant % bucket.length`
(`walkers_to_usd.py:700-760`; `walker_pool.py:1-60`). The static take does not substitute: it uses the recording's own
CARLA bodies (`peds_to_usd.py:1-60`).

## 8. Actor records → prims

The core sends the actors already in world metres; the pools turn each record into USD transforms on prims they create
under the scene's `/Sim` root.

```mermaid
sequenceDiagram
  participant Core as core Node process
  participant Host as kit_host.py
  participant Pool as VehiclePool and WalkerPool
  participant Stage as USD stage
  Core->>Host: render.state with the ATRK block, adds and removes
  Host->>Pool: actors.py decodes, ActorDiff
  Pool->>Stage: translate, orient, wheels, lamps, class label
  Core->>Host: render.capture with camera and outputs
  Host->>Stage: camera and output planes
  Host->>Core: render.result with rgb, depth, semantic, instance, labels
```

### 8.1 Vehicle record (52 bytes)

| Field | Live pool (`pools.py`/`writers.py`) | Static `/Sim` (`sim_to_usd.py`) |
|---|---|---|
| `id` | path `/Sim/Vehicles/V<id>[_N]`; `valdrada:key = veh:<kind>:api<id>` (`<1e6`) or `veh:<kind>:<id>`; `semantic:ValdradaKey` | `/Sim/Vehicles/V<id>`; `actorId` |
| `x,y,z` | `xformOp:translate` double3, metres, no offset | `xformOp:translate` time samples, rounded 3 dp |
| `qx,qy,qz,qw` | `xformOp:orient` quatd, no fixed turn | `xformOp:rotateY` = API yaw (deg) |
| `v` | not drawn; label row `speed_mps` | not drawn |
| `spin` | per wheel `xformOp:rotateX` = degrees (absolute, wrapped) | not drawn |
| `steer` | front `W_FL`,`W_FR` `xformOp:rotateY` = degrees | not drawn |
| `bend` | not drawn (articulated bus merged) | not drawn |
| `lamps` | bit 0 head, 1 tail, 2 brake, 3 left, 4 right, 5 siren → per-role `primvars:displayColor` × level | not drawn |
| `flags` | not drawn | not drawn |
| `kind` | per-session kind index → hello name → `out/usd/vehicles/<kind>.usda` | `vehicleKind` |
| add `col` | `Body` constant `primvars:displayColor` (linear) | per-actor paint material; taxi yellow / livery white / recorded |
| add `metal,grime,rough` | `valdrada:metal/grime/rough` floats, **not applied** | not converted |
| add `type` | `vehicle` or `parked`; parked takes pose from the add record | not present |
| add `id` | class label from kind: `car`/`bus`/`truck` | `blueprint`, `kind` |

Wheel naming is measured, not the `_WHEEL` id: front axle `W_FL`/`W_FR`, second `W_RL`/`W_RR`, third `W_RL2`/`W_RR2`;
side from the x sign (`vehicles_to_usd.py:568-612`). Xform op order is translate → rotateY (steer) → rotateX (spin), so
spin happens in the steered frame. Lamp roles and defaults: `Head 1.0,0.97,0.90` at 7/6; `Tail 0.55,0.02,0.02` at 1.6/6
or brake 1.0; blinkers `1.0,0.45,0.0`; `Reverse`; `SirenRed/Blue` at 9/6; `Other`
(`vehicles_to_usd.py:48-58`). The live writer scales the prototype's own lamp colour, and the prototype's Lamp material
reads `displayColor` as emissive (`writers.py:45-84,368-380`).

### 8.2 Walker record (44 bytes)

| Field | Live pool | Static `/Sim` |
|---|---|---|
| `id` | `/Sim/Walkers/W<id>[_N]`; `valdrada:key = ped:api<id>` or `ped:<id>`; pedestrian class label | `/Sim/Pedestrians/P<id>`; `actorId` |
| `x,y,z` | root translate (feet) | `xformOp:translate` samples |
| `yaw` | root orient `R_y(yaw − 90°)` | `xformOp:rotateY` = yaw |
| `v` | clip rate `clamp(v/(clip.speed·gait),0.5,2.3)` | walk/idle state hysteresis (0.30/0.15 m/s, 2 ticks) |
| `phase` | seeds the clip clock: `(phase·13.7 % 1)·frames` | clip phase and start |
| `hz` | not used | not used |
| `sxz`,`sy` | capsule stand-in scale only; a Rocketbox body gets a uniform `K` from its height, clamped 0.7..1.1 | not present |
| `amp` | walk if >0.5; blend weight to idle; 0..1 from byte/255 | speed from `v` |
| `pose` | not used (no seated pose) | not used |
| `pace` | walk clock × `pace/10000` | playback rate integration |
| add `variant` | body pick; CARLA substitution or procedural hash | blueprint → variant |
| `blueprint` | n/a | `blueprint`, `pedVariant`, `pedBody`, `pedHeight`, `walkClip`, `idleClip` |

Static walkers keep `Body`, a reference to `/Sim/Prototypes`-style `../models/peds/<variant>.usda`; its `Anim` prim gets
`Usd.ClipsAPI` value clips for walk and idle, with `clipActive` and `clipTimes` from the recorded speed
(`peds_to_usd.py:770-783`; `sim_to_usd.py:430-452`).

### 8.3 Signal state

One byte per signalised junction, in the order of the `signals` list the core last sent in `render.state`
(`StateEvent.signals`). Bits 0-1 are the north-south axis, bits 2-3 east-west; 0 red, 1 amber, 2 green
(`actors.py:69-77`). The static exporter adds one sphere per axis; the live renderer decodes the byte but draws no
signal state (§11).

| Code | Name | Live decode | Static USD colour | Static token |
|---:|---|---|---|---|
| 0 | red | `red` | (0.82, 0.02, 0.02) | `"red"` |
| 1 | amber (API spells it "yellow") | `amber` | (0.85, 0.42, 0.01) | `"amber"` |
| 2 | green | `green` | (0.03, 0.62, 0.10) | `"green"` |

Static placement: junction API xy → shared `(x, z, −y)`; axis 0 (north-south) gets `(jx−2, jy+4, jz−2)`, axis 1
(east-west) `(jx+2, jy+4, jz+2)`; sphere radius 0.32; `displayColor` and `state` sampled every tick
(`sim_to_usd.py:556-590,453-466`). Live: `FrameBlock.signal_bytes` and `ActorTable.signal_states()` exist
(`actors.py:149-150,269-281`) but no pool creates signal prims.

### 8.4 Add/remove and recycling

| Event | Live effect |
|---|---|
| `actors.add` vehicle/parked | create or reuse a `(kind, paint)` freelist slot; bind prototype; author the class label before first composition; paint |
| `actors.add` walker | body/variant pick; create or reuse a body freelist slot; author identity |
| `actors.remove` | `UsdGeom.Imageable.MakeInvisible` (not deactivate) and return the path to the freelist |
| pose moved < 1 mm / 0.01° | pose write skipped; parked/cued vehicles cost nothing |
| path taken | `V<id>_2`, `V<id>_3` / `W<id>_2`, … |
| prim reuse | `create_vehicle` clears the per-prim writer cache; old paint fields are removed or overwritten |

## 9. Stage, layers and names

| Layer / prim | Type | Content |
|---|---|---|
| `out/usd/scene.usda` | stage | `/World` → `city/city.usda`; `/Sim` → `sim/sim.usda`; `/Cam`; `/Sun`; `/Sky`; trees/furniture overrides; far |
| `/World/Tiles/T<tx>_n<tz>` | Xform | one translate `(originX,0,originZ)`; payload `./<key>.usda`; customData |
| `/World/Tiles/T*/Trees` | over | reference `./trees/<key>.usda`, inherits the tile origin |
| `/World/Tiles/T*/Furniture` | over | reference `./furn/<key>.usda`, inherits the tile origin |
| `/World/Far/F<key>` | Xform | translate to the far origin; reference `./far/<file>.usda` |
| `/Sim/Vehicles/V<id>` | Xform | live pooled vehicle or recorded proxy |
| `/Sim/Walkers/W<id>` | SkelRoot (composed) | live pooled walker |
| `/Sim/Pedestrians/P<id>` | Xform | recorded walker |
| `/Sim/Signals/S###` | Sphere | recorded signal proxy |
| `/Sim/Prototypes/Vehicle_<kind>` | Xform | invisible prototype reference |
| `/Sim/Materials/Paint_<hash>` | Material | per-colour paint |
| `/Cam`, `/Sun`, `/Sky` | Camera, DistantLight, DomeLight | 18 mm, clip 0.5..20,000; sun 3.0/8.3/1.2, rotate (−50,30,0); dome 600 |
| `/Env` | DomeLight | created by `scene.py` at start-up with the sky EXR, intensity 1500 |

| Naming pattern | Example | Source of the name |
|---|---|---|
| `/World/Tiles/T<tx>_n<tz>` | `T2_n6` for key `2_-6` | negative component prefixed `n` (`city_to_usd.py:44-50`) |
| `/Tile/Buildings/B####` | `B0007` | record index, 4 digits |
| `/Tile/Buildings/B####_Store` | `B0007_Store` | storefront band |
| `/Tile/Buildings/Roof_<membrane>` | `Roof_gravel` | membrane key, one per tile |
| `/Tile/Roads/R####` | `R0004` | record index |
| `/Tile/Ground/<Label>` | `Asphalt`, `PaintYellow` | section → label (`tile_to_usd.py:93-100`) |
| `/Tile/Furniture/<kind>` and `K##_<Name>` | `K02_LampCobra` | kind name table |
| `/Tile/Furniture/Prototypes/<kind>_<variant>` | `LampCobra_V0` | kind + variant |
| `/Tile/RoofClutter/I_<Class>` | `I_Tank` | prototype class |
| `/Tile/_Prototypes/P<##>_<Name>` | `P02_LampCobra` | furniture kind |
| `/Tile/_Prototypes/P_<Class>` | `P_Tank` | rooftop class |
| `/Tile/Looks/{C_,W_,S_,R_,G_}<...>` | `W_redbrick_...` | colour / wall / store / roof / ground material |
| `/Trees/<proto>` and `/Trees/Prototypes/<proto>` | `H_m` | tree prototype id |
| `/Furniture/<Kind>` and `/Furniture/Prototypes/<kind>_<variant>` | `SignalMast_Head` | furniture |
| `/Far/{Walls, Roofs, Terrain, Water}/...` | `Walls/W_y...` | far group |
| `/Model/Geo/<material>`, `/Model/Materials/<material>` | `Geo/paint_MI...` | sanitized glTF material |
| `/Vehicle/{Body,BodyDetail,Glass,Lamps,Wheels}` | `/Vehicle/Wheels/W_FL` | live vehicle prototype |
| `/Ped/{Skel,Body,Hair}` and `/Ped/Looks/...` | `mat_L001_c0` | static pedestrian |
| `/Walker/{Skeleton,Anim,Body,Hair}` | `/Walker/Anim` | live walker |
| `/Sim/Vehicles/V<id>` / `/Sim/Walkers/W<id>` | `V540`, `W1000412` | actor id |

## 10. Environment, lights and labels

### 10.1 Static stage lights

| Item | Value | Code |
|---|---|---|
| `/Cam` | 18 mm focal, clip 0.5..20,000 m, look-at (960,140,−2780)→(1100,5,−2950) | `compose_scene.py:51-53` |
| `/Sun` | DistantLight, intensity 3.0, exposure 8.3, angle 1.2°, rotateXYZ(−50,30,0) | `compose_scene.py:54-55` |
| `/Sky` | DomeLight intensity 600; Kit's RTX renderer ignores this prim | `compose_scene.py:56` |
| sky EXR | 2048x1024, values clamped to 20; four files: `partly_cloudy`, `golden`, `dusk`, `night_glow`, each with an azimuth sidecar | `hdr_to_exr.py:1-30`; `sky_presets.py:1-20` |
| Kit `/Env` | DomeLight intensity 1500, color (1.0,0.93,0.82), texture latlong | `scene.py:550-575` |
| Kit sun | same values as `/Sun`, color (1.0,0.92,0.80) | `scene.py:574-583` |
| RTX | ACES tonemap (`/rtx/post/tonemap/op=6`), AO on 150 m, fog off | `scene.py:584-592` |
| AA / DLSS | `/rtx/post/aa/op` = 2 (fxaa) and `/rtx/post/dlss/execMode` = 0 by default | `kit_host.py:164-171,866-870` |

`scene.py` creates `/Env` and the sun when the host starts. `env.py` applies `time_of_day`, `night` and a take's
`sun`/`film` from each `render.state` when they change, so the `/Sun` and `/Sky` values in `scene.usda` are overridden
by the first state that changes them; a run started with `--no-env` keeps them for the whole run.

### 10.2 Environment fields

| Field | Source | Live renderer | Static export |
|---|---|---|---|
| `time_of_day` | `render.state.env` | `env.PRESETS` repositions the sun, swaps one of four clamped EXRs and sets the base EV (`env.py`) | fixed sun, no time change |
| `night` | `env.night` 0..1 | window emissive scale, up to 64 street-lamp `SphereLight`s and 12 vehicle-beam `DiskLight`s (`night.py`) | overlay layer `out/usd/night/block_night.usda`, not part of the base tiles |
| `rain` | `env.rain` | parsed and recorded, not drawn | not converted |
| `clock` | `env.clock` | stored, ignored | not converted |
| `sun` object | recorded take env | direction, intensity (×136 to Kit lux) and colour; the direction is kept when omitted (`env.py` `SUN_SCALE`) | not converted (fixed `/Sun`) |
| `film`/`aerial`/`fog`/`atmosphere` | take env | `film.Expo` sets the base EV; the other film keys drive `/rtx/post/colorcorr`, vignette and grain; `fog`/`aerial`/`atmosphere` drive `/rtx/fog`; `skylight_realtime` is equivalent or unsupported (`env.py`) | not converted |
| `exposure` | capture request | per group by `ExposureController`: auto or manual, compensation, global tonemap write (`env.py:906`) | n/a |
| `view` camera | hello `view` block | logged on hello, not applied; captures use their own camera (`kit_host.py:304,334`) | `/Cam` only |

### 10.3 Semantic labels

`label_semantics.py` reads the 37-row class table in `renderer/semantic_classes.json` (id, name, rgb,
isthing) — the same file `core/api/session.mjs` reads for `map.get_semantic_classes` and the `render.hello` class
list. It writes one `SemanticsAPI:Semantics` instance with `semanticType="class"` and `semanticData="<name>"` on each
prim of the four zone layers (`label_semantics.py:1-30`). Roofs also get `SemanticsAPI:Roof` with
`semanticType="roof"` and data `rooftop`/`rooftop_equipment` (`label_semantics.py:195-208`). usd-core has no Semantics
schema, so the `apiSchemas` list op is authored directly.

| Zone | Prim | Class |
|---|---|---|
| city | `B####`, `B####_Store`, `Roof_*` | `building` |
| city | `Roads/R####`, `Ground/Asphalt` | `road` |
| city | `Ground/Sidewalk`, `Curb` | `sidewalk`, `curb` |
| city | `Ground/PaintWhite`, `PaintYellow` | `road_marking`, `lane_marking_yellow` |
| city | `Ground/Grass`, `Terrain` | `grass`, `terrain` |
| city | `RoofClutter/I_*` + prototypes | `roof_structure` (+ roof instance) |
| trees | `/Trees/<proto>` + `/Trees/Prototypes/*` | `vegetation` |
| furn | per kind | `traffic_signal`, `pedestrian_signal`, `street_sign`, `street_light`, `hydrant`, `bus_shelter`, `subway_entrance`, `scaffold`, `building_appurtenance`, `street_furniture` |
| far | `Walls/*`, `Roofs/*` / `Terrain/*` / `Water/*` | `building` / `terrain` / `water` |

Carrier counts in the composed 24-tile stage (current files): 18,796 labelled prims and 118,978 PointInstancer
instances, 137,774 uid demands; `roof_structure` alone is 90,406, so the renderer releases it (→47,368), then the
ground classes (→45,845) in the session layer (`docs/reports/usd_census.md` §3-6; `scene.py:407-497`). The exported files keep their
labels. The actor pools add one `SemanticsAPI:Semantics` per root plus a second `SemanticsAPI:ValdradaKey` carrying the
stable key (`pools.py:495-513`; `walker_pool.py:490-510`).

## 11. What is not converted

| Source | Status | Reason / effect |
|---|---|---|
| tile sections `paintG`, `grassU`, `path`, `brick`, `gutter`, `busred`, `warn`, `warnIron` | **not converted** | not among the ground sections the exporter converts; reported in `skippedSections` (`tile_to_usd.py:1966-1982`) |
| building `lit` byte | dropped | no lit-window emission in UsdPreviewSurface |
| flags `WATERTOWER=1` | dropped | tank comes from `roofKind` bit 5 / the pre-war plumbing rule, not this bit |
| flags `FIRE_ESCAPE=4` | dropped | fire escapes come from furniture kind 21 records |
| flags `SETBACKS=16`, `GABLE=128` | dropped | no setback/gable geometry in the tile writer |
| flags `LANDMARK=32`, `STOOP=64` | id only / other records | `landmarkId` attribute; stoops are furniture kind 20 |
| road `park`, `speed`, `mouthA/B` | dropped | not part of the scene layout |
| courtyards | simplified | cut through roof and floor, no rooftop plant, no inner parapet skin |
| windows | baked | normal-mapped reveal only; no parallax interior, no lit emission; 14 m grime compressed to 2 floors |
| furniture kinds 18, 19, 27-32, 35 | **not placed** | prototype or record exists but `place()` has no branch; 35 has a prototype |
| furniture kinds 22-25 and 40-77 | ignored by `furniture_to_usd.py` | `tile_to_usd.py`'s fallback would draw a generic prototype; the detailed furniture export and the committed city do not. Clutter comes from building records |
| far roads, water polygons | absent | the far file holds walls, roofs, terrain height and water cells only |
| far per-building attributes | absent | the far format keeps triangles only |
| trees conifer form, wind, `?bxtrees=0` LODs | not converted | only the 21 prototype set, `w1` LOD, static |
| static fleet wheel spin/steer, clearcoat, dirt, snow, lamp masks, runtime liveries | **not converted** | UsdPreviewSurface + time samples only (`sim_to_usd.py:1-60`) |
| static walker seated poses | not used | `pose` byte ignored |
| live vehicle `bend` | not drawn | articulated bus stays merged; turntable pivot is only in the manifest |
| live vehicle `metal`/`grime`/`rough` | stored, not applied | one constant `displayColor` cannot express them; `valdrada:*` floats wait for a per-slot material |
| live livery kinds | paint white, livery material bound when present | the prototype keeps the baked livery material unbound as `paint.liveryMaterial`; `_bind_paint_material` binds it when the add colour is white (`pools.py:642-660`) |
| live trains | **drawn, rigid** | `TrainPool` (`trains.py`) draws each 72-byte record as the kind's model or a 15.5 x 2.6 x 3.6 m box under `/Sim/Trains`; no doors, bogies or signs, and no class or instance id (class 0 in the semantic plane, as Unreal leaves them) |
| live signal state | **not drawn** | bytes decode; no signal prims |
| live environment | **applied** | four presets, sun/moon, domes, exposure and night emission; rain and the env clock are not applied |
| native USD instancing | none | `instanceable=False` on pooled prims; PointInstancer prototypes only |

## 12. Measured output (current files)

| Directory | Files | USD layers | Bytes | Prims / instances | Triangles |
|---|---:|---:|---:|---|---:|
| `city/` | 25 | 25 | 270,947,704 | 38,436 prims; 157 rooftop PIs, 90,092 instances | 2,234,242 |
| `trees/` | 66 | 45 | 46,249,596 | 6,028 prims; 460 PIs, 10,376 instances | 5,584,562 |
| `furn/` | 57 | 50 | 4,899,996 | 10,371 prims; 389 PIs, 18,510 instances | 369,094 |
| `far/` | 47 | 45 | 189,541,794 | 37,045 prims; 7,397 meshes | 1,844,968 |
| `sim/` | 2 | 1 | 20,727,165 | recorded take, 0..1199 | — |
| `models/` | 567 | 144 | 404,117,030 | 17 fleet + 42 peds + 84 clips + 1 manifest | 798,507 fleet |
| `vehicles/` | 182 | 33 | 237,309,080 | 33 kinds, 147 PNGs | 1,587,891 |
| `walkers/` | 378 | 49 | 303,216,821 | 49 bodies, 38 clips | 1,468,059 |
| `textures/` | 477 | 0 | 81,111,589 | shared images | — |
| `sky/` | 8 | 0 | 17,430,296 | 4 EXRs + 4 azimuth sidecars | — |
| `night/` | 110 | 2 | 6,426,568 | `block_night.usda`, block wrapper, emissive atlases | — |
| `preview/` | 4 | 0 | 2,868,924 | previews | — |
| `scene.usda` | 1 | 1 | 18,401 | 99,008 prims when loaded | 16,461,032 |

Counts and triangles are sums over a directory's own layers, so a referenced prototype subtree appears once per
referencing tile; the `city/` row excludes the empty `city.usda` master. `scene.usda` is the composed count.

The composed stage census (`docs/reports/usd_census.md`) gives 99,008 prims, 20,875 meshes, 16.46M triangles, 1,006
PointInstancers and 118,978 instances. The direct directory counts above are per-layer sums: they exclude the master's
own prims and the tree/furniture overlays that composition adds to tile prims, so they are lower than the composed
numbers. The composed stage is the one the renderer opens.

![Omniverse capture of the avenue looking north](/img/conv/tables-omni-street.jpg)

*An Omniverse capture of the avenue looking north: brick facades, tree line, a taxi and signal masts, drawn from the
layers in the table above (1000 px; the producing run is not recorded).*

## 13. Where the facts come from

| Question | Read |
|---|---|
| tile header/sections | `export/tile_to_usd.py:197-211`; `trees_to_usd.py:136-152`; `furniture_to_usd.py:1335-1348` |
| building mapping | `tile_to_usd.py:1174-1634` |
| colour chain | `tile_to_usd.py:410-572` |
| roof rules | `tile_to_usd.py:590-660,1210-1395` |
| clutter | `tile_to_usd.py:965-1067,1635-1705` |
| roads | `tile_to_usd.py:1707-1780` |
| ground | `tile_to_usd.py:803-895,1880-1925`; `usd_tex.py:96-125` |
| facade atlas/materials | `usd_tex.py:560-660,1405-1562` |
| city master | `city_to_usd.py:40-110` |
| compose | `compose_scene.py:1-58` |
| far | `far_to_usd.py:61-146,236-480` |
| trees | `trees_to_usd.py:78-124,273-414,608-707,718-790` |
| furniture | `furniture_to_usd.py:61-80,1277-1338,1460-1591` |
| static fleet | `glb_to_usd.py:500-707` |
| live vehicles | `vehicles_to_usd.py:427-700`; `pools.py:380-537`; `writers.py:154-383` |
| static walkers | `peds_to_usd.py:578-783,804-862` |
| live walkers | `walkers_to_usd.py:247-360,456-674`; `walker_pool.py:398-860` |
| ATRK decode | `actors.py:30-281` |
| labels | `label_semantics.py:56-350`; `scene.py:217-497` |
| capture | `capture.py:30-280`; `labels.py:302-360` |
| full city | `city_full_to_usd.py:1-60,1040-1075`; `out/usd_full/districts.json` |
| night emission | `night_windows.py:1-45,676-712`; `night.py:27-28` |

::: warning Unverified or unknown
- Per-exporter wall times for trees, furniture and walkers are not recorded; only the near-block ~12 min and the
  vehicle exporter's 121 s are documented.
- The current composed stage may lag a later rerun of `vehicles/` or `walkers/`; counts in §12 that differ from
  `docs/reports/usd_census.md` are direct file counts, not a Kit measurement.
:::
