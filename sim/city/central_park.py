"""CP32 — Central Park orchestrator for tile apply, water, keep-out, promenades, and seats."""

from __future__ import annotations

import math

import numpy as np

from core.env.runtime import flag_on
from sim.city import cp_bethesda as bethesda
from sim.city import cp_land as land
from sim.city import cp_landmarks as landmarks
from sim.city.cp_relief import CP_RELIEF_BOX, cp_bridge_relief, cp_ha_tile, cp_relief, cp_relief_ready
from sim.world.height_authority import HA_P1, ha_tile_hit


CP32 = flag_on("cp32", True)
BOX = (-960.0, -2000.0, 1900.0, 2150.0)
GROUND = (
    "asphalt", "sidewalk", "curb", "paintW", "paintY", "grass", "path",
    "paintG", "brick", "gutter", "busred", "warn", "warnIron", "grassU", "plaza", "gravel",
)

_PARTS = (land, bethesda, landmarks)


def cp_tile_hit(ox: float, oz: float) -> bool:
    return CP32 and ox < BOX[2] and ox + 512.0 > BOX[0] and oz < BOX[3] and oz + 512.0 > BOX[1]


def cp_lift(x: float, z: float) -> float:
    return cp_relief(x, z) if (CP32 and not HA_P1) else 0.0


def _cut(poly: list[list[float]], ax: int, c: float):
    lo: list[list[float]] = []
    hi: list[list[float]] = []
    n = len(poly)
    for k in range(n):
        P = poly[k]
        Q = poly[(k + 1) % n]
        p = P[ax] - c
        q = Q[ax] - c
        if p <= 0.0:
            lo.append(P)
        if p >= 0.0:
            hi.append(P)
        if (p < 0.0 and q > 0.0) or (p > 0.0 and q < 0.0):
            t = p / (p - q)
            I = [P[0] + (Q[0] - P[0]) * t, P[1] + (Q[1] - P[1]) * t, P[2] + (Q[2] - P[2]) * t]
            lo.append(I)
            hi.append(I)
    return lo, hi


def _cut_d(poly: list[list[float]], c: float):
    lo: list[list[float]] = []
    hi: list[list[float]] = []
    n = len(poly)
    for k in range(n):
        P = poly[k]
        Q = poly[(k + 1) % n]
        p = P[0] - P[2] - c
        q = Q[0] - Q[2] - c
        if p <= 0.0:
            lo.append(P)
        if p >= 0.0:
            hi.append(P)
        if (p < 0.0 and q > 0.0) or (p > 0.0 and q < 0.0):
            t = p / (p - q)
            I = [P[0] + (Q[0] - P[0]) * t, P[1] + (Q[1] - P[1]) * t, P[2] + (Q[2] - P[2]) * t]
            lo.append(I)
            hi.append(I)
    return lo, hi


def _strips(poly: list[list[float]], ax: int, g0: float, st: float, o: float) -> list[list[list[float]]]:
    lo = min(P[ax] for P in poly)
    hi = max(P[ax] for P in poly)
    out: list[list[list[float]]] = []
    rest = poly
    k = math.floor((lo + o - g0) / st) + 1
    while g0 + k * st - o < hi:
        a, b = _cut(rest, ax, g0 + k * st - o)
        if len(a) >= 3:
            out.append(a)
        rest = b
        if len(rest) < 3:
            return out
        k += 1
    if len(rest) >= 3:
        out.append(rest)
    return out


def _relief_apply(tile, ox: float, oz: float) -> None:
    if not cp_relief_ready():
        return
    bx0, bz0, bx1, bz1 = CP_RELIEF_BOX
    if ox > bx1 or ox + 512.0 < bx0 or oz > bz1 or oz + 512.0 < bz0:
        return

    def R0(x: float, z: float) -> float:
        return cp_relief(x + ox, z + oz)

    def RB(x: float, z: float) -> float:
        r = cp_relief(x + ox, z + oz)
        b = cp_bridge_relief(x + ox, z + oz)
        return b if (b is not None and b > r) else r

    G0x, G0z = bx0, bz0
    ST = 14.0
    EPS = 0.004
    S_dict = tile["S"]

    for name in GROUND:
        a = S_dict.get(name)
        if a is None or len(a) < 9:
            continue
        a_list = a.tolist()
        out: list[float] = []
        changed = False
        lawn = name in ("grass", "grassU")
        cells: dict[int, dict] | None = {} if lawn else None
        R = R0 if lawn else RB
        wind = 0

        def emit(A, B, C):
            out.extend((
                A[0], A[1] + R(A[0], A[2]), A[2],
                B[0], B[1] + R(B[0], B[2]), B[2],
                C[0], C[1] + R(C[0], C[2]), C[2],
            ))

        for i in range(0, len(a_list) - 8, 9):
            A = [a_list[i], a_list[i + 1], a_list[i + 2]]
            B = [a_list[i + 3], a_list[i + 4], a_list[i + 5]]
            C = [a_list[i + 6], a_list[i + 7], a_list[i + 8]]
            if (
                abs(R(A[0], A[2])) < EPS
                and abs(R(B[0], B[2])) < EPS
                and abs(R(C[0], C[2])) < EPS
                and abs(R((A[0] + B[0] + C[0]) / 3.0, (A[2] + B[2] + C[2]) / 3.0)) < EPS
                and abs(R((A[0] + B[0]) * 0.5, (A[2] + B[2]) * 0.5)) < EPS
                and abs(R((B[0] + C[0]) * 0.5, (B[2] + C[2]) * 0.5)) < EPS
                and abs(R((C[0] + A[0]) * 0.5, (C[2] + A[2]) * 0.5)) < EPS
            ):
                out.extend(a_list[i : i + 9])
                continue
            changed = True
            area2 = abs((B[0] - A[0]) * (C[2] - A[2]) - (C[0] - A[0]) * (B[2] - A[2]))
            if area2 < 1e-3:
                stack = [[A, B, C]]
                while stack:
                    P, Q, S = stack.pop()
                    m01 = (P[0] - Q[0]) ** 2 + (P[2] - Q[2]) ** 2
                    m12 = (Q[0] - S[0]) ** 2 + (Q[2] - S[2]) ** 2
                    m20 = (S[0] - P[0]) ** 2 + (S[2] - P[2]) ** 2
                    m = max(m01, m12, m20)
                    if m <= 49.0:
                        emit(P, Q, S)
                        continue
                    if m == m01:
                        M = [(P[0] + Q[0]) * 0.5, (P[1] + Q[1]) * 0.5, (P[2] + Q[2]) * 0.5]
                        stack.append([P, M, S])
                        stack.append([M, Q, S])
                    elif m == m12:
                        M = [(Q[0] + S[0]) * 0.5, (Q[1] + S[1]) * 0.5, (Q[2] + S[2]) * 0.5]
                        stack.append([P, Q, M])
                        stack.append([P, M, S])
                    else:
                        M = [(S[0] + P[0]) * 0.5, (S[1] + P[1]) * 0.5, (S[2] + P[2]) * 0.5]
                        stack.append([P, Q, M])
                        stack.append([M, Q, S])
                continue
            for col in _strips([A, B, C], 0, G0x, ST, ox):
                for cell in _strips(col, 2, G0z, ST, oz):
                    inv_n = 1.0 / len(cell)
                    cx = sum(P[0] for P in cell) * inv_n
                    cz = sum(P[2] for P in cell) * inv_n
                    ci = math.floor((cx + ox - G0x) / ST)
                    cj = math.floor((cz + oz - G0z) / ST)
                    X0 = G0x + ci * ST - ox
                    Z0 = G0z + cj * ST - oz
                    tw = R(X0, Z0) + R(X0 + ST, Z0 + ST) - R(X0 + ST, Z0) - R(X0, Z0 + ST)
                    halves = [cell] if abs(tw) < 0.03 else _cut_d(cell, G0x - G0z + (ci - cj) * ST - (ox - oz))
                    for half in halves:
                        if len(half) < 3:
                            continue
                        P = half[0]
                        for k in range(1, len(half) - 1):
                            Q = half[k]
                            S = half[k + 1]
                            cr = (Q[0] - P[0]) * (S[2] - P[2]) - (S[0] - P[0]) * (Q[2] - P[2])
                            if abs(cr) < 1e-7:
                                continue
                            if lawn:
                                key = ci * 65536 + cj
                                c = cells.get(key)
                                if c is None:
                                    c = {"ci": ci, "cj": cj, "area": 0.0, "y": 0.0, "n": 0, "tris": []}
                                    cells[key] = c
                                c["area"] += abs(cr) * 0.5
                                c["y"] += P[1] + Q[1] + S[1]
                                c["n"] += 3
                                c["tris"].extend((P, Q, S))
                                if not wind:
                                    wind = 1 if cr > 0 else -1
                            else:
                                emit(P, Q, S)

        if lawn and cells is not None:
            st2 = ST * ST
            for c in cells.values():
                if abs(c["area"] - st2) < 0.5:
                    X0 = G0x + c["ci"] * ST - ox
                    Z0 = G0z + c["cj"] * ST - oz
                    y = c["y"] / c["n"]
                    p00 = [X0, y, Z0]
                    p10 = [X0 + ST, y, Z0]
                    p11 = [X0 + ST, y, Z0 + ST]
                    p01 = [X0, y, Z0 + ST]
                    if wind > 0:
                        emit(p00, p10, p11)
                        emit(p00, p11, p01)
                    else:
                        emit(p00, p11, p10)
                        emit(p00, p01, p11)
                else:
                    tris = c["tris"]
                    for k in range(0, len(tris), 3):
                        emit(tris[k], tris[k + 1], tris[k + 2])
        if changed:
            S_dict[name] = np.array(out, dtype=np.float32)

    res = tile["header"].get("res", 0)
    T = S_dict.get("terrain")
    if T is not None and res:
        n = res + 1
        g = T.copy()
        for j in range(n):
            z = (j / res) * 512.0
            for i in range(n):
                x = (i / res) * 512.0
                g[j * n + i] = float(g[j * n + i]) + R0(x, z)
        S_dict["terrain"] = g

    rv = S_dict.get("roadVerts")
    if rv is not None and len(rv):
        rv_n = rv.copy()
        for k in range(0, len(rv_n) - 2, 3):
            rv_n[k + 1] = float(rv_n[k + 1]) + RB(float(rv_n[k]), float(rv_n[k + 2]))
        S_dict["roadVerts"] = rv_n


_MALL_O = (-110.0, 1455.0)
_MALL_U = (0.2756, -0.9613)
_MALL_R = (0.9613, 0.2756)


def _mall_apply(tile, ox: float, oz: float) -> None:
    if ox > 60.0 or ox + 512.0 < -140.0 or oz > 1470.0 or oz + 512.0 < 1030.0:
        return

    def in_mall(x: float, z: float) -> bool:
        dx = x + ox - _MALL_O[0]
        dz = z + oz - _MALL_O[1]
        s = dx * _MALL_U[0] + dz * _MALL_U[1]
        off = dx * _MALL_R[0] + dz * _MALL_R[1]
        return -10.0 < s < 432.0 and abs(off) < 10.5

    S_dict = tile["S"]
    moved: list[float] = []
    for name in ("paintY", "curb", "asphalt", "gutter"):
        a = S_dict.get(name)
        if a is None or len(a) < 9:
            continue
        a_list = a.tolist()
        keep: list[float] = []
        is_pave = name in ("asphalt", "gutter")
        for i in range(0, len(a_list) - 8, 9):
            cx = (a_list[i] + a_list[i + 3] + a_list[i + 6]) / 3.0
            cz = (a_list[i + 2] + a_list[i + 5] + a_list[i + 8]) / 3.0
            if not in_mall(cx, cz):
                keep.extend(a_list[i : i + 9])
                continue
            if is_pave:
                for k in range(9):
                    moved.append(a_list[i + k] + (0.14 if (k % 3) == 1 else 0.0))
        if len(keep) != len(a_list):
            S_dict[name] = np.array(keep, dtype=np.float32)

    if moved:
        p = S_dict.get("path")
        ma = np.array(moved, dtype=np.float32)
        S_dict["path"] = np.concatenate((p, ma)) if p is not None and len(p) else ma


def cp_apply(tile, ox: float, oz: float) -> None:
    if not cp_tile_hit(ox, oz):
        return
    if HA_P1 and ha_tile_hit(ox, oz):
        return
    _relief_apply(tile, ox, oz)
    _mall_apply(tile, ox, oz)
    for P in _PARTS:
        P.apply(tile, ox, oz)


def cp_apply_p1(tile, ox: float, oz: float) -> None:
    if not cp_tile_hit(ox, oz):
        return
    cp_ha_tile(math.floor(ox / 512.0), math.floor(oz / 512.0))
    try:
        _mall_apply(tile, ox, oz)
        for P in _PARTS:
            P.apply(tile, ox, oz)
    finally:
        cp_ha_tile(None, None)


def cp_water(x: float, z: float, pad: float = 0.0) -> bool:
    return bool(CP32 and land.cp_on_water(x, z, pad))


def cp_keep_out(x: float, z: float) -> bool:
    return bool(CP32 and landmarks.cp_lm_keep_out(x, z))


def cp_promenades() -> list[dict]:
    if not CP32:
        return []
    out: list[dict] = []
    out.extend(bethesda.promenades())
    out.extend(landmarks.promenades())
    return out


def cp_seats() -> list[dict]:
    if not CP32:
        return []
    out: list[dict] = []
    out.extend(bethesda.seats())
    out.extend(landmarks.seats())
    return out
