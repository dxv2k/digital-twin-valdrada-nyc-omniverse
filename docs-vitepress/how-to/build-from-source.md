---
title: How to build from source
kind: how-to
---

# How to build from source

Goal: run the client and server from a checkout, change them, and produce a release folder and the Python wheel.

![The build graph: npm toolchain and city banks feed the development stack; the same checkout feeds the release folder, the Python wheel and the static package](/diagrams/howto-build-graph.svg)

*What each command produces. The two inputs at the top are the ones people skip: without the city banks the server is
useless, and without Electron's runtime the server exits at once. The three outputs on the right are independent.*

## 1. Install the toolchain

You need Node.js 22.12 or later with npm, Python 3.8 or later, a WebGL2 GPU (Vulkan on Linux), and disk for the
binary banks (3.1 GB).

```bash
git clone https://github.com/mkturkcan/valdrada.git
cd valdrada
npm install                 # three.js, postprocessing, n8ao
(cd client && npm install)  # Vite and the client's own dependencies
(cd server && npm install)  # Electron and the packager
```

If npm skipped Electron's install script, the runtime is missing and the server cannot start:

```bash
ls server/node_modules/electron/dist/electron
(cd server && node node_modules/electron/install.js)
```

The server pins Electron 44.4.5; the client uses Vite 8.

## 2. Download the city banks

`client/public/tiles`, `models` and `textures` are not in git. The server is useless without them.

```bash
pip install -U "huggingface_hub>=1.0"
hf download mehmetkeremturkcan/valdrada --repo-type dataset --revision v0.7.1 \
    --include "Content/tiles/*" --include "Content/models/*" --include "Content/textures/*" --local-dir .cache/hf
mv .cache/hf/Content/tiles .cache/hf/Content/models .cache/hf/Content/textures client/public/
```

This fetches 3,738 files (3.1 GB). The smaller banks (`basis/`, `data/`, `fonts/`, `luts/`, `settings/`) are
committed.

## 3. Run the development stack

Three terminals, from the repository root:

```bash
cd client && npm run dev      # http://127.0.0.1:5219, strict port
cd server && npm run dev      # API on 127.0.0.1:2000, page loaded from :5219
pip install -e PythonAPI && python PythonAPI/examples/data_collection/first_frame.py
```

`npm run dev` in `server/` passes `--dev-url=http://127.0.0.1:5219`. On a headless Linux box use the explicit form;
the `=` is required or Chromium opens the URL as a page and the server window shows the wrong thing.

![The browser three.js reference frame: a loaded W 120th St and Amsterdam Ave intersection with crosswalks, traffic and pedestrians](/img/howto/build-dev-frame.jpg)

*The original project's browser reference frame (`docs/assets/guide/first_frame.jpg`), not a capture from this build.
Use it as the shape of a correct development stack: a full intersection, textures and shadows present, no missing tiles
or black meshes. A blank or half-loaded frame means the `Content/` banks are not where the server expects them.*

```bash
cd server
env -u ELECTRON_RUN_AS_NODE npx electron . --dev-url=http://127.0.0.1:5219 --headless \
    --ozone-platform=headless --use-angle=vulkan --enable-features=Vulkan
```

## 4. Rebuild the city tiles (optional)

The download is the normal path. To compile the tiles and the sky-occlusion bake from public records:

```bash
cd client
npm run fetch -- --boro 1,2,3,4,5      # NYC Open Data + NY State open data -> data/raw/ (cached)
npm run compile -- --boro 1,2,3,4,5    # -> public/tiles/, public/textures/cityao.*
```

Boroughs are `1` Manhattan, `2` the Bronx, `3` Brooklyn, `4` Queens, `5` Staten Island. The compile writes 3,532
near tiles and 261 far-field tiles, peaks at 17.7 GB resident, and the npm script already gives Node a 24 GB heap.
Optional inputs (OSM footprints, bus lanes, water tanks, roof solar, park elevation) are documented in `BUILDING.md`
and picked up from `client/data/raw/` when present.

## 5. Build the release folder

```bash
node server/build.mjs --platform win32 --link --zip
```

It packages the Electron server, runs the Vite production build into `Content/`, copies `PythonAPI/` and builds its
wheel when `uv` is installed, then writes `Docs/`, the launchers, the legal files and `RELEASE.json` under
`release/Valdrada_<version>_<platform>/`.

- `--link` hardlinks `Content/` instead of copying it; the output must be on the same volume.
- `--skip-content` reuses the previous build's `Content/`.
- `--zip` also writes `release/Valdrada-<version>-<platform>.zip`.
- `--out DIR` changes the output directory.

A Windows release folder is several GB (10.4 GB for 0.6.0) and a single archive of it was 4,113.9 MiB, over GitHub's
2 GiB per-asset limit, which is why the published release is split into four archives. `--platform linux`
cross-packages a Linux server; it is not tested for release. Every option is listed in the header of
`server/build.mjs`.

## 6. Build the Python wheel and the static package

```bash
uv build --wheel PythonAPI          # -> PythonAPI/dist/spatialtwin-<version>-py3-none-any.whl
node tools/package.mjs --zip --verify   # -> dist-package/: static client + server, one frame shot
(cd client && npm test)                 # geometry and tiling checks
```

`uv` is optional: without it, `pip install -e PythonAPI` works from source and `server/build.mjs` skips the wheel.

The static package fetches `/settings/graphics.json` from the server root, so serve it at a root path, not under a
sub-path.

## Adapt it

- **Another port.** The client is fixed at 5219 (`strictPort`); change `client/vite.config.js` and the
  `--dev-url=` value together.
- **No local GPU for the build.** The release build needs no GPU, only the Electron runtime download. Running the
  server does.
- **A prebuilt `Content/`.** Download the whole `Content/*` tree and start the server with `--content ../Content`; no
  Vite build is needed.
- **A development wheel.** `pip install -e PythonAPI` reflects source edits immediately; the wheel is for shipping.

::: warning Symlinked or mounted paths
On a checkout whose path contains a symlinked ancestor, npm and uv can fail with an I/O or symlink error. Copy the
checkout to a plain local disk for the build. If `uv build` fails only on path resolution, run it from `/tmp` with
`--no-config` and an explicit source path.
:::
