"""AR32 part: E 125th St (Lexington stairs sidewalk cuts & RFK ramp apply)."""

from __future__ import annotations

import math
import re

import numpy as np

from core.env.runtime import flag_on, read_pkg_json
from sim.city.rfk_harlem import apply as rfk_apply
from sim.city.tsq_plaza import mk_convex, tp_split


AR32E = flag_on("ar32e", True) and flag_on("ar32", True)
TILE = 512.0

_DATA = read_pkg_json("sim/_data/w125e_data.json")
LEX = _DATA["LEX"]

_C29 = math.cos(29.0 * math.pi / 180.0)
_S29 = math.sin(29.0 * math.pi / 180.0)


def to_uv(x: float, z: float) -> tuple[float, float]:
    return (_C29 * x + _S29 * z, _S29 * x - _C29 * z)


def to_xz(u: float, v: float) -> tuple[float, float]:
    return (_C29 * u + _S29 * v, _S29 * u - _C29 * v)


_LEX_HW = 0.85
_LEX_LEN = 5.8
_DIR_RE = re.compile(r"N[EW] corner")


def _lex_rect(e: dict) -> dict:
    u, v = to_uv(e["p"][0], e["p"][1])
    direction = 1.0 if _DIR_RE.search(e["d"]) else -1.0
    v1 = v + direction * _LEX_LEN
    Q = mk_convex([
        to_xz(u - _LEX_HW, v),
        to_xz(u + _LEX_HW, v),
        to_xz(u + _LEX_HW, v1),
        to_xz(u - _LEX_HW, v1),
    ])
    return {"u": u, "v0": v, "v1": v1, "dir": direction, "Q": Q}


def _lex_apply(tile, ox: float, oz: float) -> int:
    ped = [
        _lex_rect(e)["Q"]
        for e in LEX
        if ox - 10.0 < e["p"][0] < ox + TILE + 10.0 and oz - 10.0 < e["p"][1] < oz + TILE + 10.0
    ]
    if not ped:
        return 0
    R = {"ped": ped, "car": []}
    S_dict = tile["S"]
    n = 0
    for name in ("sidewalk", "curb", "gutter", "brick", "warn", "warnIron", "paintW"):
        a = S_dict.get(name)
        if a is None or len(a) < 9:
            continue
        a_list = a.tolist()
        out: list[float] = []
        changed = False
        for i in range(0, len(a_list) - 8, 9):
            x0, z0 = a_list[i] + ox, a_list[i + 2] + oz
            x1, z1 = a_list[i + 3] + ox, a_list[i + 5] + oz
            x2, z2 = a_list[i + 6] + ox, a_list[i + 8] + oz
            Sp = tp_split([[x0, a_list[i + 1], z0], [x1, a_list[i + 4], z1], [x2, a_list[i + 7], z2]], R)
            if not Sp["plaza"]:
                out.extend(a_list[i : i + 9])
                continue
            changed = True
            n += 1
            for poly in Sp["road"]:
                for k in range(1, len(poly) - 1):
                    for p in (poly[0], poly[k], poly[k + 1]):
                        out.extend((p[0] - ox, p[1], p[2] - oz))
        if changed:
            S_dict[name] = np.array(out, dtype=np.float32)

    res = tile["header"].get("res", 0)
    N = res + 1
    T = S_dict.get("terrain")
    if n and T is not None and res:
        g = T.copy()
        cell = 512.0 / res
        for Q in ped:
            x0, z0, x1, z1 = Q["bb"]
            j0 = max(0, math.floor((z0 - oz) / cell))
            j1 = min(res, math.ceil((z1 - oz) / cell))
            i0 = max(0, math.floor((x0 - ox) / cell))
            i1 = min(res, math.ceil((x1 - ox) / cell))
            for j in range(j0, j1 + 1):
                for i in range(i0, i1 + 1):
                    idx = j * N + i
                    if float(g[idx]) > 3.52 - 3.3:
                        g[idx] = 3.52 - 3.3
        S_dict["terrain"] = g
    return n


def apply(tile, ox: float, oz: float) -> None:
    if not AR32E:
        return
    _lex_apply(tile, ox, oz)
    rfk_apply(tile, ox, oz)
