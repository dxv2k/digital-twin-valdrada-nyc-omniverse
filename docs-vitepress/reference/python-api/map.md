---
title: "Python API: Map"
kind: reference
---

# Python API: Map

`spatialtwin.world.Map`, `Waypoint`, `Junction`, `JunctionArm` and `TrafficLightState`, and the building queries
`World.get_buildings`, `get_building` and `get_building_at` with `Building` and `BuildingList`. A `Map` is returned by
`World.get_map()` and queries the city that has streamed in around the spectator; it is not a full-city database. The
[building queries](#buildings) are the exception: they read a data file, not the streamed city.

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
# buildings are on World, read a data file and need no renderer
hospitals = world.get_buildings(use="hospital")              # BuildingList; use is a substring match
world.get_buildings(bldgclass="Y2")                          # PLUTO class prefix: police stations
world.get_buildings(near=location, radius=60, limit=5)       # nearest footprint first, each with .distance
b = world.get_building("1_-5:39")                            # Building, or None
world.get_building_at(location)                              # the building whose footprint holds (x, y), or None
b.name, b.use, b.bldgclass, b.address, b.bin, b.bbl, b.floors, b.height
```

![Map queries, their result types, the geo frame, and the 40 s signal cycle](/diagrams/apiref-map.svg)

*Queries see the streamer's loaded ring, not the renderer's stage. The signal cycle is global: 40 s, with two green
windows and two all-red intervals.*

## `spatialtwin.Map`

| call | returns |
|---|---|
| `get_spawn_points(center=None, radius=150.0, spacing=30.0)` | `List[Transform]` on lane centres, facing the direction of travel, every `spacing` m along each lane (`center` defaults to the spectator). Skips minor edges and edges shorter than 20 m, starts 8 m inside each junction mouth, keeps points within `radius`, and raises points 0.3 m above the surface. |
| `get_waypoint(location, heading=None, max_distance=30.0)` | `Waypoint` or `None`: nearest loaded non-minor lane point within `max_distance`. Without `heading`, takes the road's own direction on a one-way road, else forward; with `heading`, the lane bearing closer to that yaw. `lane_id` sign follows the travel direction. |
| `get_junctions(center=None, radius=120.0)` | `List[Junction]` with three or more outgoing arms. The centre is the mean of the junction's merged nodes. |
| `plan_walk_route(start, end)` | `(length, [Location])`: an A* path over loaded sidewalk edges plus corner links (5–34 m), with both endpoints snapped to the nearest edge. Raises `no_route` when the loaded graph has no connection — usual when the endpoint tiles have not streamed in. |
| `get_surface(location)` | `{height, kind, road}`: metres, the surface class string, and whether it is roadway. `kind` and `road` are `None` when the tile has no surface answer; `height` can still be the terrain height. |
| `geolocation_to_location(latitude, longitude, altitude=0.0)` | `Location` in ENU metres |
| `transform_to_geolocation(location)` | `GeoLocation(latitude, longitude, altitude)`; the server rounds latitude/longitude to 7 decimals and altitude to 3 |
| `name`, `geo_origin` | Attributes: `"NYC"` and `{lat, lon}`, the geodetic origin of the ENU frame |

`Map.name` is `"NYC"` and `Map.geo_origin` is `{lat, lon}`; `repr(map)` is `Map(NYC)`. `Map`, `Waypoint`, `Junction` and
`JunctionArm` are built from server answers (`Map(world, d)`, `Waypoint(world, d)`, `Junction(d)`, `JunctionArm(d)`), not by
your code. Surface kinds include `sidewalk`, `curb`, `asphalt`, `gutter`, `busred`, `paintW`, `paintY` and `grass`.

### Geo frame

| Constant | Value | Use |
|---|---|---|
| Latitude | `40.7831` | ENU origin |
| Longitude | `-73.9712` | ENU origin |
| Metres per degree latitude | `111132.0` | `geo.to_location` / `geo.to_geolocation` |
| Metres per degree longitude | `111320.0 × cos(40.7831°)` ≈ 84 290 | Same conversions |

The server works in a three-style frame (**x east, y up, z south**); the Python API converts to ENU
(**x east, y north, z up**). Altitude is metres.

## `spatialtwin.Waypoint`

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
| `next(distance) -> List[Waypoint]` | — | Waypoints `distance` metres ahead along the lane; past a junction, one per onward road, carrying the same lane where the onward road has it. The list can be empty at the end of the loaded graph |

## Junctions

| Class | Attributes | Meaning |
|---|---|---|
| `Junction` | `id`, `location`, `signalized`, `arms` | `id` is the first node key; `location` is the ground centre; `signalized` when any node has a signal; `arms: List[JunctionArm]` |
| `JunctionArm` | `road_id`, `heading`, `lanes`, `oneway`, `road_class` | Outgoing arm; `heading` in degrees, `lanes` from the arm's edge |

## `spatialtwin.TrafficLightState`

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

## Buildings

What each building is: its name, PLUTO class, plain-words use, BIN, BBL, address and year, with the footprint centroid and
box in the API's ENU world frame. The calls live on `spatialtwin.World`, not on `Map`, and answer from the sidecar
`client/public/data/buildings_meta.json`, which the core loads at session start: **no renderer, no sensor and no streamed
tile is needed**, and the answer is the same wherever the spectator is. They cover the 24 compiled tiles of the Harlem
block, 5,845 buildings. Where the fields come from, their coverage and the licences are on
[What we know about each building](/data/building-metadata); a worked guide is [How to find buildings](/how-to/query-buildings).

| call | what it does |
|---|---|
| `World.get_buildings(filter=None, near=None, radius=None, *, use=None, landuse=None, bldgclass=None, name=None, address=None, tile=None, limit=None, footprint=False)` | `BuildingList` of the buildings that pass **every** filter given (they are ANDed); no argument returns all 5,845. Without `near` the order is tile, then compiled index; with `near`, nearest footprint first, and two footprints at the same distance (overlapping ones) put the smaller area first. An empty match is an empty list, not an error. |
| `World.get_building(building_id)` | `Building` for an id such as `"1_-5:39"` (surrounding spaces are ignored), or `None` for a well-formed id `<tile>:<index>` that is not in the city (`"9_9:9"`, `"1_-5:99999"`); a malformed id (`"nope"`, `""`, a non-string) raises `bad_request` |
| `World.get_building_at(location)` | `Building` whose footprint holds the `x`, `y` of `location` (`z` is ignored; where footprints overlap the smallest wins), or `None` for a street, a park, the water, a **courtyard** or an uncompiled tile. A point exactly on a wall can land either side of it. Pair it with a depth image: unproject the pixel to a `Location` and ask |

Parameters of `get_buildings`. A **pattern** (`filter`, `use`, `name`, `address`, and `landuse` when it is a name) is
case-insensitive and is a **substring**, or a whole-string wildcard when it contains `*` (any run of characters) or `?`
(exactly one); nothing else is special, `[` is a plain character. A pattern is at most 128 characters and matching is
linear-time, so a pathological pattern still answers in about 10 ms.

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `filter` | `str` | none | Free text, matched against the use, the class description, the name, the address and the class code (`"hospital"`, `"*amsterdam*"`); the request's `text`. It keeps CARLA's name and shadows the builtin |
| `use` | `str` or list of `str` | none | The plain-words **use label** only (`"hospital"`, `"police station"`, `"school"`); a list matches any |
| `landuse` | `str` or list of `str` | none | PLUTO land-use code (`"08"` or `"8"`) or name (`"public facilities"`); a list matches any |
| `bldgclass` | `str` or list of `str` | none | PLUTO class code **prefix**, one or two letters or digits: `"I1"` is hospitals, `"I"` every health facility; a list matches any. Buildings with no class never match |
| `name` | `str` | none | Building name. Unnamed buildings never match |
| `address` | `str` | none | Street address as PLUTO writes it (`"1091 AMSTERDAM AVENUE"`). Buildings with no address never match |
| `tile` | `str` or list of `str` | none | Tile key such as `"1_-5"`; a list matches any |
| `near` | `Location` (or an `(x, y[, z])` tuple) | none | Search centre in ENU metres (`x`, `y`; `z` ignored). Keeps buildings whose footprint comes within `radius` of it, sorts them nearest first and sets `distance` on each. A point in a courtyard is as far from the building as its nearest wall |
| `radius` | `float` | `150.0` when `near` is given | Metres from the point to the footprint; at least 0, and `0` keeps only footprints that hold the point. Giving `radius` without `near` raises `ValueError` |
| `limit` | `int` | none (all) | At most this many rows, after the sort; an integer of at least 1 (a `bool`, a float or a string is rejected) |
| `footprint` | `bool` | `False` | Fill `Building.footprint` and `Building.holes` |

`use="hospital"` is a **substring of the use label**, so it also returns `hospital staff housing` (class `I4`): 7
buildings against 6 for `bldgclass="I1"`. `use="school"` also returns `parochial school`, `private school` and
`vacant land (school site)`. `use` no longer looks at the land-use name; that is `landuse`. Filter on `bldgclass` for an
exact kind.

The raw request `map.get_buildings` also takes `id` or `ids` (not both), `bin` and `bbl` (a digit string or an integer,
exact), `center` and `contains`; see the [wire protocol](/reference/wire-protocol#map-and-geo). It answers
`{total, matched, count, buildings}`; the Python list holds `buildings` only. An unknown key is a `bad_request`.

### `spatialtwin.Building`

All positions are in the API's world frame (ENU metres: x east, y north, z up).

| Attribute | Type | Meaning |
|---|---|---|
| `id` | `str` | `"<tile>:<index>"`: tile `1_-5`, compiled record 39. The same record is USD prim `/Tile/Buildings/B0039` in that tile |
| `tile`, `index` | `str`, `int` | The two halves of `id` |
| `name` | `str` or `None` | The building's name; `None` when the source has none (92 of 5,845 have one) |
| `name_source` | `str` or `None` | `"footprint"` (NYC footprint layer, 84) or `"landmark"` (the landmark registry, 8); `None` with no name |
| `bldgclass` | `str` or `None` | PLUTO building class, e.g. `"I1"` |
| `class_description` | `str` or `None` | The class's official text, e.g. `"Hospital, sanitarium, mental institution"` |
| `use` | `str` or `None` | Plain-words use: `"hospital"`, `"police station"`, `"church, synagogue or chapel"` |
| `landuse`, `landuse_label` | `str` or `None` | PLUTO land-use code (`"08"`) and its name (`"Public facilities and institutions"`) |
| `bin`, `bbl` | `str` or `None` | NYC Building Identification Number and tax lot (borough-block-lot) number, as digit strings. `bin` is `None` for a lot-only match |
| `address` | `str` or `None` | Street address as PLUTO writes it |
| `year` | `int` or `None` | Year built; `None` when the city has none |
| `floors` | `int` | Floors as rendered (the compiled value, which can differ from PLUTO's `numfloors`) |
| `height`, `base_height` | `float` | Roof height above the base, and the base elevation, metres |
| `location` | `Location` | Footprint centroid at the base elevation |
| `transform` | `Transform` | `Transform(location)` with no rotation, like CARLA's `EnvironmentObject.transform` |
| `bounding_box` | `BoundingBox` | Axis-aligned box in **world** coordinates, unlike `Actor.bounding_box`, which is local to the actor: `location` is its centre at mid-height, `extent` its half sizes |
| `area` | `float` | Footprint area, m² |
| `match` | `str` or `None` | How the identity was found: `"footprint"` (5,824; the compiled footprint overlaps a city footprint), `"lot"` (19; only the PLUTO tax lot that holds it, so a BBL and PLUTO facts but no BIN and no footprint name) or `None` (2; nothing found: every identity field is `None`) |
| `pluto_join` | `str` or `None` | How the PLUTO facts (class, land use, address) were joined: `"bbl"` (5,819; the footprint's BBL is a MapPLUTO lot), `"lot"` (19; the lot under the building supplies them, which is also how a footprint whose BBL is no MapPLUTO lot, such as a condominium billing BBL, is completed) or `None` (7; no PLUTO lot) |
| `distance` | `float` or `None` | Metres from the `near` point to the footprint, 0 inside; set only by a query with `near`, rounded to 0.01 |
| `footprint` | `List[Location]` or `None` | The outer ring, `z` the base elevation. **Not closed**: the last vertex does not repeat the first. Set only with `footprint=True` |
| `holes` | `List[List[Location]]` or `None` | The courtyards, one ring each, in the same form; empty for a building without one (125 buildings have a courtyard). Set only with `footprint=True` |

`repr(building)` reads `Building(1_-5:39 'hospital', class=I1, 1091 AMSTERDAM AVENUE)`: the name, else the use, else
`building`.

### `spatialtwin.BuildingList`

A `list` of `Building`, returned by `get_buildings`.

| Member | Returns |
|---|---|
| `filter(pattern)` | `BuildingList` filtered locally on the use, class description, name, address or class code, with the core's pattern rules; no request is sent. Raises `ValueError` for an empty pattern or one over 128 characters |
| `find(building_id)` | `Building` with that id from the list, or `None` |
| `count_by(attr="use")` | `{value: count}` over any `Building` attribute (`"use"`, `"bldgclass"`, `"landuse_label"`, `"tile"`) |

### Backends and errors

The core answers these calls itself, so they work on a core with **no renderer** attached and with either renderer
attached: the **UE5** and **Omniverse** backends both talk to the core. The browser/Electron backend answers `world.*`
and `map.*` from `bridge.js`, which has no building handler: there the call fails with `unknown_method`.

| Code or exception | Raised by | Meaning |
|---|---|---|
| `ValueError` | `get_buildings` | `radius` given without `near`, or a non-finite coordinate in `near` or `location`; raised locally |
| `ValueError` | `BuildingList.filter` | The pattern is empty or longer than 128 characters |
| `bad_request` | any building call, via `SpatialTwinError` | an unknown parameter; an empty list or an empty or over-long pattern; a wrong type (`limit` a `bool`, float or string, or below 1; `footprint` not a boolean); a negative or non-numeric `radius`; `radius` without a centre; `id` and `ids` together; an `id` that is not `<tile>:<index>` (`World.get_building("nope")`); a `bin` or `bbl` that is not digits; a point that is not `{x, y}` |
| `no_building_metadata` | any building call | `client/public/data/buildings_meta.json` is missing; build it with `tools/metadata/build_building_meta.py` |
| `unknown_method` | any building call | The server is the browser/Electron backend |
| `TimeoutError` | any call | No answer within the client timeout |

## Backend coverage

Every `Map` call is `SERVED` by the shared `bridge.js` on all three backends. What differs is the loaded extent:
the **browser** queries the page streamer's ring; **UE5** queries its streamed 1 km blocks, cells and far chunks;
**Omniverse** queries the core's ring over a static 24-tile Harlem block plus a fixed far ring. Map queries follow the
page/core streamer, not the renderer's stage — a camera outside the Omniverse block sees only the far ring.

The [building queries](#buildings) are not `Map` calls and are not in `bridge.js`: the headless core answers them on the
UE5 and Omniverse backends, the browser backend does not.

## Errors

| Code or exception | Raised by | Meaning |
|---|---|---|
| `no_route` | `plan_walk_route` | The loaded sidewalk graph has no path between the snapped endpoints |
| `no_such_waypoint` | `Waypoint.next()` | The waypoint's road is not loaded |
| `ValueError` | Any call with a coordinate | A non-finite float, raised locally before anything is sent |
| `TimeoutError` | Any call | No answer within the client timeout |

See [Errors](/reference/errors) and [API behaviour per backend](/reference/api-per-backend#map-and-content).
