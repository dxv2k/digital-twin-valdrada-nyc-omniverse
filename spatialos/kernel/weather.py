"""Weather notices: a box of voxels closed for a time to the classes that cannot take the wind (DESIGN K17).

A notice is not in the space table: it depends on who asks, and its box can have more voxels than all claims."""
from __future__ import annotations

import numpy as np

from spatialos.kernel.actors import Actor


class Notice:
    __slots__ = ("id", "name", "box", "t0", "t1", "wind", "started", "spared")

    def __init__(self, nid: int, name: str, box: tuple, t0: int, t1: int, wind: float) -> None:
        self.id = nid
        self.name = name
        self.box = box
        self.t0 = t0
        self.t1 = t1
        self.wind = wind
        self.started = False
        self.spared: list[int] = []      # ids of claims that were protected so far: tried again every tick

    def closed_to(self, a: Actor) -> bool:
        return a.reg is None or a.reg["max_wind_mps"] < self.wind

    def inside(self, vols: np.ndarray) -> np.ndarray:
        """Mask of the volumes that are in the box at some tick of [t0, t1)."""
        x0, y0, z0, x1, y1, z1 = self.box
        ix, iy, iz, t0, t1 = vols.T
        return ((ix >= x0) & (ix < x1) & (iy >= y0) & (iy < y1) & (iz >= z0) & (iz < z1)
                & (t0 < self.t1) & (t1 > self.t0))
