"""Condition F, the comparison with per-flight strategic deconfliction: no kernel claims.

A flight is a sequence of 4D volumes, as an operational intent of ASTM F3548: a rectangle around a piece of the
path, a height range and a time window. Before departure it is checked against the volumes of all accepted flights,
first come, first served; a rejected flight asks again with the departure delays of condition D. In the air
nothing is checked. A volume covers `baseline.segment_s` seconds of flight (null: a whole leg, for the whole
flight) with the margins of condition D (lib.r_buf_m, lib.t_buf).

A flight whose link is lost gets an off-nominal volume around its last reported position, with the radius rule of
the kernel. It blocks new departures only: the standard leaves flights in the air to their operators.
"""
from __future__ import annotations

import math
from time import perf_counter

import numpy as np

from spatialos.actors.delivery import DeliveryActor
from spatialos.kernel.errno import EBUSY

# columns of a volume: centre x, y; axis ux, uy; half length, half width; z0, z1; t0, t1
_N = 10


def _overlaps(a: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Which rows of `v` intersect the volume `a`: time, height, then the rectangles by separating axes."""
    hit = np.nonzero((v[:, 8] < a[9]) & (v[:, 9] > a[8]) & (v[:, 6] < a[7]) & (v[:, 7] > a[6]))[0]
    if not hit.size:
        return hit
    b = v[hit]
    dx, dy = b[:, 0] - a[0], b[:, 1] - a[1]
    c = np.abs(a[2] * b[:, 2] + a[3] * b[:, 3])          # |cos| and |sin| of the angle between the axes
    s = np.abs(a[2] * b[:, 3] - a[3] * b[:, 2])
    ok = np.abs(dx * a[2] + dy * a[3]) < a[4] + b[:, 4] * c + b[:, 5] * s
    ok &= np.abs(dy * a[2] - dx * a[3]) < a[5] + b[:, 4] * s + b[:, 5] * c
    ok &= np.abs(dx * b[:, 2] + dy * b[:, 3]) < b[:, 4] + a[4] * c + a[5] * s
    ok &= np.abs(dy * b[:, 2] - dx * b[:, 3]) < b[:, 5] + a[4] * s + a[5] * c
    return hit[ok]


class StrategicService:
    def __init__(self, cfg) -> None:
        seg = cfg["baseline"]["segment_s"]
        self.segment = None if seg is None else float(seg)
        self.r = float(cfg["lib"]["r_buf_m"])
        self.t_buf = int(cfg["lib"]["t_buf"])
        self.r0 = float(cfg["kernel"]["contingency_r0_m"])
        self.r_max = float(cfg["kernel"]["contingency_r_max_m"])
        self.v_max = float(cfg["vehicle"]["v_max"]) * float(cfg["time"]["tick_s"])
        self.top = float(cfg["grid"]["world_size_m"][2])
        self.volumes = np.empty((4096, _N))
        self.n = 0
        self.lost: dict[int, tuple] = {}        # fid -> (last reported position, its tick)
        self.log: list[tuple] = []              # (tick, accepted, seconds)
        self.peak = 0

    def volumes_of(self, route) -> np.ndarray:
        legs, r, tb = route._legs, self.r, self.t_buf
        rows = []
        for leg in legs:
            n = 1 if self.segment is None else max(1, math.ceil(leg.dur / self.segment))
            for k in range(n):
                u0, u1 = leg.dur * k / n, leg.dur * (k + 1) / n
                s0, s1 = float(leg.arc(u0)[0]), leg.length if k == n - 1 else float(leg.arc(u1)[0])
                mid, half = (s0 + s1) / 2, (s1 - s0) / 2
                flat = leg.uz == 0.0
                za, zb = leg.z + leg.uz * s0, leg.z + leg.uz * s1
                t0, t1 = (0.0, route.t_arrive - route.t_depart) if self.segment is None else (leg.t0 + u0, leg.t0 + u1)
                rows.append((leg.x + leg.ux * mid, leg.y + leg.uy * mid, leg.ux if flat else 1.0,
                             leg.uy if flat else 0.0, (half if flat else 0.0) + r, r, min(za, zb) - r, max(za, zb) + r,
                             route.t_depart + t0 - tb, route.t_depart + t1 + tb))
        return np.array(rows).reshape(-1, _N)

    def request(self, route, now: int) -> bool:
        start = perf_counter()
        new = self.volumes_of(route)
        old = self.volumes[:self.n]
        ok = not any(_overlaps(a, old).size for a in new) and not self._near_lost(new, now)
        if ok:
            end = self.n + len(new)
            if end > len(self.volumes):
                self.volumes = np.concatenate((self.volumes, np.empty((max(len(self.volumes), len(new)), _N))))
            self.volumes[self.n:end] = new
            self.n = end
        self.log.append((now, ok, perf_counter() - start))
        return ok

    def _near_lost(self, new: np.ndarray, now: int) -> bool:
        if not self.lost:
            return False
        rows = []
        for (x, y, *_), seen in self.lost.values():
            r = min(self.r0 + self.v_max * (now - seen), self.r_max)
            rows.append((x, y, 1.0, 0.0, r, r, 0.0, self.top, now, math.inf))
        lost = np.array(rows)
        return any(_overlaps(a, lost).size for a in new)

    def tick(self, now: int, lost: dict) -> None:
        self.lost = lost
        self.peak = max(self.peak, self.n)
        if now % 30 == 0:
            keep = self.volumes[:self.n]
            keep = keep[keep[:, 9] > now]
            self.n = len(keep)
            self.volumes[:self.n] = keep

    def result(self, t0: int, t1: int) -> dict:
        log = [x for x in self.log if t0 <= x[0] < t1]
        us = np.array([x[2] for x in log]) * 1e6
        rejected = sum(not x[1] for x in log)
        return {"requests": len(log), "rejected": rejected, "rejected_ratio": rejected / len(log) if log else None,
                "decision_us_median": float(np.median(us)) if log else None,
                "decision_us_p99": float(np.percentile(us, 99)) if log else None, "peak_volumes": self.peak}


class StrategicActor(DeliveryActor):
    """The delivery program with the service above in place of the kernel, until it departs."""

    __slots__ = ("service",)

    def __init__(self, *args, service: StrategicService, **kwargs) -> None:
        super().__init__(*args, **{**kwargs, "claims": True})
        self.service = service

    def _ask(self, route, flags: int = 0) -> int:
        self.req_cd = self.service.request(route, self.now)
        self.req_route = route
        return 0

    def _poll(self, t: int) -> int:
        if self.req_cd and self.req_route.t_depart >= t:
            return 1
        self.req_cd = self.req_route = None
        return -EBUSY

    def _depart(self, t: int) -> None:
        self.claims = False
        self.cd = None
        super()._depart(t)
