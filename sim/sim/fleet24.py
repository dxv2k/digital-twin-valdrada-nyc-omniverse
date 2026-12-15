"""Fleet24 metadata, kind selection, deterministic hashing & paint palette (mirrors `sim/sim/fleet24.js` R1D)."""
from __future__ import annotations

import math

from core.env.runtime import get_query, i32, imul32, read_pkg_json, u32
from sim.shared.math3d import Color

_DATA = read_pkg_json("sim/_data/fleet24.json")
KIND24: dict = _DATA["KIND24"]
R1D_FLEET_SEL: dict = dict(_DATA["R1D_FLEET_SEL"])

# Honor runtime query overrides if passed (mirroring fleet24.js QS checks)
_nv34_q = get_query("nv34")
_NV34 = (_nv34_q != "0") if _nv34_q is not None else R1D_FLEET_SEL["NV34"]
_vh36_q = get_query("vh36")
_VH36 = (_vh36_q != "0") if _vh36_q is not None else True
R1D_FLEET_SEL["NV34"] = _NV34
R1D_FLEET_SEL["F27"] = get_query("fleet27")
if not _VH36:
    R1D_FLEET_SEL["VH36_FILE"] = {}
    R1D_FLEET_SEL["VH36_BASE"] = {}
    R1D_FLEET_SEL["VH36_OUT"] = []

ROLE = {
    "head": 1, "fbl": 2, "fbr": 3, "tail": 4,
    "rbl": 5, "rbr": 6, "rev": 7, "sirenR": 8, "sirenB": 9,
}

_TAXI_YELLOW = Color(0xF2B705)

NYC_PAINTS = (
    (22, (0.73, 0.73, 0.72), 0.0), (4, (0.62, 0.62, 0.60), 0.25),
    (15, (0.010, 0.010, 0.011), 0.0), (7, (0.012, 0.013, 0.015), 0.3),
    (12, (0.16, 0.165, 0.17), 0.35), (5, (0.07, 0.072, 0.075), 0.35),
    (13, (0.36, 0.37, 0.38), 0.35),
    (4, (0.030, 0.050, 0.110), 0.35), (3, (0.012, 0.022, 0.060), 0.3),
    (5, (0.30, 0.018, 0.020), 0.2), (2, (0.13, 0.010, 0.012), 0.3),
    (2, (0.20, 0.17, 0.12), 0.35), (2, (0.030, 0.050, 0.035), 0.3),
    (1, (0.40, 0.20, 0.035), 0.3),
)
_PAINT_BAG: list[int] = [i for i, p in enumerate(NYC_PAINTS) for _ in range(p[0])]


def hash_24(a: int, b: int = 0) -> float:
    h = imul32(i32(a) ^ i32(0x9E3779B9), 0x85EBCA6B) ^ imul32(i32(b), 0xC2B2AE35)
    h ^= u32(h) >> 15
    h = imul32(h, 0x2C1B3C6D)
    h ^= u32(h) >> 12
    return (u32(h) % 10007) / 10007.0


def paint_for(palette: str, r: float, g: float, b: float, seed: float, out_col: list[float], out_paint: list[float]) -> None:
    metal = 0.0
    if palette == "taxi":
        out_col[0], out_col[1], out_col[2] = _TAXI_YELLOW.r, _TAXI_YELLOW.g, _TAXI_YELLOW.b
    elif palette == "livery":
        out_col[0] = out_col[1] = out_col[2] = 1.0
    else:
        h = (abs(math.sin((r * 12.9898 + g * 78.233 + b * 37.719) * 43.1 + seed * 91.7)) * 43758.5453) % 1.0
        p = NYC_PAINTS[_PAINT_BAG[int(math.floor(h * len(_PAINT_BAG)))]]
        if (palette == "van" and seed < 0.62) or (palette == "truck" and seed < 0.78):
            p = NYC_PAINTS[0]
        elif palette == "black" and seed < 0.72:
            p = NYC_PAINTS[2] if seed < 0.4 else NYC_PAINTS[3]
        out_col[0], out_col[1], out_col[2] = p[1][0], p[1][1], p[1][2]
        metal = p[2]
    out_paint[0] = metal
    out_paint[1] = 0.25 + 0.5 * ((seed * 7.31) % 1.0) if palette in ("truck", "van") else 0.05 + 0.45 * (((seed * 13.7) % 1.0) ** 2)
    out_paint[2] = 0.40 if metal > 0.0 else 0.32
    out_paint[3] = 0.0


R1D_FLEET_FNS = {"hash": hash_24, "paintFor": paint_for}
