---
title: How to build from source
kind: how-to
---

# How to build from source

Goal: from a git checkout, run the core (`core/serve.mjs`), export the city to OpenUSD (`export/*.py`), install
the `spatialtwin` Python package from `PythonAPI/`, and build the documentation site. The simulation runs as the Node.js
core; the only renderer is the Omniverse container ([Connect Python to the Omniverse
renderer](/how-to/run-omniverse-renderer)).

```mermaid
flowchart LR
  A["git clone<br/>npm install"] --> C["node core/serve.mjs<br/>port 2000"]
  B["./fetch core<br/>data/tiles, data/models, data/textures"] --> C
  B --> D["export/*.py<br/>out/usd/"]
  D --> E["run_omniverse.py<br/>renderer container"]
  C --> E
  F["pip install -e PythonAPI"] --> G["import spatialtwin"]
  W["uv build --wheel PythonAPI"] --> X["PythonAPI/dist/spatialtwin-VERSION-py3-none-any.whl"]
  H["cd docs<br/>npm install"] --> I["npm run build<br/>.vitepress/dist"]
```

The core needs the tile banks from step 2; the exporters need the same tiles. The wheel and the docs site need
neither.

## Prerequisites

| Part | Needs |
|---|---|
| Core | Node.js 20 or later, npm, 3.1 GB for `data/tiles`, 0.8 GB for `data/models`, 0.7 GB for `data/textures` |
| `spatialtwin` | Python 3.8 or later; no required packages; `numpy` for the array accessors |
| USD exporters | Python with `usd-core`, `numpy`, `pillow`; [`uv`](https://docs.astral.sh/uv/) is the easiest way (`uv run --with ...`). No GPU |
| Rendering | an NVIDIA GPU, Docker, the Omniverse image ([Open the city in the GUI](/how-to/open-in-omniverse-gui), step 1) |
| Banks download | `pip install -U "huggingface_hub>=1.0"` for the `hf` command |
| Docs site | Node.js 20 or later |

## 1. Clone and install the Node packages

```bash
git clone https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse.git valdrada
cd valdrada
npm install
```

`npm install` fetches `three`, `earcut` and `pngjs` (`package.json`). The simulation uses `three` for geometry, not for
drawing. `docs/` has its own `package.json`; install it only for step 6.

## 2. Download the city banks

`data/tiles`, `data/models` and `data/textures` are not in git. The folder `core-data/` of the Hugging Face dataset
`visionq-anon-2026/valdrada-nyc` holds them: a byte-for-byte mirror of `Content/tiles`, `Content/models` and
`Content/textures` of the upstream Valdrada dataset `mehmetkeremturkcan/valdrada` at revision v0.7.1 (Valdrada by Mehmet Kerem
Turkcan, [github.com/mkturkcan/valdrada](https://github.com/mkturkcan/valdrada)).

```bash
./fetch core                     # 4,980 files, 4.84 GB; resumable; ends with the manifest check
./fetch core --check [--deep]    # verify what is on disk, no network
```

No account or token is needed. The three folders take 4.6 GB on disk (`du -sh`: tiles 3.1 GB, models 767 MB, textures 716 MB).
`data/MANIFEST.json`, left beside them, is the list the check compares with. The folders `data/basis`, `data/data`, `data/fonts`, `data/luts` and `data/settings` are in git.
`build/pipeline/` holds the tile compiler (`fetch.mjs`, `compile.mjs`); recompiling the tiles is not covered here (not
verified on this branch), and the published tiles are the input for everything below.

| Folder | Content |
|---|---|
| `data/tiles/` | 3,532 near tiles of 512 m and 261 far tiles of 2,048 m, plus the manifest |
| `data/models/` | vehicle, pedestrian and prop models |
| `data/textures/` | PBR texture sets, sky maps |

To use a tile set elsewhere:

| Program | How to point it at the tiles |
|---|---|
| `core/serve.mjs`, `core/checks/boot_check.mjs` | environment variable `VALDRADA_TILES=/path/to/tiles` (`boot_check.mjs` also takes `--tiles`) |
| `city_to_usd.py`, `trees_to_usd.py`, `furniture_to_usd.py`, `far_to_usd.py`, `sim_to_usd.py` | `--tiles /path/to/tiles` |
| `metadata/build_building_meta.py` | `--tiles-dir /path/to/tiles` |

## 3. Run the core

```bash
node core/serve.mjs --port 2000 --seed 1 --idle-fps 0
```

Expected: the log lines `[core-api] listening on 127.0.0.1:2000` and, after the tiles around the start point load,
`[core-api] world ready in <n> s`. Connect a script with `spatialtwin.Client("127.0.0.1", 2000)`. The edit loop for
the simulation is: change a module in `sim/` or `core/`, restart the core, run the script. A sensor call fails with
`needs_renderer` until a renderer attaches; start both with:

```bash
renderer/run_omniverse.py            # core and renderer container, one port
```

![An Omniverse render of the W 120th St and Amsterdam Ave intersection](/img/howto/build-dev-frame.jpg)

*A frame from the working stack: textures and shadows present, no missing tiles. A blank or half-loaded frame means the
banks are not under `data/` or `out/usd/` does not cover the camera position.*

To check that a tile set loads and simulates before you rely on it:

```bash
node core/checks/boot_check.mjs --frames 300 --seed 1
```

It boots the core's world at one place (default Columbia, `columbia:744,-2733`), runs 300 steps, and prints one header line
(`[boot] <tiles dir>: world in <n> s, <n> tiles in the manifest, <n> bridges`), one `[boot]` line per place (tiles loaded,
traffic edges, signals, walk edges, cars and walkers alive, milliseconds per step) and `[boot] done in <n> s`.

## 4. Building metadata

The 24 Harlem block shards (`data/data/buildings_meta/`) are in git. For other tiles, choose one:

| Route | Command | Cost |
|---|---|---|
| Download the finished shards | `./fetch buildings` (`--tiles block` for the block only) | 3,532 shards, about 300 MB, no account needed |
| Build them from the city's open layers | `python3 metadata/build_building_meta.py --tiles block --tiles-dir data/tiles` (`--tiles all` for the city) | about 25 minutes (from the script's own header) |

The download ends with `installed <n> shards into data/data/buildings_meta`.

Without the shards a tile's building queries fail with `no_building_metadata`. Fields and coverage:
[What we know about each building](/data/building-metadata).

## 5. Export the city to OpenUSD

```bash
uv run --with "opencv-python-headless<5" --with numpy python export/hdr_to_exr.py
uv run --with usd-core --with numpy --with pillow python export/city_to_usd.py \
    --center-lat 40.80955 --center-lon -73.95905 --radius-tiles 2 --no-furniture
uv run --with usd-core --with numpy --with pillow python export/trees_to_usd.py \
    --center-lat 40.80955 --center-lon -73.95905 --radius-tiles 2
uv run --with usd-core --with numpy --with pillow python export/furniture_to_usd.py
uv run --with usd-core --with numpy --with pillow python export/far_to_usd.py --radius-m 8000
uv run --with usd-core python export/label_semantics.py
ls out/usd/city/city.usda out/usd/far/far.json        # both must exist
```

These write the sky EXR (`out/usd/sky/`), the near tiles (`city/`), trees (`trees/`), street furniture (`furn/`), the far
skyline (`far/`) and the semantic labels, in that order. The recorded traffic, the vehicle and walker prototypes,
`compose_scene.py` (which writes `scene.usda`) and the 149 district stages of the whole-city export are in
[Export the city to USD](/how-to/export-usd). If `uv` aborts with `failed to query metadata of symlink .../.venv`, see
[Fix port and uv errors](/how-to/fix-port-and-uv-errors).

## 6. Install the Python package and run the checks

```bash
pip install -e PythonAPI                        # development install: source edits take effect at once
uv build --wheel PythonAPI                      # PythonAPI/dist/spatialtwin-<version>-py3-none-any.whl
npm test                                        # node build/tests/geometry.mjs; last line "<n> passed, 0 failed"
python3 export/test_usd_assets.py            # USD manifest, push (dry run) and fetch (check) tools; no network
python3 export/test_city_full_to_usd.py      # whole-city exporter on 2 near tiles and 1 far tile; about a minute
```

`test_city_full_to_usd.py` needs `usd-core`, `data/tiles` and the 24-tile export in `out/usd`; it skips without them.

## 7. Build the documentation site

```bash
cd docs
npm install
npm run dev            # http://127.0.0.1:5230
npm run build          # docs/.vitepress/dist
```

The sidebar is `docs/.vitepress/config.mjs`.

## When it fails

| Symptom | Cause | Fix |
|---|---|---|
| `cannot listen on 127.0.0.1:2000` (exit 2) | the port is in use | `--port 2001`, or stop the other core ([Fix port and uv errors](/how-to/fix-port-and-uv-errors)) |
| `run_omniverse.py` refuses to start | the image, `out/usd/` or Docker is missing; the message names the fix | build the image and export or fetch `out/usd/` |
| `uv` aborts with `failed to query metadata of symlink .../.venv: Input/output error` | `uv` searches every parent directory for a `.venv` and one of them is unreadable | [Fix port and uv errors](/how-to/fix-port-and-uv-errors#uv-fails-inside-the-repository) |
| a different port for `run_omniverse.py` is refused | its container was started on the old port | `run_omniverse.py --stop`, then start on the new port |
