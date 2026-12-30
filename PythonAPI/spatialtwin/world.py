"""The world, its map, settings, weather and blueprints."""
from __future__ import annotations

import fnmatch
import math
import warnings
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from .actors import Actor, Sensor, Spectator, make_actor
from .geometry import BoundingBox, GeoLocation, Location, Rotation, Transform, Vector3D, _loc
from .transport import SpatialTwinError


class WorldSettings:
    """synchronous_mode: the world advances only on World.tick(). fixed_delta_seconds: the step per tick."""

    def __init__(self, synchronous_mode: bool = True, fixed_delta_seconds: float = 0.05):
        self.synchronous_mode = bool(synchronous_mode)
        self.fixed_delta_seconds = fixed_delta_seconds

    def __repr__(self):
        return f"WorldSettings(synchronous_mode={self.synchronous_mode}, fixed_delta_seconds={self.fixed_delta_seconds})"


class WeatherParameters:
    """time_of_day: 'day', 'golden', 'dusk' or 'night'; rain: 0 (dry) .. 1 (downpour, wet streets)."""

    def __init__(self, time_of_day: str = "day", rain: float = 0.0):
        self.time_of_day, self.rain = time_of_day, float(rain)

    def __repr__(self):
        return f"WeatherParameters(time_of_day={self.time_of_day!r}, rain={self.rain})"


WeatherParameters.Day = WeatherParameters("day")
WeatherParameters.Golden = WeatherParameters("golden")
WeatherParameters.Dusk = WeatherParameters("dusk")
WeatherParameters.Night = WeatherParameters("night")
WeatherParameters.RainyDay = WeatherParameters("day", 0.8)
WeatherParameters.RainyNight = WeatherParameters("night", 0.8)


class ActorBlueprint:
    def __init__(self, d: dict):
        self.id: str = d["id"]
        self.tags: List[str] = list(d.get("tags", []))
        self._defaults = {k: v for k, v in (d.get("attributes") or {}).items()}
        self._set: Dict[str, str] = {}

    def __repr__(self):
        return f"ActorBlueprint(id={self.id!r}, tags={self.tags})"

    def has_tag(self, tag: str) -> bool:
        return tag in self.tags

    def has_attribute(self, name: str) -> bool:
        return name in self._defaults

    def get_attribute(self, name: str):
        return self._set.get(name, self._defaults.get(name))

    def set_attribute(self, name: str, value) -> None:
        """Values are sent as given. Vehicles: color 'r,g,b', role_name. Walkers: speed, outfit (bit mask:
        1 coat, 2 hoodie, 4 backpack, 8 bag, 16 phone, 32 umbrella). Cameras: fov (horizontal degrees),
        image_size_x / image_size_y (label cameras; RGB always renders at the server resolution), sensor_tick
        (seconds between frames; 0 = every tick), amodal (how many of the largest objects get an amodal box and an
        occlusion measurement: 0 by default, ~5 ms each), min_pixels (smallest visible area that gets a label). RGB
        cameras on a renderer client: exposure_mode ('auto', metered per frame, or 'manual', the time of day's fixed
        exposure) and exposure_compensation (EV)."""
        self._set[name] = value

    @property
    def attributes(self) -> dict:
        return {**self._defaults, **self._set}


class BlueprintLibrary:
    def __init__(self, bps: List[ActorBlueprint]):
        self._bps = bps

    def __iter__(self) -> Iterator[ActorBlueprint]:
        return iter(self._bps)

    def __len__(self) -> int:
        return len(self._bps)

    def __getitem__(self, i) -> ActorBlueprint:
        return self._bps[i]

    def find(self, id: str) -> ActorBlueprint:
        for b in self._bps:
            if b.id == id:
                return b
        raise KeyError(f"no blueprint {id!r}")

    def filter(self, pattern: str) -> "BlueprintLibrary":
        return BlueprintLibrary([b for b in self._bps if fnmatch.fnmatch(b.id, pattern) or pattern in b.tags])


class Waypoint:
    """A point on a lane: road_id / lane_id (positive with the road's direction), s along the road, the lane's pose."""

    def __init__(self, world, d: dict):
        self._world = world
        self.id: str = d["id"]
        self.road_id: int = d["road_id"]
        self.lane_id: int = d["lane_id"]
        self.s: float = d["s"]
        self.transform: Transform = Transform.from_dict(d["transform"])
        self.lane_width: float = d.get("lane_width", 3.2)
        self.lanes: int = d.get("lanes", 1)
        self.is_junction: bool = d.get("is_junction", False)
        self.road_class: int = d.get("road_class", 0)
        self.oneway: bool = d.get("oneway", False)
        self.speed_limit: float = d.get("speed_limit", 40.0)   # km/h
        self.road_name: Optional[str] = d.get("road_name")     # the street's name ('AMSTERDAM AVE'), None if unnamed

    def __repr__(self):
        return f"Waypoint(road={self.road_id}, lane={self.lane_id}, s={self.s:.1f}, {self.transform.location!r})"

    def next(self, distance: float) -> List["Waypoint"]:
        """Waypoints `distance` metres ahead along the lane; past a junction, one per onward road."""
        return [Waypoint(self._world, w) for w in self._world._call("map.waypoint_next", id=self.id, distance=float(distance))]


class JunctionArm:
    def __init__(self, d: dict):
        self.road_id, self.heading, self.lanes = d["road_id"], d["heading"], d["lanes"]
        self.oneway, self.road_class = d["oneway"], d["road_class"]
        self.road_name: Optional[str] = d.get("road_name")

    def __repr__(self):
        return f"JunctionArm(road={self.road_id}, heading={self.heading}, lanes={self.lanes}, oneway={self.oneway})"


class Junction:
    def __init__(self, d: dict):
        self.id: str = d["id"]
        self.location: Location = Location.from_dict(d["location"])
        self.signalized: bool = d["signalized"]
        self.names: List[str] = list(d.get("names", []))   # the streets that meet here, sorted ('AMSTERDAM AVE', 'W 120 ST')
        self.arms: List[JunctionArm] = [JunctionArm(a) for a in d["arms"]]

    def __repr__(self):
        return f"Junction({self.id}, {self.location!r}, signalized={self.signalized}, arms={len(self.arms)})"


class RoadSegment:
    """One segment of the road graph (Map.get_road_segments): the polyline of a compiled road between two graph nodes.

    id is the `road_id` of the waypoints on it. name is the street's name from the city's centreline layer (upper case,
    abbreviated: 'AMSTERDAM AVE', 'W 120 ST', 'RIVERSIDE DR'), None where the segment has none. polyline is a list of
    Location (ENU metres, z the road's height), first point to last, empty when the query asked for no geometry; length
    is its length in metres. width is the roadway's width (m); lanes the travel lanes of both directions together,
    lanes_per_direction what one direction has (all of them on a one-way street); oneway: cars run along the polyline,
    first point to last: a one-way road the traffic model runs the other way is returned turned round (`reversed`
    True, node_a / node_b and junction_a / junction_b swapped with it), so this always holds. A two-way segment is
    never turned. road_class is the waypoint's (0 highway .. 5 path) and speed_limit km/h. node_a / node_b are the
    graph nodes at the first and last point: segments that meet share a node id. junction_a / junction_b are the
    junction at that end, with the id `Junction.id` has, or None where fewer than three roads meet there. reversed: the
    polyline was turned round (one-way roads only): the road's own `s` and its waypoint ids count from the last point."""

    __slots__ = ("id", "name", "polyline", "length", "width", "lanes", "lanes_per_direction", "oneway", "road_class",
                 "speed_limit", "node_a", "node_b", "junction_a", "junction_b", "reversed")

    def __init__(self, d: dict):
        self.id: int = d["id"]
        self.name: Optional[str] = d.get("name")
        self.polyline: List[Location] = [Location(x, y, z) for x, y, z in d.get("polyline", ())]
        self.length: float = d["length"]
        self.width: float = d["width"]
        self.lanes: int = d["lanes"]
        self.lanes_per_direction: int = d["lanes_per_direction"]
        self.oneway: bool = d["oneway"]
        self.road_class: int = d["road_class"]
        self.speed_limit: float = d["speed_limit"]
        self.node_a: str = d["node_a"]
        self.node_b: str = d["node_b"]
        self.junction_a: Optional[str] = d.get("junction_a")
        self.junction_b: Optional[str] = d.get("junction_b")
        self.reversed: bool = d.get("reversed", False)

    def __repr__(self):
        return (f"RoadSegment(id={self.id}, {self.name!r}, {self.length:.0f} m, width={self.width:.1f}, lanes={self.lanes}"
                f"{', oneway' if self.oneway else ''})")

    def distance_to(self, location: Location) -> float:
        """Metres from the (x, y) of `location` to the nearest point of the polyline (needs the geometry)."""
        px, py = location.x, location.y
        best = math.inf
        pts = self.polyline
        for i in range(1, len(pts)):
            ax, ay = pts[i - 1].x, pts[i - 1].y
            dx, dy = pts[i].x - ax, pts[i].y - ay
            l2 = dx * dx + dy * dy
            t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2)) if l2 > 0 else 0.0
            best = min(best, math.hypot(px - (ax + t * dx), py - (ay + t * dy)))
        return best


class TrafficLightState:
    def __init__(self, d: dict):
        self.state: str = d["state"]           # 'green', 'yellow', 'red'
        self.time_left: float = d["time_left"]
        self.cycle: float = d["cycle"]
        self.axis: str = d["axis"]             # 'north_south' or 'east_west' (the street grid's axes)

    def __repr__(self):
        return f"TrafficLightState({self.state}, {self.time_left:.1f} s left, {self.axis})"


class Map:
    """The loaded city. Queries only see what has streamed in around the spectator."""

    def __init__(self, world, d: dict):
        self._world = world
        self.name: str = d.get("name", "NYC")
        self.geo_origin = d.get("geo_origin", {})

    def __repr__(self):
        return f"Map({self.name})"

    def get_spawn_points(self, center: Location = None, radius: float = 150.0, spacing: float = 30.0) -> List[Transform]:
        p = {"radius": radius, "spacing": spacing}
        if center is not None:
            p["center"] = _loc(center)
        return [Transform.from_dict(t) for t in self._world._call("map.get_spawn_points", **p)]

    def get_waypoint(self, location: Location, heading: Optional[float] = None, max_distance: float = 30.0) -> Optional[Waypoint]:
        p = {"location": _loc(location), "max_distance": max_distance}
        if heading is not None:
            p["heading"] = heading
        d = self._world._call("map.get_waypoint", **p)
        return Waypoint(self._world, d) if d else None

    def get_junctions(self, center: Location = None, radius: float = 120.0) -> List[Junction]:
        p = {"radius": radius}
        if center is not None:
            p["center"] = _loc(center)
        return [Junction(j) for j in self._world._call("map.get_junctions", **p)]

    def get_road_segments(self, center: Location = None, radius: Optional[float] = None) -> List[RoadSegment]:
        """The road graph of the loaded city: one RoadSegment per road segment, ordered by id. Needs no renderer.

        With `center` only the segments whose polyline comes within `radius` metres of its (x, y) (default 150; radius
        needs center). Like get_waypoint and get_junctions it sees the tiles streamed in around the spectator (1000 m
        round it), and the ids are theirs: a Waypoint's road_id is a RoadSegment.id, a RoadSegment's junction_a /
        junction_b a Junction.id."""
        return [RoadSegment(s) for s in self._road_segments(center, radius)]

    def _road_segments(self, center, radius, **extra) -> List[dict]:
        p = dict(extra)
        if center is not None:
            p["center"] = _loc(center)
            if radius is not None:
                p["radius"] = radius
        elif radius is not None:
            raise ValueError("radius needs center")
        return self._world._call("map.get_road_segments", **p)["segments"]

    def get_topology(self) -> List[Tuple[Waypoint, Waypoint]]:
        """CARLA's `Map.get_topology()`: the road network as (entry, exit) waypoint pairs, one pair per lane direction of
        every road segment: a two-way segment gives two pairs (one each way), a one-way segment one, in the direction
        of travel. Entry and exit lie on the right-most lane of that direction, each within 1 cm of the segment's end
        (a waypoint just past the end would belong to the next road). For the polylines, widths and names use `get_road_segments`, which this is
        built from. Two requests per pair; a few seconds for the whole graph."""
        out: List[Tuple[Waypoint, Waypoint]] = []
        for seg in self.get_road_segments():
            reach = max(0.0, seg.length - 0.01)
            for fwd in ([True] if seg.oneway else [True, False]):
                # the road's own s and direction (waypoint ids) when the polyline was turned round for a one-way road
                ends = (0.0, reach) if fwd else (reach, 0.0)
                own = [(e if not seg.reversed else reach - e) for e in ends]
                d = (1 if fwd else -1) * (-1 if seg.reversed else 1)
                pair = []
                for s_own in own:
                    r = self._world._call("map.waypoint_next", id=f"{seg.id}:{d}:0:{s_own:.2f}", distance=0.0)
                    pair.append(Waypoint(self._world, r[0]))
                out.append((pair[0], pair[1]))
        return out

    def get_street(self, name: str) -> List[RoadSegment]:
        """The segments of the streets whose name matches `name`: a case-insensitive substring, or a whole-string
        wildcard when it holds * (any run of characters) or ? (one character), as for the building filters; at most 128
        characters, a list of patterns matches any. Names are the city's centreline names, upper case and abbreviated:
        get_street('AMSTERDAM AVE'), get_street('W 120 ST'), get_street('*BLVD'). Raises SpatialTwinError('bad_request')
        for an empty or over-long pattern; an unknown street is an empty list."""
        return [RoadSegment(s) for s in self._world._call("map.get_road_segments", name=name)["segments"]]

    def get_street_names(self) -> List[str]:
        """Every street name in the graph, sorted, each once."""
        return sorted({s["name"] for s in self._road_segments(None, None, geometry=False) if s["name"]})

    def render_2d(self, center: Location = None, radius: float = 300.0, size: int = 1024, *, buildings: bool = True,
                  color_by: str = "use", roads: bool = True, junctions: bool = True, labels: bool = False,
                  north_up: bool = True) -> "Map2D":
        """Rasterise the map round `center` (default: the spectator) into a size x size RGB image covering a square of
        2 x radius metres, in pure Python (no renderer, no third-party package). See spatialtwin.map2d.Map2D."""
        from .map2d import render_2d
        return render_2d(self, center, radius, size, buildings=buildings, color_by=color_by, roads=roads,
                         junctions=junctions, labels=labels, north_up=north_up)

    def plan_walk_route(self, start: Location, end: Location) -> Tuple[float, List[Location]]:
        r = self._world._call("map.plan_walk_route", start=_loc(start), end=_loc(end))
        return r["length"], [Location.from_dict(p) for p in r["path"]]

    def get_surface(self, location: Location) -> dict:
        """{'height': m, 'kind': 'asphalt' | 'sidewalk' | 'curb' | 'paintW' | ..., 'road': bool}"""
        return self._world._call("map.get_surface", location=_loc(location))

    def geolocation_to_location(self, latitude: float, longitude: float, altitude: float = 0.0) -> Location:
        return Location.from_dict(self._world._call("geo.to_location", lat=latitude, lon=longitude, alt=altitude))

    def transform_to_geolocation(self, location: Location) -> GeoLocation:
        d = self._world._call("geo.to_geolocation", **_loc(location))
        return GeoLocation(d["lat"], d["lon"], d["alt"])


_MAX_PATTERN = 128   # the longest text pattern the core accepts (core/api/buildings.mjs MAX_PATTERN)


def _wildcard_match(pattern: str, text: str) -> bool:
    """Whole-string wildcard match, the core's semantics (core/api/buildings.mjs wildcardMatch): `*` any run of
    characters, `?` exactly one, nothing else is special (`[` is a plain character). Both sides must be lower-case.
    Two pointers and one backtrack point: never exponential."""
    p = t = 0
    star, mark = -1, 0
    while t < len(text):
        if p < len(pattern) and (pattern[p] == "?" or pattern[p] == text[t]):
            p += 1
            t += 1
        elif p < len(pattern) and pattern[p] == "*":
            star, mark = p, t
            p += 1
        elif star >= 0:
            mark += 1
            p, t = star + 1, mark
        else:
            return False
    while p < len(pattern) and pattern[p] == "*":
        p += 1
    return p == len(pattern)


class Building:
    """One building of the city, from the building metadata sidecar (metadata/build_building_meta.py).

    id is `<tile>:<index>` (tile `1_-5`, compiled record 39: the key of USD prim /Tile/Buildings/B0039 in that tile).
    name is None when the source has none (the NYC footprint layer names 1.4 % of buildings; a landmark takes the
    registry's name; name_source says which). bldgclass is the PLUTO building class (`I1`), class_description its
    official text, use the plain-words use ('hospital', 'police station', 'church, synagogue or chapel'), landuse the
    PLUTO land-use code and landuse_label its name. bin / bbl / address / year are the city's; None where unknown.
    floors and height (m, roof) are what the renderers draw.

    Frame: every position is in the API's world frame (ENU metres, x east, y north, z up), not a body-local frame.
    location is the footprint centroid at the base elevation. transform is Transform(location) with no rotation (CARLA's
    EnvironmentObject.transform). bounding_box is the axis-aligned box in WORLD coordinates (unlike Actor.bounding_box,
    which is local to the actor): bounding_box.location is its centre at mid-height, extent its half sizes. area is the
    footprint area in m2.

    match says how the identity was found: 'footprint' (the compiled footprint overlaps a city footprint) or 'lot'
    (only the PLUTO tax lot that holds it: no BIN or footprint name). pluto_join says how the PLUTO facts (class, land
    use, address) were joined: 'bbl' (the footprint's BBL is a MapPLUTO lot), 'lot' (the lot under the building: the
    footprint's BBL is no MapPLUTO lot, e.g. a condominium billing BBL) or None (no PLUTO lot).

    distance (m from the query's `near` point to the footprint; 0 inside) is set by a query with `near`. footprint (the
    outer ring) and holes (the courtyards, a list of rings) are set by a query with footprint=True: lists of Location at
    the base elevation; a ring is NOT closed (the last vertex does not repeat the first)."""

    __slots__ = ("id", "tile", "index", "name", "name_source", "bldgclass", "class_description", "landuse", "landuse_label",
                 "use", "bin", "bbl", "address", "year", "floors", "height", "base_height", "location", "transform",
                 "bounding_box", "area", "match", "pluto_join", "distance", "footprint", "holes")

    def __init__(self, d: dict):
        self.id: str = d["id"]
        self.tile: str = d["tile"]
        self.index: int = d["index"]
        self.name: Optional[str] = d.get("name")
        self.name_source: Optional[str] = d.get("name_source")
        self.bldgclass: Optional[str] = d.get("bldgclass")
        self.class_description: Optional[str] = d.get("class_description")
        self.landuse: Optional[str] = d.get("landuse")
        self.landuse_label: Optional[str] = d.get("landuse_label")
        self.use: Optional[str] = d.get("use")
        self.bin: Optional[str] = d.get("bin")
        self.bbl: Optional[str] = d.get("bbl")
        self.address: Optional[str] = d.get("address")
        self.year: Optional[int] = d.get("year")
        self.floors: int = d["floors"]
        self.height: float = d["height"]
        self.base_height: float = d["base_height"]
        self.location: Location = Location.from_dict(d["location"])
        self.transform: Transform = Transform(Location.from_dict(d["location"]), Rotation())
        self.bounding_box: BoundingBox = BoundingBox.from_dict(d["bounding_box"])
        self.area: float = d["area"]
        self.match: Optional[str] = d.get("match")
        self.pluto_join: Optional[str] = d.get("pluto_join")
        self.distance: Optional[float] = d.get("distance")
        z = d["base_height"]
        self.footprint: Optional[List[Location]] = [Location(x, y, z) for x, y in d["footprint"]] if "footprint" in d else None
        self.holes: Optional[List[List[Location]]] = ([[Location(x, y, z) for x, y in h] for h in d["holes"]]
                                                      if "holes" in d else None)

    def __repr__(self):
        what = self.name or self.use or "building"
        return f"Building({self.id} {what!r}, class={self.bldgclass}, {self.address or 'no address'})"


class BuildingList(list):
    """A list of Building with CARLA-style helpers."""

    def filter(self, pattern: str) -> "BuildingList":
        """The buildings whose use, class description, name, address or class code matches `pattern`, case-insensitively:
        a substring, or a whole-string wildcard when it holds * (any run) or ? (one character). The same semantics as the
        `filter` of World.get_buildings, which the core evaluates. A pattern is 1 to 128 characters."""
        if not isinstance(pattern, str) or not pattern.strip() or len(pattern) > _MAX_PATTERN:
            raise ValueError(f"pattern must be a string of 1 to {_MAX_PATTERN} characters")
        pat = pattern.strip().lower()
        if "*" in pat or "?" in pat:
            while "**" in pat:
                pat = pat.replace("**", "*")
            least = len(pat.replace("*", ""))   # each non-* character consumes one character of the text
            hit = lambda v: len(v) >= least and _wildcard_match(pat, v)  # noqa: E731
        else:
            hit = lambda v: pat in v  # noqa: E731
        return BuildingList(b for b in self if any(
            hit(v.lower()) for v in (b.use, b.class_description, b.name, b.address, b.bldgclass) if v))

    def find(self, building_id: str) -> Optional[Building]:
        for b in self:
            if b.id == building_id:
                return b
        return None

    def count_by(self, attr: str = "use") -> Dict[Optional[str], int]:
        """How many buildings per value of an attribute ('use', 'bldgclass', 'landuse_label', 'tile', ...)."""
        out: Dict[Optional[str], int] = {}
        for b in self:
            k = getattr(b, attr)
            out[k] = out.get(k, 0) + 1
        return out


class WorldSnapshot:
    def __init__(self, d: dict):
        self.frame: int = d["frame"]
        self.timestamp: float = d["timestamp"]
        self._actors = {a["id"]: a for a in d["actors"]}

    def __len__(self):
        return len(self._actors)

    def __iter__(self):
        return iter(self._actors.values())

    def find(self, actor_id: int) -> Optional[dict]:
        return self._actors.get(actor_id)


class ActorList(list):
    def filter(self, pattern: str) -> "ActorList":
        return ActorList(a for a in self if fnmatch.fnmatch(a.type_id, pattern))

    def find(self, actor_id: int) -> Optional[Actor]:
        for a in self:
            if a.id == actor_id:
                return a
        return None


class World:
    def __init__(self, client):
        self._client = client
        self._bp_cache: Optional[BlueprintLibrary] = None
        self._classes: Optional[List[dict]] = None
        self.last_tick: Optional[dict] = None

    def _call(self, method: str, **params):
        return self._client._transport.call(method, params)

    def __repr__(self):
        return "World(NYC)"

    # ---- time
    def get_settings(self) -> WorldSettings:
        d = self._call("world.get_settings")
        return WorldSettings(d["synchronous_mode"], d["fixed_delta_seconds"])

    def apply_settings(self, settings: WorldSettings) -> int:
        return self._call("world.apply_settings", synchronous_mode=settings.synchronous_mode, fixed_delta_seconds=settings.fixed_delta_seconds)["frame"]

    def tick(self, seconds: Optional[float] = None, raise_on_sensor_error: bool = False, *, dt: Optional[float] = None) -> int:
        """Advance one fixed step (synchronous mode), or `dt` seconds if given, and wait until every listening sensor has
        delivered it. `seconds` is not the step but the longest wait for the answer.
        Returns the frame number; `World.last_tick` keeps the whole answer, including `timing` (where the tick's
        milliseconds went: the step frame, then each sensor group's switch / RGB / label passes).

        By default raises `SpatialTwinError('needs_renderer', ...)` when a sensor this client listens to needs outputs its
        renderer does not serve: a deterministic capability gap that would otherwise wait for a frame that never
        arrives. Transient capture failures (`renderer_timeout`, `renderer_exiting`, `renderer_gone`, `internal`) do
        not raise; they stay in `last_tick["timing"]["sensors"]` and the core logs one throttled warning. Pass
        `raise_on_sensor_error=True` to raise for every capture failure of this client's listening sensors. Either
        way, the sensors that were served have delivered their frames by the time the exception is raised."""
        r = self._client._transport.call("world.tick", {} if dt is None else {"dt": float(dt)}, timeout=seconds)
        self.last_tick = r
        self._raise_sensor_errors(r.get("timing"), raise_on_sensor_error)
        return r["frame"]

    def _raise_sensor_errors(self, timing: Optional[dict], all_errors: bool = False) -> None:
        """Turn the tick's per-sensor capture failures into the documented error (docs/specs/render-protocol.md 8),
        for this client's own listening sensors only; another client's sensor must not fail this tick. By default only
        `needs_renderer` (a capability gap) raises; `all_errors` includes the transient codes."""
        ids = set(self._client._transport.listening_ids())
        if not ids:
            return
        failed = [e for e in (timing or {}).get("sensors") or []
                  if e.get("error") and (all_errors or e.get("error") == "needs_renderer")
                  and ids.intersection(e.get("sensors") or ())]
        if not failed:
            return
        parts = []
        for e in failed:
            sensor = ", ".join(str(s) for s in e.get("sensors") or ())
            kind = f" ({e['type_id']})" if e.get("type_id") else ""
            todo = f" needs {', '.join(e['outputs'])}" if e.get("outputs") else ""
            parts.append(f"sensor {sensor}{kind}{todo}: {e.get('message') or 'the capture failed'}")
        raise SpatialTwinError(failed[0].get("error") or "needs_renderer", "; ".join(parts), (self._client.host, self._client.port))

    def wait_until_loaded(self, timeout: float = 180.0) -> dict:
        """Render (without advancing time) until the tiles, buildings and landmarks around the spectator are in."""
        return self._client._transport.call("world.wait_until_loaded", {"timeout": timeout}, timeout=timeout + 30)

    def get_snapshot(self) -> WorldSnapshot:
        return WorldSnapshot(self._call("world.get_snapshot"))

    # ---- content
    def get_map(self) -> Map:
        return Map(self, self._call("map.info"))

    def get_spectator(self) -> Spectator:
        return make_actor(self, self._call("world.get_actor", id=1))

    def get_blueprint_library(self) -> BlueprintLibrary:
        if self._bp_cache is None:
            self._bp_cache = BlueprintLibrary([ActorBlueprint(b) for b in self._call("world.get_blueprints")])
        return BlueprintLibrary([ActorBlueprint({"id": b.id, "tags": b.tags, "attributes": dict(b._defaults)}) for b in self._bp_cache])

    def spawn_actor(self, blueprint: ActorBlueprint, transform: Transform = None, attach_to: Actor = None) -> Actor:
        """Place an actor. Vehicles and walkers are set on the ground under `transform.location`. A sensor or
        controller with `attach_to` follows its parent; its transform is then relative (x forward, y left, z up)."""
        p = {"blueprint": blueprint.id, "attributes": {k: v for k, v in blueprint._set.items()},
             "transform": (transform or Transform()).to_dict()}
        if attach_to is not None:
            p["attach_to"] = attach_to.id
        return make_actor(self, self._call("world.spawn_actor", **p))

    def try_spawn_actor(self, blueprint: ActorBlueprint, transform: Transform = None, attach_to: Actor = None) -> Optional[Actor]:
        try:
            return self.spawn_actor(blueprint, transform, attach_to)
        except SpatialTwinError:
            return None

    def get_actors(self, filter: Optional[str] = None) -> ActorList:
        return ActorList(make_actor(self, d) for d in self._call("world.get_actors", filter=filter))

    def get_actor(self, actor_id: int) -> Optional[Actor]:
        try:
            return make_actor(self, self._call("world.get_actor", id=actor_id))
        except SpatialTwinError:
            return None

    def set_props(self, rows: Sequence[Sequence]) -> int:
        """Replace the whole set of props: things whose pose this client owns, such as drones and charging stations.

        A row is (id, model, x, y, z, yaw, pitch, roll, spin): a whole number of your choice, the name of a model in the
        renderer's folder out/props, the position in metres and the turn in degrees (as a Transform has them), and
        whether its rotors turn. The set is drawn from the next tick on, together with that tick's cars. Returns the
        number of props."""
        return self._call("world.set_props", props=[list(r) for r in rows])["props"]

    def set_crowd(self, rows: Sequence[Sequence]) -> int:
        """Replace the crowd: people whose pose this client owns, such as the walkers of a crowd simulator.

        A row is (id, x, y, z, yaw, speed): a whole number from 0 to 999999 that stays with the person, the position of
        the feet in metres, the walking direction in degrees (as a Transform has it) and the speed in m/s, which sets the
        gait. There is no limit on the number of people in the core; the renderer draws the nearest of them, as many as
        its walker pool holds. A crowd that is not empty sets the ambient walkers to 0; cars stop for its people. Drawn
        from the next tick on. Returns the number of people."""
        return self._call("world.set_crowd", crowd=[list(r) for r in rows])["crowd"]

    # ---- buildings (served from the metadata sidecar's per-tile shards: no renderer needed)
    def get_buildings(self, filter: Optional[str] = None, near: Optional[Location] = None, radius: Optional[float] = None, *,
                      use=None, landuse=None, bldgclass=None, name: Optional[str] = None, address: Optional[str] = None,
                      tile=None, limit: Optional[int] = None, footprint: bool = False) -> BuildingList:
        """Buildings of the compiled city, every filter optional and ANDed. Needs no renderer.

        Where it looks: the tiles named by `tile`, the tiles within `radius` of `near`, else the tiles the core has loaded
        (the streamer's near ring round the spectator); the core reads a tile's metadata the first time a query reaches
        it. So `get_buildings(use='hospital')` is the hospitals of the loaded ring, and `tile=[...]` or `near=` reach any
        tile of the city.

        filter (named for CARLA's `get_blueprint_library().filter()`, though it shadows the builtin): free text matched
        against the use, class description, name, address and class code, e.g. 'hospital' or '*amsterdam*' (a wildcard must match a whole field). A pattern is a
        case-insensitive substring, or a whole-string wildcard when it holds * (any run of characters) or ? (one
        character); at most 128 characters; the same semantics for use, name and address below.
        use: the plain-words use label only (`'hospital'`, `'police station'`, `'school'`); a str or a list (any).
        landuse: the PLUTO land-use code (`'08'`) or name (`'public facilities'`); a str or a list (any).
        bldgclass: PLUTO class code prefix, `'I1'` or `'I'`; a str or a list (any). name / address: pattern as above.
        tile: `'1_-5'` or a list. near: a Location; with it the buildings whose footprint comes within `radius` metres
        (default 150, radius needs near), nearest first, each with `distance`. limit: an integer >= 1. footprint=True
        adds each building's outline (Building.footprint, Building.holes).
        A query reaches at most 64 tiles (`tile`, or the tiles within `radius` of `near`); more is a `bad_request`.
        Raises SpatialTwinError('bad_request') for an unknown or ill-typed filter, an empty list or a query that reaches
        more than 64 tiles, and SpatialTwinError('no_building_metadata') when a tile it names, or the tile that holds the
        `near` point, has no installed shard. Any other tile without an installed shard (a loaded tile, or a neighbour
        reached only through its buildings' box) is skipped with a UserWarning."""
        p = {}
        for k, v in (("text", filter), ("use", use), ("landuse", landuse), ("bldgclass", bldgclass), ("name", name),
                     ("address", address), ("tile", tile), ("limit", limit)):
            if v is not None:
                p[k] = v
        if near is not None:
            p["center"] = _loc(near)
            if radius is not None:
                p["radius"] = radius
        elif radius is not None:
            raise ValueError("radius needs near")
        if footprint:
            p["footprint"] = True
        return BuildingList(Building(b) for b in self._buildings_call(p)["buildings"])

    def _buildings_call(self, p: dict) -> dict:
        """map.get_buildings; warns when tiles it would have searched have no installed shard (they were skipped)."""
        r = self._call("map.get_buildings", **p)
        if r.get("missing"):
            warnings.warn(f"building metadata is not installed for {len(r['missing'])} tile(s) ({', '.join(r['missing'][:5])}"
                          f"{'...' if len(r['missing']) > 5 else ''}), so they were not searched: fetch it with "
                          "./fetch buildings", stacklevel=3)
        return r

    def get_building(self, building_id: str) -> Optional[Building]:
        """The building with this id (`'1_-5:39'`; any tile of the city), or None."""
        r = self._buildings_call({"id": building_id})["buildings"]
        return Building(r[0]) if r else None

    def get_building_at(self, location: Location) -> Optional[Building]:
        """The building whose footprint holds the (x, y) of `location` anywhere in the city, or None (a street, a park,
        an uncompiled tile).
        Pair it with a depth image to name what a pixel shows: unproject the pixel to a Location, ask here."""
        r = self._buildings_call({"contains": _loc(location), "limit": 1})["buildings"]
        return Building(r[0]) if r else None

    # ---- takes (a recorded run that tools/ad/record.mjs and the offline export replay)
    def start_take(self, actor: Actor, name: str = "api_take") -> dict:
        """Record the run of a vehicle or walker and the view, every tick, as a take."""
        return self._call("world.start_take", id=actor.id, name=name)

    def stop_take(self, path: Optional[str] = None) -> dict:
        """Stop recording; returns the take (30 fps: 'cam' [x, y, z, qx, qy, qz, qw, fov_y] and 'body' [x, y, z,
        heading, speed, flags] per frame, in the client's internal frame) and writes it as JSON to `path` if given."""
        take = self._call("world.stop_take")
        if path:
            import json
            with open(path, "w") as f:
                json.dump(take, f)
        return take

    # ---- environment
    def get_weather(self) -> WeatherParameters:
        d = self._call("world.get_weather")
        return WeatherParameters(d["time_of_day"], d["rain"])

    def set_weather(self, weather: WeatherParameters) -> None:
        self._call("world.set_weather", time_of_day=weather.time_of_day, rain=weather.rain)

    def set_ambient_traffic(self, vehicles: Optional[int] = None, walkers: Optional[int] = None) -> dict:
        """How many background vehicles / pedestrians the city keeps around the spectator (defaults 620 / 520).
        API-spawned actors are never counted or removed. 0 empties the streets for a controlled scenario."""
        return self._call("world.set_ambient_traffic", vehicles=vehicles, walkers=walkers)

    def get_ambient_traffic(self) -> dict:
        return self._call("world.get_ambient_traffic")

    def get_traffic_light_state(self, heading: float) -> "TrafficLightState":
        """The signal state for traffic travelling at `heading` (yaw, degrees). Every signalized junction runs the
        same 40 s cycle: north-south green 0-15 s, yellow to 18, all red to 20; east-west green 20-35, yellow to 38."""
        return TrafficLightState(self._call("world.get_traffic_light_state", heading=heading))

    def get_semantic_classes(self) -> List[dict]:
        if self._classes is None:
            self._classes = self._call("map.get_semantic_classes")
        return self._classes
