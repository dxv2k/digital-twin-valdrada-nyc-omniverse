"""Which homes of a run have a roof under their landing place.

    uv run --with usd-core python -m tools.demo_video.roofs          # writes out/film/roofs.npy

A home of the kernel is the middle of a 20 m cell whose highest point is a roof; the roof itself need not reach the
middle. The film draws a landing table only where the roof is under three of its four legs, and shows a delivery close up
only where it is under all four. The file has one row per home: x, y and the height of the roof under each leg (grid
metres, NaN: nothing there).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from spatialos.config import load_config
from spatialos.isaac.voxelize_usd import _transform, enu, mesh_triangles

LEG_M = 1.2


def roof_heights(houses: np.ndarray, usd) -> np.ndarray:
    from pxr import Usd, UsdGeom

    legs = houses[:, None, :2] + LEG_M * np.array([(-1, -1), (-1, 1), (1, -1), (1, 1)], float)
    height = np.full(legs.shape[:2], -np.inf)
    origin = np.array(usd["origin_m"], float)
    stage = Usd.Stage.Open(str(usd["stage"]), Usd.Stage.LoadNone)
    unit, up, side = UsdGeom.GetStageMetersPerUnit(stage), UsdGeom.GetStageUpAxis(stage), float(usd["tile_size_m"])
    for tile in stage.GetPrimAtPath(usd["tiles"]).GetAllChildren():
        at = enu(np.array(UsdGeom.Xformable(tile).GetLocalTransformation().ExtractTranslation()), unit, up)[:2] - origin[:2]
        near = np.nonzero(((houses[:, :2] > at - (40.0, side + 40.0)) & (houses[:, :2] < at + (side + 40.0, 40.0))).all(axis=1))[0]
        if not len(near):
            continue
        tile.Load()
        for prim in Usd.PrimRange(tile):
            if not prim.IsA(UsdGeom.Mesh) or "/Buildings/" not in str(prim.GetPath()):
                continue
            world = _transform(mesh_triangles(UsdGeom.Mesh(prim)), UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(0))
            tri = enu(world, unit, up) - origin
            lo, hi = tri[..., :2].min(axis=1), tri[..., :2].max(axis=1)
            a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
            area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
            flat = np.abs(area) > 1e-4
            for h in near[((houses[near, :2] > lo.min(axis=0) - LEG_M) & (houses[near, :2] < hi.max(axis=0) + LEG_M)).all(axis=1)]:
                for k, p in enumerate(legs[h]):
                    i = np.nonzero(flat & (lo <= p).all(axis=1) & (hi >= p).all(axis=1))[0]
                    if not len(i):
                        continue
                    v = ((p[0] - a[i, 0]) * (c[i, 1] - a[i, 1]) - (p[1] - a[i, 1]) * (c[i, 0] - a[i, 0])) / area[i]
                    w = ((b[i, 0] - a[i, 0]) * (p[1] - a[i, 1]) - (b[i, 1] - a[i, 1]) * (p[0] - a[i, 0])) / area[i]
                    inside = (v >= 0) & (w >= 0) & (v + w <= 1)
                    if inside.any():
                        z = a[i, 2] + v * (b[i, 2] - a[i, 2]) + w * (c[i, 2] - a[i, 2])
                        height[h, k] = max(height[h, k], float(z[inside].max()))
        tile.Unload()
    height[~np.isfinite(height)] = np.nan
    return height


def legs_on_roof(houses: np.ndarray, path: Path) -> np.ndarray:
    """(homes,) int: how many of the four legs of the home's landing table stand on its roof (they are 3.2 m long)."""
    roof = {(x, y): h for x, y, *h in np.load(path).tolist()}
    under = houses[:, 2:3] - np.array([roof[(float(x), float(y))] for x, y in houses[:, :2]])
    return ((under > 0.6) & (under < 3.2)).sum(axis=1)


def main() -> int:
    from tools.demo_video.film import OUT, RUNS
    from tools.demo_video.fleet_data import FleetTrace
    from tools.demo_video.film_check import RUNS as names

    homes = np.unique(np.concatenate([FleetTrace(RUNS / n).houses[:, :3] for n in names]).astype(float), axis=0)
    legs = roof_heights(homes, load_config(RUNS / "delivery" / "config.yaml")["city"]["usd"])
    np.save(OUT / "roofs.npy", np.column_stack([homes[:, :2], legs]))
    print(f"{np.isfinite(legs).all(axis=1).mean():.0%} of {len(legs)} homes have a building under all four legs of a table")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
