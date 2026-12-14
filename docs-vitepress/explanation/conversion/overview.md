---
title: "Conversion: from Valdrada to USD — overview"
kind: explanation
---

# From compiled tiles to OpenUSD

The Omniverse renderer draws an OpenUSD stage. The scripts in `tools/usd/` build that stage once, offline, from the data the core already uses: the 512 m tile files `data/tiles/t_<tx>_<tz>.bin`, the vehicle and walker models in `data/models/`, and the photographs in `data/textures/`. At run time the renderer opens the stage, adds a few session-only changes, and writes actor poses onto it every tick. The other pages in this section take one subject each; [Conversion tables](/reference/conversion-tables) lists every field mapping.

## Offline: sources to `out/usd/`

```mermaid
flowchart LR
  T["data/tiles/t_tx_tz.bin<br/>CTL1, 512 m"] --> CITY["city_to_usd.py<br/>city/ and 24 tile layers"]
  T --> TF["trees_to_usd.py<br/>furniture_to_usd.py"]
  T --> FAR["far_to_usd.py<br/>far/"]
  M["data/models<br/>fleet24, peds24"] --> VEH["vehicles_to_usd.py<br/>walkers_to_usd.py"]
  CITY --> LAB["label_semantics.py<br/>tags layers in place"]
  TF --> LAB
  FAR --> LAB
  LAB --> COMP["compose_scene.py"]
  REC["running core, read through the API<br/>or sim_recording.npz"] --> SIM["sim_to_usd.py, glb_to_usd.py<br/>sim/, models/"]
  SIM --> COMP
  COMP --> SCENE["out/usd/scene.usda"]
  VEH --> POOLS["out/usd/vehicles, walkers<br/>read by the live pools"]
```

| Stage | Script | Output | Size on disk |
|---|---|---|---|
| sky | `hdr_to_exr.py` | `sky/partly_cloudy_clamped.exr` (plus the other presets `sky_presets.py` writes) | 17 MB for `sky/` |
| near tiles | `city_to_usd.py` | `city/city.usda` and 24 tile layers | 259 MB |
| trees, furniture | `trees_to_usd.py`, `furniture_to_usd.py` | `trees/`, `furn/` | 45 MB, 4.8 MB |
| far skyline | `far_to_usd.py --radius-m 8000` | `far/` and `far.json` | 181 MB |
| labels | `label_semantics.py` | semantic attributes in the layers above | edits in place |
| recorded take | `sim_to_usd.py`, `glb_to_usd.py` | `sim/`, `models/` | 20 MB, 387 MB |
| live prototypes | `vehicles_to_usd.py`, `walkers_to_usd.py` | `vehicles/`, `walkers/` | 227 MB, 290 MB |
| compose | `compose_scene.py` | `scene.usda`, which references the layers above | 1.5 GB for all of `out/usd/` |

Sizes are `du` on this repository's `out/usd/`. The full export takes about 15 minutes on a CPU-only machine (the near-tile step about 12 minutes; the figure is from [Run the Omniverse renderer](/how-to/run-omniverse-renderer)). It needs no Kit, GPU or Docker. Run the labeller after the layers it labels and `compose_scene.py` after all of them; otherwise the order is free. Only 24 of the 25 positions in the 5 × 5 block exist: tile `0_-8` is not in `data/tiles/manifest.json`, and `city_to_usd.py` records it as missing.

The composed stage has 99,008 prims, 20,875 meshes, 16,461,032 triangles, 1,006 PointInstancers holding 118,978 instances, 17,124 materials and 55,601 shaders (`tools/usd/omniverse/usd_census.md`, produced by `usd_census.py` with plain `usd-core`). Tile layers hold 2,234,242 of the triangles; the rest are the far ring, trees, furniture and the recorded take.

![Aerial view of the exported block in Kit](/img/conv/overview-omni-aerial.jpg)

*The exported 24-tile block seen from above in a Kit capture (the avenue, its crosswalks, the park edge). Roofs look empty in this capture; the tile layers have a `RoofClutter` group for rooftop units ([tile translation](/explanation/conversion/tiles)).*

## Runtime: what is written when

```mermaid
flowchart LR
  DISK["out/usd/scene.usda<br/>read-only"] --> OPEN["scene.py open_stage"]
  OPEN --> SESS["session layer in memory"]
  SESS --> A["release /Sim recording"]
  SESS --> B["release labels over the uid limit"]
  SESS --> C["create /Env dome, sun, RTX settings"]
  STATE["render.state each tick"] --> POOLS["pools.py, walker_pool.py"]
  POOLS --> WRITE["writers.py: translate, orient, wheels, lamps<br/>walker_writers.py: walker joints"]
  SESS --> WRITE
```

The exported files are never rewritten while the renderer runs. After `scene.py` opens the stage and waits for Kit's file loader to go idle, it makes these changes in the in-memory session layer:

- **Release the recorded take.** `scene.usda` references `sim/sim.usda` on `/Sim`: a recorded 60 s run with per-frame time samples. The live pools draw their own bodies into `/Sim/Vehicles` and `/Sim/Walkers`, so `release_recorded_sim()` authors an explicit empty `references` list on `/Sim`. The recording leaves the composition and `/Sim` stays an empty Xform.
- **Release labels the uid table cannot hold.** SyntheticData numbers semantic instances in a `uint16` table that stops at 65,533. The exported stage needs 137,774 uids (18,796 labelled prims plus 118,978 PointInstancer instances). Releasing `roof_structure` gives 47,368; releasing the ground meshes the core re-classes (see [Ground truth](/explanation/ground-truth)) gives 45,845.
- **Create the look.** Kit ignores the `usd-core` dome light, so `setup_look()` creates an `/Env` dome with the sky EXR and sets the `/Sun` and RTX settings. Anti-aliasing defaults to FXAA (`--aa`), DLSS to off.
- **Write the actors.** `pools.py` creates one Xform per pooled vehicle and `walker_pool.py` one SkelRoot per pooled walker. Every `render.state` sets translate and orient, wheel spin and steer, lamp colours and walker joints. A removed actor is hidden and its prim goes back to a free list.

Re-running an exporter changes the stage files only. Labels and the `/Sim` override are read when the stage opens, so restart the renderer after an export.

## What the conversion keeps

| Kept | How |
|---|---|
| Building footprint, height, base, floor count | wall meshes |
| Road centreline and width | a ribbon mesh per road |
| The class of each prim | `label_semantics.py` |
| Appearance, approximated | `UsdPreviewSurface` materials: a generated facade atlas for walls (wall family, palette, storefront band), planar tiled maps for ground and roofs, flat colours for lane paint |
| Rooftop units | PointInstancers |

Limits that shape what you see:

| Limit | Detail |
|---|---|
| One block by default | The default stage is the 24 near tiles plus the far ring; a camera outside sees only the far skyline. `city_full_to_usd.py` exports the whole city to `out/usd_full/` (3,532 near tiles, 261 far tiles, 4,176 far cells of 512 m, class-only labels on static scenery, about 10 GB) and `run_omniverse.py --stream` loads it as payloads ([How the whole city loads in Omniverse](/explanation/omniverse-streaming)). |
| Signals | The recorded take draws one sphere per signalised junction and axis, from the core's phase clock. The live renderer decodes the signal bytes in `render.state` but draws no lenses. |
| Instance ids | A label on a PointInstancer labels its prototype and all instances together, so trees and hydrants have no per-object instance id. Road users are per-actor prims, so they do. |
| Environment | `env.py` applies the core's four presets (`day`, `golden`, `dusk`, `night`): sun position, one of four sky EXRs, exposure, and from `env.night` the lit windows, 64 street lamps and 12 vehicle beams (`night.py`). Rain is parsed and not drawn. In the whole-city export each tile payload also has a `_night` variant with emission baked in, swapped in when the weather turns to night. |

## How a conversion is checked

| Script | What it reports |
|---|---|
| `city_to_usd.py` | what it read and wrote or dropped, a line per tile |
| `far_to_usd.py` | the same, and writes `far.json` |
| `sim_to_usd.py` | its counts |
| `usd_census.py` | opens `out/usd/scene.usda` with plain `usd-core` and recounts prims by type, mesh points, faces and triangles, PointInstancer instances, materials, shaders, semantic instances per class and per layer, and the uid demand, with descendant counts per tile prim |

Counts that must match:

| Input | Number |
|---|---|
| `data/tiles/t_2_-6.bin` | 1,551,624 bytes; the census counts 2,485 descendants under `T2_n6` |
| far tile `2_2` in `far.json` | 5,606 buildings kept of 5,606 in the file, 221 meshes, 76,452 triangles |

A dropped section, a duplicated placement or a skipped building moves one of those numbers. A count does not show a wrong texture, a mirrored UV or a missing normal; the subject pages record those losses.

## Subject pages

- [Coordinate frames and units](/explanation/conversion/coordinate-frames): the axis permutation, tile indexing, winding and UV signs.
- [Tile translation](/explanation/conversion/tiles): the CTL1 container and how each record becomes geometry.
- [Asset translation](/explanation/conversion/assets): vehicle and walker models, textures, prototype layers.
- [Traffic signals](/explanation/conversion/traffic-signals), [Actors](/explanation/conversion/actors), [Environment, materials and labels](/explanation/conversion/environment-and-labels).
- [Conversion tables](/reference/conversion-tables) and [USD scene layout](/reference/usd-scene-layout): field, prim and class mappings.
