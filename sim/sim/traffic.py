"""City traffic simulation: IDM following, signals, lane changes, connectors, OV32/VN36/VC36/VF36/TN38, PK34/41, BUS34.

Mirrors `sim/sim/traffic.js` (headlessly, writing transforms directly into `InstanceStore` buffers).
"""
from __future__ import annotations

from bisect import bisect_right
import math
import re
from typing import Any, Callable

from core.env.runtime import flag_on, get_query, read_pkg_json, rng
from core.sim.rig import InstanceStore
from sim.shared.math3d import Color, clamp
from sim.sim.carlights import CarLights
from sim.sim.signals import signal_state
from sim.sim.spawn_guard import spawn_guard, view_guard
from sim.sim.vehicles import VH13, fleet_color
from sim.world.ha_anchor import HA_ON, ha_settle
from sim.world.lotfix39 import lf39_stalls

NO_DATUM = get_query("nodatum") == "1"
CAR_TARGET = 620
SPAWN_NEAR = get_query("spawnnear") is not None
SPAWN_R0 = 15.0 if SPAWN_NEAR else 240.0
SPAWN_R1 = 720.0
DESPAWN_R = 950.0
DEAD_DESPAWN = 260.0

IDM_A = 1.9
IDM_B = 2.6
IDM_T = 1.15
IDM_S0 = 2.2
IDM_DELTA = 4

VLEN: dict[str, float] = {
    "bus": 11.6, "boxtruck": 7.2, "sprinter": 5.9, "vwvan": 4.9,
    "van": 5.2, "cybertruck": 5.7, "suburban": 5.7, "ambulance": 6.4, "jeep": 4.7,
}
FG31 = flag_on("fg31", True)
PY25 = flag_on("py25", True)
YD26 = PY25 and flag_on("yield26", True)
TW26 = flag_on("tw26", True)
TW27 = TW26 and flag_on("tw27", True)
VT27 = flag_on("vt27", True)
DL27 = flag_on("dl27", True)
BX27 = flag_on("bx27", True)
VT28 = flag_on("vt28", True)
VT29 = flag_on("vt29", True)
VT30 = VT29 and flag_on("vt30", True)
BIGV_RE = re.compile(r"^(bus|boxtruck|firetruck|ambulance|minibus|van)$")
TAXI_BODY_RE = re.compile(r"^(crown|prius|tesla|sedan)$")
LIVERY_SKIP_RE = re.compile(r"taxi|police|nypd|cop", re.I)
BRIDGE_SKIP_RE = re.compile(r"FOOT ?BRIDGE|PEDESTRIAN|RAIL", re.I)

VQ30 = VT29 and flag_on("vq30", True)
VQ31 = VQ30 and flag_on("vq31", True)
VQ31E = VQ31 and flag_on("vq31e", True)
VQ31T = VQ31 and flag_on("vq31t", True)
OV32 = flag_on("ov32", True)
OV_M = 0.1
CP32T = flag_on("cp32", True)
PK34 = flag_on("pk34", True)
PK41 = flag_on("pk41", True)
OV41 = flag_on("ov41", True)
SKBUS = flag_on("skbus", True) and flag_on("sk", True)
BUS34 = flag_on("bus34", True)
TP34 = flag_on("tp34", True)
BL34 = flag_on("bl34", True)
BL_RIGHT = 60.0
BL_LOOK = 60.0
DP_RED = 0.33
VC36 = flag_on("vc36", True)
NP36 = VC36 and flag_on("np36", True)
NOPARK36 = ((1060.0, -3590.0, 1095.0, -3548.0),)
VN36 = flag_on("vn36", True)
VF36 = flag_on("vf36", True)
VF_REC = get_query("record") == "1"
TN38 = flag_on("tn38", True)

_C125_RE = re.compile(r"^(W|E) 125 ST$")
_CP_DR_RE = re.compile(r"^(EAST|WEST|CENTER|TERRACE) DR$", re.I)
_CP_MALL_RE = re.compile(r"^THE MALL$", re.I)
_CP_PRE_RE = re.compile(r"^CENTRAL PARK ", re.I)
_CP_PERIM_RE = re.compile(r"^CENTRAL PARK (W|S|N|WEST|SOUTH|NORTH)$", re.I)

C125_SPAWN = 0.0 if get_query("c125sp") == "0" else 0.3
PARK125 = {
    "suv": 22, "charger": 9, "impala": 4, "mercedes": 10, "mini": 4,
    "model3": 8, "lincoln": 10, "van": 3, "cargovan": 2, "boxtruck": 1,
    "boxtruck26": 2, "taxi2": 1, "police": 0, "nypd": 1, "auditt": 1,
}
MOVE125 = {
    "share": 0.22,
    "bag": {"cargovan": 5, "stepvan": 4, "boxtruck26": 3, "uspsllv": 2, "uspsngdv": 1, "dsny": 1, "schoolbus": 1, "nypd": 1, "taxinv200": 1},
}
DP125 = {"van": 0.2, "boxtruck": 0.2, "cargovan": 0.2, "stepvan": 0.35, "boxtruck26": 0.25, "uspsllv": 0.5, "uspsngdv": 0.5}
DPK = {"vwvan", "sprinter", "van", "cargovan", "stepvan", "boxtruck26", "uspsllv", "uspsngdv"}

BUS125 = (
    (963.0, -3774.6, "E", "M125"), (985.9, -3789.8, "W", "M125"), (1064.7, -3675.7, "W", "M125"),
    (1110.0, -3567.1, "E", "M125"), (1147.4, -3553.1, "W", "M125"), (1248.2, -3399.9, "W", "M125"),
    (1307.1, -3278.6, "E", "M100 M101 M125"), (1434.3, -3145.3, "E", "M101 M125"),
    (1533.5, -3101.1, "W", "M100 M101 M125"), (1603.7, -3047.9, "E", "M60"), (1634.8, -3030.7, "E", "M101 M125"),
    (1649.6, -3034.1, "W", "M60"), (1652.3, -3034.1, "W", "M101 M125"), (1727.5, -2979.2, "E", "M101 M125"),
    (1889.7, -2903.7, "W", "M101 M125"), (1969.4, -2845.0, "E", "M101 M125"), (2127.1, -2770.1, "W", "M101 M125"),
    (2130.2, -2770.1, "W", "M60"), (2202.1, -2713.2, "E", "M60"), (2206.2, -2713.2, "E", "M101 M125"),
    (2424.2, -2605.2, "W", "M101 M125"), (2473.7, -2567.3, "E", "M101 M125"), (2545.6, -2542.6, "W", "M101 M125"),
    (2604.9, -2493.0, "E", "M101 M125"), (2606.3, -2492.8, "E", "M60"), (2674.1, -2467.2, "W", "M101 M125"),
    (2676.9, -2467.2, "W", "M60"), (2681.5, -2448.1, "E", "M101"), (2742.6, -2414.3, "E", "M125"),
    (2818.6, -2387.6, "W", "M101 M125"), (2821.1, -2387.6, "W", "M60"), (2889.9, -2335.1, "E", "M60"),
    (2948.4, -2315.4, "W", "M101 M125"), (3014.5, -2265.4, "E", "M125"), (3127.9, -2213.0, "W", "M60"),
    (3134.8, -2211.6, "W", "M125"), (3145.6, -2193.5, "E", "M125"), (3154.1, -2188.5, "E", "M60"),
    (3342.1, -2077.5, "E", "M125"),
)
BUS_ROUTES = (
    ("M60", 6, ("mtalfsa", "mtaxd60"), 1290.0, 3200.0),
    ("M101", 7, ("mtalfsal", "mtaxd40", "mtalfs"), 1290.0, 3000.0),
    ("M125", 7, ("mtalfsal", "mtaxd60", "mtalfs"), 900.0, 3400.0),
    ("M100", 2, ("mtaxd40", "mtalfs"), 1290.0, 1560.0),
)
BUS_PER_KM = 2.0
STOP_ZONE = (30.0, 7.0)
PK_FREE = 0.08
NOSTAND125 = (
    (2782.6, -2392.0, 2834.2, -2363.4, "S", "EAST 02:20"),
    (1761.7, -2978.0, 1782.7, -2966.3, "N", "Q53 2024-08 8TfYv918"),
    (2847.3, -2356.1, 2904.2, -2324.5, "S", "Q53 2026-08 SPzcJJuT"),
    (2916.3, -2336.1, 2964.4, -2309.4, "N", "Q53 2026-08 SPzcJJuT"),
    (3108.5, -2229.0, 3153.0, -2204.2, "N", "Q53 2026-08 yDVJtToU"),
)
CG = 10.0

_PK_TRAFFIC = read_pkg_json("sim/_data/pk_traffic.json")
HYDRANTS: list[list[float]] = _PK_TRAFFIC["hydrants"]
BUSSIGNS: list[list[float]] = _PK_TRAFFIC["bussigns"]
SHELTERS: list[list[float]] = _PK_TRAFFIC["shelters"]

PK34_TABLES = {
    "VLEN": VLEN,
    "PARK125": PARK125,
    "BUS125": BUS125,
    "STOP_ZONE": STOP_ZONE,
    "hydrants": lambda: HYDRANTS,
    "ready": lambda: None,
}


def _hash01(a: int, b: int = 0, c: int = 0) -> float:
    m = 0xFFFFFFFF
    a32 = (int(a) & m) ^ 0x9E3779B9
    h = ((a32 * 0x85EBCA6B) & m) ^ (((int(b) & m) * 0xC2B2AE35) & m) ^ (((int(c) & m) * 0x27D4EB2F) & m)
    h ^= h >> 15
    h = (h * 0x2C1B3C6D) & m
    h ^= h >> 12
    h = (h * 0x297A2D39) & m
    h ^= h >> 15
    return h / 4294967296.0


def _xw_depth(rclass: int, width: float) -> float:
    return 7.62 if (rclass == 2 and width >= 16.5) else 4.57


def _nk(x: float, z: float) -> str:
    return f"{round(x)}_{round(z)}"


def _cp_drive(r: dict) -> bool:
    if not CP32T:
        return False
    n = r.get("name") or ""
    if not (_CP_DR_RE.match(n) or _CP_MALL_RE.match(n) or (_CP_PRE_RE.match(n) and not _CP_PERIM_RE.match(n))):
        return False
    pts = r["pts"]
    q = pts[len(pts) >> 1]
    return -960.0 < q[0] < 1900.0 and -2000.0 < q[2] < 2150.0


def _lc_tan(v: float) -> float:
    return 0.268 - (0.268 - 0.1405) * max(0.0, min(1.0, (v - 3.0) / 5.0)) if VQ31T else 0.1405


def _lc_room(v: float, lw: float, lanes: int = 1) -> float:
    return (abs(lw) * lanes) / _lc_tan(v) + 6.0


def _compose_yxz_into(arr, idx: int, x: float, y: float, z: float, rx: float, ry: float, rz: float) -> None:
    """Write YXZ Euler rotation + translation into float32 array `arr[idx*16 : idx*16+16]`."""
    a, b, c = math.cos(rx), math.sin(rx), math.cos(ry)
    d, e, f = math.sin(ry), math.cos(rz), math.sin(rz)
    ce, cf = c * e, c * f
    de, df = d * e, d * f
    o = idx * 16
    arr[o] = ce + df * b
    arr[o + 1] = a * f
    arr[o + 2] = ce * b - de if False else (-de + cf * b)
    # Wait: check Three.js Matrix4.makeRotationFromEuler YXZ exact formulas!
    # te[0] = ce + df*b; te[4] = de*b - cf; te[8] = a*d
    # te[1] = a*f;       te[5] = a*e;       te[9] = -b
    # te[2] = cf*b - de; te[6] = df + ce*b; te[10] = a*c
    arr[o + 2] = cf * b - de
    arr[o + 3] = 0.0
    arr[o + 4] = de * b - cf
    arr[o + 5] = a * e
    arr[o + 6] = df + ce * b
    arr[o + 7] = 0.0
    arr[o + 8] = a * d
    arr[o + 9] = -b
    arr[o + 10] = a * c
    arr[o + 11] = 0.0
    arr[o + 12] = x
    arr[o + 13] = y
    arr[o + 14] = z
    arr[o + 15] = 1.0


def _compose_y_tuple(x: float, y: float, z: float, yaw: float) -> list[float]:
    c = math.cos(yaw)
    s = math.sin(yaw)
    return [c, 0.0, -s, 0.0, 0.0, 1.0, 0.0, 0.0, s, 0.0, c, 0.0, x, y, z, 1.0]


class _EdgeSample:
    __slots__ = ("x", "y", "z", "dirx", "dirz")

    def __init__(self, x: float, y: float, z: float, dirx: float, dirz: float) -> None:
        self.x = x
        self.y = y
        self.z = z
        self.dirx = dirx
        self.dirz = dirz


class _Edge:
    __slots__ = (
        "id", "pts", "cum", "len", "width", "lanes", "oneway", "speed", "rclass",
        "tile", "a", "b", "park", "segId", "name", "mouthA", "mouthB", "cars",
        "minor", "c125", "stops", "_blP", "_blN", "_segs",
    )

    def __init__(self, eid: int, pts: list, cum: list[float], r: dict, a: str, b: str, tile: str) -> None:
        self.id = eid
        self.pts = pts
        self.cum = cum
        self.len = cum[-1]
        self.width = float(r["width"])
        park = int(r.get("park") or 0)
        p_w = 4.6 if park >= 2 else (2.3 if park else 0.0)
        self.lanes = max(1, min(int(r.get("lanes") or 1), math.floor((self.width - p_w - 0.6) / 2.9)))
        self.oneway = int(r.get("oneway") or 0)
        self.speed = max(6.0, float(r.get("speed") or 25.0) * 0.44704)
        self.rclass = int(r.get("rclass") or 0)
        self.tile = tile
        self.a = a
        self.b = b
        self.park = park
        self.segId = int(r.get("segId") or 0)
        self.name = r.get("name") or ""
        self.mouthA = float(r.get("mouthA") or 0.0)
        self.mouthB = float(r.get("mouthB") or 0.0)
        self.cars: set[_Car] = set()
        self.minor = False
        self.c125 = False
        self.stops: list[dict] | None = None
        self._blP: Any = None
        self._blN: Any = None
        self._segs: list[tuple[float, float, float, float, float, float, float, float]] | None = None


class _Car:
    __slots__ = (
        "e", "d", "dir", "lane", "v", "kind", "color", "idx",
        "route", "routePlan", "manual", "api", "player", "dead",
        "laneF", "_lfv", "_cp", "_cpF", "_hsx", "_hcz", "_pg", "_pgS",
        "_pk", "_pkF", "_pyHold", "_parkT", "_dwell", "_busT", "_stopAt", "_served",
        "_lcT", "next", "nextNone", "turnLaneWant", "_leadCar", "_why", "_gapQ", "_leadQ",
        "_standT", "_vfHeld", "_pose", "turn", "turnNode", "turnLane", "turnHead", "turnCr",
        "turnFrom", "turnFromDir", "turnFromLane", "_ovT", "_ovBy", "_ovPrev", "_ovForcedBy",
        "_ovBlk", "_bxBy", "_bxRule", "_bxRuleF", "_ruleF", "_bxPass", "_bxF", "_tail",
        "_vnT", "_vnBy", "_vcBy", "_badNe", "_hookN", "_lr", "_wb2", "_rear", "_yawL", "_hdg",
        "_brakeT", "_pitch", "_roll", "_pv", "_py", "_rbF", "_rb", "__percUid", "__weakref__",
    )

    def __init__(self, e: _Edge, d: float, dir_s: int, lane: int, v: float, kind: str, color: int, idx: int) -> None:
        self.e = e
        self.d = d
        self.dir = dir_s
        self.lane = lane
        self.v = v
        self.kind = kind
        self.color = color
        self.idx = idx
        self.route: str | None = None
        self.routePlan: list[str] | None = None
        self.manual = False
        self.api: Any = None
        self.player = False
        self.dead = False
        self.laneF: float | None = float(lane)
        self._lfv = 0.0
        self._cp: dict | None = None
        self._cpF = -1
        self._hsx = 0.0
        self._hcz = 1.0
        self._pg = 1e9
        self._pgS = -1
        self._pk = 1e9
        self._pkF = -1
        self._pyHold = False
        self._parkT = 0.0
        self._dwell = 0.0
        self._busT: float | None = None
        self._stopAt: Any = None
        self._served: Any = None
        self._lcT = 0.0
        self.next: dict | None = None
        self.nextNone = False
        self.turnLaneWant = -1
        self._leadCar: _Car | None = None
        self._why = ""
        self._gapQ = 1e9
        self._leadQ = 99.0
        self._standT = 0.0
        self._vfHeld = False
        self._pose: list[float] | None = None
        self.turn: dict | None = None
        self.turnNode: Any = None
        self.turnLane = 0
        self.turnHead: list[float] | None = None
        self.turnCr = 0.0
        self.turnFrom: _Edge | None = None
        self.turnFromDir = 1
        self.turnFromLane = 0
        self._ovT = 0.0
        self._ovBy: Any = None
        self._ovPrev: Any = None
        self._ovForcedBy: Any = None
        self._ovBlk = -999
        self._bxBy: Any = None
        self._bxRule = ""
        self._ruleF: int | None = None
        self._bxPass: Any = None
        self._bxF: int | None = None
        self._tail = 0.0
        self._vnT = 0.0
        self._vnBy: Any = None
        self._vcBy: Any = None
        self._badNe: int | None = None
        self._hookN = 0
        self._lr = 0.0
        self._wb2 = 0.0
        self._rear: list[float] | None = None
        self._yawL: float | None = None
        self._hdg: float | None = None
        self._brakeT = 0.0
        self._pitch = 0.0
        self._roll = 0.0
        self._pv: float | None = None
        self._py: float | None = None
        self._rbF = -1
        self._rb: dict | None = None
        self.__percUid: Any = None


class _ParkedRec:
    __slots__ = ("kind", "x", "z", "m", "color", "_d2", "_vcHit", "_vcV", "_vc", "_ovp")

    def __init__(self, kind: str, x: float, z: float, m: list[float], color: int) -> None:
        self.kind = kind
        self.x = x
        self.z = z
        self.m = m
        self.color = color
        self._d2 = 0.0
        self._vcHit = False
        self._vcV = -1
        self._vc = False
        self._ovp: Any = None


class _Pool:
    __slots__ = ("mb", "md", "mx", "cap", "n", "lampL", "lampT", "shell", "_n", "_f", "_t")

    def __init__(self, cap: int, has_shell: bool = False) -> None:
        self.mb = InstanceStore(cap)
        self.md = InstanceStore(cap)
        self.mx: list[InstanceStore] = []
        self.cap = cap
        self.n = 0
        self.lampL = None
        self.lampT = None
        self.shell = InstanceStore(cap) if has_shell else None
        self._n = 0
        self._f = 0
        self._t = 0


def _vehat_list() -> list[dict]:
    s = get_query("vehat") or ""
    if not s:
        return []
    out = []
    for t in s.split(";"):
        v = t.split(",")
        if len(v) >= 3 and v[1] != "":
            try:
                x, z = float(v[1]), float(v[2])
                if math.isfinite(x) and math.isfinite(z):
                    out.append({"kind": v[0], "x": x, "z": z, "car": None})
            except ValueError:
                pass
    return out


def _busat_val() -> dict | None:
    s = get_query("busat") or ""
    if not s:
        return None
    v = s.split(",")
    if len(v) >= 2 and v[0] != "":
        try:
            x, z = float(v[0]), float(v[1])
            if math.isfinite(x) and math.isfinite(z):
                return {"x": x, "z": z, "route": v[2] if len(v) > 2 and v[2] else None, "kind": v[3] if len(v) > 3 and v[3] else None}
        except ValueError:
            pass
    return None


class Traffic:
    def __init__(self, scene: Any, streamer: Any, fleet: dict | None = None) -> None:
        self.scene = scene
        self.streamer = streamer
        self.edges: dict[int, _Edge] = {}
        self.nodes: dict[str, dict[str, list[dict]]] = {}
        self.signals: dict[str, bool] = {}
        self._nkGrid: dict[tuple[int, int], list[dict]] = {}
        self.cars: list[_Car] = []
        self.target = CAR_TARGET
        self.time = 0.0
        self.edgeIdSeq = 1
        self._frame = 0
        self._vlen_fleet: dict[str, float] | None = None
        self._vdSeen: Any = None
        self.fleet24: dict | None = None
        self.vehDims: dict[str, list[float]] | None = None
        self.camera: Any = None
        self.apiCount = 0
        self._dimWait: dict[str, dict] | None = None
        self._compDirty = True
        self._edgeVer = 0
        self.junction: dict[str, dict] = {}
        self._crossers: list[float] | None = None
        self._crossV: list[float] | None = None
        self._walkerHash: dict | None = None
        self._walkerKerb = False
        self._carGrid: dict[int, list[_Car]] | None = None
        self._cgN = 0
        self._pgStamp = 0
        self._pgN = 0
        self._pgTag = 0
        self._pgW8: dict[int, list] | None = None
        self._pgOcc: set[int] | None = None
        self._halfK: dict[str, tuple[float, float]] = {}
        self._tnFootK: dict[str, list[tuple[float, float, str]]] = {}
        self._tnMemo: dict[str, Any] = {}
        self._vfBB: dict[str, list[float]] = {}
        self._rbK: dict[str, list[float] | None] = {}
        self._rbG: dict[str, dict] | None = None
        self._vcG: dict[int, list[_Edge]] | None = None
        self._vcGv = -1
        self._ovG: dict[int, list[_Car]] | None = None
        self._ovOut: list[_Car] = []
        self._ovCand: list[_Car] = []
        self._turnCars: list[_Car] = []
        self._appCars: list[_Car] = []
        self._bpCache: dict[tuple, list[float]] = {}
        self._bpVer = -1
        self._vnPG: dict[int, list[_ParkedRec]] | None = None
        self._c = Color()
        self._c125T: float | None = None
        self._c125X = 0.0
        self._c125Z = 0.0
        self._c125ids: list[int] = []
        self._refill = 0.0
        self._lpx: float | None = None
        self._lpz: float | None = None
        self._busT = 0.0
        self._busAt: _Car | None = None
        self._busat_cfg = _busat_val()
        self._vehat_cfg = _vehat_list()
        self._parkDirty = True
        self._pbX = 1e9
        self._pbZ = 1e9
        self._pbV = -1
        self.parkedRecs: dict[str, list[_ParkedRec]] = {}
        self.tileEdges: dict[str, list[int]] = {}
        self._bridgesAdded = False
        self.ovRecycled = 0
        self.vfRecycled = 0
        self.vfHeld = 0
        self.vnUnseen = 0
        self.vnHeld = 0
        self.vnParkDropped = 0
        self.tnRefused = 0
        self.tnKept = 0
        self.tnShaped = 0
        self.tnStood = 0
        self.ovUnseen = 0
        self.ovSqueeze = 0
        self.ovForced = 0

        self.pools: dict[str, _Pool] = {}
        self.kindBag: list[str] | None = None
        if fleet:
            self.kindBag = []
            if VH13:
                for k, f in fleet.items():
                    if k.startswith("__") or not f or not f.get("paint"):
                        continue
                    p = f["paint"]
                    sz = getattr(p, "size", None)
                    if sz and 1.5 < sz[2] < 14.0:
                        VLEN[k] = round(sz[2], 2)
            for k, f in fleet.items():
                if k.startswith("__"):
                    continue
                self.pools[k] = _Pool(f["cap"])
                if k != "bus" and k not in ("harley", "vespa", "yamaha"):
                    for _ in range(int(f.get("w") or 0)):
                        self.kindBag.append(k)
        else:
            self.pools = {"sedan": _Pool(270), "van": _Pool(70), "bus": _Pool(24)}

        self.parked: dict[str, _Pool] = {}
        self.parkedKinds: list[str] | None = None
        self._hubX: dict[str, float] = {}
        self._bag125: list[str] | None = None
        self._move125: list[str] | None = None
        if fleet:
            for k in fleet.get("__parkedKinds") or ("tesla", "crown", "prius", "micra", "jeep", "vwvan"):
                if k not in fleet:
                    continue
                if k not in self.parked:
                    self.parked[k] = _Pool(320, has_shell=bool(fleet[k].get("shell")))
                if self.parkedKinds is None:
                    self.parkedKinds = []
                self.parkedKinds.append(k)
            if self.parkedKinds is None:
                self.parkedKinds = []
            for k, f in fleet.items():
                if k.startswith("__") or not isinstance(f, dict):
                    continue
                hubs = ((f.get("f24") or {}).get("meta") or {}).get("hubs")
                if hubs:
                    self._hubX[k] = max(abs(q["p"][0]) for q in hubs)
            if PK34:
                bag125 = []
                for k, w in PARK125.items():
                    if k not in fleet:
                        continue
                    if k not in self.parked:
                        self.parked[k] = _Pool(320, has_shell=bool(fleet[k].get("shell")))
                    for _ in range(w):
                        bag125.append(k)
                self._bag125 = bag125 or None
                move125 = []
                for k, w in MOVE125["bag"].items():
                    if k in self.pools:
                        for _ in range(w):
                            move125.append(k)
                self._move125 = move125 or None
        else:
            self.parked = {"sedan": _Pool(5200), "van": _Pool(800)}

        self.lampAnchors: dict[str, Any] = {}
        if VH13 and fleet:
            for k, f in fleet.items():
                if not k.startswith("__") and isinstance(f, dict) and f.get("lamps"):
                    self.lampAnchors[k] = f["lamps"]
        self.lights = CarLights(scene, 640 if VH13 else 320, self.lampAnchors if VH13 else None)

        streamer.on_tile(lambda key, data: self.add_tile(key, data), lambda key, _data=None: self.remove_tile(key))

    # CamelCase aliases for callers using JS naming
    @property
    def veh_dims(self):
        return self.vehDims

    @veh_dims.setter
    def veh_dims(self, v):
        self.vehDims = v

    @property
    def api_count(self):
        return self.apiCount

    @api_count.setter
    def api_count(self, v):
        self.apiCount = v

    @property
    def parked_recs(self):
        return self.parkedRecs

    def _vlen(self, kind: str) -> float:
        if self._vlen_fleet is not None and kind in self._vlen_fleet:
            return self._vlen_fleet[kind]
        return VLEN.get(kind, 4.6)

    def _follow_gap(self, a: _Car | str, b: _Car | str) -> float:
        ka = a if type(a) is str else a.kind
        kb = b if type(b) is str else b.kind
        vf = self._vlen_fleet
        la = vf.get(ka, VLEN.get(ka, 4.6)) if vf is not None else VLEN.get(ka, 4.6)
        lb = vf.get(kb, VLEN.get(kb, 4.6)) if vf is not None else VLEN.get(kb, 4.6)
        return (la + lb) * 0.5 + 0.4

    def _lc_need(self, o: _Car, car: _Car, base: float) -> float:
        fg = self._follow_gap(o, car) if (o.d - car.d) * car.dir >= 0 else self._follow_gap(car, o)
        return max(base, fg + 1.5)

    def add_tile(self, key: str, data: dict) -> None:
        ids = []
        for r in data["roads"]:
            if r["rclass"] >= 5 or r.get("noTraffic") or len(r["pts"]) < 2:
                continue
            if _cp_drive(r):
                continue
            ids.append(self._add_edge(r["pts"], r, key))
        for n in data["nodes"]:
            if n.get("signal"):
                self.signals[self._canon(n["x"], n["z"])] = True
        self.tileEdges[key] = ids
        self._compDirty = True
        self._edgeVer += 1
        self._park_tile(key, data)
        if not self._bridgesAdded and getattr(self.streamer, "bridge_roads", None):
            self._bridgesAdded = True
            for br in self.streamer.bridge_roads:
                if br.get("type") == "archRail" or BRIDGE_SKIP_RE.search(br.get("name") or ""):
                    continue
                self._add_edge([list(p) for p in br["pts"]], br, "__bridges")

    addTile = add_tile

    def _park_tile(self, key: str, data: dict) -> None:
        recs: list[_ParkedRec] = []
        if PK41 and PK34 and self._bag125 and not self.vehDims and any(_C125_RE.match(r.get("name") or "") for r in data["roads"]):
            if self._dimWait is None:
                self._dimWait = {}
            self._dimWait[key] = data
        surf_info = getattr(self.streamer, "surface_info_at", None)
        for r in data["roads"]:
            park = int(r.get("park") or 0)
            if r["rclass"] > 2 or (r.get("level") or 0) > 0 or not park or len(r["pts"]) < 2 or _cp_drive(r):
                continue
            pts = r["pts"]
            cum = [0.0]
            for i in range(1, len(pts)):
                cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][2] - pts[i - 1][2]))
            e_tmp = _Edge(0, pts, cum, r, "", "", key)
            if PK34 and self._bag125 and _C125_RE.match(r.get("name") or ""):
                self._park125(r, e_tmp, recs)
                continue
            seg_id = int(r.get("segId") or 0)
            sides = (1, -1) if park >= 2 else (1 if (seg_id % 2) else -1,)
            nsz = _xw_depth(r["rclass"], r["width"]) + 2.4
            d0 = max(9.0, float(r.get("mouthA") or 0.0) + nsz)
            d1 = e_tmp.len - max(9.0, float(r.get("mouthB") or 0.0) + nsz)
            oneway = int(r.get("oneway") or 0)
            for side in sides:
                d = d0
                while d < d1:
                    h = abs(math.sin(d * 12.9898 + (seg_id or 1) * 78.233 + side * 3.7)) % 1.0
                    if h > 0.74:
                        d += 7.4
                        continue
                    s = self.sampleEdge(e_tmp, d)
                    if self.parkedKinds:
                        kind = self.parkedKinds[int(h * 917.3) % len(self.parkedKinds)]
                    else:
                        kind = "van" if h > 0.62 else "sedan"
                    off = (r["width"] * 0.5 - 1.30) * side
                    cxp = s.x - s.dirz * off
                    czp = s.z + s.dirx * off
                    si = surf_info(cxp, czp, 0.4) if surf_info else None
                    if si and (not si["road"] or si["kind"] == "busred"):
                        d += 7.4
                        continue
                    y_p = s.y + (0.03 if NO_DATUM else 0.002)
                    back = oneway < 0 if oneway != 0 else side < 0
                    yaw = math.atan2(s.dirx, s.dirz) + (math.pi if back else 0.0) + (h - 0.35) * 0.04
                    m = _compose_y_tuple(cxp, y_p, czp, yaw)
                    recs.append(_ParkedRec(kind, cxp, czp, m, fleet_color(lambda hh=h: (hh * 7.13) % 1.0)))
                    d += 7.4

        st39 = lf39_stalls(key)
        if st39 and self.parkedKinds and not (self.vehDims and self.fleet24 and self.fleet24.get("kinds")):
            if self._dimWait is None:
                self._dimWait = {}
            self._dimWait[key] = data
        elif st39:
            fit = [
                k for k in (self.parkedKinds or ("sedan",))
                if k in self.parked and not LIVERY_SKIP_RE.search(k)
                and (bb := self._lf39_bb(k)) and (bb[1] - bb[0] <= 2.45 and bb[3] - bb[2] <= 5.25)
            ]
            if fit:
                G: dict[int, list[tuple[float, float, float, float, float, float]]] = {}

                def body(kind: str, M: list[float]) -> tuple[float, float, float, float, float, float]:
                    bb = self._lf39_bb(kind)
                    yaw = math.atan2(M[8], M[10])
                    fx = math.sin(yaw)
                    fz = math.cos(yaw)
                    mx = (bb[0] + bb[1]) * 0.5
                    mz = (bb[2] + bb[3]) * 0.5
                    return (
                        M[12] + fz * mx + fx * mz,
                        M[14] - fx * mx + fz * mz,
                        fx, fz,
                        (bb[1] - bb[0]) * 0.5 + 0.075,
                        (bb[3] - bb[2]) * 0.5 + 0.075,
                    )

                def put(b: tuple[float, float, float, float, float, float]) -> None:
                    ck = math.floor(b[0] / 8.0) * 100003 + math.floor(b[1] / 8.0)
                    G.setdefault(ck, []).append(b)

                def hit(a: tuple[float, float, float, float, float, float]) -> bool:
                    ax, az, afx, afz, ahw, ahl = a
                    gx = math.floor(ax / 8.0)
                    gz = math.floor(az / 8.0)
                    for u in (gx - 1, gx, gx + 1):
                        for w in (gz - 1, gz, gz + 1):
                            for bx, bz, bfx, bfz, bhw, bhl in G.get(u * 100003 + w, ()):
                                dx = bx - ax
                                dz = bz - az
                                cfg = abs(afx * bfx + afz * bfz)
                                csg = abs(afz * bfx - afx * bfz)
                                if abs(dx * afx + dz * afz) >= ahl + bhl * cfg + bhw * csg:
                                    continue
                                if abs(dx * afz - dz * afx) >= ahw + bhl * csg + bhw * cfg:
                                    continue
                                if abs(dx * bfx + dz * bfz) >= bhl + ahl * cfg + ahw * csg:
                                    continue
                                if abs(dx * bfz - dz * bfx) >= bhw + ahl * csg + ahw * cfg:
                                    continue
                                return True
                    return False

                for r_rec in recs:
                    if r_rec.kind in self.parked:
                        put(body(r_rec.kind, r_rec.m))
                tx, tz = (int(v) for v in key.split("_"))
                for dx_i in (-1, 0, 1):
                    for dz_i in (-1, 0, 1):
                        if dx_i == 0 and dz_i == 0:
                            continue
                        for r_rec in self.parkedRecs.get(f"{tx + dx_i}_{tz + dz_i}", ()):
                            if r_rec.kind in self.parked:
                                put(body(r_rec.kind, r_rec.m))
                n_fit = len(fit)
                for x, y, z, yaw, h in st39:
                    kind = fit[int(h * 917.3) % n_fit]
                    yy = ha_settle(y, x, z, 0.75) if HA_ON else y
                    M = _compose_y_tuple(x, yy, z, yaw + (h - 0.35) * 0.06)
                    b = body(kind, M)
                    if hit(b):
                        continue
                    put(b)
                    recs.append(_ParkedRec(kind, x, z, M, fleet_color(lambda hh=h: (hh * 7.13) % 1.0)))
        self.parkedRecs[key] = recs
        self._parkDirty = True

    def _proj_edge(self, e: _Edge, x: float, z: float) -> dict | None:
        best: dict | None = None
        pts = e.pts
        cum = e.cum
        for i in range(1, len(pts)):
            A = pts[i - 1]
            B = pts[i]
            dx = B[0] - A[0]
            dz = B[2] - A[2]
            L2 = dx * dx + dz * dz
            if L2 < 1e-6:
                continue
            t = max(0.0, min(1.0, ((x - A[0]) * dx + (z - A[2]) * dz) / L2))
            qx = A[0] + dx * t
            qz = A[2] + dz * t
            lat = math.hypot(x - qx, z - qz)
            if best is None or lat < best["lat"]:
                L = math.sqrt(L2)
                best = {
                    "d": cum[i - 1] + t * L,
                    "lat": lat,
                    "side": 1 if ((x - qx) * -dz + (z - qz) * dx) >= 0.0 else -1,
                    "end": (i == 1 and t <= 0.0) or (i == len(pts) - 1 and t >= 1.0),
                }
        return best

    def _lf39_bb(self, k: str) -> list[float]:
        if k in self._vfBB:
            return self._vfBB[k]
        F = self.fleet24
        K = (F.get("kinds") or {}).get(k) if F else None
        x0 = z0 = 1e9
        x1 = z1 = -1e9
        y1 = 0.0
        for p in ((K.get("lods") or [[]])[0] if K else ()):
            g = p.get("geometry")
            b = getattr(g, "bounding_box", None) if g else None
            if b is None:
                continue
            x0 = min(x0, b.min.x)
            x1 = max(x1, b.max.x)
            z0 = min(z0, b.min.z)
            z1 = max(z1, b.max.z)
            y1 = max(y1, b.max.y)
        if not (x0 < x1):
            h = self.car_half(k)
            return [-h[0], h[0], -h[1], h[1], 1.6]
        res = [x0, x1, z0, z1, y1]
        self._vfBB[k] = res
        return res

    def _park_len(self, kind: str) -> float:
        d = self.vehDims.get(kind) if self.vehDims else None
        if d and d[2] > 2.0:
            return max(d[2], 2.0 * self.car_half(kind)[1]) if self.fleet24 else d[2]
        return self._vlen(kind)

    def _park125(self, r: dict, e: _Edge, recs: list[_ParkedRec]) -> None:
        bag = self._bag125
        if not bag:
            return
        nsz = _xw_depth(r["rclass"], r["width"]) + 2.4
        d0 = max(9.0, float(r.get("mouthA") or 0.0) + nsz)
        d1 = e.len - max(9.0, float(r.get("mouthB") or 0.0) + nsz)
        oneway = int(r.get("oneway") or 0)
        back0 = (oneway < 0) if oneway != 0 else None
        park = int(r.get("park") or 0)
        seg_id = int(r.get("segId") or 0)
        east_plus = e.pts[-1][0] > e.pts[0][0]
        surf_info = getattr(self.streamer, "surface_info_at", None)
        sides = (1, -1) if park >= 2 else (1 if (seg_id % 2) else -1,)
        for side in sides:
            zones: list[tuple[float, float]] = []
            for sx, sz, dr, _ in BUS125:
                p = self._proj_edge(e, sx, sz)
                if not p or p["lat"] > 16.0 or (1 if ((dr == "E") == east_plus) else -1) != side:
                    continue
                pd = p["d"]
                zones.append((pd - STOP_ZONE[0], pd + STOP_ZONE[1]) if side > 0 else (pd - STOP_ZONE[1], pd + STOP_ZONE[0]))
            for hx, hz in HYDRANTS:
                p = self._proj_edge(e, hx, hz)
                if not p or p["lat"] > 16.0 or p["side"] != side:
                    continue
                pd = p["d"]
                zones.append((pd - 4.6, pd + 4.6))
            for bx, bz in BUSSIGNS:
                p = self._proj_edge(e, bx, bz)
                if not p or p["lat"] > 16.0 or p["lat"] < 6.0 or p["side"] != side:
                    continue
                pd = p["d"]
                zones.append((pd - STOP_ZONE[0], pd + STOP_ZONE[1]) if side > 0 else (pd - STOP_ZONE[1], pd + STOP_ZONE[0]))
            for x0, z0, x1, z1, kerb, _ in NOSTAND125:
                if (1 if ((kerb == "S") == east_plus) else -1) != side:
                    continue
                p0 = self._proj_edge(e, x0, z0)
                p1 = self._proj_edge(e, x1, z1)
                if not p0 or not p1 or (p0["lat"] > 16.0 and p1["lat"] > 16.0) or (p0["end"] and p1["end"] and abs(p0["d"] - p1["d"]) < 1.0):
                    continue
                zones.append((min(p0["d"], p1["d"]), max(p0["d"], p1["d"])))
            for sx2, sz2, sl in SHELTERS:
                p = self._proj_edge(e, sx2, sz2)
                if not p or p["lat"] > 16.0 or p["lat"] < 6.0 or p["side"] != side:
                    continue
                pd = p["d"]
                zones.append((pd - sl * 0.5 - 4.0, pd + sl * 0.5 + 4.0))
            n = 0
            d = d0 + _hash01(seg_id, side, 99) * 1.2
            while d < d1:
                h = _hash01(seg_id, side, n)
                h2 = _hash01(seg_id + 7, side, n)
                h3 = _hash01(seg_id + 13, side, n)
                n += 1
                kind = bag[int(h * len(bag))]
                L = self._park_len(kind) if PK41 else self._vlen(kind)
                gap = 0.6 + h2
                if d + L > d1:
                    break
                if h3 < PK_FREE:
                    d += 5.5 + gap
                    continue
                z_hit = None
                for q in zones:
                    if d + L > q[0] and d < q[1]:
                        z_hit = q
                        break
                if z_hit is not None:
                    d = z_hit[1] + 0.3
                    continue
                s = self.sampleEdge(e, d + L * 0.5)
                off = (r["width"] * 0.5 - max(1.30, self._hubX.get(kind, 0.85) + 0.45)) * side
                cxp = s.x - s.dirz * off
                czp = s.z + s.dirx * off
                si = surf_info(cxp, czp, 0.4) if surf_info else None
                if si and ((not si["road"]) or (si["kind"] == "busred" and SKBUS)):
                    d += L + gap
                    continue
                y_p = s.y + (0.03 if NO_DATUM else 0.002)
                back = back0 if back0 is not None else (side < 0)
                yaw = math.atan2(s.dirx, s.dirz) + (math.pi if back else 0.0) + (h2 - 0.5) * 0.03
                m = _compose_y_tuple(cxp, y_p, czp, yaw)
                recs.append(_ParkedRec(kind, cxp, czp, m, fleet_color(lambda hh=h: (hh * 7.13) % 1.0)))
                d += L + gap

    def _canon(self, x: float, z: float, y: float | None = None) -> str:
        C = 6.0
        ci = math.floor(x / C)
        cj = math.floor(z / C)
        best = None
        best_d = 12.0
        for j in range(cj - 2, cj + 3):
            for i in range(ci - 2, ci + 3):
                arr = self._nkGrid.get((i, j))
                if not arr:
                    continue
                for p in arr:
                    d = math.hypot(p["x"] - x, p["z"] - z)
                    if y is not None and p["y"] is not None and abs(p["y"] - y) > 3.0:
                        continue
                    if d < best_d:
                        best_d = d
                        best = p
        if best is not None:
            return best["k"]
        k = _nk(x, z)
        arr = self._nkGrid.setdefault((ci, cj), [])
        kk = f"{k}_{round(y)}" if (y is not None and any(p["k"] == k for p in arr)) else k
        arr.append({"x": x, "z": z, "y": y, "k": kk})
        return kk

    def _add_edge(self, pts: list, r: dict, tile: str) -> int:
        eid = self.edgeIdSeq
        self.edgeIdSeq += 1
        cum = [0.0]
        for i in range(1, len(pts)):
            cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][2] - pts[i - 1][2]))
        a = self._canon(pts[0][0], pts[0][2], pts[0][1])
        b = self._canon(pts[-1][0], pts[-1][2], pts[-1][1])
        e = _Edge(eid, pts, cum, r, a, b, tile)
        if e.len < 4.0:
            return eid
        if e.a == e.b and e.len < 14.0:
            return eid
        if (BUS34 or PK34) and _C125_RE.match(e.name):
            e.c125 = True
        if BUS34 and e.c125:
            e.stops = []
            east_plus = pts[-1][0] > pts[0][0]
            for sx, sz, dr, routes in BUS125:
                p = self._proj_edge(e, sx, sz)
                if p and p["lat"] <= 16.0 and not p["end"]:
                    e.stops.append({"d": p["d"], "dir": 1 if ((dr == "E") == east_plus) else -1, "routes": routes, "x": sx, "z": sz})
        self.edges[eid] = e
        for dir_s, node in ((1, e.a), (-1, e.b)):
            n = self.nodes.setdefault(node, {"out": []})
            n["out"].append({"id": eid, "dir": dir_s})
        return eid

    def remove_tile(self, key: str) -> None:
        self.parkedRecs.pop(key, None)
        self._parkDirty = True
        for eid in self.tileEdges.get(key, ()):
            e = self.edges.get(eid)
            if not e:
                continue
            for car in e.cars:
                car.dead = True
            for node in (e.a, e.b):
                n = self.nodes.get(node)
                if n:
                    n["out"] = [o for o in n["out"] if o["id"] != eid]
                    if not n["out"]:
                        del self.nodes[node]
            del self.edges[eid]
        self.tileEdges.pop(key, None)
        self._compDirty = True
        self._edgeVer += 1

    removeTile = remove_tile

    def sample_edge(self, e: _Edge, d: float) -> _EdgeSample:
        cum = e.cum
        if d <= 0.0:
            d = 0.0
        elif d >= e.len:
            d = e.len
        segs = e._segs
        if segs is None:
            pts = e.pts
            segs = []
            for k in range(1, len(pts)):
                A = pts[k - 1]
                B = pts[k]
                dx = B[0] - A[0]
                dy = B[1] - A[1]
                dz = B[2] - A[2]
                L = math.hypot(dx, dz) or 1.0
                segs.append((A[0], A[1], A[2], dx, dy, dz, dx / L, dz / L))
            e._segs = segs
        n_c = len(cum)
        if n_c <= 8:
            i = 1
            while i < n_c - 1 and cum[i] < d:
                i += 1
        else:
            i = bisect_right(cum, d)
            if i <= 0:
                i = 1
            elif i >= n_c:
                i = n_c - 1
        c0 = cum[i - 1]
        dc = cum[i] - c0
        t = (d - c0) / (dc if dc > 0.001 else 0.001)
        ax, ay, az, dx, dy, dz, dirx, dirz = segs[i - 1]
        return _EdgeSample(ax + dx * t, ay + dy * t, az + dz * t, dirx, dirz)

    sampleEdge = sample_edge

    def state_for(self, node_key: str, dirx: float, dirz: float) -> str:
        if node_key not in self.signals:
            return "G"
        return signal_state(self.time, abs(dirx) > abs(dirz))

    stateFor = state_for

    def dir_at(self, e: _Edge, d: float, dir_s: int) -> tuple[float, float]:
        segs = e._segs
        if segs is None:
            s = self.sample_edge(e, d)
            return (s.dirx * dir_s, s.dirz * dir_s)
        cum = e.cum
        if d <= 0.0:
            i = 1
        elif d >= e.len:
            i = len(cum) - 1
        else:
            n_c = len(cum)
            if n_c <= 8:
                i = 1
                while i < n_c - 1 and cum[i] < d:
                    i += 1
            else:
                i = bisect_right(cum, d)
                if i <= 0:
                    i = 1
                elif i >= n_c:
                    i = n_c - 1
        seg = segs[i - 1]
        return (seg[6] * dir_s, seg[7] * dir_s)

    dirAt = dir_at

    def _relabel_components(self) -> None:
        self._compDirty = False
        parent_j: dict[str, str] = {}
        parent_c: dict[str, str] = {}

        def find(P: dict[str, str], k: str) -> str:
            r = k
            while P[r] != r:
                r = P[r]
            c = k
            while P[c] != c:
                n = P[c]
                P[c] = r
                c = n
            return r

        def uni(P: dict[str, str], a: str, b: str) -> None:
            if a not in P:
                P[a] = a
            if b not in P:
                P[b] = b
            P[find(P, a)] = find(P, b)

        live = [p for arr in self._nkGrid.values() for p in arr if p["k"] in self.nodes]
        C = 6.0
        cell_of: dict[tuple[int, int], list[dict]] = {}
        for p in live:
            cell_of.setdefault((math.floor(p["x"] / C), math.floor(p["z"] / C)), []).append(p)
        for p in live:
            ci = math.floor(p["x"] / C)
            cj = math.floor(p["z"] / C)
            pk = p["k"]
            px, pz = p["x"], p["z"]
            for j in range(cj - 4, cj + 5):
                for i in range(ci - 4, ci + 5):
                    arr = cell_of.get((i, j))
                    if not arr:
                        continue
                    for q in arr:
                        if q is not p and math.hypot(q["x"] - px, q["z"] - pz) < 22.0:
                            uni(parent_j, pk, q["k"])

        self.junction = {}
        groups: dict[str, dict] = {}
        for p in live:
            pk = p["k"]
            r = find(parent_j, pk) if pk in parent_j else pk
            g = groups.get(r)
            if g is None:
                g = groups[r] = {"out": [], "keys": []}
            n = self.nodes.get(pk)
            if n:
                g["out"].extend(n["out"])
            g["keys"].append(pk)
        for g in groups.values():
            if len(g["keys"]) < 2:
                continue
            for k in g["keys"]:
                self.junction[k] = g

        for e in self.edges.values():
            uni(parent_c, e.a, e.b)
        for g in groups.values():
            k0 = g["keys"][0]
            for ki in g["keys"][1:]:
                uni(parent_c, k0, ki)

        len_of: dict[str, float] = {}
        for e in self.edges.values():
            r = find(parent_c, e.a)
            len_of[r] = len_of.get(r, 0.0) + e.len
        giant = max(len_of, key=lambda r: len_of[r]) if len_of else None
        for e in self.edges.values():
            e.minor = find(parent_c, e.a) != giant

    def spawn_car(self, px: float, pz: float) -> None:
        if self._compDirty:
            self._relabel_components()
        keys = list(self.edges.keys())
        if not keys:
            return
        if PK34 and (self._c125T is None or self.time - self._c125T > 5.0 or math.hypot(px - self._c125X, pz - self._c125Z) > 100.0):
            self._c125T, self._c125X, self._c125Z = self.time, px, pz
            self._c125ids = []
            for eid, e in self.edges.items():
                if not e.c125 or e.minor or e.len < 25.0:
                    continue
                q = e.pts[len(e.pts) >> 1]
                if math.hypot(q[0] - px, q[2] - pz) < SPAWN_R1:
                    self._c125ids.append(eid)

        n_keys = len(keys)
        for _ in range(14):
            c125 = PK34 and C125_SPAWN > 0.0 and self._c125ids and rng() < C125_SPAWN
            eid = self._c125ids[int(rng() * len(self._c125ids))] if c125 else keys[int(rng() * n_keys)]
            e = self.edges.get(eid)
            if not e or e.len < 25.0 or e.minor:
                continue
            d = e.len * rng()
            s = self.sample_edge(e, d)
            dist = math.hypot(s.x - px, s.z - pz)
            filling = (not spawn_guard.on) and ((self.time < 20.0 and len(self.cars) < self.target * 0.75) or (TP34 and self.time < self._refill))
            r0 = min(SPAWN_R0, 25.0 if self.time < 20.0 else 40.0) if filling else SPAWN_R0
            if dist < r0 or dist > SPAWN_R1:
                continue
            if filling and rng() > 1.0 / (1.0 + (dist / 150.0) ** 2):
                continue
            if spawn_guard.on and spawn_guard.in_view(s.x, s.y + 1.0, s.z, 3.0):
                continue
            if PY25 and self._crossers:
                X = self._crossers
                if any((X[k] - s.x) ** 2 + (X[k + 1] - s.z) ** 2 < 64.0 for k in range(0, len(X) - 1, 2)):
                    continue
            dir_s = e.oneway if e.oneway != 0 else (1 if rng() < 0.5 else -1)
            r_v = rng()
            if self.kindBag is not None:
                if "bus" in self.pools and ((e.rclass == 3 and r_v < 0.1) or r_v < 0.03):
                    kind = "bus"
                else:
                    kind = self.kindBag[int(rng() * len(self.kindBag))]
            else:
                kind = "bus" if (e.rclass == 3 and r_v < 0.1) else ("van" if r_v < 0.13 else ("bus" if r_v < 0.155 else "sedan"))
            if PK34 and e.c125 and self._move125 and rng() < MOVE125["share"]:
                kind = self._move125[int(rng() * len(self._move125))]
            pool = self.pools.get(kind)
            if not pool or pool.n >= pool.cap:
                continue
            clash = False
            for o in e.cars:
                if o.dir == dir_s:
                    lim = max(10.0, max(self._follow_gap(o, kind), self._follow_gap(kind, o)) + 2.5) if VC36 else 10.0
                    if abs(o.d - d) < lim:
                        clash = True
                        break
            if clash:
                continue
            lanes_dir = e.lanes if e.oneway != 0 else max(1, e.lanes // 2)
            color = fleet_color(rng)
            if color == 0xF7B500 and not TAXI_BODY_RE.match(kind):
                color = fleet_color(lambda: 0.17 + rng() * 0.83)
            bl_s = BL34 and kind != "bus" and lanes_dir > 1 and self._bus_lane(e, dir_s)
            lane0 = int(rng() * ((lanes_dir - 1) if bl_s else lanes_dir))
            if VC36:
                if not self._spawn_clear(e, d, dir_s, lane0, kind):
                    continue
                dp_cand = DP125.get(kind, 0.0) if (PK34 and e.c125) else (1.0 if kind in DPK else 0.0)
                if lane0 != lanes_dir - 1 and dp_cand and not self._spawn_clear(e, d, dir_s, lanes_dir - 1, kind):
                    continue
            idx = pool.n
            pool.n += 1
            car = _Car(e, d, dir_s, lane0, 4.0, kind, color, idx)
            dp = (DP125.get(kind, 0.0) if (PK34 and e.c125) else (0.06 if kind in DPK else 0.0)) * (DP_RED if bl_s else 1.0)
            if dp > 0.0 and rng() < dp and 18.0 < d < e.len - 18.0:
                car._parkT = 25.0 + rng() * 35.0
                car.lane = lanes_dir - 1
                car.laneF = float(car.lane)
            e.cars.add(car)
            self.cars.append(car)
            self._c.set(color)
            pool.mb.set_color_at(idx, self._c)
            pool.mb.instance_color.needs_update = True
            pool.mb.count = pool.md.count = max(pool.mb.count, pool.n)
            for m in pool.mx:
                m.count = pool.mb.count
            return

    def _spawn_bus(self, px: float, pz: float) -> None:
        if self._compDirty:
            self._relabel_components()
        if self._busat_cfg and math.hypot(self._busat_cfg["x"] - px, self._busat_cfg["z"] - pz) < DESPAWN_R * 0.8:
            if not (self._busAt and self._busAt in self.cars):
                self._stage_bus()
        for V in self._vehat_cfg:
            if math.hypot(V["x"] - px, V["z"] - pz) < DESPAWN_R * 0.8:
                if not (V["car"] and V["car"] in self.cars):
                    self._stage_veh(V)
        near = []
        tot_len = 0.0
        for e in self.edges.values():
            if not e.c125 or e.minor:
                continue
            s = self.sample_edge(e, e.len * 0.5)
            if math.hypot(s.x - px, s.z - pz) > SPAWN_R1:
                continue
            near.append(e)
            tot_len += e.len
        have = sum(1 for c in self.cars if c.route)
        want = round((tot_len / 1000.0) * BUS_PER_KM * 2.0)
        if have >= want or not near:
            return
        filling = (not spawn_guard.on) and (self.time < 20.0 or (TP34 and self.time < self._refill))
        for _ in range(10):
            e = near[int(rng() * len(near))]
            if e.len < 30.0:
                continue
            d = 8.0 + (e.len - 16.0) * rng()
            s = self.sample_edge(e, d)
            dist = math.hypot(s.x - px, s.z - pz)
            if dist < (25.0 if filling else SPAWN_R0) or dist > SPAWN_R1:
                continue
            if spawn_guard.on and spawn_guard.in_view(s.x, s.y + 1.5, s.z, 7.0):
                continue
            dir_s = e.oneway if e.oneway != 0 else (1 if rng() < 0.5 else -1)
            here = [q for q in BUS_ROUTES if q[3] <= s.x <= q[4]]
            if not here:
                continue
            r = rng() * sum(q[1] for q in here)
            route = here[0]
            for q in here:
                if r < q[1]:
                    route = q
                    break
                r -= q[1]
            kinds = [k for k in route[2] if k in self.pools]
            kind = kinds[int(rng() * len(kinds))] if kinds else ("minibus" if "minibus" in self.pools else None)
            if not kind:
                return
            pool = self.pools[kind]
            if pool.n >= pool.cap:
                continue
            lanes_dir = e.lanes if e.oneway != 0 else max(1, e.lanes // 2)
            lane = lanes_dir - 1
            clash = False
            for o in e.cars:
                if o.dir == dir_s:
                    lim = max(16.0, max(self._follow_gap(o, kind), self._follow_gap(kind, o)) + 2.5) if VC36 else 16.0
                    if abs(o.d - d) < lim:
                        clash = True
                        break
            if clash:
                continue
            if VC36 and not self._spawn_clear(e, d, dir_s, lane, kind):
                continue
            idx = pool.n
            pool.n += 1
            car = _Car(e, d, dir_s, lane, 4.0, kind, 0xFFFFFF, idx)
            car.route = route[0]
            e.cars.add(car)
            self.cars.append(car)
            self._c.set(0xFFFFFF)
            pool.mb.set_color_at(idx, self._c)
            pool.mb.instance_color.needs_update = True
            pool.mb.count = pool.md.count = max(pool.mb.count, pool.n)
            for m in pool.mx:
                m.count = pool.mb.count
            return

    def _stage_bus(self) -> None:
        cfg = self._busat_cfg
        if not cfg:
            return
        best = None
        for e in self.edges.values():
            if not e.c125 or e.minor:
                continue
            p = self._proj_edge(e, cfg["x"], cfg["z"])
            if p and not p["end"] and (best is None or p["lat"] < best[1]["lat"]):
                best = (e, p)
        if not best or best[1]["lat"] > 14.0:
            return
        e, p = best
        dir_s = e.oneway if e.oneway != 0 else p["side"]
        here = [q for q in BUS_ROUTES if (q[0] == cfg["route"] if cfg["route"] else q[3] <= cfg["x"] <= q[4])]
        route = here[0] if here else BUS_ROUTES[0]
        kinds = [cfg["kind"]] if (cfg["kind"] and cfg["kind"] in self.pools) else [k for k in route[2] if k in self.pools]
        kind = kinds[int(rng() * len(kinds))] if kinds else None
        if not kind or self.pools[kind].n >= self.pools[kind].cap:
            return
        pool = self.pools[kind]
        lanes_dir = e.lanes if e.oneway != 0 else max(1, e.lanes // 2)
        d = max(1.0, min(e.len - 1.0, p["d"] - dir_s * self._vlen(kind) * 0.5))
        idx = pool.n
        pool.n += 1
        car = _Car(e, d, dir_s, lanes_dir - 1, 0.0, kind, 0xFFFFFF, idx)
        car.route = route[0]
        car._dwell = 1e9
        self._busAt = car
        e.cars.add(car)
        self.cars.append(car)
        self._c.set(0xFFFFFF)
        pool.mb.set_color_at(idx, self._c)
        pool.mb.instance_color.needs_update = True
        pool.mb.count = pool.md.count = max(pool.mb.count, pool.n)
        for m in pool.mx:
            m.count = pool.mb.count

    def _stage_veh(self, V: dict) -> None:
        pool = self.pools.get(V["kind"])
        if not pool or pool.n >= pool.cap:
            return
        best = None
        for e in self.edges.values():
            if e.minor:
                continue
            p = self._proj_edge(e, V["x"], V["z"])
            if p and not p["end"] and (best is None or p["lat"] < best[1]["lat"]):
                best = (e, p)
        if not best or best[1]["lat"] > 14.0:
            return
        e, p = best
        dir_s = e.oneway if e.oneway != 0 else p["side"]
        lanes_dir = e.lanes if e.oneway != 0 else max(1, e.lanes // 2)
        idx = pool.n
        pool.n += 1
        car = _Car(e, max(1.0, min(e.len - 1.0, p["d"])), dir_s, lanes_dir - 1, 0.0, V["kind"], fleet_color(lambda: 0.45), idx)
        car._parkT = 1e9
        V["car"] = car
        e.cars.add(car)
        self.cars.append(car)
        self._c.set(car.color)
        pool.mb.set_color_at(idx, self._c)
        pool.mb.instance_color.needs_update = True
        pool.mb.count = pool.md.count = max(pool.mb.count, pool.n)
        for m in pool.mx:
            m.count = pool.mb.count

    def _pick_next(self, car: _Car, node_key: str, exit_dx: float, exit_dz: float, straight_only: bool = False, accept: Callable[[str], bool] | None = None) -> dict | None:
        n = self.junction.get(node_key) or self.nodes.get(node_key)
        if not n:
            return None
        ce = car.e
        cm = ce.mouthB if car.dir > 0 else ce.mouthA
        exit_pos = self.sample_edge(ce, max(0.2, ce.len - cm) if car.dir > 0 else min(ce.len - 0.2, cm))
        opts = []
        for o in n["out"]:
            ne = self.edges.get(o["id"])
            if not ne or ne is ce:
                continue
            odir = o["dir"]
            if ne.oneway != 0 and odir != ne.oneway:
                continue
            if TN38 and self._tn_bad(car, ne, odir):
                continue
            en_d = min((ne.mouthA or 0.0) + 1.0, ne.len * 0.5) if odir > 0 else max(ne.len - (ne.mouthB or 0.0) - 1.0, ne.len * 0.5)
            en = self.sample_edge(ne, en_d)
            if math.hypot(en.x - exit_pos.x, en.z - exit_pos.z) > 32.0:
                continue
            entry_d = 0.0 if odir > 0 else ne.len
            blocked = any(oc.dir == odir and abs(oc.d - entry_d) < 8.0 for oc in ne.cars)
            ndx, ndz = self.dir_at(ne, 1.0 if odir > 0 else ne.len - 1.0, odir)
            ang = math.acos(max(-1.0, min(1.0, ndx * exit_dx + ndz * exit_dz)))
            if straight_only and ang >= 0.5:
                continue
            w = (0.62 if ang < 0.5 else (0.33 if ang < 2.0 else 0.05)) * (0.05 if blocked else 1.0)
            turn = "straight" if ang < 0.5 else ("uturn" if ang >= 2.0 else ("right" if (exit_dx * ndz - exit_dz * ndx) > 0.0 else "left"))
            if accept and not accept(turn):
                continue
            opts.append({"o": o, "ne": ne, "w": w, "turn": turn})
        if not opts:
            return None
        if car.route and car.e and (car.e.c125 or car.e.len < 26.0):
            cands = [q for q in opts if q["ne"].c125 and q["turn"] == "straight"]
            if cands:
                return max(cands, key=lambda q: q["w"])
            cands2 = [q for q in opts if q["turn"] == "straight" and q["ne"].len < 26.0]
            if cands2:
                return max(cands2, key=lambda q: q["w"])
        if car.routePlan:
            want = car.routePlan[0]
            hits = [q for q in opts if q["turn"] == want]
            if hits:
                car.routePlan.pop(0)
                return max(hits, key=lambda q: q["w"])
            st = [q for q in opts if q["turn"] == "straight"]
            if st:
                return max(st, key=lambda q: q["w"])
        r = rng() * sum(o["w"] for o in opts)
        for o in opts:
            r -= o["w"]
            if r <= 0.0:
                return o
        return opts[-1]

    def _ped_gap(self, car: _Car) -> float:
        if not PY25:
            return self._ped_gap_box(car)
        return car._pg if car._pgS == self._pgStamp else 1e9

    def _ped_gap_box(self, car: _Car) -> float:
        X = self._crossers
        q = car._pose
        if not X or not q:
            return 1e9
        cx, cz, yaw = q[0], q[2], q[3]
        fx, fz = math.sin(yaw), math.cos(yaw)
        half = self._vlen(car.kind) * 0.5
        best = 1e9
        for k in range(0, len(X) - 1, 2):
            rx = X[k] - cx
            rz = X[k + 1] - cz
            along = rx * fx + rz * fz
            if along < half - 0.8 or along > half + 14.0:
                continue
            if abs(rx * fz - rz * fx) > 1.75:
                continue
            v = along - half - 1.6
            if v < best:
                best = v
        return best

    def _build_car_grid(self) -> None:
        G = self._carGrid
        if G is None:
            G = self._carGrid = {}
        self._cgN += 1
        if (self._cgN & 511) == 0:
            G.clear()
        else:
            for L in G.values():
                L.clear()
        for c in self.cars:
            q = c._pose
            if not q:
                continue
            k = (math.floor(q[0] / CG) + 32768) * 65536 + (math.floor(q[2] / CG) + 32768)
            L = G.get(k)
            if L is None:
                L = G[k] = []
            L.append(c)
            c._hsx = math.sin(q[3])
            c._hcz = math.cos(q[3])

    def cars_near(self, x: float, z: float, r: float, fn: Callable[[_Car], Any]) -> None:
        G = self._carGrid
        if not G:
            return
        a = math.floor((x - r) / CG)
        b = math.floor((x + r) / CG)
        c0 = math.floor((z - r) / CG)
        c1 = math.floor((z + r) / CG)
        for gx in range(a, b + 1):
            base = (gx + 32768) * 65536
            for gz in range(c0, c1 + 1):
                L = G.get(base + gz + 32768)
                if L:
                    for c in L:
                        fn(c)

    carsNear = cars_near

    def car_half(self, car_or_kind: _Car | dict | str) -> tuple[float, float]:
        kind = car_or_kind if isinstance(car_or_kind, str) else (car_or_kind["kind"] if isinstance(car_or_kind, dict) else car_or_kind.kind)
        if kind in self._halfK:
            return self._halfK[kind]
        F = self.fleet24
        K = (F.get("kinds") or {}).get(kind) if F else None
        x = 0.0
        z = 0.0
        if K and K.get("lods"):
            for part in K["lods"][0]:
                g = part.get("geometry")
                bb = getattr(g, "bounding_box", None) if g else None
                if bb is None:
                    continue
                x = max(x, -bb.min.x, bb.max.x)
                z = max(z, -bb.min.z, bb.max.z)
        dm = self.vehDims.get(kind) if self.vehDims else None
        h = (max(x, dm[0] * 0.5 if dm else 0.97), max(z, dm[2] * 0.5 if dm else self._vlen(kind) * 0.5))
        if F is not None or dm is None:
            self._halfK[kind] = h
        return h

    carHalf = car_half

    def _vc_edge_grid(self) -> dict[int, list[_Edge]]:
        if self._vcG is not None and self._vcGv == self._edgeVer:
            return self._vcG
        G: dict[int, list[_Edge]] = {}
        for e in self.edges.values():
            if e.minor:
                continue
            x0 = z0 = 1e9
            x1 = z1 = -1e9
            for q in e.pts:
                if q[0] < x0: x0 = q[0]
                if q[0] > x1: x1 = q[0]
                if q[2] < z0: z0 = q[2]
                if q[2] > z1: z1 = q[2]
            for i in range(math.floor((x0 - 20.0) / 40.0), math.floor((x1 + 20.0) / 40.0) + 1):
                for j in range(math.floor((z0 - 20.0) / 40.0), math.floor((z1 + 20.0) / 40.0) + 1):
                    G.setdefault(i * 100003 + j, []).append(e)
        self._vcG = G
        self._vcGv = self._edgeVer
        return G

    def _park_intrudes(self, rec: _ParkedRec) -> bool:
        if NP36 and any(b[0] < rec.x < b[2] and b[1] < rec.z < b[3] for b in NOPARK36):
            return True
        G = self._vc_edge_grid()
        m = rec.m
        yaw = math.atan2(m[8], m[10])
        h = self.car_half(rec.kind)
        y = m[13]
        fx, fz = math.sin(yaw), math.cos(yaw)
        seen: set[int] = set()
        gx0 = math.floor(rec.x / 40.0)
        gz0 = math.floor(rec.z / 40.0)
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for e in G.get((gx0 + i) * 100003 + (gz0 + j), ()):
                    if e.id in seen or e.id not in self.edges:
                        continue
                    seen.add(e.id)
                    p = self._proj_edge(e, rec.x, rec.z)
                    if not p or p["end"] or p["lat"] > 20.0:
                        continue
                    s = self.sample_edge(e, p["d"])
                    if abs(s.y - y) > 3.0:
                        continue
                    ca = abs(fx * s.dirx + fz * s.dirz)
                    sa = math.sqrt(max(0.0, 1.0 - ca * ca))
                    hw_p = h[0] * ca + h[1] * sa
                    lat_r = p["side"] * p["lat"]
                    lanes_dir = e.lanes if e.oneway != 0 else max(1, e.lanes // 2)
                    dirs = (e.oneway,) if e.oneway != 0 else (1, -1)
                    for d_s in dirs:
                        for lane in range(lanes_dir):
                            if abs(lat_r - d_s * self._lane_offset_val(e, d_s, lane)) < hw_p + 0.75:
                                return True
        return False

    def _spawn_clear(self, e: _Edge, d: float, dir_s: int, lane: int, kind: str) -> bool:
        h = self.car_half(kind)
        mA = max(0.0, e.mouthA)
        mB = max(0.0, e.mouthB)
        if d - h[1] < mA + 9.0 or d + h[1] > e.len - mB - 9.0:
            return False
        s = self.sample_edge(e, d)
        off = self._lane_offset_val(e, dir_s, lane)
        x = s.x - s.dirz * dir_s * off
        z = s.z + s.dirx * dir_s * off
        yaw = math.atan2(s.dirx * dir_s, s.dirz * dir_s)
        hw = h[0] + 0.4
        hl = h[1] + 2.5
        for oc in self._ov_near(x, z, hl + 14.0):
            if (not oc.dead or VF36) and oc._pose and self._ov_hit(x, z, yaw, hw, hl, oc):
                return False
        for oc in e.cars:
            if oc._pose and self._ov_hit(x, z, yaw, hw, hl, oc):
                return False
        return True

    def _vn_blocked(self, car: _Car, x: float, z: float, yaw: float, dt: float) -> bool:
        q = car._pose
        assert q is not None
        mx = x - q[0]
        mz = z - q[2]
        if mx * mx + mz * mz < 1e-8:
            return False
        h = self.car_half(car.kind)
        hw = max(0.5, h[0] - 0.2)
        hl = h[1]
        for oc in self._ov_near(x, z, hl + 12.0):
            if oc is car or (oc.dead and not VF36) or not oc._pose:
                continue
            if (oc._pose[0] - q[0]) * mx + (oc._pose[2] - q[2]) * mz <= 0.0:
                continue
            if not self._ov_hit(x, z, yaw, hw, hl, oc):
                continue
            if car._vnBy is oc and car._vnT > 6.0 and not self._ov_seen(car) and not self._ov_seen(oc):
                self.vnUnseen += 1
                continue
            car._vnT = (car._vnT + dt) if car._vnBy is oc else dt
            car._vnBy = oc
            self.vnHeld += 1
            return True
        PG = self._vnPG
        if PG:
            r = hl + 6.0
            i0 = math.floor((x - r) / 16.0)
            i1 = math.floor((x + r) / 16.0)
            j0 = math.floor((z - r) / 16.0)
            j1 = math.floor((z + r) / 16.0)
            qy = q[1] or 0.0
            for i in range(i0, i1 + 1):
                for j in range(j0, j1 + 1):
                    for rec in PG.get(i * 100003 + j, ()):
                        if rec._vcHit:
                            continue
                        po = rec._ovp
                        if po is None:
                            m = rec.m
                            po = rec._ovp = {"kind": rec.kind, "_pose": (m[12], m[13], m[14], math.atan2(m[8], m[10]))}
                        pp = po["_pose"]
                        if abs(pp[1] - qy) > 3.0 or (pp[0] - q[0]) * mx + (pp[2] - q[2]) * mz <= 0.0:
                            continue
                        if not self._ov_hit(x, z, yaw, hw, hl, po):
                            continue
                        if not spawn_guard.on:
                            rec._vcHit = True
                            self._parkDirty = True
                            self.vnParkDropped += 1
                            continue
                        if not self._ov_hit(x, z, yaw, max(0.4, hw - 0.3), hl, po):
                            continue
                        car._vnT = (car._vnT + dt) if car._vnBy is po else dt
                        car._vnBy = po
                        self.vnHeld += 1
                        return True
        car._vnT = 0.0
        car._vnBy = None
        return False

    @staticmethod
    def _vc_first(a: _Car, b: _Car) -> bool:
        return a.kind < b.kind or (a.kind == b.kind and a.idx < b.idx)

    def _ov_sweep_edge(self, car: _Car, e: _Edge, end_d: float, m_end: float) -> float:
        q0 = car._pose
        if not q0:
            return 1e9
        run = min((car.v * car.v) / (2.0 * IDM_B) + 3.0, max(0.0, end_d - max(0.0, m_end)) + 1.0)
        if run < 0.3:
            return 1e9
        h = self.car_half(car.kind)
        hw = max(0.6, h[0] - 0.15)
        hl = h[1] + OV_M
        s = self.sample_edge(e, car.d)
        ux = s.dirx * car.dir
        uz = s.dirz * car.dir
        yaw = q0[3]
        cx = q0[0] + (ux * run) * 0.5
        cz = q0[2] + (uz * run) * 0.5
        best = 1e9
        for oc in self._ov_near(cx, cz, run * 0.5 + hl + 10.0):
            if oc is car or (oc.dead and not VF36) or not oc._pose:
                continue
            if oc.e is e and not oc.turn and abs((oc.laneF if oc.laneF is not None else oc.lane) - oc.lane) < 0.15:
                continue
            rx = oc._pose[0] - q0[0]
            rz = oc._pose[2] - q0[2]
            al = rx * ux + rz * uz
            if al < 0.3 and not (al > -0.3 and self._vc_first(oc, car)):
                continue
            if not self._ov_hit(cx, cz, yaw, hw, hl + run * 0.5, oc):
                continue
            ds = 0.0
            while ds <= run:
                if self._ov_hit(q0[0] + ux * ds, q0[2] + uz * ds, yaw, hw, hl, oc):
                    if ds - 0.5 < best:
                        best = ds - 0.5
                    car._vcBy = oc
                    break
                ds += 0.5
        return best

    def _bus_lane(self, e: _Edge, dir_s: int) -> bool:
        surf_info = getattr(self.streamer, "surface_info_at", None)
        if not BL34 or not surf_info:
            return False
        v = e._blP if dir_s > 0 else e._blN
        if v is True or v is False:
            return v
        if isinstance(v, tuple) and self.time < v[0]:
            return v[1]
        lanes_dir = e.lanes if e.oneway != 0 else max(1, e.lanes // 2)
        if lanes_dir < 2:
            if dir_s > 0: e._blP = False
            else: e._blN = False
            return False
        off = self._lane_offset_val(e, dir_s, lanes_dir - 1)
        a = max(3.0, e.mouthA)
        b = e.len - max(3.0, e.mouthB)
        if b - a < 4.0:
            if dir_s > 0: e._blP = False
            else: e._blN = False
            return False
        N = max(2, min(32, round((b - a) / 8.0)))
        n = red = 0
        span = b - a
        for i in range(N):
            s = self.sample_edge(e, a + ((i + 0.5) / N) * span)
            si = surf_info(s.x - s.dirz * dir_s * off, s.z + s.dirx * dir_s * off, 0.3)
            if not si:
                continue
            n += 1
            if si["kind"] == "busred":
                red += 1
        is_bus = n > 0 and (red / n) >= 0.4
        res = (self.time + 3.0, is_bus) if n < N else is_bus
        if dir_s > 0: e._blP = res
        else: e._blN = res
        return is_bus

    def _dp_ahead(self, car: _Car, e: _Edge, kl: int) -> dict | None:
        best = None
        for o in e.cars:
            if o is car or o.dir != car.dir or o.lane != kl or not (o._parkT > 0.0) or o.turn:
                continue
            fg = self._follow_gap(o, car)
            g = (o.d - car.d) * car.dir - fg
            if -2.0 * fg - 2.0 < g < BL_LOOK and (best is None or g < best["g"]):
                best = {"o": o, "g": g}
        return best

    def _side_clear(self, car: _Car, e: _Edge, nl: int) -> bool:
        for o in e.cars:
            if o is car or o.dir != car.dir:
                continue
            olf = o.laneF if o.laneF is not None else o.lane
            if o.lane != nl and abs(olf - nl) >= 0.6:
                continue
            if abs(o.d - car.d) < self._follow_gap(o, car) + 2.0:
                return False
        return True

    def _free_ahead(self, car: _Car, e: _Edge, nl: int, slow_only: bool = False) -> float:
        best = 1e9
        for o in e.cars:
            if o is car or o.dir != car.dir:
                continue
            olf = o.laneF if o.laneF is not None else o.lane
            if o.lane != nl and abs(olf - nl) >= 0.6:
                continue
            g = (o.d - car.d) * car.dir
            if slow_only and o.v >= 3.0 and g > 11.0:
                continue
            fg = g - self._follow_gap(o, car)
            if g > -1.0 and fg < best:
                best = fg
        return best

    def _lat_half(self, c: _Car) -> float:
        h = self.car_half(c.kind)
        if c._yawL is None or c._hdg is None:
            return h[0]
        a = c._yawL - c._hdg
        a -= round(a / (2.0 * math.pi)) * 2.0 * math.pi
        return h[0] * abs(math.cos(a)) + h[1] * abs(math.sin(a))

    def car_path(self, car: _Car) -> dict:
        if car._cpF == self._frame and car._cp is not None:
            return car._cp
        P = car._cp
        if P is None:
            P = car._cp = {"n": 0, "x": [0.0] * 64, "z": [0.0] * 64, "s": [0.0] * 64, "bbF": -1, "bx0": 0.0, "bz0": 0.0, "bx1": 0.0, "bz1": 0.0}
        car._cpF = self._frame
        P["n"] = 0
        q = car._pose
        if not q or not car.e:
            return P
        v = car.v
        half = self.car_half(car.kind)[1]
        Lmax = half + min(44.0, 8.0 + v * 1.1 + (v * v) / 4.8)
        px_l, pz_l, ps_l = P["x"], P["z"], P["s"]

        def push(x: float, z: float) -> bool:
            n = P["n"]
            if n >= 64:
                return False
            if n:
                d = math.hypot(x - px_l[n - 1], z - pz_l[n - 1])
                if d < 0.5:
                    return ps_l[n - 1] < Lmax
                ps_l[n] = ps_l[n - 1] + d
            else:
                ps_l[0] = 0.0
            px_l[n] = x
            pz_l[n] = z
            P["n"] = n + 1
            return ps_l[n] < Lmax

        def bez(T: dict, sv: float) -> bool:
            t = self._turn_t(T, sv) if (TW26 and T.get("lut")) else max(0.0, min(1.0, sv / T["len"]))
            u = 1.0 - t
            a0 = u * u * u
            a1 = 3.0 * u * u * t
            a2 = 3.0 * u * t * t
            a3 = t * t * t
            p0, c1, c2, p2 = T["p0"], T["c1"], T["c2"], T["p2"]
            return push(a0 * p0[0] + a1 * c1[0] + a2 * c2[0] + a3 * p2[0], a0 * p0[2] + a1 * c1[2] + a2 * c2[2] + a3 * p2[2])

        def edge_walk(e: _Edge, d: float, dir_s: int, d_stop: float, lf: float | None = None) -> bool:
            if (d > d_stop) if dir_s > 0 else (d < d_stop):
                return True
            lanes_e = e.lanes if e.oneway != 0 else max(1, e.lanes // 2)
            l_use = lf if lf is not None else min(car.lane, max(0, lanes_e - 1))
            off = self._lane_offset_val(e, dir_s, l_use)
            dd = d
            while (dd <= d_stop) if dir_s > 0 else (dd >= d_stop):
                sm = self.sample_edge(e, dd)
                hx = sm.dirx * dir_s
                hz = sm.dirz * dir_s
                if not push(sm.x - hz * off, sm.z + hx * off):
                    return False
                dd += dir_s * 3.0
            sm = self.sample_edge(e, d_stop)
            hx = sm.dirx * dir_s
            hz = sm.dirz * dir_s
            return push(sm.x - hz * off, sm.z + hx * off)

        push(q[0], q[2])
        if car.turn:
            T = car.turn
            ok = True
            sv = T["s"] + 1.5
            while sv < T["len"] and ok:
                ok = bez(T, sv)
                sv += 1.5
            if ok and bez(T, T["len"]):
                ed = car.e
                lf = car.laneF if (YD26 and car.laneF is not None) else None
                edge_walk(ed, car.d + car.dir * 1.5, car.dir, (ed.len - ed.mouthB) if car.dir > 0 else ed.mouthA, lf)
            return P

        e = car.e
        dir_s = car.dir
        m_end = e.mouthB if dir_s > 0 else e.mouthA
        exit_d = max(0.2, min(e.len - 0.2, (e.len - m_end) if dir_s > 0 else m_end))
        lf = car.laneF if (YD26 and car.laneF is not None) else None
        if not edge_walk(e, car.d + dir_s * 3.0, dir_s, exit_d, lf):
            return P
        nx = car.next
        if not nx or nx["ne"].id not in self.edges:
            return P
        ne = nx["ne"]
        nd = nx["o"]["dir"]
        m_n = ne.mouthA if nd > 0 else ne.mouthB
        entry_d = min(m_n + 1.0, ne.len * 0.5) if nd > 0 else max(ne.len - m_n - 1.0, ne.len * 0.5)
        ex = self.sample_edge(e, exit_d)
        en = self.sample_edge(ne, entry_d)
        lanes_n = ne.lanes if ne.oneway != 0 else max(1, ne.lanes // 2)
        off_a = self._lane_offset_val(e, dir_s, car.laneF if (YD26 and car.laneF is not None) else car.lane)
        off_b = self._lane_offset_val(ne, nd, min(car.lane, lanes_n - 1))
        hax, haz = ex.dirx * dir_s, ex.dirz * dir_s
        hbx, hbz = en.dirx * nd, en.dirz * nd
        p0 = (ex.x - haz * off_a, 0.0, ex.z + hax * off_a)
        p2 = (en.x - hbz * off_b, 0.0, en.z + hbx * off_b)
        chord = math.hypot(p2[0] - p0[0], p2[2] - p0[2])
        if chord > 60.0:
            return P
        k = 0.36 * chord
        T_tmp = {
            "p0": p0,
            "c1": (p0[0] + hax * k, 0.0, p0[2] + haz * k),
            "c2": (p2[0] - hbx * k, 0.0, p2[2] - hbz * k),
            "p2": p2,
            "len": max(1.0, chord * 1.1),
        }
        ok = True
        sv = 1.5
        while sv < T_tmp["len"] and ok:
            ok = bez(T_tmp, sv)
            sv += 1.5
        if ok and bez(T_tmp, T_tmp["len"]):
            edge_walk(ne, entry_d + nd * 1.5, nd, (ne.len - ne.mouthB) if nd > 0 else ne.mouthA)
        return P

    def _walker_gap(self, car: _Car, wx: float, wz: float, vx: float, vz: float, margin: float = 0.35) -> float:
        P = self.car_path(car)
        pn = P["n"]
        if pn < 2:
            return 1e9
        hw, half = self.car_half(car.kind)
        px_l, pz_l, ps_l = P["x"], P["z"], P["s"]
        if P["bbF"] != car._cpF:
            bx0 = bx1 = px_l[0]
            bz0 = bz1 = pz_l[0]
            for i in range(1, pn):
                xi, zi = px_l[i], pz_l[i]
                if xi < bx0: bx0 = xi
                elif xi > bx1: bx1 = xi
                if zi < bz0: bz0 = zi
                elif zi > bz1: bz1 = zi
            P["bx0"], P["bz0"], P["bx1"], P["bz1"], P["bbF"] = bx0, bz0, bx1, bz1, car._cpF
        grow = hw + 0.25 + margin + 7.0
        if wx < P["bx0"] - grow or wx > P["bx1"] + grow or wz < P["bz0"] - grow or wz > P["bz1"] + grow:
            return 1e9
        bd = 1e18
        bs = bl = bnx = bnz = 0.0
        for i in range(1, pn):
            ax, az = px_l[i - 1], pz_l[i - 1]
            ex, ez = px_l[i] - ax, pz_l[i] - az
            L2 = (ex * ex + ez * ez) or 1e-9
            t = max(0.0, min(1.0, ((wx - ax) * ex + (wz - az) * ez) / L2))
            dx = wx - ax - ex * t
            dz = wz - az - ez * t
            d2 = dx * dx + dz * dz
            if d2 < bd:
                bd = d2
                bs = ps_l[i - 1] + (ps_l[i] - ps_l[i - 1]) * t
                L = math.sqrt(L2)
                bnx = -ez / L
                bnz = ex / L
                bl = dx * bnx + dz * bnz
        if bs < half - 0.4 or (bs >= ps_l[pn - 1] - 0.05 and math.sqrt(bd) > hw + 0.25 + margin):
            return 1e9
        W = hw + 0.25 + margin
        lat = abs(bl)
        if lat > W + (7.5 if YD26 else 7.0):
            return 1e9
        sg_bl = -1.0 if bl < 0.0 else 1.0
        u_lat = -(vx * bnx + vz * bnz) * sg_bl
        v = max(car.v, 0.8)
        t_f = max(0.0, bs - half) / v
        t_b = t_f + (2.0 * half + 0.6) / v
        if YD26 and margin >= 0.35:
            W2 = W + (0.45 if car.turn else 0.25)
            d_f = max(0.0, bs - half)
            t_ff = d_f / max(car.v, 3.0)
            t_bs = (d_f + 2.0 * half + 0.6) / max(0.8, car.v)
            if lat < W2:
                hit = not (u_lat < -0.3 and (W2 - lat) / (-u_lat) + 1.0 < t_ff)
            elif u_lat > 0.15:
                t_in = (lat - W2) / u_lat
                t_out = (lat + W2) / u_lat
                hit = t_in < 6.0 and t_in < t_bs + 1.0 and t_out > t_ff - 1.0
            else:
                hit = False
        elif lat < W:
            hit = not (u_lat < -0.15 and (W - lat) / (-u_lat) + 0.7 < t_f)
        elif u_lat > 0.15:
            t_in = (lat - W) / u_lat
            t_out = (lat + W) / u_lat
            hit = t_in < 6.0 and t_in < t_b + 0.6 and t_out > t_f - 0.7
        else:
            hit = False
        return max(0.0, bs - half - 1.25) if hit else 1e9

    def _ped_pass(self, dt: float = 1.0 / 60.0) -> None:
        self._pgStamp += 1
        stamp = self._pgStamp
        H = self._walkerHash
        if H and self._carGrid:
            W8 = self._pgW8
            occ = self._pgOcc
            if W8 is None:
                W8 = self._pgW8 = {}
                occ = self._pgOcc = set()
            assert occ is not None
            self._pgN += 1
            if (self._pgN & 255) == 0:
                W8.clear()
            else:
                for L in W8.values():
                    L.clear()
            occ.clear()
            check_kerb = self._walkerKerb
            for A in H.values():
                for w in A:
                    wx = getattr(w, "_x", None)
                    if wx is None or w.cross:
                        continue
                    if check_kerb and not w._kerb:
                        continue
                    wz = w._z
                    k = (math.floor(wx / 8.0) + 32768) * 65536 + (math.floor(wz / 8.0) + 32768)
                    L = W8.get(k)
                    if L is None:
                        L = W8[k] = []
                    L.append(w)
                    occ.add((math.floor(wx / 64.0) + 4096) * 8192 + (math.floor(wz / 64.0) + 4096))
            par = self._frame & 1
            for ci, c in enumerate(self.cars):
                if c.manual or not c._pose or not occ:
                    continue
                if (ci & 1) != par:
                    if c._pkF == self._frame - 1 and c._pk < 1e8:
                        g = c._pk - c.v * dt
                        c._pk = g
                        c._pkF = self._frame
                        c._pgS = stamp
                        c._pg = min(1e9, g)
                    continue
                c._pkF = self._frame
                c._pk = 1e9
                q = c._pose
                gx0 = math.floor(q[0] / 64.0)
                gz0 = math.floor(q[2] / 64.0)
                any_occ = False
                for gx in (gx0 - 1, gx0, gx0 + 1):
                    base = (gx + 4096) * 8192
                    for gz in (gz0 - 1, gz0, gz0 + 1):
                        if (base + gz + 4096) in occ:
                            any_occ = True
                            break
                    if any_occ:
                        break
                if not any_occ:
                    continue
                hw, hl = self.car_half(c.kind)
                rr = hw + (0.35 if c.turn else 0.1) + 0.25 + 1.8
                e = c.e
                end_d = ((e.len - c.d) if c.dir > 0 else c.d) if e else 0.0
                if not c.turn and end_d > 40.0:
                    fx = math.sin(q[3])
                    fz = math.cos(q[3])
                    v = c.v
                    H_l = hl + min(44.0, 8.0 + v * 1.1 + (v * v) / 4.8)
                    R = rr + 1.5
                    r2 = R * R
                    ax = q[0] + fx * (hl - 1.0)
                    az = q[2] + fz * (hl - 1.0)
                    L_len = H_l - hl + 1.0
                    bx = ax + fx * L_len
                    bz = az + fz * L_len
                    near = False
                    ga = math.floor((min(ax, bx) - R) / 8.0)
                    gb = math.floor((max(ax, bx) + R) / 8.0)
                    gc = math.floor((min(az, bz) - R) / 8.0)
                    gd = math.floor((max(az, bz) + R) / 8.0)
                    for gx in range(ga, gb + 1):
                        base = (gx + 32768) * 65536
                        for gz in range(gc, gd + 1):
                            A = W8.get(base + gz + 32768)
                            if A:
                                for w in A:
                                    t = max(0.0, min(L_len, (w._x - ax) * fx + (w._z - az) * fz))
                                    ex = w._x - ax - fx * t
                                    ez = w._z - az - fz * t
                                    if ex * ex + ez * ez < r2:
                                        near = True
                                        break
                            if near:
                                break
                        if near:
                            break
                    if not near:
                        continue
                P = self.car_path(c)
                pn = P["n"]
                if pn < 2:
                    continue
                self._pgTag += 1
                ctag = self._pgTag
                sx_l, sz_l, px_p, pz_p = [], [], P["x"], P["z"]
                sg_l = []
                gx_a = gz_a = 10**9
                gx_b = gz_b = -(10**9)
                idx = 0
                while idx < pn:
                    x, z = px_p[idx], pz_p[idx]
                    a_i = math.floor((x - rr) / 8.0)
                    b_i = math.floor((x + rr) / 8.0)
                    c_i = math.floor((z - rr) / 8.0)
                    d_i = math.floor((z + rr) / 8.0)
                    sx_l.append(x)
                    sz_l.append(z)
                    sg_l.append((a_i, b_i, c_i, d_i))
                    if a_i < gx_a: gx_a = a_i
                    if b_i > gx_b: gx_b = b_i
                    if c_i < gz_a: gz_a = c_i
                    if d_i > gz_b: gz_b = d_i
                    if idx == pn - 1:
                        break
                    idx = idx + 2 if idx + 2 < pn else pn - 1
                r15 = (rr + 1.5) ** 2
                margin_w = 0.35 if c.turn else 0.1
                for gx in range(gx_a, gx_b + 1):
                    base = (gx + 32768) * 65536
                    for gz in range(gz_a, gz_b + 1):
                        A = W8.get(base + gz + 32768)
                        if not A:
                            continue
                        for w in A:
                            if w._pgT == ctag:
                                continue
                            wx, wz = w._x, w._z
                            near = False
                            for j in range(len(sx_l)):
                                a_i, b_i, c_i, d_i = sg_l[j]
                                if gx < a_i or gx > b_i or gz < c_i or gz > d_i:
                                    continue
                                if (wx - sx_l[j]) ** 2 + (wz - sz_l[j]) ** 2 <= r15:
                                    near = True
                                    break
                            if not near:
                                continue
                            w._pgT = ctag
                            g = self._walker_gap(c, wx, wz, w._vx, w._vz, margin_w)
                            if c._pgS != stamp:
                                c._pgS = stamp
                                c._pg = 1e9
                            if g < c._pg:
                                c._pg = g
                            if g < c._pk:
                                c._pk = g

        X = self._crossers
        V = self._crossV
        G_car = self._carGrid
        if not X or not G_car:
            return
        vlen_v = len(V) if V else 0
        for k in range(0, len(X) - 1, 2):
            wx = X[k]
            wz = X[k + 1]
            vx = V[k] if k + 1 < vlen_v else 0.0
            vz = V[k + 1] if k + 1 < vlen_v else 0.0
            ga = math.floor((wx - 46.0) / CG)
            gb = math.floor((wx + 46.0) / CG)
            gc = math.floor((wz - 46.0) / CG)
            gd = math.floor((wz + 46.0) / CG)
            for gx in range(ga, gb + 1):
                base = (gx + 32768) * 65536
                for gz in range(gc, gd + 1):
                    L = G_car.get(base + gz + 32768)
                    if not L:
                        continue
                    for c in L:
                        if c.manual or not c._pose:
                            continue
                        q = c._pose
                        dx = wx - q[0]
                        dz = wz - q[2]
                        if dx * c._hsx + dz * c._hcz < -3.0 and not c.turn:
                            continue
                        hh = self.car_half(c.kind)
                        v = c.v
                        R = hh[1] + min(44.0, 8.0 + v * 1.1 + (v * v) / (2.0 * 2.4)) + 6.0 + hh[0] + 0.6 + 10.5
                        if dx * dx + dz * dz > R * R:
                            continue
                        g = self._walker_gap(c, wx, wz, vx, vz, 0.35)
                        if c._pgS != stamp:
                            c._pgS = stamp
                            c._pg = 1e9
                        if g < c._pg:
                            c._pg = g

    def update(self, dt: float, px: float, pz: float) -> None:
        self.time += dt
        dt = min(dt, 0.05)
        if FG31 and self.vehDims and self._vdSeen is not self.vehDims:
            self._vdSeen = self.vehDims
            self._vlen_fleet = {
                k: (max(d[2], 2.0 * self.car_half(k)[1]) if (VC36 and self.fleet24) else d[2])
                for k, d in self.vehDims.items()
                if d and d[2] > 2.0
            }
        if PK41 and self.vehDims and self._dimWait:
            wait = self._dimWait
            self._dimWait = None
            for k, d in wait.items():
                if k in self.parkedRecs:
                    self._park_tile(k, d)
        self._frame += 1
        if PY25:
            self._ped_pass(dt)
        if self._compDirty:
            self._relabel_components()

        mx = px - self._pbX
        mz = pz - self._pbZ
        if self._parkDirty or mx * mx + mz * mz > 576.0:
            self._rebucket_parked(px, pz)

        if TP34 and self._lpx is not None and math.hypot(px - self._lpx, pz - self._lpz) > 150.0:
            self._refill = self.time + 20.0
        self._lpx, self._lpz = px, pz
        tgt = self.target * (1.3 if (TP34 and self.time < self._refill) else 1.0)
        if len(self.cars) - self.apiCount < tgt and len(self.edges) > 30:
            for _ in range(8):
                self.spawn_car(px, pz)
        if BUS34 and len(self.edges) > 30:
            self._busT -= dt
            if self._busT <= 0.0:
                self._busT = 0.1 if self.time < 20.0 else 0.8
                self._spawn_bus(px, pz)
        if OV32:
            self._ov_grid()
        else:
            self._turnCars = [c for c in self.cars if c.turn is not None or (BX27 and c._tail > 0.0)]
            self._appCars = [c for c in self.cars if (not c.turn) and c.e is not None and c.v > 1.0 and ((c.e.len - c.d) if c.dir > 0 else c.d) <= 28.0]

        for ci in range(len(self.cars) - 1, -1, -1):
            car = self.cars[ci]
            if car.manual:
                continue
            if OV32 and not car.api:
                car._standT = (car._standT + dt) if car.v < 0.1 else 0.0
                if car._standT > 40.0 and (car.turn or car._why not in ("signal", "link red", "queue")) and not self._ov_seen(car):
                    self.ovRecycled += 1
                    self._remove(ci)
                    continue
            e = car.e
            if e.minor:
                car.dead = True
            if VF36 and car.dead and not car.api:
                if not self._ov_seen(car) or (VF_REC and not spawn_guard.on):
                    self.vfRecycled += 1
                    self._remove(ci)
                    continue
                if not e.minor and car._pose:
                    q = car._pose
                    if not car._vfHeld:
                        car._vfHeld = True
                        p = self._proj_edge(e, q[0], q[2])
                        if p:
                            car.d = max(0.1, min(e.len - 0.1, p["d"]))
                        self.vfHeld += 1
                    car.v = 0.0
                    self._place_car(car, q[0], q[1], q[2], q[3], dt)
                    continue

            if car.turn:
                T = car.turn
                gap_t = 1e9
                ne = car.e
                entry_d = car.d
                for oc in ne.cars:
                    if oc is car or oc.dir != car.dir or oc.lane != car.lane:
                        continue
                    if oc.turn:
                        if oc.turnNode is not car.turnNode and oc.turnNode != car.turnNode:
                            continue
                        if OV32:
                            r_o = oc.turn["len"] - oc.turn["s"]
                            r_m = T["len"] - T["s"]
                            if r_o < r_m or (VC36 and abs(r_o - r_m) < 0.3 and self._vc_first(oc, car)):
                                v = r_m - r_o - self._follow_gap(oc, car)
                                if v < gap_t:
                                    gap_t = v
                        elif oc.turn["s"] > T["s"]:
                            v = oc.turn["s"] - T["s"] - self._follow_gap(oc, car)
                            if v < gap_t:
                                gap_t = v
                        continue
                    ahead = (oc.d - entry_d) * car.dir
                    if ahead > -1.0:
                        v = (T["len"] - T["s"]) + ahead - self._follow_gap(oc, car)
                        if v < gap_t:
                            gap_t = v
                pg_t = self._ped_gap(car)
                if pg_t < gap_t:
                    gap_t = pg_t
                    car._pyHold = True
                if OV32:
                    g_b = self._ov_sweep_turn(car, T)
                    if g_b < gap_t:
                        gap_t = g_b
                        car._ovT = (car._ovT + dt) if car._ovBy is car._ovPrev else dt
                        car._ovPrev = car._ovBy
                    else:
                        car._ovT = 0.0
                        car._ovPrev = None
                cap_t = max(T["vCap"], car.v - 4.5 * dt) if VT28 else T["vCap"]
                if gap_t < 1e8:
                    car.v = 0.0 if gap_t < 0.6 else min(car.v + IDM_A * dt, cap_t, math.sqrt(max(0.0, gap_t - 0.6) * IDM_B))
                elif car._pyHold and car.v < 3.5:
                    car.v = min(cap_t, car.v + IDM_A * dt)
                else:
                    car._pyHold = False
                    car.v = max(min(3.5, T["vCap"]) if VT28 else 3.5, min(car.v, cap_t))
                s_s = T["s"]
                T["s"] = min(T["len"], T["s"] + car.v * dt)
                t = self._turn_t(T, T["s"]) if (TW26 and T.get("lut")) else (T["s"] / T["len"])
                omt = 1.0 - t
                a0 = omt * omt * omt
                a1 = 3.0 * omt * omt * t
                a2 = 3.0 * omt * t * t
                a3 = t * t * t
                p0, c1, c2, p2 = T["p0"], T["c1"], T["c2"], T["p2"]
                bx = a0 * p0[0] + a1 * c1[0] + a2 * c2[0] + a3 * p2[0]
                by = a0 * p0[1] + a1 * c1[1] + a2 * c2[1] + a3 * p2[1]
                bz = a0 * p0[2] + a1 * c1[2] + a2 * c2[2] + a3 * p2[2]
                d0 = 3.0 * omt * omt
                d1 = 6.0 * omt * t
                d2 = 3.0 * t * t
                tx2 = d0 * (c1[0] - p0[0]) + d1 * (c2[0] - c1[0]) + d2 * (p2[0] - c2[0])
                tz2 = d0 * (c1[2] - p0[2]) + d1 * (c2[2] - c1[2]) + d2 * (p2[2] - c2[2])
                if abs(tx2) + abs(tz2) < 1e-6:
                    tx2 = p2[0] - p0[0]
                    tz2 = p2[2] - p0[2]
                yaw = math.atan2(tx2, tz2)
                if VN36 and dt > 0.0 and car._pose and self._vn_blocked(car, bx, bz, yaw, dt):
                    T["s"] = s_s
                    car.v = 0.0
                    q = car._pose
                    self._place_car(car, q[0], q[1], q[2], q[3], dt)
                    continue
                self._place_car(car, bx, by, bz, yaw, dt)
                if T["s"] >= T["len"]:
                    car.turn = None
                    if BX27:
                        car._tail = self.car_half(car.kind)[1] + 0.6
                    car._ovT = 0.0
                    car._ovBy = car._ovPrev = car._ovForcedBy = None
                continue

            s = self.sample_edge(e, car.d)
            dist = math.hypot(s.x - px, s.z - pz)
            if not car.api and (dist > DESPAWN_R or (car.dead and dist > DEAD_DESPAWN)):
                self._remove(ci)
                continue
            end_d = (e.len - car.d) if car.dir > 0 else car.d
            node_key = e.b if car.dir > 0 else e.a
            m_end = e.mouthB if car.dir > 0 else e.mouthA
            stop_d = min(m_end + _xw_depth(e.rclass, e.width) + 0.7, max(2.0, e.len * 0.45)) if m_end > 0.0 else 5.5

            if car.next and car.next["ne"].id not in self.edges:
                car.next = None
            if end_d < (max(34.0, min(160.0, e.len)) if VQ31E else 34.0) and not car.next:
                ex = self.dir_at(e, (e.len - 0.5) if car.dir > 0 else 0.5, car.dir)
                car.next = self._pick_next(car, node_key, ex[0], ex[1])
                car.nextNone = not car.next
                car.turnLaneWant = -1
                if car.next:
                    ne2 = car.next["ne"]
                    nd = car.next["o"]["dir"]
                    m_n = ne2.mouthA if nd > 0 else ne2.mouthB
                    h_b2 = self.dir_at(ne2, min(m_n + 1.0, ne2.len * 0.5) if nd > 0 else max(ne2.len - m_n - 1.0, ne2.len * 0.5), nd)
                    cr = ex[0] * h_b2[1] - ex[1] * h_b2[0]
                    lanes_here = e.lanes if e.oneway != 0 else max(1, e.lanes // 2)
                    if cr > 0.4:
                        car.turnLaneWant = lanes_here - 1
                    elif cr < -0.4:
                        car.turnLaneWant = 0

            lanes_dir_now = e.lanes if e.oneway != 0 else max(1, e.lanes // 2)
            if PY25 and car.turnLaneWant >= 0:
                car.turnLaneWant = min(car.turnLaneWant, max(0, lanes_dir_now - 1))
            if PY25 and car.lane > max(0, lanes_dir_now - 1):
                car.lane = max(0, lanes_dir_now - 1)

            tlw = car.turnLaneWant
            bl_out = False
            if BL34 and not car.route and car.kind != "bus" and not (car._parkT > 0.0):
                kl = lanes_dir_now - 1
                if kl > 0 and ((end_d > BL_RIGHT) if tlw == kl else (car.lane == kl)) and self._bus_lane(e, car.dir):
                    bl_out = tlw != kl
                    tlw = kl - 1
            if tlw >= 0 and car.lane != tlw and not car._lcT and end_d > 6.0 and not car._dwell and (not VQ30 or car.v > 0.5):
                nl = car.lane + (1 if tlw > car.lane else -1)
                lw_diff = self._lane_offset_val(e, car.dir, car.lane + 1) - self._lane_offset_val(e, car.dir, car.lane)
                room = _lc_room(car.v, lw_diff or 3.2) if VQ31 else 0.0
                if not VQ30:
                    clear = True
                elif VQ31:
                    clear = end_d - m_end > room and self._free_ahead(car, e, nl, True) > room and (car._leadQ >= 3.0 or car._gapQ > room)
                else:
                    clear = self._free_ahead(car, e, nl) > 10.0
                if clear:
                    for o in e.cars:
                        if o is car or o.dir != car.dir:
                            continue
                        olf = o.laneF if o.laneF is not None else o.lane
                        if o.lane != nl and not (VT29 and abs(olf - nl) < 0.6):
                            continue
                        if abs(o.d - car.d) < (self._lc_need(o, car, 11.0) if VC36 else 11.0):
                            clear = False
                            break
                if clear:
                    car.lane = nl
                    car._lcT = 1.2
                elif end_d < 16.0 and not bl_out:
                    car.v = min(car.v, 2.5)

            v0 = e.speed * (0.85 + ((car.idx * 37) % 10) / 40.0)
            if VT27 and car.next and car.next["turn"] != "straight":
                v_turn = 3.2 if car.next["turn"] == "uturn" else 6.0
                d_m = max(0.0, end_d - max(0.0, m_end))
                v0 = min(v0, math.sqrt(v_turn * v_turn + 4.4 * d_m))

            gap = 1e9
            lead_v = v0
            lead_c: _Car | None = None
            my_lf = car.laneF if (VT28 and car.laneF is not None) else float(car.lane)
            lw_e = (abs(self._lane_offset_val(e, car.dir, my_lf + 1.0) - self._lane_offset_val(e, car.dir, my_lf)) or 3.0) if VT29 else 0.0
            my_w = self._lat_half(car) if VT29 else 0.0
            for o in e.cars:
                if o is car or o.dir != car.dir:
                    continue
                if o.lane != car.lane:
                    if not VT28:
                        continue
                    dl = abs((o.laneF if o.laneF is not None else o.lane) - my_lf)
                    if (dl * lw_e > my_w + self._lat_half(o) + 0.25) if VT29 else (dl >= 0.62):
                        continue
                g = (o.d - car.d) * car.dir - self._follow_gap(o, car)
                ah_c = (o.d - car.d) * car.dir
                if (g > -2.0 or (VC36 and (ah_c > 0.3 or (ah_c > -0.3 and self._vc_first(o, car))))) and g < gap:
                    gap = max(0.05, g)
                    lead_v = o.v
                    lead_c = o

            if end_d < 40.0:
                for oc in self._turnCars:
                    if not oc.turn or oc.turnFrom is not e or oc.turnFromDir != car.dir or oc.turnFromLane != car.lane:
                        continue
                    g = (end_d - m_end) + oc.turn["s"] - self._follow_gap(oc, car)
                    if (g > -2.0 or VC36) and g < gap:
                        gap = max(0.05, g)
                        lead_v = oc.v
                        lead_c = oc

            if car.next and end_d < 30.0:
                ne = car.next["ne"]
                ndir = car.next["o"]["dir"]
                entry0 = 0.0 if ndir > 0 else ne.len
                for oc in ne.cars:
                    if oc.dir != ndir:
                        continue
                    g2 = (oc.d - entry0) * ndir
                    if g2 < -1.0:
                        continue
                    g = end_d + g2 - self._follow_gap(oc, car)
                    if -2.0 < g < gap:
                        gap = max(0.05, g)
                        lead_v = oc.v
                        lead_c = oc

            if VC36 and OV32 and end_d - max(0.0, m_end) < 30.0 and abs((car.laneF if car.laneF is not None else car.lane) - car.lane) < 0.15:
                car._vcBy = None
                g_b = self._ov_sweep_edge(car, e, end_d, m_end)
                if g_b < gap:
                    gap = max(0.05, g_b)
                    lead_v = 0.0
                    lead_c = car._vcBy
            car._leadCar = lead_c

            if car.route and e.c125:
                kl = lanes_dir_now - 1
                dp_a = self._dp_ahead(car, e, kl) if (BL34 and kl > 0 and not car.turn) else None
                if not dp_a:
                    if car.lane != kl and not car.turn and (not BL34 or self._side_clear(car, e, kl)):
                        car.lane = kl
                elif car.lane == kl and not car._lcT and car.v > 0.5 and not (car._dwell > 0.0):
                    lw_d = self._lane_offset_val(e, car.dir, kl) - self._lane_offset_val(e, car.dir, kl - 1)
                    room = _lc_room(car.v, lw_d or 3.2) if VQ31 else 0.0
                    if dp_a["g"] > room and end_d - m_end > room + 2.0 and self._free_ahead(car, e, kl - 1, True) > room + 2.0 and self._side_clear(car, e, kl - 1):
                        car.lane = kl - 1
                        car._lcT = 1.2
            elif lanes_dir_now > 1 and not car._lcT and (
                (gap < 14.0 and lead_v < car.v * 0.65 and car.v > 2.0)
                or (
                    BL34 and gap < BL_LOOK and car.v > 0.5 and lead_c is not None and lead_c.e is e
                    and not lead_c.turn and lead_c.lane == car.lane and (lead_c._parkT > 0.0 or lead_c._dwell > 0.0) and lead_c.v < 0.3
                )
            ):
                bl_k = BL34 and not car.route and car.kind != "bus" and self._bus_lane(e, car.dir)
                for dl in (1, -1):
                    nl = car.lane + dl
                    if nl < 0 or nl >= lanes_dir_now or (bl_k and nl == lanes_dir_now - 1):
                        continue
                    lw_d = self._lane_offset_val(e, car.dir, car.lane + 1) - self._lane_offset_val(e, car.dir, car.lane)
                    room = _lc_room(car.v, lw_d or 3.2) if VQ31 else 0.0
                    if not VQ30:
                        clear = True
                    elif VQ31:
                        clear = end_d - m_end > room + 2.0 and self._free_ahead(car, e, nl, True) > room + 2.0 and (lead_v > 1.0 or gap > room)
                    else:
                        clear = self._free_ahead(car, e, nl) > 14.0
                    if clear:
                        for o in e.cars:
                            if o is car or o.dir != car.dir:
                                continue
                            olf = o.laneF if o.laneF is not None else o.lane
                            if o.lane != nl and not (VT29 and abs(olf - nl) < 0.6):
                                continue
                            if abs(o.d - car.d) < (self._lc_need(o, car, 13.0) if VC36 else 13.0):
                                clear = False
                                break
                    if clear:
                        car.lane = nl
                        car._lcT = 1.2
                        break

            if car._lcT:
                car._lcT = max(0.0, car._lcT - dt)

            if car.kind == "bus":
                if car._busT is None:
                    car._busT = 12.0 + rng() * 25.0
                car._busT -= dt
                if car._busT <= 0.0 and not car._dwell and end_d > 25.0 and car.lane == lanes_dir_now - 1:
                    car._dwell = 7.0 + rng() * 4.0
                    car._busT = 28.0 + rng() * 30.0
                if car._dwell:
                    car._dwell = max(0.0, car._dwell - dt)
                    if car._dwell > 0.0:
                        gap = min(gap, 0.1)
                        lead_v = 0.0

            if car.route and ((e.stops) or car._dwell > 0.0):
                if car._dwell > 0.0:
                    car._dwell = max(0.0, car._dwell - dt)
                    if car._dwell <= 0.0:
                        car._served = car._stopAt
                    else:
                        gap = min(gap, 0.1)
                        lead_v = 0.0
                elif e.stops:
                    hl_b = self._vlen(car.kind) * 0.5
                    best_st = None
                    best_a = 1e9
                    for st in e.stops:
                        if st["dir"] != car.dir or st is car._served or car.route not in st["routes"]:
                            continue
                        if "snap" not in st:
                            st["snap"] = None
                            bd = 40.0
                            for bx, bz in BUSSIGNS:
                                p = self._proj_edge(e, bx, bz)
                                if p and 6.0 <= p["lat"] <= 16.0 and p["side"] == st["dir"] and abs(p["d"] - st["d"]) < bd:
                                    bd = abs(p["d"] - st["d"])
                                    st["snap"] = p["d"]
                            if st["snap"] is not None:
                                st["d"] = st["snap"]
                        a = (st["d"] - car.dir * hl_b - car.d) * car.dir
                        if -1.5 < a < best_a:
                            best_a = a
                            best_st = st
                    if best_st is not None and best_a < 70.0:
                        if best_a < 1.2 and car.v < 0.5:
                            car._stopAt = best_st
                            car._dwell = (9.0 + rng() * 12.0) if car.route == "M60" else (14.0 + rng() * 22.0)
                            gap = min(gap, 0.1)
                            lead_v = 0.0
                        elif best_a + IDM_S0 - 0.3 < gap:
                            gap = max(0.05, best_a + IDM_S0 - 0.3)
                            lead_v = 0.0

            if car._parkT:
                car._parkT = max(0.0, car._parkT - dt)
                if car._parkT > 0.0:
                    gap = min(gap, 0.1)
                    lead_v = 0.0

            st_sig = self.state_for(node_key, s.dirx * car.dir, s.dirz * car.dir)
            brake_dist = (car.v * car.v) / (2.0 * IDM_B)
            hold = st_sig == "R" or (st_sig == "A" and end_d - stop_d > brake_dist * 0.7)
            why = "signal" if hold else ""
            if not hold and m_end > 0.0 and end_d < stop_d + max(7.0, brake_dist):
                hold = self._must_yield(car, node_key, s, st_sig)
                if hold:
                    why = "yield"
            if e.len < 26.0 and m_end > 0.0:
                hold = False
                why = ""
            if not hold and car.next and m_end > 0.0 and stop_d + 8.0 > end_d > m_end + 0.7 and self._box_blocked(car, e, node_key, car.next):
                hold = True
                why = "box body" if car._bxBy else "box rule"
                if end_d < stop_d:
                    car.v = 0.0
            if VT29 and not hold and car.next and m_end > 0.0 and e.len >= 26.0 and end_d > stop_d and end_d - stop_d < 30.0 and end_d - stop_d > brake_dist * 0.6 and self._exit_full(car, car.next):
                hold = True
                why = "exit full"
            if not hold and car.next and car.next["ne"].len < 26.0:
                ne2 = car.next["ne"]
                nd2 = car.next["o"]["dir"]
                hd = self.dir_at(ne2, (ne2.len - 0.5) if nd2 > 0 else 0.5, nd2)
                onto = DL27 and abs(s.dirx * car.dir * hd[1] - s.dirz * car.dir * hd[0]) > 0.5
                if not onto and self.state_for(ne2.b if nd2 > 0 else ne2.a, hd[0], hd[1]) == "R":
                    hold = True
                    why = "link red"
            if hold and end_d - stop_d < gap:
                gap = max(0.1, end_d - stop_d)
                lead_v = 0.0
            pg = self._ped_gap(car)
            if pg < gap:
                gap = max(0.05, pg)
                lead_v = 0.0
                why = "walker"
            car._why = why or ("queue" if (gap < 1e8 and lead_v < 0.5) else "")
            car._gapQ = gap
            car._leadQ = lead_v
            dv = car.v - lead_v
            s_star = IDM_S0 + max(0.0, car.v * IDM_T + (car.v * dv) / (2.0 * math.sqrt(IDM_A * IDM_B)))
            acc = IDM_A * (1.0 - (car.v / max(1.0, v0)) ** IDM_DELTA - ((s_star / max(0.5, gap)) ** 2 if gap < 1e8 else 0.0))
            car.v = max(0.0, car.v + acc * dt)
            d_s, lf_s, lfv_s = car.d, car.laneF, car._lfv
            car.d += car.v * dt * car.dir
            if car._tail > 0.0:
                car._tail -= car.v * dt

            if end_d <= (m_end + 0.6 if m_end > 0.0 else 0.12) or car.d >= e.len - 0.05 or car.d <= 0.05:
                if car.next and car.next["ne"].id in self.edges:
                    pick = car.next
                else:
                    ex = self.dir_at(e, (e.len - 0.5) if car.dir > 0 else 0.5, car.dir)
                    pick = self._pick_next(car, node_key, ex[0], ex[1])
                if TW27 and pick and car._badNe is not None and pick["ne"].id == car._badNe:
                    ex_b = self.dir_at(e, (e.len - 0.5) if car.dir > 0 else 0.5, car.dir)
                    for _ in range(4):
                        if not (pick and pick["ne"].id == car._badNe):
                            break
                        pick = self._pick_next(car, node_key, ex_b[0], ex_b[1]) or pick
                if pick and car.turnLaneWant >= 0 and car.lane != car.turnLaneWant and abs(self._turn_cross(car, e, pick)) > 0.4:
                    ex_h = self.dir_at(e, (e.len - 0.5) if car.dir > 0 else 0.5, car.dir)
                    alt = self._pick_next(car, node_key, ex_h[0], ex_h[1], True)
                    if not alt and VQ31:
                        ln_h = e.lanes if e.oneway != 0 else max(1, e.lanes // 2)
                        alt = self._pick_next(car, node_key, ex_h[0], ex_h[1], False, lambda t_s, ln_c=car.lane, ln_m=ln_h: (t_s == "left" and ln_c == 0) or (t_s == "right" and ln_c == ln_m - 1))
                    if alt:
                        pick = alt
                my_cr = self._turn_cross(car, e, pick) if pick else 0.0
                if pick and m_end > 0.0 and self._box_blocked(car, e, node_key, pick):
                    car.d = max(0.1, e.len - m_end - 0.58) if car.dir > 0 else min(e.len - 0.1, m_end + 0.58)
                    car.v = 0.0
                    car._why = "mouth body" if car._bxBy else "mouth rule"
                    s_h = self.sample_edge(e, car.d)
                    off_h = self._lane_offset(e, car)
                    self._place_car(car, s_h.x - s_h.dirz * car.dir * off_h, s_h.y + (0.03 if NO_DATUM else 0.002), s_h.z + s_h.dirx * car.dir * off_h, math.atan2(s_h.dirx * car.dir, s_h.dirz * car.dir), dt)
                    continue
                car.next = None
                car._bxPass = None
                car._ruleF = None
                if PY25:
                    car.turnLaneWant = -1
                e.cars.discard(car)
                if not pick:
                    if e.oneway == 0:
                        self._u_turn(car, e, m_end)
                    else:
                        car.dead = True
                        car.v = 0.0
                        e.cars.add(car)
                        car.d = max(0.1, min(e.len - 0.1, car.d))
                    continue

                exit_d = max(0.2, min(e.len - 0.2, car.d if TW27 else ((e.len - m_end) if car.dir > 0 else m_end)))
                exit_pos = self.sample_edge(e, exit_d)
                hA = (exit_pos.dirx * car.dir, exit_pos.dirz * car.dir)
                ex_off = self._lane_offset(e, car)
                ex_lane = car.lane
                dir0 = car.dir
                p0 = (exit_pos.x - exit_pos.dirz * car.dir * ex_off, exit_pos.y, exit_pos.z + exit_pos.dirx * car.dir * ex_off)
                ne = pick["ne"]
                nd = pick["o"]["dir"]
                m_next = ne.mouthA if nd > 0 else ne.mouthB
                entry_d = min(m_next + 1.0, ne.len * 0.5) if nd > 0 else max(ne.len - m_next - 1.0, ne.len * 0.5)
                en = self.sample_edge(ne, entry_d)
                car.e = ne
                car.dir = nd
                lanes_dir = ne.lanes if ne.oneway != 0 else max(1, ne.lanes // 2)
                car.lane = min(car.lane, max(0, lanes_dir - 1))
                lf0, lfv0 = car.laneF, car._lfv
                if TW26 and car.laneF is not None:
                    car.laneF = min(car.laneF, float(max(0, lanes_dir - 1)))
                    car._lfv = 0.0
                car.d = entry_d
                ne.cars.add(car)
                en_off = self._lane_offset(ne, car)
                p2 = (en.x - en.dirz * nd * en_off, en.y, en.z + en.dirx * nd * en_off)
                hB = (en.dirx * nd, en.dirz * nd)
                chord = math.hypot(p2[0] - p0[0], p2[2] - p0[2])
                bend = abs(hA[0] * hB[1] - hA[1] * hB[0])
                if chord > 60.0:
                    ne.cars.discard(car)
                    car.dead = True
                    car.v = 0.0
                    e.cars.add(car)
                    car.e = e
                    car.d = max(0.1, min(e.len - 0.1, exit_d))
                    if VF36:
                        car.dir = dir0
                        car.lane = ex_lane
                        car.laneF = lf0
                        car._lfv = lfv0
                    continue
                if chord > 2.0:
                    def mk(k_val: float, q0=p0, q2=p2) -> dict:
                        return {
                            "p0": q0,
                            "c1": (q0[0] + hA[0] * k_val, q0[1], q0[2] + hA[1] * k_val),
                            "c2": (q2[0] - hB[0] * k_val, q2[1], q2[2] - hB[1] * k_val),
                            "p2": q2,
                        }

                    def sw_fn(o_v: float) -> float:
                        return o_v - (1.0 if o_v > 0.0 else (-1.0 if o_v < 0.0 else 0.0)) * min(1.2, abs(o_v))

                    p0w = (exit_pos.x - exit_pos.dirz * dir0 * sw_fn(ex_off), exit_pos.y, exit_pos.z + exit_pos.dirx * dir0 * sw_fn(ex_off))
                    p2w = (en.x - en.dirz * nd * sw_fn(en_off), en.y, en.z + en.dirx * nd * sw_fn(en_off))
                    inner = 1.0 if (hA[0] * hB[1] - hA[1] * hB[0]) > 0.0 else -1.0
                    surf_info_at = getattr(self.streamer, "surface_info_at", None)

                    def off_road(Tc: dict) -> bool:
                        if not surf_info_at:
                            return False
                        tp0, tc1, tc2, tp2 = Tc["p0"], Tc["c1"], Tc["c2"], Tc["p2"]
                        for tt in (0.12, 0.28, 0.42, 0.56, 0.7, 0.86):
                            u = 1.0 - tt
                            a0, a1, a2, a3 = u * u * u, 3.0 * u * u * tt, 3.0 * u * tt * tt, tt * tt * tt
                            bx = a0 * tp0[0] + a1 * tc1[0] + a2 * tc2[0] + a3 * tp2[0]
                            bz = a0 * tp0[2] + a1 * tc1[2] + a2 * tc2[2] + a3 * tp2[2]
                            tx = 3.0 * u * u * (tc1[0] - tp0[0]) + 6.0 * u * tt * (tc2[0] - tc1[0]) + 3.0 * tt * tt * (tp2[0] - tc2[0])
                            tz = 3.0 * u * u * (tc1[2] - tp0[2]) + 6.0 * u * tt * (tc2[2] - tc1[2]) + 3.0 * tt * tt * (tp2[2] - tc2[2])
                            L_t = math.hypot(tx, tz) or 1.0
                            tx /= L_t
                            tz /= L_t
                            info = surf_info_at(bx + inner * -tz * 1.1, bz + inner * tx * 1.1, 0.6)
                            if info and not info["road"]:
                                return True
                        return False

                    T = mk(0.36 * chord)
                    if off_road(T):
                        best_t = None
                        for kf in (0.5, 0.64, 0.8):
                            Tk = mk(kf * chord)
                            if not off_road(Tk):
                                best_t = Tk
                                break
                        def mk_w(k_v: float) -> dict:
                            T0 = mk(k_v)
                            s0x, s0z = (p0w[0] - p0[0]) * 1.33, (p0w[2] - p0[2]) * 1.33
                            s2x, s2z = (p2w[0] - p2[0]) * 1.33, (p2w[2] - p2[2]) * 1.33
                            T0["c1"] = (T0["c1"][0] + s0x, T0["c1"][1], T0["c1"][2] + s0z)
                            T0["c2"] = (T0["c2"][0] + s2x, T0["c2"][1], T0["c2"][2] + s2z)
                            return T0
                        if best_t is None:
                            for kf in (0.36, 0.5, 0.64):
                                Tk = mk_w(kf * chord) if TW26 else mk(kf * chord, p0w, p2w)
                                if not off_road(Tk):
                                    best_t = Tk
                                    break
                        T = best_t if best_t is not None else (mk_w(0.5 * chord) if TW26 else mk(0.5 * chord, p0w, p2w))

                    if VT29:
                        r0 = self._turn_lut(dict(T)).get("rMin", 1e9)
                        if r0 < 3.0:
                            det = hA[0] * hB[1] - hA[1] * hB[0]
                            bx_d, bz_d = p2[0] - p0[0], p2[2] - p0[2]
                            tA = (bx_d * hB[1] - bz_d * hB[0]) / det if abs(det) > 0.05 else -1.0
                            uB = (hA[0] * bz_d - hA[1] * bx_d) / det if abs(det) > 0.05 else -1.0
                            mk_a = lambda k0, k2: {
                                "p0": p0,
                                "c1": (p0[0] + hA[0] * k0, p0[1], p0[2] + hA[1] * k0),
                                "c2": (p2[0] - hB[0] * k2, p2[1], p2[2] - hB[1] * k2),
                                "p2": p2,
                            }
                            for kf in (0.22, 0.28, 0.36, 0.45, 0.55):
                                kv = kf * chord
                                cands = [mk_a(kv, kv)]
                                if tA > 0.3 and uB > 0.3:
                                    cands.append(mk_a(min(kv, 0.85 * tA), min(kv, 0.85 * uB)))
                                for C in cands:
                                    r_c = self._turn_lut(dict(C)).get("rMin", 1e9)
                                    if r_c > r0 + 0.2 and not off_road(C):
                                        T = C
                                        r0 = r_c

                        hl_k = self.car_half(car.kind)[1]
                        if VT30 and (BIGV_RE.match(car.kind) or (TN38 and hl_k > 2.75)):
                            if not car._lr:
                                car._lr = max(1.25, min(3.4, 0.56 * hl_k))
                            want = 2.84 * car._lr
                            if r0 < want:
                                inn = 1.0 if (hA[0] * hB[1] - hA[1] * hB[0]) > 0.0 else -1.0
                                hw_b = self.car_half(car.kind)[0] + 0.1
                                n0 = (-hA[1] * inn, hA[0] * inn)
                                n2 = (-hB[1] * inn, hB[0] * inn)
                                mk_s = lambda k0, k2, sw: {
                                    "p0": p0,
                                    "c1": (p0[0] + hA[0] * k0 - n0[0] * sw, p0[1], p0[2] + hA[1] * k0 - n0[1] * sw),
                                    "c2": (p2[0] - hB[0] * k2 - n2[0] * sw, p2[1], p2[2] - hB[1] * k2 - n2[1] * sw),
                                    "p2": p2,
                                }
                                def off_body(C: dict) -> bool:
                                    if not surf_info_at:
                                        return False
                                    cp0, cc1, cc2, cp2 = C["p0"], C["c1"], C["c2"], C["p2"]
                                    for tt in (0.08, 0.2, 0.32, 0.44, 0.56, 0.68, 0.8, 0.92):
                                        u = 1.0 - tt
                                        a0, a1, a2, a3 = u * u * u, 3.0 * u * u * tt, 3.0 * u * tt * tt, tt * tt * tt
                                        bx = a0 * cp0[0] + a1 * cc1[0] + a2 * cc2[0] + a3 * cp2[0]
                                        bz = a0 * cp0[2] + a1 * cc1[2] + a2 * cc2[2] + a3 * cp2[2]
                                        tx = 3.0 * u * u * (cc1[0] - cp0[0]) + 6.0 * u * tt * (cc2[0] - cc1[0]) + 3.0 * tt * tt * (cp2[0] - cc2[0])
                                        tz = 3.0 * u * u * (cc1[2] - cp0[2]) + 6.0 * u * tt * (cc2[2] - cc1[2]) + 3.0 * tt * tt * (cp2[2] - cc2[2])
                                        L_t = math.hypot(tx, tz) or 1.0
                                        tx /= L_t
                                        tz /= L_t
                                        for sd in (hw_b, -hw_b):
                                            info = surf_info_at(bx - tz * sd, bz + tx * sd, 0.6)
                                            if info and not info["road"]:
                                                return True
                                    return False

                                len0 = self._turn_lut(dict(T))["len"]
                                cands = []
                                fs = (0.1, 0.2, 0.3, 0.45, 0.55, 0.7, 0.85, 1.0)
                                for f0 in fs:
                                    for f2 in fs:
                                        for sw in (0, 1, 2):
                                            C = mk_s(f0 * chord, f2 * chord, sw)
                                            L_c = self._turn_lut(dict(C))
                                            r_v = L_c.get("rMin", 1e9)
                                            if r_v > r0 + 0.2:
                                                cands.append((min(r_v, want) - 0.02 * max(0.0, L_c["len"] - len0), r_v, C))
                                cands.sort(key=lambda x: -x[0])
                                for _, r_v, C in cands[:16]:
                                    if not off_body(C):
                                        T = C
                                        r0 = r_v
                                        break
                        if r0 < 1.2 and car._hookN < 3:
                            car._hookN += 1
                            ne.cars.discard(car)
                            car.e, car.dir, car.lane, car.laneF, car._lfv, car.d = e, dir0, ex_lane, lf0, lfv0, exit_d
                            e.cars.add(car)
                            car._badNe = ne.id
                            car.next = None
                            car.v = min(car.v, 2.0)
                            continue
                        car._hookN = 0

                    if TN38 and surf_info_at:
                        F = self._tn_fit(car, T, p0, p2, hA, hB, chord, f"{e.id}:{dir0}:{ex_lane}>{ne.id}:{car.dir}")
                        if not F:
                            ne.cars.discard(car)
                            car.e, car.dir, car.lane, car.laneF, car._lfv, car.d = e, dir0, ex_lane, lf0, lfv0, exit_d
                            e.cars.add(car)
                            car._badNe = ne.id
                            car.next = None
                            car.v = min(car.v, 2.0)
                            self.tnRefused += 1
                            continue
                        T = F

                    if TW27 and self._turn_cusp(T):
                        ne.cars.discard(car)
                        car.e, car.dir, car.lane, car.laneF, car._lfv, car.d = e, dir0, ex_lane, lf0, lfv0, exit_d
                        e.cars.add(car)
                        if e.oneway == 0:
                            self._u_turn(car, e, m_end)
                            continue
                        car._badNe = ne.id
                        car.next = None
                        car.v = min(car.v, 2.0)
                        continue

                    car._badNe = None
                    car.turn = {**T, "len": chord * (1.0 + bend * 0.3), "s": 0.0, "vCap": 6.0 if bend > 0.4 else 12.0}
                    if TW26:
                        self._turn_lut(car.turn)
                    car.turnNode = self.junction.get(node_key) or node_key
                    car.turnLane = car.lane
                    car.turnHead = [hA[0], hA[1]]
                    car.turnCr = my_cr
                    car.turnFrom = e
                    car.turnFromDir = dir0
                    car.turnFromLane = ex_lane
                    if TW27:
                        self._place_car(car, p0[0], p0[1], p0[2], math.atan2(hA[0], hA[1]), dt)
                elif TW27 and chord > 0.05:
                    lerp3 = lambda f: (p0[0] + (p2[0] - p0[0]) * f, p0[1] + (p2[1] - p0[1]) * f, p0[2] + (p2[2] - p0[2]) * f)
                    car.turn = {"p0": p0, "c1": lerp3(1.0 / 3.0), "c2": lerp3(2.0 / 3.0), "p2": p2, "len": chord, "s": 0.0, "vCap": 12.0}
                    self._turn_lut(car.turn)
                    car.turnNode = self.junction.get(node_key) or node_key
                    car.turnLane = car.lane
                    car.turnHead = [hA[0], hA[1]]
                    car.turnCr = my_cr
                    car.turnFrom = e
                    car.turnFromDir = dir0
                    car.turnFromLane = ex_lane
                    self._place_car(car, p0[0], p0[1], p0[2], math.atan2(hA[0], hA[1]), dt)
                continue

            cum_e = e.cum
            if len(cum_e) == 2 or (car.d >= 1.7 and car.d <= e.len - 1.7 and any(cum_e[k - 1] <= car.d - 1.7 and car.d + 1.7 <= cum_e[k] for k in range(1, len(cum_e)))):
                hx = s.dirx * car.dir
                hz = s.dirz * car.dir
                yaw_t = math.atan2(hx, hz)
            else:
                sA = self.sample_edge(e, car.d - 1.7)
                sB = self.sample_edge(e, car.d + 1.7)
                hx = (sB.x - sA.x) * car.dir
                hz = (sB.z - sA.z) * car.dir
                hl_v = math.hypot(hx, hz) or 1.0
                hx /= hl_v
                hz /= hl_v
                yaw_t = math.atan2(hx, hz)
            car._hdg = yaw_t
            if TW26 and car.laneF is not None:
                gap_l = car.lane - car.laneF
                if abs(gap_l) < 0.002 and abs(car._lfv) < 0.002:
                    car.laneF = float(car.lane)
                    car._lfv = 0.0
                else:
                    car._lfv += (1.6 * gap_l - 2.53 * car._lfv) * dt
                    lw = self._lane_offset_val(e, car.dir, car.laneF + 1.0) - self._lane_offset_val(e, car.dir, car.laneF)
                    if VT28:
                        tan_a = _lc_tan(car.v) if VQ31 else 0.1405
                        if VQ30 and abs(gap_l) > 0.01 and car._leadQ < 3.0:
                            d_av = max(0.0, car._gapQ - IDM_S0)
                            need = (abs(gap_l) * abs(lw)) / max(0.5, d_av - (8.0 if VQ31 else 5.0))
                            if need <= (0.268 if VQ31 else 0.2493):
                                tan_a = max(tan_a, need)
                            else:
                                tan_a *= max(0.0, min(1.0, (d_av - (6.0 if VQ31 else 3.0)) / 6.0))
                        cap_v = (max(0.0, car.v) * tan_a) / max(0.5, abs(lw))
                        if car._lfv > cap_v:
                            car._lfv = cap_v
                        elif car._lfv < -cap_v:
                            car._lfv = -cap_v
                    car.laneF += car._lfv * dt
                    lat = car._lfv * lw
                    fw = max(car.v, 0.05 if VT28 else 1.5)
                    yaw_t = math.atan2(hx * fw - hz * lat, hz * fw + hx * lat)
            off = self._lane_offset(e, car)
            px_c = s.x - hz * off
            pz_c = s.z + hx * off
            if VN36 and dt > 0.0 and car._pose and self._vn_blocked(car, px_c, pz_c, yaw_t, dt):
                car.d = d_s
                car.laneF = lf_s
                car._lfv = lfv_s
                car.v = 0.0
                q = car._pose
                self._place_car(car, q[0], q[1], q[2], q[3], dt)
                continue
            self._place_car(car, px_c, s.y + (0.03 if NO_DATUM else 0.002), pz_c, yaw_t, dt)

        if PY25:
            self._build_car_grid()
        if self.camera:
            self.lights.update(self.cars, self.camera)
        for p in self.pools.values():
            p.mb.instance_matrix.needs_update = True
            p.md.instance_matrix.needs_update = True
            for m in p.mx:
                m.instance_matrix.needs_update = True

    def _rebucket_parked(self, px: float, pz: float) -> None:
        self._parkDirty = False
        PG = self._vnPG = {}
        self._pbX, self._pbZ = px, pz
        R2 = 120.0 * 120.0
        for P in self.parked.values():
            P._n = P._f = P._t = 0
        if PK34:
            all_recs = []
            for recs in self.parkedRecs.values():
                for rec in recs:
                    rec._d2 = (rec.x - px) ** 2 + (rec.z - pz) ** 2
                    all_recs.append(rec)
            all_recs.sort(key=lambda r: r._d2)
            lists = (all_recs,)
        else:
            lists = self.parkedRecs.values()
        c = self._c
        for recs in lists:
            for rec in recs:
                P = self.parked.get(rec.kind)
                if not P or P._t >= P.cap:
                    continue
                d2 = rec._d2 if PK34 else ((rec.x - px) ** 2 + (rec.z - pz) ** 2)
                if VC36 and d2 < 160000.0:
                    if rec._vcHit:
                        continue
                    if rec._vcV != self._edgeVer:
                        rec._vc = self._park_intrudes(rec)
                        rec._vcV = self._edgeVer
                    if rec._vc:
                        continue
                    if VN36 and d2 < 62500.0:
                        k = math.floor(rec.x / 16.0) * 100003 + math.floor(rec.z / 16.0)
                        PG.setdefault(k, []).append(rec)
                if P.shell is None or d2 < R2:
                    i = P._n
                    P._n += 1
                    P.mb.set_matrix_raw(i, rec.m)
                    P.md.set_matrix_raw(i, rec.m)
                    for m in P.mx:
                        m.set_matrix_raw(i, rec.m)
                    c.set(rec.color)
                    P.mb.set_color_at(i, c)
                else:
                    i = P._f
                    P._f += 1
                    P.shell.set_matrix_raw(i, rec.m)
                    c.set(rec.color).multiply_scalar(0.82)
                    P.shell.set_color_at(i, c)
                P._t += 1
        for P in self.parked.values():
            P.n = P._n
            P.mb.count = P.md.count = P._n
            P.mb.instance_matrix.needs_update = P.md.instance_matrix.needs_update = True
            for m in P.mx:
                m.count = P._n
                m.instance_matrix.needs_update = True
            P.mb.instance_color.needs_update = True
            if P.shell is not None:
                P.shell.count = P._f
                P.shell.instance_matrix.needs_update = True
                P.shell.instance_color.needs_update = True

    def _turn_cross(self, car: _Car, e: _Edge, pick: dict) -> float:
        hx0 = self.dir_at(e, (e.len - 0.5) if car.dir > 0 else 0.5, car.dir)
        ne_p = pick["ne"]
        nd_p = pick["o"]["dir"]
        m_np = ne_p.mouthA if nd_p > 0 else ne_p.mouthB
        h_bp = self.dir_at(ne_p, min(m_np + 1.0, ne_p.len * 0.5) if nd_p > 0 else max(ne_p.len - m_np - 1.0, ne_p.len * 0.5), nd_p)
        return hx0[0] * h_bp[1] - hx0[1] * h_bp[0]

    def _box_blocked(self, car: _Car, e: _Edge, node_key: str, pick: dict) -> bool:
        clear_box = OV32 and ((this_f := self._frame) - (car._ovBlk or -999) <= 2 or (car._ruleF is not None and this_f - car._ruleF > 300))
        prev_bx = car._bxBy
        car._bxBy = None
        car._bxRule = ""
        hx0 = self.dir_at(e, (e.len - 0.5) if car.dir > 0 else 0.5, car.dir)
        ne_p = pick["ne"]
        nd_p = pick["o"]["dir"]
        m_np = ne_p.mouthA if nd_p > 0 else ne_p.mouthB
        h_bp = self.dir_at(ne_p, min(m_np + 1.0, ne_p.len * 0.5) if nd_p > 0 else max(ne_p.len - m_np - 1.0, ne_p.len * 0.5), nd_p)
        my_cr = hx0[0] * h_bp[1] - hx0[1] * h_bp[0]
        lanes_p = ne_p.lanes if ne_p.oneway != 0 else max(1, ne_p.lanes // 2)
        lane_p = min(car.lane, max(0, lanes_p - 1))
        jg = self.junction.get(node_key) or node_key
        BP = None
        for oc in self._turnCars:
            if oc is car or (oc.turnNode is not jg and oc.turnNode != jg):
                continue
            tail = BX27 and not oc.turn and oc._tail > 0.0
            if not oc.turn and not tail:
                continue
            assert oc.turnHead is not None
            cross = abs(hx0[0] * oc.turnHead[1] - hx0[1] * oc.turnHead[0])
            if BX27 and cross > 0.5:
                if BP is None:
                    BP = self._box_path(car, e, ne_p, nd_p, lane_p)
                if self._body_on_path(BP, car, oc) and self._bx_hold(car, oc, prev_bx):
                    return True
            if tail or clear_box or oc.turn is None:
                continue
            if oc.e is ne_p and oc.turnLane == lane_p:
                car._bxRule = "a"
                if car._ruleF is None:
                    car._ruleF = self._frame
                return True
            if oc.turn["s"] >= oc.turn["len"] - 4.0:
                continue
            dot = hx0[0] * oc.turnHead[0] + hx0[1] * oc.turnHead[1]
            if cross > 0.5 and (oc.turn["s"] < oc.turn["len"] * 0.6 or oc.e is ne_p):
                car._bxRule = "b"
                if car._ruleF is None:
                    car._ruleF = self._frame
                return True
            if my_cr < -0.4 and dot < -0.5:
                car._bxRule = "c box"
                if car._ruleF is None:
                    car._ruleF = self._frame
                return True
            if dot < -0.5 and oc.turnCr < -0.4 and my_cr > -0.4:
                car._bxRule = "d"
                if car._ruleF is None:
                    car._ruleF = self._frame
                return True
        if OV32:
            if BP is None:
                BP = self._box_path(car, e, ne_p, nd_p, lane_p)
            q0 = car._pose
            if q0:
                for oc in self._ov_near(q0[0], q0[2], 45.0):
                    if oc is car or oc.v > 1.0 or (oc.e is e and not oc.turn):
                        continue
                    if self._body_on_path(BP, car, oc) and self._bx_hold(car, oc, prev_bx):
                        return True
        if my_cr < -0.4 and not clear_box:
            for oc in self._appCars:
                if oc is car or oc.turn or not oc.e:
                    continue
                oe = oc.e
                o_key = oe.b if oc.dir > 0 else oe.a
                if o_key != node_key and (self.junction.get(o_key) or o_key) != jg:
                    continue
                end_o = (oe.len - oc.d) if oc.dir > 0 else oc.d
                if end_o > 28.0 or oc.v <= 1.0:
                    continue
                ho = self.dir_at(oe, (oe.len - 0.5) if oc.dir > 0 else 0.5, oc.dir)
                if hx0[0] * ho[0] + hx0[1] * ho[1] < -0.5:
                    car._bxRule = "c approach"
                    if car._ruleF is None:
                        car._ruleF = self._frame
                    return True
        entry0 = min(m_np + 1.0, ne_p.len * 0.5) if nd_p > 0 else max(ne_p.len - m_np - 1.0, ne_p.len * 0.5)
        for oc in ne_p.cars:
            if oc is car or oc.turn or oc.dir != nd_p or oc.lane != lane_p:
                continue
            behind = (entry0 - oc.d) * nd_p
            if -2.0 < behind < 6.0 + oc.v * 2.0:
                car._bxRule = "e"
                if car._ruleF is None:
                    car._ruleF = self._frame
                return True
        car._ruleF = None
        return False

    def _exit_full(self, car: _Car, pick: dict) -> bool:
        ne_p = pick["ne"]
        nd_p = pick["o"]["dir"]
        m_np = ne_p.mouthA if nd_p > 0 else ne_p.mouthB
        entry0 = min(m_np + 1.0, ne_p.len * 0.5) if nd_p > 0 else max(ne_p.len - m_np - 1.0, ne_p.len * 0.5)
        lanes_p = ne_p.lanes if ne_p.oneway != 0 else max(1, ne_p.lanes // 2)
        lane_p = min(car.lane, max(0, lanes_p - 1))
        need = 2.0 * self.car_half(car.kind)[1] + (car._lr or 1.5) + 2.0
        for oc in ne_p.cars:
            if oc is car or oc.turn or oc.dir != nd_p or oc.v > 2.5:
                continue
            olf = oc.laneF if oc.laneF is not None else oc.lane
            if abs(olf - lane_p) > 0.6:
                continue
            ahead = (oc.d - entry0) * nd_p - self.car_half(oc.kind)[1]
            if -2.0 < ahead < need:
                return True
        return False

    def _box_path(self, car: _Car, e: _Edge, ne_p: _Edge, nd_p: int, lane_p: int) -> list[float]:
        P: list[float] = []
        dir_s = car.dir
        m_e = e.mouthB if dir_s > 0 else e.mouthA
        exit_d = max(0.2, min(e.len - 0.2, (e.len - m_e) if dir_s > 0 else m_e))
        off_a = self._lane_offset(e, car)
        dd = car.d
        while (dd < exit_d) if dir_s > 0 else (dd > exit_d):
            q = self.sample_edge(e, dd)
            P.append(q.x - q.dirz * dir_s * off_a)
            P.append(q.z + q.dirx * dir_s * off_a)
            dd += dir_s * 1.5
        if self._bpVer != self._edgeVer:
            self._bpCache.clear()
            self._bpVer = self._edgeVer
        ckey = (e.id, dir_s, round(off_a, 2), ne_p.id, nd_p, lane_p)
        arc = self._bpCache.get(ckey)
        if arc is None:
            ex = self.sample_edge(e, exit_d)
            m_n = ne_p.mouthA if nd_p > 0 else ne_p.mouthB
            en = self.sample_edge(ne_p, min(m_n + 1.0, ne_p.len * 0.5) if nd_p > 0 else max(ne_p.len - m_n - 1.0, ne_p.len * 0.5))
            off_b = self._lane_offset_val(ne_p, nd_p, lane_p)
            ax, az = ex.dirx * dir_s, ex.dirz * dir_s
            bx, bz = en.dirx * nd_p, en.dirz * nd_p
            p0x, p0z = ex.x - az * off_a, ex.z + ax * off_a
            p2x, p2z = en.x - bz * off_b, en.z + bx * off_b
            ch = math.hypot(p2x - p0x, p2z - p0z)
            k = 0.36 * ch
            n = max(2, min(40, math.ceil(ch / 1.5)))
            c1x, c1z = p0x + ax * k, p0z + az * k
            c2x, c2z = p2x - bx * k, p2z - bz * k
            arc = []
            for i in range(n + 1):
                t = i / n
                u = 1.0 - t
                a0, a1, a2, a3 = u * u * u, 3.0 * u * u * t, 3.0 * u * t * t, t * t * t
                arc.append(a0 * p0x + a1 * c1x + a2 * c2x + a3 * p2x)
                arc.append(a0 * p0z + a1 * c1z + a2 * c2z + a3 * p2z)
            self._bpCache[ckey] = arc
        P.extend(arc)
        return P

    def _body_on_path(self, P: list[float], car: _Car, oc: _Car) -> bool:
        q = oc._pose
        if not q:
            return False
        hw_a = self.car_half(car.kind)[0] + 0.3
        h_b = self.car_half(oc.kind)
        fx, fz = math.sin(q[3]), math.cos(q[3])
        lx, ly = h_b[1] + hw_a, h_b[0] + hw_a
        qx, qz = q[0], q[2]
        for i in range(0, len(P), 2):
            dx = P[i] - qx
            dz = P[i + 1] - qz
            if abs(dx * fx + dz * fz) < lx and abs(dx * fz - dz * fx) < ly:
                return True
        return False

    def _must_yield(self, car: _Car, node_key: str, s: _EdgeSample, st: str) -> bool:
        n = self.nodes.get(node_key)
        if not n or not car.next:
            return False
        e = car.e
        ne = car.next["ne"]
        ndir = car.next["o"]["dir"]
        entry0 = 0.0 if ndir > 0 else ne.len
        m_next = ne.mouthA if ndir > 0 else ne.mouthB
        for oc in ne.cars:
            if oc.dir != ndir:
                continue
            g2 = (oc.d - entry0) * ndir
            if -0.5 < g2 < m_next + 6.5 and oc.v < 2.0:
                return True
        hx, hz = s.dirx * car.dir, s.dirz * car.dir
        en = self.dir_at(ne, min(2.0, ne.len - 0.5) if ndir > 0 else max(ne.len - 2.0, 0.5), ndir)
        dot = hx * en[0] + hz * en[1]
        cross_t = hx * en[1] - hz * en[0]
        left_turn = dot < 0.87 and cross_t < -0.15
        signalized = node_key in self.signals
        if signalized and not left_turn:
            return False
        for o in n["out"]:
            if o["id"] == e.id or o["id"] == ne.id:
                continue
            oe = self.edges.get(o["id"])
            if not oe:
                continue
            odir = o["dir"]
            for oc in oe.cars:
                if oc.dir != -odir or oc.v < 0.8 or oc.turn:
                    continue
                d_to_node = oc.d if odir > 0 else (oe.len - oc.d)
                if d_to_node > max(15.0, oc.v * 2.6):
                    continue
                oh = self.dir_at(oe, min(1.0, oe.len - 0.1) if odir > 0 else max(oe.len - 1.0, 0.1), -odir)
                oncoming = (hx * oh[0] + hz * oh[1]) < -0.7
                if left_turn and oncoming:
                    return True
                if not signalized and not oncoming:
                    if oe.width > e.width + 1.5:
                        return True
                    if abs(oe.width - e.width) <= 1.5 and (oh[0] * hz - oh[1] * hx) > 0.5:
                        return True
        return False

    def _u_turn(self, car: _Car, e: _Edge, m_end: float) -> None:
        exit_d = max(0.3, min(e.len - 0.3, (e.len - max(m_end, 1.5)) if car.dir > 0 else max(m_end, 1.5)))
        sP = self.sample_edge(e, exit_d)
        old_hx, old_hz = sP.dirx * car.dir, sP.dirz * car.dir
        off0 = self._lane_offset(e, car)
        p0 = (sP.x - sP.dirz * car.dir * off0, sP.y, sP.z + sP.dirx * car.dir * off0)
        car.dir = -car.dir
        car.d = exit_d
        off2 = self._lane_offset(e, car)
        p2 = (sP.x - sP.dirz * car.dir * off2, sP.y, sP.z + sP.dirx * car.dir * off2)
        p1 = ((p0[0] + p2[0]) * 0.5 + old_hx * 4.5, (p0[1] + p2[1]) * 0.5, (p0[2] + p2[2]) * 0.5 + old_hz * 4.5)
        e.cars.add(car)
        length = math.hypot(p2[0] - p0[0], p2[2] - p0[2]) + 7.0
        c1 = (p0[0] + (2.0 / 3.0) * (p1[0] - p0[0]), p0[1], p0[2] + (2.0 / 3.0) * (p1[2] - p0[2]))
        c2 = (p2[0] + (2.0 / 3.0) * (p1[0] - p2[0]), p2[1], p2[2] + (2.0 / 3.0) * (p1[2] - p2[2]))
        car.turn = {"p0": p0, "c1": c1, "c2": c2, "p2": p2, "len": length, "s": 0.0, "vCap": 3.2}
        if TW26:
            self._turn_lut(car.turn)
        if TN38 and getattr(self.streamer, "surface_info_at", None) and self._tn_sweep(car, car.turn, (-old_hx, -old_hz)):
            car.turn = None
            car.dir = -car.dir
            car.dead = True
            car.v = 0.0
            self.tnStood += 1

    def _turn_cusp(self, T: dict) -> bool:
        px = pz = tot = 0.0
        p0, c1, c2, p2 = T["p0"], T["c1"], T["c2"], T["p2"]
        for i in range(25):
            t = 0.02 + (0.96 * i) / 24.0
            u = 1.0 - t
            tx = 3.0 * u * u * (c1[0] - p0[0]) + 6.0 * u * t * (c2[0] - c1[0]) + 3.0 * t * t * (p2[0] - c2[0])
            tz = 3.0 * u * u * (c1[2] - p0[2]) + 6.0 * u * t * (c2[2] - c1[2]) + 3.0 * t * t * (p2[2] - c2[2])
            L = math.hypot(tx, tz)
            if L < 1e-6:
                return True
            x, z = tx / L, tz / L
            if i > 0:
                d = max(-1.0, min(1.0, x * px + z * pz))
                if d < -0.17:
                    return True
                tot += math.acos(d)
            px, pz = x, z
        return tot > 3.5

    def _turn_lut(self, T: dict) -> dict:
        L = [0.0] * 17
        p0, c1, c2, p2 = T["p0"], T["c1"], T["c2"], T["p2"]
        px, pz = p0[0], p0[2]
        acc = 0.0
        for i in range(1, 17):
            t = i / 16.0
            u = 1.0 - t
            a0, a1, a2, a3 = u * u * u, 3.0 * u * u * t, 3.0 * u * t * t, t * t * t
            x = a0 * p0[0] + a1 * c1[0] + a2 * c2[0] + a3 * p2[0]
            z = a0 * p0[2] + a1 * c1[2] + a2 * c2[2] + a3 * p2[2]
            acc += math.hypot(x - px, z - pz)
            L[i] = acc
            px, pz = x, z
        T["lut"] = L
        T["len"] = max(acc, 0.5)
        if VT28:
            r_min = 1e9
            pa = None
            pts_t = [(p0[0], p0[2])]
            for i in range(1, 17):
                t = i / 16.0
                u = 1.0 - t
                a0, a1, a2, a3 = u * u * u, 3.0 * u * u * t, 3.0 * u * t * t, t * t * t
                pts_t.append((a0 * p0[0] + a1 * c1[0] + a2 * c2[0] + a3 * p2[0], a0 * p0[2] + a1 * c1[2] + a2 * c2[2] + a3 * p2[2]))
            tau = 2.0 * math.pi
            for i in range(16):
                ax, az = pts_t[i]
                bx, bz = pts_t[i + 1]
                dx, dz = bx - ax, bz - az
                sl = math.hypot(dx, dz)
                if sl > 0.02:
                    ang = math.atan2(dx, dz)
                    if pa is not None:
                        da = ang - pa[0]
                        da -= round(da / tau) * tau
                        if abs(da) > 1e-4:
                            r_min = min(r_min, (0.5 * (sl + pa[1])) / abs(da))
                    pa = (ang, sl)
            T["rMin"] = r_min
            T["vCap"] = min(T.get("vCap", 12.0), max(1.8, math.sqrt(2.5 * r_min)))
        return T

    def _tn_foot(self, car: _Car) -> list[tuple[float, float, str]]:
        k = car.kind
        if k in self._tnFootK:
            return self._tnFootK[k]
        K = (self.fleet24.get("kinds") or {}).get(k) if self.fleet24 else None
        hubs = [h for h in ((K.get("meta") or {}).get("hubs") or ()) if 1 <= h.get("id", 0) <= 4] if K else []
        hubs.sort(key=lambda h: h["id"])
        lab = ("front left wheel", "front right wheel", "rear left wheel", "rear right wheel")
        if len(hubs) == 4:
            f = [(h["p"][0], h["p"][2], lab[i]) for i, h in enumerate(hubs)]
        else:
            hw, hl = self.car_half(k)
            a, b = max(0.3, hw - 0.25), hl * 0.6
            f = [(a, b, lab[0]), (-a, b, lab[1]), (a, -b, lab[2]), (-a, -b, lab[3])]
        if self.fleet24 is not None:
            self._tnFootK[k] = f
        return f

    def _tn_off(self, x: float, z: float, y: float) -> str | None:
        s = self.streamer.surface_info_at(x, z, 0.0)
        return s["kind"] if (s and not s["road"] and abs(s["y"] - y) < 1.5) else None

    def _tn_sweep(self, car: _Car, C: dict, hB: tuple[float, float], stop: int = 1) -> int:
        foot = [(a + (0.12 if a > 0.0 else (-0.12 if a < 0.0 else 0.0)), b) for a, b, _ in self._tn_foot(car)]
        if not car._lr:
            car._lr = max(1.25, min(3.4, 0.56 * self.car_half(car.kind)[1]))
        lr = car._lr
        N = 72
        p0, c1, c2, p2 = C["p0"], C["c1"], C["c2"], C["p2"]
        P = []
        Ltot = 0.0
        for i in range(N + 1):
            t = i / N
            u = 1.0 - t
            a0, a1, a2, a3 = u * u * u, 3.0 * u * u * t, 3.0 * u * t * t, t * t * t
            x = a0 * p0[0] + a1 * c1[0] + a2 * c2[0] + a3 * p2[0]
            z = a0 * p0[2] + a1 * c1[2] + a2 * c2[2] + a3 * p2[2]
            tx = 3.0 * u * u * (c1[0] - p0[0]) + 6.0 * u * t * (c2[0] - c1[0]) + 3.0 * t * t * (p2[0] - c2[0])
            tz = 3.0 * u * u * (c1[2] - p0[2]) + 6.0 * u * t * (c2[2] - c1[2]) + 3.0 * t * t * (p2[2] - c2[2])
            yaw_i = math.atan2(tx, tz) if (tx * tx + tz * tz > 1e-12) else (P[-1][2] if P else math.atan2(c1[0] - p0[0], c1[2] - p0[2]))
            y = a0 * p0[1] + a1 * c1[1] + a2 * c2[1] + a3 * p2[1]
            if i:
                Ltot += math.hypot(x - P[-1][0], z - P[-1][1])
            P.append((x, z, yaw_i, y))

        tau = 2.0 * math.pi
        Le = 2.2 * lr + 1.0
        q0 = car._pose
        own = q0 is not None and car._yawL is not None and math.hypot(q0[0] - p0[0], q0[2] - p0[2]) < 1.5
        yaw_l = car._yawL if (own and car._yawL is not None) else P[0][2]
        rx = p0[0] - math.sin(yaw_l) * lr
        rz = p0[2] - math.cos(yaw_l) * lr
        qx, qz = p0[0], p0[2]
        s_acc = 0.0
        acc = 0.4
        bad = 0

        def step(x: float, z: float, yaw_t: float, in_turn: bool, y: float) -> bool:
            nonlocal yaw_l, rx, rz, qx, qz, s_acc, acc
            ds = math.hypot(x - qx, z - qz)
            if ds < 1e-6:
                return False
            s_acc += ds
            y_n = math.atan2(x - rx, z - rz)
            d_w = y_n - yaw_t
            d_w -= round(d_w / tau) * tau
            if abs(d_w) > 1.31:
                dy = yaw_t - yaw_l
                dy -= round(dy / tau) * tau
                m = ds / 1.2
                y_n = yaw_l + (m if dy > m else (-m if dy < -m else dy))
            if in_turn:
                rem = Ltot - s_acc
                if rem < Le:
                    dw2 = yaw_t - y_n
                    dw2 -= round(dw2 / tau) * tau
                    y_n += dw2 * min(1.0, ds / (max(0.0, rem) + ds))
            yaw_l = y_n
            rx = x - math.sin(y_n) * lr
            rz = z - math.cos(y_n) * lr
            qx, qz = x, z
            acc += ds
            if acc < 0.4:
                return False
            acc = 0.0
            fx, fz = math.sin(y_n), math.cos(y_n)
            if self._tn_off(x, z, y):
                return True
            for a_f, b_f in foot:
                if self._tn_off(x + fz * a_f + fx * b_f, z - fx * a_f + fz * b_f, y):
                    return True
            return False

        for i in range(1, N + 1):
            px_i, pz_i, pyaw_i, py_i = P[i]
            if step(px_i, pz_i, pyaw_i, True, py_i):
                bad += 1
                if bad >= stop:
                    return bad
        y_b = math.atan2(hB[0], hB[1])
        run = lr + 1.5
        d_s = 0.25
        while d_s <= run:
            if step(p2[0] + hB[0] * d_s, p2[2] + hB[1] * d_s, y_b, False, p2[1]):
                bad += 1
                if bad >= stop:
                    return bad
            d_s += 0.25
        return bad

    def _tn_fit(self, car: _Car, T: dict, p0: tuple, p2: tuple, hA: tuple[float, float], hB: tuple[float, float], chord: float, key: str) -> dict | None:
        M = self._tnMemo
        if len(M) > 20000:
            M.clear()
        k = key + ("B" if self.car_half(car.kind)[1] > 2.75 else "c")
        m = M.get(k)
        if m == "bad":
            return None
        if not self._tn_sweep(car, T, hB):
            return T
        inn = 1.0 if (hA[0] * hB[1] - hA[1] * hB[0]) > 0.0 else -1.0
        n0 = (-hA[1] * inn, hA[0] * inn)
        n2 = (-hB[1] * inn, hB[0] * inn)
        mk_s = lambda f0, f2, sw: {
            "p0": p0,
            "c1": (p0[0] + hA[0] * f0 * chord - n0[0] * sw, p0[1], p0[2] + hA[1] * f0 * chord - n0[1] * sw),
            "c2": (p2[0] - hB[0] * f2 * chord - n2[0] * sw, p2[1], p2[2] - hB[1] * f2 * chord - n2[1] * sw),
            "p2": p2,
        }
        if m is not None:
            C = mk_s(m[0], m[1], m[2])
            if not self._turn_cusp(C) and not self._tn_sweep(car, C, hB):
                self.tnKept += 1
                return C
        hl_k = self.car_half(car.kind)[1]
        if not car._lr:
            car._lr = max(1.25, min(3.4, 0.56 * hl_k))
        want = 2.84 * car._lr
        len0 = self._turn_lut(dict(T))["len"]
        FS = (0.15, 0.3, 0.45, 0.6, 0.8, 1.0, 1.25)
        SW = (-3, -2, -1, 0, 1, 2, 3) if abs(hA[0] * hB[0] + hA[1] * hB[1]) > 0.7 else (-1, 0, 1, 2, 3)
        cands = []
        for f0 in FS:
            for f2 in FS:
                for sw in SW:
                    C = mk_s(f0, f2, sw)
                    L_c = self._turn_lut(dict(C))
                    r = L_c.get("rMin", 1e9)
                    if r < 1.2:
                        continue
                    cands.append((min(r, want) - 0.02 * max(0.0, L_c["len"] - len0), (f0, f2, sw), C))
        cands.sort(key=lambda x: -x[0])
        tried = 0
        for _, fv, C in cands:
            if self._turn_cusp(C):
                continue
            tried += 1
            if tried > 40:
                break
            if not self._tn_sweep(car, C, hB):
                M[k] = fv
                self.tnShaped += 1
                return C
        M[k] = "bad"
        return None

    def _tn_bad(self, car: _Car, ne: _Edge, odir: int) -> bool:
        if not self._tnMemo or not car.e:
            return False
        lanes_dir = car.e.lanes if car.e.oneway != 0 else max(1, car.e.lanes // 2)
        tag = "B" if self.car_half(car.kind)[1] > 2.75 else "c"
        return self._tnMemo.get(f"{car.e.id}:{car.dir}:{min(car.lane, lanes_dir - 1)}>{ne.id}:{odir}{tag}") == "bad"

    def off_road(self, all_cars: bool = False) -> list[dict] | None:
        S = self.streamer
        cam = self.camera
        if not S or not getattr(S, "surface_info_at", None):
            return None
        cx = cz = 0.0
        if cam is not None:
            cam.update_matrix_world()
            m = cam.matrix_world_inverse.elements
            pr = cam.projection_matrix.elements
            cx, cz = cam.position.x, cam.position.z

            def on_screen(x: float, y: float, z: float) -> bool:
                vx = m[0] * x + m[4] * y + m[8] * z + m[12]
                vy = m[1] * x + m[5] * y + m[9] * z + m[13]
                vz = m[2] * x + m[6] * y + m[10] * z + m[14]
                if vz > -0.3:
                    return False
                qx = pr[0] * vx + pr[4] * vy + pr[8] * vz + pr[12]
                qy = pr[1] * vx + pr[5] * vy + pr[9] * vz + pr[13]
                qw = pr[3] * vx + pr[7] * vy + pr[11] * vz + pr[15]
                return qw != 0.0 and abs(qx / qw) < 1.0 and abs(qy / qw) < 1.0
        else:
            def on_screen(x: float, y: float, z: float) -> bool:
                return False

        out = []
        for car in self.cars:
            q = car._pose
            if not q or car.manual:
                continue
            fx, fz = math.sin(q[3]), math.cos(q[3])
            hits = []
            pts = []
            k0 = self._tn_off(q[0], q[2], q[1])
            if k0:
                hits.append("centre on " + k0)
                pts.append((q[0], q[2]))
            for a, b, lab in self._tn_foot(car):
                px = q[0] + fz * a + fx * b
                pz = q[2] - fx * a + fz * b
                k = self._tn_off(px, pz, q[1])
                if k:
                    hits.append(lab + " on " + k)
                    pts.append((px, pz))
            if not hits:
                continue
            vis = on_screen(q[0], q[1] + 0.8, q[2]) or any(on_screen(p[0], q[1] + 0.2, p[1]) for p in pts)
            if not vis and not all_cars:
                continue
            out.append({
                "id": f"{car.kind}#{car.idx}",
                "kind": car.kind,
                "turn": bool(car.turn),
                "dead": bool(car.dead),
                "hits": hits,
                "vis": vis,
                "x": round(q[0], 1),
                "z": round(q[2], 1),
                "y": round(q[1], 2),
                "dist": round(math.hypot(q[0] - cx, q[2] - cz)),
                "v": round(car.v, 1),
                "e": car.e.id if car.e else None,
                "from": car.turnFrom.id if (car.turn and car.turnFrom) else None,
            })
        return out

    offRoad = off_road

    def _ov_yield(self, car: _Car, oc: _Car) -> bool:
        if car._ovForcedBy is oc:
            return True
        if VC36:
            q, p = car._pose, oc._pose
            if q and p and (p[0] - q[0]) * math.sin(q[3]) + (p[2] - q[2]) * math.cos(q[3]) > 0.0 and math.cos(p[3] - q[3]) > 0.5:
                return False
            if self._ov_seen(car) or self._ov_seen(oc):
                return False
        if car._ovPrev is not oc or oc.v > 0.2:
            return False
        if car._ovT >= 6.0 and not self._ov_seen(car) and not self._ov_seen(oc):
            car._ovForcedBy = oc
            self.ovUnseen += 1
            return True
        if car._ovT >= 20.0:
            car._ovForcedBy = oc
            self.ovSqueeze += 1
            return True
        if car._ovT < 8.0:
            return False
        if oc.turn:
            go = oc._ovPrev is car and oc._ovT >= 8.0 and (car.idx < oc.idx or (car.idx == oc.idx and car.kind < oc.kind))
        else:
            go = oc._bxBy is car
        if not go:
            return False
        if car._ovForcedBy is not oc:
            car._ovForcedBy = oc
            self.ovForced += 1
        return True

    def _bx_hold(self, car: _Car, oc: _Car, prev_bx: Any) -> bool:
        if car._bxPass is oc:
            return False
        if oc is not prev_bx or car._bxF is None:
            car._bxF = self._frame
        elif OV32 and self._frame - car._bxF > 180 and not self._ov_seen(car) and not self._ov_seen(oc):
            car._bxPass = oc
            self.ovUnseen += 1
            return False
        elif OV32 and self._frame - car._bxF > 600:
            car._bxPass = oc
            self.ovSqueeze += 1
            return False
        car._bxBy = oc
        return True

    def _ov_seen(self, c: _Car) -> bool:
        q = c._pose
        return (not q) or view_guard.seen(q[0], q[1] + 1.0, q[2], self.car_half(c.kind)[1] + 1.0)

    def drawn_overlaps(self, min_dep: float = 0.1) -> list[str] | None:
        F = self.fleet24
        cam = self.camera
        if not F or not F.get("kinds") or cam is None:
            return None
        L = []
        by_idx = {(c.kind, c.idx): c for c in self.cars}
        cx, cz = cam.position.x, cam.position.z
        for pools, moving in ((self.pools, True), (self.parked, False)):
            for k, P in pools.items():
                A = P.mb.instance_matrix.array
                n = P.mb.count
                bb = self._lf39_bb(k)
                mx = (bb[0] + bb[1]) * 0.5
                mz = (bb[2] + bb[3]) * 0.5
                hw = (bb[1] - bb[0]) * 0.5
                hl = (bb[3] - bb[2]) * 0.5
                top = bb[4]
                for i in range(n):
                    o = i * 16
                    if A[o] == 0.0 and A[o + 5] == 0.0 and A[o + 10] == 0.0:
                        continue
                    x, y, z = float(A[o + 12]), float(A[o + 13]), float(A[o + 14])
                    if not moving and (abs(x - cx) > 150.0 or abs(z - cz) > 150.0):
                        continue
                    car = by_idx.get((k, i)) if moving else None
                    tag = (" (dead)" if car.dead else (" (turning)" if car.turn else "")) if car else (" (no live car)" if moving else " (parked)")
                    yaw = math.atan2(float(A[o + 8]), float(A[o + 10]))
                    fx, fz = math.sin(yaw), math.cos(yaw)
                    L.append((x + fz * mx + fx * mz, z - fx * mx + fz * mz, y, fx, fz, hw, hl, top, k, tag, car))
                    if car and car.route and VC36:
                        rb = self._rear_body(car)
                        if rb:
                            rfx, rfz = math.sin(rb["yaw"]), math.cos(rb["yaw"])
                            L.append((rb["x"], rb["z"], y, rfx, rfz, rb["hw"], rb["hl"], top, k, tag + " (rear body)", car))
        cam.update_matrix_world()
        m = cam.matrix_world_inverse.elements
        pr = cam.projection_matrix.elements

        def on_screen(x: float, y: float, z: float) -> bool:
            vx = m[0] * x + m[4] * y + m[8] * z + m[12]
            vy = m[1] * x + m[5] * y + m[9] * z + m[13]
            vz = m[2] * x + m[6] * y + m[10] * z + m[14]
            if vz > -0.3:
                return False
            qx = pr[0] * vx + pr[4] * vy + pr[8] * vz + pr[12]
            qy = pr[1] * vx + pr[5] * vy + pr[9] * vz + pr[13]
            qw = pr[3] * vx + pr[7] * vy + pr[11] * vz + pr[15]
            return qw != 0.0 and abs(qx / qw) < 1.0 and abs(qy / qw) < 1.0

        G: dict[int, list[int]] = {}
        for i, item in enumerate(L):
            G.setdefault(math.floor(item[0] / 16.0) * 100003 + math.floor(item[1] / 16.0), []).append(i)
        out = []
        for i, a in enumerate(L):
            ax, az, ay, afx, afz, ahw, ahl, atop, ak, atag, acar = a
            gx, gz = math.floor(ax / 16.0), math.floor(az / 16.0)
            for u in (gx - 1, gx, gx + 1):
                for w in (gz - 1, gz, gz + 1):
                    for j in G.get(u * 100003 + w, ()):
                        if j <= i:
                            continue
                        b = L[j]
                        bx, bz, by, bfx, bfz, bhw, bhl, btop, bk, btag, bcar = b
                        if acar is not None and acar is bcar:
                            continue
                        if not OV41 and acar is None and bcar is None and atag == " (parked)" and btag == " (parked)":
                            continue
                        if abs(ay - by) > 3.0:
                            continue
                        dx, dz = bx - ax, bz - az
                        cfg = abs(afx * bfx + afz * bfz)
                        csg = abs(afz * bfx - afx * bfz)
                        dep = min(
                            ahl + bhl * cfg + bhw * csg - abs(dx * afx + dz * afz),
                            ahw + bhl * csg + bhw * cfg - abs(dx * afz - dz * afx),
                            bhl + ahl * cfg + ahw * csg - abs(dx * bfx + dz * bfz),
                            bhw + ahl * csg + ahw * cfg - abs(dx * bfz - dz * bfx),
                        )
                        if dep < min_dep:
                            continue
                        mx_w = (ax + bx) * 0.5
                        mz_w = (az + bz) * 0.5
                        my_w = max(ay, by) + 0.5 * min(atop, btop)
                        if not on_screen(mx_w, my_w, mz_w):
                            continue
                        out.append(f"{ak}{atag} x {bk}{btag} {dep:.2f} m deep {math.hypot(mx_w - cx, mz_w - cz):.0f} m away")
        return out or None

    drawnOverlaps = drawn_overlaps

    def _ov_grid(self) -> None:
        G = self._ovG
        if G is None:
            G = self._ovG = {}
        else:
            for a in G.values():
                a.clear()
        turn_cars = self._turnCars
        app_cars = self._appCars
        turn_cars.clear()
        app_cars.clear()
        bx = BX27
        for c in self.cars:
            if c.turn is not None or (bx and c._tail > 0.0):
                turn_cars.append(c)
            elif c.e is not None and c.v > 1.0 and ((c.e.len - c.d) if c.dir > 0 else c.d) <= 28.0:
                app_cars.append(c)
            q = c._pose
            if not q or (c.dead and not VF36):
                continue
            k = math.floor(q[0] / 12.0) * 65536 + math.floor(q[2] / 12.0)
            lst = G.get(k)
            if lst is None:
                G[k] = [c]
            else:
                lst.append(c)

    def _ov_near(self, x: float, z: float, r: float) -> list[_Car]:
        G = self._ovG
        out = self._ovOut
        out.clear()
        if not G:
            return out
        i0 = math.floor((x - r) / 12.0)
        i1 = math.floor((x + r) / 12.0)
        j0 = math.floor((z - r) / 12.0)
        j1 = math.floor((z + r) / 12.0)
        for i in range(i0, i1 + 1):
            base = i * 65536
            for j in range(j0, j1 + 1):
                a = G.get(base + j)
                if a:
                    out.extend(a)
        return out

    _ovNear = _ov_near

    def _ov_hit(self, x: float, z: float, yaw: float, hw: float, hl: float, oc: _Car | dict) -> bool:
        if type(oc) is dict:
            q = oc.get("_pose")
            kind = oc["kind"]
            route = False
            is_car = False
        else:
            q = oc._pose
            kind = oc.kind
            route = oc.route
            is_car = True
        if not q:
            return False
        h_b = self._halfK.get(kind)
        if h_b is None:
            h_b = self.car_half(kind)
        HW, HL = h_b
        dx = q[0] - x
        dz = q[2] - z
        r_sum = hl + HL + hw + HW
        if dx * dx + dz * dz <= r_sum * r_sum and self._ov_box(x, z, yaw, hw, hl, q[0], q[2], q[3], HW, HL):
            return True
        if VC36 and route and is_car:
            rb = self._rear_body(oc)
            if rb and self._ov_box(x, z, yaw, hw, hl, rb["x"], rb["z"], rb["yaw"], rb["hw"], rb["hl"]):
                return True
        return False

    _ovHit = _ov_hit

    def _rear_body(self, oc: _Car) -> dict | None:
        if oc._rbF == self._frame:
            return oc._rb
        oc._rbF = self._frame
        oc._rb = None
        F = self.fleet24
        K = (F.get("kinds") or {}).get(oc.kind) if F else None
        q = oc._pose
        if not K or not K.get("rear") or not q:
            return None
        rear = K["rear"]
        if oc.kind not in self._rbK:
            x0 = z0 = 1e9
            x1 = z1 = -1e9
            for part in (rear.get("lods") or [[]])[0]:
                g = part.get("geometry")
                bb = getattr(g, "bounding_box", None) if g else None
                if bb is None:
                    continue
                x0 = min(x0, bb.min.x)
                x1 = max(x1, bb.max.x)
                z0 = min(z0, bb.min.z)
                z1 = max(z1, bb.max.z)
            self._rbK[oc.kind] = [x0, x1, z0, z1] if x0 < x1 else None
        b = self._rbK[oc.kind]
        if not b:
            return None
        if self._rbG is None:
            self._rbG = {g["kind"]: g for g in (F.get("groups") or ()) if g.get("moving")}
        G = self._rbG.get(oc.kind)
        S = G["state"] if G else None
        i = oc.idx
        piv = rear["pivot"]
        fx, fz = math.sin(q[3]), math.cos(q[3])
        art = 0.0
        if S and i < S.cap and S.ok[i]:
            da = math.atan2(q[0] + fx * piv[2] - float(S.rx[i]), q[2] + fz * piv[2] - float(S.rz[i])) - q[3]
            da -= round(da / (2.0 * math.pi)) * 2.0 * math.pi
            art = max(-0.75, min(0.75, da))
        px = piv[0] if len(piv) > 0 else 0.0
        mx = (b[0] + b[1]) * 0.5 - px
        mz = (b[2] + b[3]) * 0.5 - piv[2]
        c_a, sn_a = math.cos(art), math.sin(art)
        rx = px + c_a * mx + sn_a * mz
        rz = piv[2] - sn_a * mx + c_a * mz
        oc._rb = {
            "x": q[0] + fz * rx + fx * rz,
            "z": q[2] - fx * rx + fz * rz,
            "yaw": q[3] + art,
            "hw": (b[1] - b[0]) * 0.5,
            "hl": (b[3] - b[2]) * 0.5,
        }
        return oc._rb

    @staticmethod
    def _ov_box(x: float, z: float, yaw: float, hw: float, hl: float, X: float, Z: float, YAW: float, HW: float, HL: float) -> bool:
        dx = X - x
        dz = Z - z
        r_sum = hl + HL + hw + HW
        if dx * dx + dz * dz > r_sum * r_sum:
            return False
        fx, fz = math.sin(yaw), math.cos(yaw)
        gx, gz = math.sin(YAW), math.cos(YAW)
        cfg = abs(fx * gx + fz * gz)
        csg = abs(fz * gx - fx * gz)
        if abs(dx * fx + dz * fz) > hl + HL * cfg + HW * csg:
            return False
        if abs(dx * fz - dz * fx) > hw + HL * csg + HW * cfg:
            return False
        if abs(dx * gx + dz * gz) > HL + hl * cfg + hw * csg:
            return False
        if abs(dx * gz - dz * gx) > HW + hl * csg + hw * cfg:
            return False
        return True

    def _ov_sweep_turn(self, car: _Car, T: dict) -> float:
        car._ovBy = None
        q0 = car._pose
        if not q0:
            return 1e9
        h = self.car_half(car.kind)
        hw = h[0] + OV_M + (0.1 if BIGV_RE.match(car.kind) else 0.0)
        hl = h[1] + OV_M
        look = max(3.0, (car.v * car.v) / (2.0 * IDM_B) + 3.0)
        near = self._ov_near(q0[0], q0[2], look + hl + 9.0)
        cand = self._ovCand
        cand.clear()
        fx0, fz0 = math.sin(q0[3]), math.cos(q0[3])
        for oc in near:
            if oc is car or (oc.dead and not VF36) or not oc._pose:
                continue
            oq = oc._pose
            rx, rz = oq[0] - q0[0], oq[2] - q0[2]
            al = rx * fx0 + rz * fz0
            if al < 0.0 and math.cos(oq[3] - q0[3]) > 0.5 and not (VC36 and al > -0.3 and self._vc_first(oc, car)):
                continue
            if self._ov_yield(car, oc):
                continue
            if self._ov_hit(q0[0], q0[2], q0[3], hw, hl, oc):
                if al <= 0.0 and not (VC36 and al > -0.3 and self._vc_first(oc, car)):
                    continue
                car._ovBy = oc
                oc._ovBlk = self._frame
                return 0.0
            cand.append(oc)
        if not cand:
            return 1e9

        p0, c1, c2, p2 = T["p0"], T["c1"], T["c2"], T["p2"]
        tlen = T["len"]
        has_lut = TW26 and bool(T.get("lut"))

        def p_at(sv: float) -> tuple[float, float]:
            if sv > tlen and car.e:
                e_n = car.e
                dd = max(0.05, min(e_n.len - 0.05, car.d + car.dir * (sv - tlen)))
                q_e = self.sample_edge(e_n, dd)
                off = self._lane_offset_val(e_n, car.dir, car.laneF if car.laneF is not None else car.lane)
                return (q_e.x - q_e.dirz * car.dir * off, q_e.z + q_e.dirx * car.dir * off)
            s_e = max(0.0, min(sv, tlen))
            t = self._turn_t(T, s_e) if has_lut else (s_e / tlen)
            u = 1.0 - t
            a0, a1, a2, a3 = u * u * u, 3.0 * u * u * t, 3.0 * u * t * t, t * t * t
            return (a0 * p0[0] + a1 * c1[0] + a2 * c2[0] + a3 * p2[0], a0 * p0[2] + a1 * c1[2] + a2 * c2[2] + a3 * p2[2])

        lr = car._lr or max(1.25, min(3.4, 0.56 * h[1]))
        rear0 = car._rear
        ds = 0.4
        ts_cur = T["s"]
        while ds <= look:
            s2 = ts_cur + ds
            cx, cz = p_at(s2)
            if s2 - lr >= ts_cur or not rear0:
                rx, rz = p_at(s2 - lr)
            else:
                rx, rz = rear0[0], rear0[1]
            yaw = math.atan2(cx - rx, cz - rz)
            for oc in cand:
                if self._ov_hit(cx, cz, yaw, hw, hl, oc):
                    car._ovBy = oc
                    oc._ovBlk = self._frame
                    return ds - 0.4
            ds += 0.4
        return 1e9

    @staticmethod
    def _turn_t(T: dict, s: float) -> float:
        L = T["lut"]
        tg = min(max(s, 0.0), T["len"])
        i = 1
        while i < 16 and L[i] < tg:
            i += 1
        a, b = L[i - 1], L[i]
        return ((i - 1) + ((tg - a) / (b - a) if b > a else 0.0)) / 16.0

    def _lane_offset(self, e: _Edge, car: _Car | None) -> float:
        if car and car.laneF is not None:
            if not TW26:
                car.laneF += (car.lane - car.laneF) * 0.04
            return self._lane_offset_val(e, car.dir, car.laneF)
        return self._lane_offset_val(e, car.dir if car else 1, float(car.lane if car else 0))

    def _lane_offset_val(self, e: _Edge, dir_s: int, lane: float) -> float:
        usable = max(3.0, e.width - (4.6 if e.park >= 2 else (2.3 if e.park else 0.0)) - 0.6)
        lane_w = min(3.4, usable / max(1, e.lanes))
        off = (lane - (e.lanes - 1) * 0.5) * lane_w if e.oneway != 0 else (0.5 + lane) * lane_w
        if e.park == 1:
            side = 1 if (e.segId % 2) else -1
            off -= side * dir_s * 1.15
        return off

    def _lane_offset_at(self, e: _Edge, car_or_dir: Any, lane: float) -> float:
        dir_s = car_or_dir["dir"] if isinstance(car_or_dir, dict) else getattr(car_or_dir, "dir", 1)
        return self._lane_offset_val(e, dir_s, lane)

    _laneOffsetAt = _lane_offset_at

    def _place_car(self, car: _Car, x: float, y: float, z: float, yaw: float, dt: float) -> None:
        if VT29 and (not car.api or not car.manual):
            if not car._lr:
                car._lr = max(1.25, min(3.4, 0.56 * self.car_half(car.kind)[1]))
            lr = car._lr
            q = car._pose
            r = car._rear
            if not r or not q or car._yawL is None or math.hypot(x - q[0], z - q[2]) >= 3.0:
                r = car._rear = [x - math.sin(yaw) * lr, z - math.cos(yaw) * lr]
                car._yawL = yaw
            elif dt > 0.0:
                dx = x - r[0]
                dz = z - r[1]
                y_n = math.atan2(dx, dz) if (dx * dx + dz * dz > 1e-8) else car._yawL
                tau = 2.0 * math.pi
                d_p = y_n - yaw
                d_p -= round(d_p / tau) * tau
                if abs(d_p) > 1.31:
                    dy = yaw - car._yawL
                    dy -= round(dy / tau) * tau
                    m = math.hypot(x - q[0], z - q[2]) / 1.2
                    y_n = car._yawL + (m if dy > m else (-m if dy < -m else dy))
                T = car.turn
                if T and T["len"] > 0.0:
                    rem = T["len"] - T["s"]
                    Le = 2.2 * lr + 1.0
                    ds = math.hypot(x - q[0], z - q[2])
                    if rem < Le and ds > 0.0:
                        dq = yaw - y_n
                        dq -= round(dq / tau) * tau
                        y_n += dq * min(1.0, ds / (rem + ds))
                car._yawL = y_n
                r[0] = x - math.sin(y_n) * lr
                r[1] = z - math.cos(y_n) * lr
            yaw = car._yawL
        elif VT28 and (not car.api or not car.manual):
            q = car._pose
            if q and car._yawL is not None and math.hypot(x - q[0], z - q[2]) < 3.0:
                tau = 2.0 * math.pi
                dy = yaw - car._yawL
                dy -= round(dy / tau) * tau
                m = (car.v / 4.5 + 0.2) * max(0.0, dt)
                yaw = car._yawL + (m if dy > m else (-m if dy < -m else dy))
            car._yawL = yaw
        elif VT27 and (not car.api or not car.manual):
            if not car._wb2:
                car._wb2 = max(1.2, min(3.2, self.car_half(car.kind)[1] * 0.6))
            Lb = car._wb2
            r = car._rear
            if not r or math.hypot(x - r[0], z - r[1]) > Lb * 3.0:
                car._rear = [x - math.sin(yaw) * Lb, z - math.cos(yaw) * Lb]
            elif dt > 0.0:
                dx, dz = x - r[0], z - r[1]
                d = math.hypot(dx, dz)
                if d > Lb:
                    r[0] = x - (dx / d) * Lb
                    r[1] = z - (dz / d) * Lb
                yaw = math.atan2(x - r[0], z - r[1])
            else:
                yaw = math.atan2(x - r[0], z - r[1])

        dv = (car.v - (car._pv if car._pv is not None else car.v)) / max(dt, 1e-3)
        if dv < -0.9:
            car._brakeT = 0.35
        elif car._brakeT > 0.0:
            car._brakeT = max(0.0, car._brakeT - dt)
        dy = yaw - (car._py if car._py is not None else yaw)
        tau = 2.0 * math.pi
        while dy > math.pi: dy -= tau
        while dy < -math.pi: dy += tau
        yaw_rate = dy / max(dt, 1e-3)
        pitch_t = clamp(-dv * 0.006, -0.05, 0.065)
        roll_t = clamp(-yaw_rate * car.v * 0.0032, -0.09, 0.09)
        f_dt = min(1.0, dt * 7.0)
        car._pitch = car._pitch + (pitch_t - car._pitch) * f_dt
        car._roll = car._roll + (roll_t - car._roll) * f_dt
        car._pv = car.v
        car._py = yaw
        car._pose = [x, y, z, yaw]
        pool = self.pools[car.kind]
        _compose_yxz_into(pool.mb.instance_matrix.array, car.idx, x, y, z, car._pitch, yaw, car._roll)
        if pool.md is not pool.mb:
            o = car.idx * 16
            pool.md.instance_matrix.array[o : o + 16] = pool.mb.instance_matrix.array[o : o + 16]
        for m in pool.mx:
            o = car.idx * 16
            m.instance_matrix.array[o : o + 16] = pool.mb.instance_matrix.array[o : o + 16]

    _placeCar = _place_car

    def _remove(self, ci: int) -> None:
        car = self.cars[ci]
        car.e.cars.discard(car)
        pool = self.pools[car.kind]
        pool.n -= 1
        last_idx = pool.n
        pool.mb.count = pool.md.count = max(0, pool.n)
        for m in pool.mx:
            m.count = pool.mb.count
        if car.idx != last_idx:
            swapped = next((c for c in self.cars if c.kind == car.kind and c.idx == last_idx), None)
            if swapped is not None:
                swapped.idx = car.idx
                so = swapped.idx * 16
                lo = last_idx * 16
                for m in (pool.mb, pool.md, *pool.mx):
                    arr = m.instance_matrix.array
                    arr[so : so + 16] = arr[lo : lo + 16]
                self._c.set(swapped.color)
                pool.mb.set_color_at(swapped.idx, self._c)
                pool.mb.instance_color.needs_update = True
        self.cars.pop(ci)
