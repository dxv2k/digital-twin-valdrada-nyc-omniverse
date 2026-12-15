"""City collision & raycast index against building prisms and OBB boxes (mirrors `sim/city/colliders.js`)."""
from __future__ import annotations

import math
from typing import Any, Sequence

CELL = 28


class CityColliders:
    def __init__(self) -> None:
        self.grid: dict[str, list[dict[str, Any]]] = {}
        self.by_tile: dict[str, list[dict[str, Any]]] = {}
        self.sigs: dict[str, set[str]] = {}
        self.barriers: dict[str, list[dict[str, Any]]] = {}
        self.barrier_by_tile: dict[str, list[dict[str, Any]]] = {}

    @staticmethod
    def _cell(x: float, z: float) -> int:
        return (math.floor(x / CELL) + 32768) * 65536 + (math.floor(z / CELL) + 32768)

    def add_barrier(self, tile_key: str, b: dict[str, Any]) -> None:
        rot_y = float(b.get("rotY", 0.0) or 0.0)
        c = math.cos(rot_y)
        s = math.sin(rot_y)
        hw, hd = float(b["hw"]), float(b["hd"])
        bx, bz = float(b["x"]), float(b["z"])
        r = math.hypot(hw, hd) + 0.5
        rec = {"x": bx, "z": bz, "ux": c, "uz": -s, "hw": hw, "hd": hd, "cells": None}
        self.barrier_by_tile.setdefault(tile_key, []).append(rec)
        c0x = math.floor((bx - r) / CELL)
        c1x = math.floor((bx + r) / CELL)
        c0z = math.floor((bz - r) / CELL)
        c1z = math.floor((bz + r) / CELL)
        barriers = self.barriers
        for cz in range(c0z, c1z + 1):
            z_off = cz + 32768
            for cx in range(c0x, c1x + 1):
                k = (cx + 32768) * 65536 + z_off
                lst = barriers.get(k)
                if lst is None:
                    barriers[k] = [rec]
                else:
                    lst.append(rec)
        rec["cells"] = (c0x, c0z, c1x, c1z)

    def barrier_at(self, x: float, z: float, r: float) -> bool:
        g = self.barriers.get(self._cell(x, z))
        if not g:
            return False
        for b in g:
            dx = x - b["x"]
            dz = z - b["z"]
            a = dx * b["ux"] + dz * b["uz"]
            bb = -dx * b["uz"] + dz * b["ux"]
            if math.hypot(max(abs(a) - b["hw"], 0.0), max(abs(bb) - b["hd"], 0.0)) < r:
                return True
        return False

    def add_prism(self, tile_key: str, prism: dict[str, Any]) -> None:
        pts = prism["pts"]
        if not isinstance(pts, tuple):
            pts = tuple(float(v) for v in pts)
            prism["pts"] = pts
        sig = (
            f"{round(prism['minX'] * 100)},{round(prism['minZ'] * 100)},"
            f"{round(prism['maxX'] * 100)},{round(prism['maxZ'] * 100)},"
            f"{round(prism['y0'] * 100)},{round(prism['y1'] * 100)},"
            f"{len(pts)},{round(pts[0] * 100)},{round(pts[1] * 100)},{1 if prism.get('deck') else 0}"
        )
        sigs = self.sigs.setdefault(tile_key, set())
        if sig in sigs:
            return
        sigs.add(sig)
        self.by_tile.setdefault(tile_key, []).append(prism)
        c0x = math.floor(prism["minX"] / CELL)
        c1x = math.floor(prism["maxX"] / CELL)
        c0z = math.floor(prism["minZ"] / CELL)
        c1z = math.floor(prism["maxZ"] / CELL)
        grid = self.grid
        for cz in range(c0z, c1z + 1):
            z_off = cz + 32768
            for cx in range(c0x, c1x + 1):
                k = (cx + 32768) * 65536 + z_off
                lst = grid.get(k)
                if lst is None:
                    grid[k] = [prism]
                else:
                    lst.append(prism)
        prism["cells"] = (c0x, c0z, c1x, c1z)

    def add_box(self, tile_key: str, box: dict[str, Any]) -> None:
        rot_y = float(box.get("rotY", 0.0) or 0.0)
        c, s = math.cos(rot_y), math.sin(rot_y)
        hw, hh, hd = float(box["hw"]), float(box["hh"]), float(box["hd"])
        bx, by, bz = float(box["x"]), float(box["y"]), float(box["z"])
        pts: list[float] = []
        min_x = min_z = 1e9
        max_x = max_z = -1e9
        for lx, lz in ((-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd)):
            px = bx + lx * c - lz * s
            pz = bz + lx * s + lz * c
            pts.extend((px, pz))
            if px < min_x: min_x = px
            if px > max_x: max_x = px
            if pz < min_z: min_z = pz
            if pz > max_z: max_z = pz
        self.add_prism(
            tile_key,
            {
                "pts": pts,
                "minX": min_x,
                "minZ": min_z,
                "maxX": max_x,
                "maxZ": max_z,
                "y0": by - hh,
                "y1": by + hh,
                "deck": box.get("deck"),
            },
        )

    def remove_tile(self, tile_key: str) -> None:
        grid = self.grid
        for prism in self.by_tile.pop(tile_key, ()):
            c0x, c0z, c1x, c1z = prism["cells"]
            for cz in range(c0z, c1z + 1):
                z_off = cz + 32768
                for cx in range(c0x, c1x + 1):
                    k = (cx + 32768) * 65536 + z_off
                    g = grid.get(k)
                    if g is not None:
                        try:
                            g.remove(prism)
                        except ValueError:
                            pass
                        if not g:
                            del grid[k]
        self.sigs.pop(tile_key, None)
        bar = self.barrier_by_tile.pop(tile_key, None)
        if bar:
            barriers = self.barriers
            for b in bar:
                c0x, c0z, c1x, c1z = b["cells"]
                for cz in range(c0z, c1z + 1):
                    z_off = cz + 32768
                    for cx in range(c0x, c1x + 1):
                        k = (cx + 32768) * 65536 + z_off
                        g = barriers.get(k)
                        if g is not None:
                            try:
                                g.remove(b)
                            except ValueError:
                                pass
                            if not g:
                                del barriers[k]

    @staticmethod
    def _point_in_2d(x: float, z: float, pts: Sequence[float]) -> bool:
        inside = False
        m = len(pts)
        xj = pts[m - 2]
        zj = pts[m - 1]
        for idx in range(0, m, 2):
            xi = pts[idx]
            zi = pts[idx + 1]
            if (zi > z) != (zj > z) and x < ((xj - xi) * (z - zi)) / (zj - zi) + xi:
                inside = not inside
            xj, zj = xi, zi
        return inside

    def raycast(self, o: Any, d: Any, max_dist: float = 130.0) -> dict[str, Any] | None:
        best: dict[str, Any] | None = None
        step = CELL * 0.9
        visited: set[int] = set()
        t = 0.0
        grid = self.grid
        while t <= max_dist + step:
            tt = min(t, max_dist)
            cx = math.floor((o.x + d.x * tt) / CELL)
            cz = math.floor((o.z + d.z * tt) / CELL)
            for dz in (-1, 0, 1):
                z_off = cz + dz + 32768
                for dx in (-1, 0, 1):
                    k = (cx + dx + 32768) * 65536 + z_off
                    if k in visited:
                        continue
                    visited.add(k)
                    g = grid.get(k)
                    if not g:
                        continue
                    for p in g:
                        hit = self._ray_prism(o, d, p, max_dist)
                        if hit is not None and (best is None or hit["dist"] < best["dist"]):
                            best = hit
            if best is not None and best["dist"] < t - step:
                break
            t += step
        return best

    def _ray_prism(self, o: Any, d: Any, p: dict[str, Any], max_dist: float) -> dict[str, Any] | None:
        best: dict[str, Any] | None = None
        pts = p["pts"]
        n = len(pts) // 2
        for i in range(n):
            x1, z1 = pts[i * 2], pts[i * 2 + 1]
            ni = (i + 1) % n
            x2, z2 = pts[ni * 2], pts[ni * 2 + 1]
            ex, ez = x2 - x1, z2 - z1
            denom = d.x * ez - d.z * ex
            if abs(denom) < 1e-9:
                continue
            t = ((x1 - o.x) * ez - (z1 - o.z) * ex) / denom
            if t < 0.3 or t > max_dist:
                continue
            hx, hz = o.x + d.x * t, o.z + d.z * t
            s = (hx - x1) / ex if abs(ex) > abs(ez) else (hz - z1) / ez
            if s < 0.0 or s > 1.0:
                continue
            hy = o.y + d.y * t
            if hy < p["y0"] or hy > p["y1"]:
                continue
            nx, nz = ez, -ex
            l = math.hypot(nx, nz) or 1.0
            nx /= l
            nz /= l
            if nx * d.x + nz * d.z > 0.0:
                nx = -nx
                nz = -nz
            if best is None or t < best["dist"]:
                best = {"dist": t, "point": {"x": hx, "y": hy, "z": hz}, "normal": {"x": nx, "y": 0.0, "z": nz}, "prism": p}
        if d.y < -1e-6 and o.y > p["y1"]:
            t = (p["y1"] - o.y) / d.y
            if 0.3 < t < max_dist:
                hx, hz = o.x + d.x * t, o.z + d.z * t
                if p["minX"] <= hx <= p["maxX"] and p["minZ"] <= hz <= p["maxZ"] and self._point_in_2d(hx, hz, pts):
                    if best is None or t < best["dist"]:
                        best = {"dist": t, "point": {"x": hx, "y": p["y1"], "z": hz}, "normal": {"x": 0.0, "y": 1.0, "z": 0.0}, "prism": p, "roof": True}
        return best

    def resolve(self, pos: Any, r: float, h: float) -> dict[str, Any]:
        res: dict[str, Any] = {"pushX": 0.0, "pushZ": 0.0, "ground": None, "wall": False}
        cx = math.floor(pos.x / CELL)
        cz = math.floor(pos.z / CELL)
        grid = self.grid
        for dz in (-1, 0, 1):
            z_off = cz + dz + 32768
            for dx in (-1, 0, 1):
                g = grid.get((cx + dx + 32768) * 65536 + z_off)
                if not g:
                    continue
                for p in g:
                    if pos.x < p["minX"] - r or pos.x > p["maxX"] + r or pos.z < p["minZ"] - r or pos.z > p["maxZ"] + r:
                        continue
                    feet, head = pos.y, pos.y + h
                    if feet > p["y1"] + 0.01 or head < p["y0"]:
                        if p["y1"] - 2.4 <= feet <= p["y1"] + 2.6 and self._point_in_2d(pos.x, pos.z, p["pts"]):
                            if res["ground"] is None or p["y1"] > res["ground"]:
                                res["ground"] = p["y1"]
                        continue
                    pts = p["pts"]
                    inside = self._point_in_2d(pos.x, pos.z, pts)
                    bd = 1e9
                    bnx = bnz = 0.0
                    n = len(pts) // 2
                    for i in range(n):
                        x1, z1 = pts[i * 2], pts[i * 2 + 1]
                        ni = (i + 1) % n
                        x2, z2 = pts[ni * 2], pts[ni * 2 + 1]
                        ex, ez = x2 - x1, z2 - z1
                        l2 = ex * ex + ez * ez or 1e-9
                        t = max(0.0, min(1.0, ((pos.x - x1) * ex + (pos.z - z1) * ez) / l2))
                        px, pz = x1 + ex * t, z1 + ez * t
                        ddx, ddz = pos.x - px, pos.z - pz
                        dd = math.hypot(ddx, ddz)
                        if dd < bd:
                            bd = dd
                            if dd > 1e-6:
                                bnx, bnz = ddx / dd, ddz / dd
                            else:
                                l = math.sqrt(l2)
                                bnx, bnz = ez / l, -ex / l
                    if inside:
                        if feet > p["y1"] - 2.5:
                            if res["ground"] is None or p["y1"] > res["ground"]:
                                res["ground"] = p["y1"]
                            continue
                        res["pushX"] += bnx * (bd + r + 0.02)
                        res["pushZ"] += bnz * (bd + r + 0.02)
                        res["wall"] = True
                    elif bd < r:
                        res["pushX"] += bnx * (r - bd + 0.01)
                        res["pushZ"] += bnz * (r - bd + 0.01)
                        res["wall"] = True
        return res


COLLIDERS = CityColliders()
