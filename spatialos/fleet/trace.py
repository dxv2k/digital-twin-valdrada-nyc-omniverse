"""The recorder of a fleet run: positions, claims and stock for the film (`trace.npz`, format in DESIGN 10.6).

It only reads; a run with it and one without are the same run.
"""
from __future__ import annotations

from math import ceil

import numpy as np


class Trace:
    def __init__(self, kernel, layout, every: int) -> None:
        self.kernel = kernel
        self.layout = layout
        self.every = every                      # substeps between two samples
        self._step = 0
        self._t: list[float] = []
        self._ids: list[np.ndarray] = []
        self._pos: list[np.ndarray] = []
        self._claims: list[list[int]] = []
        self._volumes: list[np.ndarray] = []
        self._points: list[tuple] = []
        self._n_volumes = 0
        self._live: dict[int, list[int]] = {}   # claim id -> its row, until the kernel has cleared it
        self._stock: list[tuple] = []

    def sample(self, t_s: float, ids, positions) -> None:
        self._step += 1
        if self._step % self.every == 0:
            self._t.append(t_s)
            self._ids.append(ids.astype(np.int32))
            self._pos.append(positions.astype(np.float32))

    def granted(self, claim: int, drone: int, route, now: int) -> None:
        self.claim(claim, drone, route.volumes, now, route.points, route.t_depart, ceil(route.t_arrive))

    def claim(self, claim: int, drone: int, volumes: np.ndarray, now: int, points=(), t_depart=0, t_arrive=0) -> None:
        """Without points: a claim that only keeps the place where the drone stands."""
        va, pa = self._n_volumes, len(self._points)
        self._volumes.append(volumes)
        self._n_volumes += len(volumes)
        self._points += points
        row = [claim, drone, now, -1, va, self._n_volumes, pa, len(self._points), t_depart, t_arrive]
        self._claims.append(row)
        self._live[claim] = row

    def stock(self, now: int, station: int, parcels: int, taken: int, queued: int) -> None:
        self._stock.append((now, station, parcels, taken, queued))

    def tick(self) -> None:
        """After every kernel tick: which claims are over."""
        known, now = self.kernel.claims.by_id, self.kernel.now
        for claim in [c for c in self._live if c not in known]:
            self._live.pop(claim)[3] = now

    def save(self, path, drones: list, serials: list[str]) -> None:
        """`drones`: (class, home station) of drone 1, 2, ..."""
        lay = self.layout
        count = np.array([len(i) for i in self._ids], dtype=np.int64)
        np.savez_compressed(
            path,
            t=np.array(self._t), off=np.concatenate([[0], np.cumsum(count)]).astype(np.int64),
            drone=_stack(self._ids, (0,), np.int32), pos=_stack(self._pos, (0, 3), np.float32),
            drones=np.array([(0, 0), *drones], dtype=np.int32), serials=np.array(["", *serials]),
            stations=np.column_stack([lay.kind, lay.stations]),
            pads=np.column_stack([lay.pad_station, lay.pad_role, lay.pads]),
            houses=np.column_stack([lay.houses, lay.house_station]),
            claims=np.array(self._claims, dtype=np.int64).reshape(-1, 10),
            volumes=_stack(self._volumes, (0, 5), np.int32),
            points=np.array(self._points, dtype=np.float64).reshape(-1, 3),
            stock=np.array(self._stock, dtype=np.int64).reshape(-1, 5))


def _stack(parts: list, empty: tuple, dtype) -> np.ndarray:
    return np.concatenate(parts) if parts else np.empty(empty, dtype)
