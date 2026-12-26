"""Where the fleet lives: warehouses, sub-stations, their pads, and the roofs that get a parcel (DESIGN 10.6).

Everything is read from the city file (`occ`, `top_m`, `pad_ok`) and is the same for the same seed.
"""
from __future__ import annotations

from dataclasses import dataclass
from heapq import heappop, heappush

import numpy as np

from spatialos.grid import Grid

WAREHOUSE, SUBSTATION = 0, 1                 # kind of a station
BIG, DEPARTURE, ARRIVAL = 0, 1, 2            # role of a pad

_LINES = 65536                               # sight lines tested at once: bounds the memory, not the result


@dataclass
class Layout:
    """Row numbers are the ids: station s, pad p, house h. Warehouses come first."""
    kind: np.ndarray                         # (S,) WAREHOUSE or SUBSTATION
    stations: np.ndarray                     # (S, 3) metres
    pads: np.ndarray                         # (P, 3)
    pad_station: np.ndarray                  # (P,)
    pad_role: np.ndarray                     # (P,)
    houses: np.ndarray                       # (H, 3) landing points on roofs
    house_station: np.ndarray                # (H,) the sub-station that serves it


def build_layout(cfg, grid: Grid, static: np.ndarray, planner, rng: np.random.Generator) -> Layout:
    """`planner`: the small class's RoutePlanner, the judge of which roofs can be reached."""
    fleet = cfg["fleet"]
    with np.load(cfg["city"]["static_occupancy"]) as f:
        top_m, pad_ok = f["top_m"], f["pad_ok"]
    layers = static.sum(axis=2)              # buildings have no holes: the number of static layers is the height
    heights = _Heights(grid, layers, planner)

    open_cells = pad_ok & (layers == 0)
    if fleet["station_keep_off"]:            # streets and sidewalks (spatialos/isaac/streets.py)
        with np.load(fleet["station_keep_off"]) as f:
            open_cells &= ~f["street"]
    blocks = _open_blocks(open_cells, fleet["station_block"])
    centres = blocks.mean(axis=1) * (grid.sx, grid.sy) + (0.5 * grid.sx, 0.5 * grid.sy)
    roof_xyz = _roofs(fleet["house"], grid, layers, top_m)
    near, far = float(fleet["house"]["min_m"]), float(fleet["house"]["max_m"])

    sub = _pick_substations(fleet["substations"], blocks, centres, roof_xyz[:, :2], heights, near, far)
    ware = _pick_warehouses(fleet["warehouses"], blocks, centres, sub, layers, grid)
    chosen = ware + sub
    kind = np.array([WAREHOUSE] * len(ware) + [SUBSTATION] * len(sub))

    pads, pad_station, pad_role = [], [], []
    for s, b in enumerate(chosen):
        cells = blocks[b]
        n = len(cells)
        first_big = (n - int(fleet["big_pads"])) // 2
        for i, (ix, iy) in enumerate(cells.tolist()):       # ordered along the block: departures at one end
            pads.append((*grid.center(ix, iy, 0)[:2], 0.0))
            pad_station.append(s)
            pad_role.append(BIG if kind[s] == WAREHOUSE or first_big <= i < first_big + int(fleet["big_pads"])
                            else DEPARTURE if i < first_big else ARRIVAL)
    pads, pad_station, pad_role = np.array(pads), np.array(pad_station), np.array(pad_role)
    stations = np.column_stack([centres[chosen], np.zeros(len(chosen))])

    subs = stations[len(ware):, :2]
    reach = _reach(subs, roof_xyz[:, :2], heights, near, far)
    houses, house_station = _pick_houses(int(fleet["orders"]), roof_xyz, reach, subs, len(ware), pads,
                                         pad_station, pad_role, planner, rng)
    return Layout(kind, stations, pads, pad_station, pad_role, houses, house_station)


def _open_blocks(open_cells: np.ndarray, block) -> np.ndarray:
    """(B, n, 2) cells of the blocks of open cells, either way round, at most one per block-sized tile."""
    a, b = (int(v) for v in block)
    tile = max(a, b)
    found = {}
    for turned, (w, d) in enumerate([(a, b), (b, a)] if a != b else [(a, b)]):
        if w > open_cells.shape[0] or d > open_cells.shape[1]:
            continue
        ok = np.lib.stride_tricks.sliding_window_view(open_cells, (w, d)).all(axis=(2, 3))
        for ix, iy in np.argwhere(ok).tolist():
            found.setdefault((ix // tile, iy // tile), (ix, iy, turned))
    out = []
    for key in sorted(found):
        ix, iy, turned = found[key]
        if turned:                           # the long side runs along y
            out.append([(ix + j, iy + i) for i in range(a) for j in range(b)])
        else:
            out.append([(ix + i, iy + j) for i in range(a) for j in range(b)])
    return np.array(out, dtype=np.int64).reshape(len(out), a * b, 2)


def _roofs(house, grid: Grid, layers: np.ndarray, top_m: np.ndarray) -> np.ndarray:
    """(R, 3) landing points, one for each roof cell that fits: at the voxel boundary above the roof."""
    gap = layers * grid.sz - top_m
    ok = (layers > 0) & (layers < grid.nz) & (top_m > float(house["top_min_m"])) \
        & (top_m <= float(house["top_max_m"])) & (gap >= 0.0) & (gap <= float(house["gap_max_m"]))
    cells = np.argwhere(ok)
    return np.column_stack([(cells + 0.5) * (grid.sx, grid.sy), layers[ok] * grid.sz])


class _Heights:
    """Column-height test of straight lines: a preselection, the route planner has the last word."""

    def __init__(self, grid: Grid, layers: np.ndarray, planner) -> None:
        self.layers, self.size = layers, np.array([grid.sx, grid.sy])
        self.r = planner.r_buf
        self.step = 0.5 * min(grid.sx, grid.sy)
        # A tube in layer L also touches the voxels r_buf below its centre line.
        self.free = max(int((grid.layer_center_z(iz) - self.r) // grid.sz) for iz in planner.layers)

    def clear(self, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        """Is the highest layer of the class free along each line a -> b ((N, 2) metres)?"""
        out = np.empty(len(a), dtype=bool)
        shape = np.array(self.layers.shape) - 1
        for i in range(0, len(a), _LINES):
            p, d = a[i:i + _LINES], b[i:i + _LINES] - a[i:i + _LINES]
            length = np.hypot(d[:, 0], d[:, 1])
            side = np.column_stack([-d[:, 1], d[:, 0]]) / length[:, None] * self.r
            ok = np.ones(len(p), dtype=bool)
            for u in np.linspace(0.0, 1.0, int(length.max() / self.step) + 2):
                for k in (-1.0, 0.0, 1.0):
                    c = np.clip((p + u * d + k * side) // self.size, 0, shape).astype(np.int64)
                    ok &= self.layers[c[:, 0], c[:, 1]] <= self.free
            out[i:i + _LINES] = ok
        return out


def _reach(points: np.ndarray, roofs: np.ndarray, heights: _Heights, near: float, far: float) -> np.ndarray:
    """(points, roofs) bool: at the right distance and in a free straight line."""
    d2 = ((points[:, None, :] - roofs[None, :, :]) ** 2).sum(axis=2)
    out = (d2 >= near * near) & (d2 <= far * far)
    i, j = np.nonzero(out)
    out[i, j] = heights.clear(points[i], roofs[j])
    return out


def _pick_substations(spec, blocks, centres, roofs, heights, near, far) -> list[int]:
    """Greedy: always the block with the most to serve. A roof that n chosen ones reach already counts 1/(n + 1)."""
    n, min_sep = int(spec["n"]), float(spec["min_sep_m"])
    reach = _reach(centres, roofs, heights, near, far).astype(np.float32)
    weight = np.ones(len(roofs), dtype=np.float32)
    allowed = np.ones(len(blocks), dtype=bool)
    chosen: list[int] = []
    while len(chosen) < n:
        if not allowed.any():
            raise ValueError(f"only {len(chosen)} of {n} sub-stations fit {min_sep} m apart")
        b = int(np.argmax(np.where(allowed, reach @ weight, -1.0)))
        chosen.append(b)
        weight = np.where(reach[b] > 0.0, weight / (1.0 + weight), weight)
        allowed &= np.hypot(*(centres - centres[b]).T) >= min_sep
    return chosen


def _pick_warehouses(spec, blocks, centres, sub: list[int], layers: np.ndarray, grid: Grid) -> list[int]:
    """Greedy: the block that shortens the way to the sub-stations most, among the half of the blocks with the
    lowest buildings around them."""
    n, min_sep = int(spec["n"]), float(spec["min_sep_m"])
    reach = int(0.5 * min_sep / min(grid.sx, grid.sy))
    total = np.pad(layers, ((1, 0), (1, 0))).cumsum(axis=0).cumsum(axis=1)
    mid = blocks[:, blocks.shape[1] // 2]
    x0, y0 = np.maximum(mid - reach, 0).T
    x1, y1 = np.minimum(mid + reach + 1, layers.shape).T
    around = (total[x1, y1] - total[x0, y1] - total[x1, y0] + total[x0, y0]) / ((x1 - x0) * (y1 - y0))
    used = {tuple(c) for b in sub for c in blocks[b].tolist()}
    apart = np.array([used.isdisjoint(map(tuple, cells)) for cells in blocks.tolist()])
    if not apart.any():
        raise ValueError("no open block is left for a warehouse")
    allowed = apart & (around <= np.median(around[apart]))
    to_sub = np.hypot(centres[:, None, 0] - centres[None, sub, 0], centres[:, None, 1] - centres[None, sub, 1])
    best = np.full(len(sub), np.inf)
    chosen: list[int] = []
    while len(chosen) < n:
        if not allowed.any():
            raise ValueError(f"only {len(chosen)} of {n} warehouses fit {min_sep} m apart")
        cost = np.minimum(to_sub, best).sum(axis=1)
        b = int(np.argmin(np.where(allowed, cost, np.inf)))
        chosen.append(b)
        best = np.minimum(best, to_sub[b])
        allowed &= np.hypot(*(centres - centres[b]).T) >= min_sep
    return chosen


def _pick_houses(n: int, roofs, reach, subs, n_ware: int, pads, pad_station, pad_role, planner,
                 rng) -> tuple[np.ndarray, np.ndarray]:
    """`n` roofs in random order. A sub-station takes the nearest ones first, and every sub-station gets the same
    distance to fly, not the same number of roofs: what limits them is the air around them, and those with their
    roofs far off to one side get fewer flights through it."""
    if n == 0:
        return np.empty((0, 3)), np.empty(0, dtype=np.int64)
    d = np.hypot(subs[:, None, 0] - roofs[None, :, 0], subs[:, None, 1] - roofs[None, :, 1])
    queues, ends = [], []
    for k in range(len(subs)):
        mine = np.flatnonzero(reach[k])
        queues.append(mine[np.argsort(-d[k, mine], kind="stable")].tolist())      # taken from the back
        here = pad_station == k + n_ware
        ends.append([pads[np.flatnonzero(here & (pad_role == role))].tolist() for role in (DEPARTURE, ARRIVAL)])
    free = [True] * len(roofs)
    taken: list[tuple[int, int]] = []        # (roof, station)
    turns = [(0.0, k) for k in range(len(subs))]       # (metres so far, sub-station)
    while len(taken) < n:
        if not turns:
            raise ValueError(f"only {len(taken)} of {n} houses can be reached")
        metres, k = heappop(turns)
        queue = queues[k]
        while queue:
            roof = queue.pop()
            if free[roof] and _both_ways(planner, *ends[k], roofs[roof].tolist()):
                free[roof] = False
                taken.append((roof, k + n_ware))
                heappush(turns, (metres + float(d[k, roof]), k))
                break
    order = rng.permutation(n)
    roof, station = np.array(taken).T
    return roofs[roof[order]], station[order]


def _both_ways(planner, departures: list, arrivals: list, roof: list) -> bool:
    """A free straight way out from the first pad and back to the last one, the two ends of the station."""
    return planner.plan(departures[0], roof, 0) is not None and planner.plan(roof, arrivals[-1], 0) is not None
