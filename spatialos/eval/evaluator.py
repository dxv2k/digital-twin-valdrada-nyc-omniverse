"""The evaluator (spec 9.6, DESIGN.md §8): separation and collision episodes from ground truth, flight
records from the actors, and the reduction of a finished run to `metrics.json`.

It is fed arrays and event records only; the kernel never sees it.
"""
from __future__ import annotations

import numpy as np

from spatialos.eval import metrics
from spatialos.grid import Grid
from spatialos.world.base import Floor

# Neighbour columns (dx, dy) searched besides a point's own column: half of the eight, so that each
# unordered pair of cells is visited once.
_HALF_COLUMNS = ((0, 1), (1, -1), (1, 0), (1, 1))
_NO_KEYS = np.empty(0, dtype=np.int64)


def close_pairs(pos: np.ndarray, d_h: float, d_v: float, collision: float):
    """All pairs of points closer than the separation thresholds, by spatial hash.

    Returns `((i, j), (k, l))`, index arrays into `pos`: intrusions (horizontal distance < `d_h` and
    vertical < `d_v`) and collisions (3D distance < `collision`), each unordered pair once.
    """
    n = len(pos)
    if n < 2:
        return (_NO_KEYS, _NO_KEYS), (_NO_KEYS, _NO_KEYS)
    # Cells are at least as large as either threshold, so a close pair sits in adjacent cells.
    cell = np.array((max(d_h, collision), max(d_h, collision), max(d_v, collision)))
    c = np.floor(pos / cell).astype(np.int64)
    c -= c.min(axis=0) - 1                      # one empty cell of margin: neighbour keys never wrap
    _, ny, nz = (c.max(axis=0) + 2).tolist()
    keys = (c[:, 0] * ny + c[:, 1]) * nz + c[:, 2]
    order = np.argsort(keys)
    keys = keys[order]
    index = np.arange(n)

    left, right = [], []

    def add(lo: np.ndarray, hi: np.ndarray) -> None:
        """Pairs each sorted point i with the sorted points lo[i] .. hi[i] - 1."""
        count = hi - lo
        hits = np.nonzero(count)[0]
        if not hits.size:
            return
        count = count[hits]
        total = int(count.sum())
        left.append(np.repeat(hits, count))
        right.append(np.arange(total) + np.repeat(lo[hits] - (np.cumsum(count) - count), count))

    # own column: the later points of the same cell, and the cell above
    add(index + 1, np.searchsorted(keys, keys + 1, side="right"))
    for dx, dy in _HALF_COLUMNS:                # three cells in z are one contiguous key range
        base = keys + (dx * ny + dy) * nz
        add(np.searchsorted(keys, base - 1, side="left"), np.searchsorted(keys, base + 1, side="right"))

    if not left:
        return (_NO_KEYS, _NO_KEYS), (_NO_KEYS, _NO_KEYS)
    i = order[np.concatenate(left)]
    j = order[np.concatenate(right)]
    d = pos[i] - pos[j]
    h2 = d[:, 0] * d[:, 0] + d[:, 1] * d[:, 1]
    intr = (h2 < d_h * d_h) & (np.abs(d[:, 2]) < d_v)
    coll = h2 + d[:, 2] * d[:, 2] < collision * collision
    return (i[intr], j[intr]), (i[coll], j[coll])


def _pair_keys(ids: np.ndarray, pairs) -> np.ndarray:
    """Sorted int64 key `low_id << 32 | high_id` per pair (ids lie in [0, 2**31))."""
    i, j = pairs
    if not i.size:
        return _NO_KEYS
    a, b = ids[i], ids[j]
    keys = (np.minimum(a, b) << 32) | np.maximum(a, b)
    keys.sort()
    return keys


def _new_in(current: np.ndarray, previous: np.ndarray) -> np.ndarray:
    """Members of `current` absent from `previous` (both sorted and unique): the episodes starting now."""
    if not current.size or not previous.size:
        return current
    at = np.minimum(np.searchsorted(previous, current), previous.size - 1)
    return current[previous[at] != current]


class _Flight:
    __slots__ = ("spawn", "unimpeded", "depart", "arrive", "end", "code", "reason", "layer")

    def __init__(self):
        for name in self.__slots__:
            setattr(self, name, None)


class Evaluator:
    def __init__(self, cfg, grid: Grid, static: np.ndarray):
        sep = cfg["separation"]
        self._d_h = float(sep["d_h_m"])
        self._d_v = float(sep["d_v_m"])
        self._collision = float(sep["collision_m"])
        self._ground = float(sep["ground_exclusion_m"])
        self._tick_s = float(cfg["time"]["tick_s"])
        self._dt = self._tick_s / int(cfg["time"]["substeps"])
        self._t_start = float(cfg["scenario"]["warmup_s"])
        self._t_end = self._t_start + float(cfg["scenario"]["measure_s"])
        self._step_start = round(self._t_start / self._dt)   # the window as substep numbers
        self._step_end = round(self._t_end / self._dt)

        self._grid = grid
        self._static = np.ascontiguousarray(static, dtype=bool).reshape(-1)
        self._floor: Floor | None = None

        self._rogues: set[int] = set()
        self._rogue_ids = _NO_KEYS
        self._flights: dict[int, _Flight] = {}

        # pairs / drones inside at the previous sample: the open episodes
        self._in_intrusion = _NO_KEYS
        self._in_collision = _NO_KEYS
        self._in_static = _NO_KEYS

        self._intrusions = self._intrusions_rogue = 0
        self._collisions_pair = self._collisions_static = self._collisions_rogue = 0
        self.static_hits: list[int] = []     # the drone of every collision with a building
        self._samples = 0            # measured samples
        self._airborne_sum = 0       # non-rogue drone-samples in the window
        self._airborne_peak = 0
        self._airborne_last = 0

    # ---- ground truth ---------------------------------------------------------------------------------
    def mark_rogue(self, drone_id) -> None:
        self._rogues.add(int(drone_id))
        self._rogue_ids = np.array(sorted(self._rogues), dtype=np.int64)

    def set_landing(self, positions) -> None:
        """(P, 3) places to land on: in their columns "airborne" is measured from their z (E6)."""
        self._floor = Floor(self._grid, positions)

    def sample(self, t_s: float, ids, positions, velocities) -> None:
        """One substep of ground truth. Keeps no reference to the arrays."""
        height = positions[:, 2]
        if self._floor is not None:
            height = height - self._floor.under(positions)
        up = height >= self._ground
        ids = np.asarray(ids, dtype=np.int64)
        # under the surface of a roof is inside the building, however low over that floor
        solid = up if self._floor is None else up | (height < 0.0)
        solid_ids, solid_pos = ids[solid], positions[solid]
        ids, pos = ids[up], positions[up]
        airborne = len(ids)
        if self._rogues:                        # rogues fly through buildings and are not counted
            own = ~np.isin(solid_ids, self._rogue_ids)
            solid_ids, solid_pos = solid_ids[own], solid_pos[own]
            airborne -= int(np.count_nonzero(np.isin(ids, self._rogue_ids)))
        self._airborne_last = airborne

        intr, coll = close_pairs(pos, self._d_h, self._d_v, self._collision)
        intr_keys = _pair_keys(ids, intr)
        coll_keys = _pair_keys(ids, coll)
        inside = self._static_ids(solid_ids, solid_pos)

        step = round(t_s / self._dt)
        if self._step_start <= step < self._step_end:
            self._samples += 1
            self._airborne_sum += airborne
            if airborne > self._airborne_peak:
                self._airborne_peak = airborne
            new_intr = _new_in(intr_keys, self._in_intrusion)
            new_coll = _new_in(coll_keys, self._in_collision)
            new_static = _new_in(inside, self._in_static)
            self._intrusions += new_intr.size
            self._collisions_pair += new_coll.size
            self._collisions_static += new_static.size
            self.static_hits += new_static.tolist()
            if self._rogues:
                self._intrusions_rogue += self._rogue_pairs(new_intr)
                self._collisions_rogue += self._rogue_pairs(new_coll)

        self._in_intrusion = intr_keys
        self._in_collision = coll_keys
        self._in_static = inside

    def _static_ids(self, ids: np.ndarray, pos: np.ndarray) -> np.ndarray:
        """Sorted ids of the drones inside a static voxel. Outside the world nothing is static."""
        if not ids.size:
            return _NO_KEYS
        grid = self._grid
        idx = grid.voxels_of(pos)
        inside = grid.in_bounds_mask(idx)
        hit = self._static[grid.vids(idx[inside])]
        out = ids[inside][hit]
        out.sort()
        return out

    def _rogue_pairs(self, keys: np.ndarray) -> int:
        if not keys.size:
            return 0
        rogue = np.isin(keys >> 32, self._rogue_ids) | np.isin(keys & 0xFFFFFFFF, self._rogue_ids)
        return int(np.count_nonzero(rogue))

    def airborne_count(self) -> int:
        """Non-rogue drones above the ground exclusion height at the last sample."""
        return self._airborne_last

    # ---- recorder interface (DESIGN.md §7), times in seconds -------------------------------------------
    def _flight(self, fid) -> _Flight:
        f = self._flights.get(fid)
        if f is None:
            f = self._flights[fid] = _Flight()
        return f

    def flight_spawned(self, fid, t, unimpeded_s) -> None:
        f = self._flight(fid)
        f.spawn = float(t)
        f.unimpeded = float(unimpeded_s)

    def flight_departed(self, fid, t) -> None:
        self._flight(fid).depart = float(t)

    def flight_arrived(self, fid, t) -> None:
        self._flight(fid).arrive = float(t)

    def flight_ended(self, fid, t, code, reason: str) -> None:
        f = self._flight(fid)
        f.end = float(t)
        f.code = int(code)
        f.reason = str(reason)

    def flight_layer(self, fid, iz) -> None:
        self._flight(fid).layer = int(iz)

    # ---- end of run ------------------------------------------------------------------------------------
    def finalize(self, events_path_or_records, timeline_rows, decision_times, wall: dict) -> dict:
        """`{"metrics": ..., "wall": ...}` of `metrics.json`, measured window only."""
        t0, t1 = self._t_start, self._t_end
        rows = [r for r in timeline_rows if metrics.in_window(int(r["tick"]) * self._tick_s, t0, t1)]
        flights = metrics.flight_stats(self._flights.values(), t0, t1, self._grid.cruise_layers)
        flight_hours = self._airborne_sum * self._dt / 3600.0
        measured_hours = self._samples * self._dt / 3600.0
        out = {
            **flights,
            "flight_hours": flight_hours,
            "intrusions": self._intrusions,
            "intrusions_per_1000fh": metrics.ratio(1000.0 * self._intrusions, flight_hours),
            "collisions_pair": self._collisions_pair,
            "collisions_static": self._collisions_static,
            "collisions": self._collisions_pair + self._collisions_static,
            "intrusions_rogue": self._intrusions_rogue,
            "collisions_rogue": self._collisions_rogue,
            "completed_per_hour": metrics.ratio(flights["flights_completed"], measured_hours),
            "mean_airborne": metrics.ratio(self._airborne_sum, self._samples),
            "peak_airborne": self._airborne_peak if self._samples else None,
            **metrics.reduce_events(metrics.iter_events(events_path_or_records), self._tick_s, t0, t1),
            **metrics.table_stats(rows),
        }
        timing = {
            **metrics.tick_stats(rows, self._tick_s),
            **metrics.decision_stats(metrics.decisions_in_window(decision_times, timeline_rows, rows)),
            **metrics.loop_stats(wall),
        }
        return {"metrics": out, "wall": timing}
