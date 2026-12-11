---
title: How to get the prebuilt USD assets
kind: how-to
---

# How to get the prebuilt USD assets

Goal: a verified `out/usd/` folder (1,928 files, 1.59 GB) on your machine without running the 15-minute exporter chain.
The folder is the finished output of [Export the city to USD](/how-to/export-usd), stored in a **private** Hugging Face
dataset repo, `visionq-anon-2026/valdrada-nyc-usd`. You need an account that has been given access to that repo.

## Who needs this

- You run the Omniverse renderer or open the city in the GUI ([Connect Python to the Omniverse
  renderer](/how-to/run-omniverse-renderer), [Open the city in the Omniverse GUI](/how-to/open-in-omniverse-gui)) and
  do not want to compile the tiles and run the exporters first.
- You do **not** need it for the browser client, the core, or the Python API on its own: those run from the compiled
  tiles, not from USD.

## What is in it

Sizes are from the repo's `MANIFEST.json` (MB = 10^6 bytes; `du -sh` prints binary units and shows slightly smaller numbers).

| Folder | Files | Size | Contents |
|---|---:|---:|---|
| `scene.usda`, `README.md`, `2_-6.usda`, `2_-6.usdc` | 4 | 2.2 MB | the entry stage `scene.usda` and the dataset card; the two `2_-6` files are an early single-tile export of tile 2_-6 |
| `city/` | 25 | 270.9 MB | the tile master and the 24 near-tile layers: buildings, roads, ground, looks |
| `trees/` | 66 | 46.2 MB | tree point instancers and prototypes |
| `furn/` | 57 | 4.9 MB | street-furniture point instancers |
| `far/` | 47 | 189.5 MB | the far skyline ring: walls, roofs, terrain, water |
| `models/` | 567 | 404.1 MB | vehicle and pedestrian layers converted from glTF, with `models/peds/` (the full CARLA-named pedestrian bank) |
| `vehicles/` | 182 | 237.3 MB | the live renderer's vehicle prototypes and `vehicles.json` |
| `walkers/` | 378 | 303.2 MB | Rocketbox walker prototypes, the clip bank and `manifest.json` |
| `sim/` | 2 | 20.7 MB | a recorded traffic take for the static stage |
| `sky/` | 8 | 17.4 MB | four clamped sky EXRs with azimuth sidecars |
| `night/` | 110 | 6.4 MB | the night overlay: emissive windows, lamps, mask atlases |
| `textures/` | 477 | 81.1 MB | shared tile textures |
| `drone/`, `preview/` | 5 | 3.5 MB | the drone prototype; preview images and scripts (not stage content) |

The layout in detail is in [USD scene layout](/reference/usd-scene-layout). The repo also holds `MANIFEST.json`, which
lists every file with its size and sha256, the commit of this code repository that produced the export, the date and the
tool versions.

## 1. Authenticate

A private repo answers "not found" to anonymous requests. Give the tool a read token one of two ways; it never takes the
token as an argument, so it cannot end up in your shell history or in a script:

```bash
hf auth login                      # once; the token is cached by Hugging Face under ~/.cache/huggingface
# or, for this shell only, without echoing it:
read -rs HF_TOKEN && export HF_TOKEN
```

Do not write the token into a file in the checkout.

## 2. Fetch

From the root of the checkout:

```bash
uv run --with huggingface_hub python tools/usd/fetch_usd.py
```

This downloads into `out/usd/`. It is resumable: if the connection drops, run the same command again and only the
missing files are fetched. Without the `huggingface_hub` module the tool falls back to the `hf` command if that is on
your `PATH`; with neither it prints the install hint.

Options:

| Option | Meaning |
|---|---|
| `--only city,far,vehicles` | fetch only those top-level folders, plus the top-level files (`scene.usda`, the manifest). A subset is enough for tile or prototype work, not for opening `scene.usda` whole |
| `--revision v1` | a tag, branch or commit; pin one so a run is reproducible |
| `--dest DIR` | a folder other than `out/usd` |
| `--repo ID` | another dataset repo |

## 3. Verify

The fetch ends with a check. To repeat it later, without any network:

```bash
python3 tools/usd/fetch_usd.py --check            # sizes and counts, a few seconds
python3 tools/usd/fetch_usd.py --check --deep     # also sha256 of every file, reads all 1.6 GB
```

A good run ends with this line and exit code 0:

```text
/path/to/valdrada/out/usd: 1928/1928 files, 1,587,665,769/1,587,665,769 bytes (sizes checked): OK
```

It fails, listing the paths, if `scene.usda` is missing, a listed file is missing, has another size or (with `--deep`)
another hash. Files on disk that the manifest does not list are reported and ignored. `--check --only far,vehicles`
checks a subset. After a good check, continue with the last step of [Export the city to USD](/how-to/export-usd):

```bash
ls out/usd/scene.usda out/usd/vehicles/vehicles.json out/usd/walkers/manifest.json
```

## Rebuild from source instead

If you have no access to the repo, or you changed the exporters, build the folder yourself: compile the tiles ([Build the
city from source](/how-to/build-from-source)) and run the steps of [Export the city to USD](/how-to/export-usd). The
exporters are the source of truth; the dataset is a cache of their output at one commit, recorded in `MANIFEST.json`
under `code_repo.commit`.

## Publish a new revision

For maintainers with write access, after re-running the export:

```bash
export HF_TOKEN=...   # or hf auth login; a write token
python3 tools/usd/push_usd.py --dry-run     # hashes out/usd, writes out/usd/MANIFEST.json, lists what would go; no network
uv run --with "huggingface_hub>=1,<2" python tools/usd/push_usd.py --tag v2
```

`push_usd.py` writes the manifest (every file except `.cache/` and the manifest itself), creates the dataset repo as
**private** if it does not exist, stops without uploading if the repo is public, and uploads with `upload_large_folder`,
which is resumable: run it again after an interruption. `--tag v2` marks the result so consumers can pin it with
`fetch_usd.py --revision v2`. The tool has no option to make a repo public. It needs `huggingface_hub` 1.x, because 2.x
removed `upload_large_folder`.

## Licence note

::: warning Keep the repo private unless the attributions ship with it
The USD files are derived data and carry the terms of their sources: OpenStreetMap-derived geometry is ODbL 1.0, vehicle
and prop models are CC BY 4.0 (CARLA Simulator and individual authors), Rocketbox walkers are MIT, textures and skies are
CC0. CC BY and ODbL require attribution, so the repo stays private unless the credits in
[Acknowledgements](/data/acknowledgements) and the notices in [Licensing](/data/licensing) ship with it.
`models/peds/` is the pedestrian bank named after CARLA's walker blueprints; the CARLA photoreal walkers also fall under
Epic Games' MetaHuman terms, which forbid building a database or training or testing a model with them. Do not use that
folder for training data; see the [MetaHuman notice](/data/licensing#metahuman-notice).
:::

## Related

- [Export the city to USD](/how-to/export-usd) — the exporters that produce this folder.
- [USD scene layout](/reference/usd-scene-layout) — what each file contains.
- [Data sources](/data/sources) — where the geometry and textures come from.
