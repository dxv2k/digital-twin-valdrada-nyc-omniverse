"""Reads what `trace` wrote: positions, reservations, the queue and the losses of separation at any second of the window."""
from __future__ import annotations

import json
from functools import cached_property
from pathlib import Path

import numpy as np

CELL_M = np.array([20.0, 20.0, 10.0])
ID, FID, FIRST, LAST, A, B, SHIFT, QUEUED = range(8)                 # columns of `claims`
SPAWN, DEPART, ARRIVE, END = range(1, 5)                             # of `flights`


class UavRun:
    """One recorded run."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        with np.load(self.folder / "trace.npz") as z:
            for name in z.files:
                setattr(self, name, z[name])
        self.meta = json.loads(str(self.meta))
        if self.meta["equal"] is False:
            raise SystemExit(f"{folder}: the recorded run differs from the stored one")
        self.metrics = json.loads((self.folder / "metrics.json").read_text())["metrics"]
        self.row_of = {int(f): i for i, f in enumerate(self.flights[:, 0])}

    def _sample(self, k: int) -> tuple[np.ndarray, np.ndarray]:
        rows = slice(self.pos_off[k], self.pos_off[k + 1])
        order = np.argsort(self.pos_fid[rows])
        return self.pos_fid[rows][order], self.pos[rows][order]

    def at(self, t: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(numbers, positions, velocities) of the UAVs in the world at second t."""
        k = int(np.clip(np.searchsorted(self.pos_t, t, side="right") - 1, 0, len(self.pos_t) - 2))
        (fa, pa), (fb, pb) = self._sample(k), self._sample(k + 1)
        dt = self.pos_t[k + 1] - self.pos_t[k]
        _, ia, ib = np.intersect1d(fa, fb, assume_unique=True, return_indices=True)
        step = pb[ib] - pa[ia]
        w = np.clip((t - self.pos_t[k]) / dt, 0.0, 1.0)
        return fa[ia], (pa[ia] + w * step).astype(float), (step / dt).astype(float)

    def one(self, fid: int, t: float) -> np.ndarray | None:
        fids, pos, _ = self.at(t)
        i = np.searchsorted(fids, fid)
        return pos[i] if i < len(fids) and fids[i] == fid else None

    # ---- reservations
    def held(self, t: float) -> np.ndarray:
        """Rows of `claims` that hold cells at second t."""
        now = t / self.meta["tick_s"]
        return np.nonzero((self.claims[:, FIRST] <= now) & ((self.claims[:, LAST] < 0) | (self.claims[:, LAST] > now)))[0]

    def cells_of(self, claim: int, t: float) -> tuple[np.ndarray, np.ndarray]:
        """The cells (N, 3) reservation row `claim` still keeps at t, and which of them are the UAV's at this moment."""
        now = t / self.meta["tick_s"]
        v = self.cells[self.claims[claim, A]:self.claims[claim, B]]
        v = v[v[:, 4] > now]
        return v[:, :3], v[:, 3] <= now

    def on_pad(self, t: float) -> np.ndarray:
        """Rows of `flights` whose UAV is at its pad and has not departed yet."""
        f = self.flights
        over = np.where(np.isnan(f[:, END]), np.inf, f[:, END])
        return np.nonzero((f[:, SPAWN] <= t) & ~(f[:, DEPART] <= t) & (over > t))[0]

    # ---- counters
    def step(self, t: float) -> dict:
        """The row of `steps` at second t, by name."""
        i = int(np.clip(t / self.meta["tick_s"], 1, len(self.steps))) - 1
        return dict(zip(("step", "airborne", "waiting", "completed", "given_up"), self.steps[i].tolist()))

    def losses_between(self, t0: float, t1: float) -> np.ndarray:
        """Rows of `losses` that began in (t0, t1]."""
        begun = self.losses[:, 2]
        return np.nonzero((begun > t0) & (begun <= t1))[0]

    def detections(self, t: float) -> np.ndarray:
        """Radar samples of the last finished step before t."""
        first = int(np.ceil(self.meta["window"][0] / self.meta["tick_s"]))
        k = int(np.clip(t / self.meta["tick_s"] - first, 0, len(self.radar_off) - 2))
        return self.radar[self.radar_off[k]:self.radar_off[k + 1]]

    @cached_property
    def origins(self) -> np.ndarray:
        return self.flights[:, 6:9]
