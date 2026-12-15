"""AR33 RSD viaduct frame & station constants."""

from __future__ import annotations


RS = {
    "A": (850.0, -3762.7),
    "dir": (0.48737, -0.87320),
    "L": 466.79,
    "x125": 124.45,
    "span125": 39.3,
    "lc": 1.0,
    "hw": 12.0,
    "ribs": (-9.15, 9.15),
    "gy": 3.38,
    "deck": 23.3,
    "crown": 20.05,
    "gird": 23.15,
    "riR": 19.81,
    "dBig": 1.83,
    "dTyp": 0.91,
    "tCrown": 16.0,
}
_NR = (-RS["dir"][1], RS["dir"][0])

RSD_STATIONS: list[float] = [
    6, 22.8, 46.3, 62.8, 83.8, 102.0, 140.0, 159.5, 179.5, 198.7, 217.9, 237.1,
    256.3, 275.5, 294.7, 313.9, 333.1, 360.1, 380.6, 401.6, 422.6, 443.6, 460.79,
]
RSD_ARCH: list[float] = [102.00, 140.00]


def rp(u: float, l: float, y: float = 0.0) -> tuple[float, float, float]:
    return (
        RS["A"][0] + RS["dir"][0] * u + _NR[0] * (l + RS["lc"]),
        y,
        RS["A"][1] + RS["dir"][1] * u + _NR[1] * (l + RS["lc"]),
    )


def rs_ul(x: float, z: float) -> tuple[float, float]:
    dx = x - RS["A"][0]
    dz = z - RS["A"][1]
    return (dx * RS["dir"][0] + dz * RS["dir"][1], dx * _NR[0] + dz * _NR[1] - RS["lc"])
