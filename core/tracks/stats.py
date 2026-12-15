"""Per-lens simulation & plausibility statistics (mirrors `core/tracks/stats.mjs`)."""
from __future__ import annotations

from typing import Any


def lens_stats_of(
    T: Any,
    peds: Any,
    cam: Any,
    radii: tuple[int, ...] | list[int] = (50, 100, 250),
    checks: bool = True,
) -> dict[str, Any]:
    cx = float(cam.position.x)
    cz = float(cam.position.z)
    o: dict[str, Any] = {
        "cars": {},
        "moving": {},
        "meanV": {},
        "parked": {},
        "walkers": {},
        "walking": {},
        "meanWalkV": {},
        "kinds": {},
    }
    last_r = radii[-1] if radii else 250
    for R in radii:
        n = mv = pk = w = ww = 0
        sv = sw = 0.0
        R2 = R * R
        for c in T.cars:
            q = c._pose
            if not q:
                continue
            if (q[0] - cx) ** 2 + (q[2] - cz) ** 2 > R2:
                continue
            n += 1
            if (c.v or 0.0) > 0.5:
                mv += 1
                sv += c.v
            if R == last_r:
                o["kinds"][c.kind] = o["kinds"].get(c.kind, 0) + 1
        precs = T.parkedRecs.values() if isinstance(T.parkedRecs, dict) else T.parkedRecs
        for recs in precs:
            for r in recs:
                if (r.x - cx) ** 2 + (r.z - cz) ** 2 <= R2:
                    pk += 1
        if peds is not None:
            M = peds.mesh.instance_matrix.array
            for p in peds.peds:
                px = p._x
                pz = p._z
                if px is None or pz is None:
                    k = p.idx * 16
                    px = float(M[k + 12])
                    pz = float(M[k + 14])
                if (px - cx) ** 2 + (pz - cz) ** 2 > R2:
                    continue
                w += 1
                v = (p.v or 0.0) * (p.vf if p.vf is not None else 1.0)
                if not p.seat and not ((p.stand or 0.0) > 0.0) and v > 0.3:
                    ww += 1
                    sw += v
        o["cars"][R] = n
        o["moving"][R] = mv
        o["meanV"][R] = round(sv / mv, 2) if mv else 0
        o["parked"][R] = pk
        o["walkers"][R] = w
        o["walking"][R] = ww
        o["meanWalkV"][R] = round(sw / ww, 2) if ww else 0
    if checks:
        ov = T.drawn_overlaps(0.1) if hasattr(T, "drawn_overlaps") else None
        off = T.off_road(False) if hasattr(T, "off_road") else None
        o["overlaps"] = len(ov) if ov else 0
        o["overlapsParked"] = sum(1 for s in ov if "(parked) x " in s and " (parked)" in s) if ov else 0
        o["offRoad"] = len(off) if off else 0
        if ov:
            o["overlapList"] = ov[:4]
        if off:
            o["offRoadList"] = [f"{r['kind']} {'; '.join(r['hits'])} @{r['dist']} m" for r in off[:4]]
    o["total"] = {"cars": len(T.cars), "walkers": len(peds.peds) if peds else 0}
    return o


lensStatsOf = lens_stats_of


def lens_stats(W: Any, *, radii: tuple[int, ...] | list[int] = (50, 100, 250), checks: bool = True) -> dict[str, Any]:
    return lens_stats_of(W.traffic, W.peds, W.camera, radii, checks)


lensStats = lens_stats
