"""AR32 part: 125th St ACP to Lenox Ave (State Office Building plaza ground patch)."""

from __future__ import annotations

import numpy as np

from core.env.runtime import flag_on, read_pkg_json


AR32C = flag_on("ar32c", True) and flag_on("ar32", True)

_DATA = read_pkg_json("sim/_data/w125cb_data.json")
STREET = _DATA["STREET"]
PLAZA = _DATA["PLAZA"]


def _sw(t: float, b: float) -> tuple[float, float]:
    o = STREET["o"]
    u = STREET["u"]
    n = STREET["n"]
    return (o[0] + u[0] * t + n[0] * b, o[1] + u[1] * t + n[1] * b)


def _sec_y(tile, name: str, ox: float, oz: float, x: float, z: float):
    a = tile["S"].get(name)
    if a is None:
        return None
    a_list = a.tolist()
    for o in range(0, len(a_list) - 8, 9):
        x0, z0 = a_list[o] + ox, a_list[o + 2] + oz
        x1, z1 = a_list[o + 3] + ox, a_list[o + 5] + oz
        x2, z2 = a_list[o + 6] + ox, a_list[o + 8] + oz
        d = (z1 - z2) * (x0 - x2) + (x2 - x1) * (z0 - z2)
        if abs(d) < 1e-9:
            continue
        l0 = ((z1 - z2) * (x - x2) + (x2 - x1) * (z - z2)) / d
        l1 = ((z2 - z0) * (x - x2) + (x0 - x2) * (z - z2)) / d
        l2 = 1.0 - l0 - l1
        if l0 >= -1e-3 and l1 >= -1e-3 and l2 >= -1e-3:
            return l0 * a_list[o + 1] + l1 * a_list[o + 4] + l2 * a_list[o + 7]
    return None


_P0 = PLAZA["quads"][0]
_PC = _sw((_P0[0] + _P0[1]) * 0.5, (_P0[2] + _P0[3]) * 0.5)


def apply(tile, ox: float, oz: float) -> None:
    if not AR32C:
        return
    if not (ox <= _PC[0] < ox + 512.0 and oz <= _PC[1] < oz + 512.0):
        return
    kx, kz = _sw((_P0[0] + _P0[1]) * 0.5, 3.0)
    sy = _sec_y(tile, "sidewalk", ox, oz, kx, kz)
    y = (3.52 if sy is None else sy) - 0.005

    def tri(p, q, r):
        up = (q[2] - p[2]) * (r[0] - p[0]) - (q[0] - p[0]) * (r[2] - p[2]) > 0.0
        pts = (p, q, r) if up else (p, r, q)
        out = []
        for vx, vy, vz in pts:
            out.extend((vx - ox, vy, vz - oz))
        return out

    add: list[float] = []
    for t0, t1, b0, b1 in PLAZA["quads"]:
        A = _sw(t0, b0)
        B = _sw(t1, b0)
        C = _sw(t1, b1)
        D = _sw(t0, b1)
        vA, vB, vC, vD = (A[0], y, A[1]), (B[0], y, B[1]), (C[0], y, C[1]), (D[0], y, D[1])
        add.extend(tri(vA, vB, vC))
        add.extend(tri(vA, vC, vD))
    S_dict = tile["S"]
    sw = S_dict.get("sidewalk")
    aa = np.array(add, dtype=np.float32)
    S_dict["sidewalk"] = np.concatenate((sw, aa)) if sw is not None and len(sw) else aa
