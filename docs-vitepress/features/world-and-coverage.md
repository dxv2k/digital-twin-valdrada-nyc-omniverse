---
title: World and coverage
kind: feature
---

# World and coverage

The city is 3,532 near tiles of 512 m (1,085,937 buildings) and 261 far tiles of 2,048 m in `data/tiles/`. The core loads
the near tiles within 1,000 m of the spectator so traffic, walkers and map queries have roads and ground; the Omniverse
renderer draws from a separate OpenUSD export, either one fixed 24-tile block (default) or the whole city with `--stream`.

```mermaid
flowchart LR
  T["data/tiles/<br/>t_x_z.bin near, far_x_z.bin far<br/>manifest.json"] --> ST["core/world/streamer.mjs<br/>HeadlessStreamer<br/>1,000 m ring round the spectator"]
  ST --> SIM["traffic, walkers, map.* calls<br/>surface under a point"]
  T --> EXP["tools/usd/*.py"]
  EXP --> U1["out/usd/<br/>24 tiles"]
  EXP --> U2["out/usd_full/<br/>3,532 near, 261 far"]
  U1 --> K["Omniverse renderer<br/>default: opens the block once"]
  U2 --> K2["Omniverse renderer --stream<br/>tile ring round every camera"]
```

![The five boroughs, shaded by building height](/img/feat/world-and-coverage-map.jpg)

*Coverage figure: every building of the five boroughs shaded by height. Yellow marks full-detail tiles around W 125th St
and Lenox Ave, the blue circle the far-field ring. The yellow area is one neighbourhood; the default start, W 120th St
and Amsterdam Ave, is in Harlem.*

## What a tile holds

| | Near tile | Far tile |
|---|---|---|
| File | `data/tiles/t_<tx>_<tz>.bin` | `data/tiles/far_<mx>_<mz>.bin` |
| Size on the ground | 512 m square | 2,048 m square |
| Count | 3,532 | 261 |
| Contents | building footprints and 44-byte building records, road segments and graph nodes, street furniture, a 129 × 129 terrain height grid, ground triangles by surface kind (`asphalt`, `sidewalk`, `curb`, `grass`, `path`, `brick`, `gutter`, `busred`, paint) | `pos` (quantised vertices), `col` (colours) and `terr` (a coarse terrain grid): building shells for the skyline |
| Read by | the core (`parseTile` in `sim/world/tiledata.js`), `tools/usd/*.py` | `tools/usd/far_to_usd.py` |

A near tile stores records, not meshes. The binary layout is in [The world model](/explanation/world-model).

## What the core loads

| Setting | Value | Where |
|---|---|---|
| Near ring | tiles whose centre is within 1,000 m + 0.7 tile of the spectator | `NEAR_R` in `core/world/streamer.mjs` |
| Unload | centre beyond 1,320 m + 0.7 tile | `UNLOAD_R` |
| Order | nearest first, then by key; load finishes inside the step | `HeadlessStreamer.update()` |
| Actors sent to a renderer | within 300 m of each capture camera | `VALDRADA_RENDER_RADIUS` |
| Ambient cars | spawn 240–720 m from the spectator | [Traffic](/features/traffic) |

A car can be simulated 720 m from the spectator and be drawn by no camera, because the renderer only receives actors
within 300 m of its cameras.

The spectator is the point the core loads around. `world.get_spectator().set_transform(...)` moves it. Then
`world.wait_until_loaded(timeout=180)` steps the core with time stopped until the streamer and every attached renderer
are idle for 10 consecutive frames, and returns `{loaded, seconds, tiles, macro}` (`{loaded: False, seconds}` on timeout;
the core keeps loading).

## What the Omniverse renderer holds

| Mode | Start | Geometry | When the camera moves |
|---|---|---|---|
| Block (default) | `run_omniverse.py` | 24 near tiles and 44 far references from `out/usd/scene.usda`, opened once | the spectator and actors move; the geometry does not, and `render.load` is answered with `pending: 0` |
| Whole city | `run_omniverse.py --stream` | `out/usd_full/`: 3,532 near tiles, 261 far tiles, 149 district stages; starts with no tile open | tile payloads load and unload around every camera with the same 1,000 m and 1,320 m radii plus 0.7 tile; far cells (512 m pieces of the far tiles) are hidden while their near tile is open, and the far ring reaches 8 km |

The block is the 5 × 5 tiles around W 120th St and Amsterdam Ave. Tile `0_-8` is not in the compiled city, so 24 tiles
are present:

| tz \ tx | 0 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|
| −8 | absent | `1_-8` | `2_-8` | `3_-8` | `4_-8` |
| −7 | `0_-7` | `1_-7` | `2_-7` | `3_-7` | `4_-7` |
| −6 | `0_-6` | `1_-6` | **`2_-6` (start)** | `3_-6` | `4_-6` |
| −5 | `0_-5` | `1_-5` | `2_-5` | `3_-5` | `4_-5` |
| −4 | `0_-4` | `1_-4` | `2_-4` | `3_-4` | `4_-4` |

A point at API `(x, y)` metres is in tile `tx = floor(x / 512)`, `tz = floor(−y / 512)` (the tile frame's z points south, so `z = −y`). The default start, API `(1024.1, 2939.4)`, gives `tx = 2`, `tz = −6`.

![The 24-tile block opened by the Omniverse renderer](/img/feat/world-and-coverage-omni-block.jpg)

*Isaac Sim 4.5 on 2026-11-30 with `out/usd/scene.usda`. The block's extent does not change when the camera moves.*

![The stage tree behind the Omniverse block](/img/feat/world-and-coverage-omni-gui.jpg)

*The same stage in the Isaac Sim window: `/World` holds `Tiles`, `Sim`, `Cam`, `Sun` and `Sky`. The renderer removes the
`Sim` reference (a recorded take) at start, before its own actor pools run.*

In `--stream` mode, a fresh teleport took 17 to 45 s for `wait_until_loaded` plus 38 to 62 s for the first capture over 14
teleports at seven places in all five boroughs (`probe_ops.log`, `e2e_fix2.log`, in
[How the whole city loads in Omniverse](/explanation/omniverse-streaming)). Static scenery there has class labels only,
and the parity checks were measured on the block, not in stream mode. `out/usd_full/` is 9.8 GiB on disk (`du`).

## Start position and spawn points

`--start-lat` and `--start-lon` (default `40.80955`, `−73.95905`) set where the core first loads, in `tools/core/serve.mjs`
and `run_omniverse.py`. The default maps to tile-frame x 1024.1, z −2939.4 (API `x 1024.1, y 2939.4`), 0.1 m inside the west edge of tile
`2_-6`, the centre of the block. With the default block a start elsewhere moves the spectator and actors but not the
geometry; `--stream` loads the tiles round the start.

`map.get_spawn_points(center, radius=150, spacing=30)` (`spawnPoints` in `sim/api/bridge.js`):

1. Visit every road edge that is not minor and is at least 20 m long, within `radius` of `center` (default: the spectator).
2. For each direction the edge allows and each lane, step along the lane every `spacing` metres, from 8 m inside one
   junction mouth to 8 m before the other.
3. Keep points within `radius` of `center`; each point is the lane's position 0.3 m above the surface and its heading.

Only loaded tiles have edges, so an empty list means no tile is loaded there.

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

## Map calls

| Call | Wire method | Returns |
|---|---|---|
| `world.get_map()` | `map.info` | `{name, geo_origin, frame, tiles_loaded}`; `tiles_loaded` is the number of near tiles the core holds |
| `map.geolocation_to_location(lat, lon)` | `geo.to_location` | ENU metres (x east, y north, z up) |
| `map.get_spawn_points(center, radius, spacing)` | `map.get_spawn_points` | lane poses as above |
| `map.get_junctions(center, radius=120)` | `map.get_junctions` | signalised and unsignalised junctions with their arms |
| `map.get_waypoint(location, heading, max_distance=30)` | `map.get_waypoint` | the nearest lane position, or `None` |
| `map.get_surface(location)` | `map.get_surface` | `{height, kind, road}` |

Every call that reads roads or ground sees only the tiles the core has loaded. To query a distant address, move the
spectator there and call `wait_until_loaded()` first. The wire protocol is in [Wire protocol](/reference/wire-protocol#map-and-geo).

## Core options

| Option | Effect |
|---|---|
| `--start-lat`, `--start-lon` | initial spectator position |
| `--quality medium` | lower crowd level of detail (`crowdlod 15,45`); `high` is the default |
| `VALDRADA_TILES` | directory of another compiled tile set |
| `VALDRADA_RENDER_RADIUS` | radius for actors sent to the renderer; it does not change the geometry |

## Debugging

| Symptom | Cause |
|---|---|
| `tiles_loaded` is 0 after `wait_until_loaded` | the tile directory is wrong or missing (`VALDRADA_TILES`, `data/tiles`) |
| `wait_until_loaded` returns `{loaded: False}` | timeout; a longer timeout usually fixes a cold cache |
| `get_spawn_points` returns `[]` | no road edge is loaded within `radius` of `center`: move the spectator, raise the radius, wait for the ring |
| `get_surface` or `get_waypoint` returns `None` near the ring's edge | the tile is not loaded |
| Black or empty view on Omniverse | the camera left the 24-tile block; near geometry is absent and only the far ring is drawn; start the renderer with `--stream` |

See [Fix port and UV errors](/how-to/fix-port-and-uv-errors) for the renderer connection and
[Install and start](/how-to/install-and-start) for the first-frame path.

## Defaults

| Setting | Default |
|---|---|
| `--start-lat`, `--start-lon` | `40.80955`, `−73.95905` (W 120th St and Amsterdam Ave) |
| Near / unload radius | 1,000 m / 1,320 m, plus 0.7 tile |
| Near tile / far tile | 512 m / 2,048 m |
| `get_spawn_points` radius / spacing | 150 m / 30 m |
| `wait_until_loaded` timeout | 180 s |
| `VALDRADA_RENDER_RADIUS` | 300 m |
| Omniverse geometry | the 24-tile block |

## Related

- [Install and start the simulator](/how-to/install-and-start): the first run and the start flags.
- [Move the spectator and attach a camera](/how-to/move-camera-and-attach).
- [Export the city to USD](/how-to/export-usd) and [open it in the Omniverse GUI](/how-to/open-in-omniverse-gui) for the 24-tile block; [Get the whole-city USD export](/how-to/get-the-whole-city-usd) for the rest.
- [Command lines and environment](/reference/cli-and-env), [Map](/reference/python-api/map) and [Measurements](/reference/measurements).
- [The world model](/explanation/world-model), [Streaming](/explanation/streaming) and [How the whole city loads in Omniverse](/explanation/omniverse-streaming).
