"""USD city -> static_occupancy.npz (spec 3 "Static obstacles", M5). CPU only: pxr from usd-core, no Kit.

    uv run python -m spatialos.isaac.voxelize_usd --scenario nyc_s1k [--jobs 4] [--out file.npz] [--png map.png]

The scenario's `city.usd` section names the stage, the tile prims and the position of the grid's corner; its `grid`
section gives the voxels. Any stage works: `metersPerUnit` and the up axis are read from it, and everything below is in
ENU metres of the stage (x east, y north, z up; for a Y-up stage x = X, y = -Z, z = Y).

Method. Every mesh triangle of the buildings (point instances included) is clipped to the vertical column of each
voxel cell it touches; the highest point left is the column's height, and every voxel from the ground up to that height
is static. The walls and roofs are a hollow shell, so the column is filled below its highest surface: an arch or a
bridge between two buildings closes the space under it as well.

Keys of the file: `occ`, `origin`, `voxel_size` (spec 3; `origin` is the grid corner in ENU metres of the stage), and
  top_m   (NX, NY) height of the highest building surface over the cell, metres above the grid's ground
  land    (NX, NY) the ground under the whole cell is land and inside a tile (not water, not outside the export)
  pad_ok  (NX, NY) cells where a pad may be placed: see `pad_cells`
"""
from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from spatialos.config import grid_of, load_config
from spatialos.grid import Grid

EDGE_M = 1e-3               # a surface that only touches a cell's side does not occupy it
BATCH = 200_000             # (triangle, cell) pairs clipped at once


# ---- geometry -------------------------------------------------------------------------------------------------
def column_tops(tris: np.ndarray, shape: tuple[int, int], cell: tuple[float, float]) -> np.ndarray:
    """tris (N, 3, 3), x y z metres from the grid corner -> (nx, ny) highest z of any triangle over each cell, -inf
    where there is none. Exact: the highest point of a triangle inside a cell is one of its corners inside the cell,
    a cell corner under the triangle, or a point where an edge crosses a side of the cell."""
    nx, ny = shape
    top = np.full(nx * ny, -np.inf)
    if not len(tris):
        return top.reshape(shape)
    size = np.array(cell)
    lo = np.floor((tris[:, :, :2].min(1) + EDGE_M) / size).astype(np.int64)
    hi = np.floor((tris[:, :, :2].max(1) - EDGE_M) / size).astype(np.int64)
    hi = np.maximum(hi, lo)                                      # smaller than EDGE_M: the cell of its low corner
    lo, hi = np.maximum(lo, 0), np.minimum(hi, (nx - 1, ny - 1))
    keep = (lo <= hi).all(1)
    tris, lo, hi = tris[keep], lo[keep], hi[keep]

    one = (lo == hi).all(1)                                      # wholly inside one cell (most of them)
    np.maximum.at(top, lo[one, 0] * ny + lo[one, 1], tris[one, :, 2].max(1))
    tris, lo, hi = tris[~one], lo[~one], hi[~one]
    count = (hi - lo + 1).prod(1)
    start = 0
    while start < len(tris):
        end = max(int(np.searchsorted(np.cumsum(count[start:]), BATCH, "right")), 1) + start
        n = count[start:end]
        tri = np.repeat(np.arange(start, end), n)
        k = np.arange(len(tri)) - np.repeat(np.cumsum(n) - n, n)
        wide = (hi - lo + 1)[tri, 1]
        ix, iy = lo[tri, 0] + k // wide, lo[tri, 1] + k % wide
        np.maximum.at(top, ix * ny + iy, _clipped_top(tris[tri], ix * size[0], iy * size[1], size))
        start = end
    return top.reshape(shape)


def _clipped_top(t: np.ndarray, x0: np.ndarray, y0: np.ndarray, size: np.ndarray) -> np.ndarray:
    """Highest z of triangle t[i] over the open rectangle at (x0[i], y0[i]); -inf where it does not reach in."""
    x0, y0 = x0 + EDGE_M, y0 + EDGE_M
    x1, y1 = x0 + size[0] - 2 * EDGE_M, y0 + size[1] - 2 * EDGE_M
    best = np.full(len(t), -np.inf)

    def offer(ok, z):
        np.maximum(best, np.where(ok, z, -np.inf), out=best)

    x, y, z = t[:, :, 0], t[:, :, 1], t[:, :, 2]
    for i in range(3):
        offer((x[:, i] >= x0) & (x[:, i] <= x1) & (y[:, i] >= y0) & (y[:, i] <= y1), z[:, i])
        j = (i + 1) % 3
        dx, dy, dz = x[:, j] - x[:, i], y[:, j] - y[:, i], z[:, j] - z[:, i]
        with np.errstate(divide="ignore", invalid="ignore"):
            for side in (x0, x1):
                u = (side - x[:, i]) / dx
                at = y[:, i] + u * dy
                offer((u >= 0) & (u <= 1) & (at >= y0) & (at <= y1), z[:, i] + u * dz)
            for side in (y0, y1):
                u = (side - y[:, i]) / dy
                at = x[:, i] + u * dx
                offer((u >= 0) & (u <= 1) & (at >= x0) & (at <= x1), z[:, i] + u * dz)
    ax, ay, az = x[:, 1] - x[:, 0], y[:, 1] - y[:, 0], z[:, 1] - z[:, 0]
    bx, by, bz = x[:, 2] - x[:, 0], y[:, 2] - y[:, 0], z[:, 2] - z[:, 0]
    det = ax * by - ay * bx
    flat = np.abs(det) > 1e-9                                    # a vertical wall covers no cell corner
    det = np.where(flat, det, 1.0)
    for cx in (x0, x1):
        for cy in (y0, y1):
            px, py = cx - x[:, 0], cy - y[:, 0]
            u, v = (px * by - py * bx) / det, (ax * py - ay * px) / det
            offer(flat & (u >= 0) & (v >= 0) & (u + v <= 1), z[:, 0] + u * az + v * bz)
    return best


# ---- reading USD ----------------------------------------------------------------------------------------------
def enu(points: np.ndarray, meters_per_unit: float, up: str) -> np.ndarray:
    """Stage points (..., 3) -> ENU metres."""
    p = np.asarray(points, dtype=np.float64) * meters_per_unit
    return p if up == "Z" else np.stack([p[..., 0], -p[..., 2], p[..., 1]], axis=-1)


def _transform(points: np.ndarray, matrix) -> np.ndarray:
    m = np.array(matrix, dtype=np.float64)                       # row vectors: p' = p M
    return points @ m[:3, :3] + m[3, :3]


def mesh_triangles(mesh) -> np.ndarray:
    """(N, 3, 3) triangles of a UsdGeom.Mesh in its own frame; polygons are split into fans."""
    pts = np.array(mesh.GetPointsAttr().Get() or [], dtype=np.float64).reshape(-1, 3)
    counts = np.array(mesh.GetFaceVertexCountsAttr().Get() or [], dtype=np.int64)
    idx = np.array(mesh.GetFaceVertexIndicesAttr().Get() or [], dtype=np.int64)
    if not len(counts):
        return np.empty((0, 3, 3))
    if (counts == 3).all():
        return pts[idx.reshape(-1, 3)]
    first = np.cumsum(counts) - counts
    n = np.maximum(counts - 2, 0)
    base = np.repeat(first, n)
    k = np.arange(len(base)) - np.repeat(np.cumsum(n) - n, n)
    return pts[np.stack([idx[base], idx[base + k + 1], idx[base + k + 2]], axis=1)]


def triangles_under(root, include: list[str]) -> np.ndarray:
    """World-space stage-unit triangles of every mesh and point instance below `root` whose path contains one of
    `include`. Prototypes are drawn through their instancers only."""
    from pxr import Usd, UsdGeom

    xf = UsdGeom.XformCache(Usd.TimeCode.Default())
    wanted = lambda path: any(s in path for s in include)
    out = []
    it = iter(Usd.PrimRange(root, Usd.TraverseInstanceProxies()))
    for prim in it:
        if prim.IsA(UsdGeom.PointInstancer):
            it.PruneChildren()
            if wanted(prim.GetPath().pathString):
                out += _instances(UsdGeom.PointInstancer(prim), xf)
        elif prim.IsA(UsdGeom.Mesh) and wanted(prim.GetPath().pathString):
            out.append(_transform(mesh_triangles(UsdGeom.Mesh(prim)), xf.GetLocalToWorldTransform(prim)))
    return np.concatenate(out) if out else np.empty((0, 3, 3))


def _instances(pi, xf) -> list[np.ndarray]:
    from pxr import Usd, UsdGeom

    stage = pi.GetPrim().GetStage()
    index = np.array(pi.GetProtoIndicesAttr().Get() or [], dtype=np.int64)
    if not len(index):
        return []
    # prototype root transform included: the same prim-to-instancer matrix the renderer uses
    mats = np.array(pi.ComputeInstanceTransformsAtTime(Usd.TimeCode.Default(), Usd.TimeCode.Default()))
    to_world = np.array(xf.GetLocalToWorldTransform(pi.GetPrim()))
    out = []
    for p, path in enumerate(pi.GetPrototypesRel().GetForwardedTargets()):
        rows = np.nonzero(index == p)[0]
        proto = stage.GetPrimAtPath(path)
        if not len(rows) or not proto:
            continue
        inverse = np.linalg.inv(np.array(xf.GetLocalToWorldTransform(proto)))
        parts = [_transform(mesh_triangles(UsdGeom.Mesh(q)), np.array(xf.GetLocalToWorldTransform(q)) @ inverse)
                 for q in Usd.PrimRange(proto) if q.IsA(UsdGeom.Mesh)]
        if not parts:
            continue
        tris = np.concatenate(parts)
        for r in rows:
            out.append(_transform(tris, mats[r] @ to_world))
    return out


def instance_positions(root, include: list[str]) -> np.ndarray:
    """(N, 3) world positions of every point instance below `root` whose instancer's path contains one of `include`."""
    from pxr import Usd, UsdGeom

    xf = UsdGeom.XformCache(Usd.TimeCode.Default())
    out = [np.empty((0, 3))]
    for prim in Usd.PrimRange(root):
        if prim.IsA(UsdGeom.PointInstancer) and any(s in prim.GetPath().pathString for s in include):
            pos = np.array(UsdGeom.PointInstancer(prim).GetPositionsAttr().Get() or [], dtype=np.float64).reshape(-1, 3)
            out.append(_transform(pos, xf.GetLocalToWorldTransform(prim)))
    return np.concatenate(out)


# ---- one tile (worker) ----------------------------------------------------------------------------------------
def _tile(job) -> dict:
    """Column heights, water and trees of one tile prim, in grid coordinates."""
    from pxr import Usd, UsdGeom

    path, prim_path, usd, grid_cfg = job
    grid = Grid.from_cfg(grid_cfg)
    stage = Usd.Stage.OpenMasked(path, Usd.StagePopulationMask([prim_path]))
    root = stage.GetPrimAtPath(prim_path)
    mpu, up = UsdGeom.GetStageMetersPerUnit(stage), UsdGeom.GetStageUpAxis(stage)
    corner = np.array(usd["origin_m"], dtype=np.float64)
    local = lambda p: enu(p, mpu, up) - corner

    tris = local(triangles_under(root, usd["buildings"]))
    top = column_tops(tris, (grid.nx, grid.ny), (grid.sx, grid.sy))
    cells = np.argwhere(np.isfinite(top))
    ground = local(triangles_under(root, usd["terrain"]))
    # cells that touch terrain at all, and those that touch water: its lowest point is under the shore line
    some = np.isfinite(column_tops(ground, (grid.nx, grid.ny), (grid.sx, grid.sy)))
    wet = np.isfinite(column_tops(ground[ground[:, :, 2].min(1) < float(usd["water_below_m"])],
                                  (grid.nx, grid.ny), (grid.sx, grid.sy)))
    return {
        "tile": prim_path, "triangles": len(tris), "cells": cells, "top": top[tuple(cells.T)],
        "ground": np.argwhere(some), "wet": np.argwhere(wet),
        "trees": local(instance_positions(root, usd["trees"]))[:, :2],
    }


def tiles_of(path: str, usd, grid: Grid) -> list[str]:
    """The tile prims (children of `usd.tiles`) whose square comes within `tile_margin_m` of the grid."""
    from pxr import Usd, UsdGeom

    stage = Usd.Stage.Open(path, Usd.Stage.LoadNone)
    mpu, up = UsdGeom.GetStageMetersPerUnit(stage), UsdGeom.GetStageUpAxis(stage)
    size, margin = float(usd["tile_size_m"]), float(usd["tile_margin_m"])
    x0, y0 = usd["origin_m"][:2]
    x1, y1 = x0 + grid.size_m[0], y0 + grid.size_m[1]
    out = []
    for prim in stage.GetPrimAtPath(usd["tiles"]).GetAllChildren():
        at = UsdGeom.Xformable(prim).GetLocalTransformation().ExtractTranslation()
        corners = enu(np.array([at, at + type(at)(size / mpu, 0, size / mpu)] if up == "Y" else
                               [at, at + type(at)(size / mpu, size / mpu, 0)]), mpu, up)
        (ax, ay), (bx, by) = corners[:, :2].min(0), corners[:, :2].max(0)
        if ax < x1 + margin and bx > x0 - margin and ay < y1 + margin and by > y0 - margin:
            out.append(prim.GetPath().pathString)
    return out


# ---- the grid -------------------------------------------------------------------------------------------------
def pad_cells(top: np.ndarray, land: np.ndarray, trees: np.ndarray, grid: Grid, clear_m: float) -> np.ndarray:
    """Where a pad may be: open ground. The cell is land inside the export, no building is over any part of it, and no
    tree stands within `clear_m` of its centre. Rooftops are not used: the kernel and the world of the PoC know a
    drone as landed only in the ground layer (DESIGN K3, W2)."""
    ok = land & ~np.isfinite(top)
    ix, iy = np.floor(trees / (grid.sx, grid.sy)).astype(np.int64).T
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            i, j = ix + di, iy + dj
            near = np.hypot((i + 0.5) * grid.sx - trees[:, 0], (j + 0.5) * grid.sy - trees[:, 1]) < clear_m
            near &= (i >= 0) & (i < grid.nx) & (j >= 0) & (j < grid.ny)
            ok[i[near], j[near]] = False
    return ok


def voxelize(cfg, jobs: int = 4, log=print) -> dict:
    """The arrays of the output file for a scenario config with a `city.usd` section."""
    grid, usd = grid_of(cfg), json.loads(json.dumps(cfg["city"]["usd"]))
    path = str(Path(usd["stage"]).resolve())
    tiles = tiles_of(path, usd, grid)
    log(f"{len(tiles)} tiles of {path}")
    grid_cfg = json.loads(json.dumps(cfg["grid"]))
    top = np.full((grid.nx, grid.ny), -np.inf)
    ground, wet = np.zeros(top.shape, bool), np.zeros(top.shape, bool)
    trees, triangles = [np.empty((0, 2))], 0
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for r in pool.map(_tile, [(path, t, usd, grid_cfg) for t in tiles]):
            at = tuple(r["cells"].T)
            top[at] = np.maximum(top[at], r["top"])
            ground[tuple(r["ground"].T)] = True
            wet[tuple(r["wet"].T)] = True
            trees.append(r["trees"])
            triangles += r["triangles"]
    land = ground & ~wet
    layers = np.where(np.isfinite(top), np.clip(np.ceil((top - EDGE_M) / grid.sz), 1, grid.nz), 0)
    occ = np.arange(grid.nz) < layers[:, :, None]
    log(f"{triangles:,} building triangles, {np.count_nonzero(occ):,} static voxels")
    return {
        "occ": occ, "origin": np.array(usd["origin_m"], dtype=np.float64),
        "voxel_size": np.array(grid.voxel_size, dtype=np.float64),
        "top_m": np.where(np.isfinite(top), top, 0.0).astype(np.float32), "land": land,
        "pad_ok": pad_cells(top, land, np.concatenate(trees), grid, float(usd["pad_tree_clear_m"])),
    }


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m spatialos.isaac.voxelize_usd", description=__doc__.partition("\n")[0])
    p.add_argument("--scenario", required=True, help="scenario with a city.usd section")
    p.add_argument("--out", type=Path, help="default: the scenario's city.static_occupancy")
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--set", nargs="+", action="extend", default=[], metavar="A.B=C", help="config overrides")
    args = p.parse_args(argv)
    cfg = load_config(args.scenario, args.set)
    out = args.out or Path(cfg["city"]["static_occupancy"])
    data = voxelize(cfg, args.jobs)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, **data)
    occ = data["occ"]
    print(json.dumps({
        "file": str(out), "bytes": out.stat().st_size, "shape": occ.shape, "origin": data["origin"].tolist(),
        "static_voxels": int(occ.sum()), "static_share": round(float(occ.mean()), 4),
        "ground_cover": round(float(occ[:, :, 0].mean()), 4), "highest_m": round(float(data["top_m"].max()), 1),
        "land_share": round(float(data["land"].mean()), 4), "pad_cells": int(data["pad_ok"].sum()),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
