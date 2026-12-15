# Building from source

This document covers what this branch contains: the headless simulation core, the `spatialtwin` Python package, the
OpenUSD exporters, the Omniverse renderer, the building-metadata tools and the documentation site. The reference
platform is Linux x86-64 with Python 3.12+ and an NVIDIA RTX GPU for the Omniverse renderer; the core, the exporters and
the Python package need no GPU.

There is no browser client, no Electron server and no run-time renderer other than Omniverse on this branch. The
simulation in `sim/` is pure Python (`numpy`, `mapbox-earcut`, `pillow`) with no Node.js runtime dependency.

## Requirements

| Component | Requirement |
|---|---|
| Core and simulation | Python ≥ 3.10 with `core/requirements.txt` (`numpy`, `mapbox-earcut`, `pillow`); about 3.1 GB of disk for the tile banks |
| Python API and exporters | Python ≥ 3.8; `numpy` optional for the API, required by the exporters; `pillow` and `usd-core` for the USD tools; [uv](https://docs.astral.sh/uv/) optional |
| Omniverse renderer | Linux x86-64, an NVIDIA RTX GPU (measured on a 24 GB RTX 3090), driver 550+, Docker with the NVIDIA Container Toolkit |
| Downloads | `huggingface_hub` ≥ 1.0 for the `hf` command (`pip install -U huggingface_hub`) |
| Docs site | Node.js ≥ 20; VitePress |

## Dependencies

```bash
git clone https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse.git valdrada
cd valdrada
pip install -r core/requirements.txt  # numpy, mapbox-earcut, pillow: the simulation core and geometry
```

`docs/` has its own dependency tree; install it only if you build the site (see below).

## Binary banks: tiles, models and textures

Three binary banks under `data/` are not under version control. The folder `core-data/` of the Hugging Face dataset
`visionq-anon-2026/valdrada-nyc` distributes them: a byte-for-byte mirror of `Content/tiles`, `Content/models` and
`Content/textures` of the upstream Valdrada dataset `mehmetkeremturkcan/valdrada` at revision v0.7.1 (Valdrada by Mehmet Kerem
Turkcan, <https://github.com/mkturkcan/valdrada>):

| Folder | Contents |
|---|---|
| `data/tiles/` | the compiled city: 3,532 near tiles of 512 m and 261 far tiles of 2,048 m |
| `data/models/` | vehicles, pedestrians, props |
| `data/textures/` | PBR sets, sky HDRIs, the city-scale sky-occlusion bake `cityao.*` |

The smaller banks (`basis/`, `data/`, `fonts/`, `luts/`, `settings/`) and the building-metadata shards
(`data/buildings_meta/`) are committed.

```bash
./fetch core                     # 4,980 files, 4.84 GB into data/tiles, data/models, data/textures, verified
./fetch core --check [--deep]    # verify what is there, no network
```

No account or token is needed. `./fetch` is `core/fetch_data.py` under `uv run --with huggingface_hub`. The tile compiler is not
part of this branch; treat the published tiles as the input of the core, the
exporters and the metadata tools.

`VALDRADA_TILES` points the core at another tile directory; without it the core reads `data/tiles`.

## Simulation core from source

```bash
python core/serve.py --port 2000 --seed 1 --idle-fps 0
```

The core listens on `127.0.0.1:2000` by default, answers map, actor, traffic, signal and building queries, and answers
sensor calls with `needs_renderer` until a renderer for that output is attached. Options are in
[Command lines and environment](docs/reference/cli-and-env.md).

A check that a tile set loads, streams and simulates before you rely on it:

```bash
python core/checks/boot_check.py --frames 300 --seed 1
```

## Building metadata

The city-wide sidecar that gives a building its name, BIN, BBL, address, use and class:

```bash
./fetch buildings --tiles block     # the 24-tile research block; ./fetch buildings for the whole city
python3 metadata/build_building_meta.py --tiles block --tiles-dir data/tiles   # join, one shard per tile
```

`--tiles` accepts tile keys or `block`; the scripts, their flags and the coverage of every field are in
[What we know about each building](docs/data/building-metadata.md).

## OpenUSD export

The exporters read `data/tiles`, `data/models` and `data/textures` and write `out/usd/`. They need `usd-core`, `numpy`
and `pillow`, and no GPU or Kit:

```bash
uv run --with usd-core --with numpy --with pillow python export/city_to_usd.py \
    --center-lat 40.80955 --center-lon -73.95905 --radius-tiles 2
uv run --with usd-core --with numpy --with pillow python export/furniture_to_usd.py
uv run --with usd-core --with numpy --with pillow python export/far_to_usd.py --radius-m 8000
uv run --with usd-core python export/label_semantics.py
```

The whole sequence — sky conversion, trees, labels, the recorded take, the composed `scene.usda` and the whole-city
`scene_full.usda` — is [How to export the city to USD](docs/how-to/export-usd.md). To fetch the published
export instead of building it, use [Get the prebuilt USD assets](docs/how-to/get-the-usd-assets.md) or
[the whole-city export](docs/how-to/get-the-whole-city-usd.md).

## Omniverse renderer

```bash
docker compose build renderer           # image valdrada-omniverse:4.5.0
docker compose up -d                    # core + renderer in containers, one port; docker compose down stops them
./start                                 # or: the core on the host + renderer in Docker (npm start)
./start --status
./start --stop
```

The launcher refuses to start when Docker, the image, the exports or the GPU are not ready, and prints the fix. The
first start takes 9 to 13 minutes while Kit opens the 24-tile stage. `--stream` turns on the whole-city tile mode.
Flags, the container and the checks: [Connect Python to the Omniverse renderer](docs/how-to/run-omniverse-renderer.md),
[How the whole city loads in Omniverse](docs/explanation/omniverse-streaming.md) and
[Omniverse renderer internals](docs/reference/omniverse-client-api.md).

## Python package

```bash
pip install -e PythonAPI                     # editable install from source
uv build --wheel PythonAPI                   # -> PythonAPI/dist/spatialtwin-<version>-py3-none-any.whl
```

The package is `spatialtwin`; `import valdrada` and `import boundless` remain as deprecated aliases. It has no required
dependencies; `numpy` enables the array accessors (`to_numpy`, `instance_ids`, `mask`).

## Building the checks and the exporters' tests

```bash
python3 export/test_usd_assets.py          # entity, material and texture checks on an export
python3 export/test_city_full_to_usd.py    # the whole-city export's manifests and tile partitions
```

The renderer's own tests (`renderer/tests/`): `unit/` (`test_run_omniverse.py`, `test_kit_session.py`, `check_outputs_host.py`, …) runs in seconds with no Kit and no GPU;
`acceptance/` (`check_m0.py` … `check_m3.py`, `check_outputs_parity.py`) runs against a live Kit or reads its output; [How to run the Omniverse checks](docs/how-to/run-omniverse-checks.md)
lists the commands and what each proves.

## Documentation site

The site is `docs/`, built with VitePress:

```bash
cd docs
npm install
npm run dev            # http://127.0.0.1:5230
npm run build          # -> docs/.vitepress/dist
```

The content is written as tutorials, how-to guides, reference and explanation (the Divio system), plus features and
data; the sidebar is `docs/.vitepress/config.mjs`.

## Coordinate frames

- **Simulation and tiles.** Metres, with x east and z south; +y is up. Tiles are 512 m squares on the projected plane
  (`sim/shared/geo.js`).
- **OpenUSD export.** Y-up, metres, with the tile frame converted once at the exporter boundary; see
  [Coordinate frames and units](docs/explanation/conversion/coordinate-frames.md).
- **Python API.** ENU metres (x east, y north, z up) from 40.7831 N, 73.9712 W. Rotations are pitch, yaw and roll in
  degrees, with yaw counter-clockwise from east. Attachment offsets are x forward, y left, z up.
