---
title: How to export the city to USD
kind: how-to
---

# How to export the city to USD

The scripts in `tools/usd/` convert the compiled city in `data/` into the OpenUSD files under `out/usd/` that Kit opens: the stage `out/usd/scene.usda`, plus the vehicle and walker prototype layers the live renderer draws actors from. They are plain Python on `usd-core`; nothing here needs a GPU or Kit. Run the steps in order: steps 4 and 7 read the layers that steps 2, 3 and 5 wrote. `compose_scene.py` does not read the sky EXR (step 1) or the prototypes (step 6); `run_omniverse.py` and Kit read those at run time.

```mermaid
flowchart TD
  H["1 hdr_to_exr.py<br/>sky/*.exr"]
  C["2 city_to_usd.py<br/>city/"]
  T["3 trees_to_usd.py, furniture_to_usd.py, far_to_usd.py<br/>trees/ furn/ far/"]
  L["4 label_semantics.py<br/>tags city, trees, furn, far"]
  R["5 serve.mjs + sim_to_usd.py<br/>sim/sim_recording.npz"]
  M["5 glb_to_usd.py<br/>models/"]
  S["5 sim_to_usd.py --from-npz<br/>sim/sim.usda"]
  P["6 vehicles_to_usd.py, walkers_to_usd.py<br/>vehicles/ walkers/"]
  Q["7 compose_scene.py<br/>scene.usda"]
  K["run_omniverse.py, load_scene.py<br/>read at run time"]
  C --> L
  T --> L
  R --> M --> S
  L --> Q
  S --> Q
  H --> K
  P --> K
  Q --> K
```

`compose_scene.py` references `city/`, `trees/`, `furn/`, `far/` and `sim/sim.usda` from `scene.usda`. `run_omniverse.py` additionally needs `vehicles/vehicles.json` and `walkers/manifest.json` unless you pass `--no-actors`.

Skip all of this by downloading the finished `out/usd/` (Hugging Face, no account, or a Google Drive zip) and checking it: [Get the prebuilt USD assets](/how-to/get-the-usd-assets).

## Prerequisites

- Node.js 20 or newer, `uv`, and `npm install` at the repository root (step 5 runs the core).
- The compiled tiles, models and textures in `data/` from [Build the city from source](/how-to/build-from-source).
- About 1.5 GB free under `out/usd/`.

## Start the exporters outside the repository tree

If `uv` aborts with this error because a parent directory of your working directory holds an unreadable `.venv`:

```text
error: failed to query metadata of symlink `/media/ubuntu_data/.venv`: Input/output error (os error 5)
```

start `uv` in `/tmp` ([Fix port and uv errors](/how-to/fix-port-and-uv-errors#uv-fails-inside-the-repository) has the cause). The city, tree and far exporters read `data/...` relative to the current directory, so use this launcher, which changes directory after `uv` has started:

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
REPO=/path/to/valdrada       # your checkout
UV="uv run --no-config --no-project"
```

Where `uv` starts normally, drop the launcher: run `uv run --with ... python tools/usd/<script>.py` from the repository root, as in [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer#_0-one-time-setup). Keep this shell: the steps use `$REPO` and `$UV`.

## 1. Convert the sky

Kit shows EXR, not HDR, and OpenCV 5 dropped its EXR writer:

```bash
$UV --with "opencv-python-headless<5" --with numpy python "$REPO/tools/usd/hdr_to_exr.py"
```

It reads `data/textures/hdri/kloofendal_48d_partly_cloudy_puresky.hdr`, resizes it to 2048 x 1024, clamps each channel at 20 (`--clamp`; the sun disc reaches about 75,000, and the scene has its own sun light) and writes `out/usd/sky/partly_cloudy_clamped.exr`, the dome light's texture. Check: `ls "$REPO/out/usd/sky/partly_cloudy_clamped.exr"`.

## 2. Export the near tiles

```bash
$UV --with usd-core --with numpy --with pillow \
  python /tmp/valrun.py "$REPO" "$REPO/tools/usd/city_to_usd.py" \
  --center-lat 40.80955 --center-lon -73.95905 --radius-tiles 2 --no-furniture
```

For each tile within 2 tiles of the centre it writes `out/usd/city/<tx>_<tz>.usda` in tile-local metres, and `out/usd/city/city.usda`, whose `/World/Tiles/T<tx>_<tz>` prims carry the tile's origin translate and payload that tile layer. Shared textures go to `out/usd/textures`. It then reopens `city.usda`, loads every payload, and checks origins, bounding boxes, shared edges of neighbouring tiles, and that every texture path resolves (printed under `== verification ==`; the run ends with `master stage: <path>`). `--no-furniture` leaves out the street-furniture instancers, which step 3 writes from models.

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

| Script | Writes | Notes |
|---|---|---|
| `trees_to_usd.py` | `out/usd/trees/` | same centre and `--radius-tiles` as step 2 |
| `furniture_to_usd.py` | `out/usd/furn/` | default tile range `--tx 0..4 --tz -8..-4` (the 5 x 5 block); pass both flags for another block |
| `far_to_usd.py` | `out/usd/far/`, with `far.json` | far skyline tiles within `--radius-m` 8000 of the centre, buildings inside the near area dropped |

Check: `ls "$REPO/out/usd/far/far.json" "$REPO/out/usd/trees" "$REPO/out/usd/furn"` finds the far index and the two folders' layers.

## 4. Label the exports

The layers from steps 2 and 3 carry no semantic labels. `label_semantics.py` writes the class of each prim (`building`, `road`, `sidewalk`, `vegetation`, `street_light`, and so on) onto the layers of `city/`, `trees/`, `furn/` and `far/` as an Omniverse `SemanticsAPI` instance. It reads the class names from `tools/usd/omniverse/semantic_classes.json`. Run it after all of steps 2 and 3, and again after any rerun of them:

```bash
$UV --with usd-core python "$REPO/tools/usd/label_semantics.py"
```

It is idempotent. `--dry-run` prints the counts without writing (zero changes on a labelled tree); `--zones city,trees` limits the zones.

::: warning Rerun the labeller, then restart Kit
An export overwrites the labelled layers, so rerun this step after every rerun of steps 2 and 3. Kit reads labels when the stage opens, so restart Kit after relabelling.
:::

## 5. Record the traffic for the static stage

The stage that the GUI plays contains a recorded 60 s take of traffic and pedestrians. `sim_to_usd.py` connects to a core, spawns 100 vehicles and 60 walkers (`--vehicles`, `--walkers`) around W 120th St and Amsterdam Ave, runs 100 warm-up ticks, then records 1,200 ticks at 20 Hz. Start a core on port 2011, record, stop the core:

```bash
cd "$REPO"
node tools/core/serve.mjs --port 2011 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0 &
cd /tmp
$UV --with usd-core --with numpy --with pillow --with meshoptimizer \
  python "$REPO/tools/usd/sim_to_usd.py"
kill %1
```

This writes `out/usd/sim/sim_recording.npz` and `out/usd/sim/sim.usda`. A vehicle that stands under 0.15 m/s for more than 21 s (`--recycle-after`) with nothing within 6 m ahead is moved to a free spawn point and the jump is recorded. Next, vehicle model layers for the recorded vehicle kinds, then the stage rebuilt from the recording alone with no second simulation:

```bash
$UV --with usd-core --with numpy --with pillow --with meshoptimizer \
  python "$REPO/tools/usd/glb_to_usd.py" --npz "$REPO/out/usd/sim/sim_recording.npz"

$UV --with usd-core --with numpy --with pillow --with meshoptimizer \
  python "$REPO/tools/usd/sim_to_usd.py" --from-npz "$REPO/out/usd/sim/sim_recording.npz"
```

`glb_to_usd.py` writes `out/usd/models/<model>.usda` and `models.json`; `--from-npz` rewrites `sim/sim.usda`. Rerun `--from-npz` instead of re-recording when only the stage layout changed.

## 6. Build the live-renderer prototypes

The live renderer draws actors from one prototype layer per vehicle kind and one per Rocketbox walker body, not from the recorded take:

```bash
$UV --with usd-core --with numpy --with pillow --with meshoptimizer python "$REPO/tools/usd/vehicles_to_usd.py"
$UV --with usd-core --with numpy --with pillow --with meshoptimizer python "$REPO/tools/usd/walkers_to_usd.py"
```

They write `out/usd/vehicles/vehicles.json` and `out/usd/walkers/manifest.json` beside their layers. `vehicles_to_usd.py --only <kinds>` converts some kinds; `walkers_to_usd.py --force` rebuilds every walker layer, otherwise a layer whose recorded build matches is reused.

## 7. Compose the stage

```bash
$UV --with usd-core python "$REPO/tools/usd/compose_scene.py"
```

It writes `out/usd/scene.usda` (Y up, 20 time codes per second, frames 0 to 1199): `/World` references `city/city.usda`, each tile gets its `Trees` and `Furniture` layers, `/World/Far/F<key>` references the far tiles, `/Sim` references `sim/sim.usda`, and it adds `/Cam` (the aerial camera), the distant light `/Sun` and the dome `/Sky` (a placeholder: `load_scene.py` builds the dome Kit draws). It prints the counts it wrote:

```text
composed /path/to/valdrada/out/usd/scene.usda {'trees': 24, 'furn': 24, 'far': 44}
```

![Aerial view of the composed block in Isaac Sim: textured facades, flat roofs, a green park strip and streets with vehicles](/img/howto/hb-exported-block.jpg)

*The composed stage opened in the Omniverse GUI, camera `/Cam`: textured facades, the park strip, streets and recorded traffic.*

## 8. Check what exists before starting Kit

```bash
cd "$REPO"
ls out/usd/scene.usda out/usd/vehicles/vehicles.json out/usd/walkers/manifest.json
```

All three must exist: `run_omniverse.py` refuses to start without them (the two manifests are not needed with `--no-actors`). The size of every folder of the published export is in the table of [Get the prebuilt USD assets](/how-to/get-the-usd-assets#what-is-in-it); a locally built folder is a little different (for example, a local `models/` also holds the CARLA pedestrian bank, which is not published). `scene.usda` itself is 18 KB because it only references these folders.

The published folder also holds `night/` (the night overlay) and three more sky presets in `sky/` (golden, dusk and night). Steps 1 to 7 do not write them. `tools/usd/sky_presets.py` writes the four sky EXRs (`$UV --with "opencv-python-headless<5" --with numpy python "$REPO/tools/usd/sky_presets.py"`; existing files are kept unless `--force`), and the `block` subcommand of `tools/usd/night_windows.py` (`--tiles <city dir> --out <dir>`) builds a night overlay over a directory of tile layers. Whether those two commands reproduce the published `night/` file for file is unconfirmed. The layer layout is in [USD scene layout](/reference/usd-scene-layout). Next: [open the city in the Omniverse GUI](/how-to/open-in-omniverse-gui), or [connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer).

## 9. Export the whole city (optional)

`tools/usd/city_full_to_usd.py` converts every near tile of the tile manifest and all 261 far tiles into `out/usd_full/` as binary `.usdc` layers (crate 0.8.0, which Isaac Sim 4.5's USD reads), in a process pool. It copies the shared textures, models, sky and recorded traffic once from the `out/usd/` export above and never modifies it, so run steps 1 to 7 first.

```bash
cd /tmp
$UV --with usd-core --with numpy --with pillow python -u "$REPO/tools/usd/city_full_to_usd.py" --workers 8
```

```mermaid
flowchart LR
  A["city_full_to_usd.py<br/>process pool, --workers 8"] --> B["per tile: city/, trees/, furn/, night/<br/>and meta/KEY.json"]
  A --> C["far/: 261 far tiles"]
  B --> D["tiles/KEY.usda, KEY_night.usda"]
  D --> E["scene_full.usda<br/>one payload per tile"]
  D --> F["districts/NAME.usda<br/>149 stages of 10 to 36 tiles"]
  C --> E
```

| Output | Content |
|---|---|
| `tiles/<key>.usda` | one payload per tile: composes `city`, `trees` and `furn` layers; `_night` adds the night layers |
| `scene_full.usda` | every near tile and every far tile at its world origin, one payload each. Open it with no payloads loaded (`omni.usd.UsdContextInitialLoadSet.LOAD_NONE`) |
| `districts.json`, `districts/` | 149 stages, each at most 36 tiles and at most `--uid-budget` (60,000) semantic uids, small enough for Kit's limit of 65,533 labels |
| `far_cells.json` | the far tiles split into 4,176 cells of 512 m, so the streaming renderer hides a far cell exactly while its near tile is loaded; the far tiles themselves have nothing cut out under the near tiles |
| `meta/<key>.json` | per-tile statistics and uid count; also the marker that the tile is done |
| `progress.jsonl` | one row per finished tile |

Labels are class-only (`--label-policy class`): one carrier per class per tile, no uid per building or instance. Building metadata is joined from `data/data/buildings_meta/` while converting, or written later with `--meta-only`.

The run is resumable: rerun the same command and finished tiles are skipped. Failing tiles are listed at the end and the run continues. Selection flags: `--only <tile keys>`, `--bbox S,W,N,E`, `--limit N`, `--pilot N`, `--no-far`, `--far-only`, `--force`, `--stages-only`.

The result is published as the Hugging Face dataset `visionq-anon-2026/valdrada-nyc-usd-full` (10.1 GB, 31,068 files). Download all or one district with `tools/usd/fetch_usd.py --set full`: [Get the whole-city USD export](/how-to/get-the-whole-city-usd). How the renderer loads these tiles: [How the whole city loads in Omniverse](/explanation/omniverse-streaming).

## If it fails

| Symptom | Cause and fix |
|---|---|
| `uv` aborts with `Input/output error (os error 5)` | A parent directory holds an unreadable `.venv`; start `uv` in `/tmp` as above. |
| `FileNotFoundError` for `data/tiles/...` | The script ran with another working directory. Use the launcher, or run from the repository root. |
| `ModuleNotFoundError: pxr` | `usd-core` is missing; keep `--with usd-core` in the command. |
| `sim_to_usd.py` cannot connect | No core on port 2011; start it as in step 5 and wait for `world ready`. |
| Labels missing in Kit after a rerun | Run step 4 again and restart Kit. |
| `compose_scene.py` fails to open a layer | A step before it did not finish; check that `city/city.usda`, `far/far.json` and `sim/sim.usda` exist. |
