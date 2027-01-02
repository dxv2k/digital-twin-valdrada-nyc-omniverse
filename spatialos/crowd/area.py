"""The walkable polygon of Times Square and its crosswalks.

    uv run --group crowd python -m spatialos.crowd.area --out out/crowd/area.pkl

Ground: the core's own tiles, laid as the core lays them (`core/world/sim_tile.py`), because the USD export paints the
pedestrian plaza of Broadway as asphalt: sidewalks + plaza + painted crosswalks. Obstacles: everything of the USD city that
stands between knee and head height (walls, poles, trees, subway entrances), so nobody walks through what is drawn.
"""
from __future__ import annotations

import argparse
import math
import pickle
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import shapely

from spatialos.crowd.frame import BOX, CENTER, GROUND_M, HALF, to_street

SLAB = (0.3, 2.0)               # metres above the sidewalk in which a surface is in the way
GAP_M = 0.25                    # passages narrower than twice this are closed
KERB_M = 1.5                    # roadway between the paint of a crosswalk and the kerb, at most
SQUEEZE_M = 1.2                 # where a building leaves less sidewalk than this, people may step this far into the road
STAGE = "out/usd_full/scene_full.usda"
TILES = Path("data/tiles")


@dataclass
class Crossing:
    polygon: shapely.Polygon    # the roadway of the crosswalk, from kerb to kerb
    length: float               # metres from kerb to kerb
    ew: bool | None             # the signal axis people walk with (sim/sim/signals.py serves_ew); None: no cars there


@dataclass
class Area:
    walkable: shapely.Polygon
    crossings: list[Crossing]
    subways: np.ndarray         # (n, 2) entrances, street frame
    plaza: shapely.Geometry     # the part of Broadway without cars
    sidewalk: shapely.Geometry  # what the USD city draws a kerb above the road


def _polygons(tris: np.ndarray) -> np.ndarray:
    p = shapely.polygons(tris[..., :2])
    return p[shapely.area(p) > 1e-4]


def ground(kinds=("sidewalk", "plaza", "paintW"), reach: float = 30.0) -> dict[str, shapely.Geometry]:
    """The core's ground of these kinds round BOX, street frame."""
    from core.world.sim_tile import lay_tile, parse_tile

    box = shapely.box(*BOX).buffer(reach)
    found: dict[str, list] = {k: [] for k in kinds}
    corners = CENTER + np.array([(-900, -900), (900, 900)])
    for tx in range(math.floor(corners[0, 0] / 512), math.floor(corners[1, 0] / 512) + 1):
        for tz in range(math.floor(-corners[1, 1] / 512), math.floor(-corners[0, 1] / 512) + 1):
            path = TILES / f"t_{tx}_{tz}.bin"
            if not path.exists():
                continue
            raw = path.read_bytes()
            tile = parse_tile(raw)
            lay_tile(f"{tx}_{tz}", tile, len(raw))
            ox, oz = tile["header"]["origin"][:2]
            for k in kinds:
                a = tile["S"].get(k)
                if a is None or a.size < 9:
                    continue
                t = np.asarray(a[: a.size // 9 * 9], float).reshape(-1, 3, 3)
                p = _polygons(to_street(np.stack([t[..., 0] + ox, -(t[..., 2] + oz)], -1)))
                found[k].append(p[shapely.intersects(p, box)])
    return {k: shapely.union_all(np.concatenate(v), grid_size=0.01).intersection(box) for k, v in found.items()}


def standing(tris: np.ndarray) -> shapely.Geometry:
    """Footprint of the part of the triangles (N, 3, 3; street frame, z above the sidewalk) inside SLAB."""
    lo, hi = SLAB
    z = tris[..., 2]
    tris = tris[(z.max(1) > lo) & (z.min(1) < hi)]
    points, owner = [], []
    for i in range(3):
        a, b = tris[:, i], tris[:, (i + 1) % 3]
        inside = (a[:, 2] >= lo) & (a[:, 2] <= hi)
        points.append(a[inside, :2]); owner.append(np.flatnonzero(inside))
        for level in SLAB:
            with np.errstate(all="ignore"):
                f = (level - a[:, 2]) / (b[:, 2] - a[:, 2])
            cut = np.isfinite(f) & (f >= 0) & (f <= 1)
            points.append((a[cut] + f[cut, None] * (b[cut] - a[cut]))[:, :2]); owner.append(np.flatnonzero(cut))
    points, owner = np.concatenate(points), np.concatenate(owner)
    order = np.argsort(owner, kind="stable")
    hulls = shapely.convex_hull(shapely.multipoints(shapely.points(points[order]), indices=np.unique(owner[order], return_inverse=True)[1]))
    return shapely.union_all(shapely.buffer(hulls, 0.05, quad_segs=1), grid_size=0.01)


def obstacles(stage: str = STAGE, include=("/Buildings/", "/Furniture/", "/Trees/")) -> tuple[shapely.Geometry, np.ndarray, shapely.Geometry]:
    """(footprint of everything that stands in the way, subway entrances (n, 2), raised sidewalk), street frame."""
    from pxr import Usd, UsdGeom

    from spatialos.isaac.voxelize_usd import enu, instance_positions, triangles_under

    st = Usd.Stage.Open(stage, Usd.Stage.LoadNone)
    unit, up = UsdGeom.GetStageMetersPerUnit(st), UsdGeom.GetStageUpAxis(st)
    u0, v0, u1, v1 = BOX
    shapes, subways, raised = [], [np.empty((0, 2))], []
    for prim in st.GetPrimAtPath("/World/Tiles").GetAllChildren():
        at = enu(np.array(UsdGeom.Xformable(prim).GetLocalTransformation().ExtractTranslation()), unit, up)[:2]
        if np.abs(to_street(at + (256.0, -256.0)) - HALF).max() > 900:
            continue
        prim.Load()
        for part in include:
            t = enu(triangles_under(prim, [part]), unit, up)
            t = np.concatenate([to_street(t[..., :2]), t[..., 2:] - GROUND_M], -1)
            near = (t[..., 0].max(1) > u0 - 5) & (t[..., 0].min(1) < u1 + 5) & (t[..., 1].max(1) > v0 - 5) & (t[..., 1].min(1) < v1 + 5)
            if near.any():
                shapes.append(standing(t[near]))
        p = _polygons(to_street(enu(triangles_under(prim, ["/Ground/Sidewalk"]), unit, up)[..., :2]))
        raised.append(p[shapely.intersects(p, shapely.box(*BOX))])
        subways.append(to_street(enu(instance_positions(prim, ["/SubwayEntrance"]), unit, up)[:, :2]))
        prim.Unload()
    solid = []
    for p in shapely.get_parts(shapely.union_all(shapes)):
        p = shapely.Polygon(p.exterior)                       # nobody stands inside a closed wall
        solid.append(shapely.oriented_envelope(p) if p.area < 4.0 else p.simplify(0.1))
    subways = np.concatenate(subways)
    keep = (subways > (u0, v0)).all(1) & (subways < (u1, v1)).all(1)
    return shapely.union_all(solid), subways[keep], shapely.union_all(np.concatenate(raised), grid_size=0.01)


def find_crossings(paint: shapely.Geometry, plaza: shapely.Geometry, sidewalk: shapely.Geometry) -> list[Crossing]:
    """Crosswalks: groups of white bars, made longer to reach the kerbs but not wider: nobody may walk beside one and so
    miss its signal. The signal axis is the long side of the group."""
    out = []
    for g in shapely.get_parts(paint.buffer(0.6).buffer(-0.6)):
        r = shapely.oriented_envelope(g)
        if r.geom_type != "Polygon":
            continue
        c = np.array(r.exterior.coords)[:3]
        a, b = c[1] - c[0], c[2] - c[1]
        la, lb = np.hypot(*a), np.hypot(*b)
        if min(la, lb) < 2.2 or max(la, lb) < 5.0 or max(la, lb) > 45.0 or g.area < 0.55 * r.area:
            continue
        long, length = (a, la) if la > lb else (b, lb)
        ew = bool(abs(long[0]) > abs(long[1]))
        side = b if la > lb else a
        middle, half = np.array(r.centroid.coords[0]), long / length * (length / 2 + KERB_M)
        road = shapely.Polygon([middle + i * half + j * side / 2 for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))]).difference(sidewalk.union(plaza))
        road = max(shapely.get_parts(road), key=lambda q: q.area, default=None)
        if road is None or road.area < 0.4 * r.area:
            continue
        out.append(Crossing(road, float(length), None if g.intersection(plaza).area > 0.5 * g.area else ew))
    return out


def build(progress=print) -> Area:
    g = ground()
    solid, subways, raised = obstacles()
    crossings = find_crossings(g["paintW"], g["plaza"], g["sidewalk"])
    progress(f"sidewalk {g['sidewalk'].area:.0f} m2, plaza {g['plaza'].area:.0f} m2, {len(crossings)} crosswalks, "
             f"obstacles {solid.intersection(g['sidewalk'].union(g['plaza'])).area:.0f} m2, {len(subways)} subway entrances")
    open_ = shapely.union_all([g["sidewalk"], g["plaza"], *(c.polygon.buffer(0.05) for c in crossings)]).buffer(0.3, join_style="mitre").buffer(-0.3, join_style="mitre")
    free = open_.difference(solid)
    wide = free.buffer(-SQUEEZE_M / 2, join_style="mitre").buffer(SQUEEZE_M / 2 + 0.05, join_style="mitre")
    narrow = [q for q in shapely.get_parts(free.difference(wide)) if q.area > 2.0]
    detour = shapely.union_all(narrow).buffer(SQUEEZE_M).difference(solid)
    progress(f"{len(narrow)} narrow places on {sum(q.area for q in narrow):.0f} m2 widened by {detour.difference(open_).area:.0f} m2 of road")
    free = free.union(detour).intersection(shapely.box(*BOX))
    free = free.buffer(-GAP_M, join_style="mitre").buffer(GAP_M, join_style="mitre").simplify(0.1)
    parts = sorted(shapely.get_parts(free), key=lambda p: p.area)
    main = parts[-1]
    main = shapely.Polygon(main.exterior, [h for h in main.interiors if shapely.Polygon(h).area > 0.02])
    if not main.is_valid:
        raise ValueError(shapely.is_valid_reason(main))
    progress(f"walkable {main.area:.0f} m2 in one piece ({sum(p.area for p in parts[:-1]):.0f} m2 in {len(parts) - 1} cut-off pieces left out), "
             f"{shapely.get_num_coordinates(main)} vertices, {len(main.interiors)} holes")
    return Area(main, crossings, subways, g["plaza"], raised)


def load(path: Path) -> Area:
    return pickle.loads(Path(path).read_bytes())


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", type=Path, default=Path("out/crowd/area.pkl"))
    args = p.parse_args()
    from spatialos.crowd.area import build as run              # not __main__'s classes: the file is read by other modules

    area = run()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(pickle.dumps(area))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
