# map.get_road_segments: the road graph of the loaded city as data.

from __future__ import annotations

import json
import math
from typing import Any, Callable

from core.api.buildings import any_of, bad, finite, point, text_matcher

ROADMAP_METHOD = "map.get_road_segments"
_KEYS = frozenset(("center", "radius", "name", "geometry"))


def _r2(v: float) -> float:
    return round(v * 100.0) / 100.0


def _polyline_distance(pts: list[Any], px: float, pz: float) -> float:
    best = math.inf
    for i in range(1, len(pts)):
        ax = pts[i - 1][0]
        az = pts[i - 1][2]
        dx = pts[i][0] - ax
        dz = pts[i][2] - az
        l2 = dx * dx + dz * dz
        t = max(0.0, min(1.0, ((px - ax) * dx + (pz - az) * dz) / l2)) if l2 > 0.0 else 0.0
        d = math.hypot(px - (ax + t * dx), pz - (az + t * dz))
        if d < best:
            best = d
    return best


def query_topology(traffic: Any, p: Any) -> dict[str, Any]:
    if not isinstance(p, dict):
        raise bad("params must be an object")
    for k in p.keys():
        if k not in _KEYS:
            raise bad(f'unknown parameter {json.dumps(k)} (known: {", ".join(sorted(_KEYS))})')

    near: tuple[float, float, float] | None = None
    if "center" in p:
        cx, cy = point(p["center"], "center")
        radius_val = p["radius"] if "radius" in p else 150
        if not finite(radius_val) or radius_val < 0:
            raise bad("radius must be a number >= 0")
        near = (cx, -cy, float(radius_val))
    elif "radius" in p:
        raise bad("radius needs a center")

    match = any_of(p["name"], "name", text_matcher) if "name" in p else None
    if "geometry" in p and not isinstance(p["geometry"], bool):
        raise bad("geometry must be true or false")
    geometry = p.get("geometry", True) is not False

    edges_map = traffic.edges
    junctions_map = getattr(traffic, "junction", None) or {}
    nodes_map = traffic.nodes
    j_of: dict[str, str | None] = {}

    def junction_of(k: str) -> str | None:
        if k in j_of:
            return j_of[k]
        g = junctions_map.get(k) or nodes_map.get(k)
        if g is not None:
            cnt = sum(1 for o in g["out"] if o["id"] in edges_map)
            jid = g["keys"][0] if (cnt >= 3 and "keys" in g) else (k if cnt >= 3 else None)
        else:
            jid = None
        j_of[k] = jid
        return jid

    segments: list[dict[str, Any]] = []
    for e in edges_map.values():
        name = e.name or None
        if match is not None and not (name and match(name.lower())):
            continue
        if near is not None and _polyline_distance(e.pts, near[0], near[1]) > near[2]:
            continue
        rev = e.oneway < 0
        node_a = e.b if rev else e.a
        node_b = e.a if rev else e.b
        s: dict[str, Any] = {
            "id": e.id,
            "name": name,
            "length": _r2(e.len),
            "width": _r2(e.width),
            "lanes": e.lanes,
            "lanes_per_direction": e.lanes if e.oneway != 0 else max(1, e.lanes // 2),
            "oneway": e.oneway != 0,
            "road_class": e.rclass,
            "speed_limit": round(e.speed * 3.6, 1),
            "node_a": node_a,
            "node_b": node_b,
            "junction_a": junction_of(node_a),
            "junction_b": junction_of(node_b),
            "reversed": rev,
        }
        if geometry:
            poly = [[_r2(q[0]), _r2(-q[2]), _r2(q[1])] for q in e.pts]
            if rev:
                poly.reverse()
            s["polyline"] = poly
        segments.append(s)

    segments.sort(key=lambda s: s["id"])
    return {"total": len(edges_map), "count": len(segments), "segments": segments}


queryTopology = query_topology


def create_roadmap_service(traffic: Any) -> Callable[[Any], dict[str, Any]]:
    return lambda params=None: query_topology(traffic, {} if params is None else params)


createRoadmapService = create_roadmap_service
