"""Route planner: pad-to-pad paths, their time profile and the 4D volumes to claim (DESIGN.md §5, L1-L8;
§10.4, L9-L14).

A path is a chain of straight legs (usually vertical to the cruise layer, horizontal cruise, vertical down),
each flown from rest to rest with a trapezoidal speed profile. The tube of radius `r_buf_m` around it is
voxelised exactly: every leg is either vertical or horizontal, so the arc positions at which the ball
touches a voxel have a closed form and no path sampling is needed.

Times of the volumes are whole ticks relative to `t_depart` (itself a whole tick), so moving a route in
time only adds an integer to two columns.
"""
from __future__ import annotations

from math import floor, hypot, sqrt

import numpy as np

from spatialos.grid import VOLUME_DTYPE, Grid, heading_deg
from spatialos.kernel.errno import EBUSY

_EPS_M = 1e-9   # numerical slack [m]: a ball that exactly touches a voxel face counts
_EPS_S = 1e-6   # numerical slack [s] on tick boundaries: only ever widens an interval

_CLIMB, _CRUISE, _SHIFT, _DESCEND = "climb", "cruise", "shift", "descend"

_DECIDE_TICKS = 3   # claim protocol: asked at one tick, decided at its end, read at the next, plus one in reserve


class _Leg:
    """One straight leg from rest to rest."""

    __slots__ = ("phase", "t0", "dur", "x", "y", "z", "end", "ux", "uy", "uz", "length", "v_max", "a", "vp", "ta", "da")

    def __init__(self, phase: str, t0: float, p0: tuple, p1: tuple, v_max: float, accel: float) -> None:
        dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        length = sqrt(dx * dx + dy * dy + dz * dz)
        self.phase = phase
        self.t0 = t0                      # seconds after t_depart
        self.x, self.y, self.z = p0
        self.end = p1
        self.v_max = v_max
        inv = 1.0 / length if length else 0.0
        self.ux, self.uy, self.uz = dx * inv, dy * inv, dz * inv
        self.length = length
        self.a = accel
        vp = min(v_max, sqrt(accel * length))     # triangular when the leg is too short to reach v_max
        self.vp = vp
        self.ta = vp / accel
        self.da = 0.5 * vp * self.ta
        self.dur = 2.0 * self.ta + (length - 2.0 * self.da) / vp if vp else 0.0

    def arc(self, u: float) -> tuple[float, float]:
        """(arc position, speed) `u` seconds after the leg began, 0 <= u <= dur."""
        if u < self.ta:
            v = self.a * u
            return 0.5 * v * u, v
        left = self.dur - u
        if left < self.ta:
            v = self.a * left
            return self.length - 0.5 * v * left, v
        return self.da + self.vp * (u - self.ta), self.vp

    def reaches(self, p: tuple, s: float) -> bool:
        """Is `p` on the line of this leg, at arc position `s` or beyond?"""
        dx, dy, dz = p[0] - self.x, p[1] - self.y, p[2] - self.z
        along = dx * self.ux + dy * self.uy + dz * self.uz
        return (along >= s and abs(dx - along * self.ux) <= _EPS_M and abs(dy - along * self.uy) <= _EPS_M
                and abs(dz - along * self.uz) <= _EPS_M)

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

    __slots__ = ("volumes", "t_depart", "t_arrive", "cruise_iz", "start", "end", "_grid", "_legs", "_dur", "_rel",
                 "_now")

    def __init__(self, grid: Grid, legs: tuple, rel: np.ndarray, t_depart: int, cruise_iz: int,
                 start: tuple, end: tuple, duration: float, now: int | None) -> None:
        self._grid = grid
        self._legs = legs
        self._rel = rel                    # volumes with times relative to t_depart, unclipped; shared
        self._now = now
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

    @property
    def points(self) -> list[tuple[float, float, float]]:
        """The corners of the path, start and end included."""
        return [self.start, *(leg.end for leg in self._legs)]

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
        s, v = leg.arc(u)
        ux, uy, uz = leg.ux, leg.uy, leg.uz
        return (leg.x + ux * s, leg.y + uy * s, leg.z + uz * s, ux * v, uy * v, uz * v)

    def phase_at(self, t: float) -> str:
        """"ground" (not departed yet), "climb" (vertical move to the cruise layer), "cruise",
        "shift" (vertical move between cruise layers), "descend" or "done"."""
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
        return Route(self._grid, self._legs, self._rel, self.t_depart + dt, self.cruise_iz,
                     self.start, self.end, self._dur, now)

    def held(self, first: int = 0, last: int = 0) -> "Route":
        """The same route with the start pad's voxel claimed `first` ticks earlier and the end pad's voxel
        `last` ticks longer."""
        rel = self._rel.copy()
        for point, col, dt in ((self.start, 3, -first), (self.end, 4, last)):
            rel[(rel[:, :3] == self._grid.voxel_of(*point)).all(axis=1), col] += dt
        return Route(self._grid, self._legs, rel[np.argsort(rel[:, 3], kind="stable")], self.t_depart,
                     self.cruise_iz, self.start, self.end, self._dur, self._now)


def next_slot(lib, route: Route, now: int, max_delay: int) -> tuple[int | None, tuple | None]:
    """(smallest delay at which `lib.check` finds the route free, first conflict met); delay None if there is
    none within `max_delay`. (None, None) if the kernel refuses for another reason than a conflict.

    A conflict says until when its voxel is taken, and every delay up to there meets the same claim."""
    delay = 0
    first = starts = None
    while delay <= max_delay:
        code, conflicts = lib.check(route.shifted(delay, now).volumes)
        if code == 0:
            return delay, first
        if code != -EBUSY:
            return None, None
        if first is None:
            first = conflicts[0]
            rel = route._rel
            starts = dict(zip(route._grid.vids(rel).tolist(), (rel[:, 3] + route.t_depart).tolist()))
        delay = max(t1 - starts[vid] for vid, _, t1 in conflicts)
    return None, first


def _span(p, d, lo, hi) -> tuple[float, float] | None:
    """Range of u in [0, 1] in which p + u * d lies in the box lo..hi (any dimension); None if it never does."""
    u0, u1 = 0.0, 1.0
    for a, b, l, h in zip(p, d, lo, hi):
        if b:
            e0, e1 = (l - a) / b, (h - a) / b
            if e0 > e1:
                e0, e1 = e1, e0
            u0, u1 = max(u0, e0), min(u1, e1)
        elif a < l or a > h:
            return None
    return (u0, u1) if u0 <= u1 else None


def _cuts(p: tuple, q: tuple, rect: tuple) -> bool:
    """Does the line p..q pass through the inside of the rectangle? Along its side or through a corner is no."""
    x0, y0, x1, y1 = rect
    return _span(p, (q[0] - p[0], q[1] - p[1]), (x0 + _EPS_M, y0 + _EPS_M), (x1 - _EPS_M, y1 - _EPS_M)) is not None


def _length(points: list) -> float:
    return sum(hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))


def _around(p: tuple, q: tuple, rect: tuple) -> list[list]:
    """The shortest line p..q on either side of the rectangle, or the straight one if that misses it.
    p and q lie outside or on the edge."""
    if not _cuts(p, q, rect):
        return [[p, q]]
    x0, y0, x1, y1 = rect
    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]       # counter-clockwise: passes with the rectangle on the left
    dx, dy = q[0] - p[0], q[1] - p[1]
    ways = []
    for corners, sign in ((ring, -1.0), (ring[::-1], 1.0)):
        on = [sign * (dx * (c[1] - p[1]) - dy * (c[0] - p[0])) > 0.0 for c in corners]
        k = next(i for i in range(4) if on[i] and not on[i - 1])
        run = [corners[(k + i) % 4] for i in range(sum(on))]
        ways.append(min(([p, *run[i:j], q] for i in range(len(run)) for j in range(i + 1, len(run) + 1)
                         if not _cuts(p, run[i], rect) and not _cuts(run[j - 1], q, rect)), key=_length))
    return ways


def _slab(a: float, d: float, lo: np.ndarray, hi: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Parameter range(s) u with lo <= a + u * d <= hi; empty ranges have first > second."""
    if d > 0.0:
        return (lo - a) / d, (hi - a) / d
    if d < 0.0:
        return (hi - a) / d, (lo - a) / d
    inside = (lo <= a) & (a <= hi)
    return np.where(inside, -np.inf, np.inf), np.where(inside, np.inf, -np.inf)


def _shut(volumes: np.ndarray, closed) -> tuple | None:
    """The first closed box that holds one of the volumes while it is closed."""
    ix, iy, iz, t0, t1 = volumes.T
    for item in closed:
        (x0, y0, z0, x1, y1, z1), c0, c1 = item
        if ((t0 < c1) & (t1 > c0) & (ix >= x0) & (ix < x1) & (iy >= y0) & (iy < y1) & (iz >= z0) & (iz < z1)).any():
            return item
    return None


class RoutePlanner:
    def __init__(self, grid: Grid, static: np.ndarray, lib_cfg, layers=None) -> None:
        """`layers`: the cruise layers of a drone class (default: the grid's)."""
        self.grid = grid
        self.static = static
        self.layers = grid.cruise_layers if layers is None else tuple(int(iz) for iz in layers)
        self.cruise_speed = float(lib_cfg["cruise_speed"])
        self.column_speed = float(lib_cfg["column_speed"])
        self.r_buf = float(lib_cfg["r_buf_m"])
        self.t_buf = int(lib_cfg["t_buf"])
        self.accel = float(lib_cfg["plan_accel"])

    # ---- public ------------------------------------------------------------------------------------
    def plan(self, origin_xyz, dest_xyz, t_depart: int, speed=None, now=None, layer=None) -> Route | None:
        """Pad to pad, each at its own height (ground or roof). `layer=None`: heading rule with static
        fallback, None if every cruise layer is blocked. `layer=<iz>`: exactly that layer, no static test."""
        start = (float(origin_xyz[0]), float(origin_xyz[1]), float(origin_xyz[2]))
        end = (float(dest_xyz[0]), float(dest_xyz[1]), float(dest_xyz[2]))
        if layer is not None:
            legs = self._legs(start, end, int(layer), speed)
            return self._route(legs, self._tube(legs, start, True), t_depart, int(layer), start, end, now)
        return self._plan_free(start, end, True, t_depart, speed, now)

    def plan_from(self, pos_xyz, dest_xyz, t_depart: int, speed=None, now=None) -> Route | None:
        """From an airborne point: vertically to the cruise layer, then as `plan`."""
        start = (float(pos_xyz[0]), float(pos_xyz[1]), float(pos_xyz[2]))
        end = (float(dest_xyz[0]), float(dest_xyz[1]), float(dest_xyz[2]))
        return self._plan_free(start, end, False, t_depart, speed, now)

    def plan_path(self, points, t_depart: int, now=None) -> Route | None:
        """Along `points`, the first and the last being pads: vertical and horizontal legs, rest to rest.
        None if a voxel of the tube is static."""
        points = [(float(p[0]), float(p[1]), float(p[2])) for p in points]
        legs: list[_Leg] = []
        self._extend(legs, points[0], points[1:])
        tube = self._tube(legs, points[0], True, free=True)
        if tube is None:
            return None
        cruise_iz = next((int(leg.z // self.grid.sz) for leg in reversed(legs) if leg.phase == _CRUISE), -1)
        return self._route(tuple(legs), tube, t_depart, cruise_iz, points[0], points[-1], now)

    def plan_descent(self, pos_xyz, t_depart: int, now=None) -> Route:
        """Straight down from `pos_xyz` to the ground at column speed."""
        start = (float(pos_xyz[0]), float(pos_xyz[1]), float(pos_xyz[2]))
        end = (start[0], start[1], 0.0)
        leg = _Leg(_DESCEND, 0.0, start, end, self.column_speed, self.accel)
        legs = (leg,) if leg.length else ()
        return self._route(legs, self._tube(legs, start, False), t_depart, -1, start, end, now)

    def unimpeded_time(self, origin_xyz, dest_xyz, speed=None) -> float:
        """Duration of the pad-to-pad profile at the heading-rule layer, ignoring buildings."""
        start = (float(origin_xyz[0]), float(origin_xyz[1]), float(origin_xyz[2]))
        end = (float(dest_xyz[0]), float(dest_xyz[1]), float(dest_xyz[2]))
        iz = self.layers[self._sector(start, end)]
        return sum(leg.dur for leg in self._legs(start, end, iz, speed))

    def amend(self, route: Route, tau: float, now: int, closed, dest=None) -> list[Route]:
        """Other ends for a flight whose plan clock reads `tau`: the profile of `route` up to a corner the
        drone can still stop at, then clear of the `closed` boxes [((ix0, iy0, iz0, ix1, iy1, iz1), t0, t1)]
        and of buildings to the end of `route`, and to `dest` if given. Sorted by arrival; empty if there is
        no way or the drone is about to land. Volumes that are over at `now` are left out for good."""
        legs = route._legs
        brake = tau + _DECIDE_TICKS - route.t_depart      # the profile is kept at least up to here
        i = next((i for i, leg in enumerate(legs) if brake < leg.t0 + leg.dur), None)
        if i is None:
            return []
        leg = legs[i]
        u = max(brake - leg.t0, 0.0)
        rolling = u <= leg.dur - leg.ta                   # else it brakes for the end of the leg already
        s = leg.length
        if rolling:
            at, v = leg.arc(u)
            s = min(at + v * v / (2.0 * leg.a), s)
        if leg is legs[-1] and s == leg.length:
            return []
        corner = leg.end if s == leg.length else (leg.x + leg.ux * s, leg.y + leg.uy * s, leg.z + leg.uz * s)
        head = (legs[:i], leg, s, rolling, corner)

        # nearest layers first, from the one it flies in or is on its way to
        center = self.grid.layer_center_z
        z = corner[2] if leg.phase == _CRUISE or route.cruise_iz < 0 else center(route.cruise_iz)
        layers = sorted(self.layers, key=lambda iz: abs(center(iz) - z))
        closed = [item for item in closed if item[2] > now]
        ends = [route.end]
        if dest is not None:
            dest = (float(dest[0]), float(dest[1]), float(dest[2]))
            if dest != route.end:
                ends.append(dest)
        out = []
        for end in ends:
            sides = [0, 1]                                # not flown around yet: one way each is enough
            for iz in layers:
                found, box = self._bend(route, head, iz, [], end, now, closed)
                if found is not None:
                    out.append(found)
                elif box is not None and sides:
                    ways = self._detours(corner, end, box)
                    for side in [k for k in sides if k < len(ways)]:
                        found, _ = self._bend(route, head, iz, ways[side], end, now, closed)
                        if found is not None:
                            out.append(found)
                            sides = [k for k in sides if k != side] if len(ways) > 1 else []
        out.sort(key=lambda r: r.t_arrive)
        return out

    # ---- path --------------------------------------------------------------------------------------
    def _sector(self, start: tuple, end: tuple) -> int:
        """Index into `layers` by heading: the rule of Grid.cruise_layer_for_heading over the class's list."""
        return int(heading_deg(start, end) % 360.0 // 90.0) % len(self.layers)

    def _plan_free(self, start: tuple, end: tuple, pad_start: bool, t_depart: int, speed, now) -> Route | None:
        layers = self.layers
        first = self._sector(start, end)
        for k in range(len(layers)):
            iz = layers[(first + k) % len(layers)]
            legs = self._legs(start, end, iz, speed)
            tube = self._tube(legs, start, pad_start, free=True)
            if tube is not None:
                return self._route(legs, tube, t_depart, iz, start, end, now)
        return None

    def _extend(self, legs: list, p: tuple, points: list) -> None:
        """Appends the legs p -> points[0] -> ...; vertical ones are named by their place in the whole path."""
        t = legs[-1].t0 + legs[-1].dur if legs else 0.0
        for q in points:
            if q == p:
                continue
            if q[2] == p[2]:
                phase, v = _CRUISE, self.cruise_speed
            elif q[:2] == p[:2]:
                phase, v = _SHIFT if legs else _CLIMB, self.column_speed
            else:
                raise ValueError(f"leg {p} -> {q} is neither vertical nor horizontal")
            legs.append(_Leg(phase, t, p, q, v, self.accel))
            t += legs[-1].dur
            p = q
        if legs and legs[-1].phase != _CRUISE:
            legs[-1].phase = _DESCEND

    def _detours(self, corner: tuple, end: tuple, closed_box: tuple) -> list[list]:
        """Ways in plan view from over `corner` to over `end` around a closed box: one for each side, one in
        all if leaving the box is enough, none if the box reaches the edge of the world."""
        g = self.grid
        (ix0, iy0, _, ix1, iy1, _), _, _ = closed_box
        # clear by the nearest voxel centre line farther out than r_buf: a tube one voxel wide
        cx = (floor(self.r_buf / g.sx + 0.5) + 0.5) * g.sx
        cy = (floor(self.r_buf / g.sy + 0.5) + 0.5) * g.sy
        rect = x0, y0, x1, y1 = ix0 * g.sx - cx, iy0 * g.sy - cy, ix1 * g.sx + cx, iy1 * g.sy + cy
        wx, wy, _ = g.size_m

        def inside(p):
            return 0.0 <= p[0] <= wx and 0.0 <= p[1] <= wy

        def out(x, y):      # by the shortest side
            if not (x0 < x < x1 and y0 < y < y1):
                return x, y
            sides = [(x - x0, (x0, y)), (x1 - x, (x1, y)), (y - y0, (x, y0)), (y1 - y, (x, y1))]
            return min((side for side in sides if inside(side[1])), default=(0.0, None))[1]

        p, q = out(*corner[:2]), out(*end[:2])
        if p is None or q is None:
            return []
        return [way for way in _around(p, q, rect) if all(map(inside, way))]

    def _bend(self, route: Route, head: tuple, iz: int, way: list, end: tuple, now: int, closed: list):
        """`route` up to the corner in `head`, then in layer `iz` over the plan points `way` to `end`.
        (route, None), (None, the closed box in the way) or (None, None) for a building in the way."""
        kept, leg, s, rolling, corner = head
        h = self.grid.layer_center_z(iz)
        points = [(corner[0], corner[1], h), *((x, y, h) for x, y in way), (end[0], end[1], h), end]
        while points[0] == corner:
            points.pop(0)
        legs = list(kept)
        if rolling and leg.reaches(points[0], s):         # straight on: no stop at the corner
            corner = points.pop(0)
        if s or corner != head[4]:
            legs.append(_Leg(leg.phase, leg.t0, (leg.x, leg.y, leg.z), corner, leg.v_max, leg.a))
            if legs[-1].phase == _DESCEND:
                legs[-1].phase = _SHIFT if kept else _CLIMB
        self._extend(legs, corner, points)

        t_depart = route.t_depart
        box = self._enters(legs, t_depart, now, closed)
        if box is not None:
            return None, box
        # what lies more than t_buf behind the drone would be clipped anyway
        tube = self._tube(legs, route.start, True, free=True, since=float(now - t_depart - self.t_buf - 1))
        if tube is None:
            return None, None
        found = self._route(tuple(legs), tube, t_depart, iz, route.start, end, now)
        box = _shut(found.volumes, closed)
        return (found, None) if box is None else (None, box)

    def _enters(self, legs: list, t_depart: int, now: int, closed: list) -> tuple | None:
        """The first closed box the path itself is in, or above or below by less than r_buf, while it is
        closed: a cheap test before the exact one on the volumes."""
        g = self.grid
        for item in closed:
            (ix0, iy0, iz0, ix1, iy1, iz1), c0, c1 = item
            lo = (ix0 * g.sx, iy0 * g.sy, iz0 * g.sz - self.r_buf)
            hi = (ix1 * g.sx, iy1 * g.sy, iz1 * g.sz + self.r_buf)
            for leg in legs:
                n = leg.length
                span = _span((leg.x, leg.y, leg.z), (leg.ux * n, leg.uy * n, leg.uz * n), lo, hi)
                if span is not None:
                    t0, t1 = leg.times(np.array(span) * n).tolist()
                    if t_depart + t0 < c1 and t_depart + t1 >= max(c0, now):
                        return item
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
    def _tube(self, legs, start: tuple, pad_start: bool, free: bool = False, since: float = 0.0):
        """(ix, iy, iz, t_first, t_last) arrays: every voxel within r_buf of each leg and the times
        (seconds after departure) of the first and last touch. A voxel may appear once per leg.
        The end, and the start if `pad_start`, are landing points: the building under them is left out.
        `free`: None if a voxel is static. The path before `since` is left out."""
        if not legs:    # no movement: the ball around the start point
            legs = (_Leg(_DESCEND, 0.0, start, start, self.column_speed, self.accel),)
        parts = []
        for leg in legs:
            if leg.t0 + leg.dur < since:
                continue
            s_from = leg.arc(since - leg.t0)[0] if since > leg.t0 else 0.0
            if leg.phase == _CRUISE:
                ix, iy, iz, s0, s1 = self._cruise_voxels(leg, s_from)
            else:
                floor_z = 0.0
                if leg is legs[-1] and leg.uz <= 0.0:
                    floor_z = leg.end[2]
                elif pad_start and leg is legs[0] and leg.uz > 0.0:
                    floor_z = leg.z
                ix, iy, iz, s0, s1 = self._column_voxels(leg, s_from, int(floor_z // self.grid.sz))
            if free and self.static[ix, iy, iz].any():
                return None
            parts.append((ix, iy, iz, leg.times(s0), leg.times(s1)))
        if len(parts) == 1:
            return parts[0]
        return tuple(np.concatenate(col) for col in zip(*parts))

    def _column_voxels(self, leg: _Leg, s_from: float, pad_iz: int):
        """Vertical leg from arc position `s_from` -> (ix, iy, iz, s_first, s_last), without the static
        voxels below layer `pad_iz`."""
        g = self.grid
        static = self.static
        sx, sy, sz = g.sx, g.sy, g.sz
        r = self.r_buf + _EPS_M
        x, y, za, uz = leg.x, leg.y, leg.z, leg.uz
        zb = za + uz * leg.length
        z_from = za + uz * s_from
        lo, hi = (z_from, zb) if za <= zb else (zb, z_from)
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
                    if iz < pad_iz and static[ix, iy, iz]:
                        continue
                    a = max(iz * sz - rho, lo)
                    b = min((iz + 1) * sz + rho, hi)
                    if a > b:
                        continue
                    s0, s1 = (a - za) * uz, (b - za) * uz
                    rows.append((ix, iy, iz, s0, s1) if s0 <= s1 else (ix, iy, iz, s1, s0))
        arr = np.array(rows, dtype=np.float64).reshape(-1, 5)
        idx = arr[:, :3].astype(np.int64)
        return idx[:, 0], idx[:, 1], idx[:, 2], arr[:, 3], arr[:, 4]

    def _cruise_voxels(self, leg: _Leg, s_from: float):
        """Horizontal leg from arc position `s_from` -> (ix, iy, iz, s_first, s_last)."""
        g = self.grid
        sx, sy, sz = g.sx, g.sy, g.sz
        r = self.r_buf + _EPS_M
        ax, ay, h, ux, uy, length = leg.x, leg.y, leg.z, leg.ux, leg.uy, leg.length
        x_from = ax + ux * s_from
        bx = ax + ux * length

        # candidate columns: for every x slab, the y range of the part of the segment that can reach it
        i0 = max(floor((min(x_from, bx) - r) / sx), 0)
        i1 = min(floor((max(x_from, bx) + r) / sx), g.nx - 1)
        ixs = np.arange(i0, i1 + 1, dtype=np.int64)
        u0, u1 = _slab(ax, ux, ixs * sx - r, (ixs + 1) * sx + r)
        ya = ay + np.clip(u0, s_from, length) * uy
        yb = ay + np.clip(u1, s_from, length) * uy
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
            np.maximum(lo, s_from, out=lo)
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
        return Route(g, legs, rel, int(t_depart), cruise_iz, start, end, duration, now)
