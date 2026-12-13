<p align="center"><img src="docs/assets/figures/hero.jpg" alt="A simulator frame at W 125th St and Lenox Ave in Harlem, with its semantic segmentation and depth" width="100%"></p>

# Valdrada

Valdrada is a city-scale digital twin of New York City compiled from
public municipal records. It combines a
real-time WebGL2 renderer, lane-level traffic and pedestrian simulation, pixel-exact perception ground truth and a
client–server API modelled on CARLA. It is intended for synthetic data generation, closed-loop scenario simulation and
streetscape studies in which every modelled element can be traced to a public record.

| | |
|---|---|
| Coverage | All five boroughs: Manhattan, the Bronx, Brooklyn, Queens and Staten Island, 1,085,937 buildings in 3,532 tiles of 512 m and 261 far tiles of 2,048 m |
| Buildings | Every footprint of NYC Building Footprints, gap-filled from OpenStreetMap and joined to PLUTO (use, class, floors, year) and to facade-inspection filings (wall material); facade typologies with procedural architectural detail; landmarks with dedicated models |
| Streets | NYC Street Centerline (CSCL): widths, lane counts, direction, speed limits and grade separation become the carriageway, kerbs, sidewalks, markings and a routable lane graph |
| Street furniture | Street trees, hydrants, bus shelters, LinkNYC kiosks, bicycle racks and subway entrances placed from their records; signals at junctions derived from the street network; lamps, signage and street furniture generated along the kerbs |
| Areas modelled in detail | 125th Street from Twelfth Avenue to the Harlem River: facades, storefront signs, street furniture and street life, the Riverside Drive and Manhattan Valley viaducts, the Park Avenue Viaduct, the 1 train's 125th Street station and the bridge approaches at the Harlem River. Central Park: relief, water bodies, 16,951 trees in 33 species groups, bridges, Bethesda Terrace, Belvedere Castle and the other landmarks. Hunters Point's waterfront, Times Square, Bryant Park and Columbia's Morningside campus. Midtown's towers rebuilt near the camera by a tower kit, among them 111 West 57th and 53 West 53rd. The Metropolitan Museum of Art, the American Museum of Natural History with the Rose Center and the Gilder Center, and the Guggenheim on their footprints. The Statue of Liberty on Liberty Island |
| Streaming | Binary tiles streamed around the camera at full detail, with coarser far-field tiles beyond |
| Simulation | IDM car following on the lane graph with signal phases and turn planning; pedestrians on the sidewalk graph with signal-aware crossings; vehicles of the NYC fleet: taxis, private cars, MTA buses on their routes, school buses, police, postal, sanitation and delivery vehicles, vans, box trucks and emergency vehicles; the 1 train on the Manhattan Valley viaduct and Metro-North on the Park Avenue tracks |
| Sensors | RGB; semantic segmentation (Cityscapes-compatible classes); instance segmentation with visible and amodal boxes, occlusion ratios and 3D poses; metric depth |
| Interfaces | Interactive browser client; simulation server with a TCP API and a Python client (synchronous stepping, actor control, sensors, map queries); export of a recorded take to OpenUSD, rendered offline in Blender Cycles and Unreal Engine 5; the whole city built into Unreal Engine 5 once, for shots that need only their take and their render; a packaged Unreal Engine 5 renderer for the simulation server and its Python API |

Links:

- Documentation: <https://mkturkcan.github.io/valdrada/>
- Videos: <https://mkturkcan.github.io/valdrada/media/>
- Demo in the browser (WebGL2): <https://huggingface.co/spaces/mehmetkeremturkcan/valdrada>
- Compiled city, models and textures: <https://huggingface.co/datasets/mehmetkeremturkcan/valdrada>
- Simulation server for Windows x64, compiled city included: <https://github.com/mkturkcan/valdrada/releases>
- Unreal Engine 5 client for Linux x86-64: <https://mkturkcan.github.io/valdrada/ue-client/>
- NVIDIA Omniverse / Isaac Sim 4.5 renderer for the same Python API: [NVIDIA Omniverse client](#nvidia-omniverse-client)
- OpenUSD scene of the Harlem block for Omniverse (1,732 files, 1.49 GB; the same files in both places):
  [Hugging Face](https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc-usd) ·
  [Google Drive zip](https://drive.google.com/drive/folders/1F6NvMw2Fwd-acIyqBv4nPoAvSmLCvcSf?usp=sharing)

## How it works

![From public records to ground truth: records, compiled tiles, the real-time render and its labels for one block of Harlem](docs/assets/figures/pipeline.jpg)

A Node.js compiler reads the city's records and writes binary tiles. Building footprints are joined to tax lots and
facade filings and classified into facade typologies. Street centrelines become carriageways, kerbs, crosswalks, lane
paint and the lane and sidewalk graphs. The client streams the tiles around the camera, dresses the facades, simulates
vehicles and pedestrians, and renders every frame together with its labels.

The same city renders in three engines. The three.js client is where the city is authored and simulated; a recorded
take of a camera path is exported to OpenUSD, and Blender Cycles and Unreal Engine 5 render that export with the same
geometry, traffic, trees and light, each with its own materials for the families it supports. The documentation
describes the design ([One city, three renderers](https://mkturkcan.github.io/valdrada/architecture/)) and takes
one shot through each offline renderer ([Blender Cycles](https://mkturkcan.github.io/valdrada/blender-cycles/),
[Unreal Engine 5](https://mkturkcan.github.io/valdrada/unreal/)). For Unreal, the whole city can also be built once:
every 128 m cell is baked by the client into a table of kit instances and its own meshes, imported by 1 km block over a
shared material library, and a shot is a cut of that build
([The whole city](https://mkturkcan.github.io/valdrada/unreal/#the-whole-city)).

## Quick start

**Binary release (Windows x64).** Download `Valdrada-<version>-win64.zip` and `Valdrada-<version>-win64-tiles.zip`
from Releases (the server, and the compiled city's tiles), and since 0.6.0 `-terrain1.zip` and `-terrain2.zip` for the
measured ground; extract them into the same folder, start the server and run an example:

```
StartServer.bat
pip install PythonAPI/dist/spatialtwin-0.3.0-py3-none-any.whl
python PythonAPI/examples/intersection_120_amsterdam.py
```

**From source.** See [BUILDING.md](BUILDING.md). In short:

```
npm install && (cd client && npm install)
# binary banks (tiles, models, textures): download, or compile the tiles (BUILDING.md)
hf download mehmetkeremturkcan/valdrada --repo-type dataset --revision v0.7.1 \
    --include "Content/tiles/*" --include "Content/models/*" --include "Content/textures/*" --local-dir .cache/hf
mv .cache/hf/Content/tiles .cache/hf/Content/models .cache/hf/Content/textures client/public/
cd client && npm run dev        # http://127.0.0.1:5219
```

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
[tutorials](https://mkturkcan.github.io/valdrada/tutorials/) go from a first connection to a recorded dataset, with
one script per step in [PythonAPI/examples/tutorials/](PythonAPI/examples/tutorials/). The full reference is in
[docs/api/python_api.md](docs/api/python_api.md); the language-independent wire protocol is in
[docs/api/protocol.md](docs/api/protocol.md).

![RGB, semantic segmentation, instance segmentation with visible and amodal boxes, and depth for one step at W 120th St and Amsterdam Ave](docs/assets/figures/sensors.jpg)

## Unreal Engine 5 client

ValdradaUE is Valdrada with an Unreal Engine 5 renderer, packaged so that it runs without compiling anything. A
launcher starts the headless core (the simulation and the Python API on port 2000) and the renderer connected to it;
the Python code above runs against it unchanged.

```bash
curl -LO https://github.com/mkturkcan/valdrada/releases/download/v0.7.1/fetch_valdrada_ue.py
python3 fetch_valdrada_ue.py --version 0.7.1   # downloads, checks and assembles the release for this system
./ValdradaUE.sh                                # Windows: ValdradaUE.bat
```

The [guide](https://mkturkcan.github.io/valdrada/ue-client/) gives the requirements, the options and what the
renderer serves so far; [building it from source](https://mkturkcan.github.io/valdrada/ue-client-build/) covers the
engine, the city's content, cooking, chunking and publishing on Linux and Windows. The renderer is distributed under
the Unreal Engine End User License Agreement; the repository's code stays MIT.
Release 0.7.1 provides the Linux x86-64 build (35 files, 35.3 GB to download, 52.9 GB installed) with four graphics
tiers (`--quality low`, `medium`, `high` or `cinematic`). The Windows x64 build is made from source as the build guide
describes.

## NVIDIA Omniverse client

The same core and the same Python code also drive an NVIDIA Omniverse renderer (Isaac Sim 4.5, RTX real-time or path
traced). The city is exported to OpenUSD and a headless Kit process attaches to the core as its renderer; RGB, semantic
and instance segmentation with labels, depth, albedo and normal come back through the API calls shown above.

**Coverage today.** The default scene, and the reference for the parity checks, is one block: 24 tiles of 512 m (about
2.5 km × 2.5 km of Morningside Heights and Harlem, 5,845 buildings) with a low-detail skyline ring around it; a camera
outside it sees only the ring. The whole city is exported too, 3,532 near tiles and 261 far tiles, as 149 district stages
(each small enough for Kit's label limit by design) and a master stage `scene_full.usda` (open it with payloads unloaded):
31,068 files, 10.1 GB, downloadable from Hugging Face (step 3). The streaming renderer that loads and unloads tiles
around the cameras (`run_omniverse.py --stream --start-lat … --start-lon …`) is opt-in and newer than the block scene: on
Kit (RTX 3090, 1280 × 720) it was driven twice around seven places in all five boroughs, 14 consecutive teleports with
every capture drawn, pedestrians and an API vehicle drawn at every place, a fresh teleport taking minutes (120 to 215 s with
actors, 65 to 75 s without). Static scenery has class labels only, and a cold start takes about 8 minutes; the numbers, the evidence and the limits are in
[How the whole city loads in Omniverse](docs-vitepress/explanation/omniverse-streaming.md). City-wide building records
(name, use, class, BIN, BBL) come from `tools/metadata/fetch_building_meta.py` (public dataset, 3,532 shards, no account).

### Set up the Omniverse backend

You need Linux x86-64, an NVIDIA RTX GPU (measured on a 24 GB RTX 3090) with driver 550 or newer, Docker with the
NVIDIA Container Toolkit, Node.js 20 or newer, about 32 GB of RAM and about 25 GB of disk. Full guide:
[Connect Python to the Omniverse renderer](docs-vitepress/how-to/run-omniverse-renderer.md).

**1. Install Omniverse.** Nothing to download by hand and no NGC login: the image installs Isaac Sim 4.5 (Kit 106.5)
from `pypi.nvidia.com`. About 13 minutes, 17.8 GB, once:

```bash
git clone https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse.git valdrada && cd valdrada
npm install
docker compose -f tools/usd/omniverse/docker/docker-compose.yml build      # image valdrada-omniverse:4.5.0
```

**2. Get the city for the core.** The core simulates traffic and pedestrians from the compiled tiles, models and
textures (or compile them yourself, [BUILDING.md](BUILDING.md)):

```bash
hf download mehmetkeremturkcan/valdrada --repo-type dataset --revision v0.7.1 \
    --include "Content/tiles/*" --include "Content/models/*" --include "Content/textures/*" --local-dir .cache/hf
mv .cache/hf/Content/tiles .cache/hf/Content/models .cache/hf/Content/textures client/public/
```

**3. Get the OpenUSD scene for the renderer** (`out/usd/`, 1,732 files, 1.49 GB). Two mirrors hold the same files,
checked against the same `MANIFEST.json`; use either:

```bash
# A. Hugging Face (no account needed): downloads and verifies
uv run --with huggingface_hub python tools/usd/fetch_usd.py

# B. Google Drive: download valdrada-nyc-usd-public.zip from
#    https://drive.google.com/drive/folders/1F6NvMw2Fwd-acIyqBv4nPoAvSmLCvcSf , then
unzip valdrada-nyc-usd-public.zip -d out/ && python3 tools/usd/fetch_usd.py --check
```

Or build it from the tiles of step 2 in about 15 minutes: [Export the city to USD](docs-vitepress/how-to/export-usd.md).
Details and licences: [Get the prebuilt USD assets](docs-vitepress/how-to/get-the-usd-assets.md). The published scene
leaves out the CARLA pedestrian bank (Epic Games' MetaHuman terms); pedestrians are the Microsoft Rocketbox set (MIT).
Keep its `LICENSES/` folder with the files (© OpenStreetMap contributors, ODbL 1.0; CC BY models).

**3 (alternative). The whole city** (`out/usd_full/`, 31,068 files, 10.1 GB, Hugging Face only: Google Drive holds the
block zip, not this set). Fetch one district (about 0.2 to 0.6 GB) or everything; both are verified against the set's
`MANIFEST.json`:

```bash
uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full --list-districts
uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full --district manhattan_010   # Midtown / Times Square
uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full                            # all of it
bash tools/usd/omniverse/docker/run.sh out/usd_full/districts/manhattan_010.usda                # open a district in Isaac Sim
```

Details, the master stage and what streaming needs: [Get the whole-city USD export](docs-vitepress/how-to/get-the-whole-city-usd.md).
Same licence terms as the block (CARLA pedestrian bank not included, `LICENSES/` travels with the files).

**4. Start it and connect.** One command starts the core and the renderer; the first start takes 9 to 13 minutes while
Kit opens the stage:

```bash
python3 tools/usd/omniverse/run_omniverse.py
```

```python
import spatialtwin
client = spatialtwin.Client("127.0.0.1", 2000)
print(client.wait_for_renderer(timeout=900))     # returns once the Omniverse renderer is attached
```

To look at the scene in the Isaac Sim window instead: `bash tools/usd/omniverse/docker/run.sh`.

- What matches the Unreal client and what does not: [status](docs-vitepress/explanation/omniverse-status-and-risks.md).
- How the whole city loads in Omniverse (`--stream`), what was measured and the known limits:
  [explanation](docs-vitepress/explanation/omniverse-streaming.md).
- Building records from Python (name, use, class, BIN, BBL, year), the road graph with street names and a 2D map
  image: [Python API reference](docs-vitepress/reference/python-api/), `World.get_buildings`, `Map.get_road_segments`,
  `Map.render_2d`.
- The Python package is `spatialtwin`; `import valdrada` still works as a deprecated alias.

## Coverage

![Every building of the five boroughs shaded by height, with the tile grid and the streaming radii around a camera in Harlem](docs/assets/figures/coverage.jpg)

## Architecture and repository layout

![Public records are compiled into binary tiles; the client streams, simulates and renders them inside the simulation server, which the Python API drives over TCP](docs/assets/figures/architecture.png)

```
client/            renderer, simulation and perception client (three.js, Vite)
  src/                  engine, streaming, materials, traffic, pedestrians, perception, API bridge
  tools/pipeline/       city compiler: NYC Open Data -> binary tiles
  tools/ar34/export/    take export to OpenUSD; the Blender Cycles and Unreal Engine 5 renderers
  src/lod/              the persistent skyline tier (?lod16=1)
  tools/                asset builders (vehicles, trees, vegetation, materials, Central Park), tile probes and audits
  public/               LUTs, fonts, data; tiles, models and textures are downloaded (BUILDING.md)
src/                    building-generator library shared with the client (@nyc alias); index.html is its demo
core/                   the simulation core shared by the client and the headless tools: streaming, fleet, takes
server/                 simulation server (Electron): TCP API, content serving, release builder
ue_client/              ValdradaUE: the Unreal Engine 5 renderer client (project, plugins) and its packaging and release scripts
PythonAPI/              `spatialtwin` Python client (`valdrada` and `boundless` kept as import aliases), examples
space/                  the Hugging Face Space: static server for the dataset's Content/
tools/                  figures, web packaging, headless rendering, film recorder and render QA, perception export, asset build scripts
  ue/                   the whole city in Unreal Engine 5: the city build, the material library, the cell actor plugin, render_take
  cells/ lod/ core/     the cell baker and export, the far levels and backdrop, the take and actor tools
docs/                   documentation site, API reference, wire protocol, rendering techniques, building typologies
```

## Gallery

![Six frames from the simulator: Fifth Avenue, 125th Street, Times Square at night, Harlem brownstones, Williamsburg in the rain and Columbia's Low Library](docs/assets/figures/gallery.jpg)

The figures in this README are generated by `tools/figures/` from renders of the simulator and from the compiled tiles;
the architecture diagram is a draw.io file in `docs/assets/figures/src/`.

## Licensing

- **Code:** MIT ([LICENSE](LICENSE)).
- **Documentation and figures:** CC BY 4.0.
- **Compiled city:** ODbL 1.0, because it contains data derived from OpenStreetMap. Images and labels rendered from it
  may be used under any terms with the attribution "© OpenStreetMap contributors".
- **Vehicle, prop and pedestrian models:** CC BY 4.0, from the CARLA Simulator; the Rocketbox pedestrian set
  (`models/peds24/rb27/`) is MIT, from the Microsoft Rocketbox Avatar Library. The NYC buses, service and delivery
  vehicles and the street trees are original models (CC BY 4.0); two vehicle bodies, the Angel of the Waters and the
  Statue of Liberty derive from CC BY 4.0 scans and models credited in ACKNOWLEDGEMENTS.md.
- **Textures and skies:** CC0, from Poly Haven and ambientCG. **Typefaces:** SIL OFL 1.1 and Apache 2.0.
- **Unreal Engine 5 client:** the source in `ue_client/` is MIT; the packaged renderer is built with Unreal Engine and
  distributed in object code under the Unreal Engine End User License Agreement.

The photoreal pedestrians contain components created with Epic Games' MetaHuman. The MetaHuman licence does not allow
using MetaHuman characters to build or enhance a database or to train or test AI models. For datasets, training and
evaluation, start the server with `--pedestrians procedural`, which uses the built-in procedural pedestrians instead.

[LICENSING.md](LICENSING.md) gives the licence of every component, including the MetaHuman notice.
[ACKNOWLEDGEMENTS.md](ACKNOWLEDGEMENTS.md) lists the required attributions, and
[client/DATA_SOURCES.md](client/DATA_SOURCES.md) documents every source dataset.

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
