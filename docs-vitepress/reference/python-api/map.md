---
title: "Python API: Map"
kind: reference
---

# Python API: Map

`valdrada.world.Map`, `Waypoint`, `Junction`, `JunctionArm` and `TrafficLightState`. A `Map` is returned by
`World.get_map()` and queries the city that has streamed in around the spectator; it is not a full-city database.

```python
m = world.get_map()
m.get_spawn_points(center=world.get_spectator().get_location(), radius=150, spacing=30)
wp = m.get_waypoint(location, heading=90, max_distance=30)   # None when no lane is near
for onward in wp.next(12.0):   # 12 m ahead; one per road past a junction
    print(onward.road_id, onward.lane_id, onward.speed_limit)
m.get_junctions(radius=120)   # three or more arms
length, path = m.plan_walk_route(start, end)                 # sidewalks and crosswalks
m.get_surface(location)   # {"height": m, "kind": "asphalt", "road": True}
m.geolocation_to_location(40.7831, -73.9712, 0.0)
m.transform_to_geolocation(location)
```

![Map queries, their result types, the geo frame, and the 40 s signal cycle](/diagrams/apiref-map.svg)

*Queries see the streamer's loaded ring, not the renderer's stage. The signal cycle is global: 40 s, with two green
windows and two all-red intervals.*

## `valdrada.Map`

| call | returns |
|---|---|
| `get_spawn_points(center=None, radius=150.0, spacing=30.0)` | `List[Transform]` on lane centres, facing the direction of travel, every `spacing` m along each lane (`center` defaults to the spectator). Skips minor edges and edges shorter than 20 m, starts 8 m inside each junction mouth, keeps points within `radius`, and raises points 0.3 m above the surface. |
| `get_waypoint(location, heading=None, max_distance=30.0)` | `Waypoint` or `None`: nearest loaded non-minor lane point within `max_distance`. Without `heading`, takes the road's own direction on a one-way road, else forward; with `heading`, the lane bearing closer to that yaw. `lane_id` sign follows the travel direction. |
| `get_junctions(center=None, radius=120.0)` | `List[Junction]` with three or more outgoing arms. The centre is the mean of the junction's merged nodes. |
| `plan_walk_route(start, end)` | `(length, [Location])`: an A* path over loaded sidewalk edges plus corner links (5–34 m), with both endpoints snapped to the nearest edge. Raises `no_route` when the loaded graph has no connection — usual when the endpoint tiles have not streamed in. |
| `get_surface(location)` | `{height, kind, road}`: metres, the surface class string, and whether it is roadway. `kind` and `road` are `None` when the tile has no surface answer; `height` can still be the terrain height. |
| `geolocation_to_location(latitude, longitude, altitude=0.0)` | `Location` in ENU metres |
| `transform_to_geolocation(location)` | `GeoLocation(latitude, longitude, altitude)`; the server rounds latitude/longitude to 7 decimals and altitude to 3 |

`Map.name` is `"NYC"` and `Map.geo_origin` is `{lat, lon}`. Surface kinds include `sidewalk`, `curb`, `asphalt`,
`gutter`, `busred`, `paintW`, `paintY` and `grass`.

### Geo frame

| Constant | Value | Use |
|---|---|---|
| Latitude | `40.7831` | ENU origin |
| Longitude | `-73.9712` | ENU origin |
| Metres per degree latitude | `111132.0` | `geo.to_location` / `geo.to_geolocation` |
| Metres per degree longitude | `111320.0 × cos(40.7831°)` ≈ 84 290 | Same conversions |

The server works in a three-style frame (**x east, y up, z south**); the Python API converts to ENU
(**x east, y north, z up**). Altitude is metres.

## `valdrada.Waypoint`

| Attribute | Default | Meaning |
|---|---|---|
| `id` | — | Opaque id, `<edge>:<dir>:<lane>:<s>` |
| `road_id` | — | Road (edge) id |
| `lane_id` | — | Positive with the road's direction, negative against it |
| `s` | — | Metres along the road from its start |
| `transform` | — | Lane pose at the point |
| `lane_width` | `3.2` | Lane width, metres |
| `lanes` | `1` | Lanes in this direction |
| `is_junction` | `False` | The point lies inside a junction mouth |
| `road_class` | `0` | Road class from the lane graph |
| `oneway` | `False` | One-way road |
| `speed_limit` | `40.0` | km/h |

`next(distance) -> List[Waypoint]` returns waypoints `distance` metres ahead along the lane; past a junction, one per
onward road, carrying the same lane where the onward road has it. The list can be empty at the end of the loaded graph.

## Junctions

| Class | Attributes | Meaning |
|---|---|---|
| `Junction` | `id`, `location`, `signalized`, `arms` | `id` is the first node key; `location` is the ground centre; `signalized` when any node has a signal; `arms: List[JunctionArm]` |
| `JunctionArm` | `road_id`, `heading`, `lanes`, `oneway`, `road_class` | Outgoing arm; `heading` in degrees, `lanes` from the arm's edge |

## `valdrada.TrafficLightState`

Returned by `World.get_traffic_light_state(heading)`; every signalized junction runs the same cycle.

| Attribute | Meaning |
|---|---|
| `state` | `"green"`, `"yellow"` or `"red"` for traffic on the queried axis |
| `time_left` | Seconds until the next state edge for that approach |
| `cycle` | `40.0` s |
| `axis` | `"north_south"` or `"east_west"`, chosen as the axis nearer the heading |

| Phase | North–south | East–west |
|---|---|---|
| 0–15 s | green | red |
| 15–18 s | yellow | red |
| 18–20 s | red | red |
| 20–35 s | red | green |
| 35–38 s | red | yellow |
| 38–40 s | red | red |

During an all-red interval `time_left` counts to the next green of the queried axis, not always to the cycle boundary.
The lenses are unlit in **UE5** and **Omniverse**; the call returns simulation data on every backend.

## Backend coverage

Every `Map` call is `SERVED` by the shared `bridge.js` on all three backends. What differs is the loaded extent:
the **browser** queries the page streamer's ring; **UE5** queries its streamed 1 km blocks, cells and far chunks;
**Omniverse** queries the core's ring over a static 24-tile Harlem block plus a fixed far ring. Map queries follow the
page/core streamer, not the renderer's stage — a camera outside the Omniverse block sees only the far ring.

## Errors

| Code or exception | Raised by | Meaning |
|---|---|---|
| `no_route` | `plan_walk_route` | The loaded sidewalk graph has no path between the snapped endpoints |
| `no_such_waypoint` | `Waypoint.next()` | The waypoint's road is not loaded |
| `ValueError` | Any call with a coordinate | A non-finite float, raised locally before anything is sent |
| `TimeoutError` | Any call | No answer within the client timeout |

See [Errors](/reference/errors) and [API behaviour per backend](/reference/api-per-backend#map-and-content).
