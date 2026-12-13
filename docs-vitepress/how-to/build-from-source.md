---
title: How to build from source
kind: how-to
---

# How to build from source

Goal: run the core, the exporters and the Python client from a checkout, change them, and build the wheel and the
documentation site. There is no client bundle to build on this branch: the simulation is the core, and the only
renderer is the Omniverse container.

![The build graph: npm toolchain and city banks feed the core, the exporters and the wheel](/diagrams/howto-build-graph.svg)

*What each command produces. The input people skip is the city banks: without them the core has no traffic graph and
the exporters have no geometry. The outputs on the right are independent.*

## 1. Install the toolchain

You need Node.js 20 or later with npm, Python 3.8 or later, and disk for the binary banks (3.1 GB). A GPU is needed
only for the Omniverse renderer.

```bash
git clone https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse.git
cd valdrada
npm install                 # three and its addons, earcut: the simulation's geometry
```

`docs-vitepress/` has its own dependencies; install them only for the site (step 6).

## 2. Download the city banks

`data/tiles`, `data/models` and `data/textures` are not in git. The core is useless without the tiles.

```bash
pip install -U "huggingface_hub>=1.0"
hf download mehmetkeremturkcan/valdrada --repo-type dataset --revision v0.7.1 \
    --include "Content/tiles/*" --include "Content/models/*" --include "Content/textures/*" --local-dir .cache/hf
mv .cache/hf/Content/tiles .cache/hf/Content/models .cache/hf/Content/textures data/
```

This fetches 3,738 files (3.1 GB). The smaller banks (`basis/`, `data/`, `fonts/`, `luts/`, `settings/`) are
committed. The tile compiler is not part of this branch; the published tiles are the input.

## 3. Run the core

```bash
node tools/core/serve.mjs --port 2000 --seed 1 --idle-fps 0
```

That is the whole development loop for the simulation: edit a module in `sim/` or `core/`, restart the core, connect a
script. A sensor call answers `needs_renderer` until you start the Omniverse renderer:

```bash
tools/usd/omniverse/run_omniverse.py            # core + renderer, one port
```

The launcher's stage and container requirements are in [Connect Python to the Omniverse
renderer](/how-to/run-omniverse-renderer).

![An Omniverse render of the W 120th St and Amsterdam Ave intersection](/img/howto/build-dev-frame.jpg)

*What a working stack draws: a full intersection from the block export, textures and shadows present, no missing tiles
or black meshes. A blank or half-loaded frame means the banks are not under `data/` or the export does not cover the
camera.*

### Metadata sidecar

The building names, BINs, BBLs and addresses come from a sidecar, not from the tiles:

```bash
python3 tools/metadata/fetch_building_meta.py --tiles block
python3 tools/metadata/build_building_meta.py --tiles block --tiles-dir data/tiles
```

The flags, the stages and the coverage of each field are in [What we know about each
building](/data/building-metadata).

## 4. Export the city to OpenUSD

The exporters need `usd-core`, `numpy` and `pillow`, and no GPU or Kit:

```bash
uv run --with usd-core --with numpy --with pillow python tools/usd/city_to_usd.py \
    --center-lat 40.80955 --center-lon -73.95905 --radius-tiles 2
uv run --with usd-core --with numpy --with pillow python tools/usd/furniture_to_usd.py
uv run --with usd-core --with numpy --with pillow python tools/usd/far_to_usd.py --radius-m 8000
uv run --with usd-core python tools/usd/label_semantics.py
```

The whole sequence — sky conversion, trees, labels, the recorded take and the composed `scene.usda`, plus the 149
district stages of the whole-city export — is [Export the city to USD](/how-to/export-usd). If `uv` fails on a
checkout under `/media/ubuntu_data`, start it from `/tmp`; that page has the launcher.

## 5. Build the Python wheel and run the checks

```bash
pip install -e PythonAPI                        # development install
uv build --wheel PythonAPI                      # -> PythonAPI/dist/spatialtwin-<version>-py3-none-any.whl
node tools/core/boot_check.mjs --frames 300     # boots a tile set and simulates at a few places
python3 tools/usd/test_usd_assets.py            # entity, material and texture checks on an export
python3 tools/usd/test_city_full_to_usd.py      # whole-city manifests and tile partitions
```

`uv` is optional: without it, `pip install -e PythonAPI` works from source. The package has no required dependencies;
`numpy` enables the array accessors.

## 6. Build the documentation site

```bash
cd docs-vitepress
npm install
npm run dev            # http://127.0.0.1:5230
npm run build          # -> docs-vitepress/.vitepress/dist
```

The site is written as tutorials, how-to guides, reference and explanation, plus features and data; the sidebar is
`docs-vitepress/.vitepress/config.mjs`.

## Adapt it

- **Another tile set.** Set `VALDRADA_TILES` to its directory; the core, the metadata tools and the exporters read the
  same layout.
- **Another port.** The core takes `--port`; `run_omniverse.py` records the port its container was started with, so
  stop it before changing the port.
- **No GPU on the build machine.** The exporters, the wheel and the docs site need no GPU; only a rendered frame does.
- **A development wheel.** `pip install -e PythonAPI` reflects source edits immediately; the wheel is for shipping.

::: warning Symlinked or mounted paths
On a checkout whose path contains a symlinked ancestor, `uv` can fail with an I/O or symlink error. Run it from `/tmp`
with `--no-config` and an explicit source path, as the export guide does. If `uv build` fails only on path resolution,
build from `/tmp` with the wheel output directed back into the checkout.
:::
