"""Timetabled commuter & subway trains (mirrors `sim/sim/trains.js`)."""
from __future__ import annotations

import math
import time
from typing import Any

from core.env.runtime import get_query, read_pkg_json
from sim.city.colliders import COLLIDERS
from sim.city.vk.mvv import MV, mv_p
from sim.shared.geo import project
from sim.shared.math3d import CatmullRomCurve3, Frustum, Mat4, PerspectiveCamera, Sphere, Vec3
from sim.world.ha_anchor import HA_ON, ha_deck_shift

SPECS: dict[str, dict] = read_pkg_json("sim/_data/train_specs.json")["SPECS"]
_TRACKS: list[list[list[float]]] = read_pkg_json("sim/_data/w125e_data.json")["TRACKS"]

_MPH = 0.44704
_C29 = math.cos(math.radians(29.0))
_S29 = math.sin(math.radians(29.0))
_PARK_RAIL = 3.38 + 7.0
_PARK_VS = 2100.0

_MN_LINES = (
    {"line": "New Haven", "kind": "m8", "share": 0.42, "dests": (3, 4), "track": {1: 2, -1: 1}},
    {"line": "Harlem", "kind": "m7a", "share": 0.34, "dests": (2,), "track": {1: 3, -1: 0}},
    {"line": "Hudson", "kind": "m7a", "share": 0.24, "dests": (1, 5), "track": {1: 2, -1: 1}},
)

_TIME_MAP = {"day": 13.0, "noon": 12.0, "golden": 18.25, "dusk": 19.25, "night": 23.0, "morning": 8.5}


def _hour_now() -> float:
    h = get_query("trainhour")
    if h is not None:
        try:
            v = float(h)
            if math.isfinite(v):
                return v
        except ValueError:
            pass
    t = get_query("time")
    if t is not None and t != "":
        if t in _TIME_MAP:
            return _TIME_MAP[t]
        try:
            v = float(t)
            if math.isfinite(v):
                return v
        except ValueError:
            pass
    return 13.0


def _to_uv(x: float, z: float) -> tuple[float, float]:
    return (_C29 * x + _S29 * z, _S29 * x - _C29 * z)


def _to_xz(u: float, v: float) -> tuple[float, float]:
    return (_C29 * u + _S29 * v, _S29 * u - _C29 * v)


def _frac(x: float) -> float:
    return x - math.floor(x)


def _hash(a: float, b: float = 0.0) -> float:
    return _frac(math.sin(a * 127.1 + b * 311.7 + 17.3) * 43758.5453)


class _Path:
    __slots__ = ("p", "s", "L")

    def __init__(self, pts: list[list[float]]) -> None:
        self.p = pts
        s = [0.0]
        for i in range(1, len(pts)):
            a, b = pts[i - 1], pts[i]
            s.append(s[-1] + math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]))
        self.s = s
        self.L = s[-1] if s else 0.0

    def at(self, s_val: float, out: dict[str, float] | None = None) -> dict[str, float]:
        if out is None:
            out = {"x": 0.0, "y": 0.0, "z": 0.0, "tx": 1.0, "ty": 0.0, "tz": 0.0}
        S = self.s
        n = len(S)
        if s_val <= 0.0:
            self._seg(0, s_val - S[0], out)
            return out
        if s_val >= self.L:
            self._seg(n - 2, s_val - S[n - 2], out)
            return out
        lo, hi = 0, n - 1
        while hi - lo > 1:
            m = (lo + hi) >> 1
            if S[m] <= s_val:
                lo = m
            else:
                hi = m
        self._seg(lo, s_val - S[lo], out)
        return out

    def _seg(self, i: int, d: float, out: dict[str, float]) -> None:
        a = self.p[i]
        b = self.p[i + 1]
        L = (self.s[i + 1] - self.s[i]) or 1.0
        tx = (b[0] - a[0]) / L
        ty = (b[1] - a[1]) / L
        tz = (b[2] - a[2]) / L
        out["x"] = a[0] + tx * d
        out["y"] = a[1] + ty * d
        out["z"] = a[2] + tz * d
        out["tx"] = tx
        out["ty"] = ty
        out["tz"] = tz

    def s_at(self, x: float, z: float) -> float:
        best = 1e18
        bs = 0.0
        P = self.p
        for i in range(len(P) - 1):
            a, b = P[i], P[i + 1]
            dx = b[0] - a[0]
            dz = b[2] - a[2]
            L2 = (dx * dx + dz * dz) or 1.0
            t = max(0.0, min(1.0, ((x - a[0]) * dx + (z - a[2]) * dz) / L2))
            px = a[0] + dx * t
            pz = a[2] + dz * t
            d = (px - x) ** 2 + (pz - z) ** 2
            if d < best:
                best = d
                bs = self.s[i] + t * math.sqrt(L2)
        return bs


def _smooth2(pts: list[list[float]], step: float = 2.0) -> list[list[float]]:
    out: list[list[float]] = []
    P = [pts[0], *pts, pts[-1]]
    for i in range(1, len(P) - 2):
        p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
        L = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        n = max(1, math.ceil(L / step))
        for k in range(n):
            t = k / n
            t2 = t * t
            t3 = t2 * t
            fx = 0.5 * (2.0 * p1[0] + (-p0[0] + p2[0]) * t + (2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]) * t2 + (-p0[0] + 3.0 * p1[0] - 3.0 * p2[0] + p3[0]) * t3)
            fy = 0.5 * (2.0 * p1[1] + (-p0[1] + p2[1]) * t + (2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]) * t2 + (-p0[1] + 3.0 * p1[1] - 3.0 * p2[1] + p3[1]) * t3)
            out.append([fx, fy])
    out.append(list(pts[-1]))
    return out


def _uv_at(T: list[tuple[float, float]], v: float) -> float:
    if v <= T[0][1]:
        return T[0][0]
    for k in range(len(T) - 1):
        a, b = T[k], T[k + 1]
        if v <= b[1]:
            return a[0] + ((b[0] - a[0]) * (v - a[1])) / (b[1] - a[1])
    return T[-1][0]


def _mvv_lines() -> tuple[dict, dict]:
    def mk(l: float, dir_s: int) -> dict:
        ua = MV["u0"] - 12.0 - 400.0 if dir_s > 0 else MV["u1"] + 12.0 + 400.0
        ub = MV["u1"] + 12.0 + 400.0 if dir_s > 0 else MV["u0"] - 12.0 - 400.0
        if HA_ON:
            cnt = max(1, round(abs(ub - ua) / 10.0))
            pts = []
            for k in range(cnt + 1):
                u = ua + ((ub - ua) * k) / cnt
                p = list(mv_p(u, l, MV["RAIL"]))
                p[1] += ha_deck_shift("irt_mvv", u, p[0], p[2])
                pts.append(p)
            path = _Path(pts)
        else:
            path = _Path([list(mv_p(ua, l, MV["RAIL"])), list(mv_p(ub, l, MV["RAIL"]))])
        s_of_u = lambda u: (u - ua) * dir_s
        plat = MV["plat"]
        A = MV["A"]
        return {
            "path": path,
            "dir": dir_s,
            "sVis": [s_of_u(MV["u0"] - 12.0 if dir_s > 0 else MV["u1"] + 12.0), s_of_u(MV["u1"] + 12.0 if dir_s > 0 else MV["u0"] - 12.0)],
            "sStop": s_of_u(plat["u1"] - 0.9 if dir_s > 0 else plat["u0"] + 0.9),
            "enc": [min(s_of_u(plat["u0"]), s_of_u(plat["u1"])), max(s_of_u(plat["u0"]), s_of_u(plat["u1"]))],
            "side": [-A[1], A[0]] if dir_s > 0 else [A[1], -A[0]],
        }

    NB = mk(MV["tracks"][-1], 1)
    SB = mk(MV["tracks"][0], -1)
    NB["id"] = "mvvN"
    SB["id"] = "mvvS"
    return NB, SB


def _park_lines():
    uv = [[_to_uv(x, z) for x, z in t] for t in _TRACKS]
    VN = min(t[-1][1] for t in uv) - 1.0
    lines = []
    for i, t in enumerate(uv):
        pts: list[list[float]] = [[t[0][0], _PARK_VS - 300.0], [t[0][0], _PARK_VS]] + [[p[0], p[1]] for p in t if _PARK_VS + 1.0 < p[1] < VN + 200.0]
        sm = []
        for u, v in _smooth2(pts, 2.0):
            x, z = _to_xz(u, v)
            y = _PARK_RAIL + (ha_deck_shift("park", v, x, z) if HA_ON else 0.0)
            sm.append([x, y, z])
        lines.append({"i": i, "pts": sm, "VN": VN})

    def mk(i: int, dir_s: int) -> dict:
        L = lines[i]
        pts = L["pts"] if dir_s > 0 else list(reversed(L["pts"]))
        path = _Path(pts)

        def s_at_v(v: float) -> float:
            x0, z0 = _to_xz(_uv_at(uv[i], v), v)
            return path.s_at(x0, z0)

        sv0 = s_at_v(_PARK_VS + 0.5)
        sv1 = s_at_v(L["VN"] - 0.5)
        return {
            "id": f"park{i}{'N' if dir_s > 0 else 'S'}",
            "path": path,
            "dir": dir_s,
            "sVis": [min(sv0, sv1), max(sv0, sv1)],
            "sStop": s_at_v(3595.0 if dir_s > 0 else 3338.2),
            "side": [_C29, _S29] if (i == 0 or i == 2) else [-_C29, -_S29],
        }

    return mk


def _headway_1(h: float) -> float:
    if 6.5 <= h < 9.5:
        return 270.0
    if 9.5 <= h < 16.0:
        return 360.0
    if 16.0 <= h < 19.5:
        return 270.0
    if 19.5 <= h < 23.0:
        return 480.0
    return 1200.0


def _headway_mn(h: float, dir_s: int) -> float:
    pm_peak = 16.0 <= h < 19.5
    am_peak = 6.5 <= h < 9.5
    if pm_peak:
        return 240.0 if dir_s > 0 else 510.0
    if am_peak:
        return 240.0 if dir_s < 0 else 510.0
    if 9.5 <= h < 16.0:
        return 510.0
    if 19.5 <= h < 23.5:
        return 900.0
    return 2400.0


def _is_peak(h: float) -> bool:
    return (6.5 <= h < 9.5) or (16.0 <= h < 19.5)


def _mn_train(k: int, dir_s: int, hour: float) -> dict:
    r = _hash(k, dir_s * 7.7)
    acc = 0.0
    L = _MN_LINES[0]
    for cand in _MN_LINES:
        acc += cand["share"]
        if r <= acc:
            L = cand
            break
    mix = get_query("trmix")
    if mix == "m7a":
        L = _MN_LINES[1]
    elif mix == "m8":
        L = _MN_LINES[0]
    cars = (8 if L["line"] == "Hudson" else 10) if _is_peak(hour) else (8 if L["line"] == "New Haven" else 6)
    dests = L["dests"]
    dest = 0 if dir_s < 0 else dests[int(math.floor(_hash(k, 3.3) * len(dests)))]
    return {"kind": L["kind"], "line": L["line"], "cars": cars, "track": L["track"][dir_s], "dest": dest}


def _run_at(R: dict, t: float) -> tuple[float, float]:
    vin, b, a, vmax, dwell = R["vin"], R["b"], R["a"], R["vmax"], R["dwell"]
    if t < 0.0:
        tb = vin / b
        if -t <= tb:
            return (-0.5 * b * t * t, -b * t)
        return (-(vin * vin) / (2.0 * b) - vin * (-t - tb), vin)
    if t <= dwell:
        return (0.0, 0.0)
    t2 = t - dwell
    ta = vmax / a
    if t2 <= ta:
        return (0.5 * a * t2 * t2, a * t2)
    return ((vmax * vmax) / (2.0 * a) + vmax * (t2 - ta), vmax)


def _doors_at(R: dict, t: float) -> float:
    if t < 2.5 or t > R["dwell"]:
        return 0.0
    o = min(1.0, (t - 2.5) / 2.2)
    c = min(1.0, max(0.0, (t - (R["dwell"] - 5.0)) / 3.0))
    f = min(o, 1.0 - c)
    return f * f * (3.0 - 2.0 * f)


def train_lines() -> list[dict]:
    out: list[dict] = []
    try:
        NB, SB = _mvv_lines()
        for L in (NB, SB):
            p = L["path"].p
            s = L["path"].s
            sv0, sv1 = L["sVis"]
            out.append({"id": L["id"], "pts": [pt for idx, pt in enumerate(p) if sv0 <= s[idx] <= sv1]})
    except Exception:
        pass
    try:
        mk = _park_lines()
        for i in (0, 1, 2, 3):
            L = mk(i, 1)
            p = L["path"].p
            s = L["path"].s
            sv0, sv1 = L["sVis"]
            out.append({"id": L["id"], "pts": [pt for idx, pt in enumerate(p) if sv0 <= s[idx] <= sv1]})
    except Exception:
        pass
    return out


def _build_services(hour: float) -> list[dict]:
    out: list[dict] = []
    try:
        NB, SB = _mvv_lines()
        for ln, dir_s in ((NB, 1), (SB, -1)):
            out.append({
                "id": f"1{'N' if dir_s > 0 else 'S'}",
                "route": "1",
                "ln": ln,
                "lines": [ln],
                "dir": dir_s,
                "head": _headway_1(hour),
                "phase": 37.0 if dir_s > 0 else 151.0,
                "R": {"vin": 30.0 * _MPH, "b": 2.6 * _MPH, "a": 2.5 * _MPH, "vmax": 32.0 * _MPH, "dwell": 28.0},
                "consist": lambda k: {"kind": "r62a", "cars": 10},
            })
    except Exception as e:
        print(f"[trains] Manhattan Valley line unavailable: {e}")
    try:
        mk = _park_lines()
        ln_map: dict[int, dict[int, dict]] = {1: {}, -1: {}}
        for dir_s in (1, -1):
            for i in (0, 1, 2, 3):
                ln_map[dir_s][i] = mk(i, dir_s)
        for dir_s in (1, -1):
            lns = ln_map[dir_s]
            out.append({
                "id": f"MN{'N' if dir_s > 0 else 'S'}",
                "route": "MN",
                "lnOf": (lambda d: lambda c: d[c["track"]])(lns),
                "lines": list(lns.values()),
                "dir": dir_s,
                "head": _headway_mn(hour, dir_s),
                "phase": 95.0 if dir_s > 0 else 260.0,
                "R": {"vin": 35.0 * _MPH, "b": 2.0 * _MPH, "a": 1.9 * _MPH, "vmax": 45.0 * _MPH, "dwell": 45.0},
                "consist": (lambda ds, hr: lambda k: _mn_train(k, ds, hr))(dir_s, hour),
            })
    except Exception as e:
        print(f"[trains] Park Avenue line unavailable: {e}")
    return out


_o = {"x": 0.0, "y": 0.0, "z": 0.0, "tx": 1.0, "ty": 0.0, "tz": 0.0}
_o2 = {"x": 0.0, "y": 0.0, "z": 0.0, "tx": 1.0, "ty": 0.0, "tz": 0.0}


def cars_at(SV: list[dict], t: float, shift: dict[str, float] | None = None) -> list[dict]:
    out: list[dict] = []
    for sv in SV:
        head = sv["head"]
        ph = sv["phase"] + (shift.get(sv["id"], 0.0) if shift else 0.0)
        k0 = math.floor((t - 900.0 - ph) / head) - 1
        k1 = math.ceil((t + 900.0 - ph) / head) + 1
        for k in range(k0, k1 + 1):
            T = ph + k * head + (_hash(k, sv["dir"] * 3.1) - 0.5) * 0.3 * head
            tr = t - T
            if tr < -600.0 or tr > 600.0:
                continue
            c = sv["consist"](k)
            ln = sv["lnOf"](c) if "lnOf" in sv else sv["ln"]
            if not ln:
                continue
            S = SPECS[c["kind"]]
            R = sv["R"]
            run_s, run_v = _run_at(R, tr)
            front = ln["sStop"] + run_s
            Ltr = c["cars"] * S["LC"]
            s_vis0, s_vis1 = ln["sVis"]
            if front < s_vis0 or front - Ltr > s_vis1:
                continue
            doors = _doors_at(R, tr)
            path = ln["path"]
            enc = ln.get("enc")
            side = ln["side"]
            lc = S["LC"]
            lb = S["LB"]
            tx_off = S["truckX"]
            wr = S["wheelR"]
            for i in range(c["cars"]):
                sc = front - lc * (i + 0.5)
                sa = sc + tx_off
                sb = sc - tx_off
                if sb - lb * 0.5 + tx_off < s_vis0 or sa + lb * 0.5 - tx_off > s_vis1:
                    continue
                path.at(sa, _o)
                path.at(sb, _o2)
                ax, ay, az = _o["x"], _o["y"], _o["z"]
                bx, by, bz = _o2["x"], _o2["y"], _o2["z"]
                dx = ax - bx
                dz = az - bz
                dl = math.hypot(dx, dz) or 1.0
                rev = c["kind"] != "r62a" and (i % 2 == 1)
                fx = dx / dl
                fz = dz / dl
                yaw = math.atan2(-fz, fx) + (math.pi if rev else 0.0)
                first = i == 0
                last = i == c["cars"] - 1
                fw = fr = rw = rr = 0
                if first:
                    if not rev:
                        fw = 1
                    else:
                        rw = 1
                if last:
                    if not rev:
                        rr = 1
                    else:
                        fr = 1
                sz = 1 if (math.sin(yaw) * side[0] + math.cos(yaw) * side[1]) > 0.0 else -1
                out.append({
                    "sv": sv["id"],
                    "k": k,
                    "kind": c["kind"],
                    "i": i,
                    "rev": rev,
                    "x": (ax + bx) * 0.5,
                    "y": (ay + by) * 0.5,
                    "z": (az + bz) * 0.5,
                    "yaw": yaw,
                    "trucks": [
                        [ax, ay, az, math.atan2(-_o["tz"], _o["tx"]) + (math.pi if rev else 0.0)],
                        [bx, by, bz, math.atan2(-_o2["tz"], _o2["tx"]) + (math.pi if rev else 0.0)],
                    ],
                    "roll": (front - lc * i) / wr * (1.0 if rev else -1.0),
                    "doors": doors,
                    "doorSide": sz,
                    "lamps": [fw, fr, rw, rr],
                    "last": last,
                    "num": (k * 7 + i * 3 + (0 if sv["dir"] > 0 else 5)) & 31,
                    "dest": c.get("dest", 0),
                    "v": run_v,
                    "clipNear": (front - lc * i > s_vis1 - 12.0) or (front - lc * (i + 1) < s_vis0 + 12.0),
                    "enc": bool(enc and enc[0] < sc < enc[1]),
                    "lk": ln["id"],
                    "s": sc,
                })
    return out


def init_trains(engine: dict | None = None, streamer: Any = None, opts: dict | None = None) -> dict | None:
    if get_query("trains") == "0":
        return None
    opts = opts or {}
    hour = _hour_now()
    SV = _build_services(hour)
    ENV = {"time": {"value": 0.0}, "night": {"value": 0.0}}
    status: dict[str, Any] = {
        "services": [{"id": s["id"], "head": s["head"]} for s in SV],
        "hour": hour,
        "cars": 0,
        "drawn": [0, 0],
        "calls": 0,
        "tris": 0,
        "ms": 0.0,
        "cue": None,
        "last": -1,
    }
    shift: dict[str, float] = {}
    cue_on = get_query("trcue") != "0"

    def ground_y(x: float, z: float) -> float:
        try:
            g = streamer.terrain_at(x, z) if streamer and hasattr(streamer, "terrain_at") else None
            return g if g is not None and math.isfinite(g) else 3.5
        except Exception:
            return 3.5

    def cue(path: dict | None) -> dict | None:
        if not cue_on or not path or not path.get("keys") or not (path.get("duration", 0) < 1000.0):
            return None
        try:
            tc0 = time.perf_counter()
            is_abs = bool(path.get("abs"))
            keys = []
            looks = []
            for k in path["keys"]:
                p = k["p"]
                x, z = project(p[0], p[1])
                g = 0.0 if is_abs else ground_y(x, z)
                keys.append(Vec3(x, p[2] + g, z))
                src = k.get("look") or p
                lx, lz = project(src[0], src[1])
                lg = 0.0 if is_abs else ground_y(lx, lz)
                ly = src[2] if k.get("look") else p[2]
                looks.append(Vec3(lx, ly + lg, lz))
            ten = float(path.get("tension") if path.get("tension") is not None else 0.5)
            cv = CatmullRomCurve3(keys, False, "catmullrom", ten)
            lv = CatmullRomCurve3(looks, False, "catmullrom", ten)
            eng_cam = (engine or {}).get("camera")
            fov = float(path.get("fov") or (eng_cam.fov if eng_cam else 58.0) or 58.0)
            aspect = float(eng_cam.aspect if eng_cam else 16.0 / 9.0)
            cam = PerspectiveCamera(fov, aspect, 0.4, 5000.0)
            t0 = ENV["time"]["value"] + float(opts.get("t0", 0.0))
            dur = float(path["duration"])
            N = 10
            poses = []
            pv = Mat4()
            for i in range(N + 1):
                u = i / N
                p = cv.get_point_at(u)
                l = lv.get_point_at(u)
                cam.position.copy(p)
                cam.look_at(l)
                cam.update_matrix_world()
                cam.update_projection_matrix()
                pv.multiply_matrices(cam.projection_matrix, cam.matrix_world_inverse)
                f = Frustum().set_from_projection_matrix(pv)
                poses.append({"t": t0 + dur * u, "f": f, "p": p.clone()})

            STEP = 6.0
            vis: dict[str, dict] = {}
            tp = {"x": 0.0, "y": 0.0, "z": 0.0, "tx": 1.0, "ty": 0.0, "tz": 0.0}
            rays = 0
            tgt = Vec3()
            dir3 = Vec3()
            for sv in SV:
                for ln in sv.get("lines") or ():
                    lid = ln["id"]
                    if lid in vis:
                        continue
                    sv0, sv1 = ln["sVis"]
                    n_st = math.ceil((sv1 - sv0) / STEP) + 1
                    tabs = []
                    for P in poses:
                        v = [0] * n_st
                        pp = P["p"]
                        fr = P["f"]
                        for i in range(n_st):
                            ln["path"].at(sv0 + i * STEP, tp)
                            for h in (1.7, 3.3):
                                tgt.set(tp["x"], tp["y"] + h, tp["z"])
                                d = tgt.distance_to(pp)
                                if d > 700.0 or not fr.contains_point(tgt):
                                    continue
                                dir3.copy(tgt).sub(pp).normalize()
                                rays += 1
                                hit = COLLIDERS.raycast(pp, dir3, d)
                                if not hit or hit["dist"] > d - 4.0:
                                    v[i] += 1
                        tabs.append(v)
                    vis[lid] = {"tabs": tabs, "s0": sv0, "N": n_st}

            def seen(c: dict, pi: int) -> float:
                V = vis.get(c["lk"])
                if not V:
                    return 0.0
                i0 = round((c["s"] - V["s0"]) / STEP)
                n = 0
                tab = V["tabs"][pi]
                VN = V["N"]
                for i in range(i0 - 2, i0 + 3):
                    if 0 <= i < VN:
                        n += tab[i]
                return n / 10.0

            def any_vis(sv: dict) -> bool:
                for ln in sv.get("lines") or ():
                    V = vis.get(ln["id"])
                    if V and any(any(x > 0 for x in tab) for tab in V["tabs"]):
                        return True
                return False

            res: dict[str, Any] = {}
            for sv in SV:
                if not any_vis(sv):
                    continue
                best = None
                d = 0.0
                while d < sv["head"]:
                    sh = {sv["id"]: d}
                    score = 0.0
                    bad = 0.0
                    for pi, P in enumerate(poses):
                        pp = P["p"]
                        fr = P["f"]
                        for c in cars_at([sv], P["t"], sh):
                            S = SPECS[c["kind"]]
                            sp = Sphere(Vec3(c["x"], c["y"] + S["H"] * 0.5, c["z"]), S["LB"] * 0.5)
                            dist = sp.center.distance_to(pp)
                            if dist > 700.0 or not fr.intersects_sphere(sp):
                                continue
                            if dist < 6.0:
                                bad += 50.0
                                continue
                            w = seen(c, pi)
                            if c["clipNear"] and w > 0.0:
                                bad += 5.0
                            score += w * min(1.0, 60.0 / dist) * (1.3 if c["v"] > 0.5 else 1.0) * (0.15 if c["enc"] else 1.0)
                    val = score - bad * 2.0
                    if best is None or val > best["val"] + 1e-9:
                        best = {"d": d, "val": round(val, 3), "score": round(score, 3), "bad": bad}
                    d += 2.0
                if best and best["score"] > 0.05:
                    shift[sv["id"]] = best["d"]
                    res[sv["id"]] = best
            res["rays"] = rays
            status["cue"] = {"t0": round(t0, 2), "dur": dur, "res": res, "ms": round((time.perf_counter() - tc0) * 1000.0, 1)}
            return status["cue"]
        except Exception as e:
            print(f"[trains] cue: {e}")
            return None

    return {
        "update": lambda *a, **kw: None,
        "status": status,
        "cue": cue,
        "shift": shift,
        "services": SV,
        "sets": {},
        "carsAt": lambda t: cars_at(SV, t, shift),
        "cars_at": lambda t: cars_at(SV, t, shift),
        "ENV": ENV,
    }
