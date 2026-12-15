<p align="center"><img src="docs/assets/figures/hero.jpg" alt="A simulator frame at W 125th St and Lenox Ave in Harlem, with its semantic segmentation and depth" width="100%"></p>

# Valdrada

Valdrada is a city-scale digital twin of New York City compiled from public municipal records: a headless simulation
core with a TCP API, a Python client modelled on CARLA, and a renderer for NVIDIA Omniverse / Isaac Sim.

```mermaid
flowchart LR
  S["your script on the host<br/>import spatialtwin"] -->|"API, 127.0.0.1:2000"| C
  subgraph DC["docker compose up -d (both containers on the host network)"]
    C["core<br/>node:22-slim<br/>core/serve.mjs"]
    K["renderer<br/>valdrada-omniverse:4.5.0<br/>Isaac Sim 4.5, kit_host.py"]
    P["preflight<br/>runs once: stale /dev/shm semaphore"]
  end
  K -->|"render protocol, same port"| C
  P -.->|"before the renderer starts"| K
  D[("data/<br/>tiles, models, textures")] -->|"read-only"| C
  U[("out/usd/<br/>scene.usda")] -->|"read-only"| K
  H[("Hugging Face dataset<br/>visionq-anon-2026/valdrada-nyc")] -->|"./fetch core"| D
  H -->|"./fetch scene"| U
```

## Quick start

You need Linux x86-64, an NVIDIA RTX GPU with driver 550 or newer (measured on a 24 GB RTX 3090), Docker with the compose
plugin and the NVIDIA Container Toolkit, [`uv`](https://docs.astral.sh/uv/), about 32 GB of RAM and about 25 GB of free disk.
No Node.js, no `npm install` and no Hugging Face account or token. Two programs make the simulator: the **core** (Node,
simulates the city, answers the API) and the **renderer** (Isaac Sim 4.5 in Docker, draws the pixels). `docker compose up -d`
starts both on one TCP port; the folders they read are mounted read-only (diagram above).

**1. Clone** (120 MB, seconds).

```bash
git clone https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse.git valdrada && cd valdrada
```

**2. Get the city for the core** (4.84 GB in 4,980 files, 44 minutes measured anonymously; folder `core-data/` of the dataset
[visionq-anon-2026/valdrada-nyc](https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc), a byte-for-byte mirror of the
upstream Valdrada data at v0.7.1): the compiled tiles, models and textures land in `data/`, verified against the manifest.

```bash
./fetch core
```

**3. Get the OpenUSD scene for the renderer** (1.49 GB, 1,732 files, 14 minutes measured anonymously; folder `usd-block/`): the Harlem block goes to
`out/usd/`, verified against its manifest.

```bash
./fetch scene
```

**4. Start both programs** (the first time: about 13 minutes to build the 17.8 GB Omniverse image, a few seconds for the
core's; afterwards the command returns in about 10 s).

```bash
docker compose up -d
```

**5. Wait for the renderer** (Kit opens the stage: 9 to 13 minutes, 10 min 48 s measured from `up` to attached; its log is
silent for most of that: `docker compose logs -f renderer`). Then a first image (11 s on a warm renderer; the very first
capture of a fresh renderer takes 1 to 3 minutes more while Kit compiles materials):

```bash
uv run --with-editable PythonAPI --with numpy python PythonAPI/examples/tutorials/tutorial_first_frame.py
# writes out/tutorial-first-frame/rgb.png: W 120th St & Amsterdam Ave
```

The same connection in three lines, for your own scripts:

```python
import spatialtwin
client = spatialtwin.Client("127.0.0.1", 2000)
print(client.wait_for_renderer(timeout=1200))     # returns once the Omniverse renderer is attached
```

**6. Stop.**

```bash
docker compose down
```

Starting the renderer accepts NVIDIA's Omniverse licence agreement for you. Nothing else is installed on the host:
`pip install -e PythonAPI numpy` instead of `uv run --with-editable` also works.

**Settings** are environment variables (or a `.env` file next to `docker-compose.yml`): `PORT=2000`, `START_LAT=40.80955`,
`START_LON=-73.95905`, `SEED=1`, `STREAM=0` (`STREAM=1`: the whole city, below), `RENDERER_ARGS=""` (more `kit_host.py`
flags, for example `--subframes 1`) and `CLEAN_SHM=0`. `PORT=2012 docker compose up -d` moves both programs to another
port; `docker compose up -d core` starts the core alone; `docker compose ps` shows the state.

### The dataset

One public dataset, [`visionq-anon-2026/valdrada-nyc`](https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc), with four
folders. No account, no token. `./fetch` downloads a folder, verifies every file against the folder's `MANIFEST.json` and
resumes after an interruption (run the same command again). `./fetch <part> --check [--deep]` verifies what is on disk
without a network. Hugging Face rate-limits anonymous clients (HTTP 429) when a download is many small files: the tools
print `Rate limited. Waiting ...` and retry, so a run can pause for minutes (measured anonymously, one after the other, no token: `core` 43 min 58 s,
`scene` 13 min 58 s, `city --district manhattan_010` (973 files) 8 min 56 s, `buildings` 4 min 30 s). A free read token, exported as `HF_TOKEN`,
raises the limit; nothing else changes.

```text
visionq-anon-2026/valdrada-nyc          ./fetch ...         local folder
  usd-block/      1,732 files   1.49 GB   scene           -> out/usd/
  usd-city/      31,068 files   10.1 GB   city            -> out/usd_full/   (one district: city --district NAME)
  building-meta/    275 files   86 MB     buildings       -> data/data/buildings_meta/
  core-data/      4,980 files   4.84 GB   core            -> data/tiles, data/models, data/textures
  README.md  CITATION.cff  LICENSES/                      the dataset card, how to cite, the licence texts
```

| Folder | What | Size | Fetch it |
|---|---|---|---|
| `usd-block/` | OpenUSD scene of the 24-tile Harlem block (`out/usd/`) | 1.49 GB | `./fetch scene` |
| `usd-city/` | OpenUSD export of the whole city (`out/usd_full/`) | 10.1 GB; one district 0.2 to 0.6 GB | `./fetch city` or `./fetch city --district manhattan_010` (list: `./fetch city --list-districts`) |
| `building-meta/` | name, BIN, BBL, address, class, year, floors and footprint of all 1,085,937 buildings (`data/data/buildings_meta/`; the 24 Harlem block tiles are in git already) | 86 MB | `./fetch buildings` (the block only: `./fetch buildings --tiles block`) |
| `core-data/` | the core's compiled tiles, models and textures (`data/`) | 4.84 GB | `./fetch core` |

`./fetch all` fetches the four (about 17 GB). The dataset card, with the sources, licences and how to cite, is the
[README of the dataset](https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc).

The Harlem block scene is also one zip on Google Drive, the same files as `usd-block/` (checked against the same
`MANIFEST.json`): download `valdrada-nyc-usd-public.zip` from
<https://drive.google.com/drive/folders/1F6NvMw2Fwd-acIyqBv4nPoAvSmLCvcSf>, then
`unzip valdrada-nyc-usd-public.zip -d out/ && ./fetch scene --check`. Or build the scene from the tiles of
step 2 in about 15 minutes: [Export the city to USD](docs/how-to/export-usd.md). Details and licences:
[Get the prebuilt USD assets](docs/how-to/get-the-usd-assets.md). The published scene leaves out the CARLA
pedestrian bank (Epic Games' MetaHuman terms); pedestrians are the Microsoft Rocketbox set (MIT). Keep its `LICENSES/` folder
with the files (© OpenStreetMap contributors, ODbL 1.0; CC BY models).

**The whole city.** Fetch one district or everything, then start with `STREAM=1`; the renderer streams tiles around the
camera instead of loading them all:

```bash
./fetch city --district manhattan_010                                                              # Midtown / Times Square, in out/usd_full/
STREAM=1 docker compose up -d                                                                      # opens out/usd_full/scene_full.usda
bash renderer/docker/run.sh out/usd_full/districts/manhattan_010.usda                    # or open one district in an Isaac Sim window
```

Details, the master stage and what streaming needs: [Get the whole-city USD export](docs/how-to/get-the-whole-city-usd.md).
Same licence terms as the block (CARLA pedestrian bank not included, `LICENSES/` travels with the files).

**The launcher instead of compose.** `./start` (also `npm start`; `./start --status` or `npm run status`; `./start --stop` or
`npm run stop`) runs the core as a process on the host and the renderer in Docker, then waits until the renderer is attached.
It needs Node.js 20 or newer and `npm install`. It also refuses to start when another Kit is running, the GPU has under
8 GiB free or the port is taken, and `./start --stream --start-lat 40.7 --start-lon -73.99` takes the start position as
flags. It is `renderer/run_omniverse.py`; flags after `--` go to the renderer. Do not run both at once: one Kit
at a time. Full guide: [Connect Python to the Omniverse renderer](docs/how-to/run-omniverse-renderer.md).

To look at the scene in the Isaac Sim window instead: `bash renderer/docker/run.sh`.

### Run the core alone

Map, actor, traffic, signal and building queries need no GPU and no renderer:

```bash
docker compose up -d core                                    # in a container, nothing to install
npm install && node core/serve.mjs --port 2000 --seed 1 --idle-fps 0      # or on the host (Node 20+)
```

Sensors then answer `needs_renderer` by design; attach a renderer when a script asks for pixels.

## What is in this branch

This branch keeps the simulation and its data products, and nothing else:

- **`sim/`** — the city as typed records: buildings, streets, lanes, signals, vehicles, pedestrians and perception.
  It is plain JavaScript/Three.js geometry (colliders, ground classes, meshes built in memory); it draws nothing.
- **`core/`** and **`core/serve.mjs`** — the headless host. It runs the simulation, serves the `valdrada` wire
  protocol on TCP (default `127.0.0.1:2000`) and routes sensor captures to an attached renderer.
- **`PythonAPI/spatialtwin`** — the Python client: synchronous stepping, actor control, sensors, map and building
  queries. `import valdrada` remains as a deprecated alias.
- **`export/`** — the OpenUSD exporters and the Omniverse renderer (`valdrada_omni`): a static 24-tile block of
  Harlem by default, or the whole city with `--stream`.
- **`metadata/`** — the city-wide building records (name, use, class, BIN, BBL, address) joined to the tiles.
- **`data/`** — the compiled city and its runtime banks (tiles, models, textures, fonts, LUTs, data). The large banks
  are downloaded, not committed.

The three.js browser client, the Unreal Engine client, Blender/offline rendering, the Electron server and the
Hugging Face Space are not part of this branch. Their descriptions survive in the docs only where they explain a
design decision that the remaining system still makes.

| | |
|---|---|
| Coverage | All five boroughs: 1,085,937 buildings in 3,532 near tiles of 512 m and 261 far tiles of 2,048 m |
| Buildings | Every NYC Building Footprint, gap-filled from OpenStreetMap and joined to PLUTO (use, class, floors, year), facade filings and a city-wide metadata sidecar with name, BIN, BBL and address |
| Streets | NYC Street Centerline: widths, lanes, direction, speed limits and grade separation become the carriageway, kerbs, sidewalks, markings and a routable lane graph |
| Simulation | IDM car following with signal phases and turn planning; pedestrians on the sidewalk graph; the NYC fleet; the 1 train and Metro-North |
| Sensors | RGB, semantic segmentation (Cityscapes-compatible classes), instance segmentation with visible and amodal boxes, occlusion, 3D poses, metric depth |
| Interfaces | The core's TCP API and `spatialtwin`; OpenUSD export of the block and of the whole city; the Omniverse renderer over `valdrada.render/0` |
| Building metadata | `World.get_buildings` / `get_building` / `get_building_at`: 5,845 buildings in the block, 3,532 shards city-wide, answered by the core with no renderer |

Links:

- Documentation: [`docs/`](docs/) (VitePress; run it with `npx vitepress dev docs`)
- The one dataset (OpenUSD scenes, building records, the core's tiles, models and textures; card with sources, licences and
  citation): <https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc>. Its `core-data/` mirrors the upstream dataset
  <https://huggingface.co/datasets/mehmetkeremturkcan/valdrada> at v0.7.1.
- OpenUSD scene of the Harlem block for Omniverse (1,732 files, 1.49 GB; the same files in both places):
  [Hugging Face, folder `usd-block/`](https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc/tree/main/usd-block) ·
  [Google Drive zip](https://drive.google.com/drive/folders/1F6NvMw2Fwd-acIyqBv4nPoAvSmLCvcSf?usp=sharing)
- The project is derived from [mkturkcan/valdrada](https://github.com/mkturkcan/valdrada), the upstream Valdrada;
  its MIT code and the attribution and licence obligations in [LICENSING.md](LICENSING.md) and
  [ACKNOWLEDGEMENTS.md](ACKNOWLEDGEMENTS.md) apply to this branch.

## How it works

![From public records to ground truth: records, compiled tiles, the render and its labels for one block of Harlem](docs/assets/figures/pipeline.jpg)

Compiled records arrive as binary tiles; the core streams them around the spectator, steps the traffic and pedestrian
simulation, and answers the Python API. A renderer client is a second connection to the same port: it announces the
outputs it draws in `render.hello`, receives `render.load`, `render.state` and `render.capture`, and returns pixels,
depth and labels, which the core hands back as sensor events. The core never loads a mesh or draws; the renderer never
moves an actor or changes a class. That seam is what lets the same script run against the core alone (sensors answer
`needs_renderer`) and against the Omniverse renderer.

![Public records are compiled into binary tiles; the core streams and simulates them; a renderer draws the state and the Python API drives the core over TCP](docs/assets/figures/architecture.png)

```
sim/        simulation modules (city, world, sim, shared, api, game, core): the compiled city, the
            traffic and pedestrian models, the API bridge, perception and the renderer loop
core/       headless host: serve.mjs (the TCP server), API session, renderer hub, streaming, takes; checks/
renderer/   the Omniverse renderer: run_omniverse.py (the ./start launcher), valdrada_omni/, docker/; tests/, experiments/ and scripts/ (map: renderer/README.md)
export/     OpenUSD exporters, the dataset push tool and the USD fetch and verify script
metadata/   building records: fetch, build and pack the city-wide sidecar
fetch       ./fetch core | scene | city | buildings | all: downloads the dataset and verifies it (core/fetch_data.py among others)
build/      everything that only rebuilds data: the compile pipeline, asset, tree and landmark builders, probes
data/       the compiled city and runtime banks; tiles, models and textures are downloaded (BUILDING.md)
PythonAPI/  the `spatialtwin` Python client, examples and tutorials
docs/       the documentation site (VitePress)
```

See [BUILDING.md](BUILDING.md) for the node and Python toolchain, the tile download, the USD export and the wheel.

## Python API

```python
import spatialtwin
from spatialtwin import Location, Rotation, Transform

client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

# tiles stream around the spectator: place it, then wait for the area to load
m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)            # W 120th St & Amsterdam Ave
world.get_spectator().set_transform(Transform(here + Location(-40, -40, 35), Rotation(pitch=-30, yaw=45)))
world.wait_until_loaded()

lib = world.get_blueprint_library()
junction = m.get_junctions(center=here, radius=60)[0]
taxi = world.spawn_actor(lib.find("vehicle.taxi2"), m.get_spawn_points(center=junction.location, radius=90)[0])
taxi.set_autopilot(True, route=["straight", "right"])

# instance segmentation with per-object labels (visible and amodal boxes, occlusion, 3D pose), behind the taxi
bp = lib.find("sensor.camera.instance_segmentation")
bp.set_attribute("amodal", 8)                    # amodal box and occlusion for the 8 largest objects
cam = world.spawn_actor(bp, Transform(Location(-6.5, 0, 3.0), Rotation(pitch=-12)), attach_to=taxi)
cam.listen(lambda image: print(image.frame, [(l.class_name, l.bbox, l.occlusion) for l in image.labels]))

for _ in range(100):
    world.tick()
```

Frames are ENU metres (x east, y north, z up); attachment offsets are x forward, y left, z up. The
[tutorials](docs/tutorials/index.md) go from a first connection to a recorded dataset, with one script per
step in [PythonAPI/examples/tutorials/](PythonAPI/examples/tutorials/). The full reference is the
[tutorials and Python API pages](docs/reference/python-api/index.md); the language-independent wire protocol
is in [docs/reference/wire-protocol.md](docs/reference/wire-protocol.md).

![RGB, semantic segmentation, instance segmentation with visible and amodal boxes, and depth for one step at W 120th St and Amsterdam Ave](docs/assets/figures/sensors.jpg)

## Whole-city streaming in Omniverse

The default scene is one block: 24 tiles of 512 m (about 2.5 km × 2.5 km of Morningside Heights and Harlem, 5,845
buildings) with a low-detail skyline ring; a camera outside it sees only the ring. The whole city is exported too,
3,532 near tiles and 261 far tiles, as 149 district stages and a master stage `scene_full.usda`, 31,068 files,
10.1 GB (`./fetch city`, above).

The streaming renderer that loads and unloads tiles around the cameras is opt-in
(`run_omniverse.py --stream --start-lat … --start-lon …`) and newer than the block scene: on Kit (RTX 3090,
1280 × 720) it was driven twice around seven places in all five boroughs, 14 consecutive teleports with every capture
drawn, pedestrians and an API vehicle drawn at every place, a fresh teleport taking minutes (120 to 215 s with actors,
65 to 75 s without). Static scenery has class labels only, and a cold start takes about 8 minutes. The numbers, the
evidence and the limits are in [How the whole city loads in Omniverse](docs/explanation/omniverse-streaming.md).

- What the Omniverse backend does and does not serve: [The Omniverse renderer](docs/features/omniverse-renderer.md).
- Status and open risks, including the comparison with the removed Unreal client:
  [status](docs/explanation/omniverse-status-and-risks.md).
- Design: [Why the Omniverse backend is built this way](docs/explanation/omniverse-design.md).

## Building metadata

The tile record carries geometry and a 44-byte building record, not names, BINs or BBLs. A city-wide sidecar
(`data/buildings_meta/`, one shard per tile) is joined to the compiled buildings by `(tile, index)`, and the core
answers it without a renderer:

```python
import spatialtwin

world = spatialtwin.Client("127.0.0.1", 2000).get_world()
here = world.get_map().geolocation_to_location(40.8075, -73.9626)
for b in world.get_buildings(near=here, radius=150, limit=5):
    print(b.id, b.name, b.landuse, b.bldgclass, b.bin, b.bbl)
print(world.get_building_at(here))               # the building under a point
```

Install the sidecar with `./fetch buildings` (3,532 shards, public dataset, no account) or rebuild it with
`metadata/build_building_meta.py`; the fields, their coverage and
their caveats are in [What we know about each building](docs/data/building-metadata.md).

## Data sources

Every dataset, its ID and the tile, API or USD field it becomes is listed in
[Data sources and provenance](docs/data/sources.md); the compiled city and the runtime banks are described
in [BUILDING.md](BUILDING.md). Nothing about the city is drawn from an unrecorded source.

## Licensing

- **Code:** MIT ([LICENSE](LICENSE)); the project derives from the upstream Valdrada by Mehmet Kerem Turkcan.
- **Documentation and figures:** CC BY 4.0.
- **Compiled city:** ODbL 1.0, because it contains data derived from OpenStreetMap. Images and labels rendered from it
  may be used under any terms with the attribution "© OpenStreetMap contributors".
- **Vehicle, prop and pedestrian models:** CC BY 4.0, from the CARLA Simulator; the Rocketbox pedestrian set
  (`models/peds24/rb27/`) is MIT, from the Microsoft Rocketbox Avatar Library. The NYC buses, service and delivery
  vehicles and the street trees are original models (CC BY 4.0); two vehicle bodies, the Angel of the Waters and the
  Statue of Liberty derive from CC BY 4.0 scans and models credited in ACKNOWLEDGEMENTS.md.
- **Textures and skies:** CC0, from Poly Haven and ambientCG. **Typefaces:** SIL OFL 1.1 and Apache 2.0.

The photoreal pedestrians contain components created with Epic Games' MetaHuman. The MetaHuman licence does not allow
using MetaHuman characters to build or enhance a database or to train or test AI models. For datasets, training and
evaluation, start the renderer with `--pedestrians procedural`, which uses the built-in procedural pedestrians instead.

[LICENSING.md](LICENSING.md) gives the licence of every component, including the MetaHuman notice.
[ACKNOWLEDGEMENTS.md](ACKNOWLEDGEMENTS.md) lists the required attributions, and
[Licensing and data](docs/data/licensing.md) states the same terms for the documentation site.

## Citation

Valdrada is developed and maintained by Mehmet Kerem Turkcan. If you use Valdrada, the compiled city or imagery
rendered with it, please cite Valdrada itself:

```bibtex
@software{turkcan2026valdrada,
  author  = {Turkcan, Mehmet Kerem},
  title   = {{Valdrada}: a real-data, real-time digital twin of New York City},
  year    = {2026},
  version = {0.7.1},
  url     = {https://github.com/mkturkcan/valdrada}
}
```

The datasets are derived from Valdrada: the `core-data/` folder of the Hugging Face dataset
[`visionq-anon-2026/valdrada-nyc`](https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc) is a byte-for-byte mirror of the
tiles, models and textures of the upstream dataset
[`mehmetkeremturkcan/valdrada`](https://huggingface.co/datasets/mehmetkeremturkcan/valdrada) at v0.7.1 (Valdrada by Mehmet Kerem
Turkcan, <https://github.com/mkturkcan/valdrada>), and the USD scenes and building records are compiled from it. Cite Valdrada
as above; the dataset card lists every other source with its licence and attribution (NYC Open Data, OpenStreetMap, CARLA,
Microsoft Rocketbox, 100STYLE, the CC BY model authors, Poly Haven and ambientCG, the rooftop inventories).
