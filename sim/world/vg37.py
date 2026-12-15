"""VG37 shrubs, hedges and planted beds keep-out query for headless walkers."""

from __future__ import annotations

import math

from core.env.runtime import flag_on, read_pkg_json


VG37 = flag_on("vg37", True)

_DATA = read_pkg_json("sim/_data/vg37_data.json")


def _ring10(p: list[float]) -> list[tuple[float, float]]:
    return [(p[i] / 10.0, p[i + 1] / 10.0) for i in range(0, len(p) - 1, 2)]


def _bbox(R: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [pt[0] for pt in R]
    zs = [pt[1] for pt in R]
    return (min(xs), max(xs), min(zs), max(zs))


def _in_poly(R: list[tuple[float, float]], x: float, z: float) -> bool:
    c = False
    n = len(R)
    j = n - 1
    for i in range(n):
        xi, zi = R[i]
        xj, zj = R[j]
        if (zi > z) != (zj > z) and x < ((xj - xi) * (z - zi)) / (zj - zi) + xi:
            c = not c
        j = i
    return c


def _line_ring(P: list[tuple[float, float]], w: float) -> list[tuple[float, float]]:
    L: list[tuple[float, float]] = []
    Rr: list[tuple[float, float]] = []
    n = len(P)
    for i in range(n):
        a = P[max(0, i - 1)]
        b = P[min(n - 1, i + 1)]
        dx = b[0] - a[0]
        dz = b[1] - a[1]
        l = math.hypot(dx, dz) or 1.0
        dx /= l
        dz /= l
        L.append((P[i][0] - dz * w * 0.5, P[i][1] + dx * w * 0.5))
        Rr.append((P[i][0] + dz * w * 0.5, P[i][1] - dx * w * 0.5))
    return L + list(reversed(Rr))


_FEATS = []
for _h in _DATA.get("VG37_HEDGES", []):
    _R = _ring10(_h["p"])
    _FEATS.append({"kind": "hedge", "f": _h, "R": _R, "b": _bbox(_R), "ring": None})
for _b in _DATA.get("VG37_BEDS", []):
    _R = _ring10(_b["p"])
    _FEATS.append({"kind": "bed", "f": _b, "R": _R, "b": _bbox(_R), "ring": None})


def vg37_blocked(x: float, z: float, pad: float = 0.3, hedges_only: bool = False) -> bool:
    if not VG37:
        return False
    for F in _FEATS:
        if hedges_only and F["kind"] != "hedge":
            continue
        bb = F["b"]
        if x < bb[0] - pad - 1.0 or x > bb[1] + pad + 1.0 or z < bb[2] - pad - 1.0 or z > bb[3] + pad + 1.0:
            continue
        if F["kind"] == "hedge" and not F["f"].get("a"):
            if F["ring"] is None:
                F["ring"] = _line_ring(F["R"], 0.85)
            R = F["ring"]
        else:
            R = F["R"]
        if _in_poly(R, x, z):
            return True
        if pad > 0.0:
            n = len(R)
            for i in range(n):
                a = R[i]
                b = R[(i + 1) % n]
                dx = b[0] - a[0]
                dz = b[1] - a[1]
                L2 = dx * dx + dz * dz or 1.0
                t = max(0.0, min(1.0, ((x - a[0]) * dx + (z - a[1]) * dz) / L2))
                if math.hypot(x - a[0] - t * dx, z - a[1] - t * dz) < pad:
                    return True
    return False
