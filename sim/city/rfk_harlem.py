"""AR34 bridges: RFK Harlem River crossing & Manhattan approach ramps apply() hooks."""

from __future__ import annotations

import math
import struct
from typing import Optional

import numpy as np

from core.env.runtime import flag_on, read_pkg_json


RFK34 = flag_on("rfk34", True)
TILE = 512.0

_O = (3585.85, -1955.45)
_U = (0.87397, 0.48601)
_N = (-0.48601, 0.87397)
_ROAD = 18.9
_S_E = 93.3 + 59.4
_S_GORE = -65.0
_S_END = 240.0
_Y_END = 17.3
_SW1 = 14.2


def _s_of(x: float, z: float) -> float:
    return (x - _O[0]) * _U[0] + (z - _O[1]) * _U[1]


def _o_of(x: float, z: float) -> float:
    return (x - _O[0]) * _N[0] + (z - _O[1]) * _N[1]


def _bridge_y(s: float) -> float:
    if s <= _S_E + 20.0:
        return _ROAD
    return _ROAD + (_Y_END - _ROAD) * min(1.0, (s - _S_E - 20.0) / (_S_END - _S_E - 20.0))


_RAW_CHAINS = read_pkg_json("sim/_data/rfk_data.json")["RFK_CHAINS"]
_CH: list[dict] = []
_HC = 16.0
_HASH: dict[tuple[int, int], list[tuple[int, int]]] = {}

for _ci, _c in enumerate(_RAW_CHAINS):
    _p = _c["p"]
    _P = [(_p[i * 3], _p[i * 3 + 1], _p[i * 3 + 2]) for i in range(len(_p) // 3)]
    _CH.append({"w": float(_c["w"]), "P": _P})
    _r = float(_c["w"]) * 0.5 + 3.0
    for _i in range(len(_P) - 1):
        _a = _P[_i]
        _b = _P[_i + 1]
        for _gx in range(math.floor((min(_a[0], _b[0]) - _r) / _HC), math.floor((max(_a[0], _b[0]) + _r) / _HC) + 1):
            for _gz in range(math.floor((min(_a[2], _b[2]) - _r) / _HC), math.floor((max(_a[2], _b[2]) + _r) / _HC) + 1):
                _HASH.setdefault((_gx, _gz), []).append((_ci, _i))


def _chain_at(x: float, z: float, pad: float) -> Optional[dict]:
    L = _HASH.get((math.floor(x / _HC), math.floor(z / _HC)))
    if not L:
        return None
    best = None
    for ci, i in L:
        c = _CH[ci]
        w = c["w"]
        a = c["P"][i]
        b = c["P"][i + 1]
        dx = b[0] - a[0]
        dz = b[2] - a[2]
        L2 = dx * dx + dz * dz or 1.0
        t = max(0.0, min(1.0, ((x - a[0]) * dx + (z - a[2]) * dz) / L2))
        d = math.hypot(a[0] + dx * t - x, a[2] + dz * t - z)
        if d > w * 0.5 + pad:
            continue
        y = a[1] + (b[1] - a[1]) * t
        if best is None or d - w * 0.5 < best["d"] - best["w"] * 0.5:
            best = {"y": y, "d": d, "w": w}
    return best


def _on_bridge(x: float, z: float, pad: float = 0.0) -> bool:
    s = _s_of(x, z)
    o = _o_of(x, z)
    return _S_GORE - 2.0 < s < _S_END and abs(o) < _SW1 + 1.5 + pad


_SECTS = ("asphalt", "curb", "sidewalk", "gutter", "paintW", "paintY", "paintG", "path", "busred", "warn", "warnIron", "brick")


def _shore_apply(tile, ox: float, oz: float) -> int:
    S_dict = tile["S"]
    a = S_dict.get("curb")
    g = S_dict.get("terrain")
    if a is None or g is None or len(a) < 9:
        return 0
    res = tile["header"].get("res", 0)
    NN = res + 1
    cell = TILE / res
    g_list = g.tolist()

    def terr(x: float, z: float) -> float:
        fx = max(0.0, min(res - 1e-6, (x - ox) / cell))
        fz = max(0.0, min(res - 1e-6, (z - oz) / cell))
        i = math.floor(fx)
        j = math.floor(fz)
        u = fx - i
        v = fz - j
        return (
            g_list[j * NN + i] * (1.0 - u) * (1.0 - v)
            + g_list[j * NN + i + 1] * u * (1.0 - v)
            + g_list[(j + 1) * NN + i] * (1.0 - u) * v
            + g_list[(j + 1) * NN + i + 1] * u * v
        )

    a_list = a.tolist()
    ntri = len(a_list) // 9
    keep = [True] * ntri
    gone = []
    for t in range(ntri):
        i = t * 9
        ys = (a_list[i + 1], a_list[i + 4], a_list[i + 7])
        mn_y = min(ys)
        mx_y = max(ys)
        cx0 = (a_list[i] + a_list[i + 3] + a_list[i + 6]) / 3.0 + ox
        cz0 = (a_list[i + 2] + a_list[i + 5] + a_list[i + 8]) / 3.0 + oz
        if -0.5 < mn_y < 1.0 and mx_y > 3.0 and abs(_o_of(cx0, cz0)) < 60.0 and -80.0 < _s_of(cx0, cz0) < 200.0:
            keep[t] = False
            continue
        if mn_y > -2.4:
            continue
        v = sorted(
            [(a_list[i + k * 3] + ox, a_list[i + k * 3 + 1], a_list[i + k * 3 + 2] + oz) for k in range(3)],
            key=lambda p: p[1],
        )
        p0, p1 = v[0], v[1]
        top = mx_y
        dx = p1[0] - p0[0]
        dz = p1[2] - p0[2]
        L = math.hypot(dx, dz)
        if L < 0.5:
            continue
        nx = -dz / L
        nz = dx / L
        mx = (p0[0] + p1[0]) * 0.5
        mz = (p0[2] + p1[2]) * 0.5
        wet = True
        for d in (4.0, 7.0, -4.0, -7.0):
            x = mx + nx * d
            z = mz + nz * d
            if x < ox or x > ox + TILE or z < oz or z > oz + TILE or terr(x, z) > 0.3:
                wet = False
                break
        if not wet:
            continue
        keep[t] = False
        gone.append((p0[0], p0[2], p1[0], p1[2], top))

    for t in range(ntri):
        if not keep[t]:
            continue
        i = t * 9
        cx = (a_list[i] + a_list[i + 3] + a_list[i + 6]) / 3.0 + ox
        cz = (a_list[i + 2] + a_list[i + 5] + a_list[i + 8]) / 3.0 + oz
        cy = (a_list[i + 1] + a_list[i + 4] + a_list[i + 7]) / 3.0
        for x0, z0, x1, z1, top in gone:
            dx = x1 - x0
            dz = z1 - z0
            L2 = dx * dx + dz * dz or 1.0
            u = max(0.0, min(1.0, ((cx - x0) * dx + (cz - z0) * dz) / L2))
            if math.hypot(x0 + dx * u - cx, z0 + dz * u - cz) < 4.2 and top - 1.9 < cy < top + 0.2:
                keep[t] = False
                break

    out: list[float] = []
    n = 0
    for t in range(ntri):
        if keep[t]:
            out.extend(a_list[t * 9 : t * 9 + 9])
        else:
            n += 1
    if n:
        S_dict["curb"] = np.array(out, dtype=np.float32)
    return n


def apply(tile, ox: float, oz: float) -> None:
    if not RFK34 or ox > 3900.0 or ox + TILE < 3100.0 or oz > -1500.0 or oz + TILE < -2800.0:
        return
    S_dict = tile["S"]
    for name in _SECTS:
        a = S_dict.get(name)
        if a is None or len(a) < 9:
            continue
        a_list = a.tolist()
        out: list[float] = []
        cut = False
        for i in range(0, len(a_list) - 8, 9):
            y = (a_list[i + 1] + a_list[i + 4] + a_list[i + 7]) / 3.0
            x = (a_list[i] + a_list[i + 3] + a_list[i + 6]) / 3.0 + ox
            z = (a_list[i + 2] + a_list[i + 5] + a_list[i + 8]) / 3.0 + oz
            if y > 4.6 and (_on_bridge(x, z, 3.0) or _chain_at(x, z, 3.5)):
                cut = True
                continue
            out.extend(a_list[i : i + 9])
        if cut:
            S_dict[name] = np.array(out, dtype=np.float32)

    _shore_apply(tile, ox, oz)

    rv = S_dict.get("roadVerts")
    roads_meta = S_dict.get("roads")
    if rv is not None and roads_meta is not None and len(roads_meta):
        mb = bytearray(roads_meta.tobytes())
        np_cnt = 0
        for i in range(len(mb) // 24):
            o = i * 24
            cls = mb[o + 6] & 0x7F
            if cls != 5 and (cls > 2 or mb[o + 14] != 0):
                continue
            start = struct.unpack_from("<I", mb, o)[0]
            rlen = struct.unpack_from("<H", mb, o + 4)[0]
            for j in range(rlen):
                idx = (start + j) * 3
                x = float(rv[idx]) + ox
                y = float(rv[idx + 1])
                z = float(rv[idx + 2]) + oz
                if y > 4.6 and (_on_bridge(x, z, 3.0) or _chain_at(x, z, 3.5)):
                    if cls == 5:
                        mb[o + 6] = (mb[o + 6] & 0x80) | 6
                    else:
                        mb[o + 14] = 1
                    np_cnt += 1
                    break
        if np_cnt:
            S_dict["roads"] = np.frombuffer(bytes(mb), dtype=np.uint8).copy()

    if rv is not None and len(rv):
        rv_n = rv.copy()
        for k in range(0, len(rv_n) - 2, 3):
            if float(rv_n[k + 1]) < 4.6:
                continue
            x = float(rv_n[k]) + ox
            z = float(rv_n[k + 2]) + oz
            if _on_bridge(x, z):
                rv_n[k + 1] = _bridge_y(_s_of(x, z))
                continue
            c = _chain_at(x, z, 2.5)
            if c is not None:
                rv_n[k + 1] = c["y"]
        S_dict["roadVerts"] = rv_n
