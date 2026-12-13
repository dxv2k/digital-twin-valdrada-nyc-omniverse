# Valdrada in NVIDIA Omniverse

This page exports a block of the city to OpenUSD and opens it in a local NVIDIA Omniverse (Isaac Sim 4.5): textured
facades, roofs, street trees and furniture, the distant skyline, and the simulation's traffic and pedestrians playing on
the timeline. It was built and checked on Ubuntu 22.04 with an RTX 3090 (24 GB), 62 GB of RAM and driver 555.42.

It is an export, not a port of the engine: the city is converted once into USD files under `out/usd/`, and Omniverse only
renders them. The simulation, the Python API and the sensors stay in the repository's own core; there is no
Valdrada-to-Omniverse API bridge. The scope is a 5 x 5 block of 512 m tiles around W 120th St and Amsterdam Ave
(24 tiles; the corner tile `0_-8` is not in the compiled city) plus the far-field skyline within 8 km. That block is the
default scene. The whole city is exported separately (`out/usd_full/`, `tools/usd/city_full_to_usd.py`) as one payload per
tile and loaded by the opt-in `run_omniverse.py --stream`; see `docs-vitepress/explanation/omniverse-streaming.md`. (An
earlier version of this page said NVIDIA's city pipeline caps a scene at 100 km^2: that is the bounding-box limit of
NVIDIA's Aerial Omniverse Digital Twin GIS pipeline, 25 km^2 recommended, not a Kit, RTX or USD stage limit.)

| Part | Source | Written by |
|---|---|---|
| Near tiles (buildings, roofs, ground, roads) | `client/public/tiles/t_<tx>_<tz>.bin` | `tools/usd/city_to_usd.py` (with `tile_to_usd.py`, `usd_tex.py`) |
| Street trees | the tiles' `furn` records, client tree models | `tools/usd/trees_to_usd.py` |
| Street furniture | the tiles' `furn` records, client furniture kit | `tools/usd/furniture_to_usd.py` |
| Far skyline | `client/public/tiles/far_<fx>_<fz>.bin` | `tools/usd/far_to_usd.py` |
| Vehicles | `client/public/models/fleet24/*.glb` | `tools/usd/glb_to_usd.py` |
| Pedestrians (skeletal walk) | `client/public/models/peds24`, `rb27` | `tools/usd/peds_to_usd.py` |
| Traffic and pedestrian motion | the headless core, recorded over its Python API | `tools/usd/sim_to_usd.py` |
| The stage | all of the above, a camera and a sun | `tools/usd/compose_scene.py` |

## Requirements

| Component | Requirement |
|---|---|
| OS | Linux x86-64 with glibc 2.35 or newer (tested on Ubuntu 22.04) and a desktop session for the window |
| GPU | NVIDIA RTX (tested on an RTX 3090); the full scene used 4.8 to 6.4 GiB of GPU memory |
| Driver | 535 or newer for Isaac Sim 4.5. Isaac Sim 5.1 documents 580, 6.x 595: the installer pins 4.5 so that older drivers work |
| RAM | 32 GB or more (the loaded scene held about 24 GB on the test machine) |
| Disk | about 15 GB for the Omniverse install and about 1 to 2 GB for `out/usd/` |
| Tools | Node.js 22 or newer, [uv](https://docs.astral.sh/uv/), Python 3.10 (`/usr/bin/python3.10`) for the Omniverse venv |
| Data | the compiled tiles, models and textures of [Building from source](building.md#binary-banks-tiles-models-and-textures) |

The Omniverse Launcher is deprecated and not used; Omniverse and Isaac Sim are free to use for development and
production under NVIDIA's licence. `launch.sh` sets `OMNI_KIT_ACCEPT_EULA=YES`, which is NVIDIA's documented
non-interactive acceptance: by running it you accept the licence.

## 1. Install Omniverse

Two ways; both give the same Isaac Sim 4.5 (Kit 106.5) and cache the compiled shaders so later starts are faster. The
exporters in step 2 run on the host in both cases.

**A. In a container** (nothing is installed on the host besides Docker). You need Docker with the compose plugin, the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
(`docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi` must list your GPU), a desktop session on the
same machine, and about 18 GB for the image:

```
docker compose -f tools/usd/omniverse/docker/docker-compose.yml build     # valdrada-omniverse:4.5.0, 17.8 GB, about 13 min
```

The image is built from the public `nvidia/cuda` base and installs Isaac Sim from `pypi.nvidia.com`; no NGC login is
needed. The repository is mounted read-only at `/workspace/valdrada`, and a named volume `omni-cache` keeps the shader
cache between runs. If the build cannot reach `archive.ubuntu.com` (it is unreachable from some networks), it uses the
`https://mirrors.edge.kernel.org/ubuntu` mirror; pass `APT_MIRROR=https://<mirror>/ubuntu` to choose another.

**B. On the host:**

```
OMNI_DIR=~/omniverse bash tools/usd/omniverse/install.sh
```

This installs `isaacsim[all,extscache]==4.5.0.0` (Kit 106.5, nv-usd 22.11, the RTX renderer) from `pypi.nvidia.com` into a
venv under `OMNI_DIR`, and writes a config that keeps Omniverse's caches inside that folder. Kit 106.5 ships an older
USD than the `usd-core` the exporters use, which is why every layer is plain text `.usda`.

## 2. Export the city to USD

Run everything from the repository root after `npm install` (the root and `client/`) and the data download. All commands
use `uv run --no-config --no-project`; `--no-config` stops uv from aborting on an unreadable global `uv.toml`.

```
UV="uv run --no-config --no-project"

# the sky for the dome light (Kit shows the EXR, not the .hdr)
$UV --with "opencv-python-headless<5" --with numpy python tools/usd/hdr_to_exr.py

# near tiles: 24 tile layers and the master stage, with textures (about 12 min, 270 MB of text)
$UV --with usd-core --with numpy --with pillow python tools/usd/city_to_usd.py \
    --center-lat 40.80955 --center-lon -73.95905 --radius-tiles 2 --no-furniture

# trees (about 1 min) and street furniture (about 30 s)
$UV --with usd-core --with numpy --with pillow python tools/usd/trees_to_usd.py \
    --center-lat 40.80955 --center-lon -73.95905 --radius-tiles 2
$UV --with usd-core --with numpy --with pillow python tools/usd/furniture_to_usd.py

# far skyline (about 30 s)
$UV --with usd-core --with numpy --with pillow python tools/usd/far_to_usd.py --radius-m 8000 --out out/usd/far
```

Traffic and pedestrians: record 60 s of the simulation once, then build the animated stage from the recording. The
recording step starts the headless core (no browser, no GPU) on port 2011 and needs no renderer.

```
node tools/core/serve.mjs --port 2011 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0 &
$UV --with usd-core --with numpy --with pillow --with meshoptimizer python tools/usd/sim_to_usd.py   # writes out/usd/sim/sim_recording.npz
kill %1

# vehicle models for the kinds that were recorded, then the stage from the recording (pedestrians are built by this step)
$UV --with usd-core --with numpy --with pillow --with meshoptimizer python tools/usd/glb_to_usd.py --npz out/usd/sim/sim_recording.npz
$UV --with usd-core --with numpy --with pillow --with meshoptimizer python tools/usd/sim_to_usd.py --from-npz out/usd/sim/sim_recording.npz
```

Then compose the scene:

```
$UV --with usd-core python tools/usd/compose_scene.py        # writes out/usd/scene.usda
```

`scene.usda` references the city as `/World`, the traffic as `/Sim`, and places the trees, furniture and far tiles under
the tile prims that carry the tile origins. Rerun only the steps whose inputs changed. The recording is reusable:
`sim_to_usd.py --from-npz` rebuilds the traffic stage without rerunning the simulation.

To place the block elsewhere in the city, pass another `--center-lat/--center-lon` to the tile, tree and far scripts
(and the matching centre to `sim_to_usd.py --lat --lon`), and change the camera positions in `compose_scene.py` and
`omniverse/load_scene.py`.

## 3. Open it

```
bash tools/usd/omniverse/launch.sh                   # host install (1B): opens out/usd/scene.usda on DISPLAY=:1
bash tools/usd/omniverse/docker/run.sh               # container (1A): the same scene, on the host's DISPLAY (default :0)
bash tools/usd/omniverse/docker/run.sh out/usd/other.usda   # another stage inside the repository
bash tools/usd/omniverse/docker/run.sh --shell       # a shell in the container instead of Isaac Sim
```

`docker/run.sh` allows local X clients (`xhost +local:docker`), mounts the host's X socket and starts the container with the
GPU. Run it from a terminal inside the desktop session, or set `DISPLAY` to the session's display. In the container, the
live command file below is `/tmp/valdrada-kit/cmd.py` on the host (set `VALDRADA_KIT_DIR` to move it), and captures
written there appear on the host.

Set `OMNI_DIR` if Omniverse is not in `~/omniverse` and `DISPLAY` to your desktop session. The first start compiles
shaders for 5 to 10 minutes: the window appears first, and "Isaac Sim Full App is loaded." in the Kit output means it is
up. Loading the whole scene takes a few more minutes. Run it in the background with
`nohup bash tools/usd/omniverse/launch.sh > kit.log 2>&1 &`.

The start-up script `tools/usd/omniverse/load_scene.py` creates the dome light and the sun, switches on ACES tone mapping
and ambient occlusion, selects the aerial camera `/Cam` and plays the timeline in a loop. A `DomeLight` written by
`usd-core` is ignored by Kit's RTX renderer (black sky, no ambient light), so the sky is created inside Kit instead.

In the viewport: hold the right mouse button and use W A S D to fly, F frames the selected prim, the camera menu switches
between `/Cam` (aerial) and `/Cam2` (street level along Amsterdam Ave), and the timeline controls play, pause and scrub
the 60 s of traffic.

To control Kit without restarting it, write a Python file to `/tmp/valdrada_kit_cmd.py` (override with `VALDRADA_CMD`). It
runs inside Kit when it changes, and `async def run()` is awaited; errors go to `/tmp/valdrada_kit_cmd.py.log`. For
example, a viewport capture:

```python
from omni.kit.viewport.utility import get_active_viewport, capture_viewport_to_file
async def run():
    for _ in range(120): await app.next_update_async()
    cap = capture_viewport_to_file(get_active_viewport(), "/tmp/shot.png")
    await cap.wait_for_result()
```

## Semantic labels and the rooftop highlight

`city_to_usd.py` writes no labels. Add them to the tile layers afterwards (rerun it after every `city_to_usd.py` run):

```
uv run --no-config --no-project --with usd-core python tools/usd/label_semantics.py
```

This tags `Roof_<membrane>` meshes as `rooftop`, the walls as `building`, and the rooftop equipment as `rooftop_equipment`, using
the Omniverse `SemanticsAPI` (`semantic:Semantics:params:semanticType = "class"`, `semanticData = <class>`, both `string`).
Restart Omniverse to load the labelled layers. Two scripts for the live command channel use them:

```
cp tools/usd/omniverse/highlight_roofs.py /tmp/valdrada-kit/cmd.py   # roofs orange, equipment cyan; run again to switch off
cp tools/usd/omniverse/semantic_mask.py   /tmp/valdrada-kit/cmd.py   # Replicator semantic mask of /Cam -> /tmp/valdrada-kit/semantic_*.png
```

The highlight is a material override in the session layer, so nothing is saved into the scene. The mask script writes the RGB
frame, the class-coloured mask and the id-to-class table. In the Isaac Sim 4.5 test the mask separated `rooftop` and
`building`; rooftop equipment is drawn through point instancers, which Replicator did not segment, so it stays unlabelled
in the mask. Labels can also be added by hand in the Semantics Schema Editor tab next to the Property panel.

## What it contains, and what it does not

- Facades are textured with the repository's wall textures chosen by building style, with baked windows, storefronts,
  relief (normal maps), glossy window glass, per-building variation and weathering. Roofs follow the client's membrane
  colours, with parapets, cornices, pitched roofs and rooftop equipment.
- Trees use the client's tree models and leaf textures (about 10,000 in the block); street furniture uses the client's
  kit (lamps, hydrants, signal masts, bus shelters, kiosks, stoops, fire escapes, awnings).
- Vehicles are the fleet's models with their textures; pedestrians are the photoreal walkers with a skeletal walk.
- Not carried over: the client's runtime crown shader, tree pits, bags on pedestrians, per-signal traffic lights (the core
  exposes one global signal cycle, so all signals share states and the signal markers sit at junction centres), wheel spin,
  the client's night lighting, and rain. Cars that stall in the recording are re-placed by the script (52 jumps in 60 s).
- The traffic is a recording of the repository's core, not a running co-simulation: the 60 s loop is fixed.

## Troubleshooting

| Problem | Fix |
|---|---|
| Black viewport, `Failed to initialize rtx::psodb::Context` in the log | Kit's default cache path is unwritable. `install.sh` writes `omniverse-config/omniverse.toml` and `launch.sh` points `OMNI_CONFIG_PATH` at it; check the paths inside |
| Black sky, flat dark shadows | the dome light is missing: check `out/usd/sky/partly_cloudy_clamped.exr` exists (`hdr_to_exr.py`) and `VALDRADA_SKY` |
| The city is not in view | the tiles sit about 3 km from the origin: pick `/Cam` or `/Cam2`, or select `/World` and press F |
| Container: `Omniverse Kit cannot be run as the root user` | `OMNI_KIT_ALLOW_ROOT=1` is set in `docker-compose.yml`; if you start the image yourself, pass it |
| Container: `ImportError: libgomp.so.1` or other missing libraries | rebuild the image: the Dockerfile installs the libraries Kit needs |
| Container build: `Unable to connect to archive.ubuntu.com` | the Ubuntu mirrors are unreachable from your network: build with `APT_MIRROR=https://<mirror>/ubuntu` |
| Container: no window | start `run.sh` from inside the desktop session, or set `DISPLAY`; check `xhost +local:docker` worked and `docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi` lists the GPU |
| The first container start shows a black viewport at 0 FPS for several minutes | Kit is compiling shaders into the `omni-cache` volume; later starts reuse it |
| `uv` aborts with an I/O error | an unreadable global `uv.toml`: use `--no-config` as above (`install.sh` sets `UV_NO_CONFIG=1`) |
| `ROS2 Bridge startup failed`, torch `FutureWarning`, `NEW VERSION DETECTED` | harmless |
| `hdr_to_exr.py` fails with "could not find a writer" | OpenCV 5.x has no EXR writer: keep `opencv-python-headless<5` |
| Page or app hangs and requests show `ERR_NETWORK_CHANGED` (web client) | a crash-looping Docker container creating and deleting network interfaces; stop it |
| Textures look flipped or relief inverted | the normal maps are OpenGL style (+Y up); flip the normal node's green scale to -2 and bias to 1 |
