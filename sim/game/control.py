"""Play mode: player walker & car bodies, follow camera, autopilot, take recorder & replay (mirrors `sim/game/control.js`)."""
from __future__ import annotations

import math
import re
from typing import Any

from sim.city.colliders import COLLIDERS
from sim.shared.math3d import Color, Quat, Vec3, clamp
from sim.sim.peds import _Ped
from sim.sim.traffic import _Car

FOOT_R = 0.28
WALK = 1.45
RUN = 2.55

PLAYER_KINDS = [
    "taxi2", "model3", "suv", "charger", "lincoln", "mercedes",
    "mini", "impala", "taxi", "van", "police", "nypd",
]

_TAXI_RE = re.compile(r"taxi")
_POLICE_RE = re.compile(r"police|nypd")
_TALL_RE = re.compile(r"van|truck|bus")
_MID_RE = re.compile(r"suv|nypd")
_HARD_HIT_RE = re.compile(r"kerb|wall|furniture")


def _wrap_pi(a: float) -> float:
    a = (a + math.pi) % (2.0 * math.pi)
    if a < 0.0:
        a += 2.0 * math.pi
    return a - math.pi


def _smooth01(x: float) -> float:
    x = clamp(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def _r5(v: float) -> float:
    return round(v * 1e5) / 1e5


def _r4(v: float) -> float:
    return round(v * 1e4) / 1e4


def _r3(v: float) -> float:
    return round(v * 1e3) / 1e3


def _paint_of(kind: str) -> int:
    if _TAXI_RE.search(kind):
        return 0xF7B500
    if _POLICE_RE.search(kind):
        return 0xF2F2F2
    return 0x1E2A3A


class _DummyEdge:
    __slots__ = ("cars",)

    def __init__(self) -> None:
        self.cars: set[Any] = set()


class _DirStub:
    __slots__ = ("dir",)

    def __init__(self, d: int) -> None:
        self.dir = d


class _Probe:
    def __init__(self, streamer: Any, traffic: Any, peds: Any) -> None:
        self.streamer = streamer
        self.traffic = traffic
        self.peds = peds
        self._v3 = Vec3()

    @staticmethod
    def in_park(x: float, z: float) -> bool:
        qx = x - 447.2
        qz = z - 82.2
        return abs(qx * 0.4848 - qz * 0.8746) < 2084.0 and abs(qx * 0.8746 + qz * 0.4848) < 451.0

    inPark = in_park

    def ground(self, x: float, z: float, fb: float | None = None) -> float | None:
        S = self.streamer
        s = S.surface_at(x, z) if (S and hasattr(S, "surface_at")) else None
        t = S.terrain_at(x, z) if S else None
        if self.in_park(x, z) and t is not None and math.isfinite(t):
            for b in (s, t):
                if b is None or not math.isfinite(b):
                    continue
                self._v3.set(x, b + 0.7, z)
                w = COLLIDERS.resolve(self._v3, 0.02, 0.1)
                wg = w.get("ground")
                if wg is not None and b - 0.05 < wg < b + 0.75:
                    return wg
            if s is not None and math.isfinite(s) and abs(s - t) < 0.6:
                return max(s, t)
            return t
        if s is not None and math.isfinite(s):
            return s
        if t is not None and math.isfinite(t):
            return max(t, 0.3) + 0.15
        return fb

    def info(self, x: float, z: float, tol: float = 0.05) -> dict[str, Any] | None:
        S = self.streamer
        if S and hasattr(S, "surface_info_at"):
            return S.surface_info_at(x, z, tol)
        return None

    def loaded(self, x: float, z: float) -> bool:
        return bool(self.streamer and self.streamer.terrain_at(x, z) is not None)

    def wall(self, x: float, y: float, z: float, r: float, h: float = 1.7) -> dict[str, Any]:
        self._v3.set(x, y, z)
        return COLLIDERS.resolve(self._v3, r, h)

    def barrier(self, x: float, z: float, r: float) -> bool:
        return COLLIDERS.barrier_at(x, z, r)

    def furniture(self, x: float, y: float, z: float, r: float) -> bool:
        return bool(self.peds and hasattr(self.peds, "_clear_at") and not self.peds._clear_at(x, z, y, r, False))

    def car_at(self, x: float, z: float, r: float, skip: Any = None) -> Any:
        T = self.traffic
        if not T or not hasattr(T, "_ov_near"):
            return None
        for oc in T._ov_near(x, z, r + 8.0):
            if oc is skip or not oc._pose:
                continue
            q = oc._pose
            h = T.car_half(oc)
            s = math.sin(q[3])
            c = math.cos(q[3])
            dx = x - q[0]
            dz = z - q[2]
            a = dx * s + dz * c
            b = dx * c - dz * s
            if abs(a) < h[1] + r and abs(b) < h[0] + r:
                return oc
        return None

    carAt = car_at


def make_probe(ctx: dict[str, Any] | None = None, *, streamer: Any = None, traffic: Any = None, peds: Any = None) -> _Probe:
    if isinstance(ctx, dict):
        streamer = ctx.get("streamer", streamer)
        traffic = ctx.get("traffic", traffic)
        peds = ctx.get("peds", peds)
    return _Probe(streamer, traffic, peds)


makeProbe = make_probe


def ped_slot(peds: Any, o: dict[str, Any] | None = None) -> _Ped | None:
    o = o or {}
    rig = peds.rig if peds else None
    if not rig or len(peds.peds) >= peds.cap:
        return None
    pool = getattr(rig, "pool", None) or ()
    k = int(o.get("k", 11))
    if pool:
        np_len = len(pool)
        skin = (((k % np_len) + np_len) % np_len + 0.5) / np_len
    else:
        skin = 0.37
    ped = _Ped()
    ped.manual = True
    ped.api = o.get("api") or "player"
    ped.player = True
    ped.v = WALK
    ped.phase = 0.25
    ped.idx = len(peds.peds)
    ped.skin = skin
    ped.build = 1.0
    ped.amp = 1.0
    ped.mask = int(o.get("mask", 0))
    ped.bagTone = 0.4
    ped.umbTone = 0.5
    ped.__percUid = o.get("uid") or "player"
    peds.peds.append(ped)
    col = Color(o.get("color", 0x2B3038))
    peds.mesh.set_color_at(ped.idx, col)
    ped.color = col.clone()
    peds.mesh.instance_color.needs_update = True
    rig.set_anim(ped.idx, ped.phase, WALK * 4.4, 1.0, skin)
    rig.set_style(ped.idx, ped.mask, ped.bagTone, ped.umbTone)
    if hasattr(rig, "set_pose"):
        rig.set_pose(ped.idx, 0)
    peds.mesh.count = len(peds.peds)
    return ped


pedSlot = ped_slot


def car_slot(traffic: Any, kind: str, color: int) -> _Car | None:
    pool = traffic.pools.get(kind) if (traffic and traffic.pools) else None
    if not pool or pool.n >= pool.cap:
        return None
    car = _Car(_DummyEdge(), 0.0, 1, 0, 0.0, kind, color, pool.n)
    pool.n += 1
    car.api = "player"
    car.manual = True
    car.player = True
    car.laneF = 0.0
    car._lfv = 0.0
    car.__percUid = "player"
    c = Color(color)
    pool.mb.set_color_at(car.idx, c)
    pool.mb.instance_color.needs_update = True
    cnt = max(pool.mb.count, pool.n)
    pool.mb.count = pool.md.count = cnt
    for m in pool.mx:
        m.count = cnt
    traffic.cars.append(car)
    return car


carSlot = car_slot


def pick_kind(traffic: Any, want: str | None = None) -> str | None:
    P = traffic.pools if traffic else {}
    if want and want in P:
        return want
    for k in PLAYER_KINDS:
        if k in P:
            return k
    return next(iter(P.keys()), None) if P else None


pickKind = pick_kind


def _nearest_edge(traffic: Any, x: float, z: float, max_dist: float = 12.0, ux: float = 0.0, uz: float = 0.0) -> dict[str, Any] | None:
    best = None
    bd = max_dist * max_dist
    has_dir = bool(ux or uz)
    for e in traffic.edges.values():
        if e.minor:
            continue
        P = e.pts
        for i in range(1, len(P)):
            ax, az = P[i - 1][0], P[i - 1][2]
            bx, bz = P[i][0], P[i][2]
            if x < min(ax, bx) - max_dist or x > max(ax, bx) + max_dist or z < min(az, bz) - max_dist or z > max(az, bz) + max_dist:
                continue
            dx = bx - ax
            dz = bz - az
            L2 = dx * dx + dz * dz or 1e-9
            L = math.sqrt(L2)
            if has_dir and abs(dx * ux + dz * uz) < 0.85 * L:
                continue
            t = clamp(((x - ax) * dx + (z - az) * dz) / L2, 0.0, 1.0)
            qx = ax + dx * t
            qz = az + dz * t
            d2 = (x - qx) ** 2 + (z - qz) ** 2
            if d2 < bd:
                bd = d2
                best = {"e": e, "d": e.cum[i - 1] + L * t, "dist": math.sqrt(d2)}
    return best


def snap_to_lane(traffic: Any, car: _Car, x: float, z: float, h: float, max_dist: float = 8.0) -> bool:
    ne = _nearest_edge(traffic, x, z, max_dist)
    if not ne:
        return False
    e = ne["e"]
    s = traffic.sample_edge(e, ne["d"])
    dir_s = 1 if (math.sin(h) * s.dirx + math.cos(h) * s.dirz) >= 0.0 else -1
    hx = s.dirx * dir_s
    hz = s.dirz * dir_s
    lat = -(x - s.x) * hz + (z - s.z) * hx
    nl = e.lanes if e.oneway != 0 else max(1, e.lanes // 2)
    lane = 0
    bl = 1e9
    dst = _DirStub(dir_s)
    for k in range(nl):
        o = traffic._lane_offset_at(e, dst, k)
        diff = abs(o - lat)
        if diff < bl:
            bl = diff
            lane = k
    if car.e is not None and car.e is not e and hasattr(car.e, "cars"):
        car.e.cars.discard(car)
    car.e = e
    car.d = ne["d"]
    car.dir = dir_s
    car.lane = lane
    car.laneF = float(lane)
    e.cars.add(car)
    return True


snapToLane = snap_to_lane


def lane_pose_near(traffic: Any, x: float, z: float, max_dist: float = 60.0, h: float | None = None) -> dict[str, float] | None:
    ne = (_nearest_edge(traffic, x, z, max_dist, math.sin(h), math.cos(h)) if h is not None else None) or _nearest_edge(traffic, x, z, max_dist)
    if not ne:
        return None
    e = ne["e"]
    dir_s = e.oneway if e.oneway != 0 else 1
    if e.oneway == 0 and h is not None:
        sm = traffic.sample_edge(e, ne["d"])
        dir_s = 1 if (math.sin(h) * sm.dirx + math.cos(h) * sm.dirz) >= 0.0 else -1
    d = clamp(ne["d"], 2.0, e.len - 2.0)
    a = traffic.sample_edge(e, d - 1.5)
    b = traffic.sample_edge(e, d + 1.5)
    s = traffic.sample_edge(e, d)
    hx = (b.x - a.x) * dir_s
    hz = (b.z - a.z) * dir_s
    hl = math.hypot(hx, hz) or 1.0
    hx /= hl
    hz /= hl
    nl = e.lanes if e.oneway != 0 else max(1, e.lanes // 2)
    off = traffic._lane_offset_at(e, _DirStub(dir_s), (nl - 1) // 2 if e.oneway != 0 else 0)
    return {"x": s.x - hz * off, "z": s.z + hx * off, "h": math.atan2(hx, hz)}


lanePoseNear = lane_pose_near


def lane_route(traffic: Any, pts: list[list[float]], lane: Any = 0, step: float = 4.0) -> list[list[float]]:
    out: list[list[float]] = []
    for k in range(1, len(pts)):
        ax, az = pts[k - 1]
        bx, bz = pts[k]
        L = math.hypot(bx - ax, bz - az)
        n = max(1, round(L / step))
        i0 = 0 if k == 1 else 1
        ux = (bx - ax) / (L or 1.0)
        uz = (bz - az) / (L or 1.0)
        for i in range(i0, n + 1):
            x = ax + (bx - ax) * i / n
            z = az + (bz - az) * i / n
            ne = _nearest_edge(traffic, x, z, 25.0, ux, uz)
            if not ne:
                out.append([x, z])
                continue
            e = ne["e"]
            sm = traffic.sample_edge(e, ne["d"])
            dir_s = 1 if (bx - ax) * sm.dirx + (bz - az) * sm.dirz >= 0.0 else -1
            nl = e.lanes if e.oneway != 0 else max(1, e.lanes // 2)
            li = 0 if lane == "inner" else int(clamp(nl - 1 - lane, 0, nl - 1))
            off = traffic._lane_offset_at(e, _DirStub(dir_s), li)
            hx = sm.dirx * dir_s
            hz = sm.dirz * dir_s
            out.append([sm.x - hz * off, sm.z + hx * off])
    n_out = len(out)
    sm2: list[list[float]] = []
    for i, p in enumerate(out):
        if i == 0 or i == n_out - 1:
            sm2.append(p)
        else:
            sx = sz = 0.0
            c = 0
            for j in range(max(0, i - 2), min(n_out, i + 3)):
                sx += out[j][0]
                sz += out[j][1]
                c += 1
            sm2.append([sx / c, sz / c])
    return sm2


laneRoute = lane_route


def set_ghosts(peds: Any, lst: list[dict[str, Any]] | None) -> None:
    if peds is None:
        return
    peds._ghosts = lst or []


setGhosts = set_ghosts


def lens_ghosts(cam: Any, b: Any) -> list[dict[str, Any]]:
    cx = cam.x if hasattr(cam, "x") else cam[0]
    cz = cam.z if hasattr(cam, "z") else cam[2]
    dx = b.x - cx
    dz = b.z - cz
    L = math.hypot(dx, dz)
    if L < 1.2 or L > 9.0:
        return []
    return [
        {
            "_x": cx + dx * f,
            "_y": b.y,
            "_z": cz + dz * f,
            "_vx": b.vx or 0.0,
            "_vz": b.vz or 0.0,
            "yaw": b.h,
            "idx": -1 - i,
            "stand": 0,
            "ghost": True,
        }
        for i, f in enumerate((0.0, 0.25, 0.5, 0.75))
    ]


lensGhosts = lens_ghosts


class WalkerBody:
    def __init__(self, P: _Probe, o: dict[str, Any] | None = None) -> None:
        o = o or {}
        self.P = P
        self.o = o
        self.x = float(o.get("x", 0.0))
        self.z = float(o.get("z", 0.0))
        self.y = float(P.ground(self.x, self.z, o.get("y", 4.0)) or 4.0)
        self.h = float(o.get("h", 0.0))
        self.vx = 0.0
        self.vz = 0.0
        self.v = 0.0
        self.ped: _Ped | None = o.get("ped")
        self.hidden = False
        self.offFoot = False
        self.hits = 0
        self.lastHit: str | None = None
        self._inBarrier = False
        self._counted = False

    def ensure(self) -> _Ped | None:
        peds = self.P.peds
        if not peds:
            return None
        if self.ped is not None and 0 <= self.ped.idx < len(peds.peds) and peds.peds[self.ped.idx] is self.ped:
            return self.ped
        if self.o.get("ped") is not None:
            return None
        self.ped = ped_slot(peds, self.o)
        if self.ped is not None and not self._counted:
            peds.apiCount += 1
            self._counted = True
        return self.ped

    def teleport(self, x: float, z: float, h: float | None = None) -> None:
        self.x = x
        self.z = z
        if h is not None:
            self.h = h
        self.vx = self.vz = self.v = 0.0
        g = self.P.ground(x, z, None)
        if g is not None:
            self.y = g

    def blocked_at(self, x: float, z: float) -> dict[str, Any] | None:
        P = self.P
        w = P.wall(x, self.y + 0.6, z, FOOT_R, 1.2)
        if w.get("wall"):
            return {"push": (w["pushX"], w["pushZ"])}
        if P.furniture(x, self.y, z, FOOT_R):
            return {"solid": True}
        if not self._inBarrier and P.barrier(x, z, FOOT_R):
            return {"solid": True}
        if P.car_at(x, z, FOOT_R):
            return {"solid": True}
        g = P.ground(x, z, None)
        if g is not None and g - self.y > 0.45:
            return {"solid": True}
        return None

    blockedAt = blocked_at

    def step(self, c: dict[str, Any], dt: float) -> None:
        if not (dt > 0.0):
            return
        cdx = float(c.get("dx") or 0.0)
        cdz = float(c.get("dz") or 0.0)
        dl = math.hypot(cdx, cdz)
        cspeed = c.get("speed")
        sp = clamp(WALK if cspeed is None else float(cspeed), 0.0, 3.2) if dl > 1e-6 else 0.0
        ux = cdx / dl if dl > 1e-6 else 0.0
        uz = cdz / dl if dl > 1e-6 else 0.0
        ax = ux * sp - self.vx
        az = uz * sp - self.vz
        al = math.hypot(ax, az)
        amax = (4.5 if sp > 0.05 else 7.0) * dt
        if al > amax:
            self.vx += (ax / al) * amax
            self.vz += (az / al) * amax
        else:
            self.vx += ax
            self.vz += az
        if sp > 0.05:
            want = math.atan2(ux, uz)
            d = _wrap_pi(want - self.h)
            m = 7.3 * dt
            self.h = _wrap_pi(self.h + (d if abs(d) <= m else (m if d > 0.0 else -m)))
        nx = self.x + self.vx * dt
        nz = self.z + self.vz * dt
        self._inBarrier = bool(self.P.barrier(self.x, self.z, FOOT_R))
        if abs(self.vx) + abs(self.vz) > 1e-5:
            b = self.blocked_at(nx, nz)
            if b and "push" in b:
                nx += b["push"][0]
                nz += b["push"][1]
                b = self.blocked_at(nx, nz)
            if b:
                if not self.blocked_at(nx, self.z):
                    nz = self.z
                    self.vz *= 0.3
                elif not self.blocked_at(self.x, nz):
                    nx = self.x
                    self.vx *= 0.3
                else:
                    nx = self.x
                    nz = self.z
                    self.vx = self.vz = 0.0
                self.hits += 1
        self.vx = (nx - self.x) / dt
        self.vz = (nz - self.z) / dt
        self.x = nx
        self.z = nz
        self.v = math.hypot(self.vx, self.vz)
        g = self.P.ground(self.x, self.z, None)
        if g is not None:
            self.y = g if g > self.y else self.y + (g - self.y) * min(1.0, dt * 14.0)
        si = self.P.info(self.x, self.z, 0.1)
        self.offFoot = bool(si and si.get("road"))

    def place(self, _dt: float = 0.0) -> None:
        p = self.ensure()
        if p is None:
            return
        peds = self.P.peds
        rig = peds.rig
        s = 0.0001 if self.hidden else 1.0
        peds.mesh.set_matrix_trs_y(p.idx, self.x, self.y, self.z, self.h, s)
        peds.mesh.instance_matrix.needs_update = True
        p.yaw = self.h
        p.v = max(0.3, self.v)
        p._x = self.x
        p._y = self.y
        p._z = self.z
        p._vx = self.vx
        p._vz = self.vz
        if hasattr(rig, "st") and isinstance(rig.st, dict) and "speed" in rig.st:
            rig.st["speed"][p.idx] = max(0.3, self.v)
        rig.set_amp(p.idx, 1.0 if self.v > 0.12 else 0.0)
        T = self.P.traffic
        if T and self.offFoot:
            if T._crossers is None:
                T._crossers = []
            T._crossers.extend((self.x, self.z))

    def release(self) -> None:
        peds = self.P.peds
        if self.ped is not None and peds and 0 <= self.ped.idx < len(peds.peds) and peds.peds[self.ped.idx] is self.ped and not self.o.get("ped"):
            peds._remove(self.ped.idx)
            if self._counted:
                peds.apiCount = max(0, peds.apiCount - 1)
                self._counted = False
        self.ped = None

    def pose(self) -> list[float]:
        return [self.x, self.y, self.z, self.h, self.v, 1 if self.hidden else 0]


class CarBody:
    def __init__(self, P: _Probe, o: dict[str, Any] | None = None) -> None:
        o = o or {}
        self.P = P
        self.o = o
        self.car: _Car | None = o.get("car")
        self.kind = self.car.kind if self.car else pick_kind(P.traffic, o.get("kind"))
        self.x = float(o.get("x", 0.0))
        self.z = float(o.get("z", 0.0))
        self.h = float(o.get("h", 0.0))
        self.y = float(P.ground(self.x, self.z, o.get("y", 4.0)) or 4.0)
        self.v = 0.0
        self.steer = 0.0
        self.yawRate = 0.0
        self.hits = 0
        self.lastHit: str | None = None
        self._counted = False
        hh = P.traffic.car_half({"kind": self.kind}) if (P.traffic and self.kind) else (0.95, 2.4)
        self.hw = float(hh[0])
        self.hl = float(hh[1])
        self.wb = max(2.3, self.hl * 2.0 * 0.58)
        vd = P.traffic.vehDims.get(self.kind) if (P.traffic and P.traffic.vehDims and self.kind) else None
        if vd:
            self.ht = float(vd[1])
        elif self.kind and _TALL_RE.search(self.kind):
            self.ht = 2.4
        elif self.kind and _MID_RE.search(self.kind):
            self.ht = 1.75
        else:
            self.ht = 1.47

    def ensure(self) -> _Car | None:
        T = self.P.traffic
        if not T or not self.kind:
            return None
        if self.car is not None and self.car in T.cars:
            return self.car
        if self.o.get("car") is not None:
            return None
        col = self.o.get("color")
        self.car = car_slot(T, self.kind, _paint_of(self.kind) if col is None else col)
        if self.car is not None and not self._counted:
            T.apiCount += 1
            self._counted = True
        return self.car

    def teleport(self, x: float, z: float, h: float | None = None) -> None:
        self.x = x
        self.z = z
        if h is not None:
            self.h = h
        self.v = self.steer = self.yawRate = 0.0
        g = self.P.ground(x, z, None)
        if g is not None:
            self.y = g

    def blocked_at(self, x: float, z: float, h: float) -> str | None:
        P = self.P
        s = math.sin(h)
        c = math.cos(h)
        hl, hw = self.hl, self.hw
        pts = (
            (hl - 0.15, hw - 0.12),
            (hl - 0.15, -hw + 0.12),
            (-hl + 0.15, hw - 0.12),
            (-hl + 0.15, -hw + 0.12),
            (hl - 0.05, 0.0),
            (-hl + 0.05, 0.0),
            (0.0, hw - 0.1),
            (0.0, -hw + 0.1),
        )
        for a, b in pts:
            px = x + s * a + c * b
            pz = z + c * a - s * b
            si = P.info(px, pz, 0.02)
            if si and not si.get("road"):
                return "kerb"
        ny = max(2, round(hl / 0.6))
        nx = max(1, round(hw / 0.6))
        out: list[tuple[float, float]] = []
        for i in range(-ny, ny + 1):
            a = (i / ny) * hl
            out.append((a, hw))
            out.append((a, -hw))
        for j in range(-nx + 1, nx):
            b = (j / nx) * hw
            out.append((hl, b))
            out.append((-hl, b))
        for a, b in out:
            px = x + s * a + c * b
            pz = z + c * a - s * b
            if P.wall(px, self.y + 0.25, pz, 0.12, 1.2).get("wall"):
                return "wall"
            if P.furniture(px, self.y, pz, 0.12):
                return "furniture"
        T = P.traffic
        if T:
            for oc in T._ov_near(x, z, hl + 8.0):
                if oc is not self.car and oc._pose and T._ov_hit(x, z, h, hw, hl, oc):
                    return "car"
        peds = P.peds
        if peds:
            r2 = (hl + 1.0) ** 2
            for w in peds.peds:
                if w._x is None or w.player or w.seat is not None:
                    continue
                dx = w._x - x
                dz = w._z - z
                if dx * dx + dz * dz > r2 or abs((w._y if w._y is not None else self.y) - self.y) > 1.5:
                    continue
                a = dx * s + dz * c
                b = dx * c - dz * s
                if abs(a) < hl + 0.25 and abs(b) < hw + 0.25:
                    return "walker"
        return None

    blockedAt = blocked_at

    def step(self, c: dict[str, Any], dt: float) -> None:
        if not (dt > 0.0):
            return
        thr = clamp(float(c.get("throttle") or 0.0), 0.0, 1.0)
        brk = clamp(float(c.get("brake") or 0.0), 0.0, 1.0)
        st = clamp(float(c.get("steer") or 0.0), -1.0, 1.0)
        hb = bool(c.get("hand_brake"))
        gear = -1 if c.get("reverse") else 1
        v = self.v
        vmax = 33.0 if gear > 0 else 7.0
        acc = 0.0
        if v * gear >= -0.3:
            acc = gear * thr * 4.3 * (1.0 - min(1.0, abs(v) / vmax) ** 1.6)
        dec = brk * 9.0 + (7.5 if hb else 0.0) + 0.16 + 0.00042 * v * v
        if v * gear < -0.3:
            dec += thr * 8.0
        v += acc * dt
        sv = 1.0 if v > 0.0 else (-1.0 if v < 0.0 else 0.0)
        dv = dec * dt
        if abs(v) <= dv:
            v = v if abs(acc) > dec else 0.0
        else:
            v = v - sv * dv
        self.v = v
        lock = (34.0 - 29.0 * _smooth01(abs(v) / 28.0)) * (math.pi / 180.0)
        want = -st * lock
        ds = want - self.steer
        mr = 2.8 * dt
        self.steer += ds if abs(ds) <= mr else (mr if ds > 0.0 else -mr)
        w = (v / self.wb) * math.tan(self.steer)
        grip = 6.5 if (hb and abs(v) > 4.0) else 8.5
        wmax = grip / max(1.0, abs(v))
        if hb and abs(v) > 4.0:
            w *= 1.35
        lim = wmax * (1.5 if hb else 1.0)
        w = clamp(w, -lim, lim)
        self.yawRate = w
        nh = _wrap_pi(self.h + w * dt)
        nx = self.x + math.sin(nh) * v * dt
        nz = self.z + math.cos(nh) * v * dt
        if abs(v) > 1e-4 or abs(w) > 1e-5:
            hit = self.blocked_at(nx, nz, nh)
            if hit and not self.blocked_at(self.x, self.z, self.h):
                if not self.blocked_at(self.x, self.z, nh):
                    self.h = nh
                self.v = -0.25 * v if abs(v) > 2.5 else 0.0
                self.hits += 1
                self.lastHit = hit
            else:
                self.x = nx
                self.z = nz
                self.h = nh
        g = self.P.ground(self.x, self.z, None)
        if g is not None:
            self.y += (g - self.y) * min(1.0, dt * 12.0)

    def place(self, dt: float) -> None:
        car = self.ensure()
        if car is None:
            return
        T = self.P.traffic
        car.v = abs(self.v)
        T._place_car(car, self.x, self.y + 0.002, self.z, self.h, max(dt, 1e-3))
        if dt > 0.0:
            snap_to_lane(T, car, self.x, self.z, self.h, 8.0)

    def release(self) -> None:
        T = self.P.traffic
        if self.car is not None and T and not self.o.get("car"):
            if self.car in T.cars:
                T._remove(T.cars.index(self.car))
            if self._counted:
                T.apiCount = max(0, T.apiCount - 1)
                self._counted = False
        self.car = None

    def pose(self) -> list[float]:
        return [self.x, self.y, self.z, self.h, self.v, self.steer]


class FollowCam:
    def __init__(self, engine: Any, P: _Probe) -> None:
        self.engine = engine
        self.P = P
        self.yaw = 0.0
        self.pitch = -0.12
        self.boom = 3.3
        self.mode = "third"
        self.head: float | None = None
        self.orbit = 0.0
        self.orbitT = 0.0
        self.auto = True
        self.idleT = 9.0
        self.fov0 = float(engine.camera.fov)
        self.pos = Vec3()
        self.lag = Vec3()

    def look(self, dx: float, dy: float) -> None:
        if self.mode == "chase":
            self.orbit = _wrap_pi(self.orbit - dx * 0.0025)
            self.orbitT = 0.0
        else:
            self.yaw = _wrap_pi(self.yaw - dx * 0.0022)
        self.pitch = clamp(self.pitch - dy * 0.0022, -1.2, 0.9)
        self.idleT = 0.0

    def _apply(self, pos: Vec3, yaw: float, pitch: float, roll: float = 0.0, fov: float | None = None) -> None:
        cam = self.engine.camera
        cam.position.copy(pos)
        cam.rotation.set(0.0, 0.0, 0.0)
        cam.rotate_y(yaw)
        cam.rotate_x(pitch)
        if roll:
            cam.rotate_z(roll)
        f = self.fov0 if fov is None else float(fov)
        if abs(cam.fov - f) > 0.01:
            cam.fov = f
            cam.update_projection_matrix()
        cam.update_matrix_world()
        self.pos.copy(pos)

    def _clear(self, target: Vec3, pos: Vec3) -> Vec3:
        d = Vec3().sub_vectors(pos, target)
        L = d.length()
        if L < 0.3:
            return pos
        d.divide_scalar(L)
        hit = COLLIDERS.raycast(target, d, L)
        if hit is not None and hit["dist"] < L:
            pos.copy(target).add_scaled_vector(d, max(0.5, hit["dist"] - 0.3))
        g = self.P.ground(pos.x, pos.z, None)
        if g is not None and pos.y < g + 0.35:
            pos.y = g + 0.35
        return pos

    def walker(self, b: WalkerBody, dt: float) -> None:
        portrait = self.engine.camera.aspect < 1.0
        self.idleT += dt
        if (self.auto or (self.idleT > 1.5 and abs(_wrap_pi(b.h + math.pi - self.yaw)) < 1.0)) and b.v > 0.3 and self.mode == "third":
            k = 1.0 - math.exp(-dt / 0.9)
            self.yaw = _wrap_pi(self.yaw + _wrap_pi(b.h + math.pi - self.yaw) * k)
            self.pitch += ((0.0 if portrait else -0.1) - self.pitch) * k * 0.5
        if self.mode == "first":
            b.hidden = True
            pos = Vec3(b.x - math.sin(self.yaw) * 0.12, b.y + 1.63, b.z - math.cos(self.yaw) * 0.12)
            self._apply(pos, self.yaw, self.pitch, 0.0, 74.0 if portrait else self.fov0)
            return
        b.hidden = False
        target = Vec3(b.x, b.y + (1.4 if portrait else 1.55), b.z)
        cp = math.cos(self.pitch)
        boom = self.boom * (1.3 if portrait else 1.0)
        f = Vec3(-math.sin(self.yaw) * cp, math.sin(self.pitch), -math.cos(self.yaw) * cp)
        r = Vec3(math.cos(self.yaw), 0.0, -math.sin(self.yaw)).multiply_scalar(0.0 if portrait else 0.35)
        pos = target.clone().add_scaled_vector(f, -boom).add(r)
        self._clear(target, pos)
        self._apply(pos, self.yaw, self.pitch, 0.0, 70.0 if portrait else self.fov0)

    def car(self, b: CarBody, dt: float) -> None:
        portrait = self.engine.camera.aspect < 1.0
        self.idleT += dt
        if self.head is None:
            self.head = b.h
        k = 1.0 - math.exp(-dt / 0.35)
        self.head = _wrap_pi(self.head + _wrap_pi(b.h - self.head) * k)
        self.orbitT += dt
        if self.orbitT > 1.2:
            self.orbit *= math.exp(-dt * 2.5)
        if self.mode == "bonnet":
            car = b.car
            pitch = car._pitch if car else 0.0
            roll = car._roll if car else 0.0
            fx = math.sin(b.h)
            fz = math.cos(b.h)
            pos = Vec3(b.x + fx * b.hl * 0.42, b.y + b.ht + 0.08, b.z + fz * b.hl * 0.42)
            self._apply(pos, b.h + math.pi, -0.035 - pitch, -roll, 72.0 if portrait else self.fov0 + 4.0)
            return
        hd = self.head + self.orbit
        D = b.hl + (6.6 if portrait else 5.4)
        H = b.ht + (1.55 if portrait else 1.05)
        fx = math.sin(hd)
        fz = math.cos(hd)
        target = Vec3(b.x + math.sin(b.h) * 2.5, b.y + b.ht * 0.75, b.z + math.cos(b.h) * 2.5)
        pos = Vec3(b.x - fx * D, b.y + H, b.z - fz * D)
        self._clear(Vec3(b.x, b.y + b.ht, b.z), pos)
        dx = target.x - pos.x
        dy = target.y - pos.y
        dz = target.z - pos.z
        yaw = math.atan2(-dx, -dz)
        pitch = math.atan2(dy, math.hypot(dx, dz))
        fov = (64.0 if portrait else self.fov0) + clamp(abs(b.v) * 0.3, 0.0, 8.0)
        self._apply(pos, yaw, pitch, 0.0, fov)


class Autopilot:
    def __init__(self, route: dict[str, Any]) -> None:
        self.r = route
        self.i = 1
        self.done = False
        self.t = 0.0
        self._h0 = 0
        self._pin = 0.0
        self._back = 0.0
        self._st0 = 0.0

    def _seg(self, px: float, pz: float) -> None:
        P = self.r["pts"]
        while self.i < len(P) - 1:
            a, b = P[self.i - 1], P[self.i]
            dx = b[0] - a[0]
            dz = b[1] - a[1]
            L2 = dx * dx + dz * dz or 1e-9
            if ((px - a[0]) * dx + (pz - a[1]) * dz) / L2 < 1.0:
                break
            self.i += 1

    def _ahead(self, px: float, pz: float, ahead: float) -> tuple[float, float, int]:
        P = self.r["pts"]
        a, b = P[self.i - 1], P[self.i]
        dx = b[0] - a[0]
        dz = b[1] - a[1]
        L = math.hypot(dx, dz) or 1e-9
        t = clamp(((px - a[0]) * dx + (pz - a[1]) * dz) / (L * L), 0.0, 1.0)
        rem = ahead
        j = self.i
        cx = a[0] + dx * t
        cz = a[1] + dz * t
        seg_left = L * (1.0 - t)
        while rem > seg_left and j < len(P) - 1:
            rem -= seg_left
            cx, cz = P[j][0], P[j][1]
            j += 1
            seg_left = math.hypot(P[j][0] - cx, P[j][1] - cz)
        ex = P[j][0] - cx
        ez = P[j][1] - cz
        el = math.hypot(ex, ez) or 1e-9
        u = min(rem, el) / el
        return cx + ex * u, cz + ez * u, j

    def _left(self, px: float, pz: float) -> float:
        P = self.r["pts"]
        s = math.hypot(P[self.i][0] - px, P[self.i][1] - pz)
        for j in range(self.i + 1, len(P)):
            s += math.hypot(P[j][0] - P[j - 1][0], P[j][1] - P[j - 1][1])
        return s

    def walk(self, b: WalkerBody, dt: float) -> dict[str, float]:
        self.t += dt
        self._seg(b.x, b.z)
        left = self._left(b.x, b.z)
        if left < 0.4:
            self.done = True
            return {"dx": 0.0, "dz": 0.0, "speed": 0.0}
        tx, tz, _ = self._ahead(b.x, b.z, 1.6)
        base_sp = float(self.r.get("speed") or WALK)
        stop_f = 1.0 if self.r.get("stopAtEnd") is False else min(1.0, left / 1.2 + 0.25)
        sp = base_sp * min(1.0, self.t / 0.6) * stop_f
        return {"dx": tx - b.x, "dz": tz - b.z, "speed": sp}

    def drive(self, b: CarBody, dt: float, P: _Probe | None) -> dict[str, Any]:
        self.t += dt
        if b.hits != self._h0:
            self._h0 = b.hits
            self._pin += 1.0
        else:
            self._pin = max(0.0, self._pin - 0.25)
        if self._pin > 12.0 and not (self._back > 0.0) and _HARD_HIT_RE.search(b.lastHit or ""):
            self._back = 1.0
            self._pin = 0.0
        if self._back > 0.0:
            self._back -= dt
            return {"throttle": 0.5, "brake": 0.0, "steer": -self._st0, "hand_brake": False, "reverse": True}
        self._seg(b.x, b.z)
        v = abs(b.v)
        left = self._left(b.x, b.z)
        if left < 1.5 and v < 0.3:
            self.done = True
        Ld = 5.5 + 0.55 * v
        tx, tz, _ = self._ahead(b.x, b.z, Ld)
        dx = tx - b.x
        dz = tz - b.z
        alpha = _wrap_pi(math.atan2(dx, dz) - b.h)
        k = (2.0 * math.sin(alpha)) / max(1.0, math.hypot(dx, dz))
        delta = math.atan(k * b.wb)
        lock = (34.0 - 29.0 * _smooth01(v / 28.0)) * (math.pi / 180.0)
        steer = clamp(-delta / lock, -1.0, 1.0)
        self._st0 = steer
        vt = float(self.r.get("speed") or 11.0)
        fx, fz, _ = self._ahead(b.x, b.z, 12.0 + v)
        gx, gz, _ = self._ahead(b.x, b.z, 22.0 + v * 1.2)
        turn = abs(_wrap_pi(math.atan2(gx - fx, gz - fz) - math.atan2(fx - b.x, fz - b.z)))
        if turn > 0.15:
            vt = min(vt, max(4.0, math.sqrt(26.0 / max(0.05, turn))))
        vt = min(vt, math.sqrt(max(0.0, 2.0 * 2.2 * (left - 2.0))))
        if P and P.traffic:
            T = P.traffic
            for d in (1.2, 2.5, 4.0, 6.0, 8.5, 11.5, 15.0, 19.5, 25.0):
                ax, az, _ = self._ahead(b.x, b.z, d)
                cx, cz, _ = self._ahead(b.x, b.z, d + 1.0)
                hh = math.atan2(cx - ax, cz - az)
                hit = False
                for oc in T._ov_near(ax, az, b.hl + 8.0):
                    if oc is not b.car and oc._pose and T._ov_hit(ax, az, hh, b.hw + 0.25, b.hl + 0.4, oc):
                        hit = True
                        break
                if (not hit) and P.peds:
                    r2 = (b.hl + 1.5) ** 2
                    sa = math.sin(hh)
                    ca = math.cos(hh)
                    for w in P.peds.peds:
                        if w._x is None or w.player or w.ghost:
                            continue
                        ox = w._x - ax
                        oz = w._z - az
                        if ox * ox + oz * oz > r2:
                            continue
                        u = ox * sa + oz * ca
                        vv = ox * ca - oz * sa
                        if abs(u) < b.hl + 0.6 and abs(vv) < b.hw + 0.7:
                            hit = True
                            break
                if hit:
                    vt = min(vt, math.sqrt(max(0.0, 6.0 * (d - 1.6))))
                    break
            s_h = math.sin(b.h)
            c_h = math.cos(b.h)
            gap = 1e9
            for oc in T._ov_near(b.x + s_h * 16.0, b.z + c_h * 16.0, 22.0):
                if oc is b.car or not oc._pose:
                    continue
                q = oc._pose
                ox = q[0] - b.x
                oz = q[2] - b.z
                a = ox * s_h + oz * c_h
                lat = ox * c_h - oz * s_h
                hh_o = T.car_half(oc)
                rel = q[3] - b.h
                ca = abs(math.cos(rel))
                sa = abs(math.sin(rel))
                across = ca * hh_o[0] + sa * hh_o[1]
                along = ca * hh_o[1] + sa * hh_o[0]
                if a > 0.0 and abs(lat) < b.hw + across + 0.5:
                    gap = min(gap, a - b.hl - along)
            if P.peds:
                for w in P.peds.peds:
                    if w._x is None or w.player:
                        continue
                    ox = w._x - b.x
                    oz = w._z - b.z
                    if ox * ox + oz * oz > 900.0:
                        continue
                    a = ox * s_h + oz * c_h
                    lat = ox * c_h - oz * s_h
                    if a > 0.0 and abs(lat) < b.hw + 0.9:
                        gap = min(gap, a - b.hl - 0.6)
            if gap < 1e8:
                vt = min(vt, math.sqrt(max(0.0, 6.0 * (gap - 2.2))))
        if self.r.get("stopAtEnd") is False:
            vt = max(vt, min(float(self.r.get("speed") or 11.0), 3.0))
        e = vt - b.v
        return {
            "throttle": clamp(e * 0.45, 0.0, 1.0) if e > 0.0 else 0.0,
            "brake": clamp(-e * 0.18, 0.0, 1.0) if e < -0.6 else 0.0,
            "steer": steer,
            "hand_brake": False,
            "reverse": False,
        }


class TakeRecorder:
    def __init__(self, engine: Any, meta: dict[str, Any] | None = None) -> None:
        self.engine = engine
        self.meta = meta or {}
        self.s: list[list[float]] = []
        self.t = 0.0
        self.fps = float(self.meta.get("fps") or 30)

    def sample(self, dt: float, body: Any) -> None:
        cam = self.engine.camera
        self.t += dt
        q = cam.quaternion
        self.s.append([self.t, cam.position.x, cam.position.y, cam.position.z, q.x, q.y, q.z, q.w, cam.fov, *body.pose()])

    def finish(self, extra: dict[str, Any] | None = None) -> dict[str, Any] | None:
        S = self.s
        fps = self.fps
        if len(S) < 2:
            return None
        t0 = S[0][0]
        T = S[-1][0] - t0
        n = max(1, math.floor(T * fps + 1e-6) + 1)
        cam_out: list[list[float]] = []
        body_out: list[list[float]] = []
        j = 0
        qa = Quat()
        qb = Quat()
        for i in range(n):
            t = t0 + i / fps
            while j < len(S) - 2 and S[j + 1][0] < t:
                j += 1
            A, B = S[j], S[j + 1]
            u = clamp((t - A[0]) / max(1e-9, B[0] - A[0]), 0.0, 1.0)
            L = lambda k: A[k] + (B[k] - A[k]) * u
            qa.set(A[4], A[5], A[6], A[7])
            qb.set(B[4], B[5], B[6], B[7])
            qa.slerp(qb, u)
            cam_out.append([_r4(L(1)), _r4(L(2)), _r4(L(3)), _r5(qa.x), _r5(qa.y), _r5(qa.z), _r5(qa.w), _r3(L(8))])
            h = A[12] + _wrap_pi(B[12] - A[12]) * u
            body_out.append([_r4(L(9)), _r4(L(10)), _r4(L(11)), _r5(_wrap_pi(h)), _r3(L(13)), A[14] if u < 0.5 else B[14]])
        out: dict[str, Any] = {
            "version": 1,
            "fps": fps,
            "frames": n,
            "duration": round((n - 1) / fps, 3),
            "aspect": round(float(self.engine.camera.aspect), 4),
        }
        out.update(self.meta)
        if extra:
            out.update(extra)
        out["cam"] = cam_out
        out["body"] = body_out
        return out


class ReplayPlayer:
    def __init__(self, ctx: dict[str, Any]) -> None:
        self.ctx = ctx
        self.P = make_probe(ctx)
        self.walker: WalkerBody | None = None
        self.car: CarBody | None = None
        self.take: dict[str, Any] | None = None
        self._path: list[float] | None = None
        self._clearF = 0
        self.cleared = 0

    def _clear_corridor(self, only_unseen: bool) -> int:
        T = self.P.traffic
        path = self._path
        if not T or not path:
            return 0
        engine = self.ctx.get("engine")
        in_view = (getattr(engine, "in_view", None) or getattr(engine, "inView", None)) if engine else None
        n = 0
        plen = len(path)
        for i in range(len(T.cars) - 1, -1, -1):
            c = T.cars[i]
            q = c._pose
            if c.api or not q:
                continue
            hit = False
            k = 0
            while k < plen and not hit:
                if (q[0] - path[k]) ** 2 + (q[2] - path[k + 1]) ** 2 < 5.8:
                    hit = True
                k += 2
            if not hit:
                continue
            if only_unseen and in_view is not None and in_view(q[0], q[1] + 0.8, q[2], 3.0):
                continue
            T._remove(i)
            n += 1
        return n

    def _mk(self, T: dict[str, Any]) -> Any:
        if T.get("mode") == "drive":
            if self.car is None or self.car.kind != pick_kind(self.P.traffic, T.get("kind")):
                if self.car:
                    self.car.release()
                self.car = CarBody(self.P, {"kind": T.get("kind"), "color": T.get("color")})
            if self.walker:
                self.walker.release()
            self.walker = None
            return self.car
        if self.walker is None:
            self.walker = WalkerBody(self.P, {"k": T.get("pv", 11)})
        if self.car:
            self.car.release()
        self.car = None
        return self.walker

    def start(self, T: dict[str, Any]) -> dict[str, Any]:
        self.take = T
        self._mk(T)
        self._path = None
        if T.get("mode") == "drive":
            path: list[float] = []
            body_l = T.get("body") or ()
            for i in range(0, len(body_l), 3):
                path.extend((float(body_l[i][0]), float(body_l[i][2])))
            self._path = path
        return {"mode": T.get("mode"), "frames": T.get("frames")}

    def stop(self) -> None:
        self.take = None
        self._path = None
        if self.walker:
            self.walker.release()
        if self.car:
            self.car.release()
        self.walker = None
        self.car = None
        set_ghosts(self.P.peds, [])
        if self.P.peds is not None:
            self.P.peds.pl42 = None

    def place(self, f: float, dt: float, hold: bool = False) -> None:
        T = self.take
        if not T:
            return
        B = T["body"]
        n = len(B)
        i = int(clamp(math.floor(f), 0, n - 1))
        j = min(n - 1, i + 1)
        u = clamp(f - i, 0.0, 1.0)
        a, b = B[i], B[j]
        body = self.car if T.get("mode") == "drive" else self.walker
        if body is None:
            return
        body.x = a[0] + (b[0] - a[0]) * u
        body.y = a[1] + (b[1] - a[1]) * u
        body.z = a[2] + (b[2] - a[2]) * u
        body.h = a[3] + _wrap_pi(b[3] - a[3]) * u
        v = 0.0 if hold else (a[4] + (b[4] - a[4]) * u)
        if T.get("mode") == "drive":
            body.v = v
            body.steer = a[5]
            body.place(dt)
            if dt > 0.0:
                self._clearF += 1
                if self._clearF % 10 == 0:
                    self.cleared += self._clear_corridor(not hold)
        else:
            body.v = abs(v)
            body.vx = math.sin(body.h) * body.v
            body.vz = math.cos(body.h) * body.v
            body.hidden = bool(int(a[5]) & 1)
            si = self.P.info(body.x, body.z, 0.1)
            body.offFoot = bool(si and si.get("road"))
            body.place(dt)
            C = T["cam"][i]
            set_ghosts(self.P.peds, [] if body.hidden else lens_ghosts((C[0], C[1], C[2]), body))
            if self.P.peds is not None:
                self.P.peds.pl42 = None if body.hidden else {
                    "lens": [C[0], C[1], C[2]],
                    "body": [body.x, body.y, body.z],
                    "f": i,
                    "hold": bool(hold),
                }

    def bodies(self) -> dict[str, Any]:
        return {"walker": self.walker, "car": self.car}


def create_replay(ctx: dict[str, Any]) -> ReplayPlayer:
    return ReplayPlayer(ctx)


createReplay = create_replay


class PlayController:
    def __init__(self, ctx: dict[str, Any], o: dict[str, Any] | None = None) -> None:
        o = o or {}
        self.ctx = ctx
        self.engine = ctx["engine"]
        self.flash = ctx.get("flash") or (lambda *_a: None)
        self.P = make_probe(ctx)
        self.pos = Vec3(float(o.get("x", 0.0)), float(o.get("y", 60.0)), float(o.get("z", 0.0)))
        self.yaw = float(o.get("yaw", 0.0))
        self.pitch = -0.12
        self.cam = FollowCam(self.engine, self.P)
        self.cam.yaw = self.yaw
        self.cam.auto = False
        self.keys: dict[str, bool] = {}
        self.mode = "drive" if o.get("mode") == "drive" else "walk"
        self.walker: WalkerBody | None = None
        self.car: CarBody | None = None
        self.started = False
        self.auto: Autopilot | None = None
        self.rec: TakeRecorder | None = None
        self.lastTake: dict[str, Any] | None = None
        self.kind = o.get("kind")
        self.pv = o.get("pv", 11)
        self.hold = False
        self.extControl: dict[str, Any] | None = None
        self._st = 0.0
        self._rev = False

    @property
    def body(self) -> WalkerBody | CarBody | None:
        return self.car if self.mode == "drive" else self.walker

    def _start(self) -> bool:
        g = self.P.ground(self.pos.x, self.pos.z, None)
        if g is None:
            return False
        T = self.P.traffic
        if self.mode == "drive" and T and len(T.edges) > 10:
            lp = lane_pose_near(T, self.pos.x, self.pos.z, 80.0)
            if not lp:
                return False
            self.car = CarBody(self.P, {"kind": self.kind, "x": lp["x"], "z": lp["z"], "h": lp["h"]})
            self.cam.mode = "chase"
            self.cam.head = lp["h"]
        elif self.mode == "drive":
            return False
        else:
            self.walker = WalkerBody(self.P, {"x": self.pos.x, "z": self.pos.z, "h": self.yaw + math.pi, "k": self.pv})
            self.cam.mode = "third"
        self.started = True
        return True

    def toggle_view(self) -> None:
        if self.mode == "drive":
            self.cam.mode = "bonnet" if self.cam.mode == "chase" else "chase"
        else:
            self.cam.mode = "first" if self.cam.mode == "third" else "third"

    toggleView = toggle_view

    def toggle_car(self) -> None:
        if not self.started:
            return
        T = self.P.traffic
        if self.mode == "walk":
            w = self.walker
            if not (self.car and w and math.hypot(self.car.x - w.x, self.car.z - w.z) < 8.0):
                if self.car:
                    self.car.release()
                lp = lane_pose_near(T, w.x, w.z, 30.0, w.h) if (T and w) else None
                if not lp:
                    return
                self.car = CarBody(self.P, {"kind": self.kind, "x": lp["x"], "z": lp["z"], "h": lp["h"]})
            if w:
                w.release()
            self.mode = "drive"
            self.cam.mode = "chase"
            self.cam.head = self.car.h
            self.pos.set(self.car.x, self.car.y, self.car.z)
        else:
            c = self.car
            if not c or abs(c.v) > 2.0:
                return
            s = math.sin(c.h)
            co = math.cos(c.h)
            x = c.x - co * (c.hw + 0.7)
            z = c.z + s * (c.hw + 0.7)
            self.walker = WalkerBody(self.P, {"x": x, "z": z, "h": c.h, "k": self.pv})
            if self.walker.blocked_at(x, z):
                x = c.x + co * (c.hw + 0.7)
                z = c.z - s * (c.hw + 0.7)
                self.walker.teleport(x, z, c.h)
            c.v = 0.0
            self.mode = "walk"
            self.cam.mode = "third"
            self.cam.yaw = c.h + math.pi
            self.pos.set(self.walker.x, self.walker.y, self.walker.z)

    toggleCar = toggle_car

    def unstick(self) -> None:
        b = self.body
        if not b:
            return
        if self.mode == "drive":
            lp = lane_pose_near(self.P.traffic, b.x, b.z, 80.0)
            if lp:
                b.teleport(lp["x"], lp["z"], lp["h"])
        else:
            pe = self.P.peds
            best = None
            bd = 3600.0
            for e in (pe.walkEdges if pe else ()):
                if e.dead or not e.pts:
                    continue
                for q in e.pts:
                    d = (q[0] - b.x) ** 2 + (q[2] - b.z) ** 2
                    if d < bd:
                        bd = d
                        best = q
            if best:
                b.teleport(best[0], best[2], b.h)

    def _keys_walk(self) -> dict[str, float]:
        k = self.keys
        y = self.cam.yaw
        fx, fz = -math.sin(y), -math.cos(y)
        dx = dz = 0.0
        if k.get("KeyW") or k.get("ArrowUp"):
            dx += fx
            dz += fz
        if k.get("KeyS") or k.get("ArrowDown"):
            dx -= fx
            dz -= fz
        if k.get("KeyD") or k.get("ArrowRight"):
            dx += -fz
            dz += fx
        if k.get("KeyA") or k.get("ArrowLeft"):
            dx -= -fz
            dz -= fx
        return {"dx": dx, "dz": dz, "speed": RUN if (k.get("ShiftLeft") or k.get("ShiftRight")) else WALK}

    def _keys_drive(self) -> dict[str, Any]:
        k = self.keys
        c = self.car
        fwd = bool(k.get("KeyW") or k.get("ArrowUp"))
        back = bool(k.get("KeyS") or k.get("ArrowDown"))
        st = (1.0 if (k.get("KeyD") or k.get("ArrowRight")) else 0.0) - (1.0 if (k.get("KeyA") or k.get("ArrowLeft")) else 0.0)
        self._st += clamp(st - self._st, -0.08, 0.08)
        if back and (not fwd) and c and c.v < 0.5:
            self._rev = True
        if fwd:
            self._rev = False
        rev = self._rev
        return {
            "throttle": (0.7 if back else 0.0) if rev else (1.0 if fwd else 0.0),
            "brake": 1.0 if (not rev and back) else 0.0,
            "steer": self._st,
            "hand_brake": bool(k.get("Space")),
            "reverse": rev,
        }

    def update(self, dt: float) -> dict[str, float]:
        if not self.started and not self._start():
            self.engine.camera.position.set(self.pos.x, self.pos.y, self.pos.z)
            return {"x": self.pos.x, "y": self.pos.y, "z": self.pos.z}
        b = self.body
        if math.hypot(self.pos.x - b.x, self.pos.z - b.z) > 3.0:
            if self.mode == "drive":
                lp = lane_pose_near(self.P.traffic, self.pos.x, self.pos.z, 80.0, b.h)
                if lp:
                    b.teleport(lp["x"], lp["z"], lp["h"])
                else:
                    b.teleport(self.pos.x, self.pos.z)
            else:
                b.teleport(self.pos.x, self.pos.z)
        if self.hold:
            ctl = {"throttle": 0.0, "brake": 1.0, "steer": 0.0} if self.mode == "drive" else {"dx": 0.0, "dz": 0.0, "speed": 0.0}
        else:
            ctl = self.extControl
        if ctl is None and self.auto and not self.auto.done:
            ctl = self.auto.drive(b, dt, self.P) if self.mode == "drive" else self.auto.walk(b, dt)
        if ctl is None:
            ctl = self._keys_drive() if self.mode == "drive" else self._keys_walk()
        if self.mode == "drive":
            b.step(ctl, dt)
            b.place(dt)
            self.walker = None
        else:
            b.step(ctl, dt)
        self.cam.auto = bool(self.auto or self.extControl)
        if self.mode == "drive":
            self.cam.car(b, dt)
        else:
            self.cam.walker(b, dt)
        if self.mode == "walk":
            b.place(dt)
        set_ghosts(self.P.peds, lens_ghosts(self.engine.camera.position, b) if (self.mode == "walk" and self.cam.mode == "third") else [])
        if self.P.peds is not None:
            cp = self.engine.camera.position
            self.P.peds.pl42 = {"lens": [cp.x, cp.y, cp.z], "body": [b.x, b.y, b.z]} if self.mode == "walk" else None
        if self.car and self.mode == "walk":
            self.car.place(0.0)
        if self.rec and dt > 0.0:
            self.rec.sample(dt, b)
        self.pos.set(b.x, b.y, b.z)
        self.yaw = self.cam.yaw
        self.pitch = self.cam.pitch
        return {"x": b.x, "y": b.y + 1.6, "z": b.z}

    def set_auto(self, route: dict[str, Any] | None) -> dict[str, Any] | None:
        if route and route.get("mode") == "drive" and route.get("lane") is not None and self.P.traffic:
            route = {**route, "pts": lane_route(self.P.traffic, route["pts"], route["lane"])}
        self.auto = Autopilot(route) if route else None
        b = self.body
        if route and route.get("place") and b and len(route["pts"]) > 1:
            a, c = route["pts"][0], route["pts"][1]
            b.teleport(a[0], a[1], math.atan2(c[0] - a[0], c[1] - a[1]))
            if self.mode == "drive":
                self.cam.head = b.h
                b.place(1.0 / 30.0)
            else:
                self.cam.yaw = b.h + math.pi
                b.place(0.0)
            self.pos.set(b.x, b.y, b.z)
        return {"pts": len(route["pts"]), "first": route["pts"][0], "last": route["pts"][-1]} if route else None

    setAuto = set_auto

    def state(self) -> dict[str, Any]:
        b = self.body
        if not b:
            return {"started": False}
        return {
            "started": True,
            "mode": self.mode,
            "cam": self.cam.mode,
            "pose": [round(float(v), 3) for v in b.pose()],
            "hits": b.hits,
            "lastHit": b.lastHit,
            "recording": bool(self.rec),
            "frames": len(self.rec.s) if self.rec else 0,
            "autoDone": self.auto.done if self.auto else None,
        }
