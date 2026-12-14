---
title: How to find buildings by name, use and place
kind: how-to
---

# How to find buildings by name, use and place

Goal: ask the core for buildings (every hospital, school or police station, the building nearest a point, the building
under a pixel of a depth image) with `World.get_buildings`, `get_building` and `get_building_at`, and read the same
facts back from an exported USD tile.

```mermaid
flowchart LR
  S["data/data/buildings_meta/1_-5.json<br/>one shard per compiled tile"]
  C["core: map.get_buildings<br/>core/api/buildings.mjs"]
  P["spatialtwin: World.get_buildings,<br/>get_building, get_building_at"]
  S -- "shard read the first time a query reaches its tile" --> C
  P -- "request on port 2000" --> C
  C -- "rows: id, name, use, class, BIN, BBL, footprint" --> P
```

Nothing here needs a renderer or a GPU: a bare `node tools/core/serve.mjs` is enough. A query searches these tiles:

| The query names | Tiles searched |
|---|---|
| `tile=` or an id | those tiles |
| `near=` | the tiles within `radius` of the point, anywhere in the city; at most 64 tiles, so `radius=50000` is a `bad_request` |
| `get_building_at` | the tile that holds the point (it has no `radius`) |
| nothing of the above | the tiles the core has loaded: the near ring round the spectator |

The sections below use the Harlem block the core starts on. Where the facts come from and how complete they are is on
[What we know about each building](/data/building-metadata).

## Before you start

Start a core and keep it running:

```bash
node tools/core/serve.mjs --port 2000 --host 127.0.0.1 --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
```

The log ends with these lines (the building counts depend on how many shards are installed):

```text
[core-api] listening on 127.0.0.1:2000
[api] Valdrada API 0.1.0 ready (host connected)
[core-api] building metadata: … buildings indexed in … tiles, … shards installed (read on demand)
[core-api] world ready in … s
```

`--idle-fps 0` turns off the core's idle frames; building queries are plain requests and work either way. Run the Python
below from any directory with the client on the path (`PythonAPI/` of the checkout, or the installed `spatialtwin`
package). The outputs below were pasted from a run against a core on this checkout with the whole-city sidecar installed.

## 1. Connect and count

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()

everything = world.get_buildings()
print(len(everything), "buildings")
print(everything[0])
by_use = everything.count_by("use")                       # {use: how many}
print(sorted(by_use.items(), key=lambda kv: -kv[1])[:3])
```

```text
5845 buildings
Building(0_-7:0 '119 Street Tennis Comfort Station', class=Q1, 345A RIVERSIDE DRIVE)
[('walk-up apartment building', 2319), ('elevator apartment building', 643), ('three-family walk-up', 598)]
```

`get_buildings()` with no argument returns every building in the tiles the core has loaded, as a `BuildingList`: a plain
`list` of `Building` with `filter`, `find` and `count_by` helpers. Each `Building` prints as `id`, then its name or its
use, its PLUTO class and its address.

## 2. Find the hospitals, schools and police stations

```python
hospitals = world.get_buildings(use="hospital")
police = world.get_buildings(use="police station")
schools = world.get_buildings(use="school")
print(len(hospitals), len(police), len(schools))

print(hospitals.count_by("use"))
print(schools.count_by("use"))
```

```text
7 6 39
{'hospital': 6, 'hospital staff housing': 1}
{'parochial school': 6, 'private school': 1, 'public school': 31, 'vacant land (school site)': 1}
```

`use` is the plain-words use label that Valdrada derives from the PLUTO building class. It is matched as a substring
of that label, case-insensitively, so `"hospital"` also returns the building whose use is `hospital staff housing`, and
`"school"` also returns `parochial school`, `private school` and `vacant land (school site)`. Ask for the class instead
when you want exactly one kind: `bldgclass` is a code prefix (`"I1"` is hospitals, `"Y2"` is police, `"W1"` is public
schools, `"I"` is every health facility). `use` matches the label only; the land-use name has its own filter,
`landuse`.

```python
hospitals = world.get_buildings(bldgclass="I1")
for b in hospitals:
    print(b.id, b.use, "|", b.address, "|", b.floors, "floors,", round(b.height, 1), "m, built", b.year)

print([b.id for b in world.get_buildings(bldgclass="Y2")])
print(world.get_buildings(bldgclass="W1").count_by("use"))
print(world.get_buildings(bldgclass="I").count_by("use"))
```

```text
1_-5:39 hospital | 1091 AMSTERDAM AVENUE | 13 floors, 58.1 m, built 1954
1_-5:77 hospital | 1091 AMSTERDAM AVENUE | 13 floors, 36.3 m, built 1954
1_-5:82 hospital | 1101 AMSTERDAM AVENUE | 11 floors, 41.6 m, built 1920
1_-5:86 hospital | 421 WEST 114 STREET | 14 floors, 41.6 m, built 1920
4_-5:12 hospital | 1875 MADISON AVENUE | 9 floors, 38.4 m, built 1989
4_-5:181 hospital | 1752 PARK AVENUE | 7 floors, 29.6 m, built 2013
['2_-7:19', '2_-7:158', '3_-6:14', '4_-8:474', '4_-8:724', '4_-4:215']
{'public school': 31}
{'clinic': 11, 'hospital': 6, 'nursing home': 3, 'hospital staff housing': 1, 'adult care facility': 6, 'health facility': 4}
```

Filters combine with AND, and `limit` caps the rows:

```python
print(world.get_buildings(use="hospital", tile="1_-5", limit=2))
print(world.get_buildings("*amsterdam*", bldgclass="I1"))    # free text; a glob has to match a whole field
print(world.get_buildings(name="plimpton"))                  # unnamed buildings never match a name
print(len(world.get_buildings(landuse="public facilities")), len(world.get_buildings(landuse="08")))   # a land-use name, or its code
```

```text
[Building(1_-5:39 'hospital', class=I1, 1091 AMSTERDAM AVENUE), Building(1_-5:77 'hospital', class=I1, 1091 AMSTERDAM AVENUE)]
[Building(1_-5:39 'hospital', class=I1, 1091 AMSTERDAM AVENUE), Building(1_-5:77 'hospital', class=I1, 1091 AMSTERDAM AVENUE), Building(1_-5:82 'hospital', class=I1, 1101 AMSTERDAM AVENUE)]
[Building(2_-6:14 'Plimpton Hall', class=H8, 1235 AMSTERDAM AVENUE)]
471 471
```

The first positional argument is free text matched against the use, the class description, the name, the address and
the class code. A `*` or `?` turns any text filter into a glob that must match a whole field, so write `*amsterdam*`, not `amsterdam*`: the
address is `1091 AMSTERDAM AVENUE`. A pattern is at most 128 characters.

## 3. Find the buildings nearest a point

`near` takes a `Location` in the API's ENU metres and returns the buildings whose footprint comes within `radius`
metres (default 150), nearest first, each with `distance` (0 when the point is inside):

```python
m = world.get_map()
corner = m.geolocation_to_location(40.80955, -73.95905)      # W 120th St & Amsterdam Ave
for b in world.get_buildings(near=corner, radius=60, limit=4):
    print(f"{b.distance:5.1f} m  {b.id:<9} {b.name or b.use:<34} {b.address}")
```

```text
 13.9 m  2_-6:109  elevator apartment building        1221 AMSTERDAM AVENUE
 16.3 m  1_-6:72   Whittier Hall (Teachers College)   1220 AMSTERDAM AVENUE
 32.8 m  2_-6:14   Plimpton Hall                      1235 AMSTERDAM AVENUE
 45.1 m  2_-6:181  elevator apartment building        1211 AMSTERDAM AVENUE
```

`near` composes with the other filters, which is how to ask for the nearest hospital:

```python
nearest = world.get_buildings(use="hospital", near=corner, radius=1000, limit=1)[0]
print(nearest.id, nearest.address, f"{nearest.distance:.0f} m from the corner")
print(nearest.location, nearest.bounding_box.extent)
```

```text
1_-5:82 1101 AMSTERDAM AVENUE 442 m from the corner
Location(x=822.130, y=2511.680, z=3.520) Vector3D(x=26.085, y=33.325, z=20.790)
```

`Building.location` is the footprint centroid at the base elevation; `bounding_box` is the axis-aligned box in the same
frame (centre at mid-height, half sizes in `extent`). Pass `footprint=True` to add the outline: `footprint` is the outer
ring and `holes` the courtyards, each a list of `Location` (a ring is not closed: the last vertex does not repeat the
first).

## 4. Name the building under a pixel

`get_building_at(location)` returns the building whose footprint holds the point's x and y (the smallest one where
footprints overlap), or `None` for a street, a park, a courtyard or a tile that was never compiled. To name what a
pixel of a depth image shows, follow these steps:

```mermaid
flowchart LR
  D["depth plane<br/>depth_image.to_numpy()[v, u], metres"] --> U["unproject: point in the camera frame<br/>(d, -(u-cx)*d/f, -(v-cy)*d/f)"]
  U --> T["camera.transform_point<br/>(depth_image.transform) = world Location"]
  T --> B["world.get_building_at(location)"]
  B --> R["Building or None"]
```

The depth plane holds metres along the camera's forward axis, so with a pinhole model the point in the camera's
frame is `(d, -(u - cx) * d / f, -(v - cy) * d / f)`:

```python
import math
from spatialtwin import Location, Rotation, Transform
from spatialtwin.util import camera_intrinsics

W, H, FOV = 1280, 720, 90.0
f, cx, cy = camera_intrinsics(W, H, FOV)[0][0], W / 2, H / 2

hospital = world.get_building("1_-5:39")
eye = Location(hospital.location.x - 70, hospital.location.y - 70, 12)
yaw = math.degrees(math.atan2(hospital.location.y - eye.y, hospital.location.x - eye.x))
camera = Transform(eye, Rotation(yaw=yaw))                  # the pose the depth.transform of a capture would carry


def unproject(u, v, depth):
    """Pixel (u, v) of a depth plane with `depth` metres along the view axis -> a world Location."""
    return camera.transform_point(Location(depth, -(u - cx) * depth / f, -(v - cy) * depth / f))
```

With a real capture (a [depth capture](/how-to/capture-rgb-semantic-depth)), `depth` is `depth_image.to_numpy()[v, u]` and
`camera` is `depth_image.transform`:

```python
depth = latest["depth"]                                     # a DepthImage, see the capture page
f, cx, cy = camera_intrinsics(depth.width, depth.height, depth.fov)[0][0], depth.width / 2, depth.height / 2
d = float(depth.to_numpy()[v, u])                           # metres along the view axis, 1000 for sky
world_point = depth.transform.transform_point(Location(d, -(u - cx) * d / f, -(v - cy) * d / f))
print(world.get_building_at(world_point))
```

This page runs against a core without a renderer, so there is no plane to read: the next function stands in for it by
casting the pixel's ray against the building's own footprint, which is the distance a depth plane would hold at a facade
pixel.

```python
def stand_in_depth(b, u, v):
    """Distance along the view axis at which pixel (u, v) meets b's wall (what depth[v, u] holds at a facade)."""
    ring = world.get_buildings(tile=b.tile, footprint=True)
    ring = next(x for x in ring if x.id == b.id).footprint
    far = unproject(u, v, 1000.0)
    dx, dy = far.x - eye.x, far.y - eye.y
    hits = []
    for p, q in zip(ring, ring[1:] + ring[:1]):       # the last vertex joins the first
        ex, ey = q.x - p.x, q.y - p.y
        den = dx * ey - dy * ex
        if abs(den) < 1e-9:
            continue
        t = ((p.x - eye.x) * ey - (p.y - eye.y) * ex) / den
        s = ((p.x - eye.x) * dy - (p.y - eye.y) * dx) / den
        if t > 0 and 0 <= s <= 1:
            hits.append(t * 1000.0)
    return min(hits) if hits else None


u, v = W // 2, H // 2                                        # the middle of the frame
d = stand_in_depth(hospital, u, v)
print(f"depth at ({u}, {v}): {d:.2f} m")

wall = unproject(u, v, d)
print("on the wall:", wall, "->", world.get_building_at(wall))
inside = unproject(u, v, d + 0.3)                            # step 0.3 m through the wall
print("0.3 m in:   ", inside, "->", world.get_building_at(inside))
```

```text
depth at (640, 360): 72.61 m
on the wall: Location(x=786.931, y=2410.351, z=12.000) -> Building(1_-5:39 'hospital', class=I1, 1091 AMSTERDAM AVENUE)
0.3 m in:    Location(x=787.144, y=2410.564, z=12.000) -> Building(1_-5:39 'hospital', class=I1, 1091 AMSTERDAM AVENUE)
```

A depth plane measures the wall surface, and the surface is the footprint's edge. A point exactly on the edge can fall
either side of it once the depth has noise, so step a little along the ray before asking. A pixel that shows sky,
water or open ground, or a building in a tile that is not compiled, returns `None`.

When the ray lands beside a footprint rather than inside it, ask for the nearest footprint instead of the containing
one:

```python
beside = unproject(u, v, d - 1.5)                            # a point in the street, 1.5 m short of the wall
print("1.5 m short: ", world.get_building_at(beside))
print("nearest within 3 m:", world.get_buildings(near=beside, radius=3, limit=1))
```

```text
1.5 m short:  None
nearest within 3 m: [Building(1_-5:39 'hospital', class=I1, 1091 AMSTERDAM AVENUE)]
```

A courtyard is not inside its building. The footprint of 125 buildings has holes, and a point in one answers `None` from
`get_building_at`, while `near` still finds the building and says how far its wall is:

```python
with_court = next(b for b in world.get_buildings(footprint=True) if b.holes)
ring = with_court.holes[0]
yard = Location(sum(p.x for p in ring) / len(ring), sum(p.y for p in ring) / len(ring), 0)
print(with_court.id, len(with_court.holes), "courtyard(s)")
print("get_building_at the courtyard:", world.get_building_at(yard))
for b in world.get_buildings(near=yard, radius=30, limit=2):
    print(f"{b.distance:5.1f} m  {b.id}")
```

```text
0_-6:3 1 courtyard(s)
get_building_at the courtyard: None
  2.9 m  0_-6:3
 14.5 m  0_-6:1
```

## 5. Read the same facts from an exported USD tile

[`tools/usd/tile_to_usd.py`](/how-to/export-usd) writes five string attributes onto each building from the same
sidecar: `valdrada:name`, `valdrada:bldgclass`, `valdrada:use`, `valdrada:bin` and `valdrada:bbl`. An empty string means
the city has no value.

```mermaid
flowchart LR
  M["data/data/buildings_meta/1_-5.json"] --> E["tools/usd/tile_to_usd.py --tile 1_-5"]
  M --> Q["core: map.get_buildings"]
  E --> W["/Tile/Buildings/B0039<br/>valdrada:* attributes"]
  E --> R["/Tile/Buildings/Roof_pavers<br/>primvars:valdrada:buildingId per face"]
  Q --> P["Python Building.id = 1_-5:39"]
```

The attributes sit on `/Tile/Buildings/B<index:04d>`, the building's wall mesh (its `_Store` mesh when it has no wall), and
the Python `Building.id` is `<tile>:<index>`, so `1_-5:39` is prim `B0039` in `1_-5.usda`. Roofs are merged per membrane
into `/Tile/Buildings/Roof_<membrane>` meshes, so a roof carries its building as a per-face integer primvar,
`primvars:valdrada:buildingId`, holding the building index. Export the tile from the repository root; the converter
needs `usd-core`:

```bash
uv run --with usd-core --with numpy --with pillow python tools/usd/tile_to_usd.py \
    --tile 1_-5 --out /tmp/usd_meta --textures /tmp/usd_meta/textures
```

```text
tile        : 1_-5  origin=[512, -2560]  res=128
buildings   : 151 (unbuildable: 0)
roads       : 29
furniture   : 987
ground      : terrain-grid 129x129
...
stage       : /tmp/usd_meta/1_-5.usda (11093571 bytes)
```

The export took about five minutes. Read the prim and compare it with the API:

```python
from pxr import Usd

stage = Usd.Stage.Open("/tmp/usd_meta/1_-5.usda")
prim = stage.GetPrimAtPath("/Tile/Buildings/B0039")
print({k: prim.GetAttribute(f"valdrada:{k}").Get() for k in ("name", "bldgclass", "use", "bin", "bbl")})
print("height", round(prim.GetAttribute("height").Get(), 2), "floors", prim.GetAttribute("floors").Get())

b = world.get_building("1_-5:39")
print(b.bldgclass == prim.GetAttribute("valdrada:bldgclass").Get(), b.bin == prim.GetAttribute("valdrada:bin").Get(),
      b.bbl == prim.GetAttribute("valdrada:bbl").Get())
```

```text
{'name': '', 'bldgclass': 'I1', 'use': 'hospital', 'bin': '1090071', 'bbl': '1018660001'}
height 58.07 floors 13
True True True
```

Select the hospitals of a tile the same way, by walking the prims. Compare on the class: the API's `use="hospital"` is a
substring match and would also return `1_-5:81`, the hospital staff housing, which the prims' `==` test does not:

```python
in_usd = [p.GetPath().pathString for p in stage.Traverse()
          if p.GetAttribute("valdrada:bldgclass").IsValid() and p.GetAttribute("valdrada:bldgclass").Get() == "I1"]
print(in_usd)
print([b.id for b in world.get_buildings(bldgclass="I1", tile="1_-5")])
```

```text
['/Tile/Buildings/B0039', '/Tile/Buildings/B0077', '/Tile/Buildings/B0082', '/Tile/Buildings/B0086']
['1_-5:39', '1_-5:77', '1_-5:82', '1_-5:86']
```

A roof is not on `B0039`. A roof hit resolves to its building through the face primvar of the merged roof mesh:

```python
from pxr import UsdGeom

roof = stage.GetPrimAtPath("/Tile/Buildings/Roof_pavers")
ids = list(UsdGeom.PrimvarsAPI(roof).GetPrimvar("valdrada:buildingId").Get())
print(roof.GetName(), len(ids), "faces,", ids.count(39), "of them building 39")
face = ids.index(39)                                          # the face a ray hit on this mesh
print(f"face {face} -> /Tile/Buildings/B{ids[face]:04d} ->", world.get_building(f"1_-5:{ids[face]}"))
```

```text
Roof_pavers 2154 faces, 302 of them building 39
face 604 -> /Tile/Buildings/B0039 -> Building(1_-5:39 'hospital', class=I1, 1091 AMSTERDAM AVENUE)
```

Only the five `valdrada:*` attributes and the roof primvar carry identity; the prim's `height`, `floors` and `landmarkId` are the tile's own values. A
tile exported before the sidecar existed, or with `--building-meta ""`, has no `valdrada:*` building attributes at all.

## When a filter is wrong

The query is strict: an unknown parameter, a wrong type, an empty list or an over-long pattern is a `bad_request` error
rather than an empty result.

| Call | Result |
|---|---|
| `get_buildings(limit=0)` or `limit=True` | `SpatialTwinError`, code `bad_request`: `limit must be an integer >= 1` |
| `get_buildings(use="")` | `bad_request`: `use must be a non-empty string` |
| `get_buildings(use="x" * 129)` | `bad_request`: `use is longer than 128 characters` |
| `get_buildings(near=p, radius=50000)` | `bad_request`: the query would reach more than 64 tiles |
| `get_buildings(radius=10)` | `ValueError: radius needs near`, raised in Python before any request |

## Other lookups

- Run the example: `PythonAPI/examples/find_buildings.py --port 2000` runs the use and nearest-point queries of steps 2 and
  3 against a bare core.
- One building by id, BIN or BBL: `world.get_building("1_-5:39")` takes an id. The raw request also accepts `bin` and
  `bbl` for an exact lookup (`client._transport.call("map.get_buildings", {"bbl": "1018660001"})`); a tax lot can hold
  several buildings, and that one returns two.
- A list of uses: `use` and `bldgclass` take a list and match any. `world.get_buildings(bldgclass=["Y", "I"])` is every
  government-installation building and every health building (PLUTO classes `Y` and `I`).
- No building at a point: a location in the Hudson, or over a tile that is not compiled, returns `None`. A filter that
  matches nothing returns an empty `BuildingList`, not an error.

::: warning The sidecar has to exist
`map.get_buildings` fails with `no_building_metadata` when `data/data/buildings_meta/index.json` or the shard of a tile
the query names is missing. Any other tile without a shard is skipped and `get_buildings` emits a `UserWarning` that
lists it. A fresh clone has the 24 Harlem block shards; the rest of the city (300 MB, not in git) comes from
`uv run --with huggingface_hub python tools/metadata/fetch_building_meta.py`, or from a build with
`tools/metadata/build_building_meta.py` (see [Get the whole city](/data/building-metadata#get-the-whole-city) and
[Rebuild the sidecar](/data/building-metadata#rebuild-the-sidecar)).
:::

## Related

- [Reference: Python API, Map](/reference/python-api/map#buildings) — every signature, parameter and error.
- [What we know about each building](/data/building-metadata) — sources, coverage and licences.
- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth) — the depth plane step 4 reads.
- [How to export the city to USD](/how-to/export-usd) — the tile export step 5 reads.
