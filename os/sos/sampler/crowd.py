"""Sensors of a crowd: cameras that count the people in their view, and stations that count who passes a line.

The world is given as functions, so the same sensors look at a recorded crowd, a running JuPedSim crowd, or Omniverse.
Coordinates: street frame of `spatialos.crowd.frame`, metres.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from sos.sampler.sample import Sample
from sos.twin.walk import CELL_M, SHAPE, cell_of, centre
from spatialos.crowd.score import EYE_M, TOP_CELL

GAIN_SD = 0.10                  # a camera's own, constant, unknown error of scale
SEEN_NEAR, SEEN_FAR = 0.95, 0.60        # share of the people found at the camera and at the end of its range


@dataclass
class View:
    """A camera on a pole or a facade: everybody within `half_angle` of `yaw` and `range_m`, unless a building is between."""
    name: str
    u: float
    v: float
    height: float
    yaw: float                  # street frame, radians: 0 along u, pi / 2 along v
    half_angle: float           # horizontal, radians
    range_m: float
    clear: np.ndarray = field(repr=False, default=None)     # (cells,) bool, line of sight over the buildings

    def aim(self, top: np.ndarray) -> "View":
        """Works out the line of sight over the building heights `top` of `spatialos.crowd.score.heights`."""
        self.clear = np.ones(SHAPE[0] * SHAPE[1], bool)
        near = np.flatnonzero(self._cone(centre(np.arange(len(self.clear))), CELL_M))
        to = centre(near) - (self.u, self.v)
        d = np.hypot(*to.T)
        ok = np.ones(len(near), bool)
        for s in np.arange(2.0, self.range_m + CELL_M, 1.0):  # the camera hangs on a wall or pole: its own 2 m do not count
            m = np.flatnonzero(ok & (s < d - 1.0))
            f = s / d[m]
            i = np.clip(((to[m] * f[:, None] + (self.u, self.v)) / TOP_CELL).astype(int), 0, len(top) - 1)
            ok[m] = top[i[:, 0], i[:, 1]] <= self.height + (EYE_M - self.height) * f
        self.clear[near] = ok
        return self

    def _cone(self, uv, more: float = 0.0) -> np.ndarray:
        d = uv - (self.u, self.v)
        off = np.angle(np.exp(1j * (np.arctan2(d[:, 1], d[:, 0]) - self.yaw)))
        r = np.hypot(*d.T)
        return (r <= self.range_m + more) & ((np.abs(off) <= self.half_angle) | (r <= more))

    def sees(self, uv) -> np.ndarray:
        """(N, 2) -> (N,) bool."""
        uv = np.asarray(uv, float)
        return self._cone(uv) & self.clear[cell_of(uv)]

    def cells(self) -> np.ndarray:
        """(cells,) share of every 2 m cell in view: what the twin is told about the camera."""
        near = np.flatnonzero(self._cone(centre(np.arange(len(self.clear))), CELL_M) & self.clear)
        o = (np.arange(4) + 0.5) / 4 * CELL_M - CELL_M / 2
        out = np.zeros(len(self.clear))
        out[near] = np.mean([self._cone(centre(near) + (a, b)) for a in o for b in o], 0)
        return out


class CameraSource:
    """Counts the people in view every `every` seconds. People far away are missed more often; the camera corrects for the
    mean share it misses, and does not know its own error of scale (drawn once from `seed`)."""

    def __init__(self, view: View, people: Callable[[float], np.ndarray], every: float = 5.0, seed: int = 0) -> None:
        self.view, self.people, self.every = view, people, every
        self.rng = np.random.default_rng([seed, *view.name.encode()])
        self.gain = float(np.exp(self.rng.normal(0, GAIN_SD)))
        w = view.cells()
        self.found = float((w * self._found(centre(np.arange(len(w))))).sum() / max(w.sum(), 1e-9))
        self.place = f"camera:{view.name}"
        self.due = -np.inf

    def _found(self, uv) -> np.ndarray:
        r = np.hypot(uv[:, 0] - self.view.u, uv[:, 1] - self.view.v) / self.view.range_m
        return SEEN_NEAR - (SEEN_NEAR - SEEN_FAR) * np.minimum(r, 1.0) ** 2

    def collect(self, now: float) -> list[Sample]:
        if now < self.due:
            return []
        self.due = now + self.every
        uv = self.people(now)
        uv = uv[self.view.sees(uv)]
        n = int((self.rng.random(len(uv)) < self._found(uv)).sum())
        value = n * self.gain / self.found
        error = np.hypot(np.sqrt(max(n, 1) * (1 - self.found)) / self.found, GAIN_SD * value)
        return [Sample(self.place, now, "people", value, float(error), self.place)]


class CountStation:
    """Counts who passes line `line`, both ways, and reports every `every` seconds as people per hour."""

    def __init__(self, line: int, passed: Callable[[int, float, float], int], every: float = 60.0, seed: int = 0, found: float = 0.97) -> None:
        self.line, self.passed, self.every, self.found = line, passed, every, found
        self.rng = np.random.default_rng([seed, line, 31])
        self.place = f"line:{line}"
        self.since: float | None = None

    def collect(self, now: float) -> list[Sample]:
        if self.since is None:
            self.since = now
        if now - self.since < self.every - 1e-6:
            return []
        n = self.rng.binomial(self.passed(self.line, self.since, now), self.found)
        per_hour = 3600.0 / (now - self.since) / self.found
        self.since = now
        return [Sample(self.place, now, "people/h", n * per_hour, float(np.sqrt(max(n, 1)) * per_hour), f"station:{self.line}")]


def camera_sites(area, walkable: np.ndarray, top: np.ndarray, height: float = 6.0, half_angle: float = np.pi / 4, range_m: float = 45.0) -> list[View]:
    """Places where a city would hang a camera: both ends of every crosswalk (signal poles), 20 m apart at least, each turned to
    where it sees the most walkable ground. No crowd data is used."""
    import shapely

    at = []
    open_cells = np.flatnonzero(walkable > 0.5 * CELL_M**2)
    ground = centre(open_cells)
    for c in area.crossings:
        box = np.array(shapely.oriented_envelope(c.polygon).exterior.coords)[:4]
        middle = box.mean(0)
        along = max(box[1] - box[0], box[2] - box[1], key=lambda e: abs(np.hypot(*e) - c.length) * -1)
        for end in (middle + along * 0.6, middle - along * 0.6):
            end = ground[np.argmin(((ground - end) ** 2).sum(1))]
            if all(np.hypot(*(end - b)) >= 20.0 for b in at):
                at.append(end)
    out = []
    for k, (u, v) in enumerate(at):
        views = [View(str(k), float(u), float(v), height, yaw, half_angle, range_m).aim(top) for yaw in np.arange(16) * np.pi / 8 - np.pi]
        out.append(max(views, key=lambda q: (q.cells() * walkable).sum()))
    return out
