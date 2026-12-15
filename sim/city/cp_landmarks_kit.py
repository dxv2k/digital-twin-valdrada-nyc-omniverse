"""CP32 Landmarks kit: shared constants and deck/promenade helpers for Central Park landmarks."""

from __future__ import annotations

import math


BOW = {
    "C": (-48.12, 815.78),
    "A": (-0.5186, -0.8551),
    "END": 21.65,
    "IRON": 13.3,
    "PIER": 9.95,
    "SPAN": 9.15,
    "SHORE": 15.2,
    "DECK0": 2.5,
    "K": 0.00606,
    "HALF": 2.45,
    "RAIL": 2.3,
    "SPRING": 0.3,
}


def bow_deck_y(u: float, W: float, gS: float, gN: float) -> float:
    B = BOW
    a = abs(u)
    if a <= B["IRON"]:
        return W + B["DECK0"] - B["K"] * a * a
    y0 = W + B["DECK0"] - B["K"] * B["IRON"] * B["IRON"]
    g = (gS if u < 0.0 else gN) + 0.03
    m0 = 0.0 if g > y0 else -2.0 * B["K"] * B["IRON"]
    L = B["END"] - B["IRON"]
    t = min(1.0, (a - B["IRON"]) / L)
    h00 = 2.0 * t ** 3 - 3.0 * t ** 2 + 1.0
    h10 = t ** 3 - 2.0 * t ** 2 + t
    h01 = -2.0 * t ** 3 + 3.0 * t ** 2
    return h00 * y0 + h10 * L * m0 + h01 * g


def bow_promenade(W: float, gS: float, gN: float) -> list[list[float]]:
    B = BOW
    cx, cz = B["C"]
    ax, az = B["A"]
    pts: list[list[float]] = []
    lim = B["END"] + 5.0
    u = -lim
    while u <= lim + 1e-6:
        y = bow_deck_y(u, W, gS, gN) if abs(u) <= B["END"] else (gS if u < 0.0 else gN)
        pts.append([cx + ax * u, y, cz + az * u])
        u += 1.5
    return pts


BELV = {
    "O": (196.66, 418.45),
    "A": (0.8716, 0.4903),
    "C": (194.5, 419.9),
    "PLAT": (-34.0, 8.5, -16.5, 9.5),
    "BENCH": (-12.5, -8.5, -4.5, 1.5),
}

GAP = {
    "C": (-221.8, 1797.3),
    "A": (0.8909, -0.4543),
    "HALF": 11.6,
    "SPAN": 6.7,
    "W2": 3.03,
    "RAMP": 14.0,
}


def gap_deck_y(u: float, W: float) -> float:
    t = u / GAP["HALF"]
    return W + 4.76 - 0.56 * t * t


def gap_walk_y(u: float, W: float, gW: float, gE: float) -> float:
    a = abs(u)
    G = GAP
    if a <= G["HALF"]:
        return gap_deck_y(u, W)
    t = min(1.0, (a - G["HALF"]) / G["RAMP"])
    s = t * t * (3.0 - 2.0 * t)
    g = (gW if u < 0.0 else gE) + 0.03
    edge_u = G["HALF"] if u >= 0.0 else -G["HALF"]
    return gap_deck_y(edge_u, W) * (1.0 - s) + g * s


OAK = {
    "A0": (-45.23, 479.72),
    "A1": (-34.59, 496.28),
    "W2": 2.0,
}


def oak_frame() -> dict:
    x0, z0 = OAK["A0"]
    x1, z1 = OAK["A1"]
    L = math.hypot(x1 - x0, z1 - z0)
    return {"C": ((x0 + x1) * 0.5, (z0 + z1) * 0.5), "A": ((x1 - x0) / L, (z1 - z0) / L), "L": L}


def oak_deck_y(u: float, W: float, gA: float, gB: float) -> float:
    L = oak_frame()["L"]
    t = min(1.0, max(0.0, (u + L * 0.5) / L))
    bw = 1.0 - (2.0 * t - 1.0) ** 2
    lift = max(0.0, W + 1.1 - ((gA + gB) * 0.5 + 0.45))
    return gA + (gB - gA) * t + (0.45 + lift) * bw


LANDING = {"P": (-38.16, 791.19), "A": (0.0, 1.0)}

BALC = {"C": (-104.6, 496.4), "A": (0.8097, -0.5864), "HU": 5.2, "HW": 7.5, "R": 3.6}

RINK = [
    [-305.16, 1684.83], [-305.07, 1681.96], [-304.15, 1679.5], [-302.55, 1677.06], [-300.22, 1675.24],
    [-296.12, 1673.81], [-291.11, 1672.79], [-286.2, 1672.4], [-278.82, 1672.77], [-273.47, 1673.6],
    [-268.54, 1674.76], [-262.09, 1677.05], [-254.85, 1680.45], [-251.58, 1682.58], [-248.73, 1684.93],
    [-247.06, 1686.95], [-246.24, 1689.8], [-246.57, 1692.74], [-247.93, 1696.6], [-255.15, 1718.8],
    [-260.61, 1733.31], [-263.02, 1736.97], [-265.02, 1738.65], [-267.24, 1739.7], [-269.91, 1740.85],
    [-272.8, 1741.17], [-277.82, 1740.08], [-281.13, 1737.59], [-284.43, 1734.28], [-288.5, 1729.04],
    [-292.68, 1722.58], [-296.94, 1713.88], [-300.58, 1705.34], [-303.18, 1696.39], [-304.43, 1689.93],
]
