"""ST38: 125th St subway entrances (Lenox & St Nicholas), sidewalk fills, openings, and gap-fill."""

from __future__ import annotations

import math
from typing import Optional

import mapbox_earcut as earcut
import numpy as np

from core.env.runtime import flag_on


ST38 = flag_on("st38", True)

ENT38 = [
    {"id": "lenA", "x": 2148.795, "z": -2733.544, "yaw": -0.5237, "L": 5.54, "W": 2.45, "lines": "23", "dir": "Downtown & Brooklyn", "display": 1, "bside": -1, "globes": "lenox", "mta": [40.8076973, -73.9457523]},
    {"id": "lenB", "x": 2165.215, "z": -2763.052, "yaw": 2.6505, "L": 5.54, "W": 2.45, "lines": "23", "dir": "Downtown & Brooklyn", "display": 1, "bside": 1, "globes": "lenox", "mta": [40.8079975, -73.94553]},
    {"id": "lenC", "x": 2189.022, "z": -2751.755, "yaw": 2.6326, "L": 5.54, "W": 2.45, "lines": "23", "dir": "Uptown & The Bronx", "display": 1, "bside": -1, "globes": "lenox", "mta": [40.8078903, -73.9452282]},
    {"id": "lenD", "x": 2171.943, "z": -2720.678, "yaw": -0.4958, "L": 5.54, "W": 2.45, "lines": "23", "dir": "Uptown & The Bronx", "display": 1, "bside": 1, "globes": "lenox", "mta": [40.8075694, -73.9454604]},
    {"id": "snS1", "x": 1544.778, "z": -3061.537, "yaw": -0.5034, "L": 5.54, "W": 2.45, "lines": "ACBD", "dir": "", "display": 0, "bside": -1, "globes": "curbside", "mta": [40.8106533, -73.9528842]},
    {"id": "snS2", "x": 1567.47, "z": -3101.668, "yaw": 2.6399, "L": 5.54, "W": 2.45, "lines": "ACBD", "dir": "", "display": 0, "bside": 1, "globes": "curbside", "mta": [40.8110144, -73.952615], "note": "Elevator across 125 St"},
    {"id": "snS3", "x": 1568.505, "z": -3047.628, "yaw": -0.5042, "L": 5.54, "W": 2.45, "lines": "ACBD", "dir": "", "display": 0, "bside": 1, "globes": "curbside", "mta": [40.8105235, -73.9525916]},
    {"id": "snS4", "x": 1590.488, "z": -3088.314, "yaw": 2.6374, "L": 5.54, "W": 2.45, "lines": "ACBD", "dir": "", "display": 1, "bside": -1, "globes": "curbside", "mta": [40.8108896, -73.9523308], "note": "Elevator across 125 St"},
    {"id": "snEL", "kind": "elev", "x": 1546.868, "z": -3074.867, "yaw": 1.0696, "lines": "ACBD", "frame": "green", "mta": [40.8107815, -73.9528525]},
]

FILL38 = [
    {"ext": [[2124.961, -2783.295], [2161.402, -2763.032], [2162.829, -2763.97], [2176.773, -2790.04], [2167.976, -2790.04], [2155.138, -2766.753], [2124.959, -2783.424]], "holes": []},
    {"ext": [[2124.961, -2749.019], [2140.291, -2740.522], [2140.291, -2740.522], [2140.291, -2740.522], [2140.291, -2740.521], [2140.292, -2740.521], [2140.292, -2740.521], [2140.292, -2740.521], [2140.292, -2740.521], [2140.292, -2740.521], [2140.292, -2740.52], [2140.292, -2740.52], [2140.292, -2740.52], [2140.292, -2740.52], [2140.292, -2740.52], [2140.292, -2740.519], [2140.292, -2740.519], [2140.292, -2740.519], [2140.201, -2740.356], [2140.31, -2740.285], [2140.073, -2739.7], [2140.247, -2739.602], [2140.248, -2739.597], [2139.46, -2738.198], [2139.053, -2737.2], [2131.047, -2723.26], [2127.337, -2716.672], [2124.96, -2712.37], [2124.96, -2699.96], [2126.472, -2699.96], [2147.283, -2735.999], [2146.553, -2737.428], [2124.96, -2749.435]], "holes": []},
    {"ext": [[2191.788, -2747.174], [2195.087, -2745.34], [2206.148, -2765.341], [2209.828, -2772.001], [2215.04, -2781.421], [2215.04, -2790.04], [2212.32, -2790.039], [2192.961, -2754.217], [2192.319, -2752.811], [2191.87, -2750.01], [2191.305, -2748.601]], "holes": []},
    {"ext": [[2168.935, -2699.96], [2178.668, -2717.621], [2178.668, -2717.621], [2178.668, -2717.621], [2178.669, -2717.621], [2178.669, -2717.622], [2178.669, -2717.622], [2178.669, -2717.622], [2178.669, -2717.622], [2178.669, -2717.622], [2178.67, -2717.622], [2178.67, -2717.622], [2178.67, -2717.622], [2178.815, -2717.627], [2179.472, -2718.809], [2176.807, -2720.29], [2175.376, -2720.048], [2164.156, -2699.96]], "holes": []},
]

RISE = 0.178
RUN = 0.279
PLINTH = 0.25
LAND = 0.35
NSTEP = 24
LANDING = 1.6
SIDEWALK_Y = 3.52


def _rot(yaw: float, lx: float, lz: float) -> tuple[float, float]:
    c, s = math.cos(yaw), math.sin(yaw)
    return (lx * c + lz * s, -lx * s + lz * c)


def to_world(e: dict, lx: float, lz: float) -> tuple[float, float]:
    dx, dz = _rot(e["yaw"], lx, lz)
    return (e["x"] + dx, e["z"] + dz)


def to_local(e: dict, x: float, z: float) -> tuple[float, float]:
    dx, dz = x - e["x"], z - e["z"]
    c, s = math.cos(e["yaw"]), math.sin(e["yaw"])
    return (dx * c - dz * s, dx * s + dz * c)


def _hole_of(e: dict) -> dict:
    return {
        "x0": -e["W"] / 2.0 + PLINTH,
        "x1": e["W"] / 2.0 - PLINTH,
        "z0": -e["L"] / 2.0 + PLINTH,
        "z1": e["L"] / 2.0 - LAND,
    }


def st38_inside(x: float, z: float, pad: float = 0.3) -> bool:
    if not ST38:
        return False
    for e in ENT38:
        lx, lz = to_local(e, x, z)
        is_el = e.get("kind") == "elev"
        W = 2.46 if is_el else e["W"]
        L = 2.76 if is_el else e["L"]
        if abs(lx) < W / 2.0 + pad and abs(lz) < L / 2.0 + pad + (1.1 if is_el else 0.0):
            return True
    return False


def st38_push_out(x: float, z: float, pad: float = 0.35) -> Optional[tuple[float, float]]:
    if not ST38:
        return None
    for e in ENT38:
        is_el = e.get("kind") == "elev"
        W = (2.46 if is_el else e["W"]) / 2.0 + pad
        L = (2.76 if is_el else e["L"]) / 2.0 + pad
        lx, lz = to_local(e, x, z)
        if abs(lx) >= W or abs(lz) >= L:
            continue
        across = (W - abs(lx)) < (L - abs(lz))
        if across:
            sx = -1.0 if lx < 0.0 else 1.0
            return to_world(e, sx * W, lz)
        sz = -1.0 if lz < 0.0 else 1.0
        return to_world(e, lx, sz * L)
    return None


_LAT0 = 40.7831
_LON0 = -73.9712
_M_LAT = 111132.0
_M_LON = 111320.0 * math.cos(_LAT0 * math.pi / 180.0)
_MTA_XZ = [((e["mta"][1] - _LON0) * _M_LON, -(e["mta"][0] - _LAT0) * _M_LAT) for e in ENT38]


def st38_replaces(x: float, z: float) -> bool:
    return ST38 and any(math.hypot(x - mx, z - mz) < 1.5 for mx, mz in _MTA_XZ)


def st38_rows() -> list:
    if not ST38:
        return []
    out = []
    for e in ENT38:
        if e.get("kind") == "elev":
            out.append(["subElev", e["x"], e["z"], e["yaw"], {"lines": e["lines"], "frame": e["frame"]}])
        else:
            out.append([
                "sub38",
                e["x"],
                e["z"],
                e["yaw"],
                {
                    "L": e["L"],
                    "W": e["W"],
                    "lines": e["lines"],
                    "dir": e["dir"],
                    "display": e["display"],
                    "bside": e["bside"],
                    "globes": e["globes"],
                    "note": e.get("note", ""),
                    "adv": round(abs(e["x"])) % 6,
                    "len": 12,
                },
            ])
    return out


WALK_KINDS = ("sidewalk", "plaza", "brick", "path", "gravel", "warn", "warnIron", "grass", "grassU")


def _clip_poly(P: list[list[float]], f) -> list[list[float]]:
    out: list[list[float]] = []
    n = len(P)
    for i in range(n):
        a = P[i]
        b = P[(i + 1) % n]
        fa = f(a)
        fb = f(b)
        if fa >= 0.0:
            out.append(a)
        if (fa >= 0.0) != (fb >= 0.0):
            t = fa / (fa - fb)
            out.append([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t])
    return out


def _fan(P: list[list[float]], out: list[float]) -> None:
    for i in range(1, len(P) - 1):
        out.extend((*P[0], *P[i], *P[i + 1]))


def _cut_rect(arr: np.ndarray, e: dict, ox: float, oz: float, H: dict) -> np.ndarray:
    c = math.cos(e["yaw"])
    s = math.sin(e["yaw"])
    ex = e["x"] - ox
    ez = e["z"] - oz
    lu = lambda p: (p[0] - ex) * c - (p[2] - ez) * s
    lv = lambda p: (p[0] - ex) * s + (p[2] - ez) * c
    planes = (
        lambda p: H["x0"] - lu(p),
        lambda p: lu(p) - H["x1"],
        lambda p: H["z0"] - lv(p),
        lambda p: lv(p) - H["z1"],
    )
    a_list = arr.tolist()
    out: list[float] = []
    cut = 0
    for o in range(0, len(a_list) - 8, 9):
        T = [
            [a_list[o], a_list[o + 1], a_list[o + 2]],
            [a_list[o + 3], a_list[o + 4], a_list[o + 5]],
            [a_list[o + 6], a_list[o + 7], a_list[o + 8]],
        ]
        us = (lu(T[0]), lu(T[1]), lu(T[2]))
        vs = (lv(T[0]), lv(T[1]), lv(T[2]))
        if max(us) <= H["x0"] or min(us) >= H["x1"] or max(vs) <= H["z0"] or min(vs) >= H["z1"]:
            out.extend(a_list[o : o + 9])
            continue
        cut += 1
        rest = T
        for f in planes:
            piece = _clip_poly(rest, f)
            if len(piece) >= 3:
                _fan(piece, out)
            rest = _clip_poly(rest, lambda p, fn=f: -fn(p))
            if len(rest) < 3:
                break
    return np.array(out, dtype=np.float32) if cut else arr


def _fill_tris(ox: float, oz: float) -> list[float]:
    out: list[float] = []
    for F in FILL38:
        ext = F["ext"]
        xs = [p[0] for p in ext]
        zs = [p[1] for p in ext]
        if max(xs) < ox or min(xs) > ox + 512.0 or max(zs) < oz or min(zs) > oz + 512.0:
            continue
        pts = np.asarray(ext, dtype=np.float64)
        rings = np.array([len(pts)], dtype=np.uint32)
        tris = earcut.triangulate_float64(pts, rings)
        for t in range(0, len(tris), 3):
            p0 = ext[tris[t]]
            p1 = ext[tris[t + 1]]
            p2 = ext[tris[t + 2]]
            a0 = (p0[0] - ox, SIDEWALK_Y, p0[1] - oz)
            a1 = (p1[0] - ox, SIDEWALK_Y, p1[1] - oz)
            a2 = (p2[0] - ox, SIDEWALK_Y, p2[1] - oz)
            if (a1[2] - a0[2]) * (a2[0] - a0[0]) - (a1[0] - a0[0]) * (a2[2] - a0[2]) < 0.0:
                a1, a2 = a2, a1
            out.extend((*a0, *a1, *a2))
    return out


def st38_apply(tile, ox: float, oz: float) -> None:
    if not ST38 or not tile or not tile.get("S") or tile.get("st38Done"):
        return
    tile["st38Done"] = True
    S_dict = tile["S"]
    fill = _fill_tris(ox, oz)
    if fill:
        sw = S_dict.get("sidewalk")
        fa = np.array(fill, dtype=np.float32)
        S_dict["sidewalk"] = np.concatenate((sw, fa)) if sw is not None and len(sw) else fa
    holes = []
    for e in ENT38:
        if e["x"] < ox - 8.0 or e["x"] > ox + 520.0 or e["z"] < oz - 8.0 or e["z"] > oz + 520.0:
            continue
        if e.get("kind") == "elev":
            continue
        H = _hole_of(e)
        for k in WALK_KINDS:
            arr = S_dict.get(k)
            if arr is not None and len(arr):
                S_dict[k] = _cut_rect(arr, e, ox, oz, H)
        holes.append({"x": e["x"], "z": e["z"], "yaw": e["yaw"], **H})
    if holes:
        tile["st38Holes"] = tile.get("st38Holes", []) + holes


_GF_R = 0.5
_GF_N = round(512.0 / _GF_R)
_GF_ROAD = ("asphalt", "gutter", "busred")
_GF_COVER = (
    "paintW", "paintY", "paintG", "curb", "sidewalk", "grass", "grassU",
    "path", "brick", "plaza", "gravel", "warn", "warnIron", "rbal", "rtop", "rsteel", "rwall", "apron",
)
_GF_RAISED = {"curb", "sidewalk"}


def _dilate2(grid: np.ndarray) -> np.ndarray:
    """Separaable binary dilation by radius 2 cells (5x5 box) matching JS near()."""
    N = _GF_N
    g = grid.astype(np.int32)
    padded_h = np.zeros((N, N + 4), dtype=np.int32)
    padded_h[:, 2 : N + 2] = g
    row_sum = (
        padded_h[:, 0:N]
        + padded_h[:, 1 : N + 1]
        + padded_h[:, 2 : N + 2]
        + padded_h[:, 3 : N + 3]
        + padded_h[:, 4 : N + 4]
    ) > 0
    padded_v = np.zeros((N + 4, N), dtype=np.int32)
    padded_v[2 : N + 2, :] = row_sum
    col_sum = (
        padded_v[0:N, :]
        + padded_v[1 : N + 1, :]
        + padded_v[2 : N + 2, :]
        + padded_v[3 : N + 3, :]
        + padded_v[4 : N + 4, :]
    ) > 0
    return col_sum


def st38_gap_fill(tile) -> int:
    if not ST38 or not tile or not tile.get("S") or tile.get("gf38Done"):
        return 0
    tile["gf38Done"] = True
    S_dict = tile["S"]
    N = _GF_N
    R = _GF_R
    road_y = np.full((N, N), np.nan, dtype=np.float32)
    cov_diff = np.zeros((N, N + 1), dtype=np.int32)
    raised_diff = np.zeros((N, N + 1), dtype=np.int32)

    n_road = 0

    def ras(a: np.ndarray, is_road: bool = False, is_raised: bool = False) -> None:
        nonlocal n_road
        nt = len(a) // 9
        if nt <= 0:
            return
        T = np.asarray(a[: nt * 9], dtype=np.float64).reshape(nt, 3, 3)
        ax, ay, az = T[:, 0, 0], T[:, 0, 1], T[:, 0, 2]
        bx, by, bz = T[:, 1, 0], T[:, 1, 1], T[:, 1, 2]
        cx, cy, cz = T[:, 2, 0], T[:, 2, 1], T[:, 2, 2]
        d = (bz - cz) * (ax - cx) + (cx - bx) * (az - cz)
        min_z = np.minimum(az, np.minimum(bz, cz))
        max_z = np.maximum(az, np.maximum(bz, cz))
        j0 = np.maximum(0, np.ceil(min_z / R - 0.5).astype(np.int32))
        j1 = np.minimum(N - 1, np.floor(max_z / R - 0.5).astype(np.int32))
        ok = (np.abs(d) >= 1e-9) & (j1 >= j0)
        if not np.any(ok):
            return
        ax, ay, az = ax[ok], ay[ok], az[ok]
        bx, by, bz = bx[ok], by[ok], bz[ok]
        cx, cy, cz = cx[ok], cy[ok], cz[ok]
        d, j0, j1 = d[ok], j0[ok], j1[ok]

        spans = j1 - j0 + 1
        total_rows = int(spans.sum())
        if total_rows == 0:
            return
        starts = np.cumsum(spans) - spans
        tri_id = np.repeat(np.arange(len(j0), dtype=np.int32), spans)
        row_j = np.repeat(j0, spans) + (np.arange(total_rows, dtype=np.int32) - np.repeat(starts, spans))
        z = (row_j + 0.5) * R

        ax_r, az_r = ax[tri_id], az[tri_id]
        bx_r, bz_r = bx[tri_id], bz[tri_id]
        cx_r, cz_r = cx[tri_id], cz[tri_id]

        xa = np.full(total_rows, 1e18, dtype=np.float64)
        xb = np.full(total_rows, -1e18, dtype=np.float64)
        for px, pz, qx, qz in ((ax_r, az_r, bx_r, bz_r), (bx_r, bz_r, cx_r, cz_r), (cx_r, cz_r, ax_r, az_r)):
            hit = ((pz <= z) & (z <= qz)) | ((qz <= z) & (z <= pz))
            if not np.any(hit):
                continue
            eq = hit & (pz == qz)
            if np.any(eq):
                lo = np.minimum(px[eq], qx[eq])
                hi = np.maximum(px[eq], qx[eq])
                xa[eq] = np.minimum(xa[eq], lo)
                xb[eq] = np.maximum(xb[eq], hi)
            ne = hit & (pz != qz)
            if np.any(ne):
                xv = px[ne] + ((z[ne] - pz[ne]) / (qz[ne] - pz[ne])) * (qx[ne] - px[ne])
                xa[ne] = np.minimum(xa[ne], xv)
                xb[ne] = np.maximum(xb[ne], xv)

        i0 = np.maximum(0, np.ceil(xa / R - 0.5).astype(np.int32))
        i1 = np.minimum(N - 1, np.floor(xb / R - 0.5).astype(np.int32))
        valid = (xa <= xb) & (i1 >= i0)
        if not np.any(valid):
            return
        row_j = row_j[valid]
        i0 = i0[valid]
        i1 = i1[valid]
        tri_id = tri_id[valid]
        z = z[valid]

        np.add.at(cov_diff, (row_j, i0), 1)
        np.add.at(cov_diff, (row_j, i1 + 1), -1)
        if is_raised:
            np.add.at(raised_diff, (row_j, i0), 1)
            np.add.at(raised_diff, (row_j, i1 + 1), -1)

        if is_road:
            xlens = i1 - i0 + 1
            tot_px = int(xlens.sum())
            if tot_px:
                n_road += tot_px
                xstarts = np.cumsum(xlens) - xlens
                seg_id = np.repeat(np.arange(len(i0), dtype=np.int32), xlens)
                pi = np.repeat(i0, xlens) + (np.arange(tot_px, dtype=np.int32) - np.repeat(xstarts, xlens))
                pj = row_j[seg_id]
                pt = tri_id[seg_id]
                px = (pi + 0.5) * R
                pz = z[seg_id]
                td = d[pt]
                w1 = ((bz[pt] - cz[pt]) * (px - cx[pt]) + (cx[pt] - bx[pt]) * (pz - cz[pt])) / td
                w2 = ((cz[pt] - az[pt]) * (px - cx[pt]) + (ax[pt] - cx[pt]) * (pz - cz[pt])) / td
                yv = (w1 * ay[pt] + w2 * by[pt] + (1.0 - w1 - w2) * cy[pt]).astype(np.float32)
                np.fmin.at(road_y, (pj, pi), yv)

    for k in _GF_ROAD:
        arr = S_dict.get(k)
        if arr is not None and len(arr):
            ras(arr, is_road=True)
    if not n_road:
        return 0
    for k in _GF_COVER:
        arr = S_dict.get(k)
        if arr is not None and len(arr):
            ras(arr, is_raised=(k in _GF_RAISED))
    raised = np.cumsum(raised_diff[:, :N], axis=1) > 0
    if not np.any(raised):
        return 0
    cov = np.cumsum(cov_diff[:, :N], axis=1) > 0

    holes = tile.get("st38Holes")
    if holes:
        ox = float(tile["header"]["origin"][0])
        oz = float(tile["header"]["origin"][1])
        for h in holes:
            c = math.cos(h["yaw"])
            s = math.sin(h["yaw"])
            i0 = max(0, math.floor((h["x"] - 4.0 - ox) / R))
            i1 = min(N - 1, math.floor((h["x"] + 4.0 - ox) / R))
            j0 = max(0, math.floor((h["z"] - 4.0 - oz) / R))
            j1 = min(N - 1, math.floor((h["z"] + 4.0 - oz) / R))
            for j in range(j0, j1 + 1):
                z = (j + 0.5) * R + oz - h["z"]
                for i in range(i0, i1 + 1):
                    x = (i + 0.5) * R + ox - h["x"]
                    u = x * c - z * s
                    v = x * s + z * c
                    if h["x0"] - R < u < h["x1"] + R and h["z0"] - R < v < h["z1"] + R:
                        cov[j, i] = True

    near_road = _dilate2(~np.isnan(road_y))
    near_raised = _dilate2(raised)
    gap = (~cov) & near_road & near_raised

    ys_idx, xs_idx = np.nonzero(gap)
    if xs_idx.size == 0:
        return 0

    seen = np.zeros((N, N), dtype=bool)
    keep = []
    road_valid = ~np.isnan(road_y)

    for j_start, i_start in zip(ys_idx.tolist(), xs_idx.tolist()):
        if seen[j_start, i_start]:
            continue
        seen[j_start, i_start] = True
        st = [(j_start, i_start)]
        cells: list[tuple[int, int]] = []
        touch = False
        y_min = 1e18
        while st:
            j, i = st.pop()
            cells.append((j, i))
            for dj, di in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                jj = j + dj
                ii = i + di
                if ii < 0 or jj < 0 or ii >= N or jj >= N:
                    continue
                if road_valid[jj, ii]:
                    touch = True
                    yv = float(road_y[jj, ii])
                    if yv < y_min:
                        y_min = yv
                if gap[jj, ii] and not seen[jj, ii]:
                    seen[jj, ii] = True
                    st.append((jj, ii))
        if touch and len(cells) <= 400:
            keep.append((cells, y_min - 0.003))

    if not keep:
        return 0

    out: list[float] = []
    n_cells = 0
    for cells, y in keep:
        qset: set[tuple[int, int]] = set()
        for j, i in cells:
            for dj in (-1, 0, 1):
                jj = j + dj
                if jj < 0 or jj >= N:
                    continue
                for di in (-1, 0, 1):
                    ii = i + di
                    if 0 <= ii < N:
                        qset.add((jj, ii))
        for j, i in qset:
            x0 = i * R
            x1 = x0 + R
            z0 = j * R
            z1 = z0 + R
            out.extend((x0, y, z0, x1, y, z1, x1, y, z0, x0, y, z0, x0, y, z1, x1, y, z1))
            n_cells += 1

    a = S_dict.get("asphalt")
    oa = np.array(out, dtype=np.float32)
    S_dict["asphalt"] = np.concatenate((a, oa)) if a is not None and len(a) else oa
    return n_cells
