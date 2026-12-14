---
title: How to get the whole-city USD export
kind: how-to
---

# How to get the whole-city USD export

Goal: the OpenUSD export of all 3,532 near tiles and 261 far tiles in `out/usd_full/`, or only one district of it, checked against its manifest. `tools/usd/fetch_usd.py --set full` downloads it from the public Hugging Face dataset `visionq-anon-2026/valdrada-nyc-usd-full` (10.1 GB, 31,068 files, 10,136,199,201 bytes). The Google Drive folder holds the 24-tile block zip, not this set. For the block, see [Get the prebuilt USD assets](/how-to/get-the-usd-assets).

```mermaid
flowchart LR
  HF["Hugging Face dataset<br/>visionq-anon-2026/valdrada-nyc-usd-full"] -->|"fetch_usd.py --set full"| D["out/usd_full/"]
  D -->|"--district NAME"| G["Isaac Sim GUI:<br/>districts/NAME.usda"]
  D -->|"whole set"| R["run_omniverse.py --stream:<br/>scene_full.usda"]
  M["MANIFEST.json<br/>path, size, sha256 per file"] -->|"--check"| D
```

You need it to look at or render a part of the city outside the Harlem block, or to run the streaming renderer. The default renderer run opens the block and does not need it, and neither do the core or the Python API.

## How the files are organised

```mermaid
flowchart TD
  S["scene_full.usda<br/>master stage, one payload per tile"] --> T["tiles/KEY.usda<br/>composes the three layers below"]
  T --> C["city/KEY.usdc<br/>buildings, roads, ground"]
  T --> TR["trees/KEY.usdc"]
  T --> F["furn/KEY.usdc"]
  S --> FA["far/KEY.usdc<br/>261 far tiles of 2,048 m"]
  DJ["districts/NAME.usda<br/>10 to 36 tiles, opens with all payloads loaded"] --> T
  TN["tiles/KEY_night.usda"] --> N["night/KEY.usdc<br/>emissive windows, lamps"]
```

A tile prim in `scene_full.usda` is named `T` plus its key with `-` written `n` (`-1_1` is `Tn1_1`). `districts.json` lists each district's tiles, bounds in metres and lat/lon, building count and stage paths. `far_cells.json` maps each of the 4,176 far cells (512 m pieces of the far tiles) to its far tile, so a far cell can be hidden while its near tile is loaded. Borough and area names come from each district's centre to the nearest anchor and are approximate. The exporter and the label limits are in [Export the city to USD](/how-to/export-usd#_9-export-the-whole-city-optional).

Sizes from `MANIFEST.json` (MB = 10^6 bytes):

| Folder | Files | Size | Contents |
|---|---:|---:|---|
| top level | 5 | 3.6 MB | `scene_full.usda`, `scene_full_night.usda`, `districts.json`, `far_cells.json`, `README.md` |
| `LICENSES/` | 3 | 31.8 KB | attributions and licence texts |
| `districts/` | 298 | 5.0 MB | 149 district stages, each day and `_night` |
| `tiles/` | 7,064 | 2.9 MB | one stage per near tile, day and `_night` |
| `city/` | 3,532 | 8.3 GB | per tile: buildings, roads, ground |
| `trees/` | 3,573 | 111.5 MB | per tile: tree instancers; shared tree models and textures |
| `furn/` | 3,565 | 67.8 MB | per tile: street-furniture instancers |
| `far/` | 262 | 551.3 MB | the 261 far skyline tiles |
| `night/` | 7,236 | 78.1 MB | the night overlay |
| `meta/` | 3,793 | 5.4 MB | per-tile statistics and the semantic-uid count (the exporter's resume marker) |
| `textures/`, `sky/` | 808 | 141.5 MB | shared tile textures and sky EXRs |
| `models/`, `vehicles/`, `walkers/`, `sim/` | 929 | 867.7 MB | vehicle and pedestrian layers and the recorded traffic take, shared by all tiles |

## Prerequisites

- `uv` (the commands below use `uv run --with huggingface_hub`), or `huggingface_hub` installed in Python 3, or the `hf` command on `PATH`.
- Free disk: 10.1 GB for everything, 0.2 to 0.6 GB for one district.
- No account. A Hugging Face token (`HF_TOKEN` or `hf auth login`) only raises rate limits; the tool has no token argument.

## 1. Fetch one district

List the districts. This downloads `MANIFEST.json` and `districts.json` (4.6 MB) and nothing else:

```bash
uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full --list-districts
```

```text
district           tiles buildings  area
bronx_001             36      3738  bronx
...
manhattan_005         17      4793  Harlem
manhattan_010         20      2930  Midtown / Times Square
...
```

Fetch one (comma-separate several):

```bash
uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full --district manhattan_010
```

The tool reads the district stage's `@path@` references layer by layer and downloads only those files into `out/usd_full/`: the stage, the tile stages it names, their `city/`, `trees/` and `furn/` layers, the far tiles it names, the shared texture and model folders, `LICENSES/` and the two index files. A district that includes the recorded traffic (`/Sim`, for example `manhattan_005`) also pulls `sim/` and the models it references. `--night` takes the `_night` stage and its night layers. Rerun the same command to resume. It ends with the check of step 3:

```text
/path/to/valdrada/out/usd_full: 973/973 files, 234,989,445/234,989,445 bytes (sizes checked): OK
```

Checked with `--check --district` on the local `out/usd_full/` copy:

| District | Files | Size |
|---|---:|---:|
| `manhattan_010` (20 tiles) | 973 | 235.0 MB |
| `manhattan_010 --night` | 1,185 | 237.8 MB |
| `manhattan_005` (Harlem, 17 tiles, with `/Sim`) | 1,332 | 582.4 MB |
| `staten_island_028` (19 tiles) | 966 | 220.5 MB |

A second district reuses the shared files and fetches only its own tiles.

## 2. Fetch everything

```bash
uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full                       # 10.1 GB, resumable
uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full --only districts,tiles # stages only, 11.5 MB
```

`--revision TAG` pins a revision; `--dest DIR` picks another folder.

## 3. Verify

The fetch runs this check itself. To repeat it offline:

```bash
python3 tools/usd/fetch_usd.py --set full --check                          # whole set: sizes and counts
python3 tools/usd/fetch_usd.py --set full --check --deep                   # also sha256; reads all 10.1 GB
python3 tools/usd/fetch_usd.py --set full --check --district manhattan_010 # one district's files
```

A good run of the first ends with exit code 0 and this line:

```text
/path/to/valdrada/out/usd_full: 31068/31068 files, 10,136,199,201/10,136,199,201 bytes (sizes checked): OK
```

It fails and lists the paths if `scene_full.usda` is missing, or a listed file is missing, has another size, or (with `--deep`) another hash. It skips what the manifest leaves out: logs, progress files, lock files, `.cache/` and the CARLA walkers ([licence note](#licence-note)). `--check --district` resolves the district's files from the stage on disk, so the stage and its tile stages must be there.

## 4. Open a district in Isaac Sim

A district stage stays under Kit's limit of 65,533 semantic labels, so it opens with every payload loaded. With the container of [Open the city in the Omniverse GUI](/how-to/open-in-omniverse-gui) built:

```bash
bash tools/usd/omniverse/docker/run.sh out/usd_full/districts/manhattan_010.usda
```

The night stage is `districts/manhattan_010_night.usda`. The first frame takes the cold-cache minutes that page describes. No time to open a district has been logged; the logged streaming timings are in step 5.

To open the master `scene_full.usda` (all 3,532 tiles), keep the payloads unloaded and load only the tiles you want:

```python
import omni.usd
omni.usd.get_context().open_stage("out/usd_full/scene_full.usda", omni.usd.UsdContextInitialLoadSet.LOAD_NONE)
# plain pxr: Usd.Stage.Open(path, Usd.Stage.LoadNone), then stage.Load("/World/Tiles/Tn1_1")
```

Loading every tile at once exhausts memory; that is why districts exist and why the streaming renderer keeps a ring of tiles.

## 5. Run the streaming renderer

`run_omniverse.py --stream` opens `out/usd_full/scene_full.usda` with no tile loaded. It asks the core for the camera positions and loads and unloads 512 m tile payloads round them, so a camera can start anywhere in the city. Requirements:

- the complete `out/usd_full/` (any tile can be needed), checked with `--set full --check`;
- the core's compiled tiles, models and textures, as for the block;
- the city-wide building metadata for building queries outside the block: `uv run --with huggingface_hub python tools/metadata/fetch_building_meta.py` installs the 3,532 shards of the dataset `visionq-anon-2026/valdrada-nyc-building-meta` into `data/data/buildings_meta/` ([What we know about each building](/data/building-metadata));
- the renderer image of [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer).

```bash
python3 tools/usd/omniverse/run_omniverse.py --stream --start-lat 40.758 --start-lon -73.9855
```

The flags, the stream-mode differences in the script (timeouts, pedestrians, memory) and the timings of a fresh teleport (17 to 45 s for `wait_until_loaded`, then 38 to 62 s for the first capture; 14 teleports in all five boroughs, log `e2e_fix2.log`) are in [the whole-city run](/how-to/run-omniverse-renderer#the-whole-city-run); the caps and radii are the `--stream-*` flags of the [CLI and environment reference](/reference/cli-and-env), and the measurements are in [How the whole city loads in Omniverse](/explanation/omniverse-streaming). Set a timeout of several minutes for `wait_until_loaded` after a teleport.

## If it fails

| Symptom | Fix |
|---|---|
| `error: neither the huggingface_hub module nor the hf command is available` | Run through `uv run --with huggingface_hub`, or `pip install huggingface_hub`. |
| `RepositoryNotFoundError` or an HTTP error | Check the network and `--revision`; the repository is public and needs no login. |
| `--check` lists missing or wrong-size files | Rerun the fetch command (it resumes), then the check again. |
| `--check --district` reports the stage is missing | Fetch the district first; the check needs the stage on disk. |
| `run_omniverse.py` refuses `scene_full.usda` without `--stream` | Add `--stream`; without it Kit would load all 3,532 tiles. |

## Publish a new revision

For maintainers, after rerunning `city_full_to_usd.py`. The full set goes to Hugging Face only; `push_usd.py --set full --zip` is refused.

```bash
python3 tools/usd/push_usd.py --set full --dry-run      # hashes out/usd_full, writes out/usd_full/MANIFEST.json, lists what would go; no network
export HF_TOKEN=...   # or hf auth login; a write token
uv run --with "huggingface_hub>=1,<2" python tools/usd/push_usd.py --set full --tag v1
```

The manifest leaves out `*.log`, `*.tmp`, `*.lock`, `progress*.jsonl`, `export.pid`, `.cache/` and the CARLA walkers. `out/usd_full/README.md` is the dataset card and `out/usd_full/LICENSES/` a copy of `out/usd/LICENSES/`; both are uploaded. The upload is resumable, creates the repository if needed and deletes repository files the manifest does not list, as for the block ([Publish a new revision](/how-to/get-the-usd-assets#publish-a-new-revision)).

## Licence note

The USD files are derived data and carry the terms of their sources: OpenStreetMap-derived geometry is ODbL 1.0, vehicle and prop models are CC BY 4.0 (CARLA Simulator and individual authors), Rocketbox walkers are MIT, textures and skies are CC0. CC BY and ODbL require attribution, so the set includes `LICENSES/`; keep that folder with the files when you redistribute them ([Acknowledgements](/data/acknowledgements), [Licensing](/data/licensing)).

The CARLA pedestrian bank (`models/peds/BP_Walker_*`, `models/peds/anim/BP_*`, `models/peds/textures/peds24/*`) is not published: the CARLA photoreal walkers also fall under Epic Games' MetaHuman terms, which forbid building a database or training or testing a model with them ([MetaHuman notice](/data/licensing#metahuman-notice)). `sim/sim.usda` still names some of those walkers and those prims load empty; the tiles and the Rocketbox pedestrians are not affected.

## Related

- [Get the prebuilt USD assets](/how-to/get-the-usd-assets): the 24-tile block on Hugging Face and Drive.
- [Export the city to USD](/how-to/export-usd): the exporters, including the whole-city one.
- [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer): opens the block, or streams the city with `--stream`.
- [How the whole city loads in Omniverse](/explanation/omniverse-streaming): how tile payloads are loaded and what was measured.
- [USD scene layout](/reference/usd-scene-layout): what each file contains.
