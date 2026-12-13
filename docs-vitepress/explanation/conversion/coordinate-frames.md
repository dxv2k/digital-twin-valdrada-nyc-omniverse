---
title: "Conversion: coordinate frames and units"
kind: explanation
---

# Coordinate frames and units

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

A Valdrada scene passes through at least six frames before a pixel appears. The API speaks ENU metres; the browser,
the protocol, glTF and USD share a Y-up frame; Unreal is Z-up centimetres and left-handed; a vehicle model has its own
forward. Most conversion bugs are not geometry bugs — they are one of these frames applied twice, applied with the wrong
sign, or applied with a scale that belonged to another renderer.

The good news is that the system has exactly **one** permutation between the simulation's frame and the render frames.
The rest is units and handedness.

![Six frames with their axes and one camera convention table](/diagrams/conv-frames-map.svg)

*What to notice: the first two rows are plan views, so the third axis is drawn as a dot. API uses y north and z up;
the browser, glTF and USD use y up and z south. Unreal keeps the same compass directions but turns the plan 90 degrees on
paper (y south, z up) and is left-handed. The vehicle panel is a side profile: its forward is +Z, not the world's -Z.*

## Why there are so many frames

The API follows a driving-simulator convention (`PythonAPI/spatialtwin/geometry.py:1-6`): locations are ENU metres, yaw is degrees counter-clockwise from
east, and a camera looks along its body +X with +Z up. That is a robotics convention, and it is what existing client
scripts expect.

The browser was written in three.js, whose cameras look down local -Z with +Y up and whose world is Y-up. The tile
compiler stores plan coordinates as `(x, z)` with heights in `y` because the renderer wants that directly. OpenUSD
inherits the same Y-up convention, and glTF 2.0 is Y-up by specification, so the browser, the cell packages and USD all
ended up in one frame (`docs-vitepress/specs/cell-package.md:12-18`). Unreal is the outlier: Z-up, centimetres, and a left-handed basis.

The conversion therefore does not "convert from three.js" or "convert from Unreal". It converts *from the compiled
tile and model data*, whose native frame is the Y-up one.

| Frame | Axes | Handedness | Units | Origin | Camera |
|---|---|---|---|---|---|
| API / ENU | x east, y north, z up | right | metres | 40.7831 N, 73.9712 W | body +X forward, +Z up |
| Tile / three.js / protocol | x east, y up, z south | right | metres | tile origin, or world origin | local -Z forward, +Y up |
| glTF cell package | +X east, +Y up, +Z south | right | metres | cell root at the cell origin | glTF's own |
| USD stage | x east, y up, z south | right | metres, `metersPerUnit = 1` | world origin | local -Z forward, +Y up |
| Unreal Engine 5 | X east, Y south, Z up | left | centimetres | world origin | +X forward, +Z up |
| Vehicle GLB local | +X left, +Y up, +Z forward | right | metres | footprint centre, wheels on y = 0 | — |

The first five are world frames. The last is an object frame: a vehicle's own axes, which is why its forward is +Z
while the world's north is -Z.

## The one permutation, and the two constants

`sim/shared/geo.js:1-20` defines the projection. Everything else is a permutation of its output with no offset and
no scale:

```
x_t = x_api        y_t = z_api        z_t = -y_api
x_api = x_t        y_api = -z_t       z_api = y_t
```

with the anchor and metres per degree

```
LAT0 = 40.7831                    LON0 = -73.9712
M_PER_DEG_LAT = 111132.0
M_PER_DEG_LON = 111320.0 * cos(LAT0) = 84290.141 m/deg
x_api = (lon - LON0) * M_PER_DEG_LON
y_api = (lat - LAT0) * M_PER_DEG_LAT
```

This is a rotation about the X axis by -90 degrees. Its determinant is +1, so it preserves distances, angles, winding
and handedness. No face has to be reversed because of this step.

The vertical is absolute, not relative to the ground: the flat city's terrain plane is 3.240 m above the water plane,
the asphalt is 3.385 m, and the sidewalk and building bases are 3.520 m. A tile stores terrain heights and building
`baseY` in this absolute datum; it stores x and z tile-local.

![The junction carried through every frame](/diagrams/conv-frames-worked.svg)

*What to notice: the tuple changes shape but not length. The point is 0.125 m inside tile 2_-6's west edge and
132.559 m south of its north edge (379.441 m north of its south edge); in Unreal it is the same point at 100 times the
numbers, with y negative because Unreal's +Y points south while the point is north of the origin.*

## Tiles, cells and the index arithmetic

The compiled grid is 512 m tiles, keyed by the floor of the world coordinate divided by 512:

```
tx = floor(x / 512)        tz = floor(z / 512)        key = "<tx>_<tz>"
origin = (512 tx, 0, 512 tz)
local = (x - 512 tx, y, z - 512 tz)
```

A 512 m tile contains exactly 4 x 4 cells of 128 m, so the cell grid nests without a second convention:

```
cx = floor(x / 128)        cz = floor(z / 128)        origin = (128 cx, 0, 128 cz)
```

Floors matter at the seam. `-2939.441 / 512 = -5.741`, whose floor is `-6`, so the junction is in tile `2_-6`, not
`2_-5`. In that tile's frame z points south, so the tile origin `-3072` is its **north** edge and `-2560` is its south
edge; the point's local z is `-2939.441 - (-3072) = 132.559 m`, i.e. 132.559 m south of the north edge and 379.441 m
north of the south edge. The point is 0.125 m from the western edge, which is exactly the kind of coordinate where a
rounding cast instead of a floor puts a point in the neighbouring tile.

USD identifiers cannot contain `-`, so the tile prim rewrites a negative component with an `n` prefix:
`2_-6` becomes `T2_n6`. The layer file keeps the true key (`2_-6.usda`) and the prim's `customData` carries it. A
lookup by string must use the key, not the prim name.

Geometry inside a tile is tile-local, so values normally run 0..512 in x and z. They are allowed to go outside that
range: a road or lawn laid by a neighbouring tile can overhang the frame by metres, and the converter keeps it. The
tile's `customData` and layer metadata record `originX`/`originZ` so a consumer can recover world coordinates without
guessing.

## Units

Metres are the unit of every source and every USD layer. `metersPerUnit = 1` is written explicitly on the master, each
tile, the far ring and the scene, and `upAxis = "Y"`. The live client does not rescale anything: a protocol position
and a USD translation are the same numbers.

Unreal is the only centimetre frame. `ValdradaFrames.h:1-14` converts a tile-frame position and quaternion as

```
Pos(x, y, z)   = (100 x, 100 z, 100 y)          // X east, Y south, Z up
Quat(qx,qy,qz,qw) = (-qx, -qz, -qy, qw)
Dir(x, y, z)   = (x, z, y)
```

The cell build uses the same map in Python (`tools/ue/r1c_cells.py:112-130`: "M_ue = C M_gltf C^-1, C = 100 x (x, z, y)"). A
`.vcel` instance row is twelve floats: the three scaled basis rows and the location, already in Unreal axes and
centimetres.

## Handedness, winding and the sign of a quaternion

The API-to-tile map is a rotation, but the tile-to-Unreal map is a **reflection**: swapping two axes has determinant
-1. That is why the quaternion does not simply permute its vector part. The plugin negates two imaginary components,
`(-qx, -qz, -qy, qw)`, and why `r1c_cells.py` takes the determinant of the converted matrix and flips a scale column
when it is negative. A reflection is a change of coordinate convention, not a mirror of the object. Do not "fix" a
mirrored facade with a -1 scale: the exported geometry is already correct, and a negative scale flips normals and
culling.

Winding follows the same rule. In the tile frame, x is east and z is south, so a ring with positive shoelace area in
`(x, z)` has a **-Y** normal when triangulated in that order. The converter's roof deck therefore emits `(a, c, b)`,
not `(a, b, c)`, to face +Y. Walls use the outward normal `(dz, -dx)` for a positive (CCW) outer ring, and the
opposite direction for a clockwise courtyard ring. The source ground soups are already +Y-up with their winding stored,
so the converter keeps the stored index order rather than re-deriving it.

USD, glTF and three.js are right-handed and treat a counter-clockwise face seen from the normal side as front. Unreal
is left-handed, so a face that is counter-clockwise in the tile frame reads clockwise there; the engine's import and the
cell conversion account for that. `docs-vitepress/specs/cell-package.md` allows a mirrored instance to carry a negative X scale;
the tile converter never does.

## UV signs, image orientation and normal maps

Two deliberate minus signs keep tangent frames right-handed:

- **Walls.** With `+u` pointing along the ring, `dP/du x dP/dv` points into the wall. The exporter negates u:
  `u = -(s / bay_w + phase_u) / K`. A tangent-space normal map's +X then stays to the outward normal's right. The
  exporter's wall-UV witness prints the dot product per tile so a regression is visible.
- **Ground and roofs.** The planar map is `u = (x + ox) / tile`, `v = -(z + oz) / tile`. The negated v makes
  `dP/du x dP/dv` point along +Y, the surface normal, so a normal map lights from the correct side. The sidewalk adds
  a rotation onto the Manhattan street grid (`MG_A`, `MG_B`), still with the same handedness.

The generated images are written with row 0 at the bottom (`usd_tex._write_map` flips the arrays), because
`UsdUVTexture`'s st origin is the lower left. Normal maps use the OpenGL convention (+X = +u, +Y = +v), declared raw
with `scale = 2` and `bias = -1`. Walls clamp in v so a wall never samples across an atlas zone; ground and roofs
repeat. A glTF cell package carries UVs in glTF's own convention, which its loader resolves; that is a separate
contract and not an input to the USD export.

## Camera conventions

There are three camera conventions and no hidden fourth:

- **API:** the camera is a body at +X forward, +Y left, +Z up; yaw 0 looks east.
- **three.js and USD:** the camera looks down local -Z with +Y up. The render protocol's `camera.pos`/`camera.quat`
  are in the tile frame and are applied unchanged by both the browser and the live Kit client.
- **Unreal:** the camera looks +X with +Z up. `ValdradaFrames.h`'s `CameraRotation` takes the protocol quaternion,
  rotates its (0,0,-1) forward and (0,1,0) up into world directions, then builds a view rotation from those; the
  horizontal field of view is derived from the vertical one and the aspect ratio.

The terrain and road heights are the same datum in all three. An actor's pose is metres in the tile frame; the API's
`Location` is ENU, so a protocol row and an API call differ by the permutation but not by an offset.

## What goes wrong most often

| Symptom | Cause | Where to look |
|---|---|---|
| Every tile lands at twice its origin | A translate in the tile layer as well as on the master prim | the tile layer must have no `xformOpOrder`; the master owns the translate |
| A whole block is 512 m off | `int()` instead of `floor()` at a negative coordinate | `floor(x / 512)`, `floor(z / 512)` |
| Facades look mirrored, normal maps are inverted | u not negated on walls, or v not negated on ground | the sign rules above |
| Actors are tiny and near the origin | tile metres fed to Unreal without the x100 | `ValdradaFrames.h` |
| A car drives sideways | model +Z forward confused with world +X forward | `docs-vitepress/specs/actor-tracks.md`; the ATRK quaternion is already the model's |
| A tile's geometry is inside out | a roof deck triangulated in `(a,b,c)` | the deck is `(a,c,b)` because a positive ring has a -Y normal |

::: warning What is not verified here
The Unreal path's yaw conventions are not used for actors — the plugin consumes quaternions — so no Euler yaw formula
for Unreal vehicles is claimed. The exact float rounding of the projections (single versus double) is not part of the
contract; the worked example uses doubles from Python and rounds for display. The glTF UV convention is described only
at the level needed to explain why the USD writer flips images; the cell package's own UVs are the assets page's
subject.
:::
