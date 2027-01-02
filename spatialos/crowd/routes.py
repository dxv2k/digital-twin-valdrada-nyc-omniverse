"""Shortest walks on a 0.5 m raster of the walkable polygon: one field per destination and variant.

A field gives every cell the next cell on the way to the destination. Paths keep off walls, and crossing a street costs the
wait for its light. The variants see different costs, so that people between the same two places do not walk in one line.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import shapely
from scipy import ndimage, sparse
from scipy.sparse import csgraph

from spatialos.crowd.area import Area
from spatialos.crowd.frame import BOX

CELL = 0.5
CLEAR_M = 0.24                  # a cell is open when its centre is this far from the walls (JuPedSim refuses a body, radius 0.2 m, on a wall)
VARIANTS = 4
WAIT_M = 12.0                   # a crosswalk costs this many extra metres: the mean wait of a 40 s cycle at walking speed
WALL_COST, WALL_M = 1.5, 0.5
NOISE_COST, NOISE_M = 0.8, 6.0


@dataclass
class Grid:
    open: np.ndarray            # (nx, ny) bool
    node: np.ndarray            # (nx, ny) node number, -1 where closed
    at: np.ndarray              # (n, 2) node centres, street frame
    clear: np.ndarray           # (n,) metres to the nearest wall
    crossing: np.ndarray        # (n,) crosswalk number or -1

    def of(self, uv) -> np.ndarray:
        """Node of each point, -1 outside or on a closed cell."""
        i = np.floor((np.asarray(uv, float) - BOX[:2]) / CELL).astype(int)
        ok = (i >= 0).all(-1) & (i < self.open.shape).all(-1)
        i = np.where(ok[..., None], i, 0)
        return np.where(ok, self.node[i[..., 0], i[..., 1]], -1)


def walls(polygon) -> shapely.STRtree:
    """The sides of the polygon and its holes, for exact distances."""
    rings = [np.array(r.coords) for r in shapely.get_parts(shapely.boundary(polygon))]
    return shapely.STRtree(shapely.linestrings(np.concatenate([np.stack([c[:-1], c[1:]], 1) for c in rings])))


def distance(tree: shapely.STRtree, uv: np.ndarray) -> np.ndarray:
    return tree.query_nearest(shapely.points(uv), return_distance=True, all_matches=False)[1]


def raster(area: Area) -> Grid:
    nx, ny = (int(round((BOX[k + 2] - BOX[k]) / CELL)) for k in (0, 1))
    x, y = np.meshgrid(BOX[0] + (np.arange(nx) + 0.5) * CELL, BOX[1] + (np.arange(ny) + 0.5) * CELL, indexing="ij")
    shapely.prepare(area.walkable)
    inside = shapely.contains_xy(area.walkable, x, y)
    clear = ndimage.distance_transform_edt(np.pad(inside, 1, constant_values=True))[1:-1, 1:-1] * CELL   # the edge of the box is no wall
    open_ = inside.copy()                                     # exact distances: a pole is smaller than a cell
    far = distance(walls(area.walkable), np.column_stack([x[open_], y[open_]]))
    clear[open_] = np.minimum(clear[open_], far)
    open_[open_] = far >= CLEAR_M
    label, n = ndimage.label(open_, np.ones((3, 3)))
    open_ = label == 1 + np.argmax(np.bincount(label.ravel())[1:])
    node = np.full(open_.shape, -1)
    node[open_] = np.arange(open_.sum())
    at = np.column_stack([x[open_], y[open_]])
    crossing = np.full(len(at), -1)
    for k, c in enumerate(area.crossings):
        crossing[shapely.contains_xy(c.polygon, *at.T)] = k
    return Grid(open_, node, at, clear[open_], crossing)


def graph(grid: Grid, area: Area, seed: int) -> sparse.csr_matrix:
    rng = np.random.default_rng(seed)
    noise = ndimage.gaussian_filter(rng.standard_normal(grid.open.shape), NOISE_M / CELL)
    noise = np.clip(0.5 + noise / (4 * noise.std()), 0, 1)[grid.open]
    length = np.array([c.length for c in area.crossings] + [np.inf])
    cost = 1 + WALL_COST * np.exp(-(grid.clear - CLEAR_M) / WALL_M) + NOISE_COST * noise + WAIT_M / length[grid.crossing]
    a, b, w = [], [], []
    for dx, dy in ((1, 0), (0, 1), (1, 1), (1, -1)):
        shift = np.full(grid.node.shape, -1)
        ys, yd = (slice(dy, None), slice(None, -dy or None)) if dy >= 0 else (slice(None, dy), slice(-dy, None))
        shift[: grid.node.shape[0] - dx, yd] = grid.node[dx:, ys]
        ok = (grid.node >= 0) & (shift >= 0)
        p, q = grid.node[ok], shift[ok]
        a.append(p); b.append(q); w.append(np.hypot(dx, dy) * CELL * 0.5 * (cost[p] + cost[q]))
    a, b, w = map(np.concatenate, (a, b, w))
    n = len(grid.at)
    return sparse.csr_matrix((np.r_[w, w], (np.r_[a, b], np.r_[b, a])), shape=(n, n))


def fields(grid: Grid, area: Area, goals: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """goals: the nodes of each destination -> next node (V, G, n) int32 (itself at the goal), cost (V, G, n) float32."""
    n = len(grid.at)
    nxt = np.empty((VARIANTS, len(goals), n), np.int32)
    cost = np.empty((VARIANTS, len(goals), n), np.float32)
    for v in range(VARIANTS):
        m = graph(grid, area, seed=v)
        for g, nodes in enumerate(goals):
            d, before, _ = csgraph.dijkstra(m, indices=nodes, return_predecessors=True, min_only=True)
            nxt[v, g] = np.where(before < 0, np.arange(n), before)
            cost[v, g] = d
    return nxt, cost
