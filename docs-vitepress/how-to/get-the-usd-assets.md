---
title: How to get the prebuilt USD assets
kind: how-to
---

# How to get the prebuilt USD assets

Goal: a verified `out/usd/` folder (1,732 files, 1.49 GB) on your machine without running the 15-minute exporter chain.
The folder is the finished output of [Export the city to USD](/how-to/export-usd), published as a **public** dataset
with two equal routes to the same files: Hugging Face (`visionq-anon-2026/valdrada-nyc-usd`, no account or token) and one
zip in a Google Drive folder. Both carry the same `MANIFEST.json`, so the same check passes on either.

This page is the 24-tile Harlem block, the default scene of the renderer (`--set block` of the tools, the default). The
whole city is a separate, larger set on Hugging Face only: [Get the whole-city USD export](/how-to/get-the-whole-city-usd).

## Who needs this

- You run the Omniverse renderer or open the city in the GUI ([Connect Python to the Omniverse
  renderer](/how-to/run-omniverse-renderer), [Open the city in the Omniverse GUI](/how-to/open-in-omniverse-gui)) and
  do not want to compile the tiles and run the exporters first.
- You do **not** need it for the browser client, the core, or the Python API on its own: those run from the compiled
  tiles, not from USD.

## What is in it

Sizes are from `MANIFEST.json` (MB = 10^6 bytes; `du -sh` prints binary units and shows slightly smaller numbers). The
published set is 1,732 files, 1,491,515,518 bytes.

| Folder | Files | Size | Contents |
|---|---:|---:|---|
| `scene.usda`, `README.md`, `2_-6.usda`, `2_-6.usdc` | 4 | 2.2 MB | the entry stage `scene.usda` and the dataset card; the two `2_-6` files are an early single-tile export of tile 2_-6 |
| `LICENSES/` | 3 | 31.8 KB | the attributions and licence texts that travel with the files |
| `city/` | 25 | 270.9 MB | the tile master and the 24 near-tile layers: buildings, roads, ground, looks |
| `trees/` | 66 | 46.2 MB | tree point instancers and prototypes |
| `furn/` | 57 | 4.9 MB | street-furniture point instancers |
| `far/` | 47 | 189.5 MB | the far skyline ring: walls, roofs, terrain, water |
| `models/` | 368 | 307.9 MB | vehicle and pedestrian layers converted from glTF, with `models/peds/` holding the Rocketbox `RB_*` pedestrians (the CARLA-named walkers are not published, see the [licence note](#licence-note)) |
| `vehicles/` | 182 | 237.3 MB | the live renderer's vehicle prototypes and `vehicles.json` |
| `walkers/` | 378 | 303.2 MB | Rocketbox walker prototypes, the clip bank and `manifest.json` |
| `sim/` | 2 | 20.7 MB | a recorded traffic take for the static stage |
| `sky/` | 8 | 17.4 MB | four clamped sky EXRs with azimuth sidecars |
| `night/` | 110 | 6.4 MB | the night overlay: emissive windows, lamps, mask atlases |
| `textures/` | 477 | 81.1 MB | shared tile textures |
| `drone/`, `preview/` | 5 | 3.5 MB | the drone prototype; preview images and scripts (not stage content) |

The layout in detail is in [USD scene layout](/reference/usd-scene-layout). `MANIFEST.json` lists every file with its
size and sha256, the commit of this code repository that produced the export, the date and the tool versions.

## Route A: Hugging Face (no account)

From the root of the checkout:

```bash
uv run --with huggingface_hub python tools/usd/fetch_usd.py
```

This downloads into `out/usd/` anonymously and ends with the check of the last section. It is resumable: if the
connection drops, run the same command again and only the missing files are fetched. Without the `huggingface_hub`
module the tool falls back to the `hf` command if that is on your `PATH`; with neither it prints the install hint. A
Hugging Face token (`HF_TOKEN` or `hf auth login`) is optional; the tool has no token argument, so a token cannot end up
in your shell history or a script.

Options:

| Option | Meaning |
|---|---|
| `--only city,far,vehicles` | fetch only those top-level folders, plus the top-level files (`scene.usda`, the manifest). A subset is enough for tile or prototype work, not for opening `scene.usda` whole |
| `--revision v1` | a tag, branch or commit; pin one so a run is reproducible |
| `--dest DIR` | a folder other than `out/usd` |
| `--repo ID` | another dataset repo |

## Route B: Google Drive zip

Download `valdrada-nyc-usd-public.zip` (607 MB) from the [Drive
folder](https://drive.google.com/drive/folders/1F6NvMw2Fwd-acIyqBv4nPoAvSmLCvcSf?usp=sharing) in a browser, then from the
root of the checkout:

```bash
unzip valdrada-nyc-usd-public.zip -d out/
python3 tools/usd/fetch_usd.py --check
```

The zip has one top folder, `usd/`, so it unpacks to `out/usd/` including `MANIFEST.json`. The check needs no network and
no `huggingface_hub`. Use `unzip -d` on a fresh `out/` rather than over an older export, so no stale file stays behind.

The two routes give identical content: the same 1,732 files and the same `MANIFEST.json`, which is what the check
compares the folder with.

## Verify

Route A ends with this check; for route B, or to repeat it later, run it without any network:

```bash
python3 tools/usd/fetch_usd.py --check            # sizes and counts, a few seconds
python3 tools/usd/fetch_usd.py --check --deep     # also sha256 of every file, reads all 1.49 GB
```

A good run ends with this line and exit code 0:

```text
/path/to/valdrada/out/usd: 1732/1732 files, 1,491,515,518/1,491,515,518 bytes (sizes checked): OK
```

With `--deep` the parenthesis reads `(sha256 checked)`. The check fails, listing the paths, if `scene.usda` is missing, a
listed file is missing, has another size or (with `--deep`) another hash. Files on disk that the manifest does not list
are reported as a note and ignored; the CARLA walkers that a locally built `out/usd` still contains are not published and
are not counted. `--check --only far,vehicles` checks a subset:

```text
/path/to/valdrada/out/usd: 233/233 files, 429,029,599/429,029,599 bytes (sizes checked): OK
```

After a good check, continue with the last step of [Export the city to USD](/how-to/export-usd):

```bash
ls out/usd/scene.usda out/usd/vehicles/vehicles.json out/usd/walkers/manifest.json
```

## Rebuild from source instead

If you changed the exporters or want the CARLA pedestrian bank, build the folder yourself: compile the tiles ([Build the
city from source](/how-to/build-from-source)) and run the steps of [Export the city to USD](/how-to/export-usd). The
exporters are the source of truth; the dataset is a cache of their output at one commit, recorded in `MANIFEST.json`
under `code_repo.commit`.

## Publish a new revision

For maintainers, after re-running the export. Both destinations are produced from one `out/usd/MANIFEST.json`:

```bash
python3 tools/usd/push_usd.py --dry-run                     # hashes out/usd, writes out/usd/MANIFEST.json, lists what would go; no network
python3 tools/usd/push_usd.py --zip valdrada-nyc-usd-public.zip   # the same files as one zip, top folder usd/; no network
export HF_TOKEN=...   # or hf auth login; a write token
uv run --with "huggingface_hub>=1,<2" python tools/usd/push_usd.py --tag v2
```

`push_usd.py` writes the manifest (every file except `.cache/`, the manifest itself and the CARLA walkers listed in
`NOT_REDISTRIBUTED` in `tools/usd/usd_manifest.py`), creates the dataset repo if it does not exist, uploads with
`upload_large_folder`, which is resumable (run it again after an interruption), and then deletes every repo file the
manifest does not list. `--tag v2` marks the result so consumers can pin it with `fetch_usd.py --revision v2`. It needs
`huggingface_hub` 1.x, because 2.x removed `upload_large_folder`.

The Drive copy is uploaded by hand: put the zip from `--zip` into the Drive folder, replacing the old one under the same
name. Run `--zip` and the upload from the same manifest, so the two copies stay identical; then run
`python3 tools/usd/fetch_usd.py --check --deep` on a fresh download of each.

## Licence note

::: warning The data is public; the attributions travel with it, and the CARLA walkers are left out
The USD files are derived data and carry the terms of their sources: OpenStreetMap-derived geometry is ODbL 1.0, vehicle
and prop models are CC BY 4.0 (CARLA Simulator and individual authors), Rocketbox walkers are MIT, textures and skies are
CC0. CC BY and ODbL require attribution, so the published set includes `LICENSES/` (the credits of
[Acknowledgements](/data/acknowledgements), the notices of [Licensing](/data/licensing) and the Rocketbox notice). Keep
that folder with the files when you redistribute them.

The CARLA pedestrian bank (`models/peds/BP_Walker_*`, `models/peds/anim/BP_*` and `models/peds/textures/peds24/*`; 199
files, 96 MB) is **not published**: the CARLA photoreal walkers also fall under Epic Games' MetaHuman terms, which forbid
building a database or training or testing a model with them (see the [MetaHuman notice](/data/licensing#metahuman-notice)).
What loads empty without them: `sim/sim.usda` still names some of those walkers, and those prims load empty.
`scene.usda` and the live renderer use the Rocketbox pedestrians and are unaffected. A locally built `out/usd` does
contain the CARLA files; do not use them as training data.
:::

## Related

- [Get the whole-city USD export](/how-to/get-the-whole-city-usd) — the 150 district stages and the master stage, 10.1 GB.
- [Export the city to USD](/how-to/export-usd) — the exporters that produce this folder.
- [USD scene layout](/reference/usd-scene-layout) — what each file contains.
- [Data sources](/data/sources) — where the geometry and textures come from.
