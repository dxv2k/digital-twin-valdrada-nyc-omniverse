---
title: World and coverage
kind: feature
---

# World and coverage

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

The world feature is the compiled New York City itself: 3,532 near tiles of 512 m and 261 far tiles of 2,048 m, built
from public records and streamed around whatever the spectator is looking at. It lives in the core's streaming manager,
which every backend shares, and each renderer decides how much of it to hold: the browser and Unreal stream cells or
tiles around the camera, while the Omniverse client opens one fixed 24-tile block by default and, in its opt-in
`--stream` mode, streams the whole city. Coverage is therefore a property of the
backend as much as of the city, and the difference is visible the moment a camera leaves the block.

![The five boroughs, shaded by building height](/img/feat/world-and-coverage-map.jpg)

*The original project's coverage figure (`docs-vitepress/assets/figures/coverage.jpg`, composed by `tools/figures/compose.mjs`):
every building of the five boroughs shaded by height on its street network, with the full-detail area around W 125th St
and Lenox Ave in yellow and the far-field skyline in blue. Look at the scale: the yellow block is one neighbourhood, not
the map.*

## General features

**Start position.** `--start-lat` and `--start-lon` set where the city first streams in. The default,
`40.80955, −73.95905`, is W 120th St and Amsterdam Ave in Harlem. The server also accepts the `VALDRADA_START_LAT` /
`VALDRADA_START_LON` environment variables; the Unreal launcher and the headless core take the flags only.

**The streaming centre.** The spectator is the point the world loads around. `world.get_spectator().set_transform(...)`
moves it, and every backend follows: the browser streams near tiles and far LoD, Unreal loads and unloads its cell
grid, and the core's own tile ring moves with it. `world.wait_until_loaded(timeout=180)` runs the world without advancing
time until the tiles, buildings and landmarks around the spectator are in, and returns `{loaded, seconds, tiles}`.

**Near tiles.** 512 m square, one binary `CTL1` file each, holding building footprints and records, roads, the road
graph, furniture, a terrain grid and ground polygons. A tile is records, not a mesh; the renderer's facade generator
turns the records into walls and windows. There are 3,532 of them and 1,085,937 buildings across the five boroughs.

**Far tiles.** 2,048 m square, 261 of them, holding quantised building shells and a coarse terrain grid. They are the
skyline behind the streamed near city, not a second simulation.

**Near-detail radius.** The browser and the headless core keep a 1,000 m ring of near tiles around the camera and unload
at 1,320 m. The browser's far-LoD visibility radius is 13 km by default; fog and the skyline hide the edge.

**Cells and chunks (Unreal).** Unreal does not load 512 m tiles. Its streaming manager loads 128 m cells on a grid that
depends on the quality tier (5 × 5 cells at `low`, 7 × 7 at `medium`, 9 × 9 at `high`, 11 × 11 at `cinematic`), plus
persistent L6 chunks and every landmark. Four cells fit exactly inside one tile, so the grids nest.

**The Omniverse block.** By default the Omniverse client opens a static 5 × 5 radius-2 ring around W 120th St and Amsterdam Ave:
24 tile payloads and 44 far references. One position, `0_-8`, is not in the compiled city. `render.load` resolves to
the block already open and answers `pending: 0`; no geography is added or removed at run time.

**The Omniverse whole city.** With `--stream` the client opens a master stage with no tile loaded and holds a ring of
512 m tile payloads round every camera, the same 1,000 m (unload 1,320 m) plus 0.7 tile radii as the core's ring, plus
far cells (512 m pieces of the 2,048 m far tiles) hidden exactly while their near tile is loaded. It is opt-in, and
[how it works and what it costs](/explanation/omniverse-streaming) is explained on its own page.

![The 24-tile block and where it sits in the city](/diagrams/feat-world-and-coverage-block.svg)

*The block's 24 payloaded positions, the one absent position, and the nesting of 128 m cells inside a 512 m tile. The
left panel is the 5 × 5 index; the right panel is the coverage stack from the whole city down to one tile. Look at the
start dot on `2_-6` and at how small 24 tiles are against 3,532.*

### What is simulated and what is drawn

The core owns the simulation: the lane graph, ambient traffic, pedestrians, signal phases, trains, weather state and
the geometry queries that actors stand on. It draws nothing. A renderer draws the static city from its own
representation (tile records in the browser and core, cells/chunks in Unreal, USD tile payloads in Omniverse) and the
moving actors from `render.state` rows. Labels and depth are the renderer's; a renderer that does not serve them makes
the sensor fail rather than guessing.

That split explains a useful distinction: a car can be simulated up to 720 m from the spectator but drawn by no camera
at all. `VALDRADA_RENDER_RADIUS` (default 300 m) is the radius around each capture camera for the actors a renderer
receives, while ambient traffic spawns out to 720 m.

![The 24-tile block opened by the Omniverse client](/img/feat/world-and-coverage-omni-block.jpg)

*Isaac Sim 4.5's viewport on 2026-11-30, opening `out/usd/scene.usda` from the local Omniverse rig at
`/media/ubuntu_data/self-project/omniverse`. The avenue runs up the left and a park sits on the right; this is the 24-tile
payload set the live client opens. Look at the extent: it does not grow when the camera moves.*

![The stage tree behind the Omniverse block](/img/feat/world-and-coverage-omni-gui.jpg)

*The same rig's Isaac Sim window: `/World` holds `Tiles`, `Sim`, `Cam`, `Sun` and `Sky`. The viewport shows flat-coloured
massing in this GUI session; look at the stage tree and the single `Tiles` group, not the colours. The live client removes the `Sim` reference — the recorded take — before its own actor pools run.*

### Start positions and spawn points

The default start is 0.2 m inside tile `2_-6`'s west edge, at (1024.2, −2939.6) m in the tile frame. That tile is the
centre of the Omniverse block, so the default view is inside it.

Spawn points are not a hand-placed list. `map.get_spawn_points(center=None, radius=150, spacing=30)` walks every
non-minor road edge in the loaded tiles, samples lane centres every `spacing` metres from 8 m inside each junction
mouth, and emits both directions on a two-way street and every lane. Each point is 0.3 m above the lane surface, with
the lane's heading. Narrow the radius or widen the spacing to get fewer, cleaner points; only loaded tiles contribute.

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()
map_ = world.get_map()

here = map_.geolocation_to_location(40.80955, -73.95905)   # ENU metres
print(map_.name, world.get_spectator().get_transform())

world.get_spectator().set_transform(
    spatialtwin.Transform(here + spatialtwin.Location(-40, -40, 35),
                       spatialtwin.Rotation(pitch=-30, yaw=45)))
print(world.wait_until_loaded())

points = map_.get_spawn_points(center=here, radius=150, spacing=30)
print(len(points), points[0])
```

## Other ways to reach the world

The Python API above is the normal path. The same coverage is reachable through the interfaces below.

**Python API (`Map`).** `world.get_map()` is the handle to the loaded city. `map.geolocation_to_location(lat, lon)`
converts a WGS84 point to ENU metres; `map.get_spawn_points(center, radius, spacing)` samples non-minor lane centres;
`map.get_junctions(center, radius)` returns signalised and unsignalised junctions with their arms;
`map.get_waypoint(location, heading, max_distance)` and `map.get_surface(location)` answer only for streamed tiles.
The `map.info` request behind `world.get_map()` carries `{name, geo_origin, frame, tiles_loaded}`; the Python object
keeps `name` and `geo_origin`, while `tiles_loaded` — the cheapest coverage readout — is a wire field.

**Core flags.** `tools/core/serve.mjs --start-lat/--start-lon` place the initial spectator; `--quality` selects the
crowd LOD; `VALDRADA_TILES` points the streamer at another compiled set; `VALDRADA_RENDER_RADIUS` widens or narrows the
actor ring, not the geometry. The browser takes `x`, `z`, `y` (metres) and `near` (near radius) in its URL query; the
Unreal launcher takes the same start flags. `run_omniverse.py` takes `--start-lat` and `--start-lon` for the core it starts;
the default block scene only has geometry round Harlem, so a start elsewhere moves the spectator and actors, not the
geometry, unless the renderer runs with `--stream`, which loads the tiles round the start.

**Protocol.** The wire methods `map.info`, `map.get_spawn_points`, `map.get_junctions`, `map.get_waypoint`,
`map.get_surface`, `geo.to_location` and `geo.to_geolocation` are the same requests the Python client sends, so a
non-Python tool gets identical answers. See [the wire protocol](/reference/wire-protocol#map-and-geo).

## Debugging

- The `map.info` reply's `tiles_loaded` is the number of near tiles the core has ready. Zero after
  `wait_until_loaded` means the tile path is wrong or the disk set is missing (`VALDRADA_TILES`).
- `wait_until_loaded` returns `{loaded: false}` on timeout with the seconds spent. The core keeps streaming in the
  background; a longer timeout usually fixes a cold cache.
- `map.get_spawn_points` returning an empty list means no road edges are loaded at that centre and radius, not that the
  city has no lanes. Move the spectator, raise the radius, or wait for the ring.
- `map.get_surface` and `get_waypoint` answer only for loaded tiles; a `None` near the edge of the ring is expected.
- In Omniverse's default block scene, a black or empty view where the map should be usually means the camera left the
  24-tile block. The far ring is still drawn; near geometry is not. Start the renderer with `--stream` to cover the
  whole city. See [Fix port and UV errors](/how-to/fix-port-and-uv-errors) for the
  renderer connection, and [Install and start](/how-to/install-and-start) for the first-frame path.

## Limits and availability

| Backend | Static geometry it holds | Streaming | Start / camera moves |
|---|---|---|---|
| Browser (three.js) | near tiles of 512 m, far tiles and L4–L6 LoD chunks, landmarks | yes, around the spectator; 1,000 m near ring, 13 km far | yes, any start latitude/longitude |
| Unreal 5 | 128 m cells, L4–L6 chunks, landmarks, far ring | yes, per quality tier (5 × 5 to 11 × 11 cells) | yes, same start flags |
| Omniverse (live) | default: 24 near tiles + 44 far references, opened once; `--stream`: the whole city as tile payloads (3,532 near, 261 far, far cells of 512 m) | default: none, `render.load` answers `pending: 0`; `--stream`: tiles in a ring round every camera, 1,000 m + 0.7 tile in, 1,320 m + 0.7 tile out, far cells to 8 km | default: spectator and actors move, geometry does not; `--stream`: any start (`--start-lat/--start-lon`) and any teleport, minutes for a fresh place |
| Headless core | tiles as simulation records and ground queries | yes, 1,000 m ring | yes; no pixels |

**Whole city in Omniverse: built, opt-in, newer.** The Omniverse client's default is still the fixed 24-tile block.
The whole city, all 3,532 near tiles (925.9 km²) and 261 far tiles, is exported to USD (`out/usd_full/`, 10.1 GB) and
loaded by `run_omniverse.py --stream`, which brings tile payloads in and out around every camera. It was driven on Kit
at seven places in all five boroughs (14 consecutive teleports, every capture drawn, pedestrians drawn at every place). What is still limited: a fresh
teleport takes about 1 to 1.5 minutes to the first drawn frame (67 to 97 s with actors drawn; 124 to 214 s plus a first capture of 35 to 85 s before `--park`), static scenery has class labels only, and the parity gates
were measured on the block, not in stream mode. The numbers, the evidence and the known limits are in
[How the whole city loads in Omniverse](/explanation/omniverse-streaming). The earlier statement that NVIDIA caps a
scene at 100 km² was wrong: that is the bounding-box cap of NVIDIA's Aerial Omniverse Digital Twin GIS pipeline (25 km²
recommended), not a Kit, RTX or USD stage limit. Interiors are not established in either code path.

::: warning Map queries are local
`get_spawn_points`, `get_junctions`, `get_waypoint` and `get_surface` see only what has streamed in. Scripts that query
a far-away address before moving the spectator will get empty or partial answers. Move the spectator first, then wait
for the ring.
:::

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| `--start-lat` | `40.80955` | W 120th St & Amsterdam Ave |
| `--start-lon` | `−73.95905` | same |
| near-tile radius | `1000` m | browser and core; `?near=` sets it (minimum 300 m) |
| unload radius | `1320` m | near radius + 320 m hysteresis |
| far-LoD radius | `13000` m | browser only; fog hides the edge |
| near tile size | `512` m | 3,532 tiles |
| far tile size | `2048` m | 261 tiles |
| `map.get_spawn_points` radius | `150` m | only loaded edges |
| spawn spacing | `30` m | lane-centre samples |
| `VALDRADA_RENDER_RADIUS` | `300` m | actors around each capture camera |
| `--quality` | `high` | selects Unreal's cell grid and streaming pools |

## Related

- [Install and start the simulator](/how-to/install-and-start) for the first run and the start flags.
- [Move the spectator and attach a camera](/how-to/move-camera-and-attach) for camera placement over the city.
- [Export the city to USD](/how-to/export-usd) and [open it in the Omniverse GUI](/how-to/open-in-omniverse-gui) for the
  24-tile block; [Get the whole-city USD export](/how-to/get-the-whole-city-usd) for the other 3,508 tiles.
- [Command lines and environment](/reference/cli-and-env), [Map](/reference/python-api/map) and
  [Measurements](/reference/measurements) for the exact flags, call signatures and measured numbers.
- [The world model](/explanation/world-model), [Streaming](/explanation/streaming),
  [How the whole city loads in Omniverse](/explanation/omniverse-streaming) and
  [Rendering clients](/explanation/rendering-clients) for why the city is stored in these representations.
