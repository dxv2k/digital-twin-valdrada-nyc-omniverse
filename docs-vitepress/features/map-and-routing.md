---
title: Map and routing
kind: feature
---

# Map and routing

`World.get_map()` returns a `Map` whose methods ask the core about the lane graph of New York in ENU metres: lane poses
for spawning and driving (`get_spawn_points`, `get_waypoint`, `Waypoint.next`), junctions and signals (`get_junctions`,
`get_traffic_light_state`), a pedestrian router over sidewalks and crosswalks (`plan_walk_route`), the ground under a
point (`get_surface`), the street list (`get_road_segments`, `get_street`) and WGS84 conversions
(`geolocation_to_location`, `transform_to_geolocation`). The core answers from its own tiles; no renderer is needed.

```mermaid
flowchart LR
  P["Map method in spatialtwin"] --> W["wire request map.* or geo.*"]
  W --> B["sim/api/bridge.js handler"]
  B --> G["lane graph and sidewalk graph of the loaded tiles"]
  T["core/world/streamer.mjs: tiles within the ring round the spectator"] --> G
  G --> R["reply: Transform, Waypoint, Junction, route, surface"]
```

![Map queries from the headless core at W 120th St and Amsterdam Ave](/img/feat/map-and-routing-overview.png)

*A probe against `tools/core/serve.mjs --port 2130 --seed 1`, day, no renderer: 227 poses from
`get_spawn_points(radius=320, spacing=30)`, 35 junctions from `get_junctions(radius=420)`, and the 17 loaded 512 m
tiles (inset; the crop is outlined). Arrows are coloured by heading (blue east, green north, orange west, magenta
south); red squares are signalized junctions. The probe numbers on this page (this figure, the 246.24 m route, the 62
and 227 poses, the surface transect) come from a one-off session; no script for them is in the repository, so rerun
the snippets for your own values.*

## The loaded ring

Every query reads the tiles the core has loaded. `core/world/streamer.mjs` keeps the 512 m tiles whose centre is within
1,000 m + 0.7 tile (1,358 m) of the spectator and unloads tiles whose centre is beyond 1,320 m + 0.7 tile (1,678 m). The
ring moves when the spectator moves. To query another neighbourhood, move the spectator, call
`world.wait_until_loaded()`, then query. The wire call `map.info` returns `{name: "NYC", geo_origin, frame,
tiles_loaded}`; the Python `Map` does not expose `tiles_loaded`.

Each `get_map()` call returns a new `Map`; answers change as tiles load.
`Map.name` is `"NYC"`; `Map.geo_origin` is `{lat: 40.7831, lon: -73.9712}`.

### Frames

The Python API uses ENU: x east, y north, z up, metres from 40.7831 N, −73.9712 W. The wire and take formats use the
internal frame x east, y up, z south; `Map` converts at its boundary and a client written against the wire must do the
same ([coordinate frames](/explanation/conversion/coordinate-frames)).

![The map methods and the two frames](/diagrams/feat-map-and-routing-queries.svg)

## Methods

| Method | Returns | What it answers |
|---|---|---|
| `get_spawn_points(center=None, radius=150.0, spacing=30.0)` | `Transform` list | lane poses around `center` (default: the spectator); rules below |
| `get_waypoint(location, heading=None, max_distance=30.0)` | `Waypoint` or `None` | the nearest point on a non-minor edge within `max_distance`; rules below |
| `Waypoint.next(distance)` | `Waypoint` list | the waypoint `distance` metres on; one per onward edge past the road's end (diagram below) |
| `get_junctions(center=None, radius=120.0)` | `Junction` list, nearest first | junctions around `center`; fields and merge rule below |
| `get_road_segments(center=None, radius=None)`, `get_street(name)`, `get_street_names()` | `RoadSegment` list, names | the same graph as data: polyline (running the way cars drive on a one-way), width, lanes, street name and the junctions at its ends; `get_street("W 12? ST")` takes the building filters' wildcards; [Road graph](/reference/python-api/map#road-graph) |
| `get_topology()` | `(entry, exit)` waypoint pairs | one pair per lane direction of every segment, built from the road segments |
| `plan_walk_route(start, end)` | `(length_m, [Location])` | shortest path over sidewalk edges (below); raises `SpatialTwinError('no_route')` when the graph is disconnected, which is usual when the end tiles are not loaded |
| `get_surface(location)` | `{height, kind, road}` | the ground under a point; rules below |
| `render_2d(center=None, radius=300.0, size=1024, ...)` | image | rasterises road graph, junctions and building footprints in pure Python; [below](#a-2d-map-of-the-streets-and-buildings) |
| `geolocation_to_location(lat, lon, altitude=0.0)`, `transform_to_geolocation(location)` | `Location`, `GeoLocation` | convert between WGS84 and ENU; altitude is metres from the origin plane, so a converted ground point has z 0 although the ground at W 120th St & Amsterdam Ave is about 3.4 m higher |
| `World.get_traffic_light_state(heading)` | `{state, time_left, cycle, axis}` | the signal for traffic travelling at yaw `heading` ([Traffic signals](/features/traffic-signals)) |

Rules:

- **`get_spawn_points`**: on every non-minor edge of 20 m or more whose midpoint is near the centre, one pose per lane
  and direction every `spacing` metres, starting 8 m inside each junction mouth; 0.3 m above the surface, facing the
  direction of travel. It does not test whether a pose is occupied.
- **`get_waypoint`**: a one-way road uses its direction; on a two-way road `heading` picks the direction whose bearing
  is closer, and without it the forward direction is used.
- **`Waypoint.next`**: on the same road, one waypoint `distance` metres on. Past the end of the road, one waypoint per
  onward edge at the remaining distance (not the edge just left, not an arm against a one-way). Empty when the loaded
  graph has no onward edge.
- **`get_junctions`**: nodes with three or more outgoing arms; merged junctions are one entry at the mean of their node
  positions. Each has `id`, `location`, `signalized`, `names` and `arms` (`road_id`, `heading`, `lanes`, `oneway`,
  `road_class`, `road_name`).
- **`get_surface`**: `height` in metres and `kind`, the surface class string (`asphalt`, `sidewalk`, `curb`, `gutter`,
  `busred`, `paintW`, `paintY`, `grass`, `path`, …); `road` is true on the carriageway. `kind` and `road` are both `None`
  when the tile has no surface answer, and `height` can still be terrain.

A `Waypoint` has `id` (`<edge>:<dir>:<lane>:<s>`, opaque), `road_id`, `lane_id` (positive with the road's direction,
negative against it), `s` (metres along the road, restarting at each road), `transform`, `lane_width`, `lanes`,
`is_junction`, `road_class`, `oneway`, `speed_limit` (km/h) and `road_name`.

```mermaid
flowchart LR
  R["road: one edge in one direction<br/>road_id"] --> L["lane: lane_id<br/>positive with the road, negative against it"]
  L --> W["Waypoint<br/>road_id, lane_id, s, transform"]
  W -->|"next(d) inside the road"| W2["Waypoint at s + d<br/>same road_id"]
  W -->|"next(d) past the road's end"| J["one Waypoint per onward edge<br/>new road_id, s restarts"]
```

### Signals

Every signalized junction runs the same 40 s cycle; `get_traffic_light_state(heading)` picks the axis from the heading
and returns `state`, `time_left`, `cycle` (40) and `axis` (`north_south` or `east_west`). It is a `World` method because
it reads the running simulation's clock, not the lane graph. The phase table is in [Traffic signals](/features/traffic-signals).

### Walking routes

```mermaid
flowchart LR
  A["sidewalk edges of the loaded tiles (3 m or longer)"] --> N["nodes at edge ends, rounded to 0.5 m"]
  N --> L["each end links to its 2 nearest other ends 5 to 34 m away, cost x 1.15"]
  S["start and end snap to the nearest point on any edge"] --> J["join the graph at that edge's two end nodes"]
  L --> D["shortest path"]
  J --> D
  D --> O["(length, [Location]) with ground heights"]
```

The route follows sidewalk edges and corner links, so it does not cut diagonally across an intersection. It does not
know lane directions and is not a road route; use `get_waypoint` and `Waypoint.next` for lane geometry and the vehicle
autopilot for driving (`set_autopilot(True, route=["straight", "right"])` takes turn hints). Example: between two
sidewalk points on opposite sides of the junction, a real route was 246.24 m with 79 points.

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

`Waypoint.next` returns every onward arm at a junction, not a chosen route. This loop follows the first arm for 14 steps
of 20 m:

```python
wp = m.get_waypoint(here)
for i in range(14):
    print(wp.road_id, wp.lane_id, round(wp.s, 1), wp.speed_limit, wp.transform.rotation.yaw)
    onward = wp.next(20)
    if not onward:
        break
    wp = onward[0]
```

In the probe the first waypoint was on road 104, lane 1, `s = 14.87`, speed limit 40.2 km/h; after two steps the chain
crossed onto road 15 and `s` restarted at 14.87.

![A walking route and a lane chain](/img/feat/map-and-routing-route.png)

*Left: `plan_walk_route` across the junction, 246.24 m and 79 points. Right: `Waypoint.next(20)` for 14 lane points,
labelled with road and `s`. Red squares are junctions, grey dots spawn points.*

### The surface under a point

`get_surface` is a point query, so a transect is a row of calls. This one samples 36 points 2 m apart across Amsterdam
Avenue, about 10 m south of the junction:

```python
from spatialtwin import Location

m = world.get_map()
base = m.get_junctions(center=here, radius=60)[0].location
for dx in range(-30, 40, 2):
    s = m.get_surface(base + Location(dx, -10, 0))
    print(dx, s["kind"], round(s["height"], 3), s["road"])
```

![Surface heights and kinds across Amsterdam Avenue](/img/feat/map-and-routing-surface.png)

*Probe on the port-2130 core, y = 2900 m. Colour is the sampled kind. A grass verge at 4.13 m falls to 3.56 m, a sidewalk
runs from 3.59 m to 3.52 m, asphalt is 3.385 m, a path is 3.36 m, and a raised median sidewalk is back at 3.52 m before
the east carriageway. `road` is true only on the asphalt.*

### Spawn points

```python
from spatialtwin import Transform

m = world.get_map()
here = m.geolocation_to_location(40.80955, -73.95905)
poses = m.get_spawn_points(center=here, radius=150, spacing=30)
car = world.spawn_actor(world.get_blueprint_library().find("vehicle.taxi"), poses[0])
```

With the default 150 m radius and 30 m spacing the probe core returned 62 poses; at radius 320, 227. The pose is 0.3 m
above the surface and `spawn_actor` then places the vehicle on the ground.

### A 2D map of the streets and buildings

`Map.render_2d` draws the road graph, the signalized junctions and the building footprints, coloured by use, with street
names, as a PNG. It needs only the core.

```python
img = m.render_2d(here, radius=300.0, size=1024, labels=True)
img.save_to_disk("map.png")
u, v = img.world_to_pixel(here)       # (512.0, 512.0): the centre; pixel_to_world is the inverse
```

![A 2D map of the 600 m round W 120th St & Amsterdam Ave](/img/howto/render-2d-map.png)

*Streets as wide as the roadway with names, Columbia's buildings orange west of Amsterdam Avenue, signalized junctions
yellow. See [How to render a 2D map](/how-to/render-a-2d-map).*

### Geolocation

```python
loc = m.geolocation_to_location(40.80955, -73.95905)
print(loc)                                  # Location(x=1024.100, y=2939.400, z=0.000)
geo = m.transform_to_geolocation(loc)
print(geo.latitude, geo.longitude, geo.alt) # 40.8095496 -73.9590503 0.0
```

For the ground height at a converted point, call `get_surface` or use a junction's `location`.

## Wire protocol

| Method | Params | Returns |
|---|---|---|
| `map.info` | none | `{name, geo_origin, frame, tiles_loaded}` |
| `map.get_spawn_points` | `center?`, `radius`, `spacing` | `[Transform, ...]` |
| `map.get_waypoint` | `location`, `heading?`, `max_distance` | `Waypoint` or `null` |
| `map.waypoint_next` | `id`, `distance` | `[Waypoint, ...]` |
| `map.get_junctions` | `center?`, `radius` | `[Junction, ...]` |
| `map.get_road_segments` | `center?`, `radius?`, `name?`, `geometry?` | `{total, count, segments}` |
| `map.plan_walk_route` | `start`, `end` | `{length, path}` |
| `map.get_surface` | `location` | `{height, kind, road}` |
| `geo.to_location` | `lat`, `lon`, `alt` | `Location` |
| `geo.to_geolocation` | `x`, `y`, `z` | `{lat, lon, alt}` |

The Python methods wrap these calls ([the wire protocol](/reference/wire-protocol)). There is no map flag: the core
always loads New York. `--start-lat` / `--start-lon` set the initial spectator position, and `VALDRADA_TILES` points the
core and its tools at another compiled tile set ([command lines and environment](/reference/cli-and-env)).

## Defaults

| Setting | Value |
|---|---|
| Map name, ENU origin | `"NYC"`, 40.7831 N −73.9712 W, altitude 0 |
| `get_spawn_points` | centre = spectator, radius 150 m, spacing 30 m, skips minor edges and edges under 20 m, starts 8 m inside junction mouths, 0.3 m above the surface |
| `get_waypoint` | `max_distance` 30 m, non-minor edges |
| `get_junctions` | radius 120 m, three or more arms |
| Simulation tile | 512 m |
| Load / unload distance | tile centre within 1,358 m / beyond 1,678 m of the spectator |
| Signal cycle | 40 s, same phase at every signalized junction |

## Debugging

| Symptom | Cause | Action |
|---|---|---|
| `plan_walk_route` raises `no_route` | the endpoints are outside the loaded ring, or the sidewalk graph is split | move the spectator near them, `world.wait_until_loaded()`, retry |
| `get_waypoint` returns `None` | no non-minor edge within `max_distance` | raise the distance or move the point; `None` is not an error |
| Spawn list empty or short | radius too small, the centre is in a minor-edge area, or tiles not loaded; edges under 20 m and the 8 m junction margins are skipped | raise the radius, load the area |
| `get_surface` has `kind: None` | the tile has no surface answer; `road` is `None` too, so do not read it as `False` | sample a nearby point or load the tile |
| Negative `lane_id` | the lane runs against the road's direction | not an error; `s` restarts at each `road_id` |
| A junction is missing | fewer than three arms, outside `radius`, or merged into a neighbour | raise the radius |
| Positions look mirrored | wire-frame z is south, API y is north | use `Map` conversions, not manual sign changes |
| Map queries fail on a renderer connection | the map lives in the core | connect the Python client to the core's port |

## Limits

| Capability | Status |
|---|---|
| Lane poses, junctions, signals, spawn points | served by the core, no renderer needed |
| Pedestrian routing | loaded sidewalk graph only |
| Vehicle route planning | no API; the autopilot takes turn hints `straight`, `left`, `right` |
| Surface kind and height | from the loaded tile; may be null |
| Whole-city or offline map | no; queries see the loaded ring |
| OpenDRIVE import and export, `get_waypoint_xodr` | no; road and lane ids are this project's own strings and integers ([CARLA vs Valdrada](/reference/carla-vs-valdrada)) |
| Other cities | no |

`get_surface.kind` is a surface class string from the tile data, not a semantic class id; use
`world.get_semantic_classes()` for the renderer's class table.

## Related

- [Python API: Map](/reference/python-api/map): every field and method.
- [Python API: actors](/reference/python-api/actors): spawning at a spawn point and driving.
- [How to spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle), [How to control walkers](/how-to/control-walkers).
- [Streaming and regions](/explanation/streaming): why a query sees only the ring.
- [The world model](/explanation/world-model): what the lane graph represents.
- [Coordinate frames](/explanation/conversion/coordinate-frames): ENU against the internal frame.
