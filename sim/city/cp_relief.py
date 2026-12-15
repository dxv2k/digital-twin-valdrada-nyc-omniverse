"""CP32 relief: 14 m USGS 3DEP ground elevation & bridge deck lines in Central Park."""

from __future__ import annotations

import base64
import math
from typing import Optional

import numpy as np

from core.env.runtime import flag_on, read_pkg_json
from sim.world.height_authority import HA_P1, ha_info, ha_info_in, ha_s
from sim.world.ha_anchor import ha_profile, ha_world_any, ha_anchors_ready


CP_DATUM = 3.51
CP32R = flag_on("cp32r", True) and flag_on("cp32", True)

_DATA = read_pkg_json("sim/_data/cp_relief_data.json")["CP_RELIEF"]


def _dec_np(b64: str) -> np.ndarray:
    raw = base64.b64decode(b64)
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 100.0


if CP32R:
    _rel_np = _dec_np(_DATA["rel"])
    _dem_np = _dec_np(_DATA["dem"])
    _GRID = {
        "x0": float(_DATA["x0"]),
        "z0": float(_DATA["z0"]),
        "step": float(_DATA["step"]),
        "nx": int(_DATA["nx"]),
        "nz": int(_DATA["nz"]),
        "rel": _rel_np.tolist(),
        "dem": _dem_np.tolist(),
        "rel_np": _rel_np,
    }
else:
    _GRID = None

CP_RELIEF_BOX = [
    float(_DATA["x0"]),
    float(_DATA["z0"]),
    float(_DATA["x0"]) + (int(_DATA["nx"]) - 1) * float(_DATA["step"]),
    float(_DATA["z0"]) + (int(_DATA["nz"]) - 1) * float(_DATA["step"]),
]


def _bil(a: list[float] | np.ndarray, x: float, z: float) -> float:
    if _GRID is None:
        return 0.0
    x0 = _GRID["x0"]
    z0 = _GRID["z0"]
    step = _GRID["step"]
    nx = _GRID["nx"]
    nz = _GRID["nz"]
    fx = (x - x0) / step
    fz = (z - z0) / step
    if fx < 0.0 or fz < 0.0 or fx > nx - 1.001 or fz > nz - 1.001:
        return 0.0
    i = math.floor(fx)
    j = math.floor(fz)
    u = fx - i
    v = fz - j
    k = j * nx + i
    a00 = a[k]
    a11 = a[k + nx + 1]
    if u >= v:
        a10 = a[k + 1]
        return a00 + (a10 - a00) * u + (a11 - a10) * v
    a01 = a[k + nx]
    return a00 + (a01 - a00) * v + (a11 - a01) * u


_HAT: Optional[tuple[int, int]] = None


def cp_ha_tile(tx: Optional[int], tz: Optional[int]) -> None:
    global _HAT
    _HAT = None if tx is None or tz is None else (int(tx), int(tz))


def _ha_rel(x: float, z: float) -> Optional[float]:
    q = ha_info(x, z)
    if not q and _HAT is not None:
        q = ha_info_in(x, z, _HAT[0], _HAT[1])
    return q.get("relief") if q and q.get("tag", 99) < 3 else None


def _s_of(x: float, z: float) -> float:
    s = ha_s(x, z)
    return 2.263 if s is None else float(s)


def _rel_of(x: float, z: float) -> float:
    if HA_P1:
        r = _ha_rel(x, z)
        if r is not None:
            return r
        return _bil(_GRID["dem"], x, z) - 0.135 - _s_of(x, z) if _GRID else 0.0
    return _bil(_GRID["rel"], x, z) if _GRID else 0.0


def cp_relief(x: float, z: float) -> float:
    if HA_P1:
        return _rel_of(x, z)
    return _bil(_GRID["rel"], x, z) if _GRID else 0.0


def cp_relief_vec(xs: np.ndarray, zs: np.ndarray) -> np.ndarray:
    if HA_P1 or _GRID is None:
        return np.array([cp_relief(float(x), float(z)) for x, z in zip(xs, zs)], dtype=np.float64)
    rel = _GRID.get("rel_np")
    if rel is None:
        rel = np.asarray(_GRID["rel"], dtype=np.float32)
        _GRID["rel_np"] = rel
    x0 = _GRID["x0"]
    z0 = _GRID["z0"]
    step = _GRID["step"]
    nx = _GRID["nx"]
    nz = _GRID["nz"]
    fx = (xs - x0) / step
    fz = (zs - z0) / step
    inb = (fx >= 0.0) & (fz >= 0.0) & (fx <= nx - 1.001) & (fz <= nz - 1.001)
    fx_c = np.where(inb, fx, 0.0)
    fz_c = np.where(inb, fz, 0.0)
    i = np.floor(fx_c).astype(np.int32)
    j = np.floor(fz_c).astype(np.int32)
    u = fx_c - i
    v = fz_c - j
    k = j * nx + i
    a00 = rel[k].astype(np.float64)
    a11 = rel[k + nx + 1].astype(np.float64)
    a10 = rel[k + 1].astype(np.float64)
    a01 = rel[k + nx].astype(np.float64)
    val = np.where(u >= v, a00 + (a10 - a00) * u + (a11 - a10) * v, a00 + (a01 - a00) * v + (a11 - a01) * u)
    return np.where(inb, val, 0.0)


def cp_dem(x: float, z: float) -> Optional[float]:
    if HA_P1:
        return _rel_of(x, z) + _s_of(x, z) + 0.135
    return _bil(_GRID["dem"], x, z) if _GRID else None


def cp_dem_to_world(h: float, x: float, z: float) -> float:
    if HA_P1:
        return CP_DATUM - 0.135 + h - _s_of(x, z)
    if _GRID:
        return CP_DATUM + cp_relief(x, z) + (h - _bil(_GRID["dem"], x, z))
    return CP_DATUM


def cp_relief_ready() -> bool:
    return _GRID is not None


class _Deck:
    __slots__ = ("hw2", "pts", "bb", "S", "ends", "i", "prof")

    def __init__(self, idx: int, d: dict):
        P = d["pts"]
        hw = float(d["hw"])
        bb = [1e9, 1e9, -1e9, -1e9]
        for k in range(0, len(P), 3):
            x, z = float(P[k]), float(P[k + 1])
            if x - hw < bb[0]:
                bb[0] = x - hw
            if z - hw < bb[1]:
                bb[1] = z - hw
            if x + hw > bb[2]:
                bb[2] = x + hw
            if z + hw > bb[3]:
                bb[3] = z + hw
        S = [0.0]
        for k in range(3, len(P), 3):
            S.append(S[-1] + math.hypot(P[k] - P[k - 3], P[k + 1] - P[k - 2]))
        self.hw2 = hw * hw
        self.pts = P
        self.bb = bb
        self.S = S
        self.ends = None
        self.i = idx
        self.prof = None


_DECKS: list[_Deck] = (
    [_Deck(i, d) for i, d in enumerate(_DATA.get("decks") or [])] if _GRID else []
)


def cp_decks() -> list[_Deck]:
    return _DECKS


def _deck_ends(d: _Deck):
    if d.ends is not None:
        return d.ends
    P = d.pts
    n = len(P)
    a = _ha_rel(P[0], P[1])
    b = _ha_rel(P[n - 3], P[n - 2])
    if a is None or b is None:
        return None
    d.ends = (a, b)
    return d.ends


def _deck_prof(d: _Deck, i: int):
    if d.prof is not None:
        return d.prof
    if not ha_anchors_ready():
        return None
    P = ha_profile(f"cpdeck_{i}")
    E = _deck_ends(d)
    if E is None:
        return None
    if not P or not any(P.get("measured", [])):
        d.prof = False
        return False
    measured = P["measured"]
    n = len(P["s"])
    L = d.S[-1] or 1.0
    first = measured.index(1)
    last = len(measured) - 1 - measured[::-1].index(1)
    lid = lambda k: ha_world_any(P["deck"][k], P["x"][k], P["z"][k]) - CP_DATUM
    r = [0.0] * n
    for k in range(n):
        if first <= k <= last:
            r[k] = lid(k)
        elif k < first:
            t = P["s"][k] / P["s"][first] if P["s"][first] > 0 else 1.0
            r[k] = E[0] + (lid(first) - E[0]) * t
        else:
            t = (P["s"][k] - P["s"][last]) / (L - P["s"][last]) if L > P["s"][last] else 1.0
            r[k] = lid(last) + (E[1] - lid(last)) * min(1.0, t)
    d.prof = {"s": P["s"], "r": r, "m": [first <= k <= last for k in range(n)]}
    return d.prof


def _hug(r: float, g: Optional[float]) -> float:
    if g is None or r <= g:
        return r
    u = min(1.0, max(0.0, (r - g - 0.6) / 0.9))
    return g + (r - g) * u * u * (3.0 - 2.0 * u)


def _prof_at(pr: dict, s: float) -> float:
    S = pr["s"]
    R = pr["r"]
    n = len(S)
    if s <= S[0]:
        return R[0]
    if s >= S[n - 1]:
        return R[n - 1]
    lo, hi = 0, n - 1
    while hi - lo > 1:
        m = (lo + hi) >> 1
        if S[m] <= s:
            lo = m
        else:
            hi = m
    return R[lo] + ((R[lo + 1] - R[lo]) * (s - S[lo])) / max(1e-9, S[lo + 1] - S[lo])


def cp_bridge_relief(x: float, z: float, skip: Optional[set[int]] = None) -> Optional[float]:
    best: Optional[float] = None
    lo: Optional[float] = None
    near: Optional[float] = None
    near_d = float("inf")
    best_m: Optional[float] = None
    for d in _DECKS:
        if skip is not None and d.i in skip:
            continue
        bb = d.bb
        if x < bb[0] or x > bb[2] or z < bb[1] or z > bb[3]:
            continue
        P = d.pts
        for k in range(0, len(P) - 5, 3):
            ax = P[k]
            az = P[k + 1]
            dx = P[k + 3] - ax
            dz = P[k + 4] - az
            L2 = dx * dx + dz * dz or 1e-9
            t = max(0.0, min(1.0, ((x - ax) * dx + (z - az) * dz) / L2))
            ex = x - ax - dx * t
            ez = z - az - dz * t
            d2 = ex * ex + ez * ez
            if d2 > d.hw2:
                continue
            r = P[k + 2] + (P[k + 5] - P[k + 2]) * t
            meas_here = False
            if HA_P1:
                E = _deck_ends(d)
                L = d.S[-1] or 1.0
                idx = k // 3
                sd = d.S[idx] + (d.S[idx + 1] - d.S[idx]) * t
                pr = _deck_prof(d, d.i)
                meas = False
                if pr:
                    m_flags = pr["m"]
                    first_t = m_flags.index(True)
                    last_t = len(m_flags) - 1 - m_flags[::-1].index(True)
                    meas = pr["s"][first_t] <= sd <= pr["s"][last_t]
                meas_here = meas
                if pr:
                    r = _prof_at(pr, sd)
                elif E is not None:
                    r = E[0] + (E[1] - E[0]) * (sd / L)
                else:
                    r = (
                        CP_DATUM
                        - 0.135
                        + (r - _bil(_GRID["rel"], x, z) + _bil(_GRID["dem"], x, z))
                        - _s_of(x, z)
                        - CP_DATUM
                    )
                g = _ha_rel(x, z)
                if g is not None and g > r:
                    r = g
                elif not meas:
                    r = _hug(r, g)
            if best is None or r > best:
                best = r
            if lo is None or r < lo:
                lo = r
            if HA_P1 and meas_here and (best_m is None or r > best_m):
                best_m = r
            nd = math.sqrt(d2 / d.hw2)
            if nd < near_d:
                near_d = nd
                near = r
    if HA_P1 and best is not None and lo is not None and (best - lo) > 2.0:
        return near
    if HA_P1 and best_m is not None:
        return best_m
    return best


def cp_set_relief_grid(g) -> None:
    global _GRID
    _GRID = g
