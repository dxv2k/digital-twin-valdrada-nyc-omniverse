---
title: How to export the city to USD
kind: how-to
---

# How to export the city to USD

This writes the OpenUSD content both Omniverse paths read: `out/usd/scene.usda` for the GUI, plus the prototype layers
the live renderer draws actors from. Run the steps in order; each writes files the next one reads.

![Four export stages, from the sky texture and city tiles through labels and actor prototypes to the composed scene.usda](/diagrams/howto-hb-export-pipeline.svg)

*The whole run at a glance. Sizes are `du -sh` on this checkout: city 258 MB, trees 44 MB, furniture 4.7 MB, far 181 MB,
models 385 MB, vehicles 226 MB, walkers 289 MB; `scene.usda` itself is 18 KB because it references them. The footer is the
census of the composed stage (`tools/usd/omniverse/usd_census.md`), including the 137,774 semantic uids that overflow
Kit's table at startup.*

## Before you start

- Node.js 22+, `uv`, and `npm install` at the repository root and in `client/`.
- The compiled tiles, client models and textures from [Build the city from source](/how-to/build-from-source).
- About 1–2 GB free under `out/usd/`, and roughly 15 minutes of export time.

Nothing here needs a GPU or Kit: the exporters are plain Python on `usd-core`.

Short on time, or no compiled tiles? Download the finished `out/usd/` from the public dataset (Hugging Face, no
account, or a Google Drive zip) and check it instead of running steps 1 to 7: [Get the prebuilt USD
assets](/how-to/get-the-usd-assets).

## Start the exporters outside the repository tree

`uv` aborts when its working directory is inside `/media/ubuntu_data` on this workstation:

```text
error: failed to query metadata of symlink `/media/ubuntu_data/.venv`: Input/output error (os error 5)
```

The city, tree and far exporters resolve `client/public/...` from the current directory, so start `uv` in `/tmp` and
use this launcher, which changes directory after `uv` has started:

```bash
cat > /tmp/valrun.py <<'PY'
import os, runpy, sys
repo, script = sys.argv[1], sys.argv[2]
os.chdir(repo)
sys.path.insert(0, os.path.dirname(script))
sys.argv = sys.argv[2:]
runpy.run_path(script, run_name="__main__")
PY

cd /tmp
REPO=/media/ubuntu_data/self-project/valdrada
UV="uv run --no-config --no-project"
```

On a checkout without that broken ancestor symlink, drop the launcher and run the same script paths from the
repository root. Keep this shell: the steps below use `$REPO` and `$UV`.

## 1. Convert the sky

Kit shows EXR, not HDR, and OpenCV 5 dropped its EXR writer:

```bash
$UV --with "opencv-python-headless<5" --with numpy python "$REPO/tools/usd/hdr_to_exr.py"
```

Writes `out/usd/sky/partly_cloudy_clamped.exr`, the texture the dome light uses.

## 2. Export the near tiles

About 12 minutes and 270 MB of texture; street furniture is a separate export, hence `--no-furniture`:

```bash
$UV --with usd-core --with numpy --with pillow \
  python /tmp/valrun.py "$REPO" "$REPO/tools/usd/city_to_usd.py" \
  --center-lat 40.80955 --center-lon -73.95905 --radius-tiles 2 --no-furniture
```

Writes `out/usd/city/city.usda` and its tile layers, with shared textures in `out/usd/textures`.

## 3. Export trees, furniture and the far skyline

```bash
$UV --with usd-core --with numpy --with pillow \
  python /tmp/valrun.py "$REPO" "$REPO/tools/usd/trees_to_usd.py" \
  --center-lat 40.80955 --center-lon -73.95905 --radius-tiles 2

$UV --with usd-core --with numpy --with pillow \
  python /tmp/valrun.py "$REPO" "$REPO/tools/usd/furniture_to_usd.py"

$UV --with usd-core --with numpy --with pillow \
  python /tmp/valrun.py "$REPO" "$REPO/tools/usd/far_to_usd.py" --radius-m 8000
```

They write `out/usd/trees/`, `out/usd/furn/` and `out/usd/far/` (`far.json` included). Furniture's default tile range
is the 5 × 5 block (`--tx 0..4 --tz -8..-4`); pass both flags if you export another block.

## 4. Label the exports

`city_to_usd.py` writes no semantic labels. Run the labeller **after** all four exports above, and after any rerun of
them:

```bash
$UV --with usd-core python "$REPO/tools/usd/label_semantics.py"
```

It tags the layers in place and rewrites `tools/usd/omniverse/semantic_classes.json`, the class table the renderer and
checks read. It is idempotent; `--dry-run` prints the prims it would tag per zone (`0 would change` on a labelled
tree).

::: warning Rerun the labeller, then restart Kit
A USD export overwrites the labelled layers. Run this step again after every rerun of steps 2–3, and restart Kit:
labels are read when the stage opens.
:::

## 5. Record the traffic for the static stage

The GUI stage plays a recorded 60 s take. Start the headless core on port 2011, record, then stop it:

```bash
cd "$REPO"
env -u DISPLAY node tools/core/serve.mjs --port 2011 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0 &
cd /tmp
$UV --with usd-core --with numpy --with pillow --with meshoptimizer \
  python "$REPO/tools/usd/sim_to_usd.py"
kill %1
```

The live run writes `out/usd/sim/sim_recording.npz`. Vehicle models for the recorded kinds, then the stage from the
recording alone (no second simulation):

```bash
$UV --with usd-core --with numpy --with pillow --with meshoptimizer \
  python "$REPO/tools/usd/glb_to_usd.py" --npz "$REPO/out/usd/sim/sim_recording.npz"

$UV --with usd-core --with numpy --with pillow --with meshoptimizer \
  python "$REPO/tools/usd/sim_to_usd.py" --from-npz "$REPO/out/usd/sim/sim_recording.npz"
```

This writes `out/usd/models/models.json` and `out/usd/sim/sim.usda`. Rerun `--from-npz` instead of re-recording when
only the stage layout changed.

## 6. Build the live-renderer prototypes

The GUI viewing path reads the recorded stage. The live renderer instead reads one prototype layer per fleet kind and
the Rocketbox walker layers, which the exports above do not produce:

```bash
$UV --with usd-core --with numpy --with pillow --with meshoptimizer python "$REPO/tools/usd/vehicles_to_usd.py"
$UV --with usd-core --with numpy --with pillow --with meshoptimizer python "$REPO/tools/usd/walkers_to_usd.py"
```

Writes `out/usd/vehicles/vehicles.json` and `out/usd/walkers/manifest.json` beside their layers. `--force` rebuilds
every walker layer; without it, unchanged layers are reused.

## 7. Compose the stage

```bash
$UV --with usd-core python "$REPO/tools/usd/compose_scene.py"
```

The composed stage references the city, trees, furniture, far ring and recorded `/Sim` take, and adds the sun and the
aerial `/Cam`. The command prints the counts it wrote, for example:

```text
composed /media/ubuntu_data/self-project/valdrada/out/usd/scene.usda {'trees': 24, 'furn': 24, 'far': 44}
```

![Aerial view of the composed block in Isaac Sim: textured facades, flat roofs, a green park strip and streets with vehicles](/img/howto/hb-exported-block.jpg)

*What the composed stage looks like once Kit opens it: an aerial viewport capture from the Omniverse GUI session, camera
`/Cam` (`f_Cam.png`). Textured facades, the park strip, streets and traffic are all present; this frame is the proof that
steps 2–7 and the labelling produced a drawable block. It is a viewing-path capture, not an API frame.*

## 8. Check what exists before starting Kit

```bash
cd "$REPO"
ls out/usd/scene.usda out/usd/vehicles/vehicles.json out/usd/walkers/manifest.json
```

All three must exist. The live renderer cannot start without the two manifests, and Kit cannot open a missing stage.
The stage layout is described in [USD scene layout](/reference/usd-scene-layout). Next: [open the city in the Omniverse
GUI](/how-to/open-in-omniverse-gui), or [connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer) to serve the
Python API.

## 9. Export the whole city (optional)

`tools/usd/city_full_to_usd.py` converts every near tile of the manifest and all 261 far tiles into `out/usd_full/`, in a
process pool, as binary `.usdc` (crate 0.8.0, which Isaac Sim 4.5's USD reads). It needs the 24-tile export above for
the shared textures, models, sky and recorded traffic, which it copies once and never modifies.

```bash
cd /tmp
$UV --with usd-core --with numpy --with pillow python -u "$REPO/tools/usd/city_full_to_usd.py" --workers 8
```

It is resumable (rerun the same command), writes `out/usd_full/progress.jsonl`, lists failing tiles at the end, and takes
`--only <tile keys>`, `--bbox S,W,N,E`, `--limit N` and `--pilot N`. Every tile is ONE payload (`tiles/<key>.usda` composes
city, trees and furniture; `_night` adds the night layers), at its world origin in `scene_full.usda`, which you open with
no payloads loaded (`omni.usd.UsdContextInitialLoadSet.LOAD_NONE`). `districts.json` lists the per-district stages, each
small enough for Kit's 65,533 semantic labels. Labels are class-only (`--label-policy class`): one carrier per class per
tile, no uid per building or per instance. Building metadata is joined from `client/public/data/buildings_meta/` and can
be written later with `--meta-only`. The far tiles are written whole, with nothing cut out under the near tiles, and split
into 512 m cells (4,176, listed in `far_cells.json`) so that the streaming renderer can hide a far cell exactly while its near
tile is loaded; the district stages (149, of 10 to 36 tiles) are in `districts.json`.

Short on time or disk? The result is published as the public Hugging Face dataset `visionq-anon-2026/valdrada-nyc-usd-full`
(10.1 GB, 31,068 files): download all of it or just one district and check it with `tools/usd/fetch_usd.py --set full`,
see [Get the whole-city USD export](/how-to/get-the-whole-city-usd). How the renderer loads these tiles is in
[How the whole city loads in Omniverse](/explanation/omniverse-streaming).
