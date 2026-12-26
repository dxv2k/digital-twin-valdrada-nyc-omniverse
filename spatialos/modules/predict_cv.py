"""Keep-out volumes for unknown tracks by constant-velocity prediction (spec 4.8).

    kernel.register_module(PredictCV(kernel, radius_m=cfg.modules.predict_cv.radius_m,
                                     horizon=cfg.modules.predict_cv.horizon))
"""
from __future__ import annotations

import math

import numpy as np

from spatialos.kernel.calls import TRK_TICK, TRK_VX, TRK_VY, TRK_VZ, TRK_X, TRK_Y, TRK_Z


class PredictCV:
    def __init__(self, kernel, radius_m: float, horizon: int) -> None:
        self._kernel = kernel
        self._grid = kernel.grid
        self._tick_s = kernel.params.tick_s
        self._radius = float(radius_m)
        self._horizon = int(horizon)

    def on_unknown_track(self, track: tuple) -> np.ndarray:
        """Every voxel within `radius_m` of the path over the next `horizon` ticks, held for that whole time.
        (N, 5) volume array."""
        g, now = self._grid, self._kernel.now
        size = np.array(g.voxel_size)
        p = np.array([track[TRK_X], track[TRK_Y], track[TRK_Z]])
        v = np.array([track[TRK_VX], track[TRK_VY], track[TRK_VZ]])
        # a detection taken in by this tick carries last_tick = now - 1; older ones have moved on since
        age = (now - 1 - track[TRK_TICK]) * self._tick_s
        a = p + v * age
        b = a + v * (self._horizon * self._tick_s)
        # path sampled at most half a voxel apart; the radius grows by half a step so no voxel is missed
        length = float(np.linalg.norm(b - a))
        n = math.ceil(length / (size.min() / 2)) + 1
        path = a + (b - a) * np.linspace(0.0, 1.0, n)[:, None]
        radius = self._radius + (length / (n - 1) / 2 if n > 1 else 0.0)
        lo = np.maximum(np.floor((np.minimum(a, b) - radius) / size), 0).astype(np.int64)
        hi = np.minimum(np.floor((np.maximum(a, b) + radius) / size) + 1, g.shape).astype(np.int64)
        if (lo >= hi).any():
            return np.empty((0, 5), dtype=np.int32)
        d2 = 0.0                                      # squared distance of each path point to each voxel box
        for ax in range(3):
            edge = np.arange(lo[ax], hi[ax]) * size[ax]
            c = path[:, ax, None]
            gap = np.maximum(np.maximum(edge - c, c - edge - size[ax]), 0.0) ** 2
            d2 = d2 + gap.reshape((n,) + tuple(-1 if i == ax else 1 for i in range(3)))
        idx = np.argwhere(d2.min(axis=0) <= radius * radius) + lo
        out = np.empty((len(idx), 5), dtype=np.int32)
        out[:, :3] = idx
        out[:, 3] = now
        out[:, 4] = now + self._horizon
        return out
