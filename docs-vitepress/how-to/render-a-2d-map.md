---
title: How to render a 2D map of the streets and buildings
kind: how-to
---

# How to render a 2D map of the streets and buildings

Goal: write a PNG map of the streets and buildings round a point, with building footprints coloured by use and the street
names on it, then go between world coordinates and pixels and look streets up by name.

This needs **no renderer, no GPU and no third-party package**. The map is rasterised in pure Python from what the core
answers: the road graph (`map.get_road_segments`), the junctions and the building footprints. A bare `node tools/core/serve.mjs`
is enough. It is beyond what the Unreal client offers, which has no top-down map render; here the picture comes from the
core's data, so it looks the same with any renderer attached or none. Output below is pasted from a run on this checkout.

## Before you start

Start a core and keep it running:

```bash
node tools/core/serve.mjs --port 2000 --host 127.0.0.1 --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
```

The roads are those of the tiles streamed in around the spectator (1000 m), which on this start is the neighbourhood of
W 120th St & Amsterdam Ave; the buildings are the 24 compiled tiles of the Harlem block. The pasted run used `--port 2490`; the
listings show `2000`.

## 1. Read the road graph

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()
m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)       # W 120th St & Amsterdam Ave

print(len(m.get_road_segments()), "segments;", len(m.get_street_names()), "street names")
for s in m.get_road_segments(here, 60.0):                          # the segments within 60 m of a point
    print(f"{s.id:>4} {s.name or '-':<14} {s.length:5.0f} m  {s.width:4.1f} m wide  {s.lanes} lanes{'  one-way' if s.oneway else ''}")
```

```text
759 segments; 92 street names
   8 W 121 ST          40 m   9.1 m wide  1 lanes  one-way
  10 W 121 ST         140 m   9.1 m wide  1 lanes  one-way
  15 AMSTERDAM AVE     40 m  18.3 m wide  4 lanes
  30 AMSTERDAM AVE     60 m  18.3 m wide  4 lanes
  31 W 120 ST         140 m  18.3 m wide  2 lanes
  92 AMSTERDAM AVE     60 m  18.3 m wide  4 lanes
 104 AMSTERDAM AVE     40 m  18.3 m wide  4 lanes
 127 W 120 ST         260 m  18.3 m wide  2 lanes
```

A `RoadSegment` also has `polyline` (a `List[Location]`), `junction_a` / `junction_b` and `speed_limit`; the full list is in the
[reference](/reference/python-api/map#road-graph). On a one-way segment (`oneway`) cars always drive from the first polyline point to the
last: the core turns round the ones its traffic model runs the other way (`reversed`), so a route over the graph needs no second guess. Its `id` is the `road_id` of the waypoints on it, so the street a car is on is a
lookup away, and the waypoint, the junction and the arm carry the name too:

```python
j = m.get_junctions(here, 60.0)[0]
print(j.names, j.signalized)
wp = m.get_waypoint(here)
print(wp.road_name, wp.road_id)
print(sorted({s.name for s in m.get_street("W 12? ST")}))
```

```text
['AMSTERDAM AVE', 'W 120 ST'] True
AMSTERDAM AVE 104
['W 120 ST', 'W 121 ST', 'W 122 ST', 'W 123 ST', 'W 124 ST', 'W 125 ST', 'W 126 ST', 'W 127 ST', 'W 128 ST', 'W 129 ST']
```

CARLA's own `get_topology()` is there too, as `(entry, exit)` waypoint pairs, one per lane direction of every segment (a two-way
segment gives two):

```python
pairs = m.get_topology()
entry, exit_ = pairs[0]
print(len(pairs), entry.road_name, round(entry.s, 2), round(exit_.s, 2))
```

```text
1050 W 120 ST 119.99 0
```

(road 1 is one-way and runs against its own `s`, so the pair enters at the road's far end.)

Names are the city's centreline names, upper case and abbreviated (`AMSTERDAM AVE`, `W 120 ST`, `RIVERSIDE DR`), so a pattern
has to match that spelling. `get_street` takes the building filters' pattern: a case-insensitive substring, or a whole-string
wildcard with `*` (any run) and `?` (one character); `W 12? ST` is W 120 to W 129 ST.

## 2. Render the map

```python
img = m.render_2d(here, radius=300.0, size=1024, labels=True)
print(img)
print(img.save_to_disk("map.png"))
```

```text
Map2D(1024x1024, 0.586 m/px, center=Location(x=1024.125, y=2939.441, z=0.000), 17 legend entries)
map.png
```

![A 2D map of the 600 m round W 120th St & Amsterdam Ave: white streets with their names, Columbia's buildings in orange west of Amsterdam Avenue, apartment buildings in tans, yellow dots at the signalized junctions](/img/howto/render-2d-map.png)

*`map.png`: 600 m x 600 m, north up, 0.586 m per pixel. Amsterdam Avenue runs up the middle; Columbia's campus
(`college or university`, orange) is on its west side; the tans and oranges are walk-up and elevator apartment buildings and
two-family houses; the yellow discs are the signalized junctions; Morningside Park is the empty ground at the right.*

The image covers a square of `2 x radius` metres, `size` pixels a side. The default window (`radius=300`, `size=1024`) took 0.15 to 0.25 s,
0.23 s with labels, on this machine, from the call to the returned image (the first call of a process is the slow one). Writing the PNG takes 0.02 s. Layers can be switched off
with `buildings=False`, `roads=False`, `junctions=False`; `color_by` is `"use"` (default), `"landuse"` or `"height"`.

## 3. Read the legend

`img.legend` maps what the building colours mean to the colour, for the ones drawn, most numerous first. The colour of a use is
the same in every picture: a fixed table for the common uses (a hospital is always red, a school yellow, worship purple) and
otherwise a hue from a checksum of the name.

```python
for name, (r, g, b) in img.legend.items():
    print(f"  #{r:02x}{g:02x}{b:02x}  {name}")
```

```text
  #d69669  elevator apartment building
  #e8a014  college or university
  #e8be8c  walk-up apartment building
  #c47e64  co-op apartment building
  #be8c3c  theological seminary
  #ce8c78  condominium unit
  #f6c828  public school
  #f8ead0  one-family house
  #bea0dc  rectory
  #f0d0a0  three-family walk-up
  #f4deb8  two-family house
  #8c5abe  church, synagogue or chapel
  #5ab496  community center
  #deb85a  dormitory
  #3c9696  government installation
  #96c882  park
  #b0b0be  parking garage
```

The other colours are attributes: `img.background`, `img.road`, `img.road_casing`, `img.signal`, `img.label`.

## 4. Go between the world and the picture

`world_to_pixel` gives the `(u, v)` of a point (`u` to the right, `v` down) and `pixel_to_world` is its inverse, so you can mark
a building, or read a click back as a place. With Mount Sinai Morningside, a hospital 500 m south of the start:

```python
h = world.get_building("1_-5:39")
img2 = m.render_2d(h.location, radius=150.0, size=512)       # centred on it
u, v = img2.world_to_pixel(h.location)
print(f"{h.use}: pixel ({u:.1f}, {v:.1f}) colour {img2.get_pixel(int(u), int(v))} legend {img2.legend['hospital']}")
print(img2.pixel_to_world(u, v))
```

```text
hospital: pixel (256.0, 256.0) colour (214, 48, 49) legend (214, 48, 49)
Location(x=805.590, y=2429.010, z=3.520)
```

`img.pixels` holds the RGB bytes (3 per pixel, top row first), `img.get_pixel(u, v)` reads one, and `img.to_numpy()` gives a
`(height, width, 3)` `uint8` array when numpy is installed. To draw on the picture, hand it to Pillow or OpenCV and use
`world_to_pixel` for the positions.

## The whole thing as a script

`PythonAPI/examples/render_map.py` does steps 1 to 4 in about 40 lines: it prints the counts and the nearest junction, renders and
writes the map, and prints the legend.

```bash
python PythonAPI/examples/render_map.py --port 2000 --out map.png [--radius 300] [--size 1024] [--color-by use]
```

```text
759 road segments, 92 streets in the loaded graph
nearest junction: AMSTERDAM AVE & W 120 ST at Location(x=1011.667, y=2910.333, z=3.371)
rendered 1024x1024 px, 0.59 m/px, in 0.23 s
wrote map.png
legend (use):
  #d69669  elevator apartment building
  ...
W 120th & Amsterdam is pixel (512, 512); pixel (0, 0) is Location(x=724.125, y=3239.441, z=0.000)
```

(The legend lines are those listed in step 3.)

## Limits

- The roads are the streamed tiles' (1000 m round the spectator); a window that reaches past them has no streets there. The
  buildings are the 24 compiled tiles, wherever the spectator is.
- A footprint is drawn as the compiled outline, with its courtyards open; a building the sidecar lacks is not drawn. Nothing is
  drawn for trees, parks as such, water or the terrain: the empty ground is the background colour.
- Street names are placed along the longest segments that fit the text, at most twice per street, horizontally or turned to the
  street's direction, never upside down; a name that would overlap another is left out.
- The call raises `ValueError` before sending anything for a `size` outside 16 to 8192, a `radius` outside 1 to 50,000 m, a `center`
  with a non-finite coordinate, or an unknown `color_by`.

See also: [Python API: Map](/reference/python-api/map#_2d-map), [How to find buildings](/how-to/query-buildings),
[Wire protocol](/reference/wire-protocol#map-and-geo).
