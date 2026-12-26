"""Camera poses of the film and the one kind of move it uses: eased, straight from one pose to the next."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np


def ease(x: float) -> float:
    """0 to 1 with zero speed and zero acceleration at both ends."""
    x = min(max(x, 0.0), 1.0)
    return x * x * x * (x * (6.0 * x - 15.0) + 10.0)


@dataclass(frozen=True)
class Pose:
    """Looks at `target` (grid metres) from `dist` metres. `azimuth`: where the camera stands, degrees from east to
    north (-90 = in the south, so north is up). `elevation` 89.9 = straight down. `fov`: vertical, degrees."""
    target: tuple[float, float, float]
    dist: float
    azimuth: float = -90.0
    elevation: float = 89.9
    fov: float = 40.0

    def eye(self) -> np.ndarray:
        a, e = np.radians(self.azimuth), np.radians(self.elevation)
        return np.asarray(self.target, float) + self.dist * np.array([np.cos(a) * np.cos(e), np.sin(a) * np.cos(e), np.sin(e)])

    def key(self) -> str:
        """Name of the picture this camera takes: the same camera has the same name in every version of the film."""
        rows = [round(float(v), 4) + 0.0 for v in (*self.target, self.dist, self.azimuth, self.elevation, self.fov)]
        return hashlib.sha1(repr(rows).encode()).hexdigest()[:16]


def between(a: Pose, b: Pose, w: float) -> Pose:
    """Distance by equal ratios, so that a zoom looks even; the target follows the distance, so that the place the
    camera goes to moves across the picture in one direction only."""
    if w <= 0.0:
        return a
    if w >= 1.0:
        return b
    dist = a.dist * (b.dist / a.dist) ** w
    u = w if abs(a.dist - b.dist) < 0.05 * a.dist else (a.dist - dist) / (a.dist - b.dist)
    target = tuple((1.0 - u) * np.asarray(a.target, float) + u * np.asarray(b.target, float))

    def mix(p: float, q: float) -> float:
        return p + (q - p) * w

    return Pose(target, dist, mix(a.azimuth, b.azimuth), mix(a.elevation, b.elevation), mix(a.fov, b.fov))
