"""CP32L — Central Park's land and water bodies (SDF, water queries, ground cutting)."""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

from core.env.runtime import flag_on, read_pkg_json
from sim.city.cp_castle import CPC33, VISTA_ID, castle_keep_out
from sim.city.cp_relief import CP_DATUM, cp_dem_to_world, cp_relief, cp_relief_ready
from sim.city.tsq_plaza import mk_convex, tp_split
from sim.world.ha_anchor import HA_ON, ha_cp_water
from sim.world.height_authority import ha_ground_cap


CP32L = flag_on("cp32", True) and flag_on("cp32l", True)
CPBANK = flag_on("cpbank", True)
CPCW = flag_on("cpcw", True)
MR_FLAT = flag_on("cpflat", True)
BETHFIX = flag_on("bethfix", True)
CPBED = flag_on("cpbed", True)

_DATA = read_pkg_json("sim/_data/cp_land_data.json")
WATER = _DATA["WATER"]
PITCHES = _DATA["PITCHES"]

SDF_R = 24.0
CW_ESP = 7.0
CW_BLEND = 7.0
CW_TOP = 0.30
BANK_TAN = 0.42
BANK_REACH = 9.0
BED_PAD = 0.5
BED_DROP = 0.3
SECTIONS = (
    "asphalt", "sidewalk", "curb", "paintW", "paintY", "grass", "path",
    "paintG", "brick", "gutter", "busred", "warn", "warnIron", "grassU", "plaza", "gravel",
)
CELL = 2.5
COARSE = 7.5
PROBE_AT = {"lake": (-60.0, 772.0)}


def _unflat(a: list[float]) -> list[tuple[float, float]]:
    return [(float(a[i]), float(a[i + 1])) for i in range(0, len(a) - 1, 2)]


class _Body:
    __slots__ = ("k", "name", "kind", "dem", "flat", "outer", "holes", "bw", "hbw", "box", "wmax", "sdf", "lvl", "lvl_ha")

    def __init__(self, w: dict):
        self.k = w["k"]
        self.name = w.get("name", "")
        self.kind = w["kind"]
        self.dem = w.get("dem")
        self.flat = float(w.get("flat", 0.0))
        self.outer = _unflat(w["outer"])
        self.holes = [_unflat(h) for h in w.get("holes", [])]
        self.bw = w.get("bw", [])
        self.hbw = w.get("hbw", [])
        xs = [p[0] for p in self.outer]
        zs = [p[1] for p in self.outer]
        self.box = (min(xs), min(zs), max(xs), max(zs))
        wmax = 0.0
        for v in self.bw:
            if v > wmax:
                wmax = float(v)
        for hv in self.hbw:
            for v in hv:
                if v > wmax:
                    wmax = float(v)
        self.wmax = wmax
        self.sdf = None
        self.lvl = None
        self.lvl_ha = None


BODIES: list[_Body] = [_Body(w) for w in WATER]
BY_KEY: dict[str, _Body] = {b.k: b for b in BODIES}
CP_WATER_DEM = {b.k: b.dem for b in BODIES if b.dem is not None}


def _smooth(a: float, b: float, t: float) -> float:
    u = min(1.0, max(0.0, (t - a) / (b - a)))
    return u * u * (3.0 - 2.0 * u)


def _smin(a: float, b: float, k: float) -> float:
    h = max(k - abs(a - b), 0.0) / k
    return min(a, b) - (h * h * k) / 4.0


def _lawn_y(x: float, z: float) -> float:
    return CP_DATUM + cp_relief(x, z)


def _sdf_of(b: _Body) -> dict:
    if b.sdf is not None:
        return b.sdf
    small = (
        b.kind == "basin"
        or b.kind == "stream"
        or max(b.box[2] - b.box[0], b.box[3] - b.box[1]) < 90.0
    )
    step = 0.5 if small else 1.0
    pad = SDF_R + 2.0
    x0 = b.box[0] - pad
    z0 = b.box[1] - pad
    nx = math.ceil((b.box[2] - b.box[0] + 2.0 * pad) / step) + 1
    nz = math.ceil((b.box[3] - b.box[1] + 2.0 * pad) / step) + 1
    D = np.full(nx * nz, SDF_R, dtype=np.float32)
    W = np.zeros(nx * nz, dtype=np.float32)
    rings = [(b.outer, b.bw)] + [(h, b.hbw[i] if i < len(b.hbw) else []) for i, h in enumerate(b.holes)]
    for R, bw in rings:
        nR = len(R)
        for i in range(nR):
            px, pz = R[i]
            qx, qz = R[(i + 1) % nR]
            wp = float(bw[i]) if i < len(bw) else 0.0
            wq = float(bw[(i + 1) % nR]) if (i + 1) % nR < len(bw) else 0.0
            ex = qx - px
            ez = qz - pz
            LL = ex * ex + ez * ez
            i0 = max(0, math.floor((min(px, qx) - SDF_R - x0) / step))
            i1 = min(nx - 1, math.ceil((max(px, qx) + SDF_R - x0) / step))
            j0 = max(0, math.floor((min(pz, qz) - SDF_R - z0) / step))
            j1 = min(nz - 1, math.ceil((max(pz, qz) + SDF_R - z0) / step))
            if i1 < i0 or j1 < j0:
                continue
            ii = np.arange(i0, i1 + 1, dtype=np.float64)
            jj = np.arange(j0, j1 + 1, dtype=np.float64)
            gx = x0 + ii * step  # shape (Wi,)
            gz = z0 + jj * step  # shape (Hj,)
            dx = gx[None, :] - px
            dz = gz[:, None] - pz
            if LL > 0.0:
                t = np.clip((dx * ex + dz * ez) / LL, 0.0, 1.0)
            else:
                t = np.zeros((len(jj), len(ii)), dtype=np.float64)
            ddx = gx[None, :] - px - ex * t
            ddz = gz[:, None] - pz - ez * t
            dist = np.sqrt(ddx * ddx + ddz * ddz).astype(np.float32)
            D_sub = D.reshape(nz, nx)[j0 : j1 + 1, i0 : i1 + 1]
            W_sub = W.reshape(nz, nx)[j0 : j1 + 1, i0 : i1 + 1]
            mask = dist < D_sub
            D_sub[mask] = dist[mask]
            w_val = (wp + (wq - wp) * t).astype(np.float32)
            W_sub[mask] = w_val[mask]

    D2d = D.reshape(nz, nx)
    for j in range(nz):
        z = z0 + j * step
        xs: list[float] = []
        for R, _ in rings:
            nR = len(R)
            k = nR - 1
            for i in range(nR):
                ax, az = R[k]
                cx, cz = R[i]
                if (az > z) != (cz > z):
                    xs.append(ax + ((z - az) * (cx - ax)) / (cz - az))
                k = i
        if not xs:
            continue
        xs.sort()
        for m in range(0, len(xs) - 1, 2):
            ia = max(0, math.ceil((xs[m] - x0) / step))
            ib = min(nx - 1, math.floor((xs[m + 1] - x0) / step))
            if ib >= ia:
                D2d[j, ia : ib + 1] = -D2d[j, ia : ib + 1]

    best = float(np.min(D))
    if best > 0.0:
        best = 0.0
    deep_mask = D <= best + 0.5
    if np.any(deep_mask):
        idxs = np.flatnonzero(deep_mask)
        cx = float(np.mean(x0 + (idxs % nx) * step))
        cz = float(np.mean(z0 + (idxs // nx) * step))
    else:
        cx = (b.box[0] + b.box[2]) / 2.0
        cz = (b.box[1] + b.box[3]) / 2.0
    if b.k in PROBE_AT:
        cx, cz = PROBE_AT[b.k]
    thresh = min(-4.0, best + 0.5) if b.k not in PROBE_AT else -4.0
    cand = np.flatnonzero(D <= thresh)
    if cand.size > 0:
        xs_c = x0 + (cand % nx) * step
        zs_c = z0 + (cand // nx) * step
        d2 = (xs_c - cx) ** 2 + (zs_c - cz) ** 2
        jmin = int(np.argmin(d2))
        cx = float(xs_c[jmin])
        cz = float(zs_c[jmin])

    D_l = D.tolist()
    W_l = W.tolist()
    b.sdf = {
        "x0": x0,
        "z0": z0,
        "step": step,
        "nx": nx,
        "nz": nz,
        "D": D_l,
        "W": W_l,
        "_t": (x0, z0, 1.0 / step, float(nx - 1), float(nz - 1), nx, D_l, W_l),
        "cx": cx,
        "cz": cz,
        "deep": -best,
    }
    return b.sdf


def _sdf_at(S: dict, x: float, z: float) -> tuple[float, float]:
    x0, z0, inv_s, mx, mz, nx, D, W = S["_t"]
    fx = (x - x0) * inv_s
    fz = (z - z0) * inv_s
    if fx < 0.0 or fz < 0.0 or fx >= mx or fz >= mz:
        return (SDF_R, 0.0)
    i = math.floor(fx)
    j = math.floor(fz)
    u = fx - i
    v = fz - j
    k = j * nx + i
    d = (
        D[k] * (1.0 - u) * (1.0 - v)
        + D[k + 1] * u * (1.0 - v)
        + D[k + nx] * (1.0 - u) * v
        + D[k + nx + 1] * u * v
    )
    wk = (k if v < 0.5 else k + nx) if u < 0.5 else (k + 1 if v < 0.5 else k + nx + 1)
    return (d, W[wk])


def _field_at(bodies: list[_Body], x: float, z: float) -> tuple[float, float, Optional[_Body]]:
    bd = SDF_R
    bw = 0.0
    bb = None
    for b in bodies:
        bx = b.box
        if x < bx[0] - SDF_R or x > bx[2] + SDF_R or z < bx[1] - SDF_R or z > bx[3] + SDF_R:
            continue
        d, w = _sdf_at(b.sdf if b.sdf is not None else _sdf_of(b), x, z)
        if d < bd:
            bd = d
            bw = w
            bb = b
    return (bd, bw, bb)


def _flat_level(b: _Body) -> float:
    if HA_ON:
        h = ha_cp_water(b.k)
        if h is not None:
            return h
    if b.lvl is not None:
        return b.lvl
    v: list[float] = []
    for R in [b.outer, *b.holes]:
        for x, z in R:
            v.append(cp_dem_to_world(b.dem, x, z))
    v.sort()
    b.lvl = v[len(v) >> 1] if v else cp_dem_to_world(b.dem, (b.box[0] + b.box[2]) / 2.0, (b.box[1] + b.box[3]) / 2.0)
    return b.lvl


def _level_of(b: _Body, x: float, z: float) -> float:
    if b.kind == "stream":
        own = _lawn_y(x, z) - 0.35
        bd = 1e9
        bL = 0.0
        for o in BODIES:
            if o.kind != "lake":
                continue
            bx = o.box
            if x < bx[0] - 30.0 or x > bx[2] + 30.0 or z < bx[1] - 30.0 or z > bx[3] + 30.0:
                continue
            d, _ = _sdf_at(_sdf_of(o), x, z)
            if d < 25.0 and d < bd:
                bd = d
                bL = _level_of(o, x, z)
        if bd == 1e9:
            return own
        t = _smooth(0.0, 25.0, bd)
        return min(own, (bL - 0.03) * (1.0 - t) + own * t)
    if b.kind == "basin":
        return _lawn_y(x, z) + 0.08
    if cp_relief_ready():
        return _flat_level(b) if (MR_FLAT or HA_ON) else cp_dem_to_world(b.dem, x, z)
    return CP_DATUM - b.flat


def _make_hard(quad):
    xs = [p[0] for p in quad]
    zs = [p[1] for p in quad]
    s = sum(quad[i][0] * quad[(i + 1) % 4][1] - quad[(i + 1) % 4][0] * quad[i][1] for i in range(4))
    sg = 1.0 if s >= 0 else -1.0
    edges = []
    for i in range(4):
        ax, az = quad[i]
        cx, cz = quad[(i + 1) % 4]
        ex, ez = cx - ax, cz - az
        L = math.hypot(ex, ez) or 1.0
        edges.append((ax, az, ex, ez, L))
    return {"edges": edges, "sg": sg, "bb": (min(xs) - 4.0, min(zs) - 4.0, max(xs) + 4.0, max(zs) + 4.0)}


_HARD = [
    _make_hard([[14.81, 945.9], [61.9, 960.16], [63.44, 955.09], [16.35, 940.83]]),
    _make_hard([[174.51, 839.74], [186.91, 899.24], [197.68, 897.0], [185.28, 837.5]]),
]


def _hard_mask(x: float, z: float) -> float:
    m = 0.0
    for H in _HARD:
        bb = H["bb"]
        if x < bb[0] or x > bb[2] or z < bb[1] or z > bb[3]:
            continue
        out = -1e9
        sg = H["sg"]
        for ax, az, ex, ez, L in H["edges"]:
            val = (-sg * (ex * (z - az) - ez * (x - ax))) / L
            if val > out:
                out = val
        v = 1.0 - min(1.0, max(0.0, out) / 3.0)
        if v > m:
            m = v
    return m


def _cut_of(b: _Body) -> float:
    if b.kind == "lake":
        return -1.0
    if b.kind == "stream":
        return -0.6
    return 0.0


def _cut_at(b: _Body, x: float, z: float) -> float:
    c = _cut_of(b)
    return c if (c == 0.0 or not _HARD) else c * (1.0 - _hard_mask(x, z))


_WATER_EXT_RAW = [
    {"k": "lake", "q": [[14.81, 945.9], [61.9, 960.16], [63.44, 955.09], [16.35, 940.83]]},
    {"k": "lake", "q": [[184.3, 837.7], [196.7, 897.2], [193.76, 897.8], [181.36, 838.3]]},
    *(
        [
            {"k": "lake", "q": [[61.9, 960.16], [62.04, 960.2], [65.83, 954.77], [63.73, 954.13]]},
            {"k": "lake", "q": [[14.81, 945.9], [14.67, 945.86], [13.76, 942.13], [15.77, 942.74]]},
        ]
        if BETHFIX
        else []
    ),
]
_WATER_EXT = [{"k": x["k"], "q": x["q"], "C": mk_convex(x["q"])} for x in _WATER_EXT_RAW]

_PITCH_IX = None


def cp_on_pitch(x: float, z: float) -> bool:
    global _PITCH_IX
    if _PITCH_IX is None:
        ix = []
        for p in PITCHES:
            outer = p["outer"]
            R = [outer, *(p.get("holes") or [])]
            xs = outer[0::2]
            zs = outer[1::2]
            ix.append((R, min(xs), min(zs), max(xs), max(zs)))
        _PITCH_IX = ix
    for R, x0, z0, x1, z1 in _PITCH_IX:
        if x < x0 or x > x1 or z < z0 or z > z1:
            continue
        inside = False
        for ring in R:
            n = len(ring)
            j = n - 2
            for i in range(0, n, 2):
                xi, zi = ring[i], ring[i + 1]
                xj, zj = ring[j], ring[j + 1]
                if (zi > z) != (zj > z) and x < ((xj - xi) * (z - zi)) / (zj - zi) + xi:
                    inside = not inside
                j = i
        if inside:
            return True
    return False


def cp_water_y(x: float, z: float, pad: float = 0.0) -> Optional[float]:
    if not CP32L:
        return None
    for X in _WATER_EXT:
        C = X["C"]
        bb = C["bb"]
        if x < bb[0] or x > bb[2] or z < bb[1] or z > bb[3]:
            continue
        inside = True
        q = C["q"]
        s = C["s"]
        nq = len(q)
        for i in range(nq):
            a = q[i]
            c = q[(i + 1) % nq]
            if s * ((c[0] - a[0]) * (z - a[1]) - (c[1] - a[1]) * (x - a[0])) < 0:
                inside = False
                break
        if inside:
            b = BY_KEY.get(X["k"])
            if b:
                return _level_of(b, x, z)
    for b in BODIES:
        bx = b.box
        if x < bx[0] or x > bx[2] or z < bx[1] or z > bx[3]:
            continue
        d, _ = _sdf_at(b.sdf if b.sdf is not None else _sdf_of(b), x, z)
        if d < -pad:
            return _level_of(b, x, z)
    return None


def cp_on_water(x: float, z: float, pad: float = 0.0) -> bool:
    return cp_water_y(x, z, pad) is not None


def cp_near_coped(x: float, z: float, m: float = CW_ESP + 1.0) -> bool:
    if not CP32L or not CPCW:
        return False
    for b in BODIES:
        if b.kind != "coped":
            continue
        bx = b.box
        if x < bx[0] - m or x > bx[2] + m or z < bx[1] - m or z > bx[3] + m:
            continue
        d, _ = _sdf_at(b.sdf if b.sdf is not None else _sdf_of(b), x, z)
        if d < m:
            return True
    return False


def cp_water_level_y(key: str, x: float, z: float) -> Optional[float]:
    b = BY_KEY.get(key)
    return _level_of(b, x, z) if b else None


_COPE_TOP: dict[str, float] = {}


def _cope_top(b: _Body) -> float:
    v = _COPE_TOP.get(b.k)
    if v is None:
        m = sum(_level_of(b, x, z) for x, z in b.outer)
        v = m / len(b.outer) + CW_TOP
        _COPE_TOP[b.k] = v
    return v


def _reach_of(b: _Body, w: float) -> float:
    if b.kind == "reservoir":
        return 20.0 if cp_relief_ready() else 0.5
    if b.kind == "lake":
        return max(w, BANK_REACH) if CPBANK else w
    if b.kind == "stream":
        return w
    if b.kind == "coped":
        return CW_ESP + CW_BLEND if CPCW else 5.5
    return 0.0


def _bank_offset(b: _Body, x: float, z: float, d: float, w: float) -> float:
    if CPCW and b.kind == "coped":
        e = 1.0 - _smooth(CW_ESP, CW_ESP + CW_BLEND, max(0.0, d))
        return (_cope_top(b) - 0.02 - _lawn_y(x, z)) * e
    if b.kind == "coped" or b.kind == "basin":
        return 0.0
    G = _lawn_y(x, z)
    L = _level_of(b, x, z)
    hm = _hard_mask(x, z) if _HARD else 0.0
    if hm >= 1.0:
        return 0.0
    if b.kind == "reservoir":
        if HA_ON:
            return 0.0
        if d < -0.5:
            return 0.0
        top = L + 1.25
        emb = top if d <= 7.0 else top - (d - 7.0) / 3.0
        off = max(0.0, emb - G)
    elif CPBANK and b.kind == "lake":
        u = d + 0.3
        R = max(w, BANK_REACH)
        if u >= R:
            return 0.0
        if u >= 0.0:
            mw = max(
                1.0 - _smooth(0.7, 1.0, u / (w + 0.3)),
                1.0 - _smooth(1.5, 3.0, u) if HA_ON else 0.0,
            )
            Gc = G + max(0.0, L + 0.2 - G) * mw
            Gp = _smin(Gc, L + 0.06 + BANK_TAN * u, 0.6)
            Gp += (Gc - Gp) * _smooth(R - 2.0, R, u)
        else:
            Gp = L + u * 0.9
        off = Gp - G
        if HA_ON and u >= 0.0:
            off = max(0.0, off)
    else:
        t = (d + 0.3) / (w + 0.3)
        if t >= 1.0:
            return 0.0
        if t >= 0.0:
            s = 1.0 - (1.0 - t) * (1.0 - t)
            Gc = G + max(0.0, L + 0.2 - G) * (1.0 - _smooth(0.7, 1.0, t))
            Gp = L + (Gc - L) * s
        else:
            Gp = L + (d + 0.3) * 0.9
        off = Gp - G
    return off * (1.0 - hm)


def _split_poly(P: list[list[float]], axis: int, v: float):
    lo: list[list[float]] = []
    hi: list[list[float]] = []
    n = len(P)
    for i in range(n):
        a = P[i]
        c = P[(i + 1) % n]
        sa = a[axis] - v
        sc = c[axis] - v
        if sa <= 0.0:
            lo.append(a)
        if sa >= 0.0:
            hi.append(a)
        if (sa < 0.0 and sc > 0.0) or (sa > 0.0 and sc < 0.0):
            t = sa / (sa - sc)
            m = [a[0] + (c[0] - a[0]) * t, a[1] + (c[1] - a[1]) * t, a[2] + (c[2] - a[2]) * t]
            m[axis] = v
            lo.append(m)
            hi.append(m)
    return (lo if len(lo) >= 3 else None, hi if len(hi) >= 3 else None)


def _lattice(P: list[list[float]], cell: float) -> list[list[list[float]]]:
    x0 = min(p[0] for p in P)
    x1 = max(p[0] for p in P)
    strips: list[list[list[float]]] = []
    rest: Optional[list[list[float]]] = P
    k = math.floor(x0 / cell) + 1
    while k * cell < x1 and rest is not None:
        lo, hi = _split_poly(rest, 0, k * cell)
        if lo is not None:
            strips.append(lo)
        rest = hi
        k += 1
    if rest is not None:
        strips.append(rest)
    out: list[list[list[float]]] = []
    for st in strips:
        r: Optional[list[list[float]]] = st
        z0 = min(p[2] for p in st)
        z1 = max(p[2] for p in st)
        k = math.floor(z0 / cell) + 1
        while k * cell < z1 and r is not None:
            lo, hi = _split_poly(r, 2, k * cell)
            if lo is not None:
                out.append(lo)
            r = hi
            k += 1
        if r is not None:
            out.append(r)
    return out


_bed_cap_set = False


def apply(tile, ox: float, oz: float) -> None:
    if not CP32L:
        return
    S = tile["S"]
    near = [
        b for b in BODIES
        if b.box[0] - SDF_R < ox + 512.0
        and b.box[2] + SDF_R > ox
        and b.box[1] - SDF_R < oz + 512.0
        and b.box[3] + SDF_R > oz
    ]
    if not near:
        return
    for b in near:
        _sdf_of(b)
    promenade: list[float] = []
    soft = True

    def vtx(p: list[float]) -> dict:
        d, w, b = _field_at(near, p[0], p[2])
        if b is None or (not soft and b.kind == "stream"):
            return {"x": p[0], "y": p[1], "yr": p[1], "z": p[2], "c": 1e9, "d": SDF_R, "b": None}
        off = _bank_offset(b, p[0], p[2], d, w)
        return {"x": p[0], "y": p[1] + off, "yr": p[1], "z": p[2], "c": d - _cut_at(b, p[0], p[2]), "d": d, "b": b}

    def classify(P: list[list[float]]) -> int:
        per = 0.0
        ar2 = 0.0
        nP = len(P)
        for k in range(nP):
            p = P[k]
            q = P[(k + 1) % nP]
            per += math.hypot(q[0] - p[0], q[2] - p[2])
            ar2 += p[0] * q[2] - q[0] * p[2]
        slack = abs(ar2) / max(per, 1e-6) + 1.6
        clear = 1e9
        past = -1e9
        for k in range(nP):
            p = P[k]
            q = P[(k + 1) % nP]
            ns = max(1, math.ceil(math.hypot(q[0] - p[0], q[2] - p[2]) / 3.0))
            for m in range(ns):
                x = p[0] + ((q[0] - p[0]) * m) / ns
                z = p[2] + ((q[2] - p[2]) * m) / ns
                d, w, b = _field_at(near, x, z)
                if b is None or (not soft and b.kind == "stream"):
                    continue
                rc = d - _reach_of(b, w)
                if rc < clear:
                    clear = rc
                ps = d - _cut_at(b, x, z)
                if ps > past:
                    past = ps
        if clear == 1e9 or clear > slack:
            return 0
        if past < -slack:
            return 2
        return 1

    def flat_offset(P: list[list[float]]) -> bool:
        cx = 0.0
        cz = 0.0
        pts: list[tuple[float, float]] = []
        nP = len(P)
        for k in range(nP):
            p = P[k]
            q = P[(k + 1) % nP]
            pts.append((p[0], p[2]))
            pts.append(((p[0] + q[0]) * 0.5, (p[2] + q[2]) * 0.5))
            cx += p[0]
            cz += p[2]
        pts.append((cx / nP, cz / nP))
        for x, z in pts:
            d, w, b = _field_at(near, x, z)
            if b is None:
                continue
            if d - _cut_of(b) < 0.3:
                return False
            if abs(_bank_offset(b, x, z, d, w)) > 0.002:
                return False
        return True

    def extent(P: list[list[float]]) -> float:
        xs = [p[0] for p in P]
        zs = [p[2] for p in P]
        return max(max(xs) - min(xs), max(zs) - min(zs))

    for name in SECTIONS:
        a = S.get(name)
        if a is None or len(a) < 9:
            continue
        soft = name in ("grass", "grassU")
        out: list[float] = []
        changed = False

        def push_v(poly):
            for p in poly:
                out.extend((p["x"] - ox, p["y"], p["z"] - oz))

        def push_raw(P):
            for k in range(1, len(P) - 1):
                for p in (P[0], P[k], P[k + 1]):
                    out.extend((p[0] - ox, p[1], p[2] - oz))

        def fine(Q):
            V = [vtx(p) for p in Q]
            for k in range(1, len(V) - 1):
                T = [V[0], V[k], V[k + 1]]
                inn = (T[0]["c"] >= 0.0) + (T[1]["c"] >= 0.0) + (T[2]["c"] >= 0.0)
                if inn == 0:
                    continue
                if inn == 3:
                    polys = [T]
                else:
                    Pg = []
                    for m in range(3):
                        u = T[m]
                        v = T[(m + 1) % 3]
                        uc = u["c"] >= 0.0
                        vc = v["c"] >= 0.0
                        if uc:
                            Pg.append(u)
                        if uc != vc:
                            t = u["c"] / (u["c"] - v["c"])
                            Pg.append(vtx([u["x"] + (v["x"] - u["x"]) * t, u["yr"] + (v["yr"] - u["yr"]) * t, u["z"] + (v["z"] - u["z"]) * t]))
                    polys = [[Pg[0], Pg[m], Pg[m + 1]] for m in range(1, len(Pg) - 1)]
                for pg in polys:
                    if name == "grass" and pg[0]["b"] is not None and pg[0]["b"].kind == "coped":
                        if not CPCW:
                            if (pg[0]["d"] + pg[1]["d"] + pg[2]["d"]) / 3.0 < 5.5:
                                for p in pg:
                                    promenade.extend((p["x"] - ox, p["y"] + 0.008, p["z"] - oz))
                                continue
                        else:
                            ins = []
                            rest = []
                            for m in range(3):
                                u = pg[m]
                                v = pg[(m + 1) % 3]
                                ui = u["d"] < CW_ESP
                                vi = v["d"] < CW_ESP
                                (ins if ui else rest).append(u)
                                if ui != vi:
                                    t = (CW_ESP - u["d"]) / (v["d"] - u["d"])
                                    w_pt = {
                                        "x": u["x"] + (v["x"] - u["x"]) * t,
                                        "y": u["y"] + (v["y"] - u["y"]) * t,
                                        "yr": u["yr"] + (v["yr"] - u["yr"]) * t,
                                        "z": u["z"] + (v["z"] - u["z"]) * t,
                                        "c": u["c"] + (v["c"] - u["c"]) * t,
                                        "d": CW_ESP,
                                        "b": u["b"],
                                    }
                                    ins.append(w_pt)
                                    rest.append(w_pt)
                            for m in range(1, len(ins) - 1):
                                for p in (ins[0], ins[m], ins[m + 1]):
                                    promenade.extend((p["x"] - ox, p["y"] + 0.008, p["z"] - oz))
                            for m in range(1, len(rest) - 1):
                                push_v([rest[0], rest[m], rest[m + 1]])
                            continue
                    push_v(pg)

        def piece(P: list[list[float]], coarse: bool) -> None:
            cls = classify(P)
            if cls == 0:
                push_raw(P)
                return
            if cls == 2:
                return
            if coarse and extent(P) > COARSE:
                for Q in _lattice(P, COARSE):
                    piece(Q, False)
                return
            if flat_offset(P):
                push_raw(P)
                return
            for Q in _lattice(P, CELL):
                fine(Q)

        n = len(a)
        a_list = a.tolist()
        for i in range(0, n - 8, 9):
            A = [a_list[i] + ox, a_list[i + 1], a_list[i + 2] + oz]
            B = [a_list[i + 3] + ox, a_list[i + 4], a_list[i + 5] + oz]
            C = [a_list[i + 6] + ox, a_list[i + 7], a_list[i + 8] + oz]
            bx0 = min(A[0], B[0], C[0])
            bx1 = max(A[0], B[0], C[0])
            bz0 = min(A[2], B[2], C[2])
            bz1 = max(A[2], B[2], C[2])
            hit = False
            for b in near:
                if bx1 > b.box[0] - SDF_R and bx0 < b.box[2] + SDF_R and bz1 > b.box[1] - SDF_R and bz0 < b.box[3] + SDF_R:
                    hit = True
                    break
            if not hit:
                out.extend(a_list[i : i + 9])
                continue
            ar2 = abs((B[0] - A[0]) * (C[2] - A[2]) - (C[0] - A[0]) * (B[2] - A[2]))
            if ar2 < 0.02:
                V = [vtx(A), vtx(B), vtx(C)]
                if V[0]["c"] < 0.0 or V[1]["c"] < 0.0 or V[2]["c"] < 0.0:
                    changed = True
                    continue
                if any(v["y"] != v["yr"] for v in V):
                    changed = True
                push_v(V)
                continue
            cls = classify([A, B, C])
            if cls == 0:
                out.extend(a_list[i : i + 9])
                continue
            changed = True
            if cls == 2:
                continue
            piece([A, B, C], True)
        if changed:
            S[name] = np.array(out, dtype=np.float32)

    if promenade:
        sw = S.get("sidewalk")
        pr = np.array(promenade, dtype=np.float32)
        S["sidewalk"] = np.concatenate((sw, pr)) if sw is not None and len(sw) else pr

    for X in _WATER_EXT:
        C = X["C"]
        bb = C["bb"]
        if bb[2] < ox or bb[0] > ox + 512.0 or bb[3] < oz or bb[1] > oz + 512.0:
            continue
        R = {"ped": [C], "car": []}
        for name in SECTIONS:
            a = S.get(name)
            if a is None or len(a) < 9:
                continue
            out = []
            changed = False
            a_list = a.tolist()
            for i in range(0, len(a_list) - 8, 9):
                A = [a_list[i] + ox, a_list[i + 1], a_list[i + 2] + oz]
                B = [a_list[i + 3] + ox, a_list[i + 4], a_list[i + 5] + oz]
                D = [a_list[i + 6] + ox, a_list[i + 7], a_list[i + 8] + oz]
                if max(A[0], B[0], D[0]) < bb[0] or min(A[0], B[0], D[0]) > bb[2] or max(A[2], B[2], D[2]) < bb[1] or min(A[2], B[2], D[2]) > bb[3]:
                    out.extend(a_list[i : i + 9])
                    continue
                Sp = tp_split([A, B, D], R)
                if not Sp["plaza"]:
                    out.extend(a_list[i : i + 9])
                    continue
                changed = True
                for P in Sp["road"]:
                    for k in range(1, len(P) - 1):
                        for p in (P[0], P[k], P[k + 1]):
                            out.extend((p[0] - ox, p[1], p[2] - oz))
            if changed:
                S[name] = np.array(out, dtype=np.float32)
        Tg = S.get("terrain")
        rs = tile["header"].get("res", 0)
        nn = rs + 1
        b = BY_KEY.get(X["k"])
        if Tg is not None and len(Tg) == nn * nn and b is not None:
            cw2 = 512.0 / rs
            for j in range(nn):
                z = oz + j * cw2
                if z < bb[1] - 16.0 or z > bb[3] + 16.0:
                    continue
                for i in range(nn):
                    x = ox + i * cw2
                    if x < bb[0] - 16.0 or x > bb[2] + 16.0:
                        continue
                    bed = _level_of(b, x, z) - 0.8
                    idx = j * nn + i
                    if bed < float(Tg[idx]):
                        Tg[idx] = bed

    T = S.get("terrain")
    res = tile["header"].get("res", 0)
    n = res + 1
    if T is not None and len(T) == n * n:
        cw = 512.0 / res
        for j in range(n):
            z = oz + j * cw
            for i in range(n):
                x = ox + i * cw
                d, _, b = _field_at(near, x, z)
                if b is None or d > 24.0:
                    continue
                L = _level_of(b, x, z)
                bed = L - 0.6 - min(40.0, max(0.0, -d)) * 0.04 if d < 16.0 else L - 0.6 + (d - 16.0) * 0.5
                idx = j * n + i
                if bed < float(T[idx]):
                    T[idx] = bed
