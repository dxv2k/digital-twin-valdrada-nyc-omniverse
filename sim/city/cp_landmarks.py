"""CP32 part: Central Park landmarks (Bow Bridge, Gapstow, Oak, Balcony, Wollman Rink, Belvedere)."""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

from core.env.runtime import flag_on
from sim.city import cp_land as land
from sim.city import cp_relief as RELIEF
from sim.city.cp_castle import CASTLE_BENCH, CPC33, castle_keep_out
from sim.city.cp_drives import CPD_ON, cp_drive_h
from sim.city.cp_landmarks_kit import (
    BALC,
    BELV,
    BOW,
    GAP,
    LANDING,
    OAK,
    RINK,
    bow_deck_y,
    bow_promenade,
    gap_walk_y,
    oak_deck_y,
    oak_frame,
)
from sim.city.cp_relief import CP_DATUM, cp_dem_to_world, cp_relief_ready
from sim.city.tsq_plaza import mk_convex, tp_split
from sim.world.height_authority import HA_P1


CP32M = flag_on("cp32m", True)
TILE = 512.0
GROUND = ("path", "sidewalk", "gravel", "plaza", "brick", "grass", "grassU")
ROADK = ("asphalt", "sidewalk", "curb", "paintW", "paintY", "paintG", "gutter", "busred", "warn", "warnIron")

_BOWL: Optional[dict] = None
_GAPL: Optional[dict] = None
_OAKL: Optional[dict] = None
_BALCL: Optional[dict] = None


def _owns(ox: float, oz: float, x: float, z: float) -> bool:
    return ox <= x < ox + TILE and oz <= z < oz + TILE


def _water_y(key: str, dem: float, x: float, z: float) -> float:
    y = land.cp_water_level_y(key, x, z)
    if y is not None and math.isfinite(y):
        return y
    y = land.cp_water_y(x, z)
    if y is not None and math.isfinite(y):
        return y
    return cp_dem_to_world(dem, x, z) if cp_relief_ready() else CP_DATUM - 1.0


def _sec_y(tile, ox: float, oz: float, names, x: float, z: float) -> Optional[float]:
    S_dict = tile["S"]
    for name in names:
        a = S_dict.get(name)
        if a is None:
            continue
        a_list = a.tolist()
        for o in range(0, len(a_list) - 8, 9):
            x0, z0 = a_list[o] + ox, a_list[o + 2] + oz
            x1, z1 = a_list[o + 3] + ox, a_list[o + 5] + oz
            x2, z2 = a_list[o + 6] + ox, a_list[o + 8] + oz
            if x < min(x0, x1, x2) or x > max(x0, x1, x2) or z < min(z0, z1, z2) or z > max(z0, z1, z2):
                continue
            d = (z1 - z2) * (x0 - x2) + (x2 - x1) * (z0 - z2)
            if abs(d) < 1e-9:
                continue
            l0 = ((z1 - z2) * (x - x2) + (x2 - x1) * (z - z2)) / d
            l1 = ((z2 - z0) * (x - x2) + (x0 - x2) * (z - z2)) / d
            l2 = 1.0 - l0 - l1
            if l0 >= -1e-4 and l1 >= -1e-4 and l2 >= -1e-4:
                return l0 * a_list[o + 1] + l1 * a_list[o + 4] + l2 * a_list[o + 7]
    return None


def _bow_apply(tile, ox: float, oz: float) -> None:
    global _BOWL
    from sim.city.cp_bridges import bow_banks

    cx, cz = BOW["C"]
    ax, az = BOW["A"]
    if not _owns(ox, oz, cx, cz):
        return
    S_dict = tile["S"]

    for name in ROADK:
        a = S_dict.get(name)
        if a is None or len(a) < 9:
            continue
        a_list = a.tolist()
        out: list[float] = []
        for o in range(0, len(a_list) - 8, 9):
            mx = (a_list[o] + a_list[o + 3] + a_list[o + 6]) / 3.0 + ox
            mz = (a_list[o + 2] + a_list[o + 5] + a_list[o + 8]) / 3.0 + oz
            dx, dz = mx - cx, mz - cz
            u = dx * ax + dz * az
            w = -dx * az + dz * ax
            if abs(u) < BOW["END"] + 0.3 and abs(w) < 6.5:
                continue
            out.extend(a_list[o : o + 9])
        if len(out) != len(a_list):
            S_dict[name] = np.array(out, dtype=np.float32)

    m = S_dict.get("roads")
    names = tile["header"].get("names") or []
    if m is not None and len(m):
        mb = bytearray(m.tobytes())
        import struct
        for o in range(0, len(mb) - 23, 24):
            ni = struct.unpack_from("<H", mb, o + 16)[0]
            if ni < len(names) and names[ni] == "CENTRAL PARK BOW BRIDGE":
                mb[o + 14] = 1
        S_dict["roads"] = np.frombuffer(bytes(mb), dtype=np.uint8).copy()

    def g_at(u: float) -> float:
        sg = 1.0 if u > 0 else (-1.0 if u < 0 else 0.0)
        for d in (1.5, 3.0, 5.0, 8.0):
            uu = u + sg * d
            y = _sec_y(tile, ox, oz, GROUND, cx + ax * uu, cz + az * uu)
            if y is not None:
                return y
        return CP_DATUM

    W = _water_y("lake", 17.0, cx, cz)
    gS = g_at(-BOW["END"])
    gN = g_at(BOW["END"])
    _BOWL = {"W": W, "gS": gS, "gN": gN}

    bow_banks(tile, ox, oz, W, gS, gN, lambda x, z, pad: land.cp_water_y(x, z, pad))

    strip: list[float] = []
    min_g = min(gS, gN) - 0.3
    HWs = BOW["RAIL"] - 0.18

    def pt(u: float, w: float):
        x = cx + ax * u - az * w
        z = cz + az * u + ax * w
        return (x - ox, max(bow_deck_y(u, W, gS, gN) - 0.25, min_g), z - oz)

    u = -BOW["END"]
    end_u = BOW["END"]
    while u < end_u - 1e-6:
        u1 = min(end_u, u + 1.0)
        A = pt(u, -HWs)
        B = pt(u1, -HWs)
        C = pt(u1, HWs)
        D = pt(u, HWs)
        strip.extend((*A, *C, *B, *A, *D, *C))
        u += 1.0

    p = S_dict.get("path")
    sa = np.array(strip, dtype=np.float32)
    S_dict["path"] = np.concatenate((p, sa)) if p is not None and len(p) else sa


def _gap_apply(tile, ox: float, oz: float) -> None:
    global _GAPL
    from sim.city.cp_bridges import gap_grade

    cx, cz = GAP["C"]
    ax, az = GAP["A"]
    if not _owns(ox, oz, cx, cz):
        return
    S_dict = tile["S"]
    E = GAP["HALF"] + GAP["RAMP"]

    def g_at(u: float) -> float:
        sg = 1.0 if u > 0 else (-1.0 if u < 0 else 0.0)
        for d in (1.5, 3.0, 5.0, 8.0):
            uu = u + sg * d
            y = _sec_y(tile, ox, oz, GROUND, cx + ax * uu, cz + az * uu)
            if y is not None:
                return y
        return CP_DATUM

    W = _water_y("pond", 7.1, cx, cz)
    gW = g_at(-E)
    gE = g_at(E)
    _GAPL = {"W": W, "gW": gW, "gE": gE}

    for name in ("path", "sidewalk", "gravel", "plaza", "brick"):
        a = S_dict.get(name)
        if a is None or len(a) < 9:
            continue
        a_list = a.tolist()
        out: list[float] = []
        for o in range(0, len(a_list) - 8, 9):
            mx = (a_list[o] + a_list[o + 3] + a_list[o + 6]) / 3.0 + ox
            mz = (a_list[o + 2] + a_list[o + 5] + a_list[o + 8]) / 3.0 + oz
            dx, dz = mx - cx, mz - cz
            u = dx * ax + dz * az
            w = -dx * az + dz * ax
            if abs(u) < E + 0.5 and abs(w) < GAP["W2"] + 0.3:
                continue
            out.extend(a_list[o : o + 9])
        if len(out) != len(a_list):
            S_dict[name] = np.array(out, dtype=np.float32)

    gap_grade(tile, ox, oz, W, gW, gE, lambda x, z, pad: land.cp_water_y(x, z, pad))

    strip: list[float] = []
    HW = GAP["W2"] - 0.6

    def pt(u: float, w: float):
        x = cx + ax * u - az * w
        z = cz + az * u + ax * w
        return (x - ox, gap_walk_y(u, W, gW, gE) - 0.25, z - oz)

    u = -E
    while u < E - 1e-6:
        u1 = min(E, u + 1.0)
        A = pt(u, -HW)
        B = pt(u1, -HW)
        C = pt(u1, HW)
        D = pt(u, HW)
        strip.extend((*A, *C, *B, *A, *D, *C))
        u += 1.0

    p = S_dict.get("path")
    sa = np.array(strip, dtype=np.float32)
    S_dict["path"] = np.concatenate((p, sa)) if p is not None and len(p) else sa


def _oak_apply(tile, ox: float, oz: float) -> None:
    global _OAKL
    F = oak_frame()
    cx, cz = F["C"]
    ax, az = F["A"]
    H = F["L"] * 0.5
    if not _owns(ox, oz, cx, cz):
        return
    S_dict = tile["S"]
    W = _water_y("lake", 16.6, cx, cz)

    def g_at(u: float) -> float:
        sg = 1.0 if u > 0 else (-1.0 if u < 0 else 0.0)
        for d in (1.0, 2.5, 4.0, 7.0):
            uu = u + sg * d
            x = cx + ax * uu
            z = cz + az * uu
            g = _sec_y(tile, ox, oz, ("grass", "grassU"), x, z)
            p = _sec_y(tile, ox, oz, GROUND, x, z)
            if g is not None and p is not None:
                return min(min(g, p), W + 2.0)
            y = g if g is not None else p
            if y is not None:
                return min(y, W + 2.0)
        return W + 1.2

    gA = g_at(-H)
    gB = g_at(H)
    _OAKL = {"W": W, "gA": gA, "gB": gB}

    for name in ("path", "sidewalk", "gravel", "plaza", "brick"):
        a = S_dict.get(name)
        if a is None or len(a) < 9:
            continue
        a_list = a.tolist()
        out: list[float] = []
        for o in range(0, len(a_list) - 8, 9):
            mx = (a_list[o] + a_list[o + 3] + a_list[o + 6]) / 3.0 + ox
            mz = (a_list[o + 2] + a_list[o + 5] + a_list[o + 8]) / 3.0 + oz
            dx, dz = mx - cx, mz - cz
            u = dx * ax + dz * az
            w = -dx * az + dz * ax
            if abs(u) < H + 0.3 and abs(w) < OAK["W2"] + 0.3:
                continue
            out.extend(a_list[o : o + 9])
        if len(out) != len(a_list):
            S_dict[name] = np.array(out, dtype=np.float32)

    strip: list[float] = []
    HW = OAK["W2"] - 0.35

    def pt(u: float, w: float):
        x = cx + ax * u - az * w
        z = cz + az * u + ax * w
        return (x - ox, oak_deck_y(u, W, gA, gB) - 0.25, z - oz)

    u = -H
    while u < H - 1e-6:
        u1 = min(H, u + 1.0)
        A = pt(u, -HW)
        B = pt(u1, -HW)
        C = pt(u1, HW)
        D = pt(u, HW)
        strip.extend((*A, *C, *B, *A, *D, *C))
        u += 1.0

    p = S_dict.get("path")
    sa = np.array(strip, dtype=np.float32)
    S_dict["path"] = np.concatenate((p, sa)) if p is not None and len(p) else sa


def _balc_levels(sect_y) -> Optional[dict]:
    cx, cz = BALC["C"]
    ax, az = BALC["A"]
    out: list[float] = []
    for sg in (-1.0, 1.0):
        u = sg * BALC["HU"]
        x = cx + ax * u
        z = cz + az * u
        y = None
        if HA_P1 and CPD_ON:
            r = cp_drive_h(x, z)
            if r is not None and math.isfinite(r):
                y = 3.38 + r
        if y is None:
            r = RELIEF.cp_bridge_relief(x, z)
            if r is not None and math.isfinite(r):
                y = 3.38 + r
        if y is None:
            for d in (1.5, 3.0, 5.0):
                uu = u + sg * d
                yy = sect_y(cx + ax * uu, cz + az * uu)
                if yy is not None:
                    y = yy
                    break
        if y is None:
            return None
        out.append(y)
    return {"W": _water_y("lake", 16.6, cx, cz), "yA": out[0], "yB": out[1]}


def _balc_apply(tile, ox: float, oz: float) -> None:
    global _BALCL
    cx, cz = BALC["C"]
    ax, az = BALC["A"]
    if not _owns(ox, oz, cx, cz):
        return
    L = _balc_levels(lambda x, z: _sec_y(tile, ox, oz, ("asphalt",), x, z))
    if not L:
        return
    _BALCL = L
    HU = BALC["HU"]
    strip: list[float] = []

    def yd(u: float) -> float:
        return L["yA"] + (L["yB"] - L["yA"]) * (u + HU) / (2.0 * HU)

    def pt(u: float, w: float):
        x = cx + ax * u - az * w
        z = cz + az * u + ax * w
        return (x - ox, yd(u) + 0.15 - 0.25, z - oz)

    for s in (-1.0, 1.0):
        w0 = s * 5.4
        w1 = s * 6.9
        u = -HU
        while u < HU - 1e-6:
            u1 = min(HU, u + 1.0)
            A = pt(u, w0)
            B = pt(u1, w0)
            C = pt(u1, w1)
            D = pt(u, w1)
            if s > 0:
                strip.extend((*A, *C, *B, *A, *D, *C))
            else:
                strip.extend((*A, *B, *C, *A, *C, *D))
            u += 1.0
    S_dict = tile["S"]
    sw = S_dict.get("sidewalk")
    sa = np.array(strip, dtype=np.float32)
    S_dict["sidewalk"] = np.concatenate((sw, sa)) if sw is not None and len(sw) else sa


def _rink_apply(tile, ox: float, oz: float) -> None:
    x0 = min(p[0] for p in RINK)
    x1 = max(p[0] for p in RINK)
    z0 = min(p[1] for p in RINK)
    z1 = max(p[1] for p in RINK)
    if x1 < ox or x0 > ox + TILE or z1 < oz or z0 > oz + TILE:
        return

    P = sorted(RINK, key=lambda p: (p[0], p[1]))
    cr = lambda o, a, b: (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo: list[list[float]] = []
    up: list[list[float]] = []
    for p in P:
        while len(lo) >= 2 and cr(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    for p in reversed(P):
        while len(up) >= 2 and cr(up[-2], up[-1], p) <= 0:
            up.pop()
        up.append(p)
    hull = lo[:-1] + up[:-1]

    R = {"ped": [mk_convex(hull)], "car": []}
    plaza: list[float] = []
    S_dict = tile["S"]
    for name in ("grass", "grassU"):
        a = S_dict.get(name)
        if a is None or len(a) < 9:
            continue
        a_list = a.tolist()
        out: list[float] = []
        changed = False
        for i in range(0, len(a_list) - 8, 9):
            X0, Z0 = a_list[i] + ox, a_list[i + 2] + oz
            X1, Z1 = a_list[i + 3] + ox, a_list[i + 5] + oz
            X2, Z2 = a_list[i + 6] + ox, a_list[i + 8] + oz
            if max(X0, X1, X2) < x0 or min(X0, X1, X2) > x1 or max(Z0, Z1, Z2) < z0 or min(Z0, Z1, Z2) > z1:
                out.extend(a_list[i : i + 9])
                continue
            Sp = tp_split([[X0, a_list[i + 1], Z0], [X1, a_list[i + 4], Z1], [X2, a_list[i + 7], Z2]], R)
            if not Sp["plaza"]:
                out.extend(a_list[i : i + 9])
                continue
            changed = True
            for poly in Sp["road"]:
                for k in range(1, len(poly) - 1):
                    for p in (poly[0], poly[k], poly[k + 1]):
                        out.extend((p[0] - ox, p[1], p[2] - oz))
            for poly in Sp["plaza"]:
                for k in range(1, len(poly) - 1):
                    for p in (poly[0], poly[k], poly[k + 1]):
                        plaza.extend((p[0] - ox, p[1], p[2] - oz))
        if changed:
            S_dict[name] = np.array(out, dtype=np.float32)

    if plaza:
        p_arr = S_dict.get("path")
        pa = np.array(plaza, dtype=np.float32)
        S_dict["path"] = np.concatenate((p_arr, pa)) if p_arr is not None and len(p_arr) else pa


def apply(tile, ox: float, oz: float) -> None:
    if not CP32M:
        return
    _rink_apply(tile, ox, oz)
    _bow_apply(tile, ox, oz)
    _gap_apply(tile, ox, oz)
    _oak_apply(tile, ox, oz)
    _balc_apply(tile, ox, oz)


def cp_lm_keep_out(x: float, z: float) -> bool:
    if not CP32M:
        return False
    bx0, bz0 = BELV["O"]
    bx, bz = BELV["A"]
    ex = x - bx0
    ez = z - bz0
    u = ex * bx + ez * bz
    w = -ex * bz + ez * bx
    pu0, pu1, pw0, pw1 = BELV["PLAT"]
    return (pu0 - 8.0 < u < pu1 + 8.0 and pw0 - 8.0 < w < pw1 + 8.0) or (CPC33 and castle_keep_out(x, z))


def seats() -> list[dict]:
    if not CP32M:
        return []
    out: list[dict] = []
    ox, oz = BELV["O"]
    ax, az = BELV["A"]
    cx, cz = BELV["C"]
    B = cp_dem_to_world(39.6, cx, cz) if cp_relief_ready() else CP_DATUM + 6.0
    w = CASTLE_BENCH["w"] if CPC33 else BELV["PLAT"][2] + 1.0
    fx, fz = az, -ax
    yaw = math.atan2(fx, fz)
    us = CASTLE_BENCH["u"] if CPC33 else BELV["BENCH"]
    for g, u in enumerate(us):
        for du in (-0.55, 0.0, 0.55):
            out.append({
                "x": ox + ax * (u + du) - az * w,
                "y": B,
                "z": oz + az * (u + du) + ax * w,
                "yaw": yaw,
                "seat": 0.46,
                "kind": "bench",
                "group": 9100 + g,
            })
    lx, lz = LANDING["P"]
    W = _water_y("lake", 17.0, lx, lz + 4.0)
    y = W + 0.9
    for u in (1.45, 2.2, 2.95):
        out.append({"x": lx - 1.65, "y": y, "z": lz + u, "yaw": math.pi / 2.0, "seat": 0.48, "kind": "bench", "group": 9200})
    return out


def promenades() -> list[dict]:
    if not CP32M:
        return []
    L = _BOWL if _BOWL is not None else {"W": CP_DATUM - 1.0, "gS": CP_DATUM, "gN": CP_DATUM}
    out = [{"pts": bow_promenade(L["W"], L["gS"], L["gN"]), "busy": 4}]

    cx, cz = GAP["C"]
    ax, az = GAP["A"]
    E = GAP["HALF"] + GAP["RAMP"] + 4.0
    pts = []
    u = -E
    while u <= E + 1e-6:
        pts.append([cx + ax * u, 0.0, cz + az * u])
        u += 1.5
    out.append({"pts": pts, "busy": 3})

    cx, cz = BALC["C"]
    ax, az = BALC["A"]
    E = BALC["HU"] + 4.0
    for s in (-1.0, 1.0):
        pts = []
        u = -E
        while u <= E + 1e-6:
            pts.append([cx + ax * u - az * s * 6.1, 0.0, cz + az * u + ax * s * 6.1])
            u += 1.5
        out.append({"pts": pts, "busy": 2})

    F = oak_frame()
    cx, cz = F["C"]
    ax, az = F["A"]
    E = F["L"] / 2.0 + 4.0
    pts = []
    u = -E
    while u <= E + 1e-6:
        pts.append([cx + ax * u, 0.0, cz + az * u])
        u += 1.5
    out.append({"pts": pts, "busy": 2})
    return out


R1D_LAKE = {"water_y": _water_y}
