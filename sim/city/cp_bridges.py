"""CP34 bridges ground-grading helpers (gapGrade & bowBanks)."""

from __future__ import annotations

import math

import numpy as np

from core.env.runtime import flag_on
from sim.city.cp_landmarks_kit import BOW, GAP, bow_deck_y, gap_walk_y


CPB33 = flag_on("cpb33", True)
CPB34 = CPB33 and flag_on("cpb34", True)

_GRADE_KINDS = ("grass", "grassU", "path", "sidewalk", "gravel", "plaza", "brick")
_GRADE_OFF = {"path": 0.03, "sidewalk": 0.03, "gravel": 0.03, "plaza": 0.03, "brick": 0.03}
_GRADE_S = 0.46
_GRADE_SU = 0.42
_GRADE_KN = 0.9
_GRADE_DU = 0.8
_GRADE_DW = 0.6
_GRADE_WMAX = 15.0


def _sstep(a: float, b: float, x: float) -> float:
    t = min(1.0, max(0.0, (x - a) / (b - a)))
    return t * t * (3.0 - 2.0 * t)


def _smax(a: float, b: float, k: float) -> float:
    return 0.5 * (a + b + math.sqrt((a - b) * (a - b) + k * k))


def gap_grade_y(u: float, w: float, y: float, W: float, gW: float, gE: float) -> float:
    G = GAP
    S = _GRADE_S
    PW = G["W2"] - 0.25
    a = abs(u)
    aw = abs(w)
    E = G["HALF"] + G["RAMP"]
    if a > E + 5.0 or aw > _GRADE_WMAX:
        return y
    d = max(0.0, aw - PW)
    kn = _GRADE_KN * min(1.0, d / 1.2)
    if a >= G["HALF"] - 0.6:
        p = gap_walk_y(u, W, gW, gE) - 0.035
        k = 1.0 - _sstep(E, E + 5.0, a)
        yc = p if d <= 0.0 else _smax(y, p - S * d, kn)
        return y + (yc - y) * k * (1.0 - _sstep(_GRADE_WMAX - 3.0, _GRADE_WMAX, aw))
    if aw < G["W2"]:
        return y
    sg = 1.0 if u > 0 else (-1.0 if u < 0 else 0.0)
    p0 = gap_walk_y(sg * (G["HALF"] - 0.6), W, gW, gE) - 0.035
    t = p0 - S * d - _GRADE_SU * (G["HALF"] - 0.6 - a)
    return y + (_smax(y, t, kn) - y) * _sstep(7.7, 10.4, a) * (1.0 - _sstep(_GRADE_WMAX - 3.0, _GRADE_WMAX, aw))


def _cut_poly(poly: list[list[float]], i: int, c: float):
    lo: list[list[float]] = []
    hi: list[list[float]] = []
    n = len(poly)
    for k in range(n):
        P = poly[k]
        Q = poly[(k + 1) % n]
        p = P[i] - c
        q = Q[i] - c
        if p <= 0.0:
            lo.append(P)
        if p >= 0.0:
            hi.append(P)
        if (p < 0.0 and q > 0.0) or (p > 0.0 and q < 0.0):
            t = p / (p - q)
            X = [P[0] + (Q[0] - P[0]) * t, P[1] + (Q[1] - P[1]) * t, P[2] + (Q[2] - P[2]) * t]
            lo.append(X)
            hi.append(X)
    return (lo if len(lo) > 2 else None, hi if len(hi) > 2 else None)


def gap_grade(tile, ox: float, oz: float, W: float, gW: float, gE: float, water_at):
    if not CPB34 or not tile or not tile.get("S"):
        return 0
    S_dict = tile["S"]
    G = GAP
    cx, cz = G["C"]
    ax, az = G["A"]
    E = G["HALF"] + G["RAMP"] + 5.0
    WM = _GRADE_WMAX
    du = _GRADE_DU
    dw = _GRADE_DW

    def to_uw(x: float, z: float) -> tuple[float, float]:
        dx = x - cx
        dz = z - cz
        return (dx * ax + dz * az, -dx * az + dz * ax)

    def wdist(x: float, z: float) -> float:
        if not water_at:
            return 7.0
        if water_at(x, z, 0.0) is not None:
            return 0.0
        for d in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0):
            if water_at(x, z, -d) is not None:
                return d
        return 7.0

    def graded(u: float, w: float, y: float, off: float) -> float:
        g = gap_grade_y(u, w, y - off, W, gW, gE) + off
        if abs(g - y) < 1e-4:
            return y
        x = cx + ax * u - az * w
        z = cz + az * u + ax * w
        k = max(
            _sstep(0.5, 6.0, wdist(x, z)),
            (1.0 - _sstep(0.0, 1.2, abs(w) - (G["W2"] - 0.25))) if abs(u) >= G["HALF"] - 0.6 else 0.0,
        )
        return y + (g - y) * k

    tris = 0
    moved = 0
    for kind in _GRADE_KINDS:
        a = S_dict.get(kind)
        if a is None or len(a) < 9:
            continue
        off = _GRADE_OFF.get(kind, 0.0)
        out: list[float] = []
        hit = False
        a_list = a.tolist()
        for o in range(0, len(a_list) - 8, 9):
            P = []
            for k in (0, 3, 6):
                u, w = to_uw(a_list[o + k] + ox, a_list[o + k + 2] + oz)
                P.append([u, a_list[o + k + 1], w])
            u0 = min(P[0][0], P[1][0], P[2][0])
            u1 = max(P[0][0], P[1][0], P[2][0])
            w0 = min(P[0][2], P[1][2], P[2][2])
            w1 = max(P[0][2], P[1][2], P[2][2])
            if u1 < -E or u0 > E or w1 < -WM or w0 > WM or (u0 > -7.6 and u1 < 7.6):
                out.extend(a_list[o : o + 9])
                continue
            hit = True
            polys = [P]
            ku = math.ceil(max(u0, -E) / du)
            u_lim = min(u1, E)
            while ku * du < u_lim:
                nxt = []
                for q in polys:
                    lo, hi = _cut_poly(q, 0, ku * du)
                    if lo:
                        nxt.append(lo)
                    if hi:
                        nxt.append(hi)
                polys = nxt
                ku += 1
            kw = math.ceil(max(w0, -WM) / dw)
            w_lim = min(w1, WM)
            while kw * dw < w_lim:
                nxt = []
                for q in polys:
                    lo, hi = _cut_poly(q, 2, kw * dw)
                    if lo:
                        nxt.append(lo)
                    if hi:
                        nxt.append(hi)
                polys = nxt
                kw += 1
            for q in polys:
                V = []
                for u, y, w in q:
                    g = graded(u, w, y, off)
                    if g != y:
                        moved += 1
                    V.append((cx + ax * u - az * w - ox, g, cz + az * u + ax * w - oz))
                for i in range(1, len(V) - 1):
                    out.extend((*V[0], *V[i], *V[i + 1]))
                    tris += 1
        if hit:
            S_dict[kind] = np.array(out, dtype=np.float32)

    T = S_dict.get("terrain")
    res = tile["header"].get("res") if tile.get("header") else None
    if T is not None and res:
        n = res + 1
        st = 512.0 / res
        for j in range(n):
            z = oz + j * st
            for i in range(n):
                x = ox + i * st
                u, w = to_uw(x, z)
                if abs(u) > E or abs(w) > WM:
                    continue
                idx = j * n + i
                ti = float(T[idx])
                lo = float("inf")
                for eu, ew in ((0.0, 0.0), (st, 0.0), (-st, 0.0), (0.0, st), (0.0, -st)):
                    val = gap_grade_y(u + eu, w + ew, ti + 0.27, W, gW, gE) - 0.27 - 0.05
                    if val < lo:
                        lo = val
                if lo < ti:
                    T[idx] = lo
    return {"tris": tris, "moved": moved}


_BOW_DROP_KINDS = (
    "sidewalk", "asphalt", "gutter", "curb", "paintW", "paintY",
    "paintG", "warn", "warnIron", "busred", "grass", "grassU",
)
_BOW_COVER_KINDS = ("grass", "grassU", "sidewalk", "path", "plaza", "brick", "gravel", "asphalt")


def bow_banks(tile, ox: float, oz: float, W: float, gS: float, gN: float, water_at) -> int:
    if not CPB34 or not tile or not tile.get("S") or not water_at:
        return 0
    S_dict = tile["S"]
    B = BOW
    cx, cz = B["C"]
    ax, az = B["A"]
    U0 = B["IRON"] - 1.0
    U1 = B["END"] + 6.0
    W0 = B["RAIL"] + 0.2
    W1 = 10.0

    def to_uw(x: float, z: float) -> tuple[float, float]:
        dx = x - cx
        dz = z - cz
        return (dx * ax + dz * az, -dx * az + dz * ax)

    def in_box(u: float, w: float) -> bool:
        return U0 < abs(u) < U1 and W0 < abs(w) < W1

    n = 0
    for kind in _BOW_DROP_KINDS:
        a = S_dict.get(kind)
        if a is None or len(a) < 9:
            continue
        lawn = kind in ("grass", "grassU")
        keep: list[float] = []
        a_list = a.tolist()
        for o in range(0, len(a_list) - 8, 9):
            x = (a_list[o] + a_list[o + 3] + a_list[o + 6]) / 3.0 + ox
            z = (a_list[o + 2] + a_list[o + 5] + a_list[o + 8]) / 3.0 + oz
            u, w = to_uw(x, z)
            drop_tri = False
            if in_box(u, w):
                if not lawn:
                    drop_tri = True
                else:
                    ym = (a_list[o + 1] + a_list[o + 4] + a_list[o + 7]) / 3.0
                    g_end = gS if u < 0.0 else gN
                    if ym < g_end - 0.2 and water_at(x, z, -6.0) is not None:
                        whole = all(
                            in_box(*to_uw(a_list[o + k] + ox, a_list[o + k + 2] + oz))
                            for k in (0, 3, 6)
                        )
                        if whole:
                            e1x = a_list[o + 3] - a_list[o]
                            e1y = a_list[o + 4] - a_list[o + 1]
                            e1z = a_list[o + 5] - a_list[o + 2]
                            e2x = a_list[o + 6] - a_list[o]
                            e2y = a_list[o + 7] - a_list[o + 1]
                            e2z = a_list[o + 8] - a_list[o + 2]
                            nx_v = e1y * e2z - e1z * e2y
                            ny_v = e1z * e2x - e1x * e2z
                            nz_v = e1x * e2y - e1y * e2x
                            ll = math.sqrt(nx_v * nx_v + ny_v * ny_v + nz_v * nz_v)
                            if ll > 1e-9 and abs(ny_v) / ll > 0.996:
                                drop_tri = True
            if drop_tri:
                n += 1
            else:
                keep.extend(a_list[o : o + 9])
        if len(keep) != len(a_list):
            S_dict[kind] = np.array(keep, dtype=np.float32)

    tris = []
    pts = []
    for kind in _BOW_COVER_KINDS:
        a = S_dict.get(kind)
        if a is None or len(a) < 9:
            continue
        a_list = a.tolist()
        is_gp = kind in ("grass", "path")
        for o in range(0, len(a_list) - 8, 9):
            P = []
            for k in (0, 3, 6):
                uk, wk = to_uw(a_list[o + k] + ox, a_list[o + k + 2] + oz)
                P.append((uk, a_list[o + k + 1], wk))
            um = (P[0][0] + P[1][0] + P[2][0]) / 3.0
            wm = (P[0][2] + P[1][2] + P[2][2]) / 3.0
            if abs(um) < U0 - 4.0 or abs(um) > U1 + 4.0 or abs(wm) > W1 + 4.0:
                continue
            tris.append(P)
            if is_gp:
                pts.append((um, (P[0][1] + P[1][1] + P[2][1]) / 3.0, wm))

    def covered(u: float, w: float) -> bool:
        for P in tris:
            p0, p1, p2 = P
            d1 = (u - p0[0]) * (p1[2] - p0[2]) - (p1[0] - p0[0]) * (w - p0[2])
            d2 = (u - p1[0]) * (p2[2] - p1[2]) - (p2[0] - p1[0]) * (w - p1[2])
            d3 = (u - p2[0]) * (p0[2] - p2[2]) - (p0[0] - p2[0]) * (w - p2[2])
            if not ((d1 < 0.0 or d2 < 0.0 or d3 < 0.0) and (d1 > 0.0 or d2 > 0.0 or d3 > 0.0)):
                return True
        return False

    def sdist(x: float, z: float) -> float:
        wet = water_at(x, z, 0.0) is not None
        a, b = 0.0, 5.0
        if (water_at(x, z, b) is not None) if wet else (water_at(x, z, -b) is None):
            return -b if wet else b
        for _ in range(7):
            m = (a + b) * 0.5
            cond = (water_at(x, z, m) is not None) if wet else (water_at(x, z, -m) is None)
            if cond:
                a = m
            else:
                b = m
        mid = (a + b) * 0.5
        return -mid if wet else mid

    def h_at(u: float, w: float) -> float:
        x = cx + ax * u - az * w
        z = cz + az * u + ax * w
        d = sdist(x, z)
        g = (gS if u < 0.0 else gN) - 0.03
        lo = W - 0.25
        if d <= 0.0:
            return max(lo - 0.6, lo + d * 0.5)
        t = min(1.0, d / 4.5)
        yA = lo + (g - lo) * (1.0 - (1.0 - t) * (1.0 - t))
        sw = 0.0
        sy = 0.0
        for pu, py, pw in pts:
            d2 = (pu - u) ** 2 + (pw - w) ** 2
            if d2 > 9.0:
                continue
            k = math.exp(-d2 / 1.2)
            sw += k
            sy += k * py
        if sw < 1e-4:
            return yA - 0.03
        tI = (1.0 - math.exp(-1.5 * sw)) * _sstep(0.5, 2.5, d)
        return (yA + (sy / sw - yA) * tI) - 0.03

    fill: list[float] = []
    du = 0.7
    dw = 0.7
    cells = 0
    for sg in (-1.0, 1.0):
        for sd in (-1.0, 1.0):
            nu = math.ceil((U1 - U0) / du)
            nw = math.ceil((W1 - W0) / dw)
            H = []
            for i in range(nu + 1):
                row = []
                u = sg * (U0 + (U1 - U0) * i / nu)
                for j in range(nw + 1):
                    w = sd * (W0 + (W1 - W0) * j / nw)
                    row.append((u, h_at(u, w), w))
                H.append(row)
            for i in range(nu):
                um = sg * (U0 + (U1 - U0) * (i + 0.5) / nu)
                for j in range(nw):
                    wm = sd * (W0 + (W1 - W0) * (j + 0.5) / nw)
                    xm = cx + ax * um - az * wm
                    zm = cz + az * um + ax * wm
                    if water_at(xm, zm, 1.2) is not None or covered(um, wm):
                        continue
                    q = [
                        (cx + ax * u - az * w - ox, y, cz + az * u + ax * w - oz)
                        for u, y, w in (H[i][j], H[i + 1][j], H[i + 1][j + 1], H[i][j + 1])
                    ]
                    up = (q[1][0] - q[0][0]) * (q[2][2] - q[0][2]) - (q[1][2] - q[0][2]) * (q[2][0] - q[0][0]) < 0.0
                    if up:
                        fill.extend((*q[0], *q[1], *q[2], *q[0], *q[2], *q[3]))
                    else:
                        fill.extend((*q[0], *q[2], *q[1], *q[0], *q[3], *q[2]))
                    cells += 1
    if fill:
        g = S_dict.get("grass")
        fa = np.array(fill, dtype=np.float32)
        S_dict["grass"] = np.concatenate((g, fa)) if g is not None and len(g) else fa
    return n + cells
