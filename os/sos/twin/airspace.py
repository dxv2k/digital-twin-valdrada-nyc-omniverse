"""Aircraft in the twin: one constant-velocity Kalman filter per aircraft, all in numpy arrays.

Estimates:
  estimate("uav:<id>", t, "x" | "y" | "z" | "speed")      value and 1 sigma, metres or m/s
  estimate((x, y, z), t, "aircraft")                      expected number of aircraft within CUBE_M of the point, and 1 sigma
Aircraft nobody has seen for FORGET_S are dropped. Echoes that belong to no known aircraft become tracks "unknown:<n>".
"""
from __future__ import annotations

from math import erf

import numpy as np

from spatialos.kernel.tracks import cluster, nearest

CUBE_M = 15.0
FORGET_S = 10.0
ACCEL = 2.0                     # m/s2: how much an aircraft may change its velocity unannounced (1 sigma, per square root of s)
SPEED_SD = 10.0                 # of an aircraft seen for the first time
GATE_M = 25.0


class AirTwin:
    quantities = frozenset({"aircraft"})

    def __init__(self) -> None:
        self.row: dict[str, int] = {}
        self.names: list[str] = []
        self.at = np.empty((0, 3)); self.v = np.empty((0, 3))
        self.p = np.empty((0, 3))                             # variances per axis: position, position x velocity, velocity
        self.t = np.empty(0)
        self._unknown = 0

    def _ahead(self, rows, t) -> tuple[np.ndarray, np.ndarray]:
        dt = np.asarray(t - self.t[rows], float)
        pp, pv, vv = self.p[rows].T
        q = ACCEL**2 * np.abs(dt)
        return self.at[rows] + self.v[rows] * dt[:, None], np.column_stack([pp + 2 * dt * pv + dt**2 * vv + q * dt**2 / 3, pv + dt * vv + q * dt / 2, vv + q])

    def _correct(self, rows, t, at, error) -> None:
        x, p = self._ahead(rows, t)
        s = p[:, 0] + error**2
        gain, turn = p[:, 0] / s, p[:, 1] / s
        miss = at - x
        self.at[rows] = x + gain[:, None] * miss
        self.v[rows] += turn[:, None] * miss
        self.p[rows] = np.column_stack([(1 - gain) * p[:, 0], (1 - gain) * p[:, 1], p[:, 2] - turn * p[:, 1]])
        self.t[rows] = t

    def _new(self, names, t, at, error) -> None:
        for n in names:
            self.row[n] = len(self.names)
            self.names.append(n)
        n = len(names)
        self.at = np.concatenate([self.at, at]); self.v = np.concatenate([self.v, np.zeros((n, 3))])
        self.p = np.concatenate([self.p, np.column_stack([np.broadcast_to(error, n) ** 2, np.zeros(n), np.full(n, SPEED_SD**2)])])
        self.t = np.concatenate([self.t, np.full(n, t)])

    def assimilate(self, samples) -> None:
        steps: dict[float, tuple[dict, list]] = {}
        for s in samples:
            own, echo = steps.setdefault(s.t, ({}, []))
            if s.source.startswith("uav:"):
                own[s.source] = s
            else:
                echo.append(s)
        for t in sorted(steps):
            own, echo = steps[t]
            known = [s for s in own.values() if s.source in self.row]
            if known:
                self._correct(np.array([self.row[s.source] for s in known]), t, np.array([s.place for s in known]), np.array([s.error for s in known]))
            new = [s for s in own.values() if s.source not in self.row]
            if new:
                self._new([s.source for s in new], t, np.array([s.place for s in new]), np.array([s.error for s in new]))
            if echo:
                self._echoes(t, np.array([s.place for s in echo]), np.array([s.error for s in echo]))
        if steps:
            self._forget(max(steps))

    def _echoes(self, t, at, error) -> None:
        if self.names:
            rows = np.arange(len(self.names))
            x, p = self._ahead(rows, t)
            hit = nearest(at, x, np.minimum(3 * np.sqrt(p[:, 0]) + 6.0, GATE_M))
        else:
            hit = np.full(len(at), -1)
        ok = hit >= 0
        if ok.any():
            n = np.bincount(hit[ok], minlength=len(self.names))
            rows = np.flatnonzero(n)
            mean = np.column_stack([np.bincount(hit[ok], at[ok, k], len(self.names)) for k in range(3)])[rows] / n[rows, None]
            var = np.bincount(hit[ok], error[ok] ** 2, len(self.names))[rows] / n[rows] ** 2
            self._correct(rows, t, mean, np.sqrt(var))
        if not ok.all():
            seen = cluster(at[~ok], GATE_M / 2)
            names = [f"unknown:{self._unknown + k}" for k in range(len(seen))]
            self._unknown += len(seen)
            self._new(names, t, seen, float(error[~ok].mean()))

    def _forget(self, now) -> None:
        keep = now - self.t <= FORGET_S
        if keep.all():
            return
        self.at, self.v, self.p, self.t = self.at[keep], self.v[keep], self.p[keep], self.t[keep]
        self.names = [n for n, k in zip(self.names, keep) if k]
        self.row = {n: k for k, n in enumerate(self.names)}

    def estimate(self, place, t: float, quantity: str) -> tuple[float, float]:
        if isinstance(place, str):
            k = self.row[place]
            x, p = self._ahead(np.array([k]), t)
            if quantity == "speed":
                return float(np.sqrt((self.v[k] ** 2).sum())), float(np.sqrt(p[0, 2]))
            return float(x[0, {"x": 0, "y": 1, "z": 2}[quantity]]), float(np.sqrt(p[0, 0]))
        if quantity != "aircraft":
            raise KeyError(quantity)
        if not self.names:
            return 0.0, 0.0
        x, p = self._ahead(np.arange(len(self.names)), t)
        sd = np.sqrt(p[:, 0])
        d = np.abs(x - np.asarray(place, float))
        near = np.flatnonzero((d < CUBE_M + 4 * sd[:, None]).all(1))
        value = var = 0.0
        for k in near.tolist():
            s = sd[k] * 2**0.5
            inside = 1.0
            for a in d[k].tolist():
                inside *= 0.5 * (erf((CUBE_M - a) / s) + erf((CUBE_M + a) / s))
            value += inside
            var += inside * (1 - inside)
        return value, var**0.5
