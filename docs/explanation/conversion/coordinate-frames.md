---
title: "Conversion: coordinate frames and units"
kind: explanation
---

# Coordinate frames and units

Your Python script works in east-north-up metres. The core, the render protocol, the compiled tiles and the USD stage all work in one other frame: x east, y up, z south, metres. The only conversion between the two is one axis permutation, `(x, y, z) -> (x, z, -y)`, applied in `sim/api/bridge.js` (`toThree` and `fromThree`).

```mermaid
flowchart LR
  LL["lon, lat in degrees"] -->|"project() in sim/shared/geo.js"| TILE["tile frame<br/>x east, y up, z south"]
  API["API frame<br/>x east, y north, z up"] <-->|"toThree and fromThree in bridge.js"| TILE
  TILE -->|"render.state, render.capture: unchanged"| USD["USD stage in Kit<br/>upAxis Y, metersPerUnit 1"]
  TILE -->|"floor(x / 512), floor(z / 512)"| KEY["tile key tx_tz<br/>local = x - 512 tx"]
```

## The frames

| Frame | Axes | Units | Origin | Camera | Used by |
|---|---|---|---|---|---|
| API (ENU) | x east, y north, z up | metres | 40.7831 N, 73.9712 W | body +X forward, +Y left, +Z up; yaw 0 looks east, counter-clockwise positive | `PythonAPI/spatialtwin`, `world.*` and `map.*` calls, label `location` |
| Tile (= protocol) | x east, y up, z south | metres | same point; per tile `(512 tx, 0, 512 tz)` | looks along local -Z, +Y up | tile `.bin` files, the simulation, `render.state`, `render.capture` |
| USD stage | x east, y up, z south | metres, `metersPerUnit = 1` | same point | looks along local -Z, +Y up | `out/usd/`, `out/usd_full/`, Kit |
| Vehicle model | +X left, +Y up, +Z forward | metres | footprint centre, wheels at y = 0 | none | vehicle prototype layers; the quaternion in `render.state` rotates this frame |

The protocol quaternion and the USD camera use the same convention, so `valdrada_omni/capture.py` writes `camera.pos` and `camera.quat` onto the USD camera unchanged. A walker faces +Z at yaw 0. The record layout is in [Actor tracks](/reference/actor-tracks).

## From degrees to the tile frame

`sim/shared/geo.js` defines the conversion from degrees:

```
LAT0 = 40.7831                      LON0 = -73.9712
M_PER_DEG_LAT = 111132.0
M_PER_DEG_LON = 111320.0 * cos(LAT0) = 84,290.141
x_tile =  (lon - LON0) * M_PER_DEG_LON
z_tile = -(lat - LAT0) * M_PER_DEG_LAT
```

It is a flat local conversion around one anchor, with no per-tile offsets. The API frame is the same numbers with the vertical axes swapped:

```
x_tile = x_api      y_tile = z_api      z_tile = -y_api
x_api  = x_tile     y_api  = -z_tile    z_api  = y_tile
```

This is a rotation of -90 degrees about the x axis. Its determinant is +1, so lengths, angles, triangle winding and handedness are unchanged. Heights are absolute: the compiled city sits on a flat datum with terrain at 3.24 m and asphalt near 3.38 m (`sim/city/cpRelief.js`). Tiles store x and z tile-local and heights in that absolute datum.

## One point through every frame

The default start, W 120th St and Amsterdam Ave (`--start-lat 40.80955 --start-lon -73.95905`):

| Step | Value |
|---|---|
| lon, lat | -73.95905, 40.80955 |
| API (x, y) | (1024.125, 2939.441), 84,290.141 m per degree of longitude |
| tile frame (x, z) | (1024.125, -2939.441) |
| tile index | `floor(1024.125 / 512) = 2`, `floor(-2939.441 / 512) = floor(-5.741) = -6`, key `2_-6` |
| tile origin | (1024, -3072) |
| tile-local (x, z) | (0.125, 132.559) |
| load-set cell | `floor(1024.125 / 128) = 8`, `floor(-2939.441 / 128) = -23`, key `8_-23` |
| USD prim | `/World/Tiles/T2_n6`, translate (1024, 0, -3072) |

With z pointing south, the tile origin z = -3072 is the tile's north edge. The point is 132.559 m south of it and 0.125 m from the west edge. A cast to integer instead of `floor` puts such a point in the neighbouring tile.

## Tiles, cells and names

```
tx = floor(x / 512)    tz = floor(z / 512)    key = "<tx>_<tz>"
origin = (512 tx, 0, 512 tz)       local = (x - 512 tx, y, z - 512 tz)
cx = floor(x / 128)    cz = floor(z / 128)    cell key = "<cx>_<cz>"
```

A 512 m tile holds 4 × 4 cells of 128 m, so cell keys divide by 4 to give the tile (`tile_of_cell` in `valdrada_omni/stream.py`). The cell keys appear in `render.load`.

- USD prim names cannot contain `-`, so `city_to_usd.py` (`prim_name`) writes a negative component with an `n` prefix: `2_-6` becomes `T2_n6`. The layer file keeps the key (`2_-6.usda`) and the prim's `customData` has `tile`, `originX` and `originZ`. Look up tiles by key, not by prim name.
- Each tile layer has an identity root. The translate to the tile origin is authored once, on the prim in `city/city.usda` that payloads the layer. A second translate inside the tile layer would place every tile at twice its origin.
- Source geometry from one tile can reach a few metres into the next (a road laid by a neighbour overhangs its edge). `tileAsk` in `sim/shared/geo.js` asks the neighbouring tile's surface within 8 m of an edge for this reason.
- `metersPerUnit = 1` and `upAxis = "Y"` are set on every stage the exporters write. No consumer rescales: a `render.state` position and a USD translation are the same numbers.

## Winding and UV signs

USD, the protocol and the compiled tiles are right-handed, and a face is front-facing when its vertices run counter-clockwise seen from the normal side. In the tile frame, x is east and z is south, so a ring that is counter-clockwise in (x, z) has a -Y normal when triangulated in that order. `tile_to_usd.py` handles it in these places:

| Surface | Rule | Reason |
|---|---|---|
| Roof deck | emits triangles `(a, c, b)` | `(a, b, c)` of a counter-clockwise ring faces down |
| Walls | outward normal is `(dz, -dx)` for an outer ring; courtyard rings go the other way | puts the face on the street side |
| Wall UV | `u = -(s / bay_w + phase_u) / K` | with +u along the ring, dP/du × dP/dv would point into the wall and mirror normal maps; the minus sign makes it the outward normal |
| Ground, roofs, roads | `u = (x + ox) / tile`, `v = -(z + oz) / tile` | makes dP/du × dP/dv point along +Y; the sidewalk map is rotated onto the street grid (`MG_A`, `MG_B`) |

Generated maps are written with row 0 at the bottom (`usd_tex._write_map` flips the array), because `UsdUVTexture` has its st origin at the lower left. Normal maps use the OpenGL convention (+X = +u, +Y = +v), read raw with `scale = 2` and `bias = -1`. Wall textures clamp in v so a wall never samples across an atlas zone; ground and roofs repeat.

## Cameras and actor poses

| Source | What the renderer receives | What it does |
|---|---|---|
| Script camera (`Transform` in the API frame) | the core converts position with `toThree` and orientation with `camQuat`, and sends `camera.pos`, `camera.quat` in `render.capture` | sets the USD camera pose directly |
| Vehicle | position and quaternion of the model frame in the tile frame, in the ATRK block of `render.state` | writes translate and orient on the pool prim |
| Label `location`, `yaw` | the renderer reports poses in the tile frame; `labelsOut` in `bridge.js` converts them back with `fromThree` | your script reads ENU values |

## Common mistakes

| Symptom | Cause | Check |
|---|---|---|
| Every tile lands at twice its origin | a translate inside the tile layer as well as on the `/World/Tiles/T…` prim | the tile layer must have no `xformOpOrder` |
| A whole block is 512 m off | `int()` or rounding instead of `floor()` at a negative coordinate | `floor(x / 512)`, `floor(z / 512)` |
| Facades look mirrored, normal maps invert | u not negated on walls, or v not negated on ground | the UV table above |
| A car drives sideways | prototype authored facing +X, but the model frame faces +Z | [Actor tracks](/reference/actor-tracks) |
| A roof is invisible from above | deck triangulated `(a, b, c)` | the deck is `(a, c, b)` |
| A looked-up tile is not found | prim name used instead of key (`T2_n6` vs `2_-6`) | `customData["tile"]` |

## Related

- [Conversion overview](/explanation/conversion/overview)
- [Tile translation](/explanation/conversion/tiles)
- [USD scene layout](/reference/usd-scene-layout)
- [Streaming and regions](/explanation/streaming): how the tile keys are used at run time.
