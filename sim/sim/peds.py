"""Pedestrians: instanced walkers on sidewalk offsets of the real street graph (mirrors `sim/sim/peds.js`)."""
from __future__ import annotations

import math
import re
from typing import Any

from core.env.runtime import flag_on, get_query, read_data_json, rng
from core.sim.rig import HeadlessRig
from sim.city.areas import area_promenades, area_seats
from sim.city.bryant_park import bp_promenades, bp_seats
from sim.city.central_park import cp_keep_out, cp_promenades, cp_seats, cp_water
from sim.city.colliders import COLLIDERS
from sim.city.cp_drives import CPD_ON, cp_drive_near, cp_drive_walks
from sim.city.tsq_plaza import tp_promenades, tp_seats
from sim.shared.math3d import Color
from sim.sim.signals import walk_time_left
from sim.sim.spawn_guard import spawn_guard
from sim.world.height_authority import HA_P1, ha_in_central_park
from sim.world.place_guard import pg_drive_hit
from sim.world.vg37 import vg37_blocked

VS31 = flag_on("vs31", True)
SW31 = flag_on("sw31", True)
SEAT_R = 110.0
SEAT_MAX = 170

PED_NEAR = get_query("pednear") is not None
PY25 = flag_on("py25", True)
LN25 = PY25 and flag_on("lanes", True)
PD26 = LN25 and flag_on("ped26", True)
ST26 = PD26 and (get_query("stoop26") == "1")
PS26 = PD26 and (not ST26) and flag_on("pass26", True)
PS26Z = PS26 and flag_on("ps26z", True)
PS26P = PS26 and flag_on("ps26p", True)
PS26W = PS26 and (get_query("ps26w") == "1")
HP26 = PY25 and (get_query("hop26") == "1")
LW26 = PY25 and flag_on("lw26", True)
LW_HW = 1.1
PL42 = PY25 and flag_on("pl42", True)
PL42LOG = get_query("pl42log") == "1"
TB27 = flag_on("tb27", True)
XW27 = PY25 and flag_on("xw27", True)
PED_TARGET = min(700, int(float(get_query("pedtarget") or 520)))

SPAWN_R0 = 2.0 if PED_NEAR else 8.0
SPAWN_R1 = 260.0
DESPAWN_R = 330.0
MIN_EDGE = 8.0

WH = 2.0
OBS_C = 4.0
OBS_R = 340.0

CT39 = (get_query("play") is not None or get_query("ct39") == "1") and get_query("ct39") != "0"

OBS_POOL = re.compile(
    r"^(tree[A-Z]\d*Trunk|treeFence|lampCobra|lampCrook|hydrant|signalMast|signalPed|signPole|"
    r"signPoleOneWay|streetSign|litter|mailbox|busShelter|subway|linknyc|newsstand|bench|bikeRack|"
    r"phone|planter|stoop|standpipe|parkingMeter|bollard|newsbox|dumpster|foodcart|viaductPier|"
    r"cone|bike|trashbag|cbox|barrier|warnsign)$"
)
FOOT_MULTI = re.compile(r"^(stoop|subway|busShelter|newsstand|bench|foodcart|dumpster)$")
TABLE_KIND_RE = re.compile(r"^table")

_kit_arr: list[dict[str, Any]] | None = None
_kit_n = -1


def in_park39(x: float, z: float) -> bool:
    qx = x - 447.2
    qz = z - 82.2
    return abs(qx * 0.4848 - qz * 0.8746) < 2084.0 and abs(qx * 0.8746 + qz * 0.4848) < 451.0


def kit_colliders() -> list[dict[str, Any]] | None:
    global _kit_arr, _kit_n
    a = COLLIDERS.by_tile.get("campus")
    b = COLLIDERS.by_tile.get("kit31")
    n = (len(a) if a else 0) + (len(b) if b else 0)
    if not n:
        return None
    if n != _kit_n:
        if b:
            _kit_arr = (list(a) + list(b)) if a else list(b)
        else:
            _kit_arr = a
        _kit_n = n
    return _kit_arr


def _min_len(e: _WalkEdge) -> float:
    return 4.0 if e.campus else MIN_EDGE


def _box_corners(b: _ObsBox) -> tuple[float, float, float, float, float, float, float, float]:
    ux, uz, vx, vz, hx, hz = b.ux, b.uz, b.vx, b.vz, b.hx, b.hz
    bx, bz = b.x, b.z
    return (
        bx - ux * hx - vx * hz,
        bz - uz * hx - vz * hz,
        bx + ux * hx - vx * hz,
        bz + uz * hx - vz * hz,
        bx - ux * hx + vx * hz,
        bz - uz * hx + vz * hz,
        bx + ux * hx + vx * hz,
        bz + uz * hx + vz * hz,
    )


def _hue2rgb(p: float, q: float, t: float) -> float:
    if t < 0.0:
        t += 1.0
    if t > 1.0:
        t -= 1.0
    if t < 1.0 / 6.0:
        return p + (q - p) * 6.0 * t
    if t < 0.5:
        return q
    if t < 2.0 / 3.0:
        return p + (q - p) * 6.0 * (2.0 / 3.0 - t)
    return p


def _hsl_to_rgb(h: float, s: float, l: float) -> tuple[float, float, float]:
    h = h - math.floor(h)
    s = max(0.0, min(1.0, s))
    l = max(0.0, min(1.0, l))
    if s == 0.0:
        return (l, l, l)
    p = l * (1.0 + s) if l <= 0.5 else l + s - l * s
    q = 2.0 * l - p
    return (
        _hue2rgb(q, p, h + 1.0 / 3.0),
        _hue2rgb(q, p, h),
        _hue2rgb(q, p, h - 1.0 / 3.0),
    )


def _rgb_to_hsl(r: float, g: float, b: float) -> tuple[float, float, float]:
    mx = max(r, g, b)
    mn = min(r, g, b)
    l = 0.5 * (mn + mx)
    if mn == mx:
        return (0.0, 0.0, l)
    d = mx - mn
    s = d / (mx + mn) if l <= 0.5 else d / (2.0 - mx - mn)
    if mx == r:
        h = (g - b) / d + (6.0 if g < b else 0.0)
    elif mx == g:
        h = (b - r) / d + 2.0
    else:
        h = (r - g) / d + 4.0
    return (h / 6.0, s, l)


def _offset_hsl_color(src: Color, dh: float, ds: float, dl: float) -> Color:
    h, s, l = _rgb_to_hsl(src.r, src.g, src.b)
    r, g, b = _hsl_to_rgb(h + dh, s + ds, l + dl)
    return Color(r, g, b)


class _V3:
    __slots__ = ("x", "y", "z")

    def __init__(self, x: float = 0.0, y: float = 0.0, z: float = 0.0) -> None:
        self.x = x
        self.y = y
        self.z = z


class _Sample:
    __slots__ = ("x", "y", "z", "dirx", "dirz", "wOut", "wIn", "wInP")

    def __init__(
        self,
        x: float,
        y: float,
        z: float,
        dirx: float,
        dirz: float,
        wOut: float,
        wIn: float | None,
        wInP: float | None,
    ) -> None:
        self.x = x
        self.y = y
        self.z = z
        self.dirx = dirx
        self.dirz = dirz
        self.wOut = wOut
        self.wIn = wIn
        self.wInP = wInP


class _Band:
    __slots__ = ("lo", "hi", "pLo", "pHi", "pLo0")

    def __init__(self) -> None:
        self.lo = 0.0
        self.hi = 0.0
        self.pLo = 0.0
        self.pHi = 0.0
        self.pLo0 = 0.0


class _PinchQ:
    __slots__ = ("tP", "tN", "wP", "wN", "wtP", "wtN")

    def __init__(self) -> None:
        self.tP = -1e9
        self.tN = -1e9
        self.wP = 0.0
        self.wN = 0.0
        self.wtP = -1e9
        self.wtN = -1e9


class _ObsBox:
    __slots__ = ("x", "z", "ux", "uz", "vx", "vz", "hx", "hz", "y0", "y1", "n", "_c")

    def __init__(
        self,
        x: float,
        z: float,
        ux: float,
        uz: float,
        vx: float,
        vz: float,
        hx: float,
        hz: float,
        y0: float,
        y1: float,
        n: str,
    ) -> None:
        self.x = x
        self.z = z
        self.ux = ux
        self.uz = uz
        self.vx = vx
        self.vz = vz
        self.hx = hx
        self.hz = hz
        self.y0 = y0
        self.y1 = y1
        self.n = n
        self._c: tuple[float, ...] | None = None


class _LensQ:
    __slots__ = ("_x", "_y", "_z", "_vx", "_vz")

    def __init__(self) -> None:
        self._x: float | None = None
        self._y = 0.0
        self._z = 0.0
        self._vx = 0.0
        self._vz = 0.0


class _PlPt:
    __slots__ = ("hw", "_x", "_y", "_z", "_vx", "_vz")

    def __init__(self, hw: float) -> None:
        self.hw = hw
        self._x: float | None = None
        self._y = 0.0
        self._z = 0.0
        self._vx = 0.0
        self._vz = 0.0


class _RouteBuf:
    __slots__ = ("x", "z", "n", "step", "x0", "z0", "x1", "z1")

    def __init__(self) -> None:
        self.x = [0.0] * 96
        self.z = [0.0] * 96
        self.n = 0
        self.step = 0.0
        self.x0 = 0.0
        self.z0 = 0.0
        self.x1 = 0.0
        self.z1 = 0.0


class _Pick:
    __slots__ = ("e2", "d2", "q", "dist2")

    def __init__(self, e2: _WalkEdge, d2: float, q: _Sample, dist2: float) -> None:
        self.e2 = e2
        self.d2 = d2
        self.q = q
        self.dist2 = dist2


class _Cross:
    __slots__ = (
        "x0", "y0", "z0", "x1", "y1", "z1", "lat1", "ew", "road", "len", "t",
        "e2", "d2", "dir2", "lu", "oLo", "oHi", "off", "vf", "chk", "blocked",
        "stT", "hT", "blkT", "wide",
    )

    def __init__(
        self,
        x0: float, y0: float, z0: float, x1: float, y1: float, z1: float,
        lat1: float, ew: Any, road: bool, length: float,
        e2: _WalkEdge, d2: float, dir2: int, lu: float,
        oLo: float | None, oHi: float | None,
    ) -> None:
        self.x0 = x0
        self.y0 = y0
        self.z0 = z0
        self.x1 = x1
        self.y1 = y1
        self.z1 = z1
        self.lat1 = lat1
        self.ew = ew
        self.road = road
        self.len = length
        self.t = 0.0
        self.e2 = e2
        self.d2 = d2
        self.dir2 = dir2
        self.lu = lu
        self.oLo = oLo
        self.oHi = oHi
        self.off: float | None = None
        self.vf: float | None = None
        self.chk: float | None = None
        self.blocked = False
        self.stT: float | None = None
        self.hT: float | None = None
        self.blkT: float | None = None
        self.wide = False


class _WalkEdge:
    def __init__(
        self,
        pts: list[list[float]],
        cum: list[float],
        length: float,
        side: int,
        wOut: list[float],
        kind: str,
        wInA: list[float] | None = None,
        wOutMed: float = 2.2,
        wIn: float = 0.65,
        wInCap: float | None = None,
        busy: float = 1.0,
        narrow: bool = False,
        campus: bool = False,
    ) -> None:
        self.pts = pts
        self.cum = cum
        self.len = length
        self.side = side
        self.wOut = wOut
        self.kind = kind
        self.wInA = wInA
        self.wOutMed = wOutMed
        self.wIn = wIn
        self.wInCap = wInCap
        self.busy = busy
        self.narrow = narrow
        self.campus = campus
        self.dead = False
        self.zGen: int | None = None
        self.zK: list[float] | None = None
        self.zF: list[float] | None = None
        self.zLo: list[float] | None = None
        self.zHi: list[float] | None = None
        self.pr: list[float] | None = None
        self.prQ: list[_PinchQ] | None = None
        self._sigA: tuple[int, bool] | None = None
        self._sigB: tuple[int, bool] | None = None


class _Ped:
    def __init__(self) -> None:
        self.e: _WalkEdge | None = None
        self.d = 0.0
        self.dir = 1
        self.v = 1.2
        self.lat = 0.0
        self.lu: float | None = None
        self.late = False
        self.phase = 0.0
        self.idx = 0
        self.skin = 0.0
        self.build = 1.0
        self.amp = 1.0
        self.mask = 0
        self.bagTone = 0.0
        self.umbTone = 0.0
        self.stand: float | None = None
        self.standFace: int | None = None
        self.buddy: _Ped | None = None
        self.latS: float | None = None
        self.yaw: float | None = None
        self.waiting = False
        self.cross: _Cross | None = None
        self.pick: _Pick | None = None
        self.vf: float | None = None
        self._x: float | None = None
        self._y: float | None = None
        self._z: float | None = None
        self._vx = 0.0
        self._vz = 0.0
        self._latA: float | None = None
        self._latV = 0.0
        self._vT: float | None = None
        self._vTh: float | None = None
        self._vBy = -1
        self._sq = False
        self._avT: float | None = None
        self._bkT: float | None = None
        self._kerb = False
        self._obsGen: int | None = None
        self._pgT: float | None = None
        self.blockT = 0.0
        self.carHold = False
        self.carHoldT = 0.0
        self.carT = 0.0
        self.goT: float | None = None
        self.pkT = 0.0
        self.redWait = False
        self.waitT = 0.0
        self.color: Color | None = None
        self._pwA: float | None = None
        self._pwS: float | None = None
        self._prK: _PinchQ | None = None
        self._pl42T: float | None = None
        self._ctX: float | None = None
        self._ctZ: float | None = None
        self._ctD = 0.0
        self.manual = False
        self.api = False
        self.player = False
        self.ghost = False
        self.hidden = False
        self.seat: dict[str, Any] | None = None
        self.pose = 0
        self.fx = 0.0
        self.fy = 0.0
        self.fz = 0.0
        self.kx = 0.0
        self.kz = 0.0


class Peds:
    def __init__(self, scene: Any, streamer: Any, traffic: Any, rig: Any = None) -> None:
        self.streamer = streamer
        self.traffic = traffic
        self.walkEdges: list[_WalkEdge] = []
        self.tileEdges: dict[str, list[_WalkEdge]] = {}
        self.tileSignals: dict[str, list[list[float]]] = {}
        self.signals: list[list[float]] = []
        self.peds: list[_Ped] = []
        self.target = PED_TARGET
        self.apiCount = 0
        cap = 700
        self.rig = rig if rig is not None else HeadlessRig(cap)
        self.mesh = self.rig.mesh
        self.mesh.frustum_culled = False
        self.mesh.count = 0
        self.cap = getattr(self.rig, "cap", cap)
        if scene is not None and hasattr(scene, "add"):
            scene.add(self.mesh)

        self._bpDone = False
        self._cpDone = False
        self._arDone = False
        self._tpDone: set[str] = set()
        self._campusTodo: list[dict[str, Any]] | None = None
        self._campusF = 0
        self._campusSet: set[int] | None = None
        self._nearT = 0.0
        self._near: list[_WalkEdge] | None = None
        self._nearW: list[float] | None = None
        self._nearClose = 0
        self._obsDirty = False
        self._obsF = 0
        self._obsAt: tuple[float, float] | None = None
        self._obsVer = 0
        self._obsGen = 0
        self._obsG: dict[int, list[int]] | None = None
        self._obsL: list[_ObsBox] | None = None
        self._obsFoot: dict[Any, list[dict[str, float]]] = {}
        self._pkF = 0
        self._pkSig = -1
        self._pkG: dict[int, list[int]] | None = None
        self._pkL: list[_ObsBox] | None = None
        self._obSt: list[int] | None = None
        self._pkSt: list[int] | None = None
        self._stTag = 0
        self._sigVer = 0
        self._simT = 0.0
        self._zBud = 3
        self._bnd = _Band()
        self._iv: list[float] = []
        self._route: _RouteBuf | None = None
        self._wh: dict[int, list[_Ped]] | None = None
        self._whN = 0
        self._ghosts: list[Any] = []
        self.lensAt: Any = None
        self._lensQ: _LensQ | None = None
        self.pl42: dict[str, Any] | None = None
        self._plQ: list[_PlPt] | None = None
        self._sq27 = 0.0
        self._seatF = 0
        self._seatN = -1
        self._seatL: list[dict[str, Any]] | None = None
        self._seatedN = 0
        self._tableG: dict[str, dict[str, Any]] | None = None
        self._v3 = _V3()

        if streamer is not None:
            on_tile_fn = getattr(streamer, "on_tile", None) or getattr(streamer, "onTile", None)
            if on_tile_fn is not None:
                on_tile_fn(self._on_tile_add, self._on_tile_remove)

        # Campus footways (College Walk + OSM campus paths)
        try:
            C = read_data_json("data/columbia_campus.json")
        except Exception:
            C = None
        if C:
            todo: list[dict[str, Any]] = []
            wl = [[float(p[0]), float(p[2]) if len(p) > 2 and p[2] is not None else 0.0, float(p[1])] for p in (C.get("walkLine") or ())]
            if len(wl) >= 2:
                y0 = wl[0][1]
                for off in (-4.5, 0.0, 4.5):
                    todo.append({"pts": self._offset_line(wl, off), "busy": 5, "y0": y0, "promenade": True})
            for p in C.get("paths") or ():
                qpts = p.get("pts")
                if qpts and len(qpts) >= 2:
                    todo.append({"pts": [[float(q[0]), 0.0, float(q[1])] for q in qpts], "busy": 3, "y0": None, "promenade": False})
            if todo:
                self._campusTodo = (self._campusTodo or []) + todo

    @property
    def walk_edges(self) -> list[_WalkEdge]:
        return self.walkEdges

    def _on_tile_add(self, key: str, data: dict[str, Any]) -> None:
        list_e: list[_WalkEdge] = []
        roads = data.get("roads") or ()
        ox = data.get("ox")
        oz = data.get("oz")

        def is_drive(r: dict[str, Any]) -> bool:
            if not (CPD_ON and HA_P1):
                return False
            pts = r["pts"]
            m = pts[len(pts) >> 1]
            q = cp_drive_near(m[0], m[2])
            return q is not None and q["d"] < 2.0 and ha_in_central_park(m[0], m[2])

        if CPD_ON and HA_P1:
            for P in cp_drive_walks(ox, oz, key):
                for side in (-1, 1):
                    for e in self._mk_edges(P["pts"], P["off"], side, "street"):
                        e.busy = 2.0
                        list_e.append(e)

        for r in roads:
            rclass = r.get("rclass", 0)
            pts = r.get("pts") or ()
            if rclass > 2 or r.get("level", 0) > 0 or len(pts) < 2:
                continue
            if is_drive(r):
                continue
            trimmed = self._clip(pts, float(r.get("mouthA") or 0.0) + 1.5, float(r.get("mouthB") or 0.0) + 1.5)
            no_tr = bool(r.get("noTraffic"))
            busy = 5.0 if no_tr else (4.0 if rclass == 2 else 1.0)
            narrow = rclass <= 1 and (not no_tr) and float(r.get("width", 12.0)) < 11.0
            off = float(r["width"]) * 0.5 + (1.25 if narrow else 1.9)
            kind = "narrow" if narrow else "street"
            for side in (-1, 1):
                for e in self._mk_edges(trimmed, off, side, kind):
                    e.busy = busy
                    e.narrow = narrow
                    list_e.append(e)

        streets: list[tuple[Any, float, float, float, float, float]] = []
        if CPD_ON and HA_P1:
            for P in cp_drive_walks(None, None, key):
                bb = P["bb"]
                hw = P["off"] - 1.75 + 0.4
                streets.append((P["pts"], hw * hw, bb[0], bb[1], bb[2], bb[3]))
        for r in roads:
            rclass = r.get("rclass", 0)
            pts = r.get("pts") or ()
            if rclass > 4 or r.get("noTraffic") or r.get("level", 0) > 0 or len(pts) < 2:
                continue
            x0 = z0 = 1e9
            x1 = z1 = -1e9
            for q in pts:
                qx, qz = q[0], q[2]
                if qx < x0: x0 = qx
                if qz < z0: z0 = qz
                if qx > x1: x1 = qx
                if qz > z1: z1 = qz
            hw = float(r["width"]) * 0.5 + 0.4
            streets.append((pts, hw * hw, x0 - hw, z0 - hw, x1 + hw, z1 + hw))

        def on_street(x: float, z: float) -> bool:
            for P, hw2, x0, z0, x1, z1 in streets:
                if x < x0 or x > x1 or z < z0 or z > z1:
                    continue
                for i in range(1, len(P)):
                    ax, az = P[i - 1][0], P[i - 1][2]
                    dx, dz = P[i][0] - ax, P[i][2] - az
                    L2 = dx * dx + dz * dz or 1e-9
                    t = max(0.0, min(1.0, ((x - ax) * dx + (z - az) * dz) / L2))
                    ex = x - ax - dx * t
                    ez = z - az - dz * t
                    if ex * ex + ez * ez < hw2:
                        return True
            return False

        for r in roads:
            pts = r.get("pts") or ()
            if r.get("rclass") != 5 or len(pts) < 2:
                continue
            runs: list[list[list[float]]] = []
            cur: list[list[float]] = []
            for i in range(1, len(pts)):
                A = pts[i - 1]
                B = pts[i]
                n = max(1, math.ceil(math.hypot(B[0] - A[0], B[2] - A[2])))
                k0 = 0 if i == 1 else 1
                for k in range(k0, n + 1):
                    t = k / n
                    px = A[0] + (B[0] - A[0]) * t
                    py = A[1] + (B[1] - A[1]) * t
                    pz = A[2] + (B[2] - A[2]) * t
                    if on_street(px, pz) or cp_water(px, pz, 0.3) or cp_keep_out(px, pz) or vg37_blocked(px, pz):
                        if len(cur) >= 2:
                            runs.append(cur)
                        cur = []
                    else:
                        cur.append([px, py, pz])
            if len(cur) >= 2:
                runs.append(cur)
            for run in runs:
                if len(run) < 7:
                    continue
                for e in self._mk_edges(run, 0.0, 1, "path"):
                    e.busy = 0.6
                    list_e.append(e)

        if not self._bpDone:
            self._bpDone = True
            todo = self._campusTodo if self._campusTodo is not None else []
            for pr in bp_promenades():
                todo.append({"pts": pr["pts"], "busy": 3, "y0": None, "promenade": True})
            self._campusTodo = todo
        if not self._cpDone:
            self._cpDone = True
            todo = self._campusTodo if self._campusTodo is not None else []
            for pr in cp_promenades():
                todo.append({"pts": pr["pts"], "busy": pr.get("busy", 3), "y0": None, "promenade": True})
            self._campusTodo = todo
        if not self._arDone:
            self._arDone = True
            todo = self._campusTodo if self._campusTodo is not None else []
            for pr in area_promenades():
                todo.append({"pts": pr["pts"], "busy": pr.get("busy", 3), "y0": None, "promenade": True})
            self._campusTodo = todo
        for pr in tp_promenades(roads):
            p0 = pr["pts"][0]
            k = f"{p0[0]:.1f},{p0[2]:.1f},{pr['off']:.2f}"
            if k in self._tpDone:
                continue
            self._tpDone.add(k)
            if self._campusTodo is None:
                self._campusTodo = []
            self._campusTodo.append({"pts": self._offset_line(pr["pts"], pr["off"]), "busy": 5, "y0": None, "promenade": True})

        self.tileEdges[key] = list_e
        self.walkEdges.extend(list_e)
        self._nearT = 0.0
        self._obsDirty = True
        sigs = [[float(n["x"]), float(n["z"])] for n in (data.get("nodes") or ()) if n.get("signal")]
        self.tileSignals[key] = sigs
        self.signals.extend(sigs)
        self._sigVer += 1

    def _on_tile_remove(self, key: str, _data: Any = None) -> None:
        list_e = self.tileEdges.pop(key, None) or ()
        if list_e:
            dead_set = set(id(e) for e in list_e)
            for e in list_e:
                e.dead = True
            self.walkEdges = [e for e in self.walkEdges if id(e) not in dead_set]
        self._nearT = 0.0
        self._obsDirty = True
        sigs = self.tileSignals.pop(key, None) or ()
        if sigs:
            rem_set = set(id(s) for s in sigs)
            self.signals = [s for s in self.signals if id(s) not in rem_set]
        self._sigVer += 1

    def _offset_line(self, pts: list[list[float]], off: float) -> list[list[float]]:
        n = len(pts)
        out: list[list[float]] = []
        for i in range(n):
            A = pts[max(0, i - 1)]
            B = pts[min(n - 1, i + 1)]
            dx = B[0] - A[0]
            dz = B[2] - A[2]
            L = math.hypot(dx, dz) or 1.0
            p = pts[i]
            out.append([p[0] - (dz / L) * off, p[1], p[2] + (dx / L) * off])
        return out

    def _campus_own(self) -> set[int] | None:
        reg = kit_colliders()
        if not reg:
            return None
        if self._campusSet is None or len(self._campusSet) != len(reg):
            self._campusSet = {id(p) for p in reg}
        return self._campusSet

    def _campus_top(self, x: float, z: float, y: float) -> float:
        own = self._campus_own()
        if not own:
            return y
        g = COLLIDERS.grid.get(COLLIDERS._cell(x, z))
        if not g:
            return y
        top = y
        for p in g:
            if not p.get("deck") or id(p) not in own or p["y1"] <= top or p["y1"] < y - 0.3 or p["y1"] > y + 2.2:
                continue
            if x < p["minX"] or x > p["maxX"] or z < p["minZ"] or z > p["maxZ"] or not COLLIDERS._point_in_2d(x, z, p["pts"]):
                continue
            top = p["y1"]
        return top

    def _campus_blocked(self, x: float, z: float, y: float) -> bool:
        own = self._campus_own()
        if not own:
            return False
        g = COLLIDERS.grid.get(COLLIDERS._cell(x, z))
        if not g:
            return False
        for p in g:
            if p.get("deck") or id(p) not in own or p["y1"] < y + 0.25 or p["y0"] > y + 1.8:
                continue
            area = p.get("_area")
            if area is None:
                q = p["pts"]
                n = len(q) // 2
                a = 0.0
                j = n - 1
                for i in range(n):
                    a += q[j * 2] * q[i * 2 + 1] - q[i * 2] * q[j * 2 + 1]
                    j = i
                area = abs(a) * 0.5
                p["_area"] = area
            if area < 4.0:
                continue
            if p["minX"] <= x <= p["maxX"] and p["minZ"] <= z <= p["maxZ"] and COLLIDERS._point_in_2d(x, z, p["pts"]):
                return True
        return False

    def _in_building(self, x: float, z: float, y: float) -> bool:
        g = COLLIDERS.grid.get(COLLIDERS._cell(x, z))
        if not g:
            return False
        own = self._campus_own()
        for p in g:
            if p.get("deck") or (own is not None and id(p) in own) or p["y1"] < y + 0.25 or p["y0"] > y + 1.8:
                continue
            if p["minX"] <= x <= p["maxX"] and p["minZ"] <= z <= p["maxZ"] and COLLIDERS._point_in_2d(x, z, p["pts"]):
                return True
        return False

    def _soft_at(self, x: float, z: float) -> bool:
        S = self.streamer
        q = S.surface_info_at(x, z, 0.05) if (S and hasattr(S, "surface_info_at")) else None
        return bool(q and q.get("kind") == "grass")

    def _over_lawn(self, a: _Sample, b: _Sample) -> bool:
        S = self.streamer
        L = math.hypot(b.x - a.x, b.z - a.z)
        n = max(1, math.ceil(L / 1.5))
        soft = False
        has_road_at = S is not None and hasattr(S, "road_at")
        for k in range(1, n):
            t = k / n
            x = a.x + (b.x - a.x) * t
            z = a.z + (b.z - a.z) * t
            if has_road_at and S.road_at(x, z, 0.2) is True:
                return False
            if not soft and self._soft_at(x, z):
                soft = True
        return soft

    def _cross_blocked(self, a: _Sample, b: _Sample) -> bool:
        L = math.hypot(b.x - a.x, b.z - a.z)
        n = max(1, math.ceil(L))
        for k in range(1, n):
            t = k / n
            x = a.x + (b.x - a.x) * t
            z = a.z + (b.z - a.z) * t
            y = a.y + (b.y - a.y) * t
            if self._campus_blocked(x, z, y) or (PY25 and self._in_building(x, z, y)):
                return True
        return False

    def _free_run(self, x: float, z: float, y: float, nx: float, nz: float, max_d: float) -> float:
        S = self.streamer
        w = 0.0
        d = 0.3
        while d <= max_d + 1e-6:
            X = x + nx * d
            Z = z + nz * d
            q = S.surface_info_at(X, Z, 0.3) if (S and hasattr(S, "surface_info_at")) else None
            if not q or q.get("road") or q.get("kind") == "grass":
                break
            if S.road_at(X, Z, 0.2) is True:
                break
            if self._in_building(X, Z, y) or self._campus_blocked(X, Z, y):
                break
            w = d
            d += 0.3
        return w

    def _build_campus(self) -> None:
        S = self.streamer
        if not S or not hasattr(S, "surface_at") or not self._campusTodo:
            return
        left: list[dict[str, Any]] = []

        def push(pts: list[list[float]], w: dict[str, Any]) -> None:
            if len(pts) < 2:
                return
            cum = [0.0]
            for i in range(1, len(pts)):
                cum.append(cum[i - 1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][2] - pts[i - 1][2]))
            length = cum[-1]
            if length < 3.0:
                return
            if PY25:
                n = len(pts)
                wo = [0.0] * n
                wi = [0.0] * n
                cap = 2.2 if w.get("promenade") else 2.4
                for i in range(n):
                    A = pts[max(0, i - 1)]
                    B = pts[min(n - 1, i + 1)]
                    dx = B[0] - A[0]
                    dz = B[2] - A[2]
                    L = math.hypot(dx, dz) or 1.0
                    nx = -dz / L
                    nz = dx / L
                    wo[i] = self._free_run(pts[i][0], pts[i][2], pts[i][1], nx, nz, cap) + 0.15
                    wi[i] = max(0.0, self._free_run(pts[i][0], pts[i][2], pts[i][1], -nx, -nz, cap) + 0.15 - 0.5)
                so = sorted(wo)
                si = sorted(wi)
                e = _WalkEdge(
                    pts,
                    cum,
                    length,
                    1,
                    wo,
                    "campus",
                    wInA=wi,
                    wOutMed=so[int(n * 0.4)],
                    wIn=si[int(n * 0.4)],
                    busy=float(w.get("busy", 3.0)),
                    campus=True,
                )
            else:
                e = _WalkEdge(pts, cum, length, 1, [2.2] * len(pts), "campus", busy=float(w.get("busy", 3.0)), campus=True)
            self.walkEdges.append(e)
            self._nearT = 0.0

        surf_at = S.surface_at
        road_at = S.road_at
        surf_info = S.surface_info_at
        for w in self._campusTodo:
            samples: list[tuple[float, float, float, bool]] = []
            ok = True
            wpts = w["pts"]
            prom = bool(w.get("promenade"))
            for i in range(len(wpts)):
                if not ok:
                    break
                A = wpts[i]
                B = wpts[i + 1] if i + 1 < len(wpts) else None
                n = max(1, math.ceil(math.hypot(B[0] - A[0], B[2] - A[2]) / 1.5)) if B else 1
                for k in range(n):
                    t = k / n
                    x = A[0] + (B[0] - A[0]) * t if B else A[0]
                    z = A[2] + (B[2] - A[2]) * t if B else A[2]
                    y = surf_at(x, z)
                    if y is None or not math.isfinite(y):
                        # In Python road_at returns False when tile is missing too; match JS check using surface_info_at != None
                        if prom and surf_info(x, z, 0.2) is not None:
                            samples.append((x, 0.0, z, True))
                            continue
                        ok = False
                        break
                    yt = self._campus_top(x, z, y)
                    on_road = road_at(x, z, 0.2) is True
                    on_lawn = False
                    if LN25 and (not prom) and yt <= y + 0.01:
                        q = surf_info(x, z, 0.3)
                        on_lawn = bool(q and q.get("kind") == "grass")
                    cut = on_road or on_lawn or (PY25 and self._in_building(x, z, yt)) or ((not prom) and self._campus_blocked(x, z, yt))
                    samples.append((x, yt, z, cut))
            if not ok:
                left.append(w)
                continue
            run: list[list[float]] = []
            for qx, qy, qz, cut in samples:
                if cut:
                    push(run, w)
                    run = []
                    continue
                run.append([qx, qy, qz])
            push(run, w)
        self._campusTodo = left if left else None

    def _clip(self, pts: list[list[float]], dA: float, dB: float) -> list[list[float]]:
        cum = [0.0]
        for i in range(1, len(pts)):
            cum.append(cum[i - 1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][2] - pts[i - 1][2]))
        L = cum[-1]
        if not (L > 0.0):
            return pts
        if L - dA - dB < 8.0:
            room = max(0.0, (L - 8.0) * 0.5)
            dA = min(dA, room)
            dB = min(dB, room)
        a = max(0.0, min(dA, L))
        b = max(a + 0.1, min(L - dB, L))

        def at(d: float) -> list[float]:
            i = 1
            n_c = len(cum)
            while i < n_c - 1 and cum[i] < d:
                i += 1
            A = pts[i - 1]
            B = pts[i]
            t = (d - cum[i - 1]) / max(1e-6, cum[i] - cum[i - 1])
            return [A[0] + (B[0] - A[0]) * t, A[1] + (B[1] - A[1]) * t, A[2] + (B[2] - A[2]) * t]

        out = [at(a)]
        for i in range(len(pts)):
            if a + 0.05 < cum[i] < b - 0.05:
                out.append(pts[i])
        out.append(at(b))
        return out

    def _mk_edges(self, pts: list[list[float]], off: float, side: int, kind: str = "street") -> list[_WalkEdge]:
        out: list[list[float]] = []
        on_road: list[bool] = []
        S = self.streamer
        has_info = S is not None and hasattr(S, "surface_info_at")
        has_road = S is not None and hasattr(S, "road_at")
        has_surf = S is not None and hasattr(S, "surface_at")
        info = (lambda x, z: S.surface_info_at(x, z, 0.3)) if has_info else None
        if has_road:
            road = lambda x, z: S.road_at(x, z, 0.2) is True
        else:
            def road(x: float, z: float) -> bool:
                q = info(x, z) if info else None
                return bool(q and q.get("road"))

        n_pts = len(pts)
        for i in range(n_pts):
            A = pts[max(0, i - 1)]
            B = pts[min(n_pts - 1, i + 1)]
            dx = B[0] - A[0]
            dz = B[2] - A[2]
            L = math.hypot(dx, dz) or 1.0
            nx = -dz / L
            nz = dx / L
            wx = pts[i][0] + nx * off * side
            wz = pts[i][2] + nz * off * side
            stranded = False
            if info:
                s0 = info(wx, wz)
                if not s0 or s0.get("road"):
                    found = False
                    for m in range(1, 9):
                        o2 = off + m * 0.6
                        px = pts[i][0] + nx * o2 * side
                        pz = pts[i][2] + nz * o2 * side
                        s2 = info(px, pz)
                        if s2 and not s2.get("road"):
                            wx, wz = px, pz
                            found = True
                            break
                    stranded = (not found) and bool(s0 and s0.get("road"))
                elif road(wx, wz):
                    found = False
                    for m in range(1, 9):
                        o2 = off + m * 0.6
                        px = pts[i][0] + nx * o2 * side
                        pz = pts[i][2] + nz * o2 * side
                        if not road(px, pz):
                            s2 = info(px, pz)
                            if s2 and not s2.get("road"):
                                wx, wz = px, pz
                                found = True
                                break
                    stranded = not found

            if LN25 and info and not stranded:
                ox = nx * side
                oz = nz * side
                info_t = lambda x, z: S.surface_info_at(x, z, 0.05)
                q_t = info_t(wx, wz)
                if (not (q_t and not q_t.get("road") and q_t.get("kind") != "grass")) and (has_surf and S.surface_at(wx, wz) is not None):
                    found = False
                    for m in range(1, 6):
                        px = wx - ox * m * 0.3
                        pz = wz - oz * m * 0.3
                        if road(px, pz):
                            break
                        qt2 = info_t(px, pz)
                        if qt2 and not qt2.get("road") and qt2.get("kind") != "grass":
                            wx, wz = px, pz
                            found = True
                            break
                    if not found:
                        stranded = True
                if not stranded and kind != "path":
                    y_ref = pts[i][1]
                    for k in range(1, 21):
                        X = wx + ox * k * 0.5
                        Z = wz + oz * k * 0.5
                        if self._in_building(X, Z, y_ref):
                            break
                        if road(X, Z):
                            stranded = True
                            break
                if not stranded and kind != "path":
                    soft = -1.0
                    for k in range(1, 5):
                        X = wx + ox * k * 0.5
                        Z = wz + oz * k * 0.5
                        q = info(X, Z)
                        if q and (q.get("road") or q.get("kind") != "grass"):
                            continue
                        if q or (has_surf and S.surface_at(X, Z) is not None):
                            soft = k * 0.5
                            break
                    if soft > 0.0:
                        d_in = 0.0
                        for m in range(1, 10):
                            X = wx - ox * m * 0.3
                            Z = wz - oz * m * 0.3
                            if road(X, Z):
                                break
                            qi = info(X, Z)
                            if not (qi and not qi.get("road") and qi.get("kind") != "grass"):
                                break
                            d_in = m * 0.3
                        if d_in + soft < 2.6:
                            y_ref = pts[i][1]
                            for k in range(math.ceil(soft / 0.5) + 1, 29):
                                X = wx + ox * k * 0.5
                                Z = wz + oz * k * 0.5
                                if self._in_building(X, Z, y_ref):
                                    break
                                if road(X, Z):
                                    stranded = True
                                    break

            if PD26 and (not stranded) and kind != "path" and self._in_building(wx, wz, pts[i][1]):
                found = False
                for m in range(1, 9):
                    px = wx - nx * side * m * 0.3
                    pz = wz - nz * side * m * 0.3
                    if road(px, pz):
                        break
                    if not self._in_building(px, pz, pts[i][1]):
                        wx, wz = px, pz
                        found = True
                        break
                if not found:
                    stranded = True

            on_road.append(stranded)
            sy = S.surface_at(wx, wz) if has_surf else None
            out.append([wx, sy if sy is not None else pts[i][1] + 0.135, wz])

        edges: list[_WalkEdge] = []
        i0 = 0
        for i in range(len(out) + 1):
            if i < len(out) and not on_road[i]:
                continue
            if i - i0 >= 2:
                e = self._edge_of(out[i0:i], side, kind, info)
                if e and e.len >= 3.0:
                    edges.append(e)
            i0 = i + 1
        return edges

    def _edge_of(self, kept: list[list[float]], side: int, kind: str, info: Any) -> _WalkEdge | None:
        S = self.streamer

        def walkable(q: dict[str, Any] | None) -> bool:
            return bool(q and (not q.get("road")) and q.get("kind") != "grass")

        def info_s(x: float, z: float, t: float) -> dict[str, Any] | None:
            if S and hasattr(S, "surface_info_at"):
                return S.surface_info_at(x, z, t)
            return info(x, z) if info else None

        STEP = 0.5 if PY25 else 0.75
        NS = 12 if PY25 else 8

        def normal(pts_l: list[list[float]], i: int) -> tuple[float, float]:
            A = pts_l[max(0, i - 1)]
            B = pts_l[min(len(pts_l) - 1, i + 1)]
            dx = B[0] - A[0]
            dz = B[2] - A[2]
            L = math.hypot(dx, dz) or 1.0
            return (-dz / L) * side, (dx / L) * side

        def probe_out(pts_l: list[list[float]], i: int) -> float:
            if kind == "path" and not (LN25 and info):
                return 0.7
            if not info:
                return 2.2
            nx, nz = normal(pts_l, i)
            p = pts_l[i]
            if kind == "path":
                w = 0.0
                for k in range(1, 9):
                    X = p[0] + nx * k * 0.3
                    Z = p[2] + nz * k * 0.3
                    if (not walkable(info_s(X, Z, 0.05))) or self._in_building(X, Z, p[1]):
                        break
                    w = k * 0.3
                return w + 0.15 + 0.25
            w = 0.0
            known = False
            for k in range(1, NS + 1):
                X = p[0] + nx * k * STEP
                Z = p[2] + nz * k * STEP
                q = info_s(X, Z, 0.1) if LN25 else info(X, Z)
                if k == 1 and q is None and not (LN25 and S and S.surface_at(X, Z) is not None):
                    break
                known = True
                if (not walkable(q)) or (PY25 and self._in_building(X, Z, p[1])):
                    break
                w = k * STEP
            return w if known else 2.2

        base = 0.05 if kind == "narrow" else 0.65

        def probe_in(pts_l: list[list[float]], i: int) -> float:
            nx, nz = normal(pts_l, i)
            p = pts_l[i]
            w = 0.0
            known = False
            if LN25 and kind == "path":
                for k in range(1, 9):
                    X = p[0] - nx * k * 0.3
                    Z = p[2] - nz * k * 0.3
                    if (not walkable(info_s(X, Z, 0.05))) or self._in_building(X, Z, p[1]):
                        break
                    w = k * 0.3
                return max(0.0, w + 0.15 - 0.25)
            n_k = 11 if LN25 else 5
            for k in range(1, n_k + 1):
                X = p[0] - nx * k * 0.3
                Z = p[2] - nz * k * 0.3
                q = info(X, Z)
                if k == 1 and q is None:
                    break
                known = True
                if (not walkable(q)) or (S and S.road_at(X, Z, 0.15) is True):
                    break
                w = k * 0.3
            if LN25:
                return max(0.0, w + 0.15 - 0.5) if known else (base + 0.75)
            return min(base, max(0.0, w + 0.15 - 0.45)) if known else base

        wo = [probe_out(kept, i) for i in range(len(kept))]
        do_in = bool(PY25 and info and (kind != "path" or LN25))
        wi = [probe_in(kept, i) for i in range(len(kept))] if do_in else None

        if PY25 and info and kind != "path" and len(kept) >= 2:
            P2 = [kept[0]]
            O2 = [wo[0]]
            I2 = [wi[0]] if wi is not None else None

            def v_at(A: list[float], B: list[float], t: float) -> list[float]:
                x = A[0] + (B[0] - A[0]) * t
                z = A[2] + (B[2] - A[2]) * t
                y = A[1] + (B[1] - A[1]) * t
                sy = S.surface_at(x, z) if S else None
                return [x, sy if (sy is not None and math.isfinite(sy) and abs(sy - y) < 0.6) else y, z]

            for i in range(1, len(kept)):
                A = kept[i - 1]
                B = kept[i]
                L = math.hypot(B[0] - A[0], B[2] - A[2])
                nx = (-(B[2] - A[2]) / (L or 1.0)) * side
                nz = ((B[0] - A[0]) / (L or 1.0)) * side
                prev_bad = False
                last_o = 0.0
                last_i = 0.0
                last_d = 0.0
                d = 4.0
                while d < L - 1.5:
                    t = d / L
                    x = A[0] + (B[0] - A[0]) * t
                    z = A[2] + (B[2] - A[2]) * t
                    y = A[1] + (B[1] - A[1]) * t
                    w = wo[i - 1] + (wo[i] - wo[i - 1]) * t
                    w_in = wi[i - 1] + (wi[i] - wi[i - 1]) * t if wi is not None else 0.0
                    ox = x + nx * max(0.3, w - 0.2)
                    oz = z + nz * max(0.3, w - 0.2)
                    qo = info(ox, oz)
                    bad = qo is not None and ((not walkable(qo)) or self._in_building(ox, oz, y))
                    w_in_l = min(base, w_in) if LN25 else w_in
                    if (not bad) and wi is not None and w_in_l > 0.05:
                        ix = x - nx * (w_in_l + 0.25)
                        iz = z - nz * (w_in_l + 0.25)
                        qi = info(ix, iz)
                        bad = qi is not None and ((not walkable(qi)) or (S and S.road_at(ix, iz, 0.15) is True))
                    if not bad:
                        if prev_bad:
                            P2.append(v_at(A, B, t))
                            O2.append(min(last_o, w))
                            if I2 is not None:
                                I2.append(min(last_i, w_in))
                        prev_bad = False
                        d += 4.0
                        continue
                    back = -1
                    if (not prev_bad) and d - 4.0 > 0.5 and d - 4.0 > last_d + 0.5:
                        P2.append(v_at(A, B, (d - 4.0) / L))
                        O2.append(0.0)
                        if I2 is not None:
                            I2.append(0.0)
                        back = len(P2) - 1
                    P2.append(v_at(A, B, t))
                    k_idx = len(P2) - 1
                    P2.append(B)
                    oN = probe_out(P2, k_idx)
                    iN = probe_in(P2, k_idx) if I2 is not None else 0.0
                    P2.pop()
                    O2.append(oN)
                    if I2 is not None:
                        I2.append(iN)
                    if back >= 0:
                        tb = (d - 4.0) / L
                        O2[back] = min(oN, wo[i - 1] + (wo[i] - wo[i - 1]) * tb)
                        if I2 is not None and wi is not None:
                            I2[back] = min(iN, wi[i - 1] + (wi[i] - wi[i - 1]) * tb)
                    prev_bad = True
                    last_o = oN
                    last_i = iN
                    last_d = d
                    d += 4.0
                if prev_bad and L - last_d > 1.5:
                    O2.append(min(last_o, wo[i]))
                    if I2 is not None and wi is not None:
                        I2.append(min(last_i, wi[i]))
                    P2.append(v_at(A, B, min(1.0, (last_d + 1.0) / L)))
                P2.append(B)
                O2.append(wo[i])
                if I2 is not None and wi is not None:
                    I2.append(wi[i])
            kept = P2
            wo = O2
            wi = I2

        sorted_wo = sorted(wo)
        cum = [0.0]
        for i in range(1, len(kept)):
            cum.append(cum[i - 1] + math.hypot(kept[i][0] - kept[i - 1][0], kept[i][2] - kept[i - 1][2]))
        return _WalkEdge(
            kept,
            cum,
            cum[-1],
            side,
            wo,
            kind,
            wInA=wi,
            wOutMed=sorted_wo[int(len(sorted_wo) * 0.4)],
            wIn=0.7 if kind == "path" else (0.05 if kind == "narrow" else 0.65),
            wInCap=base if (LN25 and kind != "path" and wi is not None) else None,
        )

    def _zones(self, e: _WalkEdge) -> None:
        e.zGen = self._obsGen
        e.zK = None
        e.zF = None
        e.zLo = None
        e.zHi = None
        e.pr = None
        e.prQ = None
        G = self._obsG
        L = self._obsL
        if not G or not L or e.campus or e.kind == "path" or not (e.len > 0.0):
            return
        n = math.floor(e.len / 2.0) + 1
        zK = [-99.0] * n
        zF = [99.0] * n
        FR = 1.0 if ST26 else (1.2 if PS26Z else 3.0)
        zLo = [0.0] * n if PS26 else None
        zHi = [0.0] * n if PS26 else None
        any_hit = False
        ob = e.side or 1
        for j in range(n):
            s = self.sample(e, min(e.len, j * 2.0))
            nx = -s.dirz * ob
            nz = s.dirx * ob
            fx = s.dirx
            fz = s.dirz
            w_in_base = s.wInP if s.wInP is not None else (s.wIn if s.wIn is not None else (e.wIn if e.wIn is not None else 0.6))
            pLo = -w_in_base
            bl = s.wOut
            lat0 = pLo - 0.5
            lat1 = bl + 0.5
            cm = 0.5 * (lat0 + lat1)
            cx = s.x + nx * cm
            cz = s.z + nz * cm
            R = 4.6 + 0.5 * (lat1 - lat0)
            K = -99.0
            F = 99.0
            gx0 = math.floor((cx - R) / OBS_C)
            gx1 = math.floor((cx + R) / OBS_C)
            gz0 = math.floor((cz - R) / OBS_C)
            gz1 = math.floor((cz + R) / OBS_C)
            for gx in range(gx0, gx1 + 1):
                gbase = (gx + 32768) * 65536
                for gz in range(gz0, gz1 + 1):
                    A = G.get(gbase + gz + 32768)
                    if not A:
                        continue
                    for idx in A:
                        b = L[idx]
                        if b.y1 < s.y + 0.05 or b.y0 > s.y + 1.75:
                            continue
                        C = b._c
                        if C is None:
                            C = b._c = _box_corners(b)
                        amin = 1e9
                        amax = -1e9
                        bmin = 1e9
                        bmax = -1e9
                        for k in range(4):
                            X = C[k * 2] - s.x
                            Z = C[k * 2 + 1] - s.z
                            a = X * fx + Z * fz
                            bb = X * nx + Z * nz
                            if a < amin: amin = a
                            if a > amax: amax = a
                            if bb < bmin: bmin = bb
                            if bb > bmax: bmax = bb
                        if bmax < lat0 or bmin > lat1:
                            continue
                        kerb_side = bmin < pLo + 1.2
                        bldg_side = bmax > bl - 1.2
                        if kerb_side and bldg_side:
                            if bl - bmax <= bmin - pLo:
                                kerb_side = False
                            else:
                                bldg_side = False
                        if PS26 and b.n == "stoop":
                            kerb_side = False
                            bldg_side = True
                        if not kerb_side and not bldg_side:
                            continue
                        if kerb_side:
                            if amax >= -4.5 and amin <= 4.5 and bmax + 0.3 > K:
                                K = bmax + 0.3
                        elif amax >= -FR and amin <= FR and bmin - 0.3 < F:
                            F = bmin - 0.3
            if PD26:
                l = max(pLo, -0.5)
                while l <= bl + 0.3:
                    if self._in_building(s.x + nx * l, s.z + nz * l, s.y):
                        if l - 0.5 < F:
                            F = l - 0.5
                        break
                    l += 0.25
            zK[j] = K
            zF[j] = F
            if PS26 and zLo is not None and zHi is not None:
                pHi = max(pLo, bl - 0.5)
                w_in_s = s.wIn if s.wIn is not None else (e.wIn if e.wIn is not None else 0.6)
                lo = min(pHi, max(pLo, -w_in_s))
                hi = pHi
                if K > lo:
                    lo = min(pHi, K)
                if F < hi:
                    hi = max(pLo - 0.45, F)
                zLo[j] = lo
                zHi[j] = hi
            if K > -99.0 or F < 99.0:
                any_hit = True
        if any_hit:
            e.zK = zK
            e.zF = zF
        if PS26 and any_hit and zLo is not None and zHi is not None:
            e.zLo = zLo
            e.zHi = zHi
            R_l: list[float] = []
            j = 0
            while j < n:
                if zHi[j] - zLo[j] >= 0.5:
                    j += 1
                    continue
                k = j
                while k + 1 < n and zHi[k + 1] - zLo[k + 1] < 0.5:
                    k += 1
                a = max(3.0, j * 2.0 - 1.2)
                b_v = min(e.len - 3.0, k * 2.0 + 1.2)
                if b_v - a >= 0.5:
                    if R_l and a - R_l[-1] < 2.5:
                        R_l[-1] = b_v
                    else:
                        R_l.extend((a, b_v))
                j = k + 1
            for i in range(len(R_l) - 2, -1, -2):
                if R_l[i + 1] - R_l[i] > 9.0:
                    del R_l[i : i + 2]
            if R_l:
                e.pr = R_l
                e.prQ = [_PinchQ() for _ in range(0, len(R_l), 2)]

    def _in_pinch(self, e: _WalkEdge, d: float) -> bool:
        R = e.pr
        if not R:
            return False
        for i in range(0, len(R), 2):
            if R[i] - 1.0 <= d <= R[i + 1] + 1.0:
                return True
        return False

    def _pinch(self, p: _Ped) -> float | None:
        e = p.e
        R = e.pr if e else None
        prQ = e.prQ if e else None
        if not R or not prQ:
            p._pwS = None
            return None
        now = self._simT
        pos = p.dir > 0
        k = -1
        if pos:
            for i in range(0, len(R), 2):
                if R[i + 1] >= p.d:
                    k = i
                    break
        else:
            for i in range(len(R) - 2, -1, -2):
                if R[i] <= p.d:
                    k = i
                    break
        if k < 0:
            p._pwS = None
            return None
        q = prQ[k >> 1]
        ahead = R[k] - p.d if pos else p.d - R[k + 1]
        if ahead <= 0.0 or p._prK is q:
            if pos:
                q.tP = now
            else:
                q.tN = now
            p._prK = q
            p._pwS = None
            return None
        if ahead > 4.0:
            p._pwS = None
            return None
        busy = now - (q.tN if pos else q.tP) < 0.35
        wO = q.wN if pos else q.wP
        wOt = q.wtN if pos else q.wtP
        wM = q.wP if pos else q.wN
        wMt = q.wtP if pos else q.wtN
        mine = p._pwS if p._pwS is not None else now
        first = min(wM, mine) if now - wMt < 0.35 else mine
        theirs = (now - wOt < 0.35) and (now - wO > 3.0) and (wO < first or (wO == first and not pos))
        if (not busy) and (not theirs):
            if ahead < 1.5:
                if pos:
                    q.tP = now
                else:
                    q.tN = now
                p._prK = q
            p._pwS = None
            return None
        if p._pwS is None:
            p._pwS = now
        if pos:
            q.wP = min(q.wP, p._pwS) if now - q.wtP < 0.35 else p._pwS
            q.wtP = now
        else:
            q.wN = min(q.wN, p._pwS) if now - q.wtN < 0.35 else p._pwS
            q.wtN = now
        return max(0.0, ahead - 0.8)

    def _band(self, e: _WalkEdge, s: _Sample, d: float) -> _Band:
        B = self._bnd
        w_in_p = s.wInP if s.wInP is not None else (s.wIn if s.wIn is not None else (e.wIn if e.wIn is not None else 0.6))
        pLo = -w_in_p
        pHi = max(pLo, s.wOut - 0.5)
        w_in_s = s.wIn if s.wIn is not None else (e.wIn if e.wIn is not None else 0.6)
        lo = min(pHi, max(pLo, -w_in_s))
        hi = pHi
        if e.zGen != self._obsGen and self._zBud > 0:
            self._zBud -= 1
            self._zones(e)
        if e.zK and e.zF:
            j = max(0, min(len(e.zK) - 1, int(d * 0.5 + 0.5)))
            if e.zK[j] > lo:
                lo = min(pHi, e.zK[j])
            if e.zF[j] < hi:
                hi = max(pLo - 0.45 if PS26 else pLo, e.zF[j])
        pL = pLo
        if hi - lo < 0.3:
            if PS26:
                pL = pLo - 0.45
            lo = max(pL, min(lo, hi - 0.3))
            if hi < lo:
                hi = lo
        B.lo = lo
        B.hi = hi
        B.pLo = min(pLo, lo) if PS26 else pLo
        B.pHi = pHi
        B.pLo0 = pLo
        return B

    def _lane_line(self, B: _Band, e: _WalkEdge, dir_s: int, u: float) -> float:
        h = (B.hi - B.lo) * 0.5
        inset = min(0.15, h * 0.25)
        span = max(0.0, h - 2.0 * inset)
        right = ((e.side or 1) * (dir_s or 1)) > 0
        return B.lo + h + inset + u * span if right else B.hi - h - inset - u * span

    def _cross_off_range(self, e2: _WalkEdge, d2: float, lat1: float, dx: float, dz: float, length: float) -> tuple[float | None, float | None]:
        q = self.sample(e2, d2)
        B = self._band(e2, q, d2)
        ob2 = e2.side or 1
        nx = -dz / length
        nz = dx / length
        proj = nx * -q.dirz * ob2 + nz * q.dirx * ob2
        if abs(proj) < 0.2:
            return None, None
        a = (B.pLo - lat1) / proj
        b = (B.pHi - lat1) / proj
        return max(-0.9, min(a, b)), min(0.9, max(a, b))

    def _lane_at(self, e: _WalkEdge, d: float, dir_s: int, u: float) -> float:
        d = max(0.0, min(e.len, d))
        return self._lane_line(self._band(e, self.sample(e, d), d), e, dir_s, u)

    def _pick_lat(self, e: _WalkEdge, dir_s: int, p: _Ped | None = None) -> float:
        if LN25 and p is not None:
            p.lu = rng()
            return self._lane_at(e, p.d if p.d is not None else e.len * 0.5, dir_s, p.lu)
        if e.narrow:
            return -0.1 + rng() * 0.25
        lo = -(e.wIn if e.wIn is not None else 0.6)
        hi = max(lo + 0.3, (e.wOutMed if e.wOutMed is not None else 2.2) - 0.55)
        right = ((e.side or 1) * (dir_s or 1)) > 0
        u = rng()
        t = 0.25 + 0.75 * math.sqrt(u) if right else 0.75 * (1.0 - math.sqrt(1.0 - u))
        return lo + t * (hi - lo)

    def _car_in_path(self, ax: float, az: float, bx: float, bz: float, mid: bool = False, vw: float = 1.3) -> bool:
        T = self.traffic
        if not T or not T.cars:
            return False
        if not PY25:
            return self._car_in_path_box(ax, az, bx, bz)
        dx = bx - ax
        dz = bz - az
        L = math.hypot(dx, dz)
        if L < 1e-3:
            return False
        R = self._route
        if R is None:
            R = self._route = _RouteBuf()
        lim = min(L, 1.2) if mid else L
        n = min(95, max(2, math.ceil(lim / 0.5)))
        x0 = z0 = 1e9
        x1 = z1 = -1e9
        rx = R.x
        rz = R.z
        step = lim / n
        ux = dx / L
        uz = dz / L
        for i in range(n + 1):
            dist_i = step * i
            x = ax + ux * dist_i
            z = az + uz * dist_i
            rx[i] = x
            rz[i] = z
            if x < x0: x0 = x
            if x > x1: x1 = x
            if z < z0: z0 = z
            if z > z1: z1 = z
        R.n = n + 1
        R.step = step
        R.x0 = x0
        R.z0 = z0
        R.x1 = x1
        R.z1 = z1
        vw_c = max(0.5, vw)
        threat = False

        def check_car(c: Any) -> None:
            nonlocal threat
            if not threat and self._car_threat(c, R, mid, vw_c):
                threat = True

        T.cars_near((x0 + x1) * 0.5, (z0 + z1) * 0.5, max(x1 - x0, z1 - z0) * 0.5 + (24.0 if mid else 40.0), check_car)
        return threat

    _carInPath = _car_in_path

    def _car_threat(self, c: Any, R: _RouteBuf, mid: bool, vw: float) -> bool:
        q = c._pose
        if not q:
            return False
        T = self.traffic
        hw, hl = T.car_half(c)
        v = c.v or 0.0
        cy = math.cos(q[3])
        sy = math.sin(q[3])
        qx, qz = q[0], q[2]
        rx_l, rz_l = R.x, R.z
        rn = R.n
        rstep = R.step

        def body(x: float, z: float) -> float:
            rx = x - qx
            rz = z - qz
            lx = rx * cy - rz * sy
            lz = rx * sy + rz * cy
            dx_b = abs(lx) - hw
            dz_b = abs(lz) - hl
            return math.hypot(dx_b if dx_b > 0.0 else 0.0, dz_b if dz_b > 0.0 else 0.0)

        reach = hl + hw + (v * 1.2 if v > 0.3 else 0.0) + 1.0
        if abs(qx - (R.x0 + R.x1) * 0.5) - (R.x1 - R.x0) * 0.5 < reach and abs(qz - (R.z0 + R.z1) * 0.5) - (R.z1 - R.z0) * 0.5 < reach:
            d0 = body(rx_l[0], rz_l[0])
            lim_d = self._sq27 if (self._sq27 and v < 0.3) else 0.4
            fx = sy * v
            fz = cy * v
            for i in range(1, rn):
                xi, zi = rx_l[i], rz_l[i]
                d = body(xi, zi)
                if d < lim_d and d < d0 - 0.02:
                    return True
                if v > 0.3 and i * rstep < 2.5:
                    rx_p = xi - qx - fx
                    rz_p = zi - qz - fz
                    lx = rx_p * cy - rz_p * sy
                    lz = rx_p * sy + rz_p * cy
                    dx_b = abs(lx) - hw
                    dz_b = abs(lz) - hl
                    if math.hypot(dx_b if dx_b > 0.0 else 0.0, dz_b if dz_b > 0.0 else 0.0) < 0.4 and (i * rstep) / vw < 1.6:
                        return True
        if v < 0.3:
            return False
        P = T.car_path(c)
        pn = P["n"]
        if pn < 2:
            return False
        px_l = P["x"]
        pz_l = P["z"]
        ps_l = P["s"]
        if P["bbF"] != c._cpF:
            a = b_v = 1e9
            e_v = f_v = -1e9
            for i in range(pn):
                pxi, pzi = px_l[i], pz_l[i]
                if pxi < a: a = pxi
                if pxi > e_v: e_v = pxi
                if pzi < b_v: b_v = pzi
                if pzi > f_v: f_v = pzi
            P["bx0"] = a
            P["bz0"] = b_v
            P["bx1"] = e_v
            P["bz1"] = f_v
            P["bbF"] = c._cpF
        W = hw + 0.5
        if P["bx0"] > R.x1 + W or P["bx1"] < R.x0 - W or P["bz0"] > R.z1 + W or P["bz1"] < R.z0 - W:
            return False
        W2 = W * W
        tIn = -1.0
        tOut = -1.0
        sC = 0.0
        for i in range(rn):
            x, z = rx_l[i], rz_l[i]
            bd = 1e18
            bs = 0.0
            for j in range(1, pn):
                px = px_l[j - 1]
                pz = pz_l[j - 1]
                ex = px_l[j] - px
                ez = pz_l[j] - pz
                L2 = ex * ex + ez * ez or 1e-9
                t = max(0.0, min(1.0, ((x - px) * ex + (z - pz) * ez) / L2))
                ddx = x - px - ex * t
                ddz = z - pz - ez * t
                d2 = ddx * ddx + ddz * ddz
                if d2 < bd:
                    bd = d2
                    bs = ps_l[j - 1] + (ps_l[j] - ps_l[j - 1]) * t
            if bs >= hl - 0.3 and bd < W2:
                if tIn < 0.0:
                    tIn = (i * rstep) / vw
                    sC = bs
                tOut = ((i + 1) * rstep) / vw
        if tIn < 0.0:
            return False
        if sC - hl - 1.5 > (v * v) / (2.0 * 3.2):
            return False
        tF = max(0.0, sC - hl) / v
        tB = tF + (2.0 * hl + 0.6) / v
        return tIn < tB + 0.5 and tOut > tF - 0.6

    def _car_in_path_box(self, ax: float, az: float, bx: float, bz: float) -> bool:
        T = self.traffic
        if not T or not T.cars:
            return False
        dx = bx - ax
        dz = bz - az
        L2 = dx * dx + dz * dz or 1.0
        minX = min(ax, bx) - 16.0
        maxX = max(ax, bx) + 16.0
        minZ = min(az, bz) - 16.0
        maxZ = max(az, bz) + 16.0
        for c in T.cars:
            q = c._pose
            if not q or q[0] < minX or q[0] > maxX or q[2] < minZ or q[2] > maxZ:
                continue
            v = c.v or 0.0
            fx = math.sin(q[3])
            fz = math.cos(q[3])
            dm = T.vehDims.get(c.kind) if T.vehDims else None
            half = dm[2] * 0.5 if dm else 2.4
            wide = dm[0] * 0.5 if dm else 1.0
            for k in (0.0, 1.8):
                for a in (-half * 0.8, 0.0, half * 0.8):
                    px = q[0] + fx * (v * k + a)
                    pz = q[2] + fz * (v * k + a)
                    t = max(0.0, min(1.0, ((px - ax) * dx + (pz - az) * dz) / L2))
                    if math.hypot(px - (ax + dx * t), pz - (az + dz * t)) < wide + 0.9:
                        return True
        return False

    def spawn_buddy(self, e: _WalkEdge, d: float, lead: _Ped) -> None:
        py_d = d
        py_lat = 0.0
        py_lu: float | None = None
        if PY25:
            s0 = self.sample(e, d)
            w_in_s = s0.wIn if s0.wIn is not None else (e.wIn if e.wIn is not None else 0.6)
            lo = -w_in_s
            hi = max(lo, s0.wOut - 0.5)
            lL = max(lo, min(hi, lead.lat or 0.0))
            a0 = b0 = 0.0
            if LN25:
                B = self._band(e, s0, d)
                lo, hi = B.pLo, B.pHi
                a0 = self._lane_line(B, e, lead.dir, 0.0)
                b0 = self._lane_line(B, e, lead.dir, 1.0)
                lL = self._lane_line(B, e, lead.dir, lead.lu if lead.lu is not None else 0.5)

            def out(l: float) -> bool:
                if l < lo - 0.02 or l > hi + 0.02:
                    return True
                if LN25 and (l < min(a0, b0) - 0.1 or l > max(a0, b0) + 0.1):
                    return True
                return False

            if LN25:
                side_off = -0.62 if lL > (a0 + b0) * 0.5 else 0.62
            else:
                mid_est = ((e.wOutMed if e.wOutMed is not None else 2.2) - 0.55 - (e.wIn if e.wIn is not None else 0.6)) * 0.5
                side_off = -0.62 if (lead.lat or 0.0) > mid_est else 0.62
            behind = (not LN25) and bool(e.narrow)
            if (not behind) and out(lL + side_off):
                if not out(lL - side_off):
                    side_off = -side_off
                else:
                    behind = True
            py_d = max(0.0, min(e.len, d - (lead.dir or 1) * 0.9 if behind else d + (rng() - 0.5) * 0.3))
            if behind and abs(py_d - d) < 0.6:
                return
            py_lat = lL if behind else lL + side_off
            if LN25:
                py_lu = (lead.lu if lead.lu is not None else 0.5) if behind else (max(0.0, min(1.0, (py_lat - a0) / (b0 - a0))) if b0 != a0 else 0.5)
            q = self.sample(e, py_d)
            ob = e.side or 1
            px0 = q.x - q.dirz * ob * py_lat
            pz0 = q.z + q.dirx * ob * py_lat
            if not self._clear_at(px0, pz0, q.y, 0.4, False):
                return
            if PD26 and self._in_building(px0, pz0, q.y):
                return
        c = _offset_hsl_color(lead.color or Color(0.2, 0.2, 0.2), (rng() - 0.5) * 0.2, 0.0, (rng() - 0.5) * 0.15)
        mask = 0
        o = rng()
        if o < 0.45:
            mask |= 1
        elif o < 0.67:
            mask |= 2
        if rng() < 0.25:
            mask |= 4
        if rng() < 0.15:
            mask |= 16
        if rng() < 0.35:
            mask |= 32
        dB = (d - (lead.dir or 1) * 0.9 if e.narrow else d + (rng() - 0.5) * 0.3) if PY25 else (d - (lead.dir or 1) * 0.9 if e.narrow else d)
        ped = _Ped()
        ped.e = e
        ped.d = py_d if PY25 else max(0.0, min(e.len, dB))
        ped.dir = lead.dir
        ped.v = lead.v
        ped.phase = rng() * 10.0
        ped.idx = len(self.peds)
        ped.buddy = lead
        if PY25:
            ped.lat = py_lat
        elif e.narrow:
            ped.lat = lead.lat or 0.0
        else:
            mid_est = ((e.wOutMed if e.wOutMed is not None else 2.2) - 0.55 - (e.wIn if e.wIn is not None else 0.6)) * 0.5
            ped.lat = (lead.lat or 0.0) + (-0.62 if (lead.lat or 0.0) > mid_est else 0.62)
        if LN25:
            ped.lu = py_lu if py_lu is not None else 0.5
        ped.skin = rng()
        ped.build = 0.86 + rng() * 0.3
        ped.amp = lead.amp
        ped.mask = mask
        ped.bagTone = rng()
        ped.umbTone = rng()
        ped.color = c
        self.peds.append(ped)
        self.mesh.set_color_at(ped.idx, c)
        self.mesh.instance_color.needs_update = True
        self.rig.set_anim(ped.idx, ped.phase, ped.v * 4.4, ped.amp, ped.skin)
        self.rig.set_style(ped.idx, ped.mask, ped.bagTone, ped.umbTone)
        self.mesh.count = len(self.peds)

    spawnBuddy = spawn_buddy

    def sample(self, e: _WalkEdge, d: float) -> _Sample:
        d = max(0.0, min(e.len, d))
        cum = e.cum
        lo = 1
        hi = len(cum) - 1
        while lo < hi:
            m = (lo + hi) >> 1
            if cum[m] < d:
                lo = m + 1
            else:
                hi = m
        i = lo
        t = (d - cum[i - 1]) / max(0.001, cum[i] - cum[i - 1])
        pts = e.pts
        A = pts[i - 1]
        B = pts[i]
        dx = B[0] - A[0]
        dz = B[2] - A[2]
        L = math.hypot(dx, dz) or 1.0
        wo = e.wOut[i - 1] + (e.wOut[i] - e.wOut[i - 1]) * t if e.wOut else 2.2
        wr = min(e.wInA[i - 1], e.wInA[i]) if e.wInA is not None else None
        wi = (wr - 0.75) if (wr is not None and e.wInCap is not None) else wr
        return _Sample(
            A[0] + dx * t,
            A[1] + (B[1] - A[1]) * t,
            A[2] + dz * t,
            dx / L,
            dz / L,
            wo,
            wi,
            wr,
        )

    def update(self, dt: float, px: float, pz: float, _player_vel: Any = None) -> None:
        if self._campusTodo is not None:
            self._campusF += 1
            if self._campusF % 20 == 0:
                self._build_campus()
        self._zBud = 3
        self._simT += dt
        T = self.traffic
        S = self.streamer
        if PY25:
            self._hash_walkers()
            if LW26 and self.lensAt is not None:
                c = self.lensAt
                L = self._lensQ
                if L is None:
                    L = self._lensQ = _LensQ()
                if L._x is not None and dt > 0.0:
                    if math.hypot(c.x - L._x, c.z - L._z) > 5.0:
                        L._vx = L._vz = 0.0
                    else:
                        k = min(1.0, dt * 8.0)
                        L._vx += ((c.x - L._x) / dt - L._vx) * k
                        L._vz += ((c.z - L._z) / dt - L._vz) * k
                L._x = c.x
                L._y = c.y - 1.7
                L._z = c.z
            if PL42 or PL42LOG:
                self._pl42_update(dt)
            self._obsF += 1
            oa = self._obsAt
            if self._obsF % 30 == 29:
                inst = S.ctx.get("instancer") if (S and isinstance(S.ctx, dict)) else None
                pools = inst.get("pools") if isinstance(inst, dict) else None
                ver = 0
                if pools:
                    for n_p, q_p in pools.items():
                        if OBS_POOL.match(n_p):
                            ver = (ver * 31 + int(q_p.get("ver", 0)) + int(q_p.get("top", 0))) % 1000000000
                if ver != self._obsVer:
                    self._obsVer = ver
                    self._obsDirty = True
            if (oa is None) or (self._obsDirty and self._obsF > 45) or ((px - oa[0]) ** 2 + (pz - oa[1]) ** 2 > 6400.0):
                self._obsDirty = False
                self._obsF = 0
                self._obs_build(px, pz)
                self._obsGen += 1
            if T and T.parkedRecs is not None:
                self._pkF += 1
                if self._pkF % 30 == 1:
                    sig = len(T.parkedRecs)
                    for recs in T.parkedRecs.values():
                        sig = (sig * 31 + len(recs)) % 1000000000
                    if sig != self._pkSig:
                        self._pkSig = sig
                        self._park_build()

        self.rig.time_ref["value"] += dt
        if len(self.peds) - self.apiCount - self._seatedN < self.target and len(self.walkEdges) > 20:
            self._nearT -= dt
            if self._near is None or self._nearT <= 0.0:
                self._nearT = 0.5
                near: list[_WalkEdge] = []
                near_w: list[float] = []
                near_close = 0
                acc = 0.0
                for e in self.walkEdges:
                    if e.dead or e.len < _min_len(e) or not e.pts:
                        continue
                    mp = e.pts[len(e.pts) >> 1]
                    dm = math.hypot(mp[0] - px, mp[2] - pz)
                    half_l = e.len * 0.5
                    if SPAWN_R0 - half_l < dm < SPAWN_R1 + half_l:
                        near.append(e)
                        if dm < 80.0 + half_l:
                            near_close += 1
                        acc += e.len * (e.busy or 1.0) / (1.0 + (dm / 70.0) ** 2)
                        near_w.append(acc)
                self._near = near
                self._nearW = near_w
                self._nearClose = near_close

            if self._nearClose:
                near = self._near or []
                near_w = self._nearW or []
                pool = near if near else self.walkEdges
                has_near = bool(near)
                total_w = near_w[-1] if near_w else 0.0
                for _ in range(16):
                    if has_near and total_w > 0.0:
                        r = rng() * total_w
                        lo_i = 0
                        hi_i = len(near_w) - 1
                        while lo_i < hi_i:
                            m_i = (lo_i + hi_i) >> 1
                            if near_w[m_i] < r:
                                lo_i = m_i + 1
                            else:
                                hi_i = m_i
                        e = near[lo_i]
                    else:
                        e = pool[int(rng() * len(pool))]
                    if not e or e.dead or e.len < _min_len(e):
                        continue
                    d = e.len * rng()
                    s = self.sample(e, d)
                    if math.hypot(s.x - px, s.z - pz) < SPAWN_R0 or math.hypot(s.x - px, s.z - pz) > SPAWN_R1:
                        continue
                    if spawn_guard.on and spawn_guard.in_view(s.x, s.y + 0.9, s.z, 1.2):
                        continue
                    if len(self.peds) >= self.cap:
                        break
                    dir0 = 1 if rng() < 0.5 else -1
                    lu0 = rng()
                    lat0 = self._lane_at(e, d, dir0, lu0) if LN25 else self._pick_lat(e, dir0)
                    if PY25:
                        ob0 = e.side or 1
                        w_in_s = s.wIn if s.wIn is not None else (e.wIn if e.wIn is not None else 0.6)
                        l0 = lat0 if LN25 else max(-w_in_s, min(lat0, s.wOut - 0.5))
                        px0 = s.x - s.dirz * ob0 * l0
                        pz0 = s.z + s.dirx * ob0 * l0
                        if not self._clear_at(px0, pz0, s.y, 0.4):
                            continue
                        if LN25 and self._in_building(px0, pz0, s.y):
                            continue
                    c = self._outfit_color()
                    mask = 0
                    o = rng()
                    if o < 0.45:
                        mask |= 1
                    elif o < 0.67:
                        mask |= 2
                    if rng() < 0.27:
                        mask |= 4
                    if rng() < 0.34 and not (mask & 4):
                        mask |= 8
                    if rng() < 0.15:
                        mask |= 16
                    if rng() < 0.35:
                        mask |= 32
                    ped = _Ped()
                    ped.e = e
                    ped.d = d
                    ped.dir = dir0
                    ped.v = 1.05 + rng() * 0.45
                    ped.lat = lat0
                    if LN25:
                        ped.lu = lu0
                    ped.late = rng() < 0.16
                    ped.phase = rng() * 10.0
                    ped.idx = len(self.peds)
                    ped.skin = rng()
                    ped.build = 0.86 + rng() * 0.3
                    ped.amp = 0.85 + rng() * 0.3
                    ped.mask = mask
                    ped.bagTone = rng()
                    ped.umbTone = rng()
                    if rng() < 0.12:
                        ped.stand = 8.0 + rng() * 40.0
                        ped.standFace = (1, 1, -1, 0)[int(rng() * 4)]
                    ped.color = c
                    self.peds.append(ped)
                    self.mesh.set_color_at(ped.idx, c)
                    self.mesh.instance_color.needs_update = True
                    self.rig.set_anim(ped.idx, ped.phase, ped.v * 4.4, ped.amp, ped.skin)
                    self.rig.set_style(ped.idx, ped.mask, ped.bagTone, ped.umbTone)
                    self.mesh.count = len(self.peds)
                    if rng() < 0.2 and len(self.peds) < self.cap and e.len > 16.0:
                        d2 = max(1.0, min(e.len - 1.0, d)) if PY25 else max(1.0, min(e.len - 1.0, d + 0.9))
                        self.spawn_buddy(e, d2, ped)

        if SW31 and hasattr(self.rig, "set_pose") and hasattr(self.rig, "seat_of"):
            self._seats_update(px, pz)

        crossers: list[float] = []
        crossV: list[float] = []
        sig_time = T.time if T else 0.0
        has_road_at = S is not None and hasattr(S, "road_at")
        has_set_pace = hasattr(self.rig, "set_pace")
        v3 = self._v3
        mesh_trs = self.mesh.set_matrix_trs_y3
        rig_set_amp = self.rig.set_amp
        rig_set_pace = self.rig.set_pace if has_set_pace else None
        i = len(self.peds) - 1
        while i >= 0:
            p = self.peds[i]
            if p.manual:
                i -= 1
                continue
            if p.seat is not None:
                self._seated_place(p, dt)
                i -= 1
                continue
            c = p.cross
            if c is not None:
                if HP26 and (c.stT or 0.0) > 5.0:
                    c.x0, c.x1 = c.x1, c.x0
                    c.y0, c.y1 = c.y1, c.y0
                    c.z0, c.z1 = c.z1, c.z0
                    c.t = 1.0 - c.t
                    c.off = -(c.off or 0.0)
                    c.stT = 0.0
                    c.e2 = p.e
                    c.d2 = p.d
                    c.dir2 = -p.dir
                    c.lat1 = p.latS if p.latS is not None else p.lat
                    c.lu = p.lu
                    c.oLo = None
                    c.oHi = None
                    p._latA = None
                    p._vT = 1.0
                ux = (c.x1 - c.x0) / c.len
                uz = (c.z1 - c.z0) / c.len
                nx = -uz
                nz = ux
                off = (c.off or 0.0) if PY25 else 0.0
                if dt > 0.0:
                    chk = (c.chk or 0.0) - dt
                    c.chk = chk
                    if chk <= 0.0:
                        c.chk = 0.2 if PY25 else 0.25
                        cx0 = c.x0 + (c.x1 - c.x0) * c.t + nx * off
                        cz0 = c.z0 + (c.z1 - c.z0) * c.t + nz * off
                        la = min(1.0, c.t + 1.6 / c.len)
                        hT_v = c.hT or 0.0
                        self._sq27 = (0.12 if hT_v > 8.0 else (0.3 if hT_v > 4.0 else 0.0)) if (XW27 and c.road) else 0.0
                        c.blocked = c.t < 1.0 and self._car_in_path(
                            cx0, cz0, c.x0 + (c.x1 - c.x0) * la + nx * off, c.z0 + (c.z1 - c.z0) * la + nz * off, True, p.v
                        )
                        self._sq27 = 0.0
                if XW27 and dt > 0.0 and c.road:
                    c.hT = (c.hT or 0.0) + dt if c.blocked else 0.0
                if XW27 and dt > 0.0 and c.road and not c.wide:
                    c.blkT = (c.blkT or 0.0) + dt if c.blocked else 0.0
                    if c.blkT > 1.0:
                        c.wide = True
                xwR = 2.2 if (XW27 and c.wide) else 0.9
                hurry = 1.35 if (c.ew is not None and walk_time_left(sig_time, c.ew) <= 0.0) else 1.0
                if PY25:
                    tt = min(1.0, c.t)
                    if dt > 0.0:
                        avt = (p._avT or 0.0) - dt
                        p._avT = avt
                        if avt <= 0.0:
                            p._avT = 0.1
                            oR = 0.3 if (LN25 and not c.road) else xwR
                            self._avoid(
                                p,
                                c.x0 + (c.x1 - c.x0) * tt + nx * off,
                                c.y0 + (c.y1 - c.y0) * tt,
                                c.z0 + (c.z1 - c.z0) * tt + nz * off,
                                ux, uz, nx, nz, -oR, oR, 0.0, off, p.v * hurry * (c.vf if c.vf is not None else 1.0), 1
                            )
                    oR2 = 0.3 if (LN25 and not c.road) else xwR
                    offT = max(-oR2, min(oR2, p._latA if p._latA is not None else 0.0))
                    if LN25 and c.t > 0.7 and c.oLo is not None and c.oHi is not None:
                        offT = max(c.oLo, min(c.oHi, offT))
                    c.off = off + max(-0.8 * dt, min(0.8 * dt, (offT - off) * min(1.0, dt * 2.5)))
                    pv = p._vT if p._vT is not None else 1.0
                    vT = 0.0 if c.blocked else (min(p._vTh if p._vTh is not None else 1.0, max(0.35, pv)) if (c.road and 0.12 < c.t < 0.88) else pv)
                    vf = c.vf if c.vf is not None else (p.vf if p.vf is not None else 1.0)
                    c.vf = vf + max(-2.5 * dt, min(1.2 * dt, vT - vf))
                    if HP26 and (not c.road) and dt > 0.0:
                        c.stT = ((c.stT or 0.0) + dt) if ((not c.blocked) and c.vf < 0.1 and 0.05 < c.t < 0.95) else 0.0
                    c.t += (p.v * hurry * c.vf * dt) / c.len
                elif not c.blocked:
                    c.t += (p.v * hurry * dt) / c.len
                offN = c.off if PY25 else 0.0
                offN = offN or 0.0
                ct_lim = min(1.0, c.t)
                cx = c.x0 + (c.x1 - c.x0) * ct_lim + nx * offN
                cz = c.z0 + (c.z1 - c.z0) * ct_lim + nz * offN
                cy = c.y0 + (c.y1 - c.y0) * ct_lim
                cvf = c.vf if c.vf is not None else 1.0
                walkingC = (cvf > 0.22) if PY25 else (not c.blocked)
                rig_set_amp(p.idx, 1.0 if walkingC else 0.0)
                if PY25 and rig_set_pace:
                    rig_set_pace(p.idx, max(0.35, cvf) if walkingC else 1.0)
                crossers.extend((cx, cz))
                sp = 0.0 if (c.t >= 1.0 if PY25 else (c.blocked or c.t >= 1.0)) else ((p.v * hurry) / c.len) * (cvf if PY25 else 1.0)
                crossV.extend(((c.x1 - c.x0) * sp, (c.z1 - c.z0) * sp))
                yaw = self._turn(p, math.atan2(c.x1 - c.x0, c.z1 - c.z0), dt)
                bw = p.build or 1.0
                mesh_trs(p.idx, cx, cy, cz, yaw, bw, 0.92 + ((p.idx * 29) % 10) / 55.0, bw)
                if PY25:
                    self._track(p, cx, cy, cz, dt)
                if c.t >= 1.0:
                    p.e = c.e2
                    p.d = c.d2
                    p.dir = c.dir2 if c.dir2 is not None else (1 if rng() < 0.5 else -1)
                    p.lat = p.latS = c.lat1
                    p.cross = None
                    if LN25:
                        p.lu = c.lu if c.lu is not None else rng()
                    if PY25:
                        q = self.sample(p.e, p.d)
                        ob2 = p.e.side or 1
                        p.latS = c.lat1 + offN * (nx * -q.dirz * ob2 + nz * q.dirx * ob2)
                        p.vf = c.vf
                        p._latA = None
                i -= 1
                continue

            if (p.stand or 0.0) > 0.0:
                p.stand = (p.stand or 0.0) - dt
                if PY25 and p._obsGen != self._obsGen:
                    p._obsGen = self._obsGen
                    if not self._clear_at(p._x, p._z, p._y, 0.25, False):
                        p.stand = 0.0
                if LW26 and self._in_lens_way(p, 6.0):
                    p.stand = 0.0
            elif (
                (not p.waiting)
                and rng() < dt * 0.003
                and ((not PY25) or self._clear_at(p._x, p._z, p._y, 0.75, False))
                and not (LW26 and self._in_lens_way(p, 14.0))
                and not (PD26 and p._x is not None and p._z is not None and self._soft_at(p._x, p._z))
                and not (PS26P and p.e and p.e.pr and self._in_pinch(p.e, p.d))
            ):
                p.stand = 5.0 + rng() * 25.0
                p.standFace = (1, -1, 0)[int(rng() * 3)]

            if (not p.waiting) and not ((p.stand or 0.0) > 0.0):
                p.d += p.v * ((p.vf if p.vf is not None else 1.0) if PY25 else 1.0) * dt * p.dir

            gave_up = False
            pe = p.e
            if PY25 and p.waiting:
                p.waitT += dt
                if p.waitT > 48.0:
                    p.waitT = 0.0
                    p.waiting = False
                    p.pick = None
                    p.carHold = False
                    p.pkT = 0.0
                    p.dir = -p.dir
                    p.lat = self._pick_lat(pe, p.dir, p)
                    gave_up = True

            if (not gave_up) and (pe.dead or p.d <= 0.0 or p.d >= pe.len or p.waiting):
                end = self.sample(pe, pe.len if p.dir > 0 else 0.0)
                near_signal = False
                if PY25:
                    ns = pe._sigB if p.dir > 0 else pe._sigA
                    if ns is None or ns[0] != self._sigVer:
                        hit_sig = False
                        ex, ez = end.x, end.z
                        for sx, sz in self.signals:
                            if abs(sx - ex) < 15.0 and abs(sz - ez) < 15.0:
                                hit_sig = True
                                break
                        ns = (self._sigVer, hit_sig)
                        if p.dir > 0:
                            pe._sigB = ns
                        else:
                            pe._sigA = ns
                    near_signal = ns[1]
                else:
                    ex, ez = end.x, end.z
                    for sx, sz in self.signals:
                        if abs(sx - ex) < 9.0 and abs(sz - ez) < 9.0:
                            near_signal = True
                            break

                walk_left = math.inf
                serves_ew = False
                if near_signal and not pe.dead:
                    serves_ew = abs(end.dirx) > abs(end.dirz)
                    walk_left = walk_time_left(sig_time, serves_ew)
                    if walk_left <= 0.0:
                        p.waiting = True
                        pad_e = 0.05 if PY25 else 0.4
                        p.d = max(pad_e, min(pe.len - pad_e, p.d))
                        if PY25:
                            p.redWait = True
                            p.goT = None
                    else:
                        p.waiting = False

                if not p.waiting:
                    pad_h = 0.05 if PY25 else 0.4
                    here = self.sample(pe, max(pad_h, min(pe.len - pad_h, p.d)))
                    best = p.pick if (p.pick is not None and (not p.pick.e2.dead) and (not pe.dead)) else None
                    if best is None and (not pe.dead) and rng() >= (0.04 if TB27 else 0.2):
                        cands: list[_Pick] = []
                        elist = self._near if self._near else self.walkEdges
                        hx, hz = here.x, here.z
                        for e2 in elist:
                            if e2 is pe or e2.dead or e2.len < _min_len(e2) or len(e2.pts) < 2:
                                continue
                            A = e2.pts[0]
                            Bq = e2.pts[-1]
                            if (A[0] - hx) ** 2 + (A[2] - hz) ** 2 > 1400.0 and (Bq[0] - hx) ** 2 + (Bq[2] - hz) ** 2 > 1400.0:
                                continue
                            for dd in (1.5, e2.len - 1.5):
                                q = self.sample(e2, dd)
                                dist2 = (q.x - hx) ** 2 + (q.z - hz) ** 2
                                if 25.0 < dist2 < 1156.0 and not ((PY25 or pe.campus or e2.campus) and self._cross_blocked(here, q)):
                                    cands.append(_Pick(e2, dd, q, dist2))
                        if cands:
                            cands.sort(key=lambda it: it.dist2)
                            if PD26:
                                cands2: list[_Pick] = []
                                for it in cands:
                                    if not self._over_lawn(here, it.q):
                                        cands2.append(it)
                                        if len(cands2) >= 2:
                                            break
                                cands = cands2
                            if cands:
                                best = cands[1 if (len(cands) > 1 and rng() < 0.35) else 0]

                    if best is not None:
                        dir2 = 1 if best.d2 < best.e2.len * 0.5 else -1
                        lat0 = p.latS if p.latS is not None else (p.lat or 0.0)
                        lu1 = rng()
                        d_samp = max(6.0, min(best.e2.len - 6.0, best.d2)) if best.e2.len > 12.0 else best.d2
                        lat1 = self._lane_at(best.e2, d_samp, dir2, lu1) if LN25 else self._pick_lat(best.e2, dir2)
                        ob_b = best.e2.side or 1
                        x0 = here.x - here.dirz * (pe.side or 1) * lat0
                        z0 = here.z + here.dirx * (pe.side or 1) * lat0
                        x1 = best.q.x - best.q.dirz * ob_b * lat1
                        z1 = best.q.z + best.q.dirx * ob_b * lat1
                        length = max(0.5, math.hypot(x1 - x0, z1 - z0))
                        roadway = length > 9.0
                        if PY25:
                            if (not roadway) and has_road_at and S.road_at((x0 + x1) * 0.5, (z0 + z1) * 0.5, 0.2) is True:
                                roadway = True
                            if roadway and abs(((x1 - x0) * best.q.dirx + (z1 - z0) * best.q.dirz) / length) > 0.7:
                                cap_l = 2.9 if best.e2.narrow else 2.3
                                if lat1 > cap_l:
                                    lat1 = cap_l
                                    x1 = best.q.x - best.q.dirz * ob_b * lat1
                                    z1 = best.q.z + best.q.dirx * ob_b * lat1
                                    length = max(0.5, math.hypot(x1 - x0, z1 - z0))
                            if roadway and self._line_hits_parked(x0, z0, x1, z1, 0.45):
                                ok_p = False
                                for l_try in (min(lat1, 1.2), 0.3, -0.3):
                                    xa = best.q.x - best.q.dirz * ob_b * l_try
                                    za = best.q.z + best.q.dirx * ob_b * l_try
                                    if not self._line_hits_parked(x0, z0, xa, za, 0.45):
                                        lat1 = l_try
                                        x1, z1 = xa, za
                                        length = max(0.5, math.hypot(x1 - x0, z1 - z0))
                                        ok_p = True
                                        break
                                if not ok_p:
                                    p.pkT += dt
                                    p.lat = min(p.lat or 0.0, 0.2)
                                    if p.pkT > 4.0:
                                        p.pkT = 0.0
                                        p.pick = None
                                        best = None
                                    else:
                                        p.waiting = True
                                        p.pick = best
                        if best is not None:
                            need = min(length / p.v, 14.0) if PY25 else length / p.v
                            hold = (PY25 and p.waiting and p.pick is best and p.pkT > 0.0) or (
                                roadway and (walk_left != math.inf) and walk_left + 5.0 < (0.45 if p.late else 1.0) * need
                            )
                            if PY25 and (not hold) and roadway and p.redWait and walk_left != math.inf:
                                if p.goT is None:
                                    p.goT = 0.2 + rng() * 1.3
                                p.goT -= dt
                                if p.goT > 0.0:
                                    hold = True
                            if (not hold) and (roadway or PD26):
                                if (not PY25) or p.pick is not best or (p.carT - dt) <= 0.0:
                                    p.carT = 0.2
                                    p.carHold = self._car_in_path(x0, z0, x1, z1, False, p.v)
                                else:
                                    p.carT -= dt
                                if p.carHold:
                                    hold = True
                                if PY25:
                                    p.carHoldT = (p.carHoldT + dt) if p.carHold else 0.0
                                    if p.carHoldT > 6.0:
                                        p.carHoldT = 0.0
                                        p.carHold = False
                                        hold = False
                                        best = None
                            if best is None:
                                pass
                            elif hold:
                                p.waiting = True
                                p.pick = best
                                pad_e = 0.05 if PY25 else 0.4
                                p.d = max(pad_e, min(pe.len - pad_e, p.d))
                            else:
                                p.pick = None
                                oLo, oHi = self._cross_off_range(best.e2, d_samp, lat1, x1 - x0, z1 - z0, length) if LN25 else (None, None)
                                p.cross = _Cross(
                                    x0, here.y, z0, x1, best.q.y, z1,
                                    lat1, serves_ew if roadway else None, roadway, length,
                                    best.e2, best.d2, dir2, lu1, oLo, oHi,
                                )
                                p.pkT = 0.0
                                p.waitT = 0.0
                                p.redWait = False
                                p.goT = None

                    if best is None:
                        if PY25:
                            p.waiting = False
                            p.pick = None
                            p.waitT = 0.0
                            p.redWait = False
                            p.goT = None
                        p.dir = -p.dir
                        pad_e = 0.05 if PY25 else 0.5
                        p.d = max(pad_e, min(pe.len - pad_e, p.d))
                        p.lat = self._pick_lat(pe, p.dir, p)

            s = self.sample(pe, p.d)
            if math.hypot(s.x - px, s.z - pz) > DESPAWN_R and not p.api:
                self._remove(i)
                i -= 1
                continue

            ob = pe.side or 1
            w_in_e = pe.wIn if pe.wIn is not None else 0.6
            latT = min(p.lat or 0.0, max(-w_in_e, s.wOut - 0.5))
            moving = not (p.waiting or (p.stand or 0.0) > 0.0)
            if LN25 and dt > 0.0 and moving:
                if p._bkT is None:
                    p._bkT = (p.idx % 7) * 0.06
                p._bkT -= dt
                if p._bkT <= 0.0:
                    p._bkT = 0.4
                    la = p.latS or 0.0
                    dA = p.d + p.dir * 1.2
                    if 0.0 < dA < pe.len:
                        q = self.sample(pe, dA)
                        if self._in_building(q.x - q.dirz * ob * la, q.z + q.dirx * ob * la, q.y):
                            clear = False
                            if PD26:
                                if pe.zGen != self._obsGen:
                                    self._zones(pe)
                                B2 = self._band(pe, q, dA)
                                l2 = max(B2.lo, min(B2.hi, self._lane_line(B2, pe, p.dir, p.lu if p.lu is not None else 0.5)))
                                clear = not self._in_building(q.x - q.dirz * ob * l2, q.z + q.dirx * ob * l2, q.y)
                                if clear:
                                    p._latA = None
                            if not clear:
                                p.dir = -p.dir
                                p.lat = self._pick_lat(pe, p.dir, p)
                                p._latA = None

            if PY25:
                if LN25:
                    B = self._band(pe, s, p.d)
                    lo = B.pLo
                    hi = B.pHi
                    if ST26 and pe.zK and pe.zF and pe.zGen == self._obsGen:
                        j2 = max(0, min(len(pe.zK) - 1, int((p.d + p.dir * 2.0) * 0.5 + 0.5)))
                        l2 = max(B.lo, min(B.pHi, pe.zK[j2]))
                        h2 = min(B.hi, max(B.pLo, pe.zF[j2]))
                        if h2 - l2 < 0.3:
                            l2 = max(B.pLo, min(l2, h2 - 0.3))
                            if h2 < l2:
                                h2 = l2
                        B.lo = l2
                        B.hi = h2
                    if p.lu is None:
                        p.lu = rng()
                    if (p.d < 6.0 or pe.len - p.d < 6.0) and pe.len > 12.0:
                        sR = self.sample(pe, 6.0 if p.d < 6.0 else pe.len - 6.0)
                        hR = max(lo, sR.wOut - 0.5)
                        if hi > hR:
                            hi = hR
                            if B.hi > hR:
                                B.hi = max(B.lo, hR)
                    if PS26Z and pe.zLo and pe.zHi and pe.zGen == self._obsGen:
                        zH = pe.zHi
                        jA = int((p.d - p.dir) * 0.5 + 0.5)
                        jB = int((p.d + p.dir * 4.0) * 0.5 + 0.5)
                        l2 = B.lo
                        h2 = B.hi
                        ja0 = max(0, min(jA, jB))
                        jb0 = min(len(zH) - 1, max(jA, jB))
                        for j_idx in range(ja0, jb0 + 1):
                            if zH[j_idx] < h2:
                                h2 = zH[j_idx]
                        l2 = min(l2, B.pHi)
                        h2 = max(h2, B.pLo0 - 0.45)
                        if h2 - l2 < 0.3:
                            l2 = max(B.pLo0 - 0.45, min(l2, h2 - 0.3))
                            if h2 < l2:
                                h2 = l2
                        B.lo = l2
                        B.hi = h2
                        if l2 < lo:
                            lo = l2
                    want = max(lo, min(hi, self._lane_line(B, pe, p.dir, p.lu)))
                    if PS26:
                        p._pwA = self._pinch(p) if (PS26P and pe.pr and moving) else None
                        if p._pwA is not None:
                            want = max(lo, min(hi, p.latS if p.latS is not None else want))
                            if p._pwS is not None and self._simT - p._pwS > 20.0:
                                p._pwS = None
                                p._pwA = None
                                p.dir = -p.dir
                                p.lat = self._pick_lat(pe, p.dir, p)
                                p._latA = None
                    if p.pkT > 0.0:
                        want = max(lo, min(want, 0.2))
                    to_end = pe.len - p.d if p.dir > 0 else p.d
                    p._kerb = bool(p.waiting) or to_end < 4.0 or (p.latS if p.latS is not None else want) < B.pLo + 1.0 or pe.campus or pe.kind == "path"
                else:
                    w_in_s = s.wIn if s.wIn is not None else w_in_e
                    lo = -w_in_s
                    hi = max(lo, s.wOut - 0.5)
                    want = max(lo, min(hi, p.lat or 0.0))

                if (not pe.campus) and pe.kind != "path":
                    to_end = pe.len - p.d if p.dir > 0 else p.d
                    if to_end < 7.0:
                        cap_f = (2.9 if pe.narrow else 2.3) + max(0.0, to_end - 2.0) * 0.9
                        want = max(lo, min(want, cap_f))

                cur = p.latS if p.latS is not None else want
                if dt > 0.0:
                    if p._avT is None:
                        p._avT = (p.idx % 5) * 0.02
                    p._avT -= dt
                    if p._avT <= 0.0:
                        p._avT = 0.1
                        fx = s.dirx * p.dir
                        fz = s.dirz * p.dir
                        nx = -s.dirz * ob
                        nz = s.dirx * ob
                        self._avoid(
                            p,
                            s.x + nx * cur, s.y, s.z + nz * cur,
                            fx, fz, nx, nz, lo, hi, want, cur,
                            p.v * (p.vf if p.vf is not None else 1.0),
                            1 if ob * p.dir > 0 else -1,
                            moving,
                        )
                        if (not moving) and (p._latA is None or abs(p._latA - want) > 0.5 or p._sq):
                            p._latA = cur
                latT = max(lo, min(hi, p._latA)) if p._latA is not None else want
                if p.latS is None:
                    p.latS = latT
                else:
                    p.latS = cur + max(-0.8 * dt, min(0.8 * dt, (latT - cur) * min(1.0, dt * 2.5)))
                p._latV = (p.latS - cur) / dt if dt > 0.0 else p._latV
                if moving:
                    pv = p._vT if p._vT is not None else 1.0
                    vT = min(pv, max(0.0, min(1.0, (p._pwA - 0.05) / 0.7))) if (PS26 and p._pwA is not None) else pv
                else:
                    vT = 0.0
                vf = p.vf if p.vf is not None else 1.0
                p.vf = vf + max(-2.5 * dt, min(1.2 * dt, vT - vf))
                if (not moving) or not (p.vf < 0.1) or p._vBy == 4 or p._vBy == 3 or p._vBy < 0 or (PS26 and p._pwA is not None):
                    p.blockT = 0.0
                else:
                    p.blockT += dt
                    if p.blockT > (6.0 if p._vBy == 5 else 3.0) + (p.idx % 4) * 0.7:
                        p.blockT = 0.0
                        p.dir = -p.dir
                        p.lat = self._pick_lat(pe, p.dir, p)
                        p._latA = None
                moving = moving and p.vf > 0.22
                if rig_set_pace:
                    rig_set_pace(p.idx, max(0.35, p.vf) if moving else 1.0)
            else:
                p.latS = latT if p.latS is None else p.latS + (latT - p.latS) * min(1.0, dt * 0.9)

            rig_set_amp(p.idx, 1.0 if moving else 0.0)
            lat = p.latS if p.latS is not None else latT
            vx = s.x - s.dirz * ob * lat
            vy = s.y
            vz = s.z + s.dirx * ob * lat
            if CT39 and in_park39(vx, vz):
                if p._ctX is None or abs(p._ctX - vx) + abs(p._ctZ - vz) > 0.4:
                    v3.x = vx
                    v3.y = vy + 0.7
                    v3.z = vz
                    w_res = COLLIDERS.resolve(v3, 0.02, 0.1)
                    wg = w_res.get("ground")
                    p._ctD = (wg - vy) if (wg is not None and vy - 0.05 < wg < vy + 0.75) else 0.0
                    p._ctX = vx
                    p._ctZ = vz
                vy += p._ctD
            face = (p.standFace or 0) if (p.stand or 0.0) > 0.0 else 0
            fwd = (p.v * (p.vf if p.vf is not None else 1.0)) if (PY25 and moving) else 1.0
            side_v = (p._latV or 0.0) if (PY25 and moving) else 0.0
            want_yaw = (
                math.atan2(-s.dirz * ob * face, s.dirx * ob * face)
                if face
                else math.atan2(s.dirx * p.dir * fwd - s.dirz * ob * side_v, s.dirz * p.dir * fwd + s.dirx * ob * side_v)
            )
            yaw = self._turn(p, want_yaw, dt)
            bw = p.build or 1.0
            mesh_trs(p.idx, vx, vy, vz, yaw, bw, 0.92 + ((p.idx * 29) % 10) / 55.0, bw)
            if PY25:
                self._track(p, vx, vy, vz, dt)
            i -= 1

        if T:
            T._crossers = crossers
            T._crossV = crossV
            if PY25:
                T._walkerHash = self._wh
            T._walkerKerb = LN25
        self.mesh.instance_matrix.needs_update = True
        if hasattr(self.rig, "update"):
            self.rig.update(dt)

    def _pl42_update(self, dt: float) -> None:
        S = self.pl42
        if not S or not S.get("lens") or not S.get("body"):
            self._plQ = None
            return
        Q = self._plQ
        if Q is None:
            Q = self._plQ = [_PlPt(1.8), _PlPt(1.3), _PlPt(1.2), _PlPt(1.0)]
        lens = S["lens"]
        body = S["body"]
        for i in range(4):
            f = i / 3.0
            o = Q[i]
            x = lens[0] + (body[0] - lens[0]) * f
            z = lens[2] + (body[2] - lens[2]) * f
            if o._x is not None and dt > 0.0 and math.hypot(x - o._x, z - o._z) < 5.0:
                k = min(1.0, dt * 8.0)
                o._vx += ((x - o._x) / dt - o._vx) * k
                o._vz += ((z - o._z) / dt - o._vz) * k
            elif o._x is None or math.hypot(x - o._x, z - o._z) >= 5.0:
                o._vx = 0.0
                o._vz = 0.0
            o._x = x
            o._y = body[1]
            o._z = z
        if PL42 and S.get("hold") and dt > 0.0:
            for p in self.peds:
                if p._x is None or p.player or p.ghost or p.e is None or p.cross is not None:
                    continue
                if abs((p._y if p._y is not None else body[1]) - body[1]) > 1.6:
                    continue
                if math.hypot(p._x - lens[0], p._z - lens[2]) > 2.2 and math.hypot(p._x - body[0], p._z - body[2]) > 1.6:
                    continue
                if p._pl42T is not None and self._simT - p._pl42T < 3.0:
                    continue
                p._pl42T = self._simT
                p.stand = 0.0
                p.dir = -p.dir
                p.lat = self._pick_lat(p.e, p.dir, p)
                p._latA = None

    def _hash_walkers(self) -> None:
        H = self._wh
        if H is None:
            H = self._wh = {}
        self._whN += 1
        if (self._whN & 255) == 0:
            H.clear()
        else:
            for L in H.values():
                L.clear()
        for p in self.peds:
            px = p._x
            if px is None:
                continue
            k = (math.floor(px / WH) + 32768) * 65536 + (math.floor(p._z / WH) + 32768)
            L = H.get(k)
            if L is None:
                L = H[k] = []
            L.append(p)
        if self._ghosts:
            for g in self._ghosts:
                gx = g._x if hasattr(g, "_x") else g.get("_x")
                gz = g._z if hasattr(g, "_z") else g.get("_z")
                if gx is None or gz is None:
                    continue
                k = (math.floor(gx / WH) + 32768) * 65536 + (math.floor(gz / WH) + 32768)
                L = H.get(k)
                if L is None:
                    L = H[k] = []
                L.append(g)

    def _obs_build(self, px: float, pz: float) -> None:
        G = self._obsG
        if G is None:
            G = self._obsG = {}
        G.clear()
        L: list[_ObsBox] = []
        self._obsL = L
        self._obsAt = (px, pz)
        self._obs_add_campus(G, L, px, pz)
        S = self.streamer
        inst = S.ctx.get("instancer") if (S and isinstance(S.ctx, dict)) else None
        pools = inst.get("pools") if isinstance(inst, dict) else None
        if not pools:
            return
        foot = self._obsFoot
        r2_max = OBS_R * OBS_R
        for name, pool in pools.items():
            if not OBS_POOL.match(name):
                continue
            top = pool.get("top", 0)
            alive = pool.get("alive")
            m = pool.get("mats")
            geo = pool.get("geo")
            if not top or not alive or not m or geo is None:
                continue
            F = foot.get(name) or foot.get(id(geo))
            if not F:
                continue
            for s in range(top):
                if not alive[s]:
                    continue
                o = s * 16
                X = m[o + 12]
                Z = m[o + 14]
                if (X - px) * (X - px) + (Z - pz) * (Z - pz) > r2_max:
                    continue
                sx = math.sqrt(m[o] * m[o] + m[o + 1] * m[o + 1] + m[o + 2] * m[o + 2])
                sy = math.sqrt(m[o + 4] * m[o + 4] + m[o + 5] * m[o + 5] + m[o + 6] * m[o + 6])
                sz = math.sqrt(m[o + 8] * m[o + 8] + m[o + 9] * m[o + 9] + m[o + 10] * m[o + 10])
                if sx < 0.02 or sy < 0.02 or sz < 0.02:
                    continue
                y_base = m[o + 13]
                ux, uz = m[o] / sx, m[o + 2] / sx
                vx, vz = m[o + 8] / sz, m[o + 10] / sz
                for f in F:
                    lcx = (f["x0"] + f["x1"]) * 0.5
                    lcz = (f["z0"] + f["z1"]) * 0.5
                    hx = (f["x1"] - f["x0"]) * 0.5 * sx
                    hz = (f["z1"] - f["z0"]) * 0.5 * sz
                    b = _ObsBox(
                        m[o] * lcx + m[o + 8] * lcz + X,
                        m[o + 2] * lcx + m[o + 10] * lcz + Z,
                        ux, uz, vx, vz, hx, hz,
                        y_base + f["y0"] * sy,
                        y_base + f["y1"] * sy,
                        name,
                    )
                    r = math.hypot(hx, hz)
                    idx = len(L)
                    L.append(b)
                    for gx in range(math.floor((b.x - r) / OBS_C), math.floor((b.x + r) / OBS_C) + 1):
                        gbase = (gx + 32768) * 65536
                        for gz in range(math.floor((b.z - r) / OBS_C), math.floor((b.z + r) / OBS_C) + 1):
                            k = gbase + gz + 32768
                            A = G.get(k)
                            if A is None:
                                A = G[k] = []
                            A.append(idx)

    def _park_build(self) -> None:
        T = self.traffic
        G = self._pkG
        if G is None:
            G = self._pkG = {}
        G.clear()
        L: list[_ObsBox] = []
        self._pkL = L
        if not T or not T.parkedRecs or not T.parked:
            return
        tot: dict[str, int] = {}
        for recs in T.parkedRecs.values():
            for rec in recs:
                kind = rec.kind
                P = T.parked.get(kind)
                if P is None:
                    continue
                cnt = tot.get(kind, 0) + 1
                tot[kind] = cnt
                if cnt > P.cap:
                    continue
                dm = T.vehDims.get(kind) if T.vehDims else None
                m = rec.m
                hx = dm[0] * 0.5 if dm else 0.97
                hz = dm[2] * 0.5 if dm else 2.35
                b = _ObsBox(m[12], m[14], m[0], m[2], m[8], m[10], hx, hz, m[13], m[13] + 1.4, "parked")
                r = math.hypot(hx, hz) + 0.6
                idx = len(L)
                L.append(b)
                for gx in range(math.floor((b.x - r) / OBS_C), math.floor((b.x + r) / OBS_C) + 1):
                    gbase = (gx + 32768) * 65536
                    for gz in range(math.floor((b.z - r) / OBS_C), math.floor((b.z + r) / OBS_C) + 1):
                        k = gbase + gz + 32768
                        A = G.get(k)
                        if A is None:
                            A = G[k] = []
                        A.append(idx)

    def _clear_at(self, x: float | None, z: float | None, y: float | None, r: float, walkers: bool = True) -> bool:
        if x is None or z is None or y is None or not math.isfinite(x):
            return True
        gx0 = math.floor((x - r) / OBS_C)
        gx1 = math.floor((x + r) / OBS_C)
        gz0 = math.floor((z - r) / OBS_C)
        gz1 = math.floor((z + r) / OBS_C)
        for src in (0, 1):
            G = self._pkG if src else self._obsG
            OL = self._pkL if src else self._obsL
            if not G or not OL:
                continue
            for gx in range(gx0, gx1 + 1):
                gbase = (gx + 32768) * 65536
                for gz in range(gz0, gz1 + 1):
                    A = G.get(gbase + gz + 32768)
                    if not A:
                        continue
                    for idx in A:
                        b = OL[idx]
                        if b.y1 < y + 0.05 or b.y0 > y + 1.75:
                            continue
                        dx = x - b.x
                        dz = z - b.z
                        a = dx * b.ux + dz * b.uz
                        c = dx * b.vx + dz * b.vz
                        da = abs(a) - b.hx
                        dc = abs(c) - b.hz
                        if math.hypot(da if da > 0.0 else 0.0, dc if dc > 0.0 else 0.0) < r:
                            return False
        if walkers and self._wh:
            for gx in range(math.floor((x - 0.7) / WH), math.floor((x + 0.7) / WH) + 1):
                gbase = (gx + 32768) * 65536
                for gz in range(math.floor((z - 0.7) / WH), math.floor((z + 0.7) / WH) + 1):
                    A = self._wh.get(gbase + gz + 32768)
                    if A:
                        for q in A:
                            qx = q._x if hasattr(q, "_x") else q.get("_x")
                            qz = q._z if hasattr(q, "_z") else q.get("_z")
                            if qx is not None and (qx - x) ** 2 + (qz - z) ** 2 < 0.49:
                                return False
        return True

    def _parked_dist(self, x: float, z: float) -> float:
        G = self._pkG
        L = self._pkL
        if not G or not L:
            return 1e9
        A = G.get((math.floor(x / OBS_C) + 32768) * 65536 + (math.floor(z / OBS_C) + 32768))
        if not A:
            return 1e9
        best = 1e9
        for idx in A:
            b = L[idx]
            dx = x - b.x
            dz = z - b.z
            a = dx * b.ux + dz * b.uz
            c = dx * b.vx + dz * b.vz
            da = abs(a) - b.hx
            dc = abs(c) - b.hz
            d = math.hypot(da if da > 0.0 else 0.0, dc if dc > 0.0 else 0.0)
            if d < best:
                best = d
        return best

    def _line_hits_parked(self, ax: float, az: float, bx: float, bz: float, clr: float) -> bool:
        if not self._pkL:
            return False
        L = math.hypot(bx - ax, bz - az)
        n = max(1, math.ceil(L / 0.4))
        for i in range(n + 1):
            t = i / n
            if self._parked_dist(ax + (bx - ax) * t, az + (bz - az) * t) < clr:
                return True
        return False

    def _obs_add_campus(self, G: dict[int, list[int]], L: list[_ObsBox], px: float, pz: float) -> None:
        reg = kit_colliders()
        if not reg:
            return
        r2_max = OBS_R * OBS_R
        for pr in reg:
            if pr.get("deck"):
                continue
            q = pr.get("pts")
            if q is None or len(q) < 6:
                continue
            n = len(q) // 2
            cx0 = (pr["minX"] + pr["maxX"]) * 0.5
            cz0 = (pr["minZ"] + pr["maxZ"]) * 0.5
            if (cx0 - px) * (cx0 - px) + (cz0 - pz) * (cz0 - pz) > r2_max:
                continue
            area = 0.0
            bl = 0.0
            ux = 1.0
            uz = 0.0
            j = n - 1
            for i in range(n):
                qi0, qi1 = q[i * 2], q[i * 2 + 1]
                qj0, qj1 = q[j * 2], q[j * 2 + 1]
                area += qj0 * qi1 - qi0 * qj1
                ex = qi0 - qj0
                ez = qi1 - qj1
                el = math.hypot(ex, ez)
                if el > bl:
                    bl = el
                    ux = ex / el
                    uz = ez / el
                j = i
            area = abs(area) * 0.5
            a0 = b0 = 1e9
            a1 = b1 = -1e9
            for i in range(n):
                qi0, qi1 = q[i * 2], q[i * 2 + 1]
                a = qi0 * ux + qi1 * uz
                bb = -qi0 * uz + qi1 * ux
                if a < a0: a0 = a
                if a > a1: a1 = a
                if bb < b0: b0 = bb
                if bb > b1: b1 = bb
            hx = (a1 - a0) * 0.5
            hz = (b1 - b0) * 0.5
            if hx * hz * 4.0 > max(area, 0.05) * 2.5:
                continue
            ca = (a0 + a1) * 0.5
            cb = (b0 + b1) * 0.5
            b = _ObsBox(ca * ux - cb * uz, ca * uz + cb * ux, ux, uz, -uz, ux, hx, hz, pr["y0"], pr["y1"], "campus")
            r = math.hypot(hx, hz)
            idx = len(L)
            L.append(b)
            for gx in range(math.floor((b.x - r) / OBS_C), math.floor((b.x + r) / OBS_C) + 1):
                gbase = (gx + 32768) * 65536
                for gz in range(math.floor((b.z - r) / OBS_C), math.floor((b.z + r) / OBS_C) + 1):
                    k = gbase + gz + 32768
                    A = G.get(k)
                    if A is None:
                        A = G[k] = []
                    A.append(idx)

    def _avoid(
        self,
        p: _Ped,
        x: float,
        y: float,
        z: float,
        fx: float,
        fz: float,
        nx: float,
        nz: float,
        lo: float,
        hi: float,
        want: float,
        cur: float,
        speed: float,
        rs: int,
        sticky: bool = False,
    ) -> None:
        iv = self._iv
        iv.clear()
        Lmin = min(lo, cur) - 0.05
        Lmax = max(hi, cur) + 0.05
        LA = 3.2
        H = self._wh
        if H:
            c0 = math.floor((x - LA) / WH)
            c1 = math.floor((x + LA) / WH)
            r0 = math.floor((z - LA) / WH)
            r1 = math.floor((z + LA) / WH)
            for gx in range(c0, c1 + 1):
                gbase = (gx + 32768) * 65536
                for gz in range(r0, r1 + 1):
                    A = H.get(gbase + gz + 32768)
                    if not A:
                        continue
                    for q in A:
                        if q is p:
                            continue
                        qx = q._x if hasattr(q, "_x") else q.get("_x")
                        if qx is None:
                            continue
                        qz = q._z if hasattr(q, "_z") else q.get("_z")
                        qy = q._y if hasattr(q, "_y") else q.get("_y")
                        qidx = q.idx if hasattr(q, "idx") else q.get("idx", 0)
                        qseat = q.seat if hasattr(q, "seat") else q.get("seat")
                        qbuddy = q.buddy if hasattr(q, "buddy") else q.get("buddy")
                        qvx = q._vx if hasattr(q, "_vx") else q.get("_vx", 0.0)
                        qvz = q._vz if hasattr(q, "_vz") else q.get("_vz", 0.0)
                        qyaw = q.yaw if hasattr(q, "yaw") else q.get("yaw")
                        qstand = q.stand if hasattr(q, "stand") else q.get("stand")
                        qwait = q.waiting if hasattr(q, "waiting") else q.get("waiting")
                        rx = qx - x
                        rz = qz - z
                        a0 = rx * fx + rz * fz
                        b = rx * nx + rz * nz
                        a = a0 if a0 != 0.0 else (-1e-4 if (qidx or 0) < p.idx else 1e-4)
                        if a < -0.35 or a > LA or b > 1.9 or b < -1.9 or abs((qy if qy is not None else y) - y) > 1.2:
                            continue
                        if qseat:
                            if not (cur + b + 0.55 < Lmin or cur + b - 0.55 > Lmax):
                                iv.extend((cur + b - 0.55, cur + b + 0.55, max(0.0, a - 0.3), 0.0, 2.0))
                            continue
                        sp = 0.78 if (VS31 and qbuddy is not p and p.buddy is not q) else 0.62
                        if cur + b + sp < Lmin or cur + b - sp > Lmax:
                            continue
                        qa = qvx * fx + qvz * fz
                        close = speed - qa
                        if a > 0.5 and qa > 0.2 and close < 0.1:
                            continue
                        t = 0.0 if a <= 0.45 else (a - 0.45) / max(0.15, close)
                        if t > 2.6:
                            continue
                        still = abs(qa) < 0.2 and (qvx * qvx + qvz * qvz) < 0.04
                        facing = still and (qyaw is not None) and (math.sin(qyaw) * fx + math.cos(qyaw) * fz < -0.5)
                        cls = 1.0 if (qa < -0.25 or facing) else ((5.0 if (qstand and qstand > 0.0 and not qwait) else 4.0) if still else 0.0)
                        iv.extend((cur + b - sp, cur + b + sp, a, qa, cls))

        LQ = self._lensQ if LW26 else None
        if LQ is not None and LQ._x is not None and abs(LQ._y - y) < 1.2:
            rx = LQ._x - x
            rz = LQ._z - z
            a = rx * fx + rz * fz
            b = rx * nx + rz * nz
            if -LA < a < LA and abs(b) < 2.6 and not (cur + b + LW_HW < Lmin or cur + b - LW_HW > Lmax):
                qa = LQ._vx * fx + LQ._vz * fz
                if a >= -0.35:
                    t = 0.0 if a <= 0.45 else (a - 0.45) / max(0.15, speed - qa)
                    if t <= 2.6:
                        iv.extend((cur + b - LW_HW, cur + b + LW_HW, max(0.0, a), qa, 1.0 if qa < -0.25 else 3.0))
                elif qa - speed > 0.1 and (-a - 0.45) / (qa - speed) <= 2.6:
                    iv.extend((cur + b - LW_HW, cur + b + LW_HW, 0.0, qa, 3.0))

        PQ = self._plQ if (PL42 and (not p.player) and (not p.ghost)) else None
        if PQ:
            for o in PQ:
                if o._x is None or abs(o._y - y) > 1.6:
                    continue
                rx = o._x - x
                rz = o._z - z
                a = rx * fx + rz * fz
                b = rx * nx + rz * nz
                ol = cur + b
                if a < -12.0 or a > 12.0 or abs(b) > 4.5 or ol + o.hw < Lmin or ol - o.hw > Lmax:
                    continue
                qa = o._vx * fx + o._vz * fz
                aa = -1.0
                if a >= -0.35:
                    if not (a > 0.5 and qa > 0.2 and speed - qa < 0.1) and (a <= 0.45 or (a - 0.45) / max(0.15, speed - qa) <= 4.5):
                        aa = max(0.0, a)
                elif qa - speed > 0.1 and (-a - 0.45) / (qa - speed) <= 4.5:
                    aa = 0.0
                if aa < 0.0:
                    continue
                l0 = ol - o.hw
                l1 = ol + o.hw
                if qa < -0.25 and (cur - ol) * rs > -0.4:
                    if rs > 0 and l1 <= hi:
                        l0 = min(l0, lo - 1.0)
                    elif rs < 0 and l0 >= lo:
                        l1 = max(l1, hi + 1.0)
                iv.extend((l0, l1, aa, qa, 3.0))

        c0 = math.floor((x - LA) / OBS_C)
        c1 = math.floor((x + LA) / OBS_C)
        r0 = math.floor((z - LA) / OBS_C)
        r1 = math.floor((z + LA) / OBS_C)
        for src in (0, 1):
            G = self._pkG if src else self._obsG
            OL = self._pkL if src else self._obsL
            if not G or not OL:
                continue
            ST = self._pkSt if src else self._obSt
            ol_len = len(OL)
            if ST is None or len(ST) < ol_len:
                ST = [0] * (ol_len + 256)
                if src:
                    self._pkSt = ST
                else:
                    self._obSt = ST
            self._stTag = (self._stTag + 1) & 0xFFFFFFFF
            if self._stTag == 0:
                self._stTag = 1
            tg = self._stTag
            for gx in range(c0, c1 + 1):
                gbase = (gx + 32768) * 65536
                for gz in range(r0, r1 + 1):
                    A = G.get(gbase + gz + 32768)
                    if not A:
                        continue
                    for idx in A:
                        if ST[idx] == tg:
                            continue
                        ST[idx] = tg
                        b = OL[idx]
                        if b.y1 < y + 0.05 or b.y0 > y + 1.75:
                            continue
                        C = b._c
                        if C is None:
                            C = b._c = _box_corners(b)
                        amin = 1e9
                        amax = -1e9
                        bmin = 1e9
                        bmax = -1e9
                        for k in range(4):
                            X = C[k * 2] - x
                            Z = C[k * 2 + 1] - z
                            a = X * fx + Z * fz
                            bb = X * nx + Z * nz
                            if a < amin: amin = a
                            if a > amax: amax = a
                            if bb < bmin: bmin = bb
                            if bb > bmax: bmax = bb
                        if amax < -0.3 or amin > LA or cur + bmax + 0.3 < Lmin or cur + bmin - 0.3 > Lmax:
                            continue
                        iv.extend((cur + bmin - 0.3, cur + bmax + 0.3, max(0.0, amin), 0.0, 2.0))

        T = self.traffic
        if T:
            def check_standing_car(c: Any) -> None:
                q = c._pose
                if not q or (c.v or 0.0) > 0.5 or abs(q[1] - y) > 1.5:
                    return
                hw, hl = T.car_half(c)
                cy = math.cos(q[3])
                sy = math.sin(q[3])
                qx, qz = q[0], q[2]
                amin = 1e9
                amax = -1e9
                bmin = 1e9
                bmax = -1e9
                for k in range(4):
                    lx = hw if (k & 1) else -hw
                    lz = hl if (k & 2) else -hl
                    X = qx + lx * cy + lz * sy - x
                    Z = qz - lx * sy + lz * cy - z
                    a = X * fx + Z * fz
                    bb = X * nx + Z * nz
                    if a < amin: amin = a
                    if a > amax: amax = a
                    if bb < bmin: bmin = bb
                    if bb > bmax: bmax = bb
                if amax < -0.3 or amin > LA or cur + bmax + 0.35 < Lmin or cur + bmin - 0.35 > Lmax:
                    return
                iv.extend((cur + bmin - 0.35, cur + bmax + 0.35, max(0.0, amin), 0.0, 3.0))

            T.cars_near(x, z, LA + 3.0, check_standing_car)

        niv = len(iv)
        if not niv:
            p._latA = want
            p._vT = 1.0
            p._vTh = 1.0
            p._sq = False
            p._avT = max(p._avT or 0.0, 0.2)
            return

        best: float | None = None
        bc = 1e9

        def try_l(l: float) -> None:
            nonlocal best, bc
            if l < lo - 1e-6 or l > hi + 1e-6:
                return
            for k in range(0, niv, 5):
                if iv[k] < l < iv[k + 1]:
                    return
            c_cost = abs(l - want) * 0.6 + abs(l - cur)
            for k in range(0, niv, 5):
                if iv[k + 4] == 1.0:
                    mid_iv = 0.5 * (iv[k] + iv[k + 1])
                    if (l - mid_iv) * rs < 0.0:
                        c_cost += 0.5
            if c_cost < bc:
                bc = c_cost
                best = l

        try_l(want)
        try_l(cur)
        try_l(lo)
        try_l(hi)
        for k in range(0, niv, 5):
            try_l(iv[k] - 0.01)
            try_l(iv[k + 1] + 0.01)

        if best is None and VS31:
            for k in range(0, niv, 5):
                if iv[k + 4] <= 1.0 or iv[k + 4] >= 4.0:
                    m = 0.5 * (iv[k] + iv[k + 1])
                    iv[k] = m - 0.62
                    iv[k + 1] = m + 0.62
            try_l(want)
            try_l(cur)
            try_l(lo)
            try_l(hi)
            for k in range(0, niv, 5):
                try_l(iv[k] - 0.01)
                try_l(iv[k + 1] + 0.01)

        if best is None:
            for k in range(0, niv, 5):
                if iv[k + 4] <= 1.0:
                    m = 0.5 * (iv[k] + iv[k + 1])
                    iv[k] = m - 0.5
                    iv[k + 1] = m + 0.5
            try_l(want)
            try_l(cur)
            try_l(lo)
            try_l(hi)
            for k in range(0, niv, 5):
                try_l(iv[k] - 0.01)
                try_l(iv[k + 1] + 0.01)

        if best is None:
            for k in range(0, niv, 5):
                if iv[k + 4] == 2.0:
                    iv[k] += 0.04
                    iv[k + 1] -= 0.04
            try_l(want)
            try_l(cur)
            try_l(lo)
            try_l(hi)
            for k in range(0, niv, 5):
                try_l(iv[k] - 0.005)
                try_l(iv[k + 1] + 0.005)
                if iv[k + 4] == 2.0:
                    for q in range(k + 5, niv, 5):
                        if iv[q + 4] == 2.0:
                            try_l(0.5 * (iv[k + 1] + iv[q]))
                            try_l(0.5 * (iv[q + 1] + iv[k]))

        squeeze = False
        if best is None:
            fw = 8.0 if (PS26W and p._vBy == 4 and (p._vT if p._vT is not None else 1.0) < 0.3) else 1.0
            bo = 1e9
            cand = [want, cur, lo, hi]
            for k in range(0, niv, 5):
                cand.append(iv[k] - 0.01)
                cand.append(iv[k + 1] + 0.01)
            for l in cand:
                if l < lo - 1e-6 or l > hi + 1e-6:
                    continue
                o_cost = abs(l - cur) * 0.05
                for k in range(0, niv, 5):
                    if iv[k] < l < iv[k + 1]:
                        wt = fw if iv[k + 4] == 2.0 else (8.0 if iv[k + 4] == 3.0 else 4.0)
                        o_cost += min(l - iv[k], iv[k + 1] - l) * wt
                if o_cost < bo:
                    bo = o_cost
                    best = l
            if best is None:
                best = cur
            squeeze = True

        vT = 1.0
        vTh = 1.0
        vBy = -1
        for k in range(0, niv, 5):
            if cur <= iv[k] or cur >= iv[k + 1]:
                continue
            cls = int(iv[k + 4])
            if squeeze and cls == 2:
                continue
            a = iv[k + 2]
            qa = iv[k + 3]
            if a < 0.35 and (cls == 2 or cls == 3):
                continue
            if a <= 0.0 and cls != 2 and cls != 3:
                continue
            edge_l = iv[k + 1] if best >= iv[k + 1] else (iv[k] if best <= iv[k] else None)
            out_t = 9.0 if edge_l is None else abs(edge_l - cur) / 0.8
            reach_t = max(0.0, a - 0.5) / max(0.3, speed)
            if out_t <= reach_t:
                continue
            if qa > 0.2:
                f = 0.0 if a < 0.6 else (min(1.0, qa / max(0.3, p.v)) if a < 1.2 else 1.0)
            else:
                f = max(0.0, min(1.0, (a - 0.6) / 1.2))
            if f < vT or (f == vT and f < 1.0 and cls != 2):
                vT = f
                vBy = cls
            if cls >= 2 and f < vTh:
                vTh = f

        p._latA = best
        p._vT = vT
        p._vTh = vTh
        p._vBy = vBy
        p._sq = squeeze
        if sticky and (not LN25) and best != want:
            for k in range(0, niv, 5):
                if iv[k + 4] == 2.0 and iv[k] < want < iv[k + 1] and iv[k + 2] < 2.2:
                    p.lat = best
                    break

    def _in_lens_way(self, p: _Ped, ahead: float) -> bool:
        L = self._lensQ
        if L is None or L._x is None or p._x is None or abs(L._y - (p._y if p._y is not None else L._y)) > 1.2:
            return False
        dx = p._x - L._x
        dz = p._z - L._z
        v = math.hypot(L._vx, L._vz)
        if v < 0.2:
            return dx * dx + dz * dz < 1.69
        ux = L._vx / v
        uz = L._vz / v
        a = dx * ux + dz * uz
        return -0.5 < a < ahead + v * 2.0 and abs(dx * uz - dz * ux) < 1.3

    def _turn(self, p: _Ped, want: float, dt: float) -> float:
        if p.yaw is None:
            p.yaw = want
            return want
        d = want - p.yaw
        d -= round(d / (2.0 * math.pi)) * 2.0 * math.pi
        m = 5.2 * dt
        if abs(d) <= m:
            p.yaw += d
        else:
            p.yaw += m if d > 0.0 else -m
        return p.yaw

    def _track(self, p: _Ped, x: float, y: float, z: float, dt: float) -> None:
        if p._x is not None and dt > 0.0:
            k = min(1.0, dt * 8.0)
            p._vx += ((x - p._x) / dt - p._vx) * k
            p._vz += ((z - p._z) / dt - p._vz) * k
        elif p._x is None:
            p._vx = 0.0
            p._vz = 0.0
        p._x = x
        p._y = y
        p._z = z

    def _outfit_color(self) -> Color:
        pr = rng()
        if pr < 0.4:
            r, g, b = _hsl_to_rgb(rng(), 0.04 + rng() * 0.08, 0.06 + rng() * 0.1)
        elif pr < 0.58:
            r, g, b = _hsl_to_rgb(0.6 + rng() * 0.08, 0.2 + rng() * 0.25, 0.13 + rng() * 0.12)
        elif pr < 0.72:
            r, g, b = _hsl_to_rgb(0.07 + rng() * 0.06, 0.25 + rng() * 0.2, 0.2 + rng() * 0.15)
        elif pr < 0.86:
            r, g, b = _hsl_to_rgb(rng(), 0.03 + rng() * 0.05, 0.45 + rng() * 0.3)
        else:
            r, g, b = _hsl_to_rgb(rng(), 0.55 + rng() * 0.3, 0.3 + rng() * 0.25)
        return Color(r, g, b)

    def _seat_list(self) -> list[dict[str, Any]]:
        A = tp_seats()
        B = bp_seats()
        C = [q for q in cp_seats() if not pg_drive_hit(q["x"], q["z"], 15)]
        E = area_seats()
        n = len(A) + len(B) + len(C) + len(E)
        if n == self._seatN and self._seatL is not None:
            return self._seatL
        self._seatN = n
        old: dict[str, _Ped] = {}
        if self._seatL:
            for S in self._seatL:
                if S.get("ped") is not None:
                    old[S["key"]] = S["ped"]
        L: list[dict[str, Any]] = []
        self._seatL = L
        G: dict[str, bool] = {}

        def hs(x: float, z: float, k: int) -> float:
            v = math.sin(round(x * 20.0) * 12.9898 + round(z * 20.0) * 78.233 + k * 37.719) * 43758.5453
            return v - math.floor(v)

        RATE = {
            "bench": (0.33, 1.0),
            "chair": (0.55, 0.8),
            "table1": (0.5, 1.0),
            "table2": (0.5, 0.85),
            "table3": (0.5, 0.8),
            "table4": (0.5, 0.75),
            "duo": (0.45, 0.9),
            "chess": (0.5, 1.0),
            "lone": (0.4, 1.0),
            "row": (0.35, 1.0),
            "fountain": (0.3, 1.0),
        }

        def put(src: str, s: dict[str, Any], tp: bool) -> None:
            kind = s.get("kind") or "chair"
            r = RATE.get(kind, (0.35, 1.0))
            syaw = float(s["yaw"])
            fx = math.sin(syaw)
            fz = math.cos(syaw)
            back = 0.0 if kind == "bench" else 0.04
            grp = s.get("group")
            grouped = grp is not None and grp >= 0
            sx = float(s["x"])
            sz = float(s["z"])
            if grouped:
                if tp:
                    tx_v = s.get("tx", sx)
                    tz_v = s.get("tz", sz)
                    gk: str | None = f"t{round(tx_v * 10)},{round(tz_v * 10)}"
                else:
                    gk = f"{src}{grp}"
            else:
                gk = None
            if gk:
                g = G.get(gk)
                if g is None:
                    g = hs(sx, sz, 1) < r[0]
                    G[gk] = g
                take = g and hs(sx, sz, 2) < r[1]
            else:
                take = hs(sx, sz, 3) < r[0]
            key = f"{src}{round(sx * 20)},{round(sz * 20)}"
            S_rec: dict[str, Any] = {
                "x": sx - fx * back,
                "y": float(s["y"]),
                "z": sz - fz * back,
                "yaw": syaw,
                "h": float(s["h"]) if tp else float(s.get("seat", 0.46)),
                "kind": kind,
                "table": (kind == "chair" and grouped) if tp else bool(TABLE_KIND_RE.match(kind)),
                "take": take,
                "h4": hs(sx, sz, 4),
                "key": key,
                "ped": None,
                "gk": gk,
                "tc": (float(s["tx"]), float(s["tz"])) if (tp and s.get("tx") is not None) else None,
            }
            pd = old.get(key)
            if pd is not None and pd.seat is not None:
                S_rec["ped"] = pd
                pd.seat = S_rec
            L.append(S_rec)

        for s in A:
            put("t", s, True)
        for s in B:
            put("b", s, False)
        for s in C:
            put("c", s, False)
        for s in E:
            put("a", s, False)

        TG: dict[str, dict[str, Any]] = {}
        self._tableG = TG
        for S in L:
            gk = S["gk"]
            if not S["table"] or not gk:
                continue
            g = TG.get(gk)
            if g is None:
                g = TG[gk] = {"x": 0.0, "z": 0.0, "n": 0, "y": S["y"], "tc": S["tc"], "sig": ""}
            g["x"] += S["x"]
            g["z"] += S["z"]
            g["n"] += 1
        for g in TG.values():
            if g["tc"]:
                g["x"], g["z"] = g["tc"]
            else:
                g["x"] /= g["n"]
                g["z"] /= g["n"]
        return L

    def _table_gaze(self, L: list[dict[str, Any]]) -> None:
        if not hasattr(self.rig, "set_table_gaze") or not self._tableG:
            return
        by: dict[str, list[int]] = {}
        for S in L:
            if S["ped"] is not None and S["table"] and S["gk"]:
                by.setdefault(S["gk"], []).append(S["ped"].idx)
        for gk, g in self._tableG.items():
            ids = by.get(gk)
            sig = ",".join(str(x) for x in sorted(ids)) if (ids and len(ids) > 1) else ""
            if sig == g["sig"]:
                continue
            g["sig"] = sig
            if sig:
                self.rig.set_table_gaze(ids, g["x"], g["y"] + 0.73, g["z"])

    def _seat_pose(self, S: dict[str, Any]) -> Any:
        P = getattr(self.rig, "sit_poses", None)
        pick = lambda a, t: a[int(math.floor(t * len(a))) % len(a)] if a else 0
        if S["table"] and P and P.get("table"):
            return pick(P["table"], S["h4"])
        if P and P.get("bench") and S["kind"] == "bench" and S["h4"] < 0.3:
            return pick(P["bench"], S["h4"] / 0.3)
        if P and P.get("phone") and S["h4"] > 0.8:
            return pick(P["phone"], (S["h4"] - 0.8) / 0.2)
        return 1 if S["h4"] < 0.45 else 2

    def _seats_update(self, px: float, pz: float) -> None:
        self._seatF += 1
        if (self._seatF % 15) != 1:
            return
        L = self._seat_list()
        nS = 0
        for p in self.peds:
            if p.seat is not None:
                nS += 1
        if L:
            for S in L:
                pd = S["ped"]
                if pd is not None and (pd.seat is not S or pd.idx >= len(self.peds) or self.peds[pd.idx] is not pd):
                    S["ped"] = None
        if not L:
            self._seatedN = nS
            return
        unseen = lambda S: not (spawn_guard.on and spawn_guard.in_view(S["x"], S["y"] + 0.7, S["z"], 1.0))
        r_out2 = (SEAT_R + 30.0) ** 2
        for i in range(len(self.peds) - 1, -1, -1):
            p = self.peds[i]
            S = p.seat
            if S is not None and (S["x"] - px) ** 2 + (S["z"] - pz) ** 2 > r_out2 and unseen(S):
                S["ped"] = None
                p.seat = None
                self._remove(i)
                nS -= 1
        want: list[tuple[float, dict[str, Any]]] = []
        r_in2 = SEAT_R * SEAT_R
        for S in L:
            if S["take"] and S["ped"] is None:
                d2 = (S["x"] - px) ** 2 + (S["z"] - pz) ** 2
                if d2 < r_in2:
                    want.append((d2, S))
        want.sort(key=lambda w: w[0])
        n = 0
        for d2_w, S_w in want:
            if n >= 24 or len(self.peds) >= self.cap:
                break
            if not unseen(S_w):
                continue
            if nS >= SEAT_MAX:
                fi = -1
                fd = 0.0
                for i, qp in enumerate(self.peds):
                    qs = qp.seat
                    if qs is None:
                        continue
                    d2 = (qs["x"] - px) ** 2 + (qs["z"] - pz) ** 2
                    if d2 > fd and unseen(qs):
                        fd = d2
                        fi = i
                if fi < 0 or fd < 2500.0 or fd < d2_w * 2.25:
                    break
                qp = self.peds[fi]
                qp.seat["ped"] = None
                qp.seat = None
                self._remove(fi)
                nS -= 1
            if self._seat_spawn(S_w):
                nS += 1
                n += 1
        self._seatedN = nS
        self._table_gaze(L)

    def _seat_spawn(self, S: dict[str, Any]) -> bool:
        idx = len(self.peds)
        pose = self._seat_pose(S)
        phase = rng() * 10.0
        best = None
        skin = 0.0
        fit_seat = getattr(self.rig, "fit_seat", None)
        seat_of = getattr(self.rig, "seat_of", None)
        for _ in range(12):
            sk = rng()
            self.rig.set_anim(idx, phase, 0.0, 0.0, sk)
            self.rig.set_pose(idx, pose)
            so = (fit_seat(idx, S["h"], pose) if fit_seat else None) or (seat_of(idx, pose) if seat_of else None)
            if not so:
                continue
            if best is None or abs(so["up"] - S["h"]) < abs(best["up"] - S["h"]):
                best = so
                skin = sk
            if abs(so["up"] - S["h"]) < 0.02:
                break
        if best is None or abs(best["up"] - S["h"]) > 0.05:
            self.rig.set_pose(idx, 0)
            return False
        self.rig.set_anim(idx, phase, 0.0, 0.0, skin)
        self.rig.set_pose(idx, pose)
        so = (fit_seat(idx, S["h"], pose) if fit_seat else None) or (seat_of(idx, pose) if seat_of else None) or best
        fx = math.sin(S["yaw"])
        fz = math.cos(S["yaw"])
        o = rng()
        mask = 1 if o < 0.45 else (2 if o < 0.67 else 0)
        c = self._outfit_color()
        ped = _Ped()
        ped.v = 0.0
        ped.phase = phase
        ped.idx = idx
        ped.skin = skin
        ped.amp = 0.0
        ped.mask = mask
        ped.bagTone = rng()
        ped.umbTone = rng()
        ped.yaw = S["yaw"]
        ped.seat = S
        ped.pose = pose
        ped.fx = S["x"] + fx * so["back"]
        ped.fy = S["y"] + (S["h"] - so["up"]) * 0.5
        ped.fz = S["z"] + fz * so["back"]
        ped.kx = S["x"] + fx * 0.3
        ped.kz = S["z"] + fz * 0.3
        ped.color = c
        self.peds.append(ped)
        S["ped"] = ped
        self.mesh.set_color_at(idx, c)
        self.mesh.instance_color.needs_update = True
        self.rig.set_style(idx, mask, ped.bagTone, ped.umbTone)
        self.mesh.count = len(self.peds)
        self._seated_place(ped, 0.0)
        return True

    def _seated_place(self, p: _Ped, dt: float) -> None:
        self.rig.set_amp(p.idx, 0.0)
        if hasattr(self.rig, "set_pose"):
            self.rig.set_pose(p.idx, p.pose)
        self.mesh.set_matrix_trs_y(p.idx, p.fx, p.fy, p.fz, p.seat["yaw"], 1.0)
        if PY25:
            self._track(p, p.kx, p.fy, p.kz, dt)

    def reset(self) -> None:
        while self.peds:
            self._remove(len(self.peds) - 1)
        self._near = None
        self._nearT = 0.0
        if self.traffic:
            self.traffic._crossers = []
            self.traffic._crossV = []
        if self._wh:
            self._wh.clear()

    def _remove(self, i: int) -> None:
        last = len(self.peds) - 1
        p = self.peds[i]
        arr = self.mesh.instance_matrix.array
        if i != last:
            lp = self.peds[last]
            lp.idx = p.idx
            self.peds[i] = lp
            do = lp.idx * 16
            so = last * 16
            arr[do : do + 16] = arr[so : so + 16]
            self.rig.move_slot(last, lp.idx)
            if lp.color is not None:
                self.mesh.set_color_at(lp.idx, lp.color)
            self.mesh.instance_color.needs_update = True
            self.rig.set_anim(lp.idx, lp.phase, lp.v * 4.4, lp.amp or 1.0, lp.skin)
            self.rig.set_style(lp.idx, lp.mask or 0, lp.bagTone or 0.0, lp.umbTone or 0.0)
            if hasattr(self.rig, "set_pose"):
                self.rig.set_pose(lp.idx, lp.pose if lp.seat else 0)
        if hasattr(self.rig, "set_pose"):
            self.rig.set_pose(last, 0)
        self.peds.pop()
        self.mesh.count = len(self.peds)
        lo = self.mesh.count * 16
        arr[lo : lo + 15] = 0.0
        arr[lo + 15] = 1.0
