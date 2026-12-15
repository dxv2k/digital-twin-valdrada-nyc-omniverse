"""AR33 MVV frame helpers."""

from __future__ import annotations

MV = {
    "C": (1088.46, -3623.33),
    "A": (0.48469, -0.87468),
    "LC": -0.35,
    "u0": -257.8,
    "u1": 404.3,
    "RAIL": 19.52,
    "tracks": (-3.68, 0.0, 3.75),
    "span": 51.36,
    "ribs": (-7.47, 0.0, 7.47),
    "chordC": 1.45,
    "chordD": 0.4,
    "panels": 14,
    "plat": {"u0": -98.8, "u1": 58.0, "l0": 5.15, "l1": 7.75},
}
_NRM = (-MV["A"][1], MV["A"][0])


def mv_p(u: float, l: float, y: float) -> tuple[float, float, float]:
    return (
        MV["C"][0] + MV["A"][0] * u + _NRM[0] * (l + MV["LC"]),
        y,
        MV["C"][1] + MV["A"][1] * u + _NRM[1] * (l + MV["LC"]),
    )


def to_ul(x: float, z: float) -> tuple[float, float]:
    dx = x - MV["C"][0]
    dz = z - MV["C"][1]
    return (dx * MV["A"][0] + dz * MV["A"][1], dx * _NRM[0] + dz * _NRM[1] - MV["LC"])
