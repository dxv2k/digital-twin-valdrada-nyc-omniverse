"""AR33 sk: streetscape apply() hooks (fixCompiled, fixFeet, repaintBus, addWords) & corridor queries."""

from __future__ import annotations

import math
import re
from typing import Optional

import numpy as np

from core.env.runtime import flag_on
from sim.city.vk.rsd import RSD_STATIONS


_ON = flag_on("sk", True)
SK_FIX_ON = _ON and flag_on("skfix", True)
SK_FEET_ON = _ON and flag_on("skfeet", True)
SK_BUS_ON = _ON and flag_on("skbus", True)

# ---- skGeom ---------------------------------------------------------------------------------------------------------
LINE = [
    [852.63, -3961.22], [859.82, -3951.95], [863.56, -3947.48], [867.19, -3942.2], [875.29, -3930.42],
    [901.37, -3892.84], [913.82, -3874.88], [986.65, -3769.12], [1079.23, -3634.59], [1082.5, -3630.03],
    [1087.7, -3622.8], [1093.41, -3614.05], [1095.7, -3610.53], [1127.0, -3563.37], [1182.54, -3479.7],
    [1187.8, -3471.77], [1190.38, -3467.66], [1259.28, -3367.04], [1323.07, -3267.38], [1367.84, -3199.51],
    [1373.86, -3190.39], [1379.33, -3182.1], [1448.76, -3142.6], [1568.42, -3075.42], [1688.6, -3009.58],
    [1805.25, -2944.55], [1921.23, -2879.87], [1927.9, -2876.16], [1935.74, -2871.79], [2047.62, -2809.59],
    [2162.86, -2745.51], [2167.67, -2742.84], [2174.76, -2738.9], [2306.01, -2665.95], [2438.99, -2592.04],
    [2575.31, -2516.58], [2698.0, -2448.23], [2711.09, -2440.98], [2722.99, -2434.2], [2847.34, -2365.22],
    [2982.4, -2290.23], [3171.19, -2184.9], [3193.31, -2172.97], [3356.07, -2082.53], [3371.37, -2074.03],
]

_SEG = []
_s_acc = 0.0
for _i in range(1, len(LINE)):
    _x0, _z0 = LINE[_i - 1]
    _x1, _z1 = LINE[_i]
    _L = math.hypot(_x1 - _x0, _z1 - _z0)
    if _L >= 1e-6:
        _SEG.append((_x0, _z0, (_x1 - _x0) / _L, (_z1 - _z0) / _L, _L, _s_acc))
        _s_acc += _L

ZONE_D = 78.0
HPT_C = (1150.0, 4550.0, 520.0)
_SEGS = []
for _i in range(1, len(LINE)):
    _x0, _z0 = LINE[_i - 1]
    _x1, _z1 = LINE[_i]
    _dx, _dz = _x1 - _x0, _z1 - _z0
    _SEGS.append((
        _x0, _z0, _dx, _dz, _dx * _dx + _dz * _dz,
        min(_x0, _x1) - ZONE_D, max(_x0, _x1) + ZONE_D,
        min(_z0, _z1) - ZONE_D, max(_z0, _z1) + ZONE_D,
    ))


def corridor_sb(x: float, z: float) -> Optional[tuple[float, float]]:
    best = None
    bd = 60.0
    for x0, z0, ux, uz, L, s0 in _SEG:
        dx = x - x0
        dz = z - z0
        t = dx * ux + dz * uz
        if t < -2.0 or t > L + 2.0:
            continue
        b = dx * -uz + dz * ux
        ab = abs(b)
        if ab < bd:
            bd = ab
            best = (s0 + max(0.0, min(L, t)), b)
    return best


def corridor_dist(x: float, z: float) -> float:
    best = 1e9
    for x0, z0, dx, dz, L2, bx0, bx1, bz0, bz1 in _SEGS:
        if x < bx0 or x > bx1 or z < bz0 or z > bz1:
            continue
        t = max(0.0, min(1.0, ((x - x0) * dx + (z - z0) * dz) / L2))
        d = math.hypot(x - (x0 + dx * t), z - (z0 + dz * t))
        if d < best:
            best = d
    return best


def in_hpt(x: float, z: float) -> bool:
    return math.hypot(x - HPT_C[0], z - HPT_C[1]) < HPT_C[2]


def in_zone(x: float, z: float) -> bool:
    return in_hpt(x, z) or corridor_dist(x, z) <= ZONE_D


def _clip_half(poly: list[list[float]], f) -> list[list[float]]:
    out: list[list[float]] = []
    n = len(poly)
    if not n:
        return out
    for i in range(n):
        P = poly[i]
        Q = poly[(i + 1) % n]
        p = f(P)
        q = f(Q)
        if p <= 0.0:
            out.append(P)
        if (p < 0.0 and q > 0.0) or (p > 0.0 and q < 0.0):
            t = p / (p - q)
            out.append([P[k] + (Q[k] - P[k]) * t for k in range(len(P))])
    return out


def _clip_rect(poly: list[list[float]], fa, fb, a0: float, a1: float, b0: float, b1: float):
    q = _clip_half(poly, lambda p: a0 - fa(p))
    q = _clip_half(q, lambda p: fa(p) - a1)
    q = _clip_half(q, lambda p: b0 - fb(p))
    return _clip_half(q, lambda p: fb(p) - b1)


def _poly_area_xz(poly: list[list[float]]) -> float:
    A = 0.0
    n = len(poly)
    for i in range(n):
        P = poly[i]
        Q = poly[(i + 1) % n]
        A += P[0] * Q[2] - Q[0] * P[2]
    return A * 0.5


def _subtract_rect(poly: list[list[float]], fa, fb, a0: float, a1: float, b0: float, b1: float):
    out = []
    L = _clip_half(poly, lambda p: fa(p) - a0)
    if len(L) > 2:
        out.append(L)
    R = _clip_half(poly, lambda p: a1 - fa(p))
    if len(R) > 2:
        out.append(R)
    M = _clip_half(poly, lambda p: a0 - fa(p))
    M = _clip_half(M, lambda p: fa(p) - a1)
    B = _clip_half(M, lambda p: fb(p) - b0)
    if len(B) > 2:
        out.append(B)
    T = _clip_half(M, lambda p: b1 - fb(p))
    if len(T) > 2:
        out.append(T)
    return out


def _fan_up(poly: list[list[float]], ox: float, oz: float, out: list[float]) -> None:
    p = poly[0]
    for i in range(1, len(poly) - 1):
        q = poly[i]
        r = poly[i + 1]
        up = (q[2] - p[2]) * (r[0] - p[0]) - (q[0] - p[0]) * (r[2] - p[2]) > 0.0
        A, B, C = (p, q, r) if up else (p, r, q)
        if abs((B[0] - A[0]) * (C[2] - A[2]) - (B[2] - A[2]) * (C[0] - A[0])) < 1e-7:
            continue
        out.extend((A[0] - ox, A[1], A[2] - oz, B[0] - ox, B[1], B[2] - oz, C[0] - ox, C[1], C[2] - oz))


# ---- skField --------------------------------------------------------------------------------------------------------
ROAD = {"asphalt", "gutter", "busred", "paintW", "paintY", "paintG"}
_ORDER = ("warn", "warnIron", "paintW", "paintY", "paintG", "busred", "sidewalk", "brick", "plaza", "gravel", "path", "grass", "grassU", "gutter", "asphalt")
_F_CELL = 4.0


class Field:
    def __init__(self, tile, ox: float, oz: float, names=_ORDER):
        S_dict = tile["S"]
        self.S = S_dict
        self.ox = ox
        self.oz = oz
        self.names = [n for n in names if S_dict.get(n) is not None and len(S_dict[n]) >= 9]
        self.H: dict[str, dict[int, list[int]]] = {}
        self._lists: dict[str, list[float]] = {}
        for n in self.names:
            a_list = S_dict[n].tolist()
            self._lists[n] = a_list
            Hn: dict[int, list[int]] = {}
            for o in range(0, len(a_list) - 8, 9):
                x0, z0 = a_list[o] + ox, a_list[o + 2] + oz
                x1, z1 = a_list[o + 3] + ox, a_list[o + 5] + oz
                x2, z2 = a_list[o + 6] + ox, a_list[o + 8] + oz
                i0 = math.floor(min(x0, x1, x2) / _F_CELL)
                i1 = math.floor(max(x0, x1, x2) / _F_CELL)
                j0 = math.floor(min(z0, z1, z2) / _F_CELL)
                j1 = math.floor(max(z0, z1, z2) / _F_CELL)
                if i1 - i0 > 80 or j1 - j0 > 80:
                    continue
                for j in range(j0, j1 + 1):
                    for i in range(i0, i1 + 1):
                        k = (i + 2048) * 4096 + (j + 2048)
                        Hn.setdefault(k, []).append(o)
            self.H[n] = Hn

    def tri_at(self, name: str, x: float, z: float) -> int:
        Hn = self.H.get(name)
        if not Hn:
            return -1
        lst = Hn.get((math.floor(x / _F_CELL) + 2048) * 4096 + (math.floor(z / _F_CELL) + 2048))
        if not lst:
            return -1
        a = self._lists[name]
        ox, oz = self.ox, self.oz
        for o in lst:
            x0, z0 = a[o] + ox, a[o + 2] + oz
            x1, z1 = a[o + 3] + ox, a[o + 5] + oz
            x2, z2 = a[o + 6] + ox, a[o + 8] + oz
            d = (z1 - z2) * (x0 - x2) + (x2 - x1) * (z0 - z2)
            if abs(d) < 1e-9:
                continue
            l0 = ((z1 - z2) * (x - x2) + (x2 - x1) * (z - z2)) / d
            l1 = ((z2 - z0) * (x - x2) + (x0 - x2) * (z - z2)) / d
            if l0 >= 0.0 and l1 >= 0.0 and l0 + l1 <= 1.0:
                return o
        return -1

    def kind_at(self, x: float, z: float) -> Optional[str]:
        for n in self.names:
            if self.tri_at(n, x, z) >= 0:
                return n
        return None

    def y_at(self, name: str, x: float, z: float) -> Optional[float]:
        o = self.tri_at(name, x, z)
        if o < 0:
            return None
        a = self._lists[name]
        ox, oz = self.ox, self.oz
        x0, y0, z0 = a[o] + ox, a[o + 1], a[o + 2] + oz
        x1, y1, z1 = a[o + 3] + ox, a[o + 4], a[o + 5] + oz
        x2, y2, z2 = a[o + 6] + ox, a[o + 7], a[o + 8] + oz
        d = (z1 - z2) * (x0 - x2) + (x2 - x1) * (z0 - z2)
        l0 = ((z1 - z2) * (x - x2) + (x2 - x1) * (z - z2)) / d
        l1 = ((z2 - z0) * (x - x2) + (x0 - x2) * (z - z2)) / d
        return l0 * y0 + l1 * y1 + (1.0 - l0 - l1) * y2


# ---- skFeet ---------------------------------------------------------------------------------------------------------
_RSD_A = (850.0, -3762.7)
_RSD_DIR = (0.48737, -0.87320)
_RSD_NR = (-_RSD_DIR[1], _RSD_DIR[0])
_RSD_LC = 1.0
_RSD_RIBS = (-9.15, 9.15)
_PA, _PB = 1.95, 2.4


def _rsd_rp(u: float, l: float) -> tuple[float, float]:
    return (_RSD_A[0] + _RSD_DIR[0] * u + _RSD_NR[0] * (l + _RSD_LC), _RSD_A[1] + _RSD_DIR[1] * u + _RSD_NR[1] * (l + _RSD_LC))


_FEET = (
    (140.0, 0.9, {"-9.15": [(912.3, -3897.6), (915.2, -3897.6)]}),
    (102.0, 0.9, None),
    (159.5, 0.6, None),
    (83.8, 0.6, None),
)
_DROP_X = (
    {"a": (898.5, -3878.4), "b": (916.8, -3889.3), "hw": 2.6, "ang": 58.0, "len": 3.07},
    {"a": (888.0, -3893.5), "b": (905.4, -3905.6), "hw": 2.0, "ang": 56.0, "len": 7.63},
)
_FEET_BOX = (870.0, -3915.0, 960.0, -3815.0)
_NBENT = {"u0": 136.5, "u1": 146.5, "l": 10.5, "dupU": 142.3, "keepU": 141.2, "du": 4.5}
_PAINT = ("paintW", "paintY", "paintG", "busred")


def _hull(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    P = sorted(pts, key=lambda p: (p[0], p[1]))
    cr = lambda o, a, b: (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo: list[tuple[float, float]] = []
    up: list[tuple[float, float]] = []
    for p in P:
        while len(lo) >= 2 and cr(lo[-2], lo[-1], p) <= 0.0:
            lo.pop()
        lo.append(p)
    for p in reversed(P):
        while len(up) >= 2 and cr(up[-2], up[-1], p) <= 0.0:
            up.pop()
        up.append(p)
    return lo[:-1] + up[:-1]


def _foot_ring(u: float, l: float, c: float) -> list[tuple[float, float]]:
    hu = _PA * 0.5 + c
    hl = _PB * 0.5 + c
    r = min(c + 0.25, hu, hl)
    out = []
    for su, sl in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
        cu = su * (hu - r)
        cl = sl * (hl - r)
        a0 = math.atan2(sl, su) - math.pi / 4.0
        for k in range(5):
            a = a0 + (k / 4.0) * (math.pi * 0.5)
            out.append(_rsd_rp(u + cu + r * math.cos(a), l + cl + r * math.sin(a)))
    return out


def _edge_fns(P: list[tuple[float, float]], grow: float = 0.0):
    fs = []
    n = len(P)
    for i in range(n):
        a = P[i]
        b = P[(i + 1) % n]
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L < 1e-6:
            continue
        ex = (b[0] - a[0]) / L
        ez = (b[1] - a[1]) / L
        fs.append(lambda p, ex=ex, ez=ez, ax=a[0], az=a[1]: -(ex * (p[2] - az) - ez * (p[0] - ax)) - grow)
    return fs


def _inside_fs(fs, x: float, z: float) -> bool:
    p = (x, 0.0, z)
    return all(f(p) <= 0.0 for f in fs)


def _diff_convex(poly: list[list[float]], fs) -> list[list[list[float]]]:
    out = []
    rest = poly
    for f in fs:
        o = _clip_half(rest, lambda p, fn=f: -fn(p))
        if len(o) > 2:
            out.append(o)
        rest = _clip_half(rest, f)
        if len(rest) < 3:
            break
    return out


def _paint_groups(a_list: list[float], ox: float, oz: float, box) -> list[list[int]]:
    n = len(a_list) // 9
    par = list(range(n))

    def find(i: int) -> int:
        while par[i] != i:
            par[i] = par[par[i]]
            i = par[i]
        return i

    in_b = [False] * n
    vm: dict[tuple[int, int], int] = {}
    bx0, bz0, bx1, bz1 = box
    for t in range(n):
        o = t * 9
        x = (a_list[o] + a_list[o + 3] + a_list[o + 6]) / 3.0 + ox
        z = (a_list[o + 2] + a_list[o + 5] + a_list[o + 8]) / 3.0 + oz
        if x < bx0 or x > bx1 or z < bz0 or z > bz1:
            continue
        in_b[t] = True
        for v in range(3):
            vo = o + v * 3
            key = (round(a_list[vo] * 100.0), round(a_list[vo + 2] * 100.0))
            u = vm.get(key)
            if u is None:
                vm[key] = t
            else:
                p, q = find(t), find(u)
                if p != q:
                    par[p] = q
    G: dict[int, list[int]] = {}
    for t in range(n):
        if in_b[t]:
            G.setdefault(find(t), []).append(t)
    return list(G.values())


def _group_shape(a_list: list[float], g: list[int], ox: float, oz: float) -> dict:
    pts = []
    for t in g:
        for v in range(3):
            vo = t * 9 + v * 3
            pts.append((a_list[vo] + ox, a_list[vo + 2] + oz))
    np_pts = len(pts)
    mx = sum(p[0] for p in pts) / np_pts
    mz = sum(p[1] for p in pts) / np_pts
    sxx = szz = sxz = 0.0
    for px, pz in pts:
        dx, dz = px - mx, pz - mz
        sxx += dx * dx
        szz += dz * dz
        sxz += dx * dz
    ang = 0.5 * math.atan2(2.0 * sxz, sxx - szz)
    c, s = math.cos(ang), math.sin(ang)
    qs = [(px - mx) * c + (pz - mz) * s for px, pz in pts]
    return {"pts": pts, "mx": mx, "mz": mz, "deg": ang * 180.0 / math.pi, "len": max(qs) - min(qs)}


def _tri_box(T) -> tuple[float, float, float, float]:
    return (
        min(T[0][0], T[1][0], T[2][0]),
        min(T[0][2], T[1][2], T[2][2]),
        max(T[0][0], T[1][0], T[2][0]),
        max(T[0][2], T[1][2], T[2][2]),
    )


def _box_hit(b, c) -> bool:
    return not (b[2] < c[0] or b[0] > c[2] or b[3] < c[1] or b[1] > c[3])


def _fix_feet(tile, ox: float, oz: float, st: dict) -> None:
    if not SK_FEET_ON or not tile or not tile.get("S"):
        return
    S_dict = tile["S"]
    if S_dict.get("sidewalk") is None:
        return
    if ox > _FEET_BOX[2] or ox + 512.0 < _FEET_BOX[0] or oz > _FEET_BOX[3] or oz + 512.0 < _FEET_BOX[1]:
        return
    F = Field(tile, ox, oz)
    SW = Field(tile, ox, oz, ("sidewalk",))
    RD = Field(tile, ox, oz, ("asphalt", "gutter", "busred"))

    bulbs = []
    for u, c, extra in _FEET:
        if not any(abs(s - u) < 0.05 for s in RSD_STATIONS):
            continue
        for l in _RSD_RIBS:
            ring = _foot_ring(u, l, c)
            ex = extra.get(str(l), []) if extra else []
            if not any((k := F.kind_at(p[0], p[1])) and k in ROAD for p in ring):
                continue
            P = _hull(ring + list(ex))
            cx, cz = _rsd_rp(u, l)
            yR = RD.y_at("asphalt", cx, cz)
            if yR is None:
                yR = RD.y_at("gutter", cx, cz)
            yW = None
            r = 1.5
            while r <= 5.0 and yW is None:
                for k in range(16):
                    y = SW.y_at("sidewalk", cx + r * math.cos(k * math.pi / 8.0), cz + r * math.sin(k * math.pi / 8.0))
                    if y is not None and (yW is None or y > yW):
                        yW = y
                r += 0.5
            if yR is None:
                for px, pz in P:
                    y = RD.y_at("asphalt", px, pz)
                    if y is None:
                        y = RD.y_at("gutter", px, pz)
                    if y is not None:
                        yR = y
                        break
            if yR is None and yW is None:
                continue
            if yR is None:
                yR = yW - 0.135
            if yW is None or yW < yR + 0.05:
                yW = yR + 0.135
            xs = [p[0] for p in P]
            zs = [p[1] for p in P]
            bulbs.append({
                "u": u, "l": l, "P": P,
                "fs": _edge_fns(P), "fsG": _edge_fns(P, 0.2),
                "yR": yR, "yW": yW,
                "box": (min(xs) - 0.3, min(zs) - 0.3, max(xs) + 0.3, max(zs) + 0.3),
            })

    # 2a. DROP_X
    pw = S_dict.get("paintW")
    if pw is not None and len(pw) >= 9:
        a_list = pw.tolist()
        n = len(a_list) // 9
        drop = [False] * n
        k_cnt = 0
        for g in _paint_groups(a_list, ox, oz, _FEET_BOX):
            s = _group_shape(a_list, g, ox, oz)
            for X in _DROP_X:
                dx = X["b"][0] - X["a"][0]
                dz = X["b"][1] - X["a"][1]
                L = math.hypot(dx, dz)
                t = ((s["mx"] - X["a"][0]) * dx + (s["mz"] - X["a"][1]) * dz) / (L * L)
                off = abs((s["mx"] - X["a"][0]) * dz - (s["mz"] - X["a"][1]) * dx) / L
                dA = abs(s["deg"] - X["ang"]) % 180.0
                dA = min(dA, 180.0 - dA)
                if t < -0.02 or t > 1.02 or off > X["hw"] or dA > 4.0 or abs(s["len"] - X["len"]) > 0.25:
                    continue
                for tt in g:
                    drop[tt] = True
                k_cnt += 1
                break
        if k_cnt:
            out = []
            for t in range(n):
                if not drop[t]:
                    out.extend(a_list[t * 9 : t * 9 + 9])
            S_dict["paintW"] = np.array(out, dtype=np.float32)

    # 2b. NBENT
    pw = S_dict.get("paintW")
    if pw is not None and len(pw) >= 9:
        a_list = pw.tolist()
        n = len(a_list) // 9
        drop = [False] * n
        move = [False] * n
        dup = moved = 0
        for g in _paint_groups(a_list, ox, oz, _FEET_BOX):
            s = _group_shape(a_list, g, ox, oz)
            dx = s["mx"] - _RSD_A[0]
            dz = s["mz"] - _RSD_A[1]
            u = dx * _RSD_DIR[0] + dz * _RSD_DIR[1]
            l = dx * _RSD_NR[0] + dz * _RSD_NR[1] - _RSD_LC
            if u < _NBENT["u0"] or u > _NBENT["u1"] or abs(l) > _NBENT["l"]:
                continue
            dA = abs(s["deg"] - (-59.5)) % 180.0
            dA = min(dA, 180.0 - dA)
            dS = abs(s["deg"] - 29.5) % 180.0
            dS = min(dS, 180.0 - dS)
            if dA < 3.0 and 4.5 < s["len"] < 5.0:
                if abs(u - _NBENT["dupU"]) < 0.35:
                    for t in g:
                        drop[t] = True
                    dup += 1
                elif abs(u - _NBENT["keepU"]) < 0.35:
                    for t in g:
                        move[t] = True
                    moved += 1
            elif dS < 3.0 and 6.0 < s["len"] < 7.0:
                for t in g:
                    move[t] = True
                moved += 1
        if dup or moved:
            out = []
            mx_v = _RSD_DIR[0] * _NBENT["du"]
            mz_v = _RSD_DIR[1] * _NBENT["du"]
            for t in range(n):
                if drop[t]:
                    continue
                if move[t]:
                    for v in range(3):
                        vo = t * 9 + v * 3
                        out.extend((a_list[vo] + mx_v, a_list[vo + 1], a_list[vo + 2] + mz_v))
                else:
                    out.extend(a_list[t * 9 : t * 9 + 9])
            S_dict["paintW"] = np.array(out, dtype=np.float32)

    if not bulbs:
        return

    # 3. paint under a bulb
    for name in _PAINT:
        arr = S_dict.get(name)
        if arr is None or len(arr) < 9:
            continue
        a_list = arr.tolist()
        n = len(a_list) // 9
        drop = [False] * n
        clip = [False] * n
        any_h = 0
        for g in _paint_groups(a_list, ox, oz, _FEET_BOX):
            s = _group_shape(a_list, g, ox, oz)
            pts = s["pts"]
            gb = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
            for B in bulbs:
                if not _box_hit(gb, B["box"]):
                    continue
                hit = _inside_fs(B["fsG"], s["mx"], s["mz"]) or any(_inside_fs(B["fsG"], px, pz) for px, pz in pts)
                if not hit:
                    for t in g:
                        for v in range(3):
                            w = (v + 1) % 3
                            for q in range(1, 8):
                                t_q = q / 8.0
                                x = a_list[t * 9 + v * 3] + (a_list[t * 9 + w * 3] - a_list[t * 9 + v * 3]) * t_q + ox
                                z = a_list[t * 9 + v * 3 + 2] + (a_list[t * 9 + w * 3 + 2] - a_list[t * 9 + v * 3 + 2]) * t_q + oz
                                if _inside_fs(B["fsG"], x, z):
                                    hit = True
                                    break
                            if hit:
                                break
                        if hit:
                            break
                if not hit:
                    continue
                is_short = s["len"] < 8.0
                for t in g:
                    if is_short:
                        drop[t] = True
                    else:
                        clip[t] = True
                any_h += 1
        if any_h:
            out = []
            for t in range(n):
                if drop[t]:
                    continue
                if not clip[t]:
                    out.extend(a_list[t * 9 : t * 9 + 9])
                    continue
                pieces = [[
                    [a_list[t * 9] + ox, a_list[t * 9 + 1], a_list[t * 9 + 2] + oz],
                    [a_list[t * 9 + 3] + ox, a_list[t * 9 + 4], a_list[t * 9 + 5] + oz],
                    [a_list[t * 9 + 6] + ox, a_list[t * 9 + 7], a_list[t * 9 + 8] + oz],
                ]]
                for B in bulbs:
                    nx = []
                    for p in pieces:
                        nx.extend(_diff_convex(p, B["fsG"]))
                    pieces = nx
                for p in pieces:
                    _fan_up(p, ox, oz, out)
            S_dict[name] = np.array(out, dtype=np.float32)

    # 4. warning pads inside a bulb
    for name in ("warn", "warnIron"):
        arr = S_dict.get(name)
        if arr is None or len(arr) < 18:
            continue
        a_list = arr.tolist()
        out = []
        k_cnt = 0
        lim = (len(a_list) // 18) * 18
        for o in range(0, lim, 18):
            x = sum(a_list[o + v * 3] for v in range(6)) / 6.0 + ox
            z = sum(a_list[o + v * 3 + 2] for v in range(6)) / 6.0 + oz
            if any(_inside_fs(B["fsG"], x, z) for B in bulbs):
                k_cnt += 1
                continue
            out.extend(a_list[o : o + 18])
        out.extend(a_list[lim:])
        if k_cnt:
            S_dict[name] = np.array(out, dtype=np.float32)

    # 5. sidewalk cut + bulbs
    sw = S_dict.get("sidewalk")
    sw_list = sw.tolist() if sw is not None else []
    tris = []
    out = []
    for o in range(0, len(sw_list) - 8, 9):
        T = [
            [sw_list[o] + ox, sw_list[o + 1], sw_list[o + 2] + oz],
            [sw_list[o + 3] + ox, sw_list[o + 4], sw_list[o + 5] + oz],
            [sw_list[o + 6] + ox, sw_list[o + 7], sw_list[o + 8] + oz],
        ]
        tb = _tri_box(T)
        if not any(_box_hit(tb, B["box"]) for B in bulbs):
            out.extend(sw_list[o : o + 9])
        else:
            tris.append((T, tb))
    for T, tb in tris:
        pieces = [T]
        for B in bulbs:
            if not _box_hit(tb, B["box"]):
                continue
            nx = []
            for p in pieces:
                nx.extend(_diff_convex(p, B["fs"]))
            pieces = nx
        for p in pieces:
            _fan_up(p, ox, oz, out)
    for B in bulbs:
        _fan_up([[p[0], B["yW"], p[1]] for p in B["P"]], ox, oz, out)
    S_dict["sidewalk"] = np.array(out, dtype=np.float32)

    # 6. curbs
    cb = S_dict.get("curb")
    cb_list = cb.tolist() if cb is not None else []
    out = []
    inner_fs = [_edge_fns(B["P"], -0.05) for B in bulbs]
    for o in range(0, len(cb_list) - 8, 9):
        x = (cb_list[o] + cb_list[o + 3] + cb_list[o + 6]) / 3.0 + ox
        z = (cb_list[o + 2] + cb_list[o + 5] + cb_list[o + 8]) / 3.0 + oz
        if any(_inside_fs(fs, x, z) for fs in inner_fs):
            continue
        out.extend(cb_list[o : o + 9])
    for B in bulbs:
        P = B["P"]
        nP = len(P)
        for i in range(nP):
            p = P[i]
            q = P[(i + 1) % nP]
            L = math.hypot(q[0] - p[0], q[1] - p[1])
            if L < 0.02:
                continue
            ex = (q[0] - p[0]) / L
            ez = (q[1] - p[1]) / L
            nx_v, nz_v = ez, -ex
            mx = (p[0] + q[0]) * 0.5 + nx_v * 0.35
            mz = (p[1] + q[1]) * 0.5 + nz_v * 0.35
            k = F.kind_at(mx, mz)
            if k and k not in ROAD:
                continue
            if any(C is not B and _inside_fs(C["fs"], mx, mz) for C in bulbs):
                continue
            y0 = B["yR"] - 0.04
            y1 = B["yW"]
            T1 = ((p[0], y1, p[1]), (q[0], y1, q[1]), (q[0], y0, q[1]))
            T2 = ((p[0], y1, p[1]), (q[0], y0, q[1]), (p[0], y0, p[1]))
            for T in (T1, T2):
                ux = T[1][0] - T[0][0]
                uy = T[1][1] - T[0][1]
                uz = T[1][2] - T[0][2]
                vx = T[2][0] - T[0][0]
                vy = T[2][1] - T[0][1]
                vz = T[2][2] - T[0][2]
                cx_v = uy * vz - uz * vy
                cz_v = ux * vy - uy * vx
                R_pts = T if (cx_v * nx_v + cz_v * nz_v) >= 0.0 else (T[0], T[2], T[1])
                for pt in R_pts:
                    out.extend((pt[0] - ox, pt[1], pt[2] - oz))
    S_dict["curb"] = np.array(out, dtype=np.float32)


# ---- skFix ----------------------------------------------------------------------------------------------------------
_DROP_LEGENDS = (
    (1183.0, 1200.0, -1, 0.1, 3.05, 0.0),
    (1443.9, 1451.2, 1, 5.45, 8.6, 3.0),
)
_STCLAIR_BOX = (940.0, -3810.0, 1040.0, -3720.0)


def _drop_pads(tile, ox: float, oz: float) -> None:
    F = None
    W = None
    S_dict = tile["S"]
    for name in ("warn", "warnIron"):
        a = S_dict.get(name)
        if a is None or len(a) < 18:
            continue
        a_list = a.tolist()
        out = []
        dropped = 0
        lim = (len(a_list) // 18) * 18
        for o in range(0, lim, 18):
            xs = [a_list[o + v * 3] + ox for v in range(6)]
            zs = [a_list[o + v * 3 + 2] + oz for v in range(6)]
            x0, x1 = min(xs), max(xs)
            z0, z1 = min(zs), max(zs)
            cx = (x0 + x1) * 0.5
            cz = (z0 + z1) * 0.5
            if (x1 - x0) < 4.0 and (z1 - z0) < 4.0 and in_zone(cx, cz):
                if F is None:
                    F = Field(tile, ox, oz, ("asphalt", "busred", "gutter"))
                if F.kind_at(cx, cz):
                    if W is None:
                        W = Field(tile, ox, oz, ("sidewalk", "plaza", "path", "brick", "gravel"))
                    if not W.kind_at(cx, cz):
                        dropped += 1
                        continue
            out.extend(a_list[o : o + 18])
        out.extend(a_list[lim:])
        if dropped:
            S_dict[name] = np.array(out, dtype=np.float32)


def _st_clair(tile, ox: float, oz: float) -> None:
    bx0, bz0, bx1, bz1 = _STCLAIR_BOX
    if ox > bx1 or ox + 512.0 < bx0 or oz > bz1 or oz + 512.0 < bz0:
        return
    S_dict = tile["S"]
    a = S_dict.get("paintW")
    if a is None or len(a) < 9:
        return
    a_list = a.tolist()
    n = len(a_list) // 9
    par = list(range(n))

    def find(i: int) -> int:
        while par[i] != i:
            par[i] = par[par[i]]
            i = par[i]
        return i

    in_box = [False] * n
    vm: dict[tuple[int, int], int] = {}
    for t in range(n):
        o = t * 9
        x = (a_list[o] + a_list[o + 3] + a_list[o + 6]) / 3.0 + ox
        z = (a_list[o + 2] + a_list[o + 5] + a_list[o + 8]) / 3.0 + oz
        if x < bx0 or x > bx1 or z < bz0 or z > bz1:
            continue
        in_box[t] = True
        for v in range(3):
            vo = o + v * 3
            key = (round(a_list[vo] * 100.0), round(a_list[vo + 2] * 100.0))
            u = vm.get(key)
            if u is None:
                vm[key] = t
            else:
                p, q = find(t), find(u)
                if p != q:
                    par[p] = q
    G: dict[int, list[int]] = {}
    for t in range(n):
        if in_box[t]:
            G.setdefault(find(t), []).append(t)

    ux = LINE[8][0] - LINE[7][0]
    uz = LINE[8][1] - LINE[7][1]
    uL = math.hypot(ux, uz)
    drop = [False] * n
    any_h = 0
    for g in G.values():
        if len(g) > 4:
            continue
        pts = [(a_list[t * 9 + v * 3] + ox, a_list[t * 9 + v * 3 + 2] + oz) for t in g for v in range(3)]
        mx = sum(p[0] for p in pts) / len(pts)
        mz = sum(p[1] for p in pts) / len(pts)
        c = corridor_sb(mx, mz)
        if c is None or c[0] < 218.0 or c[0] > 250.0 or abs(c[1]) > 10.0:
            continue
        sxx = sum((p[0] - mx) ** 2 for p in pts)
        szz = sum((p[1] - mz) ** 2 for p in pts)
        sxz = sum((p[0] - mx) * (p[1] - mz) for p in pts)
        ang = 0.5 * math.atan2(2.0 * sxz, sxx - szz)
        cosA = abs(math.cos(ang) * ux / uL + math.sin(ang) * uz / uL)
        deg = math.acos(min(1.0, cosA)) * 180.0 / math.pi
        if deg < 15.0 or deg > 75.0:
            continue
        for t in g:
            drop[t] = True
        any_h += 1
    if any_h:
        out = []
        for t in range(n):
            if not drop[t]:
                out.extend(a_list[t * 9 : t * 9 + 9])
        S_dict["paintW"] = np.array(out, dtype=np.float32)


def _drop_legends(tile, ox: float, oz: float) -> None:
    S_dict = tile["S"]
    a = S_dict.get("paintW")
    if a is None or len(a) < 9:
        return
    a_list = a.tolist()
    n = len(a_list) // 9
    drop = [False] * n
    any_h = 0
    for t in range(n):
        o = t * 9
        x = (a_list[o] + a_list[o + 3] + a_list[o + 6]) / 3.0 + ox
        z = (a_list[o + 2] + a_list[o + 5] + a_list[o + 8]) / 3.0 + oz
        if x < 1500.0 or x > 1850.0 or z < -3100.0 or z > -2900.0:
            continue
        c = corridor_sb(x, z)
        if not c:
            continue
        sg_c = 1 if c[1] > 0.0 else (-1 if c[1] < 0.0 else 0)
        ab_c = abs(c[1])
        for s0, s1, sg, b0, b1, max_e in _DROP_LEGENDS:
            if not (s0 <= c[0] <= s1 and sg_c == sg and b0 <= ab_c <= b1):
                continue
            if max_e:
                L = 0.0
                for v in range(3):
                    w = (v + 1) % 3
                    e = math.hypot(a_list[o + v * 3] - a_list[o + w * 3], a_list[o + v * 3 + 2] - a_list[o + w * 3 + 2])
                    if e > L:
                        L = e
                if L > max_e:
                    continue
            drop[t] = True
            any_h += 1
            break
    if any_h:
        out = []
        for t in range(n):
            if not drop[t]:
                out.extend(a_list[t * 9 : t * 9 + 9])
        S_dict["paintW"] = np.array(out, dtype=np.float32)


def _fix_compiled(tile, ox: float, oz: float) -> None:
    if not SK_FIX_ON or not tile or not tile.get("S"):
        return
    st: dict = {}
    _st_clair(tile, ox, oz)
    _fix_feet(tile, ox, oz, st)
    _drop_pads(tile, ox, oz)
    _drop_legends(tile, ox, oz)


# ---- skBus ----------------------------------------------------------------------------------------------------------
SK_BUS_SHIFT = 2.0
SK_BUS_BLOCKS = [
    {"name": "Morningside Av - St Nicholas Av", "s0": 1040.1, "s1": 1138.0, "N": "offset", "S": "offset"},
    {"name": "St Nicholas Av - Frederick Douglass Blvd", "s0": 1177.3, "s1": 1275.1, "N": "offset", "S": "offset", "S0": 1217.0},
    {"name": "Frederick Douglass Blvd - Adam Clayton Powell Jr Blvd", "s0": 1314.4, "s1": 1543.8, "N": "offset", "S": "offset"},
    {"name": "Third Av - Second Av", "s0": 2796.3, "s1": 2971.4, "N": "none", "S": "keep"},
    {"name": "Park Av - Lexington Av", "s0": 2492.5, "s1": 2604.4, "N": "keep", "S": "strip", "aLayout": True},
]
_OLD = (5.05, 8.9)
_PARK_LINE = (6.45, 6.95)
_LANE_LINE = (3.05, 3.55)
_STRIP = (3.0, 7.0)
_RED_NEW = (8.70 - 3.36 - SK_BUS_SHIFT, 8.70 - SK_BUS_SHIFT)
_WIDEN = 0.10
_A_RANGES = ((1594.9, 1822.4), (1866.2, 2136.9), (2170.0, 2753.9))
_ADD_LEGENDS = (("St Nicholas Av - Frederick Douglass Blvd", 1, 1247.0, 1254.0, -26.3),)
_ADD_WORDS = ((1, 2055.9, 2058.9, 3.3, 6.75, -46.9), (1, 2059.8, 2062.9, 3.3, 6.75, -44.7))

_LEGEND_WINDOWS = [
    {"sg": -1, "s0": 1061.57, "s1": 1064.09, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1065.51, "s1": 1068.03, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1121.57, "s1": 1124.09, "b0": 3.55, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1125.51, "s1": 1128.03, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1198.65, "s1": 1201.17, "b0": 3.55, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1202.59, "s1": 1205.11, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1258.65, "s1": 1261.17, "b0": 3.55, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1262.59, "s1": 1265.11, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1347.38, "s1": 1349.91, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1351.32, "s1": 1353.85, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1407.38, "s1": 1409.91, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1411.32, "s1": 1413.85, "b0": 3.95, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1467.38, "s1": 1469.91, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1471.32, "s1": 1473.85, "b0": 3.95, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1527.38, "s1": 1529.91, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1531.32, "s1": 1533.85, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1625.93, "s1": 1628.46, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1629.87, "s1": 1632.4, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1685.93, "s1": 1688.46, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1689.87, "s1": 1692.4, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1745.93, "s1": 1748.46, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1749.87, "s1": 1752.4, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1805.93, "s1": 1808.46, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1809.87, "s1": 1812.4, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1880.45, "s1": 1882.98, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1884.39, "s1": 1886.92, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1940.45, "s1": 1942.98, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 1944.39, "s1": 1946.92, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2000.45, "s1": 2002.98, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2004.39, "s1": 2006.92, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2060.45, "s1": 2062.98, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2064.39, "s1": 2066.92, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2120.45, "s1": 2122.98, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2124.39, "s1": 2126.92, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2213.92, "s1": 2216.44, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2217.86, "s1": 2220.38, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2273.92, "s1": 2276.44, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2277.86, "s1": 2280.38, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2358.39, "s1": 2360.92, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2362.33, "s1": 2364.86, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2418.39, "s1": 2420.92, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2422.33, "s1": 2424.86, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2527.88, "s1": 2530.4, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2531.82, "s1": 2534.35, "b0": 3.95, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2587.88, "s1": 2590.4, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2591.82, "s1": 2594.34, "b0": 3.95, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2677.51, "s1": 2680.03, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2681.45, "s1": 2683.97, "b0": 3.95, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2737.51, "s1": 2740.03, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": -1, "s0": 2741.45, "s1": 2743.97, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1050.07, "s1": 1052.59, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1054.01, "s1": 1056.53, "b0": 3.55, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1110.07, "s1": 1112.59, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1114.01, "s1": 1116.53, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1220.97, "s1": 1223.49, "b0": 3.95, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1224.91, "s1": 1227.43, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1247.27, "s1": 1249.79, "b0": 3.95, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1251.21, "s1": 1253.73, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1324.32, "s1": 1326.85, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1328.26, "s1": 1330.79, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1384.32, "s1": 1386.85, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1388.26, "s1": 1390.79, "b0": 3.55, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1504.32, "s1": 1506.85, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1508.26, "s1": 1510.79, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1604.88, "s1": 1607.41, "b0": 3.95, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1608.82, "s1": 1611.35, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1664.88, "s1": 1667.41, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1668.82, "s1": 1671.35, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1724.88, "s1": 1727.41, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1728.82, "s1": 1731.35, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1784.88, "s1": 1787.41, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1788.82, "s1": 1791.35, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1876.13, "s1": 1878.66, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1880.07, "s1": 1882.6, "b0": 3.54, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1936.13, "s1": 1938.66, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1940.07, "s1": 1942.6, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 1996.13, "s1": 1998.66, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2056.13, "s1": 2058.66, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2060.07, "s1": 2062.6, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2116.13, "s1": 2118.66, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2120.07, "s1": 2122.6, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2179.98, "s1": 2182.5, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2183.92, "s1": 2186.44, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2239.98, "s1": 2242.5, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2243.92, "s1": 2246.44, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2337.73, "s1": 2340.25, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2341.67, "s1": 2344.19, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2397.73, "s1": 2400.25, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2401.67, "s1": 2404.19, "b0": 3.54, "b1": 6.49, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2646.79, "s1": 2649.31, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2650.73, "s1": 2653.25, "b0": 3.55, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2706.79, "s1": 2709.31, "b0": 3.96, "b1": 6.08, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2710.73, "s1": 2713.25, "b0": 3.55, "b1": 6.5, "lo": 3.34, "hi": 6.7},
    {"sg": 1, "s0": 2806.21, "s1": 2808.74, "b0": 5.96, "b1": 8.08, "lo": 5.34, "hi": 8.7},
    {"sg": 1, "s0": 2810.15, "s1": 2812.68, "b0": 5.54, "b1": 8.5, "lo": 5.34, "hi": 8.7},
    {"sg": 1, "s0": 2866.21, "s1": 2868.74, "b0": 5.96, "b1": 8.08, "lo": 5.34, "hi": 8.7},
    {"sg": 1, "s0": 2870.15, "s1": 2872.68, "b0": 5.54, "b1": 8.5, "lo": 5.34, "hi": 8.7},
    {"sg": 1, "s0": 2926.21, "s1": 2928.74, "b0": 5.96, "b1": 8.08, "lo": 5.34, "hi": 8.7},
    {"sg": 1, "s0": 2930.15, "s1": 2932.68, "b0": 5.54, "b1": 8.49, "lo": 5.34, "hi": 8.7},
]


def _frame_at(x: float, z: float, segs=_SEG) -> Optional[dict]:
    best = None
    bd = 40.0
    for x0, z0, ux, uz, L, s0 in segs:
        dx = x - x0
        dz = z - z0
        t = dx * ux + dz * uz
        if t < -2.0 or t > L + 2.0:
            continue
        b = dx * -uz + dz * ux
        ab = abs(b)
        if ab < bd:
            bd = ab
            best = {"s": s0 + max(0.0, min(L, t)), "b": b, "ux": ux, "uz": uz}
    return best


def _point_at(s: float):
    for x0, z0, ux, uz, L, s0 in _SEG:
        if s0 <= s <= s0 + L:
            return (x0 + ux * (s - s0), z0 + uz * (s - s0))
    return None


def _block_at(s: float):
    for k in SK_BUS_BLOCKS:
        if k["s0"] - 0.5 <= s <= k["s1"] + 0.5:
            return k
    return None


def _mode_of(k: dict, b: float) -> str:
    return k["S"] if b > 0.0 else k["N"]


def _band_s0(k: dict, sg: float) -> float:
    return k.get("S0", k["s0"]) if sg > 0.0 else k.get("N0", k["s0"])


for _k in SK_BUS_BLOCKS:
    _sm = (_k["s0"] + _k["s1"]) * 0.5
    _P = _point_at(_sm)
    _seg = next(s for s in _SEG if s[5] <= _sm <= s[5] + s[4])
    _k["F"] = {"x": _P[0], "z": _P[1], "ux": _seg[2], "uz": _seg[3], "sm": _sm}


def _box_of(s0: float, s1: float, m: float = 14.0):
    p = _point_at(s0)
    q = _point_at(s1)
    return (min(p[0], q[0]) - m, min(p[1], q[1]) - m, max(p[0], q[0]) + m, max(p[1], q[1]) + m)


_BOXES = [_box_of(k["s0"], k["s1"]) for k in SK_BUS_BLOCKS]
_ABOXES = [_box_of(a, b) for a, b in _A_RANGES]
_in_A = lambda s: any(a - 0.5 <= s <= b + 0.5 for a, b in _A_RANGES)

SK_BUSLANES = []
for _k in SK_BUS_BLOCKS:
    for _side in ("N", "S"):
        _md = _k[_side]
        _a_lay = _k.get("aLayout")
        _red = (
            [8.70 - 3.36 - SK_BUS_SHIFT, 8.70 - SK_BUS_SHIFT]
            if (_md == "offset" or (_md == "keep" and _a_lay))
            else ([5.34, 8.70] if _md == "keep" else None)
        )
        _kerb = None if (_md == "keep" and not _a_lay) else [6.70, 9.05]
        SK_BUSLANES.append({
            "name": _k["name"],
            "s0": _k.get("S0", _k["s0"]) if _side == "S" else _k.get("N0", _k["s0"]),
            "s1": _k["s1"],
            "side": _side,
            "mode": _md,
            "red": _red,
            "kerbLane": _kerb,
            "a": list(_point_at(_k["s0"])),
            "b": list(_point_at(_k["s1"])),
        })


def sk_bus_at(x: float, z: float) -> Optional[dict]:
    if not SK_BUS_ON:
        return None
    f = _frame_at(x, z)
    if not f:
        return None
    k = _block_at(f["s"])
    if not k:
        return None
    ab = abs(f["b"])
    side = "S" if f["b"] > 0.0 else "N"
    md0 = k[side]
    md = "none" if (md0 == "offset" and f["s"] < _band_s0(k, 1.0 if side == "S" else -1.0)) else md0
    if md == "keep" and not k.get("aLayout"):
        kind = "red" if 5.34 <= ab <= 9.05 else "lane"
    elif 6.70 <= ab <= 9.05:
        kind = "kerb"
    elif md in ("offset", "keep") and 3.34 <= ab < 6.70:
        kind = "red"
    else:
        kind = "lane"
    return {"s": f["s"], "b": f["b"], "side": side, "kind": kind, "block": k["name"]}


def _fS(F: dict, p) -> float:
    return F["sm"] + (p[0] - F["x"]) * F["ux"] + (p[2] - F["z"]) * F["uz"]


def _fB(F: dict, p) -> float:
    return (p[0] - F["x"]) * -F["uz"] + (p[2] - F["z"]) * F["ux"]


def _triW(a_list: list[float], o: int, ox: float, oz: float):
    return [
        [a_list[o] + ox, a_list[o + 1], a_list[o + 2] + oz],
        [a_list[o + 3] + ox, a_list[o + 4], a_list[o + 5] + oz],
        [a_list[o + 6] + ox, a_list[o + 7], a_list[o + 8] + oz],
    ]


def _emit(P, out: list[float], ox: float, oz: float) -> None:
    A = P[0]
    for i in range(1, len(P) - 1):
        B = P[i]
        C = P[i + 1]
        if abs((B[0] - A[0]) * (C[2] - A[2]) - (B[2] - A[2]) * (C[0] - A[0])) < 2e-6:
            continue
        out.extend((A[0] - ox, A[1], A[2] - oz, B[0] - ox, B[1], B[2] - oz, C[0] - ox, C[1], C[2] - oz))


def _overlaps_band(T, k: dict, sg: float) -> bool:
    F = k["F"]
    ss = [_fS(F, p) for p in T]
    bs = [sg * _fB(F, p) for p in T]
    return max(ss) > _band_s0(k, sg) and min(ss) < k["s1"] and max(bs) > _RED_NEW[0] and min(bs) < _RED_NEW[1]


def _split_band(T, k: dict, sg: float, inside: list[float], outside: list[float], ox: float, oz: float) -> None:
    F = k["F"]
    fa = lambda p: _fS(F, p)
    fb = lambda p: sg * _fB(F, p)
    a0 = _band_s0(k, sg)
    inn = _clip_rect(T, fa, fb, a0, k["s1"], _RED_NEW[0], _RED_NEW[1])
    if len(inn) > 2:
        _emit(inn, inside, ox, oz)
    for P in _subtract_rect(T, fa, fb, a0, k["s1"], _RED_NEW[0], _RED_NEW[1]):
        _emit(P, outside, ox, oz)


def _legend_windows(tile, ox: float, oz: float, wins: list[dict]) -> None:
    wins.sort(key=lambda w: (w["sg"], w["s0"]))
    words: list[dict] = []
    for w in wins:
        if words:
            last = words[-1]
            if last["sg"] == w["sg"] and w["s0"] <= last["s1"] + 0.4 and w["b0"] <= last["b1"] + 0.6 and w["b1"] >= last["b0"] - 0.6:
                if w["s1"] > last["s1"]:
                    last["s1"] = w["s1"]
                if w["b0"] < last["b0"]:
                    last["b0"] = w["b0"]
                if w["b1"] > last["b1"]:
                    last["b1"] = w["b1"]
                continue
        words.append(dict(w))

    rects = []
    for w in words:
        sm = (w["s0"] + w["s1"]) * 0.5
        P = _point_at(sm)
        seg = next((s for s in _SEG if s[5] <= sm <= s[5] + s[4]), None)
        if not P or not seg:
            continue
        r = {
            "F": {"x": P[0], "z": P[1], "ux": seg[2], "uz": seg[3], "sm": sm},
            "sg": w["sg"],
            "s0": w["s0"] - 0.30,
            "s1": w["s1"] + 0.30,
            "b0": max(w["lo"] + 0.15, w["b0"] - 0.25),
            "b1": min(w["hi"] - 0.15, w["b1"] + 0.25),
        }
        if r["b1"] > r["b0"] + 0.3 and r["s1"] - r["s0"] < 8.0:
            rects.append(r)
    if not rects:
        return

    S_dict = tile["S"]
    red = S_dict.get("busred")
    if red is None or len(red) < 9:
        return
    red_list = red.tolist()
    keep: list[float] = []
    asph: list[float] = []
    for o in range(0, len(red_list) - 8, 9):
        T = _triW(red_list, o, ox, oz)
        pieces = [T]
        cut = False
        for r in rects:
            F = r["F"]
            fa = lambda p, F=F: _fS(F, p)
            fb = lambda p, F=F, sg=r["sg"]: sg * _fB(F, p)
            nxt = []
            for P in pieces:
                as_v = [fa(p) for p in P]
                cs_v = [fb(p) for p in P]
                if max(as_v) <= r["s0"] or min(as_v) >= r["s1"] or max(cs_v) <= r["b0"] or min(cs_v) >= r["b1"]:
                    nxt.append(P)
                    continue
                inn = _clip_rect(P, fa, fb, r["s0"], r["s1"], r["b0"], r["b1"])
                if len(inn) > 2 and abs(_poly_area_xz(inn)) > 1e-4:
                    _emit(inn, asph, ox, oz)
                    nxt.extend(_subtract_rect(P, fa, fb, r["s0"], r["s1"], r["b0"], r["b1"]))
                    cut = True
                else:
                    nxt.append(P)
            pieces = nxt
        if not cut:
            keep.extend(red_list[o : o + 9])
            continue
        for P in pieces:
            _emit(P, keep, ox, oz)
    S_dict["busred"] = np.array(keep, dtype=np.float32)
    a = S_dict.get("asphalt")
    if asph:
        aa = np.array(asph, dtype=np.float32)
        S_dict["asphalt"] = np.concatenate((a, aa)) if a is not None and len(a) else aa


def _repaint_bus(tile, ox: float, oz: float) -> None:
    if not SK_BUS_ON or not tile or not tile.get("S"):
        return
    hit_t = lambda B: ox < B[2] and ox + 512.0 > B[0] and oz < B[3] and oz + 512.0 > B[1]
    if not any(hit_t(B) for B in _BOXES) and not any(hit_t(B) for B in _ABOXES):
        return
    segs = [
        (x0, z0, ux, uz, L, s0)
        for x0, z0, ux, uz, L, s0 in _SEG
        if max(x0, x0 + ux * L) > ox - 60.0
        and min(x0, x0 + ux * L) < ox + 572.0
        and max(z0, z0 + uz * L) > oz - 60.0
        and min(z0, z0 + uz * L) < oz + 572.0
    ]
    frame_at = lambda x, z: _frame_at(x, z, segs)
    S_dict = tile["S"]

    red = S_dict.get("busred")
    if red is not None and len(red) >= 9:
        red_list = red.tolist()
        keep_red: list[float] = []
        to_asph: list[float] = []
        to_red: list[float] = []
        bands: list[tuple[dict, float]] = []
        n_red = 0
        for o in range(0, len(red_list) - 8, 9):
            T = _triW(red_list, o, ox, oz)
            cx = (T[0][0] + T[1][0] + T[2][0]) / 3.0
            cz = (T[0][2] + T[1][2] + T[2][2]) / 3.0
            f = frame_at(cx, cz)
            k = _block_at(f["s"]) if f else None
            b = _fB(k["F"], (cx, 0.0, cz)) if k else 0.0
            md = _mode_of(k, b) if k else "keep"
            band = _STRIP if md == "strip" else _OLD
            if not k or md == "keep" or abs(b) < band[0] or abs(b) > band[1]:
                keep_red.extend(red_list[o : o + 9])
                continue
            n_red += 1
            if md != "offset":
                _emit(T, to_asph, ox, oz)
                continue
            sg = 1.0 if b > 0.0 else -1.0
            if not any(qk is k and qsg == sg for qk, qsg in bands):
                bands.append((k, sg))
            _split_band(T, k, sg, to_red, to_asph, ox, oz)
        if n_red:
            asp = S_dict.get("asphalt")
            keep_a: list[float] = []
            if asp is not None:
                asp_list = asp.tolist()
                for o in range(0, len(asp_list) - 8, 9):
                    T = _triW(asp_list, o, ox, oz)
                    hit = [(k, sg) for k, sg in bands if _overlaps_band(T, k, sg)]
                    if not hit:
                        keep_a.extend(asp_list[o : o + 9])
                        continue
                    pieces = [T]
                    for k, sg in hit:
                        nxt = []
                        F = k["F"]
                        fa = lambda p, F=F: _fS(F, p)
                        fb = lambda p, F=F, sg=sg: sg * _fB(F, p)
                        a0 = _band_s0(k, sg)
                        for P in pieces:
                            inn = _clip_rect(P, fa, fb, a0, k["s1"], _RED_NEW[0], _RED_NEW[1])
                            if len(inn) > 2 and abs(_poly_area_xz(inn)) > 1e-4:
                                _emit(inn, to_red, ox, oz)
                                nxt.extend(_subtract_rect(P, fa, fb, a0, k["s1"], _RED_NEW[0], _RED_NEW[1]))
                            else:
                                nxt.append(P)
                        pieces = nxt
                    for P in pieces:
                        _emit(P, keep_a, ox, oz)
            S_dict["busred"] = np.array(keep_red + to_red, dtype=np.float32)
            S_dict["asphalt"] = np.array(keep_a + to_asph, dtype=np.float32)

    wins: list[dict] = []
    pw = S_dict.get("paintW")
    if pw is not None and len(pw) >= 9:
        pw_list = pw.tolist()
        n = len(pw_list) // 9
        par = list(range(n))

        def find(i: int) -> int:
            while par[i] != i:
                par[i] = par[par[i]]
                i = par[i]
            return i

        near = [False] * n
        for t in range(n):
            o = t * 9
            x = (pw_list[o] + pw_list[o + 3] + pw_list[o + 6]) / 3.0 + ox
            z = (pw_list[o + 2] + pw_list[o + 5] + pw_list[o + 8]) / 3.0 + oz
            if any(B[0] < x < B[2] and B[1] < z < B[3] for B in _BOXES) or any(
                B[0] < x < B[2] and B[1] < z < B[3] for B in _ABOXES
            ):
                near[t] = True
        vmap: dict[tuple[int, int], int] = {}
        for t in range(n):
            if not near[t]:
                continue
            for v in range(3):
                vo = t * 9 + v * 3
                key = (round(pw_list[vo] * 100.0), round(pw_list[vo + 2] * 100.0))
                u = vmap.get(key)
                if u is None:
                    vmap[key] = t
                else:
                    a_r, b_r = find(t), find(u)
                    if a_r != b_r:
                        par[a_r] = b_r
        groups: dict[int, list[int]] = {}
        for t in range(n):
            if near[t]:
                groups.setdefault(find(t), []).append(t)

        verdict = [0] * n
        shift: dict[int, tuple[float, float]] = {}
        widen: dict[int, tuple[float, tuple[float, float]]] = {}
        copies: list[tuple[list[int], tuple[float, float]]] = []
        cut_from: dict[int, float] = {}
        changed = False

        for g in groups.values():
            s_sum = 0.0
            bmin = smin = 1e9
            bmax = smax = -1e9
            sides = 0
            cnt = 0
            f0 = None
            bad = False
            for t in g:
                for v in range(3):
                    vo = t * 9 + v * 3
                    f = frame_at(pw_list[vo] + ox, pw_list[vo + 2] + oz)
                    if not f:
                        bad = True
                        break
                    s_sum += f["s"]
                    cnt += 1
                    if f0 is None:
                        f0 = f
                    if f["s"] < smin:
                        smin = f["s"]
                    if f["s"] > smax:
                        smax = f["s"]
                    ab = abs(f["b"])
                    if ab < bmin:
                        bmin = ab
                    if ab > bmax:
                        bmax = ab
                    sides |= 1 if f["b"] > 0.0 else 2
                if bad:
                    break
            if bad or not cnt or sides == 3 or f0 is None:
                continue
            letter = 0.8 <= (smax - smin) <= 3.5 and (bmax - bmin) >= 0.12
            sgw = 1 if f0["b"] > 0.0 else -1
            s_avg = s_sum / cnt
            k0 = _block_at(s_avg)
            thin_inner = lambda lo, hi: bmin >= lo and bmax <= hi and (bmax - bmin) < 0.25
            k = k0 if (k0 and not (k0.get("aLayout") and _mode_of(k0, f0["b"]) == "keep")) else None
            b_sgn = 1.0 if f0["b"] > 0.0 else -1.0
            inward = (b_sgn * f0["uz"] * _WIDEN, -b_sgn * f0["ux"] * _WIDEN)

            if k is None:
                if _in_A(s_avg) and thin_inner(3.1, 3.45):
                    changed = True
                    mid_b = (bmin + bmax) * 0.5
                    for t in g:
                        widen[t] = (mid_b, inward)
                if _in_A(s_avg) and letter and bmin >= 3.3 and bmax <= 6.75:
                    wins.append({"sg": sgw, "s0": smin, "s1": smax, "b0": bmin, "b1": bmax, "lo": 3.34, "hi": 6.70})
                continue

            md = _mode_of(k, f0["b"])
            if md == "strip":
                if thin_inner(3.1, 3.45):
                    changed = True
                    mid_b = (bmin + bmax) * 0.5
                    for t in g:
                        widen[t] = (mid_b, inward)
                elif letter and bmin >= 3.3 and bmax <= 6.75:
                    changed = True
                    for t in g:
                        verdict[t] = 2
                continue
            if md == "keep":
                if letter and bmin >= 5.3 and bmax <= 8.75:
                    wins.append({"sg": sgw, "s0": smin, "s1": smax, "b0": bmin, "b1": bmax, "lo": 5.34, "hi": 8.70})
                if bmin >= _PARK_LINE[0] and bmax <= _PARK_LINE[1] and (bmax - bmin) < 0.3:
                    changed = True
                    for t in g:
                        verdict[t] = 2
                continue

            vd = 0
            if bmin >= _PARK_LINE[0] and bmax <= _PARK_LINE[1] and (bmax - bmin) < 0.3:
                vd = 0
            elif bmin >= _OLD[0] and bmax <= _OLD[1]:
                vd = 1 if md == "offset" else 2
            elif bmin >= _LANE_LINE[0] and bmax <= _LANE_LINE[1] and (bmax - bmin) < 0.3:
                vd = 2 if (md == "offset" and smax > _band_s0(k, sgw) + 0.5) else 0
            if vd == 1 and letter and smax <= _band_s0(k, sgw) + 0.5:
                vd = 2
            if not vd:
                continue

            changed = True
            sg_sh = -1.0 if f0["b"] > 0.0 else 1.0
            F = k["F"]
            sh_vec = (sg_sh * -F["uz"] * SK_BUS_SHIFT, sg_sh * F["ux"] * SK_BUS_SHIFT)
            for t in g:
                verdict[t] = vd
                if vd == 1:
                    shift[t] = sh_vec
            if vd == 1 and letter:
                wins.append({"sg": sgw, "s0": smin, "s1": smax, "b0": bmin - SK_BUS_SHIFT, "b1": bmax - SK_BUS_SHIFT, "lo": 3.34, "hi": 6.70})
                for name_al, side_al, c0, c1, ds in _ADD_LEGENDS:
                    if name_al != k["name"] or side_al != sgw or smin < c0 or smax > c1:
                        continue
                    d_vec = (sg_sh * -F["uz"] * SK_BUS_SHIFT + F["ux"] * ds, sg_sh * F["ux"] * SK_BUS_SHIFT + F["uz"] * ds)
                    copies.append((g, d_vec))
                    wins.append({"sg": sgw, "s0": smin + ds, "s1": smax + ds, "b0": bmin - SK_BUS_SHIFT, "b1": bmax - SK_BUS_SHIFT, "lo": 3.34, "hi": 6.70})
            if vd == 1 and thin_inner(5.1, 5.45):
                mid_b = (bmin + bmax) * 0.5
                for t in g:
                    widen[t] = (mid_b, inward)
                a0 = _band_s0(k, sgw)
                if a0 > k["s0"] + 0.5:
                    for t in g:
                        cut_from[t] = a0

        if changed:
            out = []
            for t in range(n):
                if verdict[t] == 2:
                    continue
                d = shift.get(t) if verdict[t] == 1 else None
                w = widen.get(t)
                tri = []
                for v in range(3):
                    vo = t * 9 + v * 3
                    x = pw_list[vo] + (d[0] if d else 0.0)
                    z = pw_list[vo + 2] + (d[1] if d else 0.0)
                    if w is not None:
                        f = frame_at(pw_list[vo] + ox, pw_list[vo + 2] + oz)
                        if f and abs(f["b"]) < w[0]:
                            x += w[1][0]
                            z += w[1][1]
                    tri.append([x + ox, pw_list[vo + 1], z + oz])
                a0 = cut_from.get(t)
                if a0 is not None:
                    blk = _block_at(a0)
                    if blk:
                        q = _clip_half(tri, lambda p, F=blk["F"], a0=a0: a0 - _fS(F, p))
                        if len(q) > 2:
                            _emit(q, out, ox, oz)
                        continue
                for pt in tri:
                    out.extend((pt[0] - ox, pt[1], pt[2] - oz))
            for g, d in copies:
                for t in g:
                    for v in range(3):
                        vo = t * 9 + v * 3
                        out.extend((pw_list[vo] + d[0], pw_list[vo + 1], pw_list[vo + 2] + d[1]))
            S_dict["paintW"] = np.array(out, dtype=np.float32)

    all_w = wins + [
        dict(w)
        for w in _LEGEND_WINDOWS
        if (p := _point_at((w["s0"] + w["s1"]) * 0.5)) is not None
        and (ox - 40.0 < p[0] < ox + 552.0)
        and (oz - 40.0 < p[1] < oz + 552.0)
    ]
    if all_w and S_dict.get("busred") is not None:
        _legend_windows(tile, ox, oz, all_w)


def _add_words(tile, ox: float, oz: float) -> None:
    if not SK_BUS_ON or not tile or not tile.get("S"):
        return
    S_dict = tile["S"]
    a = S_dict.get("paintW")
    if a is None or len(a) < 9:
        return
    a_list = a.tolist()
    n = len(a_list) // 9
    add: list[float] = []
    for sg, s0, s1, b0, b1, ds in _ADD_WORDS:
        p = _point_at((s0 + s1) * 0.5)
        q = _point_at((s0 + s1) * 0.5 + ds)
        if not p or not q or not (ox <= p[0] < ox + 512.0 and oz <= p[1] < oz + 512.0):
            continue
        dx = q[0] - p[0]
        dz = q[1] - p[1]
        for t in range(n):
            o = t * 9
            x = (a_list[o] + a_list[o + 3] + a_list[o + 6]) / 3.0 + ox
            z = (a_list[o + 2] + a_list[o + 5] + a_list[o + 8]) / 3.0 + oz
            if abs(x - p[0]) > 8.0 or abs(z - p[1]) > 8.0:
                continue
            f = _frame_at(x, z)
            if not f or f["s"] < s0 or f["s"] > s1 or (1 if f["b"] > 0.0 else (-1 if f["b"] < 0.0 else 0)) != sg or abs(f["b"]) < b0 or abs(f["b"]) > b1:
                continue
            L = max(
                math.hypot(a_list[o + v * 3] - a_list[o + ((v + 1) % 3) * 3], a_list[o + v * 3 + 2] - a_list[o + ((v + 1) % 3) * 3 + 2])
                for v in range(3)
            )
            if L > 3.0:
                continue
            for v in range(3):
                vo = o + v * 3
                add.extend((a_list[vo] + dx, a_list[vo + 1], a_list[vo + 2] + dz))
    if add:
        S_dict["paintW"] = np.concatenate((a, np.array(add, dtype=np.float32)))


def apply(tile, ox: float, oz: float) -> None:
    if not _ON:
        return
    _fix_compiled(tile, ox, oz)
    _repaint_bus(tile, ox, oz)
    _add_words(tile, ox, oz)
