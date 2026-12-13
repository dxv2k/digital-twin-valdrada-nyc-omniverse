---
title: How to get the whole-city USD export
kind: how-to
---

# How to get the whole-city USD export

Goal: the OpenUSD export of all 3,532 near tiles and 261 far tiles on your machine, or just one district of it, verified
against a manifest, and a first look at it in Isaac Sim. The set is **public**, **10.1 GB** (31,068 files, 10,136,199,152
bytes) and lives on Hugging Face only, as `visionq-anon-2026/valdrada-nyc-usd-full`; the Google Drive folder holds the
24-tile block zip, not this set. For the block (1.49 GB, the default and the verified scene of the renderer) see [Get the
prebuilt USD assets](/how-to/get-the-usd-assets).

## Who needs this

- You want to look at, or render, a part of the city outside the Harlem block: pick the district that holds it and fetch
  only that (about 0.2 to 0.6 GB).
- You want the whole city on disk, for the master stage or for the [streaming renderer](#streaming-renderer).
- You do **not** need it for the browser client, the core or the Python API on their own, nor for the default Omniverse
  renderer run, which opens the block.

## What is in it

Sizes are from `MANIFEST.json` (MB = 10^6 bytes).

| Folder | Files | Size | Contents |
|---|---:|---:|---|
| top level | 5 | 3.6 MB | `scene_full.usda` and `scene_full_night.usda` (the master stages), `districts.json`, `far_cells.json`, `README.md` (the dataset card) |
| `LICENSES/` | 3 | 31.8 KB | the attributions and licence texts that travel with the files |
| `districts/` | 298 | 4.9 MB | 149 district stages of 10 to 36 tiles, each in a day and a `_night` version |
| `tiles/` | 7,064 | 2.9 MB | one small stage per near tile (day and `_night`) that composes its layers |
| `city/` | 3,532 | 8.3 GB | per tile: buildings, roads, ground |
| `trees/` | 3,573 | 111.5 MB | per tile: tree instancers; the shared tree models and textures |
| `furn/` | 3,565 | 68.4 MB | per tile: street-furniture instancers |
| `far/` | 262 | 551.3 MB | the 261 far skyline tiles of 2,048 m |
| `night/` | 7,236 | 78.1 MB | the night overlay: emissive windows, lamps, textures |
| `meta/` | 3,793 | 5.3 MB | per-tile building metadata |
| `textures/`, `sky/` | 808 | 141.5 MB | shared tile textures and the sky EXRs |
| `models/`, `vehicles/`, `walkers/`, `sim/` | 929 | 867.7 MB | vehicle and pedestrian layers and the recorded traffic take, shared by all tiles |

Every near tile is one payload at its world origin (city, trees and furniture, plus a `_night` variant), and every far
tile is one payload; `far_cells.json` maps each of the 4,176 cells of 512 m that the far tiles are split into to its
far tile, so a far cell can be hidden while its near tile is loaded. The layout, the label limits (class-only labels, 65,533 uids per
stage) and the exporter are in [Export the city to USD](/how-to/export-usd#_9-export-the-whole-city-optional).
`districts.json` lists each district's tiles, bounds in metres and lat/lon, building count and stage paths. Borough and
area names are assigned from each district's centre to the nearest anchor, so they are approximate.

## Fetch one district

List the districts (it downloads `MANIFEST.json` and `districts.json`, 4.6 MB, and nothing else):

```bash
uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full --list-districts
```

```text
district           tiles buildings  area
bronx_001             35      3735  bronx
...
manhattan_005         17      4793  Harlem
manhattan_010         20      2930  Midtown / Times Square
...
```

Then fetch one (names may be comma-separated):

```bash
uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full --district manhattan_010
```

This downloads into `out/usd_full/` exactly what that stage needs: the stage `districts/manhattan_010.usda`, the tile
stages it names, the `city/`, `trees/`, `furn/` layers of those tiles, the far tiles it names, the shared texture and
tree/furniture model folders, `LICENSES/` and the two index files. It does that by reading the stage's `@path@` references
layer by layer, so a district that includes the recorded traffic (`/Sim`, for example `manhattan_005`) also pulls `sim/` and
the models it references. `--night` takes the `_night` stage and its night layers instead. The download is resumable (run
the same command again), and ends with the check of the next section:

```text
/path/to/valdrada/out/usd_full: 973/973 files, 234,993,889/234,993,889 bytes (sizes checked): OK
```

| District | Files | Size |
|---|---:|---:|
| `manhattan_010` (20 tiles) | 973 | 235.0 MB |
| `manhattan_010 --night` | 1,185 | 237.8 MB |
| `manhattan_005` (Harlem, 17 tiles, with `/Sim`) | 1,332 | 582.4 MB |
| `staten_island_028` (19 tiles) | 966 | 220.5 MB |

A second district reuses the shared files, so only its own tiles are fetched.

## Fetch everything

```bash
uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full          # 10.1 GB, resumable
uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full --only districts,tiles   # stages only, 11.5 MB
```

An anonymous download needs no account. A Hugging Face token (`HF_TOKEN` or `hf auth login`) is optional; the tool has no
token argument. `--revision TAG` pins a revision, `--dest DIR` picks another folder. Without the `huggingface_hub` module
the tool uses the `hf` command if it is on your `PATH`.

## Verify

The fetch ends with a check. To repeat it later, offline:

```bash
python3 tools/usd/fetch_usd.py --set full --check                          # whole set, sizes and counts
python3 tools/usd/fetch_usd.py --set full --check --deep                   # also sha256, reads all 10.1 GB
python3 tools/usd/fetch_usd.py --set full --check --district manhattan_010 # one district's files, offline
```

A good run of the first ends with this line and exit code 0:

```text
/path/to/valdrada/out/usd_full: 31068/31068 files, 10,136,199,152/10,136,199,152 bytes (sizes checked): OK
```

It fails, listing the paths, if `scene_full.usda` (the entry stage) is missing or a listed file is missing, has another
size or (with `--deep`) another hash. The check skips what the manifest leaves out: logs, progress files, lock files and
the CARLA walkers (see the [licence note](#licence-note)). `--check --district` resolves the district's files from the
stage on disk, so it needs the stage and the tile stages to be there.

## Open a district in Isaac Sim

A district stage is small enough for Kit's 65,533-label limit by design, so it opens normally with every payload loaded.
With the container of [Open the city in the Omniverse GUI](/how-to/open-in-omniverse-gui) built:

```bash
bash tools/usd/omniverse/docker/run.sh out/usd_full/districts/manhattan_010.usda
```

The first frame takes the cold-cache minutes that page describes. The night stage is
`districts/manhattan_010_night.usda`. This page has not measured how long a district takes to open or how it runs; the
GUI page's timings are for the 24-tile block.

To open the master `scene_full.usda` (all 3,532 tiles) the payloads must stay unloaded, then you load the tiles you want:

```python
import omni.usd
omni.usd.get_context().open_stage("out/usd_full/scene_full.usda", omni.usd.UsdContextInitialLoadSet.LOAD_NONE)
# plain pxr: Usd.Stage.Open(path, Usd.Stage.LoadNone), then stage.Load("/World/Tiles/Tn1_1")
```

Loading everything at once is not meant to work: that is why the districts exist and why the streaming renderer keeps a
ring. A tile prim is named `T` plus its key
with `-` written `n` (`-1_1` is `Tn1_1`); `districts.json` has the keys of each district.

## Streaming renderer

`run_omniverse.py --stream` opens `out/usd_full/scene_full.usda` with no tile loaded and loads and unloads tile payloads
round the cameras, so a camera can start anywhere in the city. It is opt-in and newer than the block scene, which stays
the default and the reference for the parity gates. On Kit (Isaac Sim 4.5, RTX 3090, 1280 × 720, 2026-12-13) it was
driven twice around seven places in all five boroughs, 14 consecutive teleports with every capture drawn; a fresh
teleport took 124 to 214 s with actors drawn (65 to 75 s without) and the renderer used 13.9 to 15.2 GiB of RAM and 10.2 to 15.5 GiB of GPU
memory, with pedestrians drawn at every place. Static scenery has class labels only. The measured numbers, the evidence files and the known
limits are in [How the whole city loads in Omniverse](/explanation/omniverse-streaming). What it needs:

- the **complete** `out/usd_full/` (it can load any tile, so a district subset is not enough), checked with
  `--set full --check`;
- the core's compiled tiles, models and textures, as for the block;
- the city-wide building metadata for building queries outside the block: `uv run --with huggingface_hub python
  tools/metadata/fetch_building_meta.py` installs the 3,532 shards from the public dataset
  `visionq-anon-2026/valdrada-nyc-building-meta` into `client/public/data/buildings_meta/` ([What we know about each
  building](/data/building-metadata));
- the renderer image of [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer).

```bash
python3 tools/usd/omniverse/run_omniverse.py --stream --start-lat 40.758 --start-lon -73.9855
```

The caps and radii are in the flag table of the [CLI and environment reference](/reference/cli-and-env) (`--stream-*`).

## Publish a new revision

For maintainers, after re-running `city_full_to_usd.py`. The full set is pushed to Hugging Face only; there is no Drive zip
for it (`push_usd.py --set full --zip` is refused):

```bash
python3 tools/usd/push_usd.py --set full --dry-run      # hashes out/usd_full, writes out/usd_full/MANIFEST.json, lists what would go; no network
export HF_TOKEN=...   # or hf auth login; a write token
uv run --with "huggingface_hub>=1,<2" python tools/usd/push_usd.py --set full --tag v1
```

The manifest of the full set leaves out `*.log`, `*.tmp`, `*.lock`, `progress*.jsonl`, `export.pid`, `.cache/` and the
CARLA walkers. `out/usd_full/README.md` is the dataset card and `out/usd_full/LICENSES/` is a copy of `out/usd/LICENSES/`;
both are part of the upload. The upload is resumable, creates the repo if it does not exist and deletes repo files the
manifest does not list, as for the block ([Publish a new revision](/how-to/get-the-usd-assets#publish-a-new-revision)).

## Licence note

::: warning The data is public; the attributions travel with it, and the CARLA walkers are left out
The USD files are derived data and carry the terms of their sources: OpenStreetMap-derived geometry is ODbL 1.0, vehicle
and prop models are CC BY 4.0 (CARLA Simulator and individual authors), Rocketbox walkers are MIT, textures and skies are
CC0. CC BY and ODbL require attribution, so the set includes `LICENSES/`; keep that folder with the files when you
redistribute them ([Acknowledgements](/data/acknowledgements), [Licensing](/data/licensing)).

The CARLA pedestrian bank (`models/peds/BP_Walker_*`, `models/peds/anim/BP_*`, `models/peds/textures/peds24/*`) is **not
published**: the CARLA photoreal walkers also fall under Epic Games' MetaHuman terms, which forbid building a database or
training or testing a model with them ([MetaHuman notice](/data/licensing#metahuman-notice)). `sim/sim.usda` still names
some of those walkers and those prims load empty; the tiles and the Rocketbox pedestrians are not affected.
:::

## Related

- [Get the prebuilt USD assets](/how-to/get-the-usd-assets) — the 24-tile block, the default scene, on Hugging Face and Drive.
- [Export the city to USD](/how-to/export-usd) — the exporters, including the whole-city one.
- [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer) — the renderer that opens the block, or streams
  the city with `--stream`.
- [How the whole city loads in Omniverse](/explanation/omniverse-streaming) — how the tile payloads are loaded and what was
  measured.
- [USD scene layout](/reference/usd-scene-layout) — what each file contains.
