---
title: How to get the prebuilt USD assets
kind: how-to
---

# How to get the prebuilt USD assets

Goal: the folder `out/usd/` (1,732 files, 1,491,515,187 bytes) on your machine, verified against its `MANIFEST.json`,
without running the 15-minute exporter chain. The folder is the output of [Export the city to USD](/how-to/export-usd)
plus `night/`, three of the four `sky/` EXRs and `drone/` and `preview/`, which those steps do not write. It
is the folder `usd-block/` of the public dataset `visionq-anon-2026/valdrada-nyc`, with two download routes that carry the same
files and the same `MANIFEST.json`: Hugging Face (no account or token) and one zip in a Google Drive folder.

```mermaid
flowchart LR
  HF["Hugging Face dataset<br/>visionq-anon-2026/valdrada-nyc, folder usd-block/"] -->|"./fetch scene (route A)"| U["out/usd/<br/>scene.usda + MANIFEST.json"]
  GD["Google Drive zip<br/>valdrada-nyc-usd-public.zip"] -->|"unzip -d out/ (route B)"| U
  U -->|"./fetch scene --check"| OK["1732/1732 files: OK"]
  U -->|"opened by Kit"| R["Omniverse renderer<br/>run_omniverse.py"]
```

This is the 24-tile Harlem block, the stage the renderer opens by default (`./fetch scene`).
The whole city is a separate, larger folder, `usd-city/`, on Hugging Face only: [Get the whole-city USD export](/how-to/get-the-whole-city-usd).

## Prerequisites

- Route A: `uv` (`./fetch` runs the tool with `uv run --with huggingface_hub`), or `huggingface_hub` installed in Python 3, or the `hf` command on `PATH`.
- Route B: `unzip` and a browser.
- Free disk: about 1.5 GB (1,491,515,187 bytes), plus the zip for route B.

## Who needs this

You need it to run the Omniverse renderer or to open the city in the GUI ([Connect Python to the Omniverse
renderer](/how-to/run-omniverse-renderer), [Open the city in the Omniverse GUI](/how-to/open-in-omniverse-gui)) without
compiling the tiles and running the exporters first. The core and the Python API on their own read the compiled tiles in
`data/tiles`, not USD, and do not need it.

## What is in it

Sizes are from `MANIFEST.json` (MB = 10^6 bytes; `du -sh` prints binary units and shows slightly smaller numbers).

| Folder | Files | Size | Contents |
|---|---:|---:|---|
| `scene.usda`, `README.md`, `2_-6.usda`, `2_-6.usdc` | 4 | 2.2 MB | the entry stage `scene.usda` and the dataset card; `2_-6.usda` and `2_-6.usdc` are two files for tile 2_-6 that `scene.usda` does not reference |
| `LICENSES/` | 3 | 31.8 KB | the attributions and licence texts that travel with the files |
| `city/` | 25 | 270.9 MB | the tile master and the 24 near-tile layers: buildings, roads, ground, looks |
| `trees/` | 66 | 46.2 MB | tree point instancers and prototypes |
| `furn/` | 57 | 4.9 MB | street-furniture point instancers |
| `far/` | 47 | 189.5 MB | the far skyline ring: walls, roofs, terrain, water |
| `models/` | 368 | 307.9 MB | vehicle and pedestrian layers converted from glTF; `models/peds/` holds the Rocketbox `RB_*` pedestrians (the CARLA-named walkers are not published, see the [licence note](#licence-note)) |
| `vehicles/` | 182 | 237.3 MB | the live renderer's vehicle prototypes and `vehicles.json` |
| `walkers/` | 378 | 303.2 MB | Rocketbox walker prototypes, the clip bank and `manifest.json` |
| `sim/` | 2 | 20.7 MB | `sim.usda` and `sim_recording.npz`, a recorded traffic take for the static stage |
| `sky/` | 8 | 17.4 MB | four clamped sky EXRs with azimuth sidecars |
| `night/` | 110 | 6.4 MB | the night overlay: emissive windows, lamps, mask atlases |
| `textures/` | 477 | 81.1 MB | shared tile textures |
| `drone/`, `preview/` | 5 | 3.5 MB | the drone prototype; preview images and scripts (not stage content) |

The layout in detail is in [USD scene layout](/reference/usd-scene-layout). `MANIFEST.json` lists every file with its size
and sha256, the commit of this repository that produced the export (`code_repo.commit`), the date and the tool versions.

![The composed block as Kit opens it: textured facades, a park strip, streets and traffic](/img/howto/hb-exported-block.jpg)

*An aerial viewport capture of `out/usd/scene.usda` in the Omniverse GUI.*

## Route A: Hugging Face (no account)

From the root of the checkout:

```bash
./fetch scene
```

It runs `export/fetch_usd.py` and downloads `usd-block/` of the dataset into `out/usd/` anonymously and ends with the check of the last section. Measured anonymously, without a token: 13 min 58 s for the 1,732 files. It is resumable: after a dropped
connection, run the same command and only the missing files are fetched. Without the `huggingface_hub` module the tool
uses the `hf` command if it is on your `PATH`; with neither it prints an install hint. A token (`HF_TOKEN` or `hf auth login`)
is optional and only raises rate limits; the tool has no token argument, so a token cannot end up in shell history.

| Option | Meaning |
|---|---|
| `--only city,far,vehicles` | fetch only those top-level folders plus the top-level files (`scene.usda`, the manifest). Enough for tile or prototype work, not for opening `scene.usda` whole |
| `--revision v1` | a tag, branch or commit; pin one to make a run reproducible |
| `--dest DIR` | a folder other than `out/usd` |
| `--repo ID` | another dataset repo with the same folders |
| `./fetch city` | the whole-city folder `usd-city/`, see [Get the whole-city USD export](/how-to/get-the-whole-city-usd) |

## Route B: Google Drive zip

Download `valdrada-nyc-usd-public.zip` from the [Drive
folder](https://drive.google.com/drive/folders/1F6NvMw2Fwd-acIyqBv4nPoAvSmLCvcSf?usp=sharing) in a browser, then from the
root of the checkout:

```bash
unzip valdrada-nyc-usd-public.zip -d out/
./fetch scene --check
```

The zip has one top folder, `usd/`, so it unpacks to `out/usd/` including `MANIFEST.json`. The check needs no network and
no `huggingface_hub`. Unzip into a fresh `out/` rather than over an older export, so no stale file stays behind.

## Verify

Route A ends with this check. For route B, or to repeat it later, run it without a network:

```bash
./fetch scene --check            # file sizes and counts, a few seconds
./fetch scene --check --deep     # also sha256 of every file, reads all 1.49 GB
```

A good run ends with this line and exit code 0 (observed on the local `out/usd`):

```text
/path/to/valdrada/out/usd: 1732/1732 files, 1,491,515,187/1,491,515,187 bytes (sizes checked): OK
```

With `--deep` the parenthesis reads `(sha256 checked)`. The check fails and lists the paths when `scene.usda` is missing, a
listed file is missing, or a file has another size or (with `--deep`) another hash. Files on disk that the manifest does
not list are reported as a note and ignored; the CARLA walkers that a locally built `out/usd` contains are not published
and are not counted. `--check --only far,vehicles` checks a subset (`./fetch scene --check --only far,vehicles`).

After a good check, run the last step of [Export the city to USD](/how-to/export-usd):

```bash
ls out/usd/scene.usda out/usd/vehicles/vehicles.json out/usd/walkers/manifest.json
```

## When it fails

| Symptom | Cause | Fix |
|---|---|---|
| `error: neither the huggingface_hub module nor the hf command is available` | route A without the client | run `./fetch scene` (it uses `uv run --with huggingface_hub`), or `pip install huggingface_hub` |
| `error: RepositoryNotFoundError` or `RevisionNotFoundError` | wrong `--repo` or `--revision`, or no network | check both values; the repo is public |
| the download stops part-way | dropped connection | run the same command again; present files are kept |
| `--check` lists missing or wrong-size files | incomplete download or a modified file | re-run route A; for route B unzip again into a fresh `out/` |

## Rebuild from source instead

To change the exporters, or to get the CARLA pedestrian bank, build the folder yourself: compile the tiles ([Build the
city from source](/how-to/build-from-source)) and run the steps of [Export the city to USD](/how-to/export-usd). The
dataset is a copy of that output at the commit recorded in `MANIFEST.json` under `code_repo.commit`.

## Publish a new revision

For maintainers, after re-running the export (or changing a folder of the dataset). One tool, `export/push_dataset.py`, publishes the
four folders of `visionq-anon-2026/valdrada-nyc` (`usd-block/`, `usd-city/`, `building-meta/`, `core-data/`) and the root card:

```bash
python3 export/push_dataset.py --dry-run                       # stage, hash, list files and bytes per folder; no network
python3 export/push_dataset.py --zip valdrada-nyc-usd-public.zip   # the block as one zip, top folder usd/; no network
export HF_TOKEN=...   # or hf auth login; a write token
uv run --with "huggingface_hub>=1,<2" python export/push_dataset.py --tag v2
```

`push_dataset.py` builds the staging tree `out/hf_staging/valdrada-nyc/` from hard links (no copy, no extra disk): each folder has its own
`MANIFEST.json` (path, size, sha256 of every file, the commit of this repository, the date), `README.md` is the dataset card
(`export/dataset_card/README.md`, with the sizes filled in from the manifests), and `CITATION.cff` and `LICENSES/` come with it. The
manifest of `usd-block/` lists every file of `out/usd/` except `.cache/` and the CARLA walkers listed in `NOT_REDISTRIBUTED` in
`export/usd_manifest.py`, and its `README.md` is the folder card `export/dataset_card/usd-block.md`, not the one in `out/usd/`. Then it creates
the dataset repo if it does not exist (public), uploads with `upload_large_folder` (resumable: run it again after an interruption), and
deletes every repo file the manifests do not list. `--only usd-block` restages and uploads one folder. `--tag v2` marks the result so
consumers can pin it with `./fetch scene --revision v2`. It needs `huggingface_hub` 1.x, because 2.x removed `upload_large_folder`.

The Drive copy is uploaded by hand: put the zip from `--zip` into the Drive folder, replacing the old one under the same
name. The zip holds the staged `usd-block/` files, so both copies carry the same manifest; run `./fetch scene --check --deep` on a
fresh download of each.

## Licence note

::: warning The data is public; the attributions travel with it, and the CARLA walkers are left out
The USD files are derived data and carry the terms of their sources: OpenStreetMap-derived geometry is ODbL 1.0, vehicle
and prop models are CC BY 4.0 (CARLA Simulator and individual authors), Rocketbox walkers are MIT, textures and skies are
CC0. CC BY and ODbL require attribution, so the published set includes `LICENSES/` (the credits of
[Acknowledgements](/data/acknowledgements), the notices of [Licensing](/data/licensing) and the Rocketbox notice). Keep
that folder with the files when you redistribute them.

The CARLA pedestrian bank (`models/peds/BP_Walker_*`, `models/peds/anim/BP_*` and `models/peds/textures/peds24/*`; 199
files, 96 MB) is not published: the CARLA photoreal walkers also fall under Epic Games' MetaHuman terms, which forbid
building a database or training or testing a model with them (see the [MetaHuman notice](/data/licensing#metahuman-notice)).
`sim/sim.usda` still names some of those walkers, and those prims load empty. `scene.usda` and the live renderer use the
Rocketbox pedestrians and are unaffected. A locally built `out/usd` does contain the CARLA files; do not use them as
training data.
:::

## Related

- [Get the whole-city USD export](/how-to/get-the-whole-city-usd): the 149 district stages and the master stage, 10.1 GB.
- The dataset card (sources, licences, how to cite): [visionq-anon-2026/valdrada-nyc](https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc), derived from the upstream [Valdrada](https://github.com/mkturkcan/valdrada) by Mehmet Kerem Turkcan.
- [Export the city to USD](/how-to/export-usd): the exporters that produce this folder.
- [USD scene layout](/reference/usd-scene-layout): what each file contains.
- [Data sources](/data/sources): where the geometry and textures come from.
