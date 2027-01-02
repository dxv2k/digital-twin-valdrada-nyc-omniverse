"""Aircraft as samples: the radar towers of a `spatialos.world.World`, and what the aircraft say about themselves."""
from __future__ import annotations

from typing import Callable

import numpy as np

from sos.sampler.sample import Sample


class RadarSource:
    """`scan()` -> the arrays of `World.radar_detections` (positions, radial velocities, tower ids), read once per call of
    `collect`. The world draws random numbers in it: a caller that also feeds the kernel passes the same scan to both."""

    def __init__(self, scan: Callable[[], tuple], sigma_m: float = 2.0) -> None:
        self.scan, self.sigma_m = scan, float(sigma_m)

    def collect(self, now: float) -> list[Sample]:
        at, _, tower = self.scan()
        names = {k: f"radar:{k}" for k in np.unique(tower).tolist()}
        return [Sample(p, now, "aircraft", 1.0, self.sigma_m, names[k]) for p, k in zip(map(tuple, at.tolist()), tower.tolist())]


class ReportSource:
    """`states()` -> (ids (N,), positions (N, 3)) of the aircraft that report."""

    def __init__(self, states: Callable[[], tuple], sigma_m: float = 1.0) -> None:
        self.states, self.sigma_m = states, float(sigma_m)

    def collect(self, now: float) -> list[Sample]:
        ids, at = self.states()[:2]
        return [Sample(p, now, "aircraft", 1.0, self.sigma_m, f"uav:{i}") for i, p in zip(np.asarray(ids).tolist(), map(tuple, np.asarray(at).tolist()))]
