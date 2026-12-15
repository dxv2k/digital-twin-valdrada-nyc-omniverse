"""CP34 Belvedere Castle: keep-out / floor constants for headless pathing."""

from __future__ import annotations

import math

from core.env.runtime import flag_on, read_pkg_json
from sim.city.cp_relief import CP_DATUM, cp_dem_to_world, cp_relief_ready
from sim.world.ha_anchor import ha_cp_castle


CPC33 = flag_on("cpc33", True)
CASTLE = {
    "O": (196.66, 418.45),
    "A": (0.8716, 0.4903),
    "C": (194.5, 419.9),
    "NEAR": 165,
    "MID": 480,
}
_OX, _OZ = CASTLE["O"]
_AX, _AZ = CASTLE["A"]


def _to_uw(x: float, z: float) -> tuple[float, float]:
    ex = x - _OX
    ez = z - _OZ
    return (ex * _AX + ez * _AZ, -ex * _AZ + ez * _AX)


def castle_floor_y() -> float:
    h = ha_cp_castle()
    if h is not None:
        return h
    if cp_relief_ready():
        return cp_dem_to_world(39.6, CASTLE["C"][0], CASTLE["C"][1])
    return CP_DATUM + 6.0


def poly_dist(P: list[list[float]] | list[tuple[float, float]], u: float, w: float) -> float:
    d = 1e9
    ins = False
    n = len(P)
    k = n - 1
    for i in range(n):
        a = P[k]
        c = P[i]
        eu = c[0] - a[0]
        ew = c[1] - a[1]
        L = eu * eu + ew * ew
        t = ((u - a[0]) * eu + (w - a[1]) * ew) / L if L > 0 else 0.0
        if t < 0.0:
            t = 0.0
        elif t > 1.0:
            t = 1.0
        dd = math.hypot(u - a[0] - eu * t, w - a[1] - ew * t)
        if dd < d:
            d = dd
        if (a[1] > w) != (c[1] > w) and u < ((c[0] - a[0]) * (w - a[1])) / (c[1] - a[1]) + a[0]:
            ins = not ins
        k = i
    return -d if ins else d


_PT = [
    [-32.6, -13.6], [-28.8, -14.3], [-17.6, -14.3], [-17.6, -9.2],
    [-16.5, -7.0], [-15.3, -5.2], [-13.6, -4.0], [-11.6, -3.3],
    [-8.64, -3.15], [-8.64, 2.37], [-13.5, 6.4], [-24.5, 8.4],
    [-33.2, 7.8], [-32.9, -9.2],
]
_PB = [
    [-8.64, -2.97], [0, -2.97], [0, 0], [5.14, 0], [5.14, 4.49],
    [5.94, 4.49], [6.59, 4.87], [6.97, 5.52], [6.97, 6.28], [6.59, 6.93],
    [5.94, 7.31], [5.18, 7.31], [4.53, 6.93], [4.4, 6.85], [0, 6.85],
    [0, 2.37], [-8.64, 2.37],
]
CASTLE_BENCH = {"w": 0.42, "u": [-13.6, -16.4, -19.2, -22.0]}
VISTA_ID = 387216152

_VP = None


def _vpoly():
    global _VP
    if _VP is None:
        land = read_pkg_json("sim/_data/cp_land_data.json")
        rk = next(r for r in land["ROCKS"] if r["id"] == VISTA_ID)
        a = rk["outer"]
        _VP = [_to_uw(a[i], a[i + 1]) for i in range(0, len(a) - 1, 2)]
    return _VP


def _d_solid(u: float, w: float) -> float:
    return min(poly_dist(_PT, u, w), poly_dist(_PB, u, w))


def castle_keep_out(x: float, z: float) -> bool:
    u, w = _to_uw(x, z)
    return poly_dist(_vpoly(), u, w) < 3.0 or _d_solid(u, w) < 4.0


def castle_drop(x: float, z: float) -> bool:
    u, w = _to_uw(x, z)
    return _d_solid(u, w) < 2.0 or poly_dist(_vpoly(), u, w) < 0.5
