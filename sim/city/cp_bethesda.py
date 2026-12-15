"""CP32 part: Bethesda Terrace headless apply, promenades, seats, and queries."""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

from core.env.runtime import flag_on, get_query
from sim.city import cp_land as LAND
from sim.city.cp_relief import CP_DATUM, cp_dem_to_world, cp_relief, cp_relief_ready, cp_relief_vec
from sim.city.tsq_plaza import mk_convex, tp_split


CP32B = flag_on("cp32b", True)
LK14B = flag_on("lk14b", True)
_q_pad = get_query("cpbpad")
Q_PAD: Optional[float] = float(_q_pad) if _q_pad else None

TH = (16.85 * math.pi) / 180.0
C0 = (31.313, 976.286)
_NA = (math.sin(TH), -math.cos(TH))
_EB = (math.cos(TH), math.sin(TH))


def wld(a: float, b: float) -> tuple[float, float]:
    return (C0[0] + _NA[0] * a + _EB[0] * b, C0[1] + _NA[1] * a + _EB[1] * b)


def loc(x: float, z: float) -> tuple[float, float]:
    dx = x - C0[0]
    dz = z - C0[1]
    return (dx * _NA[0] + dz * _NA[1], dx * _EB[0] + dz * _EB[1])


def yaw_ab(h: float) -> float:
    da = math.cos(h)
    db = math.sin(h)
    return math.atan2(_NA[0] * da + _EB[0] * db, _NA[1] * da + _EB[1] * db)


class PLAN:
    lakeA = 23.8
    bay_c = 13.72
    bay_r = 13.79
    sideB = 23.8
    basinR = 14.63
    southA = -21.7
    stairFootA = -40.6
    landA0 = -47.0
    landA1 = -51.88
    stairTopA = -58.28
    stairB0 = 12.58
    stairB1 = 23.6
    wallIn = (11.57, 12.58)
    wallOut = (23.6, 24.4)
    arcadeA = -51.8
    arcadeT = 0.9
    arcadeB = 11.57
    bay9 = 2.91
    hallA1 = -51.8 - 5 * 2.91
    tunnelB = 1.5 * 2.91
    tunnelA1 = -51.8 - 10 * 2.91
    upperA1 = -67.0
    mallLandA = -86.0
    mallTopA = -104.07
    mallFl = 6.05
    mallB = 4.7
    mallWall = 1.0


BAY_OUT = PLAN.bay_c + PLAN.bay_r
BAY_HALF = math.sqrt(PLAN.bay_r ** 2 - (PLAN.sideB - PLAN.bay_c) ** 2)

LAKE_DEM = 16.6
FREE = 0.95
DROP = 5.79
SOUTH_UP = 0.24

CORE_A0 = -82.0
CORE_A1 = -51.8
CORE_B = 30.0
FADE = 45.0


def _lift_box() -> tuple[float, float, float, float]:
    xs: list[float] = []
    zs: list[float] = []
    for a, b in (
        (CORE_A0 - FADE, -CORE_B - FADE),
        (CORE_A0 - FADE, CORE_B + FADE),
        (CORE_A1 + FADE, -CORE_B - FADE),
        (CORE_A1 + FADE, CORE_B + FADE),
    ):
        x, z = wld(a, b)
        xs.append(x)
        zs.append(z)
    return (min(xs), min(zs), max(xs), max(zs))


LIFT_BOX = _lift_box()

_lv: Optional[dict] = None


def _lift_with(L: dict, x: float, z: float) -> float:
    if not L["ready"]:
        return 0.0
    a, b = loc(x, z)
    da = a - CORE_A1 if a > CORE_A1 else (CORE_A0 - a if a < CORE_A0 else 0.0)
    db = max(0.0, abs(b) - CORE_B)
    d = math.hypot(da, db)
    if d >= FADE:
        return 0.0
    t = d / FADE
    w = 1.0 - t * t * (3.0 - 2.0 * t)
    return (L["up"] - (CP_DATUM + 0.01 + cp_relief(x, z))) * w


def cpb_levels() -> dict:
    global _lv
    ready = cp_relief_ready()
    if _lv is not None and _lv["ready"] == ready:
        return _lv
    if not ready:
        up = CP_DATUM + 0.01
        low = up - DROP
        lake = low - FREE
    else:
        fx, fz = wld(PLAN.lakeA + 1.5, 0.0)
        lake = LAND.cp_water_level_y("lake", fx, fz)
        if lake is None or not math.isfinite(lake):
            lake = cp_dem_to_world(LAKE_DEM, fx, fz)
        low = lake + FREE
        up = low + DROP
    lv = {"ready": ready, "up": up, "low": low, "lake": lake, "south": low + SOUTH_UP, "drop": up - low}
    hx, hz = wld(PLAN.mallTopA - 0.8, 0.0)
    lv["mall"] = CP_DATUM + 0.01 + cp_relief(hx, hz) + _lift_with(lv, hx, hz) if ready else up
    _lv = lv
    return lv


def cpb_lift(x: float, z: float) -> float:
    if not CP32B:
        return 0.0
    return _lift_with(cpb_levels(), x, z)


CUT = (
    {"a0": PLAN.stairFootA, "a1": PLAN.lakeA + 0.7, "b0": -PLAN.wallOut[1], "b1": PLAN.wallOut[1]},
    {"a0": PLAN.lakeA, "a1": BAY_OUT + 0.7, "b0": -BAY_HALF - 0.7, "b1": BAY_HALF + 0.7},
    {"a0": -BAY_HALF - 0.7, "a1": BAY_HALF + 0.7, "b0": -BAY_OUT - 0.9, "b1": BAY_OUT + 0.9},
    {"a0": PLAN.upperA1, "a1": PLAN.stairFootA, "b0": -PLAN.wallOut[1] - 0.2, "b1": PLAN.wallOut[1] + 0.2},
    {"a0": PLAN.mallTopA - 0.45, "a1": PLAN.tunnelA1 + 0.3, "b0": -PLAN.mallB - PLAN.mallWall - 0.2, "b1": PLAN.mallB + PLAN.mallWall + 0.2},
)
SUNK = (
    {"a0": PLAN.arcadeA, "a1": BAY_OUT + 0.7, "b0": -BAY_OUT - 0.9, "b1": BAY_OUT + 0.9},
    {"a0": PLAN.stairTopA, "a1": PLAN.stairFootA, "b0": -PLAN.wallOut[1] - 0.2, "b1": PLAN.wallOut[1] + 0.2},
    {"a0": PLAN.tunnelA1, "a1": PLAN.arcadeA, "b0": -PLAN.arcadeB - 1.0, "b1": PLAN.arcadeB + 1.0},
    {"a0": PLAN.mallTopA - 0.3, "a1": PLAN.tunnelA1, "b0": -PLAN.mallB - PLAN.mallWall - 0.2, "b1": PLAN.mallB + PLAN.mallWall + 0.2},
)


def _on_structure(a: float, b: float) -> bool:
    ab = abs(b)
    if PLAN.stairFootA - 0.1 < a < PLAN.lakeA + 0.7 and ab < PLAN.wallOut[1] + 0.1:
        return True
    if a > PLAN.lakeA - 0.1 and math.hypot(a - PLAN.bay_c, b) < PLAN.bay_r + 0.75:
        return True
    if ab > PLAN.sideB - 0.1 and math.hypot(a, ab - PLAN.bay_c) < PLAN.bay_r + 0.75:
        return True
    if PLAN.upperA1 - 0.1 < a <= PLAN.stairFootA and ab < PLAN.wallOut[1] + 0.3:
        return True
    if PLAN.mallTopA - 0.6 < a < PLAN.tunnelA1 + 0.4 and ab < PLAN.mallB + PLAN.mallWall + 0.3:
        return True
    return False


def _in_box(a: float, b: float, B: dict, pad: float = 0.0) -> bool:
    return B["a0"] - pad < a < B["a1"] + pad and B["b0"] - pad < b < B["b1"] + pad


def _box_dist(a: float, b: float, B: dict) -> float:
    return math.hypot(max(0.0, B["a0"] - a, a - B["a1"]), max(0.0, B["b0"] - b, b - B["b1"]))


def cpb_inside(x: float, z: float, pad: float = 0.0) -> bool:
    if not CP32B:
        return False
    a, b = loc(x, z)
    return any(_in_box(a, b, B, pad) for B in CUT)


def _quad_of(B: dict) -> dict:
    return mk_convex([wld(B["a0"], B["b0"]), wld(B["a0"], B["b1"]), wld(B["a1"], B["b1"]), wld(B["a1"], B["b0"])])


def _lk14_clamp(a: float, b: float) -> tuple[float, float, bool]:
    c = PLAN.bay_c
    R = PLAN.bay_r - 0.05
    span = BAY_HALF + 1.2
    cx = cz = None
    if a > PLAN.lakeA and abs(b) < span:
        cx, cz = c, 0.0
    elif abs(b) > PLAN.sideB and abs(a) < span:
        cx, cz = 0.0, (c if b > 0 else (-c if b < 0 else 0.0))
    if cx is None:
        return (a, b, False)
    da = a - cx
    db = b - cz
    d = math.hypot(da, db)
    if d <= R:
        return (a, b, False)
    return (cx + (da * R) / d, cz + (db * R) / d, True)


def _walk_pieces(L: dict) -> list[tuple[float, float, float, float, float, float]]:
    P: list[tuple[float, float, float, float, float, float]] = []
    H = 0.30
    s = L["south"]
    up = L["up"]
    lo = L["low"]

    def fl(a0: float, a1: float, b0: float, b1: float, y0: float, y1: Optional[float] = None) -> None:
        yy1 = y0 if y1 is None else y1
        P.append((a0, a1, b0, b1, y0 - H, yy1 - H))

    fl(PLAN.southA, PLAN.lakeA, -PLAN.sideB, PLAN.sideB, lo)
    fl(-BAY_HALF + 1.0, BAY_HALF - 1.0, -BAY_OUT + 0.6, -PLAN.sideB, lo)
    fl(-BAY_HALF + 1.0, BAY_HALF - 1.0, PLAN.sideB, BAY_OUT - 0.6, lo)
    fl(PLAN.lakeA, BAY_OUT - 0.6, -BAY_HALF + 1.0, BAY_HALF - 1.0, lo)
    fl(PLAN.stairFootA, PLAN.southA, -PLAN.sideB, PLAN.sideB, lo)
    fl(PLAN.tunnelA1, PLAN.stairFootA, -PLAN.arcadeB, PLAN.arcadeB, lo)
    h1 = (up - s) / 2.0
    for sg in (-1, 1):
        b0 = -PLAN.stairB1 if sg < 0 else PLAN.stairB0
        b1 = -PLAN.stairB0 if sg < 0 else PLAN.stairB1
        P.append((PLAN.landA0, PLAN.stairFootA, b0, b1, s + h1 - H - 0.05, s - H))
        fl(PLAN.landA1, PLAN.landA0, b0, b1, s + h1)
        P.append((PLAN.stairTopA, PLAN.landA1, b0, b1, up - H - 0.05, s + h1 - H))
    fl(PLAN.upperA1 - 0.4, PLAN.stairTopA, -PLAN.wallOut[1], PLAN.wallOut[1], up)
    fl(PLAN.stairTopA, PLAN.arcadeA - PLAN.arcadeT, -PLAN.arcadeB, PLAN.arcadeB, up)
    fl(PLAN.mallLandA, PLAN.tunnelA1, -PLAN.mallB, PLAN.mallB, lo)
    mt = L.get("mall", up)
    P.append((PLAN.mallLandA - PLAN.mallFl, PLAN.mallLandA, -PLAN.mallB, PLAN.mallB, s + (mt - s) / 2.0 - H - 0.05, s - H))
    fl(PLAN.mallTopA + PLAN.mallFl, PLAN.mallLandA - PLAN.mallFl, -PLAN.mallB, PLAN.mallB, s + (mt - s) / 2.0)
    P.append((PLAN.mallTopA - 0.6, PLAN.mallTopA + PLAN.mallFl, -PLAN.mallB, PLAN.mallB, mt - H, s + (mt - s) / 2.0 - H - 0.05))
    return P


SECTIONS = (
    "asphalt", "sidewalk", "curb", "paintW", "paintY", "grass", "path",
    "paintG", "brick", "gutter", "busred", "warn", "warnIron", "grassU", "plaza", "gravel",
)


def _reach_box() -> tuple[float, float, float, float]:
    xs: list[float] = []
    zs: list[float] = []
    for B in (*CUT, *SUNK):
        for a, b in (
            (B["a0"] - 80.0, B["b0"] - 80.0),
            (B["a0"] - 80.0, B["b1"] + 80.0),
            (B["a1"] + 80.0, B["b0"] - 80.0),
            (B["a1"] + 80.0, B["b1"] + 80.0),
        ):
            x, z = wld(a, b)
            xs.append(x)
            zs.append(z)
    return (min(xs), min(zs), max(xs), max(zs))


_REACH = _reach_box()


def _fill_holes(tile, ox: float, oz: float, Tn: np.ndarray, res: int, L: dict) -> None:
    S_dict = tile["S"]
    n = res + 1
    cw = 512.0 / res
    Tgrid = Tn.reshape(n, n)
    cell_min = np.minimum(np.minimum(Tgrid[:-1, :-1], Tgrid[:-1, 1:]), np.minimum(Tgrid[1:, :-1], Tgrid[1:, 1:]))
    jj_m, ii_m = np.nonzero(cell_min < L["low"] + 0.5)
    if jj_m.size == 0:
        return
    i0, i1 = int(ii_m.min()), int(ii_m.max())
    j0, j1 = int(jj_m.min()), int(jj_m.max())
    X0 = i0 * cw
    Z0 = j0 * cw
    W = int(round((i1 + 1 - i0) * cw))
    H = int(round((j1 + 1 - j0) * cw))
    G = np.zeros(W * H, dtype=np.uint8)
    GY = np.full(W * H, 1e9, dtype=np.float32)

    for name in SECTIONS:
        a = S_dict.get(name)
        if a is None or len(a) < 9:
            continue
        nt = len(a) // 9
        T = np.asarray(a[: nt * 9], dtype=np.float64).reshape(nt, 3, 3)
        p0, y0, q0 = T[:, 0, 0] - X0, T[:, 0, 1], T[:, 0, 2] - Z0
        p1, y1, q1 = T[:, 1, 0] - X0, T[:, 1, 1], T[:, 1, 2] - Z0
        p2, y2, q2 = T[:, 2, 0] - X0, T[:, 2, 1], T[:, 2, 2] - Z0
        mnx = np.minimum(p0, np.minimum(p1, p2))
        mxx = np.maximum(p0, np.maximum(p1, p2))
        mnz = np.minimum(q0, np.minimum(q1, q2))
        mxz = np.maximum(q0, np.maximum(q1, q2))
        cx0 = np.maximum(0, np.floor(mnx).astype(np.int32))
        cx1 = np.minimum(W - 1, np.ceil(mxx).astype(np.int32))
        cz0 = np.maximum(0, np.floor(mnz).astype(np.int32))
        cz1 = np.minimum(H - 1, np.ceil(mxz).astype(np.int32))
        d = (q1 - q2) * (p0 - p2) + (p2 - p1) * (q0 - q2)
        ok = (mxx >= 0.0) & (mnx <= W) & (mxz >= 0.0) & (mnz <= H) & (cx1 >= cx0) & (cz1 >= cz0) & (np.abs(d) >= 1e-9)
        if not np.any(ok):
            continue
        p0, y0, q0 = p0[ok], y0[ok], q0[ok]
        p1, y1, q1 = p1[ok], y1[ok], q1[ok]
        p2, y2, q2 = p2[ok], y2[ok], q2[ok]
        d = d[ok]
        cx0, cx1, cz0, cz1 = cx0[ok], cx1[ok], cz0[ok], cz1[ok]
        sx = cx1 - cx0 + 1
        sz = cz1 - cz0 + 1
        areas = sx * sz
        tot = int(areas.sum())
        if tot == 0:
            continue
        starts = np.cumsum(areas) - areas
        tid = np.repeat(np.arange(len(d), dtype=np.int32), areas)
        loc_i = np.arange(tot, dtype=np.int32) - np.repeat(starts, areas)
        sx_e = sx[tid]
        xi = cx0[tid] + (loc_i % sx_e)
        zi = cz0[tid] + (loc_i // sx_e)
        idx = zi * W + xi
        px = xi + 0.5
        pz = zi + 0.5
        dq12 = (q1 - q2)[tid]
        dp21 = (p2 - p1)[tid]
        dq20 = (q2 - q0)[tid]
        dp02 = (p0 - p2)[tid]
        tp2 = p2[tid]
        tq2 = q2[tid]
        td = d[tid]
        ty0, ty1, ty2 = y0[tid], y1[tid], y2[tid]

        l0 = (dq12 * (px - tp2) + dp21 * (pz - tq2)) / td
        l1 = (dq20 * (px - tp2) + dp02 * (pz - tq2)) / td
        l2 = 1.0 - l0 - l1
        center_hit = (l0 > -0.08) & (l1 > -0.08) & (l2 > -0.08)
        if np.any(center_hit):
            G[idx[center_hit]] = 1

        touch = center_hit.copy()
        ymin = l0 * ty0 + l1 * ty1 + l2 * ty2
        for oxq, ozq in ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)):
            qx = xi + oxq
            qz = zi + ozq
            m0 = (dq12 * (qx - tp2) + dp21 * (qz - tq2)) / td
            m1 = (dq20 * (qx - tp2) + dp02 * (qz - tq2)) / td
            m2 = 1.0 - m0 - m1
            touch |= (m0 > -0.08) & (m1 > -0.08) & (m2 > -0.08)
            ymin = np.minimum(ymin, m0 * ty0 + m1 * ty1 + m2 * ty2)
        if np.any(touch):
            np.minimum.at(GY, idx[touch], ymin[touch].astype(np.float32))

    xs_g = np.arange(W, dtype=np.float64)
    zs_g = np.arange(H, dtype=np.float64)
    gx_m, gz_m = np.meshgrid(xs_g, zs_g)
    lx_a = (X0 + gx_m).ravel()
    lz_a = (Z0 + gz_m).ravel()
    wx_a = lx_a + ox + 0.5
    wz_a = lz_a + oz + 0.5
    dx_a = wx_a - C0[0]
    dz_a = wz_a - C0[1]
    a_arr = dx_a * _NA[0] + dz_a * _NA[1]
    b_arr = dx_a * _EB[0] + dz_a * _EB[1]
    ab_arr = np.abs(b_arr)
    on_s = (
        ((PLAN.stairFootA - 0.1 < a_arr) & (a_arr < PLAN.lakeA + 0.7) & (ab_arr < PLAN.wallOut[1] + 0.1))
        | ((a_arr > PLAN.lakeA - 0.1) & (np.hypot(a_arr - PLAN.bay_c, b_arr) < PLAN.bay_r + 0.75))
        | ((ab_arr > PLAN.sideB - 0.1) & (np.hypot(a_arr, ab_arr - PLAN.bay_c) < PLAN.bay_r + 0.75))
        | ((PLAN.upperA1 - 0.1 < a_arr) & (a_arr <= PLAN.stairFootA) & (ab_arr < PLAN.wallOut[1] + 0.3))
        | ((PLAN.mallTopA - 0.6 < a_arr) & (a_arr < PLAN.tunnelA1 + 0.4) & (ab_arr < PLAN.mallB + PLAN.mallWall + 0.3))
    )
    cand_idx = np.nonzero(~on_s)[0]
    if cand_idx.size == 0:
        return
    l_ready = L["ready"]
    lake_cut = PLAN.lakeA - 4.0
    c_wx = wx_a[cand_idx]
    c_wz = wz_a[cand_idx]
    c_a = a_arr[cand_idx]
    c_b = b_arr[cand_idx]
    c_lx = lx_a[cand_idx]
    c_lz = lz_a[cand_idx]

    # Filter water only for points past lake_cut
    water_check = np.nonzero(c_a > lake_cut)[0]
    keep_mask = np.ones(cand_idx.size, dtype=bool)
    if water_check.size:
        w_y = LAND.cp_water_y
        c_wx_l = c_wx.tolist()
        c_wz_l = c_wz.tolist()
        for ci in water_check.tolist():
            if w_y(c_wx_l[ci], c_wz_l[ci]) is not None:
                keep_mask[ci] = False
    cand_idx = cand_idx[keep_mask]
    if cand_idx.size == 0:
        return
    c_wx = wx_a[cand_idx]
    c_wz = wz_a[cand_idx]
    c_a = a_arr[cand_idx]
    c_b = b_arr[cand_idx]
    c_lx = lx_a[cand_idx]
    c_lz = lz_a[cand_idx]

    if l_ready:
        lv = cpb_levels()
        rel = cp_relief_vec(c_wx, c_wz)
        da = np.where(c_a > CORE_A1, c_a - CORE_A1, np.where(c_a < CORE_A0, CORE_A0 - c_a, 0.0))
        db = np.maximum(0.0, np.abs(c_b) - CORE_B)
        dd = np.hypot(da, db)
        t = np.clip(dd / FADE, 0.0, 1.0)
        w = np.where(dd >= FADE, 0.0, 1.0 - t * t * (3.0 - 2.0 * t))
        lift = (lv["up"] - (CP_DATUM + 0.01 + rel)) * w
        yG = CP_DATUM + rel + lift
    else:
        yG = np.full(cand_idx.size, CP_DATUM, dtype=np.float64)

    g_c = G[cand_idx] != 0
    gy_c = GY[cand_idx].astype(np.float64)
    yv = np.where(
        g_c,
        np.minimum(yG, gy_c) - 0.06,
        np.where(gy_c < 1e8, np.minimum(yG - 0.005, gy_c - 0.06), yG - 0.005),
    ).astype(np.float32)

    m = cand_idx.size
    lxv = c_lx.astype(np.float32)
    lzv = c_lz.astype(np.float32)
    q = np.empty((m, 6, 3), dtype=np.float32)
    q[:, 0, 0] = lxv;       q[:, 0, 1] = yv; q[:, 0, 2] = lzv
    q[:, 1, 0] = lxv;       q[:, 1, 1] = yv; q[:, 1, 2] = lzv + 1.0
    q[:, 2, 0] = lxv + 1.0; q[:, 2, 1] = yv; q[:, 2, 2] = lzv + 1.0
    q[:, 3, 0] = lxv;       q[:, 3, 1] = yv; q[:, 3, 2] = lzv
    q[:, 4, 0] = lxv + 1.0; q[:, 4, 1] = yv; q[:, 4, 2] = lzv + 1.0
    q[:, 5, 0] = lxv + 1.0; q[:, 5, 1] = yv; q[:, 5, 2] = lzv
    ga = q.reshape(-1)
    g = S_dict.get("grass")
    S_dict["grass"] = np.concatenate((g, ga)) if g is not None and len(g) else ga


def apply(tile, ox: float, oz: float) -> None:
    if not CP32B:
        return
    if _REACH[2] < ox or _REACH[0] > ox + 512.0 or _REACH[3] < oz or _REACH[1] > oz + 512.0:
        return
    L = cpb_levels()
    S_dict = tile["S"]

    if L["ready"]:
        LB = LIFT_BOX
        for name in SECTIONS:
            a = S_dict.get(name)
            if a is None or len(a) < 9:
                continue
            arr = None
            a_list = a.tolist()
            for i in range(0, len(a_list) - 2, 3):
                x = a_list[i] + ox
                z = a_list[i + 2] + oz
                if x < LB[0] or x > LB[2] or z < LB[1] or z > LB[3]:
                    continue
                d = cpb_lift(x, z)
                if d != 0.0:
                    if arr is None:
                        arr = a.copy()
                    arr[i + 1] = arr[i + 1] + d
            if arr is not None:
                S_dict[name] = arr

    R = {"ped": [_quad_of(B) for B in CUT], "car": []}
    bb = (
        min(C["bb"][0] for C in R["ped"]),
        min(C["bb"][1] for C in R["ped"]),
        max(C["bb"][2] for C in R["ped"]),
        max(C["bb"][3] for C in R["ped"]),
    )
    if not (bb[2] < ox or bb[0] > ox + 512.0 or bb[3] < oz or bb[1] > oz + 512.0):
        for name in SECTIONS:
            a = S_dict.get(name)
            if a is None or len(a) < 9:
                continue
            out: list[float] = []
            changed = False
            a_list = a.tolist()
            for i in range(0, len(a_list) - 8, 9):
                x0, z0 = a_list[i] + ox, a_list[i + 2] + oz
                x1, z1 = a_list[i + 3] + ox, a_list[i + 5] + oz
                x2, z2 = a_list[i + 6] + ox, a_list[i + 8] + oz
                if max(x0, x1, x2) < bb[0] or min(x0, x1, x2) > bb[2] or max(z0, z1, z2) < bb[1] or min(z0, z1, z2) > bb[3]:
                    out.extend(a_list[i : i + 9])
                    continue
                pa, pb = loc(x0, z0)
                qa, qb = loc(x1, z1)
                ra, rb = loc(x2, z2)
                A0, A1 = min(pa, qa, ra), max(pa, qa, ra)
                B0, B1 = min(pb, qb, rb), max(pb, qb, rb)
                if not any(A1 > B["a0"] and A0 < B["a1"] and B1 > B["b0"] and B0 < B["b1"] for B in CUT):
                    out.extend(a_list[i : i + 9])
                    continue
                Sp = tp_split([[x0, a_list[i + 1], z0], [x1, a_list[i + 4], z1], [x2, a_list[i + 7], z2]], R)
                if not Sp["plaza"]:
                    out.extend(a_list[i : i + 9])
                    continue
                changed = True
                for poly in Sp["road"]:
                    for k in range(1, len(poly) - 1):
                        for p in (poly[0], poly[k], poly[k + 1]):
                            out.extend((p[0] - ox, p[1], p[2] - oz))
            if changed:
                S_dict[name] = np.array(out, dtype=np.float32)

    walk: list[float] = []
    for a0, a1, b0, b1, y0, y1 in _walk_pieces(L):
        na = max(1, math.ceil((a1 - a0) / 1.5))
        nb = max(1, math.ceil((b1 - b0) / 1.5))
        da = a1 - a0 or 1.0

        def yA(a: float) -> float:
            return y0 + ((y1 - y0) * (a - a0)) / da

        for i in range(na):
            A0 = a0 + ((a1 - a0) * i) / na
            A1 = a0 + ((a1 - a0) * (i + 1)) / na
            am = (A0 + A1) * 0.5
            for j in range(nb):
                B0 = b0 + ((b1 - b0) * j) / nb
                B1 = b0 + ((b1 - b0) * (j + 1)) / nb
                bm = (B0 + B1) * 0.5
                if math.hypot(am, bm) < PLAN.basinR - 0.6:
                    continue
                cx, cz = wld(am, bm)
                if cx < ox - 2.0 or cx > ox + 514.0 or cz < oz - 2.0 or cz > oz + 514.0:
                    continue
                corners = ((A0, B0), (A1, B0), (A1, B1), (A0, B1))
                if LK14B:
                    cs = [_lk14_clamp(a, b) for a, b in corners]
                    if all(c[2] for c in cs):
                        continue
                    q = [(x - ox, yA(a), z - oz) for a, b, _ in cs for x, z in (wld(a, b),)]
                else:
                    q = [(x - ox, yA(a), z - oz) for a, b in corners for x, z in (wld(a, b),)]
                for k in (0, 2, 1, 0, 3, 2):
                    walk.extend(q[k])
    if walk:
        sw = S_dict.get("sidewalk")
        wa = np.array(walk, dtype=np.float32)
        S_dict["sidewalk"] = np.concatenate((sw, wa)) if sw is not None and len(sw) else wa

    res = tile["header"].get("res", 0)
    T = S_dict.get("terrain")
    if T is not None and res:
        n = res + 1
        cw = 512.0 / res
        SUNK_PAD = Q_PAD if Q_PAD is not None else max(6.0, cw * 1.5)
        lowered = 0
        Tn = T.copy()
        for j in range(n):
            z = oz + j * cw
            for i in range(n):
                x = ox + i * cw
                k = j * n + i
                if L["ready"]:
                    Tn[k] = float(Tn[k]) + cpb_lift(x, z)
                a, b = loc(x, z)
                if any(_box_dist(a, b, B) < SUNK_PAD for B in SUNK):
                    y = L["low"] - 0.45
                    if float(Tn[k]) > y:
                        Tn[k] = y
                        lowered += 1
        S_dict["terrain"] = Tn
        if lowered:
            _fill_holes(tile, ox, oz, Tn, res, L)


def _p3(a: float, b: float) -> list[float]:
    x, z = wld(a, b)
    return [x, 0.0, z]


def promenades() -> list[dict]:
    if not CP32B:
        return []
    out: list[dict] = []
    for r, busy in ((18.2, 4), (19.5, 3)):
        pts = []
        for k in range(37):
            t = (k / 36.0) * math.pi * 2.0
            pts.append(_p3(math.cos(t) * r, math.sin(t) * r))
        out.append({"pts": pts, "busy": busy})
    out.append({"pts": [_p3(PLAN.lakeA + 2.5, 0.0), _p3(17.0, 0.0)], "busy": 3})
    out.append({"pts": [_p3(-16.6, 0.0), _p3(-30.0, 0.0), _p3(-45.0, 0.0), _p3(-58.0, 0.0), _p3(-72.0, 0.0), _p3(PLAN.mallLandA + 0.5, 0.0), _p3(-95.0, 0.0), _p3(PLAN.mallTopA - 4.0, 0.0)], "busy": 5})
    out.append({"pts": [_p3(-16.6, 2.4), _p3(-30.0, 3.0), _p3(-45.0, 3.0), _p3(-60.0, 2.4), _p3(-74.0, 2.2), _p3(PLAN.mallLandA + 0.5, 2.6), _p3(-95.0, 2.6), _p3(PLAN.mallTopA - 4.0, 2.6)], "busy": 4})
    out.append({"pts": [_p3(-16.6, -2.4), _p3(-30.0, -3.0), _p3(-45.0, -3.0), _p3(-60.0, -2.4), _p3(-74.0, -2.2), _p3(PLAN.mallLandA + 0.5, -2.6), _p3(-95.0, -2.6), _p3(PLAN.mallTopA - 4.0, -2.6)], "busy": 4})
    for sg in (-1.0, 1.0):
        out.append({"pts": [_p3(-44.0, sg * 8.0), _p3(-58.0, sg * 8.0), _p3(-64.5, sg * 8.0), _p3(-64.5, sg * 5.0)], "busy": 2})
        out.append({"pts": [_p3(-12.0, sg * 15.5), _p3(-30.0, sg * 18.1), _p3(PLAN.stairFootA + 0.5, sg * 18.1), _p3(PLAN.landA0 - 2.4, sg * 18.1), _p3(PLAN.stairTopA - 1.5, sg * 18.1), _p3(-63.5, sg * 12.0)], "busy": 4})
        out.append({"pts": [_p3(-26.0, sg * 15.0), _p3(PLAN.stairFootA + 0.5, sg * 15.0), _p3(PLAN.stairTopA - 1.5, sg * 15.0), _p3(-64.5, sg * 20.0)], "busy": 3})
    out.append({"pts": [_p3(-63.2, -22.5), _p3(-63.2, 0.0), _p3(-63.2, 22.5)], "busy": 4})
    out.append({"pts": [_p3(-55.3, -9.8), _p3(-55.3, 9.8)], "busy": 2})
    out.append({"pts": [_p3(PLAN.lakeA - 1.4, -21.5), _p3(PLAN.lakeA - 1.4, -9.0), _p3(BAY_OUT - 2.2, 0.0), _p3(PLAN.lakeA - 1.4, 9.0), _p3(PLAN.lakeA - 1.4, 21.5)], "busy": 3})
    for sg in (-1.0, 1.0):
        out.append({"pts": [_p3(21.0, sg * 20.5), _p3(12.0, sg * 21.5), _p3(0.0, sg * 21.8), _p3(-12.0, sg * 21.5), _p3(-19.8, sg * 20.8)], "busy": 2})
    return out


_seats: Optional[dict] = None


def seats() -> list[dict]:
    global _seats
    if not CP32B:
        return []
    ready = cp_relief_ready()
    if _seats is not None and _seats["ready"] == ready:
        return _seats["list"]
    L = cpb_levels()
    lst: list[dict] = []
    rim_y = L["low"]
    rim_h = 0.45
    r = PLAN.basinR + 0.14
    g = 0
    for k in range(110):
        t = (k / 110.0) * math.pi * 2.0
        a = math.cos(t) * r
        b = math.sin(t) * r
        x, z = wld(a, b)
        if k % 3 == 0:
            g += 1
        lst.append({"x": round(x, 3), "y": round(rim_y, 3), "z": round(z, 3), "yaw": round(yaw_ab(t), 4), "seat": rim_h, "kind": "bench", "group": 1000 + g})
    b = -21.6
    while b <= 21.6 + 1e-9:
        if abs(b) >= BAY_HALF + 0.8:
            x, z = wld(PLAN.lakeA + 0.1, b)
            lst.append({"x": round(x, 3), "y": round(L["low"], 3), "z": round(z, 3), "yaw": round(yaw_ab(math.pi), 4), "seat": 0.54, "kind": "bench", "group": 2000 + math.floor((b + 30.0) / 2.7)})
        b += 0.9
    _seats = {"ready": ready, "list": lst}
    return lst
