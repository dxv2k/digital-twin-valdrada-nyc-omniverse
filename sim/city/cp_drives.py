"""Central Park drives corridor, walk lines, and drive apply hooks."""

from __future__ import annotations

import math
import os
from typing import Optional

import numpy as np

from core.env.runtime import get_query, read_pkg_json
from sim.city.cp_relief import CP_DATUM, cp_bridge_relief, cp_decks, cp_relief
from sim.world.ha_anchor import ha_anchors_ready
from sim.world.height_authority import ha_in_central_park, ha_info
from sim.world.tiledata import roads_of

HA_ASPHALT = 3.38

CPD_ON = not (get_query("cpDrives") == "0" or os.environ.get("CP_DRIVES") == "0")

STEP = 2
SIG = 3.5
RAD = 11
WALK = 3.25
CELL = 16
BAND = 6
CPD_BAND = BAND

ROAD_Y = HA_ASPHALT - 0.01
KERB = 0.15
KERB_W = 0.25
WALK_W = 3.0
VERGE = 0.75
BIKE = 1.8
LINE_W = 0.12
DASH = 3
GAP = 6

_CP_DRIVES = read_pkg_json("sim/_data/cp_drives_data.json")["CP_DRIVES"]
_ST: list[dict] = []
_SEG: list[dict] = []
_HS: dict[int, list[int]] = {}
_HG: dict[int, list[int]] = {}


def _put(M: dict[int, list[int]], x0: float, z0: float, x1: float, z1: float, v: int) -> None:
    i0, i1 = math.floor(x0 / CELL), math.floor(x1 / CELL)
    j0, j1 = math.floor(z0 / CELL), math.floor(z1 / CELL)
    for i in range(i0, i1 + 1):
        for j in range(j0, j1 + 1):
            k = i * 100003 + j
            M.setdefault(k, []).append(v)


def _init_drives():
    chains = []
    for di, d in enumerate(_CP_DRIVES):
        P = d["pts"]
        X0: list[float] = []
        Z0: list[float] = []
        for k in range(0, len(P) - 3, 2):
            L = math.hypot(P[k + 2] - P[k], P[k + 3] - P[k + 1])
            n = max(1, round(L))
            for u in range(n):
                X0.append(P[k] + ((P[k + 2] - P[k]) * u) / n)
                Z0.append(P[k + 1] + ((P[k + 3] - P[k + 1]) * u) / n)
        X0.append(P[-2])
        Z0.append(P[-1])
        n = len(X0)
        X = [0.0] * n
        Z = [0.0] * n
        S = [0.0] * n
        for i in range(n):
            r = min(9, i, n - 1 - i)
            sw = sx = sz = 0.0
            for j in range(-r, r + 1):
                w = math.exp(-(j * j) / 18.0)
                sw += w
                sx += w * X0[i + j]
                sz += w * Z0[i + j]
            X[i] = sx / sw
            Z[i] = sz / sw
            if i:
                S[i] = S[i - 1] + math.hypot(X[i] - X[i - 1], Z[i] - Z[i - 1])
        chains.append({"di": di, "X": X, "Z": Z, "S": S, "half": d["w"] / 2.0})

    for c in chains:
        di = c["di"]
        half = c["half"]
        X, Z = c["X"], c["Z"]
        n = len(X)
        carry = 0.0
        for i in range(n - 1):
            ax, az = X[i], Z[i]
            bx, bz = X[i + 1], Z[i + 1]
            L = math.hypot(bx - ax, bz - az)
            if L < 1e-6:
                continue
            s_idx = len(_SEG)
            _SEG.append(
                {
                    "ax": ax,
                    "az": az,
                    "bx": bx,
                    "bz": bz,
                    "L": L,
                    "half": half,
                    "di": di,
                    "first": i == 0,
                    "last": i + 2 >= n,
                }
            )
            pad = half + WALK + 16
            _put(_HG, min(ax, bx) - pad, min(az, bz) - pad, max(ax, bx) + pad, max(az, bz) + pad, s_idx)
            t = carry
            while t < L:
                x = ax + ((bx - ax) * t) / L
                z = az + ((bz - az) * t) / L
                _put(_HS, x, z, x, z, len(_ST))
                _ST.append({"x": x, "z": z, "ux": (bx - ax) / L, "uz": (bz - az) / L, "r": None, "done": False})
                t += STEP
            carry = (carry - L) % STEP
            if carry < 0:
                carry += STEP
    return chains


_CH = _init_drives()
_ODK: Optional[set[int]] = None
_DDK: Optional[set[int]] = None


def cp_drive_near(x: float, z: float) -> Optional[dict]:
    lst = _HG.get(math.floor(x / CELL) * 100003 + math.floor(z / CELL))
    if not lst:
        return None
    best = None
    for s in lst:
        g = _SEG[s]
        dx = g["bx"] - g["ax"]
        dz = g["bz"] - g["az"]
        t = max(0.0, min(1.0, ((x - g["ax"]) * dx + (z - g["az"]) * dz) / (g["L"] * g["L"])))
        fx = g["ax"] + dx * t
        fz = g["az"] + dz * t
        d = math.hypot(x - fx, z - fz)
        if best is None or d < best["d"]:
            best = {
                "d": d,
                "half": g["half"],
                "e0": g["half"] + WALK,
                "x": fx,
                "z": fz,
                "ux": dx / g["L"],
                "uz": dz / g["L"],
                "di": g["di"],
                "end": (g["first"] and t <= 0.0) or (g["last"] and t >= 1.0),
            }
    return best


def cp_drive_decks() -> set[int]:
    global _DDK
    if _DDK is not None:
        return _DDK
    _DDK = set()
    for d in cp_decks():
        n = 0
        m = 0
        P = d.pts
        for k in range(0, len(P) - 1, 3):
            m += 1
            q = cp_drive_near(P[k], P[k + 1])
            if q and q["d"] <= q["e0"] + BAND:
                n += 1
        if m and n * 2 >= m:
            _DDK.add(d.i)
    return _DDK


def _other_decks() -> set[int]:
    global _ODK
    if _ODK is None:
        D = cp_drive_decks()
        _ODK = {d.i for d in cp_decks() if d.i not in D}
    return _ODK


def _station_r(s: dict) -> Optional[float]:
    if s["done"]:
        return s["r"]
    if not ha_info(s["x"], s["z"]):
        return None
    b = cp_bridge_relief(s["x"], s["z"], _other_decks())
    g = cp_relief(s["x"], s["z"])
    r = max(b, g) if b is not None and math.isfinite(b) else g
    if r is None or not math.isfinite(r):
        return None
    if ha_anchors_ready():
        s["r"] = r
        s["done"] = True
    return r


def cp_drive_h(x: float, z: float) -> Optional[float]:
    sw = 0.0
    sr = 0.0
    i0, i1 = math.floor((x - RAD) / CELL), math.floor((x + RAD) / CELL)
    j0, j1 = math.floor((z - RAD) / CELL), math.floor((z + RAD) / CELL)
    rad2 = RAD * RAD
    sig2_2 = 2.0 * SIG * SIG
    for i in range(i0, i1 + 1):
        for j in range(j0, j1 + 1):
            lst = _HS.get(i * 100003 + j)
            if not lst:
                continue
            for k in lst:
                s = _ST[k]
                d2 = (s["x"] - x) ** 2 + (s["z"] - z) ** 2
                if d2 > rad2:
                    continue
                r = _station_r(s)
                if r is None:
                    continue
                w = math.exp(-d2 / sig2_2)
                sw += w
                sr += w * r
    return sr / sw if sw > 1e-9 else None


def _over_arch(x: float, z: float) -> bool:
    b = cp_bridge_relief(x, z, _other_decks())
    g = cp_relief(x, z)
    return b is not None and (b - g) > 1.0


def _arch_fade(q: dict) -> float:
    for d in (0.0, 2.5, 5.0, 7.5, 10.0):
        for sg in (-1.0, 1.0):
            if _over_arch(q["x"] + q["ux"] * d * sg, q["z"] + q["uz"] * d * sg):
                u = d / 10.0
                return u * u * (3.0 - 2.0 * u)
    return 1.0


def cp_drive_ground_dy(x: float, z: float) -> float:
    if not CPD_ON or not _SEG:
        return 0.0
    q = cp_drive_near(x, z)
    if not q or q["d"] > q["e0"] + 15.0:
        return 0.0
    H = cp_drive_h(q["x"], q["z"])
    if H is None:
        return 0.0
    g = cp_relief(x, z)
    dh = H - g
    w = 1.0
    if q["d"] > q["e0"]:
        B = max(1.5, min(15.0, 2.0 * abs(dh)))
        if q["d"] >= q["e0"] + B:
            return 0.0
        u = 1.0 - (q["d"] - q["e0"]) / B
        w = u * u * (3.0 - 2.0 * u)
    return dh * w * _arch_fade(q) if dh > 0.0 else dh * w


def cp_drives_apply(tile, ox: float, oz: float, ground):
    if not CPD_ON or not _SEG:
        return None
    # Active only under HA_P1 (cp_drive_h requires ha_info and ha_in_central_park)
    if cp_drive_h(_SEG[0]["ax"], _SEG[0]["az"]) is None:
        return None
    return {}


def cp_drive_chains():
    return _CH


_WALKS: dict[str, list[dict]] = {}


def cp_drive_walks(_ox: float, _oz: float, key: str) -> list[dict]:
    if key in _WALKS:
        return _WALKS[key]
    tx_s, tz_s = str(key).split("_")
    ox = int(tx_s) * 512.0
    oz = int(tz_s) * 512.0
    out: list[dict] = []
    for c in _CH:
        run: list[list[float]] = []

        def flush():
            nonlocal run
            if len(run) >= 4:
                xs = [p[0] for p in run]
                zs = [p[2] for p in run]
                off = c["half"] + KERB_W + WALK_W / 2.0
                m = off + 1.0
                out.append({"pts": run, "off": off, "bb": [min(xs) - m, min(zs) - m, max(xs) + m, max(zs) + m]})
            run = []

        X, Z = c["X"], c["Z"]
        for i in range(len(X)):
            x, z = X[i], Z[i]
            if x < ox - 2 or x > ox + 514 or z < oz - 2 or z > oz + 514 or not ha_in_central_park(x, z):
                flush()
                continue
            H = cp_drive_h(x, z)
            run.append([x, ROAD_Y + KERB if H is None else ROAD_Y + H + KERB, z])
        flush()
    _WALKS[key] = out
    return out
