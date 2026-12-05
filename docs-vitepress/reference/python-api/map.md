---
title: "Python API: Map"
kind: reference
---

# Python API: Map

`valdrada.world.Map`, `Waypoint`, `Junction`, `JunctionArm`, `TrafficLightState`. A `Map` is returned by
`World.get_map()` and queries the city that has streamed in around the spectator; it is not a full-city database.

## Geo origin

| Constant | Value | Meaning |
|---|---|---|
| Latitude | `40.7831` | ENU origin latitude |
| Longitude | `-73.9712` | ENU origin longitude |
| Metres per degree latitude | `111132.0` | Used by `geo.to_location` / `geo.to_geolocation` |
| Metres per degree longitude | `111320.0 × cos(40.7831°)` ≈ 84 290 | Used by the same conversions |

The server works in a three-style frame (**x east, y up, z south**); the Python API converts to ENU
(**x east, y north, z up**). Altitude is metres.

## `valdrada.Map`

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `name` | `str` | `"NYC"` | Map name |
| `geo_origin` | `dict` | `{lat, lon}` | Origin of the ENU frame |
| `get_spawn_points` | `(center: Optional[Location] = None, radius: float = 150.0, spacing: float = 30.0)` | `List[Transform]` | Lane-centre poses facing traffic, every `spacing` m; `center` defaults to the spectator |
| `get_waypoint` | `(location: Location, heading: Optional[float] = None, max_distance: float = 30.0)` | `Waypoint` or `None` | Nearest lane point within `max_distance` |
| `get_junctions` | `(center: Optional[Location] = None, radius: float = 120.0)` | `List[Junction]` | Junctions with three or more arms, nearest first |
| `plan_walk_route` | `(start: Location, end: Location)` | `(float, List[Location])` | Route length in metres and the path over sidewalks and crosswalks; raises `no_route` |
| `get_surface` | `(location: Location)` | `dict` | `{height, kind, road}` |
| `geolocation_to_location` | `(latitude: float, longitude: float, altitude: float = 0.0)` | `Location` | WGS84 to ENU |
| `transform_to_geolocation` | `(location: Location)` | `GeoLocation` | ENU to WGS84 |

`get_spawn_points` skips minor edges and edges shorter than 20 m, starts 8 m inside each edge's junction mouths, and
keeps points within `radius` of `center`; `spacing` is the step along each lane. Points are 0.3 m above the surface.

`get_waypoint` searches loaded non-minor edges within `max_distance` (default 30 m). With no `heading`, the direction
is the road's own direction on a one-way road, else forward; with `heading`, the direction is the one whose lane
bearing is closer to that yaw. The result's `lane_id` sign follows the direction of travel.

`get_junctions` computes a junction's centre as the mean of its merged nodes, returns only junctions with at least
three outgoing arms, and sorts by distance to `center`.

`plan_walk_route` builds an A* graph over loaded sidewalk edges plus corner links (5–34 m between edge ends) and snaps
the start and end to the nearest edge. It raises `no_route` when the graph has no connection, which is usual when the
endpoint tiles have not streamed in.

`get_surface` returns `height` in metres, `kind` as the streamed surface class string (`"asphalt"`, `"sidewalk"`,
`"curb"`, `"gutter"`, `"busred"`, `"paintW"`, `"paintY"`, `"grass"`, among others), and `road` as a bool. `kind` and
`road` are `null` when the tile has no surface answer; `height` can still be the terrain height.

`transform_to_geolocation` returns `GeoLocation(latitude, longitude, altitude)`; coordinates are rounded server-side to
7 decimal places for latitude/longitude and 3 for altitude.

## `valdrada.Waypoint`

A point on a lane.

| Name | Type | Default | Meaning |
|---|---|---|---|
| `id` | `str` | — | Opaque waypoint id, `<edge>:<dir>:<lane>:<s>` |
| `road_id` | `int` | — | Road (edge) id |
| `lane_id` | `int` | — | Positive with the road's direction, negative against it |
| `s` | `float` | — | Metres along the road from its start |
| `transform` | `Transform` | — | Lane pose at the point |
| `lane_width` | `float` | `3.2` | Lane width, metres |
| `lanes` | `int` | `1` | Number of lanes in this direction |
| `is_junction` | `bool` | `False` | The point lies inside a junction mouth |
| `road_class` | `int` | `0` | Road class from the lane graph |
| `oneway` | `bool` | `False` | One-way road |
| `speed_limit` | `float` | `40.0` | km/h |

| Name | Signature | Returns | Meaning |
|---|---|---|---|
| `next` | `(distance: float)` | `List[Waypoint]` | Waypoints `distance` metres ahead along the lane; past a junction, one per onward road |

`next()` can return an empty list when the end of the loaded graph has no onward edge. Its waypoints carry the same
lane where the onward road has it.

## `valdrada.Junction`

| Name | Type | Meaning |
|---|---|---|
| `id` | `str` | Id of the junction's first node key |
| `location` | `Location` | Centre on the ground |
| `signalized` | `bool` | Any of the junction's nodes has a signal |
| `arms` | `List[JunctionArm]` | Outgoing arms |

## `valdrada.JunctionArm`

| Name | Type | Meaning |
|---|---|---|
| `road_id` | `int` | Road (edge) id of the arm |
| `heading` | `float` | Arm bearing, degrees |
| `lanes` | `int` | Lane count of the arm's edge |
| `oneway` | `bool` | One-way arm |
| `road_class` | `int` | Road class |

## `valdrada.TrafficLightState`

Returned by `World.get_traffic_light_state(heading)`; every signalized junction runs the same cycle.

| Name | Type | Meaning |
|---|---|---|
| `state` | `str` | `"green"`, `"yellow"` or `"red"` for traffic on the queried axis |
| `time_left` | `float` | Seconds until the next state edge used by the implementation |
| `cycle` | `float` | Cycle length, `40.0` s |
| `axis` | `str` | `"north_south"` or `"east_west"` |

| Phase | North–south | East–west |
|---|---|---|
| 0–15 s | green | red |
| 15–18 s | yellow | red |
| 18–20 s | red | red |
| 20–35 s | red | green |
| 35–38 s | red | yellow |
| 38–40 s | red | red |

The axis is chosen from the heading: a heading nearer east–west selects the east–west phase (east–west when
|cos yaw| > |sin yaw|). `time_left` is computed from the current phase edge; during an all-red interval it counts to
the next green of that axis rather than always to the cycle boundary.

## Related

- [World](/reference/python-api/client-and-world#valdradaworld) for `get_map()` and `get_traffic_light_state()`.
- [Actors](/reference/python-api/actors) for vehicles and walkers that consume these queries.
- [World model](/explanation/world-model) for what the lane graph represents.
