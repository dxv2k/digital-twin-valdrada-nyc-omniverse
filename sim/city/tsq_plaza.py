"""TP28 Times Square plaza ground re-kinding (mirrors `sim/city/tsqPlaza.js` headless logic)."""
from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from core.env.runtime import flag_on

BOX_X0, BOX_X1, BOX_Z0, BOX_Z1 = -1330.0, -1120.0, 2600.0, 3070.0
DUFFY_C = (-1157.65, 2661.15)


def tp28_enabled() -> bool:
    return flag_on("tp28", True)


def tf31_enabled() -> bool:
    return tp28_enabled() and flag_on("tf31", True)


def mk_convex(q: Sequence[Sequence[float]]) -> dict[str, Any]:
    a = 0.0
    x0 = z0 = 1e9
    x1 = z1 = -1e9
    n = len(q)
    for i in range(n):
        p = q[i]
        r = q[(i + 1) % n]
        a += p[0] * r[1] - r[0] * p[1]
        if p[0] < x0: x0 = p[0]
        if p[0] > x1: x1 = p[0]
        if p[1] < z0: z0 = p[1]
        if p[1] > z1: z1 = p[1]
    return {"q": q, "s": 1 if a >= 0 else -1, "bb": (x0, z0, x1, z1)}


def _ribbon_quad(p: Sequence[float], q: Sequence[float], hw: float, e0: float, e1: float) -> dict[str, Any]:
    dx, dz = q[0] - p[0], q[2] - p[2]
    l = math.hypot(dx, dz) or 1.0
    ux, uz = dx / l, dz / l
    nx, nz = -uz, ux
    ax, az = p[0] - ux * e0, p[2] - uz * e0
    bx, bz = q[0] + ux * e1, q[2] + uz * e1
    return mk_convex([
        (ax + nx * hw, az + nz * hw),
        (bx + nx * hw, bz + nz * hw),
        (bx - nx * hw, bz - nz * hw),
        (ax - nx * hw, az - nz * hw),
    ])


def tp_regions(roads: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    if not tp28_enabled():
        return None
    ped: list[dict[str, Any]] = []
    car: list[dict[str, Any]] = []
    ends: list[dict[str, Any]] = []
    bx0 = bz0 = 1e9
    bx1 = bz1 = -1e9
    for r in roads:
        pts = r["pts"]
        if r["level"] > 0 or len(pts) < 2:
            continue
        if not any(BOX_X0 < p[0] < BOX_X1 and BOX_Z0 < p[2] < BOX_Z1 for p in pts):
            continue
        hw = r["width"] * 0.5
        last = len(pts) - 2
        if r.get("noTraffic"):
            if "BROADWAY" not in (r.get("name") or ""):
                continue
            for k in range(last + 1):
                q = _ribbon_quad(pts[k], pts[k + 1], hw + 0.5, 0.0 if k == 0 else 0.8, 0.0 if k == last else 0.8)
                ped.append(q)
                qbb = q["bb"]
                if qbb[0] < bx0: bx0 = qbb[0]
                if qbb[1] < bz0: bz0 = qbb[1]
                if qbb[2] > bx1: bx1 = qbb[2]
                if qbb[3] > bz1: bz1 = qbb[3]
        elif r["rclass"] <= 4:
            for k in range(last + 1):
                car.append(_ribbon_quad(pts[k], pts[k + 1], hw, 3.0 if k == 0 else 0.8, 3.0 if k == last else 0.8))
            n = len(pts)
            d0x, d0z = pts[0][0] - pts[1][0], pts[0][2] - pts[1][2]
            d1x, d1z = pts[n - 1][0] - pts[n - 2][0], pts[n - 1][2] - pts[n - 2][2]
            l0 = math.hypot(d0x, d0z) or 1.0
            l1 = math.hypot(d1x, d1z) or 1.0
            ends.append({"p": pts[0], "d": (d0x / l0, d0z / l0), "hw": hw, "name": r.get("name", ""), "r": r})
            ends.append({"p": pts[n - 1], "d": (d1x / l1, d1z / l1), "hw": hw, "name": r.get("name", ""), "r": r})
    if not ped:
        return None
    for a in ends:
        for b in ends:
            if a is b or a["r"] is b["r"] or a["name"] != b["name"]:
                continue
            gx, gz = b["p"][0] - a["p"][0], b["p"][2] - a["p"][2]
            g = math.hypot(gx, gz)
            if g < 1.0 or g > 32.0:
                continue
            if (gx * a["d"][0] + gz * a["d"][1]) / g < 0.96 or (a["d"][0] * b["d"][0] + a["d"][1] * b["d"][1]) > -0.9:
                continue
            car.append(_ribbon_quad(a["p"], b["p"], min(a["hw"], b["hw"]), 0.5, 0.5))
    return {"ped": ped, "car": car, "bb": (bx0, bz0, bx1, bz1)}


def _clip_half(poly: list[list[float]], ax: float, az: float, bx: float, bz: float, s: int, inside: bool) -> list[list[float]] | None:
    out: list[list[float]] = []
    n = len(poly)
    ex, ez = bx - ax, bz - az
    p = poly[n - 1]
    sp = s * (ex * (p[2] - az) - ez * (p[0] - ax))
    if not inside:
        sp = -sp
    for i in range(n):
        q = poly[i]
        sq = s * (ex * (q[2] - az) - ez * (q[0] - ax))
        if not inside:
            sq = -sq
        if (sp >= 0.0) != (sq >= 0.0):
            t = sp / (sp - sq)
            out.append([p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t, p[2] + (q[2] - p[2]) * t])
        if sq >= 0.0:
            out.append(q)
        p, sp = q, sq
    return out if len(out) >= 3 else None


def _poly_area(poly: Sequence[Sequence[float]]) -> float:
    a = 0.0
    n = len(poly)
    for i in range(n):
        p = poly[i]
        q = poly[(i + 1) % n]
        a += p[0] * q[2] - q[0] * p[2]
    return abs(a) * 0.5


def _hits(poly: Sequence[Sequence[float]], c: dict[str, Any]) -> bool:
    x0 = z0 = 1e9
    x1 = z1 = -1e9
    for p in poly:
        if p[0] < x0: x0 = p[0]
        if p[0] > x1: x1 = p[0]
        if p[2] < z0: z0 = p[2]
        if p[2] > z1: z1 = p[2]
    bb = c["bb"]
    return not (x1 < bb[0] or x0 > bb[2] or z1 < bb[1] or z0 > bb[3])


def _cut(poly: list[list[float]], c: dict[str, Any]) -> tuple[list[list[float]] | None, list[list[list[float]]]]:
    outs: list[list[list[float]]] = []
    cur: list[list[float]] | None = poly
    q = c["q"]
    nq = len(q)
    s = c["s"]
    for i in range(nq):
        if cur is None:
            break
        a = q[i]
        b = q[(i + 1) % nq]
        o = _clip_half(cur, a[0], a[1], b[0], b[1], s, False)
        if o is not None and _poly_area(o) > 1e-4:
            outs.append(o)
        cur = _clip_half(cur, a[0], a[1], b[0], b[1], s, True)
    return (cur if (cur is not None and _poly_area(cur) > 1e-4) else None), outs


def tp_split(tri: list[list[float]], r: dict[str, Any]) -> dict[str, list[list[list[float]]]]:
    rest: list[list[list[float]]] = [tri]
    in_ped: list[list[list[float]]] = []
    for c in r["ped"]:
        nr: list[list[list[float]]] = []
        for p in rest:
            if not _hits(p, c):
                nr.append(p)
                continue
            ins, outs = _cut(p, c)
            if ins is not None:
                in_ped.append(ins)
            nr.extend(outs)
        rest = nr
        if not rest:
            break
    plaza = in_ped
    for c in r["car"]:
        if not plaza:
            break
        np_: list[list[list[float]]] = []
        for p in plaza:
            if not _hits(p, c):
                np_.append(p)
                continue
            ins, outs = _cut(p, c)
            if ins is not None:
                rest.append(ins)
            np_.extend(outs)
        plaza = np_
    return {"plaza": plaza, "road": rest}


def tp_on_plaza(x: float, z: float, r: dict[str, Any]) -> bool:
    def inside(c: dict[str, Any]) -> bool:
        bb = c["bb"]
        if x < bb[0] or x > bb[2] or z < bb[1] or z > bb[3]:
            return False
        q = c["q"]
        nq = len(q)
        s = c["s"]
        for i in range(nq):
            a = q[i]
            b = q[(i + 1) % nq]
            if s * ((b[0] - a[0]) * (z - a[1]) - (b[1] - a[1]) * (x - a[0])) < 0:
                return False
        return True

    return any(inside(c) for c in r["ped"]) and not any(inside(c) for c in r["car"])


def _build_island():
    lines = [
        ((-1191.9, 2711.4), (-1172.4, 2633.8), 9.15),
        ((-1167.5, 2724.7), (-1139.7, 2671.6), 7.6),
        ((-1131.2, 2655.2), (-1166.2, 2635.7), 4.55),
        ((-1167.5, 2724.7), (-1191.9, 2711.4), 5.2),
    ]
    bx, bz = DUFFY_C
    planes = []
    for a, b, hw in lines:
        dx, dz = b[0] - a[0], b[1] - a[1]
        l = math.hypot(dx, dz)
        ux, uz = dx / l, dz / l
        sd0 = (bx - a[0]) * -uz + (bz - a[1]) * ux
        side = 1.0 if sd0 > 0 else -1.0
        planes.append((a[0], a[1], ux, uz, side, hw))
    return planes


_ISLAND = _build_island()


def tp_in_island(x: float, z: float) -> bool:
    if math.hypot(x - DUFFY_C[0], z - DUFFY_C[1]) >= 60.0:
        return False
    for ax, az, ux, uz, side, hw in _ISLAND:
        if side * ((x - ax) * -uz + (z - az) * ux) <= hw:
            return False
    return True


def tp_duffy_in(x: float, z: float) -> bool:
    return math.hypot(x - DUFFY_C[0], z - DUFFY_C[1]) < 32.0


def tp_tile_hit(ox: float, oz: float) -> bool:
    return tp28_enabled() and not (ox + 512.0 < BOX_X0 or ox > BOX_X1 or oz + 512.0 < BOX_Z0 or oz > BOX_Z1)


def tp_apply(tile: dict[str, Any], ox: float, oz: float, roads_w: Sequence[dict[str, Any]]) -> float:
    r = tp_regions(roads_w)
    if not r:
        return 0.0
    bx0, bz0, bx1, bz1 = r["bb"]
    S: dict[str, np.ndarray] = tile["S"]
    plaza: list[float] = []
    m2 = 0.0

    def fan(poly: list[list[float]], out: list[float]) -> None:
        p0 = poly[0]
        for k in range(1, len(poly) - 1):
            p1, p2 = poly[k], poly[k + 1]
            out.extend((p0[0] - ox, p0[1], p0[2] - oz, p1[0] - ox, p1[1], p1[2] - oz, p2[0] - ox, p2[1], p2[2] - oz))

    for name in ("asphalt", "gutter", "busred"):
        a = S.get(name)
        if a is None or a.size < 9:
            continue
        tris = a[: (a.size // 9) * 9].reshape(-1, 9)
        out: list[float] = []
        changed = False
        for row in tris:
            x0, y0, z0, x1, y1, z1, x2, y2, z2 = float(row[0]) + ox, float(row[1]), float(row[2]) + oz, float(row[3]) + ox, float(row[4]), float(row[5]) + oz, float(row[6]) + ox, float(row[7]), float(row[8]) + oz
            if max(x0, x1, x2) < bx0 or min(x0, x1, x2) > bx1 or max(z0, z1, z2) < bz0 or min(z0, z1, z2) > bz1:
                out.extend(row.tolist())
                continue
            sp = tp_split([[x0, y0, z0], [x1, y1, z1], [x2, y2, z2]], r)
            if not sp["plaza"]:
                out.extend(row.tolist())
                continue
            changed = True
            for poly in sp["road"]:
                fan(poly, out)
            for poly in sp["plaza"]:
                fan(poly, plaza)
                m2 += _poly_area(poly)
        if changed:
            S[name] = np.array(out, dtype="<f4")

    for name in ("paintW", "paintY", "paintG"):
        a = S.get(name)
        if a is None or a.size < 9:
            continue
        tris = a[: (a.size // 9) * 9].reshape(-1, 9)
        cx = (tris[:, 0] + tris[:, 3] + tris[:, 6]) / 3.0 + ox
        cz = (tris[:, 2] + tris[:, 5] + tris[:, 8]) / 3.0 + oz
        cand = np.flatnonzero((cx > bx0) & (cx < bx1) & (cz > bz0) & (cz < bz1))
        if cand.size:
            keep = np.ones(tris.shape[0], dtype=bool)
            for idx in cand.tolist():
                if tp_on_plaza(float(cx[idx]), float(cz[idx]), r):
                    keep[idx] = False
            if not keep.all():
                S[name] = tris[keep].reshape(-1).astype("<f4", copy=False)

    a = S.get("sidewalk")
    if a is not None and a.size >= 9:
        tris = a[: (a.size // 9) * 9].reshape(-1, 9)
        cx = (tris[:, 0] + tris[:, 3] + tris[:, 6]) / 3.0 + ox
        cz = (tris[:, 2] + tris[:, 5] + tris[:, 8]) / 3.0 + oz
        keep = np.ones(tris.shape[0], dtype=bool)
        for idx in np.flatnonzero((np.hypot(cx - DUFFY_C[0], cz - DUFFY_C[1]) < 60.0)).tolist():
            if tp_in_island(float(cx[idx]), float(cz[idx])):
                keep[idx] = False
                plaza.extend(tris[idx].tolist())
        if not keep.all():
            S["sidewalk"] = tris[keep].reshape(-1).astype("<f4", copy=False)

    for name in ("grass", "grassU"):
        a = S.get(name)
        if a is None or a.size < 9:
            continue
        tris = a[: (a.size // 9) * 9].reshape(-1, 9)
        cx = (tris[:, 0] + tris[:, 3] + tris[:, 6]) / 3.0 + ox
        cz = (tris[:, 2] + tris[:, 5] + tris[:, 8]) / 3.0 + oz
        hit = np.hypot(cx - DUFFY_C[0], cz - DUFFY_C[1]) < 32.0
        if hit.any():
            for idx in np.flatnonzero(hit).tolist():
                plaza.extend(tris[idx].tolist())
            S[name] = tris[~hit].reshape(-1).astype("<f4", copy=False)

    if not plaza:
        return 0.0
    S["plaza"] = np.array(plaza, dtype="<f4")
    return m2


def tp_promenades(roads: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    if not tp28_enabled():
        return []
    out: list[dict[str, Any]] = []
    tf31 = tf31_enabled()
    for r in roads:
        if not r.get("noTraffic") or r["level"] > 0 or len(r["pts"]) < 2 or "BROADWAY" not in (r.get("name") or ""):
            continue
        if not any(BOX_X0 < p[0] < BOX_X1 and BOX_Z0 < p[2] < BOX_Z1 for p in r["pts"]):
            continue
        half = r["width"] * 0.5 - (4.2 if (tf31 and r["width"] * 0.5 >= 5.5) else 2.6)
        for f in (-1.0, -1.0 / 3.0, 1.0 / 3.0, 1.0):
            out.append({"pts": r["pts"], "off": f * half})
    return out


def tp_seats() -> list[dict[str, Any]]:
    return []
