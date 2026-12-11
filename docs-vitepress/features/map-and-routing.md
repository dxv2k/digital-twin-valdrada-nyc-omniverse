---
title: Map and routing
kind: feature
---

# Map and routing

`World.get_map()` returns a `Map`: the loaded lane graph of New York, queried in ENU metres. It gives lane poses for
spawning and driving (`get_spawn_points`, `get_waypoint`, `Waypoint.next`), junction and signal metadata
(`get_junctions`, `get_traffic_light_state`), a pedestrian router over sidewalks and crosswalks
(`plan_walk_route`), the surface under a point (`get_surface`) and WGS84 conversions
(`geolocation_to_location`, `transform_to_geolocation`). The map belongs to the simulation core, so these queries are
identical on every renderer and need no pixels.

![Map queries from the headless core at W 120th St and Amsterdam Ave](/img/feat/map-and-routing-overview.png)

*Produced by the page's own probe (`mapdata.py`) against `tools/core/serve.mjs --port 2130 --seed 1`, day, no
renderer: 227 `get_spawn_points(radius=320, spacing=30)` poses, 35 `get_junctions(radius=420)` and the 17 loaded
512 m tiles. The crop shows the footprints of the nine around the junction; the inset shows all 17. Spawn arrows are coloured by heading: blue east, green north, orange
west, magenta south. Look at the lane-centre arrows following the Manhattan grid, the red signalized junctions,
and the inset that shows all 17 tiles with the crop outlined. The blank outside the tiles is not a map gap; it is
outside this crop.*

## General features

**`World.get_map()`**
Returns a `Map` over the currently loaded city. It is a new wrapper per call, not a snapshot: every query hits the
live lane graph, so answers change when the spectator moves and more tiles load. `Map.name` is `"NYC"` and
`Map.geo_origin` is `{lat: 40.7831, lon: -73.9712}`.

**`Map.get_spawn_points(center=None, radius=150.0, spacing=30.0)`**
A list of `Transform` poses on lane centres, 0.3 m above the surface, facing the direction of travel. `center`
defaults to the spectator's position. Minor edges and edges shorter than 20 m are skipped; points begin 8 m inside
each junction mouth; `spacing` is the step along each lane. A two-way road yields points for both directions, one per
lane. The query does not test whether an actor already occupies the pose.

**`Map.get_waypoint(location, heading=None, max_distance=30.0)`**
The nearest lane point on a loaded non-minor edge within `max_distance`, or `None`. With no `heading`, a one-way
road follows its direction and a two-way road takes the forward direction; with a heading, the direction whose lane
bearing is closer to that yaw wins. `Waypoint.lane_id` is positive with the road's direction and negative against it.

**`Waypoint`**
A lane point with `id` (opaque `<edge>:<dir>:<lane>:<s>`), `road_id`, signed `lane_id`, `s` along the road,
`transform`, `lane_width`, `lanes`, `is_junction`, `road_class`, `oneway`, `speed_limit` (km/h) and `road_name` (the
street, `"AMSTERDAM AVE"`). `s` restarts at each road; it is not a distance from the spectator.

**`Waypoint.next(distance)`**
Waypoints `distance` metres ahead. On the same road it returns one point at the advance. Past the end it returns one
point per onward arm at the remaining distance, skipping the edge just left and any arm against a one-way's direction.
An empty list means the loaded graph has no onward edge.

**`Map.get_junctions(center=None, radius=120.0)`**
Junctions with three or more outgoing arms, nearest first. Each has `id`, `location`, `signalized`, `names` (the streets
that meet there, `['AMSTERDAM AVE', 'W 120 ST']`) and `arms`; an arm carries `road_id`, `heading`, `lanes`, `oneway`,
`road_class` and `road_name`. A merged junction is one entry, with its centre
computed from its merged nodes.

**`Map.get_road_segments(center=None, radius=None)`**, **`get_street(name)`**, **`get_street_names()`**
The road graph as data: a `RoadSegment` per road segment with its polyline, width, lanes, one-way flag, street name and
the junctions at its ends, from the same graph the waypoints use. A one-way segment's polyline always runs the way cars
drive. `get_street("W 12? ST")` finds streets by name with the building filters' wildcards. The core answers these with
no renderer (the browser backend does not); see [Road graph](/reference/python-api/map#road-graph).

**`Map.get_topology()`**
CARLA's call: the network as `(entry, exit)` waypoint pairs, one pair per lane direction of every segment, built from
the road segments.

**`Map.render_2d(center=None, radius=300.0, size=1024, ...)`**
A 2D map as an image, rasterised in pure Python from the road graph, the junctions and the building footprints: no
renderer, no third-party package. The Unreal client has no top-down map render; this works with none attached. See
[the 2D map](#a-2d-map-of-the-streets-and-buildings).

**`Map.plan_walk_route(start, end)`**
Returns `(length_metres, [Location, ...])` for a pedestrian route over loaded sidewalk edges plus corner links of
5–34 m between edge ends. The start and end snap to the nearest edge; a same-edge pair gets a direct segment. It
raises `SpatialTwinError('no_route')` when the graph is disconnected, which is common when the endpoint tiles have not
loaded. This is a walker route, not a vehicle route.

**`Map.get_surface(location)`**
`{'height': metres, 'kind': str | None, 'road': bool | None}` for the point. `kind` is the streamed surface class
string (`asphalt`, `sidewalk`, `curb`, `gutter`, `busred`, `paintW`, `paintY`, `grass`, `path`, ...); `road` is true
on the carriageway. When the tile has no surface answer both are `None`, but `height` can still be the terrain.

**`Map.geolocation_to_location(latitude, longitude, altitude=0.0)`** and **`transform_to_geolocation(location)`**
Convert between WGS84 and the ENU frame. Altitude is metres and defaults to 0, so a converted ground point starts at
the origin plane; the ground at W 120th St and Amsterdam Ave is about 3.4 m higher. The round trip is stable to seven
decimal places for latitude/longitude and three for altitude.

**`World.get_traffic_light_state(heading)`**
The signal state for traffic travelling at `heading` (yaw in degrees). Every signalized junction runs the same 40 s
cycle: north–south green 0–15 s, yellow to 18, all-red to 20; east–west green 20–35, yellow to 38, all-red to 40.
Returns `state`, `time_left`, `cycle` (40) and `axis` (`north_south` or `east_west`). It is a `World` method because
it is a property of the running simulation, not of the lane graph.

**Loaded-tile visibility**
Every query sees only the simulation ring: 512 m tiles whose centre is within 1,000 m of the spectator, unloaded
past 1,320 m plus a 0.7-tile margin. The ring moves with the spectator. To query another neighbourhood, move the
spectator, call `world.wait_until_loaded()`, then query. The core's `map.info` wire query reports `tiles_loaded`.

**Frames**
The Python API is ENU: x east, y north, z up, metres from 40.7831 N, −73.9712 W. The wire and take formats use the
internal frame x east, y up, z south. `Map` converts at its boundary; a client writing the wire protocol directly must
do the same. See [coordinate frames](/explanation/conversion/coordinate-frames).

![The map query surface and the two frames](/diagrams/feat-map-and-routing-queries.svg)

*The methods, their answers, and the loaded-tile condition. The left box is the frame conversion a script sees; the
bottom box is why a query can be empty even though the city exists somewhere else. Read this before the examples
below: every call is local to the simulation ring.*

## Routing and surfaces in practice

### A pedestrian route

The left panel below is a real `plan_walk_route` between two sidewalk points on opposite sides of the junction:
246.24 m and 79 path points. The router does not cut diagonally across the intersection; it follows sidewalk edges and
the corner links, then ends at the snapped endpoint.

```python
from spatialtwin import Location

m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)   # W 120th St and Amsterdam Ave
j = m.get_junctions(center=here, radius=60)[0]
length, path = m.plan_walk_route(
    j.location + Location(-60, -60, 0),
    j.location + Location(60, 60, 0),
)
print(length, len(path), path[0], path[-1])
```

### A lane chain for driving

The right panel walks 14 waypoints at 20 m intervals. The first is on road 104, lane 1, `s=14.87`, speed limit
40.2 km/h; after two steps the chain crosses onto road 15 and `s` restarts at 14.87. The heading, lane sign and
speed limit travel with each waypoint.

```python
wp = m.get_waypoint(here)
for i in range(14):
    print(wp.road_id, wp.lane_id, round(wp.s, 1), wp.speed_limit, wp.transform.rotation.yaw)
    onward = wp.next(20)
    if not onward:
        break
    wp = onward[0]
```

`next()` returns every onward arm at a junction, not a chosen route. A driving script that wants a specific turn
passes the turn hints to the vehicle's autopilot (`set_autopilot(True, route=["straight", "right"])`), not to the
map.

![Two routing primitives queried live](/img/feat/map-and-routing-route.png)

*Left: `plan_walk_route` across the junction, 246.24 m and 79 points. Right: `Waypoint.next(20)` for 14 lane points;
labels show the road and `s`, and the reset at a new road is visible. Both were generated by the same headless core
probe as the overview. Red squares are junctions; grey dots are spawn points. The small hook at the route's end is
the snapped endpoint, not a second route.*

### The surface under a point

`get_surface` is a point query, so a transect is a row of calls. The figure below samples 36 points 2 m apart across
Amsterdam Avenue, about 10 m south of the junction. It shows a grass verge at 4.13 m falling to 3.56 m, a sidewalk
from 3.59 m down to 3.52 m, asphalt at 3.385 m, a path at 3.36 m and a raised median sidewalk back at 3.52 m before
the east carriageway. The `road` flag is true only on the asphalt.

```python
from spatialtwin import Location

m = world.get_map()
base = m.get_junctions(center=here, radius=60)[0].location
for dx in range(-30, 40, 2):
    s = m.get_surface(base + Location(dx, -10, 0))
    print(dx, s["kind"], round(s["height"], 3), s["road"])
```

![Surface heights and kinds across Amsterdam Avenue](/img/feat/map-and-routing-surface.png)

*Produced by the same port-2130 core probe, y = 2900 m. Colour is the sampled kind; the vertical steps are
midpoint interpolation between samples. The grass and sidewalk are higher than the asphalt; the path is 2.5 cm
below the asphalt. `kind` and `road` are real answers from the streamed tile, not a lookup table.*

### Spawn points

`get_spawn_points` is the shortest path from "I need a car somewhere legal" to a `Transform`. It returns lane-centre
poses only; it does not choose a free one. With the default 150 m radius and 30 m spacing the example core returned
62 poses; at radius 320 it returned the 227 shown in the overview. Points sit 0.3 m above the surface; vehicles are
then placed on the ground by `spawn_actor`.

```python
from spatialtwin import Transform

m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)
poses = m.get_spawn_points(center=here, radius=150, spacing=30)
car = world.spawn_actor(world.get_blueprint_library().find("vehicle.taxi"), poses[0])
```

### A 2D map of the streets and buildings

`Map.render_2d` draws the road graph, the signalized junctions and the building footprints, coloured by use, with the
street names, as a PNG. The default 1024 px, 600 m window takes about 0.2 s, and nothing but the core is needed.

```python
img = m.render_2d(here, radius=300.0, size=1024, labels=True)
img.save_to_disk("map.png")
u, v = img.world_to_pixel(here)       # (512.0, 512.0): the centre; pixel_to_world is the inverse
```

![A 2D map of the 600 m round W 120th St & Amsterdam Ave](/img/howto/render-2d-map.png)

*The output of the call above, from a headless core: streets as wide as the roadway with their names, Columbia's
buildings orange west of Amsterdam Avenue, signalized junctions yellow. The guide is
[How to render a 2D map](/how-to/render-a-2d-map).*

### Geolocation

```python
loc = m.geolocation_to_location(40.80955, -73.95905)
print(loc)                                  # Location(x=1024.100, y=2939.400, z=0.000)
geo = m.transform_to_geolocation(loc)
print(geo.latitude, geo.longitude, geo.alt) # 40.8095496 -73.9590503 0.0
```

The ENU origin is the map origin, not the ground. Use `get_surface` or a junction location if you need the ground
height at the converted point.

## Other ways to reach it

### Python API

```python
m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)
spawn = m.get_spawn_points(center=here, radius=150, spacing=30)
wp = m.get_waypoint(here, heading=61)       # an Amsterdam Avenue heading
junctions = m.get_junctions(center=here, radius=120)
length, path = m.plan_walk_route(here, junctions[0].location)
surface = m.get_surface(here)
```

### Wire protocol

| Method | Params | Returns |
|---|---|---|
| `map.info` | none | `{name, geo_origin, frame, tiles_loaded}` |
| `map.get_spawn_points` | `center?`, `radius`, `spacing` | `[Transform, ...]` |
| `map.get_waypoint` | `location`, `heading?`, `max_distance` | `Waypoint` or `null` |
| `map.waypoint_next` | `id`, `distance` | `[Waypoint, ...]` |
| `map.get_junctions` | `center?`, `radius` | `[Junction, ...]` |
| `map.plan_walk_route` | `start`, `end` | `{length, path}` |
| `map.get_surface` | `location` | `{height, kind, road}` |
| `geo.to_location` | `lat`, `lon`, `alt` | `Location` |
| `geo.to_geolocation` | `x`, `y`, `z` | `{lat, lon, alt}` |

The Python methods are thin wrappers over these; a non-Python client can send the same JSON frames. See
[the wire protocol](/reference/wire-protocol).

### Command line and environment

There is no map flag: the server and the core always load New York. `--start-lat` / `--start-lon` choose the initial
spectator position, not a different map. `VALDRADA_TILES` points the core and its tools at another compiled tile set
(a staging compile), which is a developer option rather than a public map selector. See
[command lines and environment](/reference/cli-and-env).

## Debugging

**`plan_walk_route` raises `no_route`.** The endpoints are outside the loaded ring, or the sidewalk graph is split.
Move the spectator toward the start/end, call `world.wait_until_loaded()`, and retry. The core's `map.info` wire
query reports `tiles_loaded`; the Python `Map` wrapper does not expose that counter.

**`get_waypoint` returns `None`.** Nothing non-minor is within `max_distance` (default 30 m), or the point is on a
minor street that the query skips. Increase the distance or move the point; a `None` is not an error.

**A spawn list is empty or short.** The radius is too small, the centre is in a minor-edge area, or the ring has not
loaded. `get_spawn_points` skips edges shorter than 20 m and starts 8 m inside junction mouths, so a tight radius can
exclude a short block.

**`get_surface` returns `kind: None`.** The point is in a tile that has no surface answer; `height` may still be the
terrain. Do not infer `road=False` from a null; both fields are null together. Sample a nearby point or load the
tile.

**A lane id looks negative.** That is the direction of travel relative to the road, not an error. `s` is measured
along the road and restarts at each new `road_id`.

**A junction is missing.** `get_junctions` keeps only junctions with at least three outgoing arms and searches within
`radius` of `center`. Increase the radius, or check whether the junction merged into a neighbour.

**Coordinates are in the wrong place.** The Python API's y is north; the wire frame's z is south. A point that looks
mirrored was probably written in the internal frame without conversion. Use a `Map` conversion rather than manual
sign changes.

**The map is empty on a renderer-only client.** The map lives in the core; a renderer client does not answer these
queries. Connect the Python client to the core, not to the renderer's port.

## Limits and availability

### What is served

| Capability | Served? | Notes |
|---|---|---|
| Lane poses, junctions, signals | yes | core; no renderer needed |
| Pedestrian routing | yes | loaded sidewalk graph only |
| Vehicle route planning | no API | autopilot takes turn hints (`straight`, `left`, `right`) |
| Surface kind and height | yes | streamed tile answer; may be null |
| WGS84 ↔ ENU | yes | origin 40.7831 N, 73.9712 W |
| Full-city / offline map | no | queries see the loaded 1 km ring |
| OpenDRIVE import/export | no | `Map` is only obtained from `World.get_map()` |
| Other cities | no | the map is always NYC |

The browser three.js client, the Unreal 5 client, the Omniverse client and a headless core all answer these queries
from the same core. The difference is only whether the core has the tiles; the map does not need a renderer attached.

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| Map name | `"NYC"` | fixed |
| ENU origin | 40.7831 N, −73.9712 W | altitude 0 |
| `get_spawn_points` center | spectator | lane centres, 0.3 m up |
| `get_spawn_points` radius | 150 m | |
| `get_spawn_points` spacing | 30 m | along each lane |
| Skipped edges | minor, < 20 m | and 8 m inside junction mouths |
| `get_waypoint` max distance | 30 m | non-minor edges |
| `get_junctions` radius | 120 m | three or more arms |
| Simulation tile | 512 m | 128 m cells are the renderer's draw unit |
| Load / unload ring | 1,000 m / 1,320 m | plus a 0.7-tile margin |
| Traffic-light cycle | 40 s | same phase at every signalized junction |
| Spawn height | 0.3 m above surface | vehicles are grounded at spawn |

### Warnings

::: warning Queries are local
"A map query" means "a query against the tiles around the spectator". A route or junction outside the ring does not
exist for the API until the spectator moves there and the tiles load. There is no full-city database behind `Map`.
:::

::: warning `plan_walk_route` is a walker router
It follows sidewalks and 5–34 m corner links. It is not a road route, does not know lane directions, and can detour
around a junction. Use `get_waypoint` / `Waypoint.next` for lane geometry and the vehicle autopilot for driving.
:::

::: warning Surface classes are data
`get_surface.kind` is a streamed class string, not a semantic class id. It can be `None`, can change with the tile
set, and does not replace `world.get_semantic_classes()` when you need the renderer's class table.
:::

::: warning No OpenDRIVE
There is no `.xodr` import or export and no `get_waypoint_xodr`. Road and lane ids are Valdrada's own strings and
integers; see [CARLA vs Valdrada](/reference/carla-vs-valdrada) for the mapping.
:::

## Where to go next

- [Python API: Map](/reference/python-api/map) for the complete field and method tables.
- [Python API: actors](/reference/python-api/actors) for spawning at a spawn point and driving a vehicle or walker.
- [How to spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle) for the control loop.
- [How to control walkers](/how-to/control-walkers) for `controller.ai.walker` and `plan_walk_route`.
- [Streaming and regions](/explanation/streaming) for why a query sees only the ring.
- [The world model](/explanation/world-model) for what the lane graph represents.
- [Coordinate frames](/explanation/conversion/coordinate-frames) for ENU versus the internal frame.
