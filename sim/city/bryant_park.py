"""BP28/BP31 Bryant Park ground re-kinding & promenade lines (mirrors `sim/city/bryantPark.js` headless logic)."""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from core.env.runtime import flag_on
from sim.city.tsq_plaza import mk_convex, tp_split
from sim.shared.geo import project

SW = project(-73.984802, 40.753557)
NW = project(-73.984011, 40.754645)
NE = project(-73.982616, 40.754058)
_ux, _uz = NE[0] - NW[0], NE[1] - NW[1]
_ul = math.hypot(_ux, _uz)
U = (_ux / _ul, _uz / _ul, _ul)
_vx, _vz = NW[0] - SW[0], NW[1] - SW[1]
_vl = math.hypot(_vx, _vz)
V = (_vx / _vl, _vz / _vl, _vl)
BP_LU, BP_LV = U[2], V[2]

LAWN = (32.0, 122.0, 47.0, 91.0)
GRAVEL = (0.5, 134.5, 11.0, 127.0)
ALLEE_V = (28.5, 109.5)

FOUNT31 = (29.4, 70.6)
LAWN31 = (36.8, 124.4, 43.1, 97.6, 20.2)
FPLAZA = (6.2, 31.1, 51.2, 90.1, 13.1, 0.3)
BORDER_V = ((35.4, 39.5), (101.9, 105.9))
BORDER_U = ((32.1, 53.9), (58.3, 90.5), (94.5, 124.4))
WALK_LINES = (
    {"v": 19.15, "u0": 6.5, "u1": 131.0},
    {"v": 33.0, "u0": 31.5, "u1": 128.0},
    {"v": 108.3, "u0": 31.5, "u1": 128.0},
    {"v": 122.15, "u0": 20.0, "u1": 131.0},
)
BEDS = (
    (5.5, 26.4, 2.5, 6.2), (30.8, 56.2, 3.0, 6.2), (70.8, 117.5, 2.7, 6.1),
    (6.2, 26.4, 8.5, 17.0), (30.8, 38.9, 8.4, 17.0), (45.3, 53.8, 8.4, 17.0), (72.7, 90.1, 8.4, 16.9), (94.5, 117.5, 8.3, 16.8),
    (58.3, 60.5, 8.4, 11.1), (66.2, 68.4, 8.4, 11.1), (58.3, 60.5, 14.2, 16.9), (66.2, 68.4, 14.2, 16.9),
    (6.2, 13.5, 21.4, 35.3), (16.7, 26.5, 21.4, 35.5), (30.8, 53.8, 21.3, 31.1), (94.5, 117.5, 21.2, 31.0), (121.1, 131.8, 21.2, 31.0),
    (0.55, 3.1, 9.4, 59.6), (0.55, 2.8, 81.2, 118.0), (0.55, 13.5, 117.4, 120.0),
    (6.2, 8.8, 55.7, 57.9), (11.0, 13.5, 55.7, 57.9), (6.2, 8.8, 83.3, 85.6), (11.0, 13.5, 83.3, 85.5),
    (16.8, 26.5, 90.1, 100.3), (16.8, 19.3, 104.2, 106.4), (23.7, 26.3, 104.2, 106.4),
    (16.8, 26.5, 110.3, 120.1), (30.9, 53.9, 110.3, 120.0), (94.6, 117.6, 110.2, 119.9), (121.2, 132.0, 110.1, 119.9),
    (19.0, 26.5, 124.5, 139.9), (71.0, 98.3, 124.3, 139.9), (98.3, 111.8, 124.3, 135.4), (111.8, 117.6, 124.3, 139.9), (121.2, 130.1, 124.3, 139.9),
    (31.7, 55.9, 134.7, 139.9), (58.3, 60.6, 124.4, 127.1), (66.3, 68.5, 124.4, 127.1), (58.3, 60.6, 130.2, 132.9), (66.3, 68.5, 130.2, 132.9),
    (138.3, 141.1, 132.1, 139.9), (150.0, 165.5, 132.0, 139.9),
)


def bp28_enabled() -> bool:
    return flag_on("bp28", True)


def bp31_enabled() -> bool:
    return bp28_enabled() and flag_on("bp31", True)


def bp_world(u: float, v: float) -> tuple[float, float]:
    return (SW[0] + U[0] * u + V[0] * v, SW[1] + U[1] * u + V[1] * v)


def bp_local(x: float, z: float) -> tuple[float, float]:
    dx, dz = x - SW[0], z - SW[1]
    return (dx * U[0] + dz * U[1], dx * V[0] + dz * V[1])


def _rect_p(u0: float, u1: float, v0: float, v1: float) -> list[tuple[float, float]]:
    return [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]


def _arc_half(c: tuple[float, float], r: float, n: int = 24) -> list[tuple[float, float]]:
    return [(c[0] + math.cos(-math.pi * 0.5 + math.pi * k / n) * r, c[1] + math.sin(-math.pi * 0.5 + math.pi * k / n) * r) for k in range(n + 1)]


def _bp31_ground() -> dict[str, list[list[tuple[float, float]]]]:
    u0, u1, v0, v1, arc_r = LAWN31
    f = FOUNT31
    sv = 2.1
    flag = [
        _rect_p(0, 165.7, 0, sv), _rect_p(0, 6.2, 60.3, 80.8), _rect_p(56.2, 70.8, sv, 8.4), _rect_p(55.9, 70.9, 132.9, 138.1),
        _rect_p(-0.4, 18.0, 120.5, 138.1), _rect_p(30.9, 53.9, 124.4, 132.9), _rect_p(98.3, 111.8, 135.4, 138.1),
        _rect_p(132.0, 165.7, sv, 20.3), _rect_p(141.0, 165.7, 20.3, 48.8), _rect_p(132.0, 134.8, 20.3, 48.8), _rect_p(131.5, 165.7, 48.8, 138.1),
        _rect_p(32.1, 124.4, 39.5, 40.4), _rect_p(32.1, 124.4, 101.0, 101.9),
        _arc_half(f, FPLAZA[4] + 0.2), _rect_p(FPLAZA[0] - 0.2, f[0], FPLAZA[2] - 0.2, FPLAZA[3] + 0.2),
    ]
    lawn = [_rect_p(49.6, u1, v0, v1)]
    u = u0
    while u < 49.6 - 1e-6:
        u2 = min(49.6, u + 1.6)
        o1 = math.sqrt(max(0.0, arc_r * arc_r - (u - f[0]) ** 2))
        o2 = math.sqrt(max(0.0, arc_r * arc_r - (u2 - f[0]) ** 2))
        lawn.append([(u, v0), (u2, v0), (u2, f[1] - o2), (u, f[1] - o1)])
        lawn.append([(u, f[1] + o1), (u2, f[1] + o2), (u2, v1), (u, v1)])
        u = u2
    beds = [_rect_p(*b) for b in BEDS] + [_rect_p(bu0, bu1, bv0, bv1) for bv0, bv1 in BORDER_V for bu0, bu1 in BORDER_U]
    gravel = [_rect_p(0.2, 131.5, 0.2, 138.1), _rect_p(134.8, 141.0, 20.3, 48.8)]
    return {"flag": flag, "lawn": lawn, "beds": beds, "gravel": gravel}


def _poly_area(p: list[list[float]]) -> float:
    a = 0.0
    n = len(p)
    for i in range(n):
        c, d = p[i], p[(i + 1) % n]
        a += c[0] * d[2] - d[0] * c[2]
    return abs(a) * 0.5


def _bp_apply31(tile: dict[str, Any], ox: float, oz: float) -> float:
    gd = _bp31_ground()
    to_conv = lambda pts: mk_convex([bp_world(u, v) for u, v in pts])
    rf = {"ped": [to_conv(p) for p in gd["flag"]], "car": []}
    rg = {"ped": [to_conv(p) for p in gd["gravel"]], "car": [to_conv(p) for p in (gd["lawn"] + gd["beds"])]}
    bx0 = bz0 = 1e9
    bx1 = bz1 = -1e9
    for c in rf["ped"] + rg["ped"]:
        bb = c["bb"]
        bx0 = min(bx0, bb[0]); bz0 = min(bz0, bb[1]); bx1 = max(bx1, bb[2]); bz1 = max(bz1, bb[3])
    if bx1 < ox or bx0 > ox + 512.0 or bz1 < oz or bz0 > oz + 512.0:
        return 0.0

    S: dict[str, np.ndarray] = tile["S"]
    flag: list[float] = []
    walk: list[float] = []
    mf = mg = 0.0

    def fan(poly: list[list[float]], out: list[float]) -> None:
        p0 = poly[0]
        for k in range(1, len(poly) - 1):
            p1, p2 = poly[k], poly[k + 1]
            out.extend((p0[0] - ox, p0[1], p0[2] - oz, p1[0] - ox, p1[1], p1[2] - oz, p2[0] - ox, p2[1], p2[2] - oz))

    for name in ("grass", "grassU"):
        a = S.get(name)
        if a is None or a.size < 9:
            continue
        tris = a[: (a.size // 9) * 9].reshape(-1, 9)
        out: list[float] = []
        changed = False
        for row in tris:
            x0, y0, z0 = float(row[0]) + ox, float(row[1]), float(row[2]) + oz
            x1, y1, z1 = float(row[3]) + ox, float(row[4]), float(row[5]) + oz
            x2, y2, z2 = float(row[6]) + ox, float(row[7]), float(row[8]) + oz
            if max(x0, x1, x2) < bx0 or min(x0, x1, x2) > bx1 or max(z0, z1, z2) < bz0 or min(z0, z1, z2) > bz1:
                out.extend(row.tolist())
                continue
            sp_a = tp_split([[x0, y0, z0], [x1, y1, z1], [x2, y2, z2]], rf)
            for p in sp_a["plaza"]:
                fan(p, flag)
                mf += _poly_area(p)
                changed = True
            for p in sp_a["road"]:
                sp_b = tp_split(p, rg)
                for q in sp_b["plaza"]:
                    fan(q, walk)
                    mg += _poly_area(q)
                    changed = True
                for q in sp_b["road"]:
                    fan(q, out)
        if changed:
            S[name] = np.array(out, dtype="<f4")

    if walk:
        arr = np.array(walk, dtype="<f4")
        old = S.get("gravel")
        S["gravel"] = arr if (old is None or old.size == 0) else np.concatenate([old, arr])
    if flag:
        arr = np.array(flag, dtype="<f4")
        old = S.get("sidewalk")
        S["sidewalk"] = arr if (old is None or old.size == 0) else np.concatenate([old, arr])
    return mg + mf


def bp_apply(tile: dict[str, Any], ox: float, oz: float) -> float:
    if not bp28_enabled():
        return 0.0
    if bp31_enabled():
        return _bp_apply31(tile, ox, oz)
    rect_q = lambda r: mk_convex([bp_world(r[0], r[2]), bp_world(r[1], r[2]), bp_world(r[1], r[3]), bp_world(r[0], r[3])])
    g_q, lw_q = rect_q(GRAVEL), rect_q(LAWN)
    gbb = g_q["bb"]
    if gbb[2] < ox or gbb[0] > ox + 512.0 or gbb[3] < oz or gbb[1] > oz + 512.0:
        return 0.0
    r_reg = {"ped": [g_q], "car": [lw_q]}
    S: dict[str, np.ndarray] = tile["S"]
    walk: list[float] = []
    m2 = 0.0

    def fan(poly: list[list[float]], out: list[float]) -> None:
        p0 = poly[0]
        for k in range(1, len(poly) - 1):
            p1, p2 = poly[k], poly[k + 1]
            out.extend((p0[0] - ox, p0[1], p0[2] - oz, p1[0] - ox, p1[1], p1[2] - oz, p2[0] - ox, p2[1], p2[2] - oz))

    for name in ("grass", "grassU"):
        a = S.get(name)
        if a is None or a.size < 9:
            continue
        tris = a[: (a.size // 9) * 9].reshape(-1, 9)
        out: list[float] = []
        changed = False
        for row in tris:
            x0, y0, z0 = float(row[0]) + ox, float(row[1]), float(row[2]) + oz
            x1, y1, z1 = float(row[3]) + ox, float(row[4]), float(row[5]) + oz
            x2, y2, z2 = float(row[6]) + ox, float(row[7]), float(row[8]) + oz
            if max(x0, x1, x2) < gbb[0] or min(x0, x1, x2) > gbb[2] or max(z0, z1, z2) < gbb[1] or min(z0, z1, z2) > gbb[3]:
                out.extend(row.tolist())
                continue
            sp = tp_split([[x0, y0, z0], [x1, y1, z1], [x2, y2, z2]], r_reg)
            if not sp["plaza"]:
                out.extend(row.tolist())
                continue
            changed = True
            for poly in sp["road"]:
                fan(poly, out)
            for poly in sp["plaza"]:
                fan(poly, walk)
                m2 += _poly_area(poly)
        if changed:
            S[name] = np.array(out, dtype="<f4")
    if not walk:
        return 0.0
    S["gravel"] = np.array(walk, dtype="<f4")
    return m2


def bp_promenades() -> list[dict[str, Any]]:
    if not bp28_enabled():
        return []
    if bp31_enabled():
        return [
            {
                "pts": [
                    [x, 0.0, z]
                    for x, z in (
                        bp_world(u, w["v"])
                        for u in (w["u0"], (w["u0"] * 2.0 + w["u1"]) / 3.0, (w["u0"] + w["u1"] * 2.0) / 3.0, w["u1"])
                    )
                ],
                "off": 0.0,
            }
            for w in WALK_LINES
        ]
    return [
        {"pts": [[x, 0.0, z] for x, z in (bp_world(u, v) for u in (22.0, 50.0, 80.0, 110.0, 132.0))], "off": 0.0}
        for v in ALLEE_V
    ]


def bp_seats() -> list[dict[str, Any]]:
    return []
