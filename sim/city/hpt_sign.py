"""AR32/AR34 part: Hunters Point (Pepsi-Cola sign, Gantry Plaza piers, lawns, shore, south beds)."""

from __future__ import annotations

import math
from typing import Optional

import mapbox_earcut as earcut
import numpy as np

from core.env.runtime import flag_on, read_pkg_json


AR32S = flag_on("ar32s", True) and flag_on("ar32", True)
_OLD = flag_on("hptOld", False)
_SHORE = (not _OLD) and flag_on("hpsw", True)
_SOUTH = flag_on("hpso", True)
_SHORE_Y = 3.52

_DATA = read_pkg_json("sim/_data/hpt_sign_data.json")
SIGN = _DATA["SIGN"]
PIER = _DATA["PIER"]
PIER_COAST = set(_DATA["PIER_COAST"])
PIER_WALKS = _DATA["PIER_WALKS"]
LAWNS = _DATA["LAWNS"]
SHORE_EDGES = _DATA["SHORE_EDGES"]
SHORE_PLATFORMS = _DATA["SHORE_PLATFORMS"]
BENCHES = _DATA["BENCHES"]

_NX, _NZ = SIGN["N"]
_SX, _SZ = SIGN["S"]
_SL = math.hypot(_SX - _NX, _SZ - _NZ)
_UX = (_SX - _NX) / _SL
_UZ = (_SZ - _NZ) / _SL
_WX = _UZ
_WZ = -_UX


def _sign_at(u: float, w: float) -> tuple[float, float]:
    return (_NX + _UX * u - _WX * w, _NZ + _UZ * u - _WZ * w)


def _tris_of(poly: list[list[float]]):
    if len(poly) < 3:
        return []
    pts = np.asarray(poly, dtype=np.float64)
    rings = np.array([len(pts)], dtype=np.uint32)
    idx = earcut.triangulate_float64(pts, rings)
    return [[poly[idx[t]], poly[idx[t + 1]], poly[idx[t + 2]]] for t in range(0, len(idx), 3)]


_pier_tris = None
_lawn_tris = None
_deck_y: Optional[float] = None
_walk_y: Optional[float] = None

# ---- Shore edges (hptSignShore.js) ----------------------------------------------------------------------------------
_SHORE_RES = 128
_SHORE_OUT = 0.6


def _segs_of(P):
    out = []
    for i in range(len(P) - 1):
        ax, az = P[i]
        bx, bz = P[i + 1]
        L = math.hypot(bx - ax, bz - az)
        if L < 0.05:
            continue
        ux = (bx - ax) / L
        uz = (bz - az) / L
        out.append({"ax": ax, "az": az, "bx": bx, "bz": bz, "L": L, "ux": ux, "uz": uz, "nx": -uz, "nz": ux})
    return out


_EDGES = []
for _E in SHORE_EDGES:
    _S = _segs_of(_E["line"])
    _xs = [p[0] for p in _E["line"]]
    _zs = [p[1] for p in _E["line"]]
    _EDGES.append({
        "out": _SHORE_OUT,
        "band": True,
        "deck": True,
        "lift": 23.0,
        **_E,
        "S": _S,
        "box": (min(_xs) - 26.0, min(_zs) - 26.0, max(_xs) + 26.0, max(_zs) + 26.0),
    })

_PIER_XS = [p[0] for p in PIER]
_PIER_ZS = [p[1] for p in PIER]
_PIER_BOX = (min(_PIER_XS), min(_PIER_ZS), max(_PIER_XS), max(_PIER_ZS))


def _hit_box(b, ox: float, oz: float, m: float = 0.0) -> bool:
    return ox < b[2] + m and ox + 512.0 > b[0] - m and oz < b[3] + m and oz + 512.0 > b[1] - m


def _shore_tile_hit(ox: float, oz: float) -> bool:
    return any(_hit_box(E["box"], ox, oz) for E in _EDGES) or _hit_box(_PIER_BOX, ox, oz, 8.0)


def _sdist(S, x: float, z: float, margin: float):
    best = None
    for s in S:
        dx = x - s["ax"]
        dz = z - s["az"]
        t = dx * s["ux"] + dz * s["uz"]
        if t < -margin or t > s["L"] + margin:
            continue
        tc = max(0.0, min(s["L"], t))
        dd = math.hypot(x - (s["ax"] + s["ux"] * tc), z - (s["az"] + s["uz"] * tc))
        if best is None or dd < best["dd"]:
            best = {"d": dx * s["nx"] + dz * s["nz"], "dd": dd, "t": t, "s": s}
    return best


def _in_poly(x: float, z: float, P) -> bool:
    c = False
    n = len(P)
    j = n - 1
    for i in range(n):
        if (P[i][1] > z) != (P[j][1] > z) and x < ((P[j][0] - P[i][0]) * (z - P[i][1])) / (P[j][1] - P[i][1]) + P[i][0]:
            c = not c
        j = i
    return c


def _seg_dist(x: float, z: float, a, b) -> float:
    dx = b[0] - a[0]
    dz = b[1] - a[1]
    L2 = dx * dx + dz * dz or 1e-9
    t = max(0.0, min(1.0, ((x - a[0]) * dx + (z - a[1]) * dz) / L2))
    return math.hypot(x - a[0] - dx * t, z - a[1] - dz * t)


def _pier_edge_dist(x: float, z: float, coast_only: bool) -> float:
    d = 1e9
    n = len(PIER)
    for i in range(n):
        if coast_only and i not in PIER_COAST:
            continue
        dd = _seg_dist(x, z, PIER[i], PIER[(i + 1) % n])
        if dd < d:
            d = dd
    return d


def _strip_poly(E: dict):
    P = E["line"]
    S = E["S"]

    def off(dist: float):
        res = []
        for i, p in enumerate(P):
            a = S[max(0, i - 1)]
            b = S[min(len(S) - 1, i)]
            mx = a["nx"] + b["nx"]
            mz = a["nz"] + b["nz"]
            m = math.hypot(mx, mz) or 1.0
            mx /= m
            mz /= m
            c = max(0.5, mx * b["nx"] + mz * b["nz"])
            res.append([p[0] + (mx * dist) / c, p[1] + (mz * dist) / c])
        return res

    return off(-E["out"]) + list(reversed(off(E["W"])))


_shore_deck_tris_cache = None


def _shore_deck_tris():
    global _shore_deck_tris_cache
    if _shore_deck_tris_cache is None:
        dt = []
        for E in _EDGES:
            try:
                dt.extend(_tris_of(_strip_poly(E)))
            except Exception:
                pass
        for P in SHORE_PLATFORMS:
            try:
                dt.extend(_tris_of(P))
            except Exception:
                pass
        _shore_deck_tris_cache = dt
    return _shore_deck_tris_cache


def _refine_terrain(tile) -> bool:
    R = tile["header"].get("res", 0)
    if not (R > 0) or R >= _SHORE_RES or (_SHORE_RES % R) != 0:
        return False
    n = R + 1
    n2 = _SHORE_RES + 1
    g = tile["S"]["terrain"].tolist()
    k = _SHORE_RES // R
    out = np.empty(n2 * n2, dtype=np.float32)
    for j in range(n2):
        fz = j / k
        cj = min(R - 1, math.floor(fz))
        v = fz - cj
        for i in range(n2):
            fx = i / k
            ci = min(R - 1, math.floor(fx))
            u = fx - ci
            y00 = g[cj * n + ci]
            y10 = g[cj * n + ci + 1]
            y01 = g[(cj + 1) * n + ci]
            y11 = g[(cj + 1) * n + ci + 1]
            out[j * n2 + i] = y00 + u * (y10 - y00) + v * (y11 - y10) if u >= v else y00 + v * (y01 - y00) + u * (y11 - y01)
    tile["S"]["terrain"] = out
    tile["header"]["res"] = _SHORE_RES
    return True


def _shore_apply(tile, ox: float, oz: float) -> bool:
    S_dict = tile["S"]
    if S_dict.get("terrain") is None or not _shore_tile_hit(ox, oz):
        return False
    edges = [E for E in _EDGES if _hit_box(E["box"], ox, oz)]
    pier_hit = _hit_box(_PIER_BOX, ox, oz, 8.0)

    R0 = tile["header"]["res"]
    n0 = R0 + 1
    cw0 = 512.0 / R0
    t_list = S_dict["terrain"].tolist()
    land = []
    near = pier_hit
    for j in range(n0):
        z = oz + j * cw0
        for i in range(n0):
            x = ox + i * cw0
            y = t_list[j * n0 + i]
            for E in edges:
                r = _sdist(E["S"], x, z, 2.0)
                if r:
                    if not near and r["dd"] < 24.0 + cw0:
                        near = True
                    if y > 1.5 and r["dd"] < 30.0 and r["d"] > 0.0:
                        land.append(y)
                        break
    if not near:
        return False
    land.sort()
    Yl = land[len(land) >> 1] if land else 3.2

    g0 = S_dict["terrain"]
    res0 = tile["header"]["res"]
    refined = _refine_terrain(tile)
    R = tile["header"]["res"]
    n = R + 1
    cw = 512.0 / R
    g = tile["S"]["terrain"]
    wet = lifted = sunk = 0
    for j in range(n):
        z = oz + j * cw
        for i in range(n):
            x = ox + i * cw
            k = j * n + i
            gk = float(g[k])
            for E in edges:
                r = _sdist(E["S"], x, z, 2.0)
                if not r or r["dd"] > 24.0:
                    continue
                if r["d"] < 0.0:
                    if r["d"] > -14.0 and gk > -9.0:
                        g[k] = -9.0
                        gk = -9.0
                        wet += 1
                elif E["band"] and r["d"] < 1.0:
                    if gk > 0.4:
                        g[k] = 0.4
                        gk = 0.4
                        wet += 1
                elif r["d"] <= E["lift"]:
                    if gk < Yl:
                        g[k] = Yl
                        gk = Yl
                        lifted += 1
                break
            if pier_hit and gk > -9.0 and (_in_poly(x, z, PIER) or _pier_edge_dist(x, z, False) < 4.5) and _pier_edge_dist(x, z, True) > 4.5:
                g[k] = -9.0
                sunk += 1
    if refined and not wet and not lifted and not sunk:
        S_dict["terrain"] = g0
        tile["header"]["res"] = res0

    dropped = 0
    cb = S_dict.get("curb")
    if cb is not None and len(cb):
        cb_list = cb.tolist()
        keep = []
        for o in range(0, len(cb_list) - 8, 9):
            cx = (cb_list[o] + cb_list[o + 3] + cb_list[o + 6]) / 3.0 + ox
            cz = (cb_list[o + 2] + cb_list[o + 5] + cb_list[o + 8]) / 3.0 + oz
            drop = False
            for E in edges:
                r = _sdist(E["S"], cx, cz, 3.0)
                if r and r["dd"] < 7.0 and -6.0 < r["d"] < 3.0:
                    drop = True
                    break
            if not drop and pier_hit and min(cb_list[o + 1], cb_list[o + 4], cb_list[o + 7]) < 1.0 and (_in_poly(cx, cz, PIER) or _pier_edge_dist(cx, cz, False) < 6.0):
                drop = True
            if drop:
                dropped += 1
                continue
            keep.extend(cb_list[o : o + 9])
        if dropped:
            S_dict["curb"] = np.array(keep, dtype=np.float32)
    return bool(wet or lifted or sunk or dropped)


# ---- South ground (hptSignSouth.js) ---------------------------------------------------------------------------------
_GX, _GZ = 1008.21, 4348.35
_GL = math.hypot(1049.0 - 980.7, 4310.6 - 4375.4)
_DX = (1049.0 - 980.7) / _GL
_DZ = (4310.6 - 4375.4) / _GL
_NX_S, _NZ_S = _DZ, -_DX
_BED_S0, _BED_S1, _BED_P0, _BED_P1, _BED_CELL = -32.0, 50.0, 3.0, 45.0, 2.0
_WALL_S0, _WALL_S1, _WALL_P, _WALL_T = -16.0, 40.0, 10.0, 0.45

S_LAWNS = [
    [1213322038, "lawn", [[1002.0, 4355.2], [1006.0, 4358.3], [996.7, 4366.9], [994.1, 4369.9], [991.9, 4373.0], [987.4, 4372.2], [985.1, 4375.1], [983.9, 4375.0], [991.4, 4365.1], [993.9, 4362.8]]],
    [1213322033, "lawn", [[982.3, 4379.0], [980.8, 4378.6], [968.7, 4399.3], [961.8, 4412.2], [959.4, 4417.0], [960.1, 4417.4], [958.3, 4420.9], [957.4, 4420.4], [955.8, 4423.6], [956.8, 4424.1], [955.1, 4427.4], [954.1, 4426.8], [951.2, 4432.5], [956.8, 4433.9], [964.5, 4413.6], [970.6, 4400.3]]],
    [1213322039, "bed", [[966.6, 4383.4], [968.5, 4383.8], [969.9, 4375.3], [968.6, 4375.1]]],
    [1213322040, "bed", [[970.4, 4371.6], [969.6, 4371.4], [972.3, 4361.8], [972.9, 4361.8], [973.0, 4361.5], [973.9, 4361.7]]],
    [1213322041, "bed", [[983.0, 4364.1], [980.6, 4373.3], [986.8, 4365.0]]],
]
S_PATHS = [
    [1213322046, 1.25, [[1031.6, 4297.3], [1025.1, 4299.8], [1019.9, 4302.5], [1014.7, 4307.1], [1010.7, 4311.1], [1008.5, 4313.9], [1004.8, 4322.2], [1002.6, 4329.2], [1002.1, 4333.2], [1000.2, 4337.6], [994.3, 4341.9], [992.8, 4343.1], [979.7, 4354.0], [977.9, 4358.8], [974.6, 4364.4], [970.9, 4381.0], [970.1, 4392.0]]],
    [1210162928, 1.25, [[985.1, 4361.1], [986.3, 4357.6], [989.2, 4353.8], [993.6, 4350.9], [997.5, 4348.9], [1000.2, 4337.6]]],
    [696508285, 1.25, [[1002.1, 4333.2], [1012.7, 4335.7], [1017.9, 4337.3]]],
    [1210162927, 1.25, [[1016.4, 4320.5], [1008.5, 4313.9]]],
]


def _sp(x: float, z: float) -> tuple[float, float]:
    return ((x - _GX) * _DX + (z - _GZ) * _DZ, (x - _GX) * _NX_S + (z - _GZ) * _NZ_S)


def _at_s(s: float, p: float) -> list[float]:
    return [_GX + _DX * s + _NX_S * p, _GZ + _DZ * s + _NZ_S * p]


def _quad(a, b, c, d):
    return [[a, b, c], [a, c, d]]


def _strip_tris(pts, hw: float):
    T = []
    for i in range(len(pts) - 1):
        x0, z0 = pts[i]
        x1, z1 = pts[i + 1]
        L = math.hypot(x1 - x0, z1 - z0)
        if L < 1e-3:
            continue
        nx = -(z1 - z0) / L * hw
        nz = (x1 - x0) / L * hw
        T.extend(_quad([x0 + nx, z0 + nz], [x1 + nx, z1 + nz], [x1 - nx, z1 - nz], [x0 - nx, z0 - nz]))
    for i in range(1, len(pts) - 1):
        x, z = pts[i]
        h = hw * 0.98
        T.extend(_quad([x - h, z - h], [x + h, z - h], [x + h, z + h], [x - h, z + h]))
    return T


_south_paths = None


def _south_path_tris():
    global _south_paths
    if _south_paths is None:
        _south_paths = [t for _, hw, pts in S_PATHS for t in _strip_tris(pts, hw)]
    return _south_paths


def _terr_y(tile, ox: float, oz: float, x: float, z: float) -> float:
    res = tile["header"]["res"]
    n = res + 1
    cw = 512.0 / res
    g = tile["S"]["terrain"]
    fx = (x - ox) / cw
    fz = (z - oz) / cw
    if fx < 0.0 or fz < 0.0 or fx > res or fz > res:
        return float("nan")
    i = min(res - 1, math.floor(fx))
    j = min(res - 1, math.floor(fz))
    u = fx - i
    v = fz - j
    y00 = float(g[j * n + i])
    y10 = float(g[j * n + i + 1])
    y01 = float(g[(j + 1) * n + i])
    y11 = float(g[(j + 1) * n + i + 1])
    return y00 + (y10 - y00) * u + (y11 - y10) * v if u >= v else y00 + (y01 - y00) * v + (y11 - y01) * u


def _south_bed_tris(tile, ox: float, oz: float):
    if not _SOUTH or tile["S"].get("terrain") is None:
        return []
    T = []
    c = _BED_CELL
    cs = [(_GX + _DX * s + _NX_S * p, _GZ + _DZ * s + _NZ_S * p) for s, p in ((_BED_S0, _BED_P0), (_BED_S1, _BED_P0), (_BED_S0, _BED_P1), (_BED_S1, _BED_P1))]
    x0 = max(ox, math.floor(min(q[0] for q in cs) / c) * c)
    x1 = min(ox + 512.0, max(q[0] for q in cs))
    z0 = max(oz, math.floor(min(q[1] for q in cs) / c) * c)
    z1 = min(oz + 512.0, max(q[1] for q in cs))
    x = x0
    while x < x1:
        z = z0
        while z < z1:
            s, p = _sp(x + c * 0.5, z + c * 0.5)
            p_min = _WALL_P + _WALL_T if (_WALL_S0 - 0.5 <= s <= _WALL_S1 + 0.5) else _BED_P0
            if _BED_S0 <= s <= _BED_S1 and p_min <= p <= _BED_P1:
                if all(_terr_y(tile, ox, oz, a, b) >= 3.0 for a, b in ((x, z), (x + c, z), (x + c, z + c), (x, z + c))):
                    T.extend(_quad([x, z], [x + c, z], [x + c, z + c], [x, z + c]))
            z += c
        x += c
    return T


def _band(p0: float, p1: float):
    T = []
    s = _WALL_S0
    while s < _WALL_S1 - 1e-6:
        s1 = min(_WALL_S1, s + 2.0)
        T.extend(_quad(_at_s(s, p0), _at_s(s1, p0), _at_s(s1, p1), _at_s(s, p1)))
        s += 2.0
    return T


def _south_walk_tris():
    return _band(-1.0, _WALL_P + 0.05) if _SOUTH else []


def _south_wall_bed_tris():
    return _band(_WALL_P + 0.2, _WALL_P + 3.0) if _SOUTH else []


# ---- apply, promenades, seats ---------------------------------------------------------------------------------------
def _get_pier_tris():
    global _pier_tris
    if _pier_tris is None:
        _pier_tris = _tris_of(PIER)
    return _pier_tris


def _get_lawn_tris():
    global _lawn_tris
    if _lawn_tris is None:
        g, gu = [], []
        items = LAWNS + S_LAWNS if _SOUTH else LAWNS
        for _, kind, poly in items:
            try:
                (gu if kind == "bed" else g).extend(_tris_of(poly))
            except Exception:
                pass
        _lawn_tris = {"grass": g, "grassU": gu}
    return _lawn_tris


def _lay(tile, ox: float, oz: float, name: str, T, y: float) -> bool:
    add: list[float] = []
    for A, B0, C0 in T:
        cx = (A[0] + B0[0] + C0[0]) / 3.0
        cz = (A[1] + B0[1] + C0[1]) / 3.0
        if cx < ox or cx >= ox + 512.0 or cz < oz or cz >= oz + 512.0:
            continue
        ny = (B0[1] - A[1]) * (C0[0] - A[0]) - (B0[0] - A[0]) * (C0[1] - A[1])
        B, C = (B0, C0) if ny >= 0.0 else (C0, B0)
        add.extend((A[0] - ox, y, A[1] - oz, B[0] - ox, y, B[1] - oz, C[0] - ox, y, C[1] - oz))
    if not add:
        return False
    S_dict = tile["S"]
    old = S_dict.get(name)
    aa = np.array(add, dtype=np.float32)
    S_dict[name] = np.concatenate((old, aa)) if old is not None and len(old) else aa
    return True


def apply(tile, ox: float, oz: float) -> None:
    global _walk_y, _deck_y
    if not AR32S or ox > 1210.0 or ox + 512.0 < 971.0 or oz > 4330.0 or oz + 512.0 < 3900.0:
        return
    S_dict = tile["S"]
    ys: list[float] = []
    for k in ("path", "sidewalk"):
        a = S_dict.get(k)
        if a is not None:
            for i in range(1, len(a), 9):
                ys.append(float(a[i]))
                if len(ys) >= 6000:
                    break
    ys.sort()
    y = ys[len(ys) >> 1] if ys else (_walk_y if _walk_y is not None else 3.54)
    if ys:
        _walk_y = y
    if _lay(tile, ox, oz, "sidewalk", _get_pier_tris(), y):
        _deck_y = y
    if _SHORE and _shore_apply(tile, ox, oz):
        _lay(tile, ox, oz, "sidewalk", _shore_deck_tris(), _SHORE_Y)
    L = _get_lawn_tris()
    _lay(tile, ox, oz, "grass", L["grass"], y - 0.05)
    _lay(tile, ox, oz, "grassU", L["grassU"], y - 0.05)
    if _SOUTH:
        _lay(tile, ox, oz, "grassU", _south_bed_tris(tile, ox, oz), y - 0.07)
        _lay(tile, ox, oz, "grassU", _south_wall_bed_tris(), y - 0.07)
        _lay(tile, ox, oz, "sidewalk", _south_walk_tris(), y)
        _lay(tile, ox, oz, "path", _south_path_tris(), y + 0.02)


def promenades() -> list[dict]:
    if not AR32S:
        return []
    pts = []
    u = -4.0
    while u <= _SL + 4.0:
        x, z = _sign_at(u, 5.5)
        pts.append([x, 3.5, z])
        u += 6.0
    out = [{"pts": pts, "busy": 2.5}]
    for pw in PIER_WALKS:
        x0, z0, x1, z1 = pw[0], pw[1], pw[2], pw[3]
        out.append({"pts": [[x0, 3.5, z0], [(x0 + x1) * 0.5, 3.5, (z0 + z1) * 0.5], [x1, 3.5, z1]], "busy": 3})
    if _SHORE:
        for E in _EDGES:
            if not E["deck"]:
                continue
            spts = []
            m = E["W"] * 0.5
            for s in E["S"]:
                t = 0.0
                while t < s["L"]:
                    spts.append([s["ax"] + s["ux"] * t + s["nx"] * m, _SHORE_Y, s["az"] + s["uz"] * t + s["nz"] * m])
                    t += 8.0
            last = E["S"][-1]
            spts.append([last["bx"] + last["nx"] * m, _SHORE_Y, last["bz"] + last["nz"] * m])
            if len(spts) > 1:
                out.append({"pts": spts, "busy": 0.35})
    return out


def seats() -> list[dict]:
    return []
