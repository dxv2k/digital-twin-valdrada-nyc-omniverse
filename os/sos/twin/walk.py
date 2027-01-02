"""How trips become what a sensor sees: a linear model of walking on the routes of `spatialos.crowd`.

A trip (origin gate -> destination gate) passes count lines, and spends seconds on cells of 2 m while it heads in one of 8
directions. Both are linear in the number of trips per hour, so every quantity of the crowd is `row @ trips`:

    people per hour over line l        passes[:, l] @ trips
    people in a region (mean)          (dwell @ region) @ trips / 3600
    attention, seconds per hour        (dwell @ score of each (cell, heading)) @ trips

Waiting at a red light is included as its mean, at the kerb. Coordinates: street frame of `spatialos.crowd.frame`, metres.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
from scipy import sparse
from scipy.sparse import csgraph

from sim.sim.signals import CYCLE, walk_time_left
from spatialos.crowd.demand import VISITORS, Gates, count_lines, fit, gates, gravity, passes
from spatialos.crowd.frame import BOX, DAILY
from spatialos.crowd.fundamental import FREE_SPEED
from spatialos.crowd.routes import VARIANTS, Grid, graph, raster

CELL_M = 2.0
SHAPE = (int((BOX[2] - BOX[0]) / CELL_M), int((BOX[3] - BOX[1]) / CELL_M))
HEADINGS = 8
OTHER_ROUTES, OTHER_ROUTES_SEED = 24, 500
SPEED = 1.24                    # m/s, mean walking speed in the PoC's JuPedSim run (docs/spatialos/crowd.md, run1.json)


def cell_of(uv) -> np.ndarray:
    """(N, 2) street frame -> flat number of the 2 m cell, clipped to the area."""
    i = np.clip(((np.asarray(uv, float)[..., :2] - BOX[:2]) / CELL_M).astype(int), 0, np.array(SHAPE) - 1)
    return i[..., 0] * SHAPE[1] + i[..., 1]


def centre(cell) -> np.ndarray:
    return (np.column_stack(np.divmod(np.asarray(cell), SHAPE[1])) + 0.5) * CELL_M + BOX[:2]


def route_fields(grid: Grid, area, goals, first_seed: int = 0) -> np.ndarray:
    """`spatialos.crowd.routes.fields` with other route preferences: (V, G, n) next node towards each gate."""
    n = len(grid.at)
    nxt = np.empty((VARIANTS, len(goals), n), np.int32)
    for v in range(VARIANTS):
        m = graph(grid, area, seed=first_seed + v)
        for g, nodes in enumerate(goals):
            before = csgraph.dijkstra(m, indices=nodes, return_predecessors=True, min_only=True)[1]
            nxt[v, g] = np.where(before < 0, np.arange(n), before)
    return nxt


def mean_wait(length: np.ndarray, ew: np.ndarray) -> np.ndarray:
    """Mean seconds at the kerb of each crosswalk for somebody who comes at any time of the signal cycle."""
    t = np.arange(0, CYCLE, 0.25)
    out = np.zeros(len(length))
    for k, axis in enumerate(ew):
        if axis < 0:
            continue
        need = min(length[k] / FREE_SPEED - 2.0, 14.0)        # the rule of spatialos.crowd.sim
        go = np.array([walk_time_left(s, bool(axis)) >= need for s in t])
        start = np.flatnonzero(go)
        ahead = np.array([((start - i) % len(t)).min() for i in range(len(t))])
        out[k] = ahead.mean() * 0.25
    return out


@dataclass
class WalkModel:
    pairs: np.ndarray           # (K, 2) origin gate, destination gate
    prior: np.ndarray           # (K,) trips per hour before any count, `even_prior`
    passes: np.ndarray          # (K, L) passes of each count line per trip
    dwell: sparse.csr_matrix    # (K, cells * 8) seconds per trip
    lines: np.ndarray           # (L, 2, 2)
    walkable: np.ndarray        # (cells,) m2 of open ground in each cell
    gates: int
    other_cells: np.ndarray     # (R, cells) people on each cell with the prior trips on other routes, `other_routes`
    other_lines: np.ndarray     # (R, L) the same for the flow over the lines

    def presence(self, mask: np.ndarray) -> np.ndarray:
        """(K,) mean number of people on the cells (weights 0..1) per trip per hour."""
        return np.asarray(self.dwell @ np.repeat(mask, HEADINGS).astype(np.float32)).ravel() / 3600.0

    def see(self, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """What a camera over these cells counts: `presence`, and (R,) how many times as many people on other routes."""
        row = self.presence(mask).astype(np.float32)
        return row, (self.other_cells @ mask + 1e-9) / (self.prior @ row + 1e-9)

    def busier(self, times: float) -> "WalkModel":
        """The same town at an hour with `times` the people."""
        return self if times == 1 else replace(self, prior=self.prior * times, other_cells=self.other_cells * np.float32(times), other_lines=self.other_lines * times)


def _walk(grid: Grid, area, g: Gates, nxt: np.ndarray, pairs: np.ndarray):
    """Walks all pairs along one field of routes (G, n), one raster step at a time; yields (pair, cell, heading, seconds)."""
    wait = mean_wait(np.array([c.length for c in area.crossings]), np.array([-1 if c.ew is None else int(c.ew) for c in area.crossings]))
    cell = cell_of(grid.at)
    k, here, goal = np.arange(len(pairs)), np.array([ids[len(ids) // 2] for ids in g.nodes])[pairs[:, 0]], pairs[:, 1]
    while True:
        to = nxt[goal, here]
        move = to != here
        if not move.any():
            return
        k, here, goal, to = k[move], here[move], goal[move], to[move]
        step = grid.at[to] - grid.at[here]
        heading = np.rint(np.arctan2(step[:, 1], step[:, 0]) / (np.pi / 4)).astype(int) % HEADINGS
        enters = (grid.crossing[here] < 0) & (grid.crossing[to] >= 0)
        yield k, cell[here], heading, np.hypot(*step.T) / SPEED + np.where(enters, wait[grid.crossing[to]], 0.0)
        here = to


def trace(grid: Grid, area, g: Gates, nxt: np.ndarray, pairs: np.ndarray) -> sparse.csr_matrix:
    """Seconds per trip on every (cell, heading): the K pairs walked along their routes, mean of the variants."""
    shape = (len(pairs), SHAPE[0] * SHAPE[1] * HEADINGS)
    total = sparse.csr_matrix(shape, dtype=np.float32)
    for v in range(len(nxt)):
        k, cell, heading, sec = map(np.concatenate, zip(*_walk(grid, area, g, nxt[v], pairs)))
        total += sparse.coo_matrix(((sec / len(nxt)).astype(np.float32), (k.astype(np.int32), (cell * HEADINGS + heading).astype(np.int32))), shape=shape).tocsr()
    return total


def other_routes(grid: Grid, area, g: Gates, pairs: np.ndarray, trips: np.ndarray, lines: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    """What the same trips look like if people prefer other ways, n times (a multiple of 4): (people on every cell (n, cells), people per hour
    over every line (n, L)). Shows which sensors err together when the routes of the model are wrong."""
    cells, flow = np.zeros((n, SHAPE[0] * SHAPE[1]), np.float32), np.zeros((n, len(lines)))
    for first in range(0, n, VARIANTS):
        nxt = route_fields(grid, area, g.nodes, OTHER_ROUTES_SEED + first)
        flow[first : first + VARIANTS] = np.tensordot(passes(grid, g, nxt, lines)[0][:, pairs[:, 0], pairs[:, 1]], trips, (1, 0))
        for v in range(VARIANTS):
            for k, cell, _, sec in _walk(grid, area, g, nxt[v], pairs):
                cells[first + v] += np.bincount(cell, trips[k] * sec / 3600, cells.shape[1])
    return cells, flow


def even_prior(near: np.ndarray, passes: np.ndarray) -> np.ndarray:
    """Trips per hour when nothing is counted: closest (in relative entropy) to the gravity trips `near` such that no
    count line is busier than another. Gravity alone claims to know which places are busy, and is wrong: on the 17
    published counts of Times Square it misses by more than the plain average does (docs/spatialos/crowd.md)."""
    flow = (passes.T @ near).mean()
    return fit(near.astype(float), np.column_stack([passes, np.ones(len(near))]).astype(float), np.r_[np.full(passes.shape[1], flow), near.sum()], sigma=0.1)


def build(area) -> WalkModel:
    """The model the twin believes: route preferences 0 to 3, no counts. Takes about 6 minutes."""
    grid = raster(area)
    g = gates(grid, area.subways)
    lines = count_lines(area.walkable)
    nxt = route_fields(grid, area, g.nodes)
    use, length = passes(grid, g, nxt, lines)
    use, length = use.mean(0), length.mean(0)
    prior = gravity(g, length, use, DAILY)                    # only the shape of `prior` is kept: the counts cancel below
    keep = (prior > 0) & (use.sum(-1) >= 0.5)
    pairs = np.argwhere(keep)
    use = use[keep].astype(np.float32)
    trips = even_prior(prior[keep] / prior[keep].sum() * VISITORS / 24, use)
    return WalkModel(pairs, trips, use, trace(grid, area, g, nxt, pairs), lines, np.bincount(cell_of(grid.at), minlength=SHAPE[0] * SHAPE[1]) * 0.25,
                     len(g.nodes), *other_routes(grid, area, g, pairs, trips, lines, OTHER_ROUTES))
