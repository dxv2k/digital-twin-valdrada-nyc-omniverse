"""Headless simulation view of a 512 m tile: apply ground passes & provide surface/road/node/terrain queries."""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

from sim.city.areas import area_apply, area_tile_hit
from sim.city.bryant_park import bp_apply
from sim.city.central_park import cp_apply, cp_apply_p1, cp_tile_hit
from sim.city.ground_fix38 import gf38_apply, gf38_index, gf38_load
from sim.city.stations.sub_ent38 import st38_gap_fill
from sim.city.tsq_plaza import tp_apply, tp_tile_hit
from sim.shared.overlay import tile_content_key
from sim.world.height_authority import HA_P1, ha_apply_tile, ha_clamp_ground, ha_tile_ready
from sim.world.lotfix39 import lf39_apply, lf39_load
from sim.world.tiledata import parse_tile, roads_of


WALK_KINDS = ("sidewalk", "path", "brick", "plaza", "gravel")
ROAD_KINDS = ("gutter", "busred", "asphalt")
_SURF_CELL = 4.0
_INV_SURF_CELL = 0.25


def _roads_w(tile, ox: float, oz: float) -> list[dict]:
    rv = tile["S"].get("roadVerts")
    names = tile["header"].get("names") or []
    rv_list = rv.tolist() if rv is not None else []
    out: list[dict] = []
    for r in roads_of(tile):
        st = r["start"]
        pts = [[rv_list[(st + i) * 3] + ox, rv_list[(st + i) * 3 + 1], rv_list[(st + i) * 3 + 2] + oz] for i in range(r["len"])]
        ni = r["nameIdx"]
        r_dict = dict(r)
        r_dict["pts"] = pts
        r_dict["name"] = names[ni] if 0 <= ni < len(names) else ""
        out.append(r_dict)
    return out


def lay_tile(key: str, tile: dict, byte_length: int) -> None:
    lf39_d = lf39_load()
    gf38_i = gf38_index()
    has_ckey = bool((lf39_d and lf39_d.get("tiles", {}).get(key)) or (gf38_i and gf38_i.get("tiles", {}).get(key)))
    ckey = tile_content_key(tile) if has_ckey else None
    lf39_apply(key, tile, byte_length, lf39_d, ckey)
    ox, oz = float(tile["header"]["origin"][0]), float(tile["header"]["origin"][1])
    gf38_data = gf38_load(key, byte_length, ckey)

    if tp_tile_hit(ox, oz):
        tp_apply(tile, ox, oz, _roads_w(tile, ox, oz))
    bp_apply(tile, ox, oz)
    if cp_tile_hit(ox, oz):
        cp_apply(tile, ox, oz)
    if area_tile_hit(ox, oz):
        area_apply(tile, ox, oz)
    st38_gap_fill(tile)
    gf38_apply(tile, gf38_data)

    if HA_P1 and ha_tile_ready(math.floor(ox / 512.0), math.floor(oz / 512.0)):
        ha_apply_tile(tile, ox, oz)
        if cp_tile_hit(ox, oz):
            cp_apply_p1(tile, ox, oz)
        ha_clamp_ground(tile)


class _Sampler:
    def __init__(self, tile: dict, ox: float, oz: float):
        self.S = tile["S"]
        self.ox = ox
        self.oz = oz
        self._surf: dict[str, Optional[dict[int, list[tuple]]]] = {}
        self._walk_h = [(k, h) for k in WALK_KINDS if (h := self._surf_hash(k)) is not None]
        self._road_h = [(k, h) for k in ROAD_KINDS if (h := self._surf_hash(k)) is not None]
        self._grass_h: list[dict[int, list[tuple]]] = []
        for gk in ("grass", "grassU"):
            h = self._surf_hash(gk)
            if h is not None:
                self._grass_h.append(h)

        # Build unified per-4m-cell index so surface_y/surface_info/road_at do 1 dict lookup
        walk_by: dict[int, list[tuple[str, tuple]]] = {}
        grass_by: dict[int, list[tuple]] = {}
        road_by: dict[int, list[tuple[str, tuple]]] = {}
        all_ck: set[int] = set()
        for k, h in self._walk_h:
            for ck, tris in h.items():
                all_ck.add(ck)
                walk_by.setdefault(ck, []).append((k, tuple(tris)))
        for h in self._grass_h:
            for ck, tris in h.items():
                all_ck.add(ck)
                grass_by.setdefault(ck, []).append(tuple(tris))
        for k, h in self._road_h:
            for ck, tris in h.items():
                all_ck.add(ck)
                road_by.setdefault(ck, []).append((k, tuple(tris)))
        self._cells: dict[int, tuple[tuple, tuple, tuple]] = {
            ck: (
                tuple(walk_by.get(ck, ())),
                tuple(grass_by.get(ck, ())),
                tuple(road_by.get(ck, ())),
            )
            for ck in all_ck
        }
        self._road_cells: dict[int, tuple[tuple, ...]] = {
            ck: tuple(tris for _, tris in entries)
            for ck, entries in road_by.items()
        }

    def _surf_hash(self, name: str):
        if name in self._surf:
            return self._surf[name]
        a = self.S.get(name)
        if a is None or len(a) < 9:
            self._surf[name] = None
            return None
        ox, oz = self.ox, self.oz
        H: dict[int, list[tuple]] = {}
        n_tri = len(a) // 9
        inv_cell = _INV_SURF_CELL
        T = np.asarray(a[: n_tri * 9], dtype=np.float64).reshape(n_tri, 3, 3)
        x0 = T[:, 0, 0] + ox
        y0 = T[:, 0, 1]
        z0 = T[:, 0, 2] + oz
        x1 = T[:, 1, 0] + ox
        y1 = T[:, 1, 1]
        z1 = T[:, 1, 2] + oz
        x2 = T[:, 2, 0] + ox
        y2 = T[:, 2, 1]
        z2 = T[:, 2, 2] + oz
        d = (z1 - z2) * (x0 - x2) + (x2 - x1) * (z0 - z2)
        l12 = np.hypot(x1 - x2, z1 - z2)
        l20 = np.hypot(x2 - x0, z2 - z0)
        l01 = np.hypot(x0 - x1, z0 - z1)
        valid = (np.abs(d) >= 1e-9) & (l12 > 0.0) & (l20 > 0.0) & (l01 > 0.0)
        safe_d = np.where(valid, d, 1.0)
        inv_d = 1.0 / safe_d
        abs_d = np.abs(safe_d)
        a0 = (z1 - z2) * inv_d
        b0 = (x2 - x1) * inv_d
        a1 = (z2 - z0) * inv_d
        b1 = (x0 - x2) * inv_d
        c12 = abs_d / np.where(l12 > 0.0, l12, 1.0)
        c20 = abs_d / np.where(l20 > 0.0, l20, 1.0)
        c01 = abs_d / np.where(l01 > 0.0, l01, 1.0)
        y_lo = np.minimum(y0, np.minimum(y1, y2))
        y_hi = np.maximum(y0, np.maximum(y1, y2))
        i0 = np.floor(np.minimum(x0, np.minimum(x1, x2)) * inv_cell).astype(np.int32)
        i1 = np.floor(np.maximum(x0, np.maximum(x1, x2)) * inv_cell).astype(np.int32)
        j0 = np.floor(np.minimum(z0, np.minimum(z1, z2)) * inv_cell).astype(np.int32)
        j1 = np.floor(np.maximum(z0, np.maximum(z1, z2)) * inv_cell).astype(np.int32)

        ok = valid & ((i1 - i0) <= 64) & ((j1 - j0) <= 64)
        valid_t = np.nonzero(ok)[0].tolist()
        tris = list(zip(
            x2.tolist(), z2.tolist(), y0.tolist(), y1.tolist(), y2.tolist(),
            a0.tolist(), b0.tolist(), a1.tolist(), b1.tolist(),
            c12.tolist(), c20.tolist(), c01.tolist(),
            y_lo.tolist(), y_hi.tolist(),
        ))
        i0_l = i0.tolist()
        i1_l = i1.tolist()
        j0_l = j0.tolist()
        j1_l = j1.tolist()
        for t in valid_t:
            tri = tris[t]
            ti0, ti1, tj0, tj1 = i0_l[t], i1_l[t], j0_l[t], j1_l[t]
            if ti0 == ti1 and tj0 == tj1:
                ck = (ti0 + 32768) * 65536 + (tj0 + 32768)
                lst = H.get(ck)
                if lst is None:
                    H[ck] = [tri]
                else:
                    lst.append(tri)
            else:
                for j in range(tj0, tj1 + 1):
                    j_off = j + 32768
                    for i in range(ti0, ti1 + 1):
                        ck = (i + 32768) * 65536 + j_off
                        lst = H.get(ck)
                        if lst is None:
                            H[ck] = [tri]
                        else:
                            lst.append(tri)
        if not H:
            H = None  # type: ignore[assignment]
        self._surf[name] = H
        return H

    @staticmethod
    def _query_tris(lst: tuple | list[tuple], x: float, z: float, tol: float) -> Optional[float]:
        best_y: Optional[float] = None
        best_d = 1e9
        for tri in lst:
            x2, z2, y0, y1, y2, a0, b0, a1, b1, c12, c20, c01, y_lo, y_hi = tri
            dx = x - x2
            dz = z - z2
            l0 = a0 * dx + b0 * dz
            l1 = a1 * dx + b1 * dz
            l2 = 1.0 - l0 - l1
            if l0 >= 0.0 and l1 >= 0.0 and l2 >= 0.0:
                return l0 * y0 + l1 * y1 + l2 * y2
            out = 0.0
            if l0 < 0.0:
                o0 = -l0 * c12
                if o0 > out:
                    out = o0
            if l1 < 0.0:
                o1 = -l1 * c20
                if o1 > out:
                    out = o1
            if l2 < 0.0:
                o2 = -l2 * c01
                if o2 > out:
                    out = o2
            if out < best_d:
                best_d = out
                by = l0 * y0 + l1 * y1 + l2 * y2
                if by < y_lo:
                    by = y_lo
                elif by > y_hi:
                    by = y_hi
                best_y = by
        return best_y if best_d <= tol else None

    @staticmethod
    def _query_hash(H: dict[int, list[tuple]], x: float, z: float, tol: float) -> Optional[float]:
        lst = H.get((math.floor(x * _INV_SURF_CELL) + 32768) * 65536 + (math.floor(z * _INV_SURF_CELL) + 32768))
        if not lst:
            return None
        return _Sampler._query_tris(lst, x, z, tol)

    def _section_y0(self, name: str, x: float, z: float, tol: float) -> Optional[float]:
        H = self._surf_hash(name)
        return self._query_hash(H, x, z, tol) if H is not None else None

    def section_y(self, name: str, x: float, z: float, tol: float) -> Optional[float]:
        y = self._section_y0(name, x, z, tol)
        if y is None and name == "grass":
            return self._section_y0("grassU", x, z, tol)
        return y

    def surf_y(self, x: float, z: float, kinds, tol: float) -> Optional[float]:
        for k in kinds:
            y = self.section_y(k, x, z, tol)
            if y is not None:
                return y
        return None

    def pad_y_at(self, x: float, z: float, tol: float = 0.35) -> Optional[float]:
        ck = (math.floor(x * _INV_SURF_CELL) + 32768) * 65536 + (math.floor(z * _INV_SURF_CELL) + 32768)
        cell = self._cells.get(ck)
        if cell is None:
            return None
        walk_e, grass_e, road_e = cell
        qt = self._query_tris
        for _, tris in walk_e:
            y = qt(tris, x, z, tol)
            if y is not None:
                return y
        for tris in grass_e:
            g = qt(tris, x, z, tol)
            if g is not None:
                return g
        for _, tris in road_e:
            y = qt(tris, x, z, tol)
            if y is not None:
                return y
        return None

    def grass_over(self, x: float, z: float, y: float) -> Optional[float]:
        ck = (math.floor(x * _INV_SURF_CELL) + 32768) * 65536 + (math.floor(z * _INV_SURF_CELL) + 32768)
        cell = self._cells.get(ck)
        if cell is None:
            return None
        qt = self._query_tris
        for tris in cell[1]:
            g = qt(tris, x, z, 0.02)
            if g is not None and g > y + 0.01:
                return g
        return None

    def surface_y(self, x: float, z: float) -> Optional[float]:
        ck = (math.floor(x * _INV_SURF_CELL) + 32768) * 65536 + (math.floor(z * _INV_SURF_CELL) + 32768)
        cell = self._cells.get(ck)
        if cell is None:
            return None
        walk_e, grass_e, road_e = cell
        qt = self._query_tris
        y: Optional[float] = None
        for _, tris in walk_e:
            y = qt(tris, x, z, 0.45)
            if y is not None:
                break
        if y is None:
            for tris in grass_e:
                y = qt(tris, x, z, 0.45)
                if y is not None:
                    break
        if y is None:
            for _, tris in road_e:
                y = qt(tris, x, z, 0.45)
                if y is not None:
                    break
        if y is not None and grass_e:
            for tris in grass_e:
                g = qt(tris, x, z, 0.02)
                if g is not None and g > y + 0.01:
                    return g
        return y

    def surface_info(self, x: float, z: float, tol: float = 0.4) -> Optional[dict]:
        ck = (math.floor(x * _INV_SURF_CELL) + 32768) * 65536 + (math.floor(z * _INV_SURF_CELL) + 32768)
        cell = self._cells.get(ck)
        if cell is None:
            return None
        walk_e, grass_e, road_e = cell
        qt = self._query_tris
        for k, tris in walk_e:
            y = qt(tris, x, z, tol)
            if y is not None:
                if grass_e:
                    for gtris in grass_e:
                        g = qt(gtris, x, z, 0.02)
                        if g is not None and g > y + 0.01:
                            return {"kind": "grass", "y": g, "road": False}
                return {"kind": k, "y": y, "road": False}
        for gtris in grass_e:
            g = qt(gtris, x, z, tol)
            if g is not None:
                return {"kind": "grass", "y": g, "road": False}
        for k, tris in road_e:
            y = qt(tris, x, z, tol)
            if y is not None:
                return {"kind": k, "y": y, "road": True}
        return None

    def road_at(self, x: float, z: float, tol: float = 0.25) -> bool:
        entries = self._road_cells.get((math.floor(x * _INV_SURF_CELL) + 32768) * 65536 + (math.floor(z * _INV_SURF_CELL) + 32768))
        if entries is None:
            return False
        qt = self._query_tris
        for tris in entries:
            if qt(tris, x, z, tol) is not None:
                return True
        return False


def sampler(key: str, tile: dict, byte_length: int) -> dict:
    ox = float(tile["header"]["origin"][0])
    oz = float(tile["header"]["origin"][1])
    S_obj = _Sampler(tile, ox, oz)
    roads = _roads_w(tile, ox, oz)
    nodes = [{"x": x + ox, "z": z + oz, "signal": bool(sig)} for x, z, sig in (tile["header"].get("nodes") or [])]
    return {
        "key": key,
        "roads": roads,
        "nodes": nodes,
        "terrain": {"grid": tile["S"].get("terrain"), "res": tile["header"].get("res", 0), "ox": ox, "oz": oz},
        "surfaceY": S_obj.surface_y,
        "surfaceInfo": S_obj.surface_info,
        "roadAt": S_obj.road_at,
        "bytes": byte_length,
    }


def sim_tile(key: str, raw_bytes: bytes) -> dict:
    tile = parse_tile(raw_bytes)
    lay_tile(key, tile, len(raw_bytes))
    return sampler(key, tile, len(raw_bytes))
