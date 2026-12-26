"""Route planner: pad-to-pad paths, their time profile and the 4D volumes to claim (DESIGN.md §5, L1-L8).

A path is at most three straight legs (vertical to the cruise layer, horizontal cruise, vertical down),
each flown from rest to rest with a trapezoidal speed profile. The tube of radius `r_buf_m` around it is
voxelised exactly: every leg is either vertical or horizontal, so the arc positions at which the ball
touches a voxel have a closed form and no path sampling is needed.

Times of the volumes are whole ticks relative to `t_depart` (itself a whole tick), so moving a route in
time only adds an integer to two columns.
"""
from __future__ import annotations

from math import floor, sqrt

import numpy as np

from spatialos.grid import VOLUME_DTYPE, Grid, heading_deg

_EPS_M = 1e-9   # numerical slack [m]: a ball that exactly touches a voxel face counts
_EPS_S = 1e-6   # numerical slack [s] on tick boundaries: only ever widens an interval

_CLIMB, _CRUISE, _DESCEND = "climb", "cruise", "descend"


class _Leg:
    """One straight leg from rest to rest."""

    __slots__ = ("phase", "t0", "dur", "x", "y", "z", "ux", "uy", "uz", "length", "a", "vp", "ta", "da")

    def __init__(self, phase: str, t0: float, p0: tuple, p1: tuple, v_max: float, accel: float) -> None:
        dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        length = sqrt(dx * dx + dy * dy + dz * dz)
        self.phase = phase
        self.t0 = t0                      # seconds after t_depart
        self.x, self.y, self.z = p0
        inv = 1.0 / length if length else 0.0
        self.ux, self.uy, self.uz = dx * inv, dy * inv, dz * inv
        self.length = length
        self.a = accel
        vp = min(v_max, sqrt(accel * length))     # triangular when the leg is too short to reach v_max
        self.vp = vp
        self.ta = vp / accel
        self.da = 0.5 * vp * self.ta
        self.dur = 2.0 * self.ta + (length - 2.0 * self.da) / vp if vp else 0.0

    def times(self, s: np.ndarray) -> np.ndarray:
        """Seconds after t_depart at which the arc positions `s` (0 .. length) are reached."""
        if not self.vp:
            return np.full(s.shape, self.t0)
        # snap to the ends: the square roots below are ill-conditioned there
        s = np.where(s < _EPS_M, 0.0, s)
        s = np.where(s > self.length - _EPS_M, self.length, s)
        t = self.ta + (s - self.da) / self.vp
        t = np.where(s < self.da, np.sqrt(2.0 * s / self.a), t)
        rest = self.length - s
        t = np.where(rest < self.da, self.dur - np.sqrt(2.0 * rest / self.a), t)
        return self.t0 + t


class Route:
    """A planned flight. `volumes` is (N, 5) int32 (ix, iy, iz, t0, t1), one row per voxel, sorted by t0."""

    __slots__ = ("volumes", "t_depart", "t_arrive", "cruise_iz", "start", "end", "_legs", "_dur", "_rel")

    def __init__(self, legs: tuple, rel: np.ndarray, t_depart: int, cruise_iz: int,
                 start: tuple, end: tuple, duration: float, now: int | None) -> None:
        self._legs = legs
        self._rel = rel                    # volumes with times relative to t_depart, unclipped; shared
        self._dur = duration
        self.t_depart = t_depart
        self.t_arrive = t_depart + duration
        self.cruise_iz = cruise_iz
        self.start = start
        self.end = end
        vol = rel.copy()
        vol[:, 3:] += t_depart
        if now is not None and len(vol):
            keep = vol[:, 4] > now
            if not keep.all():
                vol = vol[keep]
            np.maximum(vol[:, 3], now, out=vol[:, 3])
        self.volumes = vol

    def state_at(self, t: float) -> tuple[float, float, float, float, float, float]:
        """Planned (x, y, z, vx, vy, vz) at time t [s]."""
        tau = t - self.t_depart
        if tau <= 0.0:
            x, y, z = self.start
            return (x, y, z, 0.0, 0.0, 0.0)
        if tau >= self._dur:
            x, y, z = self.end
            return (x, y, z, 0.0, 0.0, 0.0)
        for leg in self._legs:
            u = tau - leg.t0
            if u < leg.dur:
                break
        if u < leg.ta:
            v = leg.a * u
            s = 0.5 * v * u
        else:
            left = leg.dur - u
            if left < leg.ta:
                v = leg.a * left
                s = leg.length - 0.5 * v * left
            else:
                v = leg.vp
                s = leg.da + v * (u - leg.ta)
        ux, uy, uz = leg.ux, leg.uy, leg.uz
        return (leg.x + ux * s, leg.y + uy * s, leg.z + uz * s, ux * v, uy * v, uz * v)

    def phase_at(self, t: float) -> str:
        """"ground" (not departed yet), "climb" (vertical move to the cruise layer), "cruise",
        "descend" or "done"."""
        tau = t - self.t_depart
        if tau >= self._dur:
            return "done"
        if tau <= 0.0:
            return "ground"
        for leg in self._legs:
            if tau - leg.t0 < leg.dur:
                break
        return leg.phase

    def shifted(self, dt: int, now: int | None = None) -> "Route":
        """The same path `dt` ticks later, without voxelising again."""
        return Route(self._legs, self._rel, self.t_depart + dt, self.cruise_iz,
                     self.start, self.end, self._dur, now)


def _slab(a: float, d: float, lo: np.ndarray, hi: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Parameter range(s) u with lo <= a + u * d <= hi; empty ranges have first > second."""
    if d > 0.0:
        return (lo - a) / d, (hi - a) / d
    if d < 0.0:
        return (hi - a) / d, (lo - a) / d
    inside = (lo <= a) & (a <= hi)
    return np.where(inside, -np.inf, np.inf), np.where(inside, np.inf, -np.inf)


class RoutePlanner:
    def __init__(self, grid: Grid, static: np.ndarray, lib_cfg) -> None:
        self.grid = grid
        self.static = static
        self.cruise_speed = float(lib_cfg["cruise_speed"])
        self.column_speed = float(lib_cfg["column_speed"])
        self.r_buf = float(lib_cfg["r_buf_m"])
        self.t_buf = int(lib_cfg["t_buf"])
        self.accel = float(lib_cfg["plan_accel"])

    # ---- public ------------------------------------------------------------------------------------
    def plan(self, origin_xyz, dest_xyz, t_depart: int, speed=None, now=None, layer=None) -> Route | None:
        """Pad to pad. `layer=None`: heading rule with static fallback, None if every cruise layer is
        blocked. `layer=<iz>`: exactly that layer, no static test."""
        start = (float(origin_xyz[0]), float(origin_xyz[1]), 0.0)
        end = (float(dest_xyz[0]), float(dest_xyz[1]), 0.0)
        if layer is not None:
            legs = self._legs(start, end, int(layer), speed)
            return self._route(legs, self._tube(legs, start), t_depart, int(layer), start, end, now)
        return self._plan_free(start, end, t_depart, speed, now)

    def plan_from(self, pos_xyz, dest_xyz, t_depart: int, speed=None, now=None) -> Route | None:
        """From an airborne point: vertically to the cruise layer, then as `plan`."""
        start = (float(pos_xyz[0]), float(pos_xyz[1]), float(pos_xyz[2]))
        end = (float(dest_xyz[0]), float(dest_xyz[1]), 0.0)
        return self._plan_free(start, end, t_depart, speed, now)

    def plan_descent(self, pos_xyz, t_depart: int, now=None) -> Route:
        """Straight down from `pos_xyz` to the ground at column speed."""
        start = (float(pos_xyz[0]), float(pos_xyz[1]), float(pos_xyz[2]))
        end = (start[0], start[1], 0.0)
        leg = _Leg(_DESCEND, 0.0, start, end, self.column_speed, self.accel)
        legs = (leg,) if leg.length else ()
        return self._route(legs, self._tube(legs, start), t_depart, -1, start, end, now)

    def unimpeded_time(self, origin_xyz, dest_xyz, speed=None) -> float:
        """Duration of the pad-to-pad profile at the heading-rule layer, ignoring buildings."""
        start = (float(origin_xyz[0]), float(origin_xyz[1]), 0.0)
        end = (float(dest_xyz[0]), float(dest_xyz[1]), 0.0)
        iz = self.grid.cruise_layer_for_heading(heading_deg(start, end))
        return sum(leg.dur for leg in self._legs(start, end, iz, speed))

    # ---- path --------------------------------------------------------------------------------------
    def _plan_free(self, start: tuple, end: tuple, t_depart: int, speed, now) -> Route | None:
        grid = self.grid
        layers = grid.cruise_layers
        first = layers.index(grid.cruise_layer_for_heading(heading_deg(start, end)))
        static = self.static
        for k in range(len(layers)):
            iz = layers[(first + k) % len(layers)]
            legs = self._legs(start, end, iz, speed)
            tube = self._tube(legs, start)
            if not static[tube[0], tube[1], tube[2]].any():
                return self._route(legs, tube, t_depart, iz, start, end, now)
        return None

    def _legs(self, start: tuple, end: tuple, iz: int, speed) -> tuple:
        """The non-empty legs start -> (cruise height over start) -> (over end) -> end."""
        h = self.grid.layer_center_z(iz)
        top0 = (start[0], start[1], h)
        top1 = (end[0], end[1], h)
        cruise = self.cruise_speed if speed is None else float(speed)
        legs = []
        t = 0.0
        for phase, p0, p1, v in ((_CLIMB, start, top0, self.column_speed),
                                 (_CRUISE, top0, top1, cruise),
                                 (_DESCEND, top1, end, self.column_speed)):
            leg = _Leg(phase, t, p0, p1, v, self.accel)
            if leg.length:
                legs.append(leg)
                t += leg.dur
        return tuple(legs)

    # ---- voxelisation ------------------------------------------------------------------------------
    def _tube(self, legs: tuple, start: tuple):
        """(ix, iy, iz, t_first, t_last) arrays: every voxel within r_buf of each leg and the times
        (seconds after departure) of the first and last touch. A voxel may appear once per leg."""
        if not legs:    # no movement: the ball around the start point
            legs = (_Leg(_DESCEND, 0.0, start, start, self.column_speed, self.accel),)
        parts = []
        for leg in legs:
            ix, iy, iz, s0, s1 = self._cruise_voxels(leg) if leg.phase == _CRUISE else self._column_voxels(leg)
            parts.append((ix, iy, iz, leg.times(s0), leg.times(s1)))
        if len(parts) == 1:
            return parts[0]
        return tuple(np.concatenate(col) for col in zip(*parts))

    def _column_voxels(self, leg: _Leg):
        """Vertical leg -> (ix, iy, iz, s_first, s_last)."""
        g = self.grid
        sx, sy, sz = g.sx, g.sy, g.sz
        r = self.r_buf + _EPS_M
        x, y, za, uz = leg.x, leg.y, leg.z, leg.uz
        zb = za + uz * leg.length
        lo, hi = (za, zb) if za <= zb else (zb, za)
        rows = []
        for ix in range(max(floor((x - r) / sx), 0), min(floor((x + r) / sx), g.nx - 1) + 1):
            dx = max(ix * sx - x, x - (ix + 1) * sx, 0.0)
            for iy in range(max(floor((y - r) / sy), 0), min(floor((y + r) / sy), g.ny - 1) + 1):
                dy = max(iy * sy - y, y - (iy + 1) * sy, 0.0)
                rho2 = r * r - dx * dx - dy * dy
                if rho2 < 0.0:
                    continue
                rho = sqrt(rho2)
                for iz in range(max(floor((lo - rho) / sz), 0), min(floor((hi + rho) / sz), g.nz - 1) + 1):
                    a = max(iz * sz - rho, lo)
                    b = min((iz + 1) * sz + rho, hi)
                    if a > b:
                        continue
                    s0, s1 = (a - za) * uz, (b - za) * uz
                    rows.append((ix, iy, iz, s0, s1) if s0 <= s1 else (ix, iy, iz, s1, s0))
        arr = np.array(rows, dtype=np.float64).reshape(-1, 5)
        idx = arr[:, :3].astype(np.int64)
        return idx[:, 0], idx[:, 1], idx[:, 2], arr[:, 3], arr[:, 4]

    def _cruise_voxels(self, leg: _Leg):
        """Horizontal leg -> (ix, iy, iz, s_first, s_last)."""
        g = self.grid
        sx, sy, sz = g.sx, g.sy, g.sz
        r = self.r_buf + _EPS_M
        ax, ay, h, ux, uy, length = leg.x, leg.y, leg.z, leg.ux, leg.uy, leg.length
        bx = ax + ux * length

        # candidate columns: for every x slab, the y range of the part of the segment that can reach it
        i0 = max(floor((min(ax, bx) - r) / sx), 0)
        i1 = min(floor((max(ax, bx) + r) / sx), g.nx - 1)
        ixs = np.arange(i0, i1 + 1, dtype=np.int64)
        u0, u1 = _slab(ax, ux, ixs * sx - r, (ixs + 1) * sx + r)
        ya = ay + np.clip(u0, 0.0, length) * uy
        yb = ay + np.clip(u1, 0.0, length) * uy
        j0 = np.maximum(np.floor((np.minimum(ya, yb) - r) / sy), 0).astype(np.int64)
        j1 = np.minimum(np.floor((np.maximum(ya, yb) + r) / sy), g.ny - 1).astype(np.int64)
        count = np.maximum(j1 - j0 + 1, 0)
        ix = np.repeat(ixs, count)
        iy = np.repeat(j0 - np.cumsum(count) + count, count) + np.arange(len(ix))

        # The voxel rectangle grown by rho (a rounded rectangle) is the union of two rectangles and four
        # corner discs. It is convex, so the line meets it in one range: the hull over the six pieces.
        x0 = ix * sx
        x1 = x0 + sx
        y0 = iy * sy
        y1 = y0 + sy
        xin, xout = _slab(ax, ux, x0, x1)
        yin, yout = _slab(ay, uy, y0, y1)
        corners = []
        for cx in (x0, x1):
            for cy in (y0, y1):
                qx = ax - cx
                qy = ay - cy
                b = qx * ux + qy * uy
                corners.append((b, b * b - qx * qx - qy * qy))     # (b, disc - rho^2)

        out = []
        for iz in range(max(floor((h - r) / sz), 0), min(floor((h + r) / sz), g.nz - 1) + 1):
            dz = max(iz * sz - h, h - (iz + 1) * sz, 0.0)
            if dz > r:
                continue
            rho2 = r * r - dz * dz
            rho = sqrt(rho2)
            gxin, gxout = _slab(ax, ux, x0 - rho, x1 + rho)
            gyin, gyout = _slab(ay, uy, y0 - rho, y1 + rho)
            lo = np.full(len(ix), np.inf)
            hi = np.full(len(ix), -np.inf)
            for p_in, p_out in ((np.maximum(gxin, yin), np.minimum(gxout, yout)),
                                (np.maximum(xin, gyin), np.minimum(xout, gyout))):
                ok = p_in <= p_out
                np.minimum(lo, p_in, out=lo, where=ok)
                np.maximum(hi, p_out, out=hi, where=ok)
            for b, d0 in corners:
                disc = d0 + rho2
                ok = disc >= 0.0
                root = np.sqrt(np.where(ok, disc, 0.0))
                np.minimum(lo, -b - root, out=lo, where=ok)
                np.maximum(hi, root - b, out=hi, where=ok)
            np.maximum(lo, 0.0, out=lo)
            np.minimum(hi, length, out=hi)
            hit = lo <= hi
            n = int(np.count_nonzero(hit))
            out.append((ix[hit], iy[hit], np.full(n, iz, dtype=np.int64), lo[hit], hi[hit]))
        return tuple(np.concatenate(col) for col in zip(*out))

    def _route(self, legs: tuple, tube, t_depart: int, cruise_iz: int, start: tuple, end: tuple,
               now: int | None) -> Route:
        """One row per voxel (hull of its touches), intervals padded by t_buf, sorted by t0."""
        ix, iy, iz, t_first, t_last = tube
        g = self.grid
        vid = (ix * g.ny + iy) * g.nz + iz
        order = np.argsort(vid, kind="stable")
        if len(order):
            vid = vid[order]
            first = np.concatenate(([0], np.flatnonzero(vid[1:] != vid[:-1]) + 1))
            t_first = np.minimum.reduceat(t_first[order], first)
            t_last = np.maximum.reduceat(t_last[order], first)
            order = order[first]
        t0 = np.floor(np.maximum(t_first - _EPS_S, 0.0)).astype(np.int64) - self.t_buf
        by_t0 = np.argsort(t0, kind="stable")
        order = order[by_t0]
        rel = np.empty((len(order), 5), dtype=VOLUME_DTYPE)
        rel[:, 0] = ix[order]
        rel[:, 1] = iy[order]
        rel[:, 2] = iz[order]
        rel[:, 3] = t0[by_t0]
        rel[:, 4] = np.floor(t_last[by_t0] + _EPS_S) + (1 + self.t_buf)
        duration = legs[-1].t0 + legs[-1].dur if legs else 0.0
        return Route(legs, rel, int(t_depart), cruise_iz, start, end, duration, now)
