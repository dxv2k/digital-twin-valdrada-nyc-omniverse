"""Placement guard for trees & street furniture against buildings, roads, and CP drives."""

from __future__ import annotations

import math
import os

from core.env.runtime import get_query
from sim.city.cp_drives import CPD_BAND, CPD_ON, cp_drive_near
from sim.shared.geo import FURN
from sim.world.tiledata import buildings_of, roads_of


PG_ON = not (get_query("placeGuard") == "0" or os.environ.get("PLACE_GUARD") == "0")

PG_ROAD_KINDS = {
    FURN.TREE, FURN.LAMP_COBRA, FURN.LAMP_CROOK, FURN.HYDRANT,
    FURN.SIGNAL_MAST, FURN.SIGNAL_PED, FURN.STREET_SIGN, FURN.LITTER,
    FURN.MAILBOX, FURN.BUS_SHELTER, FURN.LINKNYC, FURN.NEWSSTAND,
    FURN.BENCH, FURN.BIKE_RACK, FURN.PHONE, FURN.PLANTER,
    FURN.CROSSING_BEACON, FURN.PARKING_METER,
}
_TREE_FACADE = 2.0
_C = 16.0
_PG_R = {
    FURN.BENCH: 0.9,
    FURN.BUS_SHELTER: 1.5,
    FURN.NEWSSTAND: 1.2,
    FURN.LAMP_COBRA: 0.25,
    FURN.LAMP_CROOK: 0.25,
    FURN.LITTER: 0.35,
    FURN.PLANTER: 0.6,
}
_CP_BOX = (-1100.0, -2000.0, 1700.0, 1800.0)


def pg_drive_hit(x: float, z: float, k: int) -> bool:
    if not PG_ON or not CPD_ON:
        return False
    q = cp_drive_near(x, z)
    if not q or q["end"]:
        return bool(q and q["d"] < q["half"] + _PG_R.get(k, 0.3))
    return q["d"] < (q["e0"] + 0.6 if k == FURN.TREE else q["e0"] + CPD_BAND)


class _PlaceGuard:
    def __init__(self, tile, ox: float, oz: float):
        B = []
        R = []
        X = []
        HB: dict[int, list[int]] = {}
        HR: dict[int, list[int]] = {}
        HX: dict[int, list[int]] = {}
        HL: dict[int, list[int]] = {}
        RL = []

        def put(M: dict[int, list[int]], x0: float, z0: float, x1: float, z1: float, v: int) -> None:
            for i in range(math.floor(x0 / _C), math.floor(x1 / _C) + 1):
                for j in range(math.floor(z0 / _C), math.floor(z1 / _C) + 1):
                    M.setdefault(i * 100003 + j, []).append(v)

        S_dict = tile.get("S") or {}
        XZ = S_dict.get("bldgXZ")
        if XZ is not None:
            xz_list = XZ.tolist()
            for b in buildings_of(tile):
                ring = []
                x0 = z0 = 1e9
                x1 = z1 = -1e9
                st = b["start"]
                for i in range(b["len"]):
                    x = xz_list[(st + i) * 2] + ox
                    z = xz_list[(st + i) * 2 + 1] + oz
                    ring.append((x, z))
                    if x < x0:
                        x0 = x
                    if x > x1:
                        x1 = x
                    if z < z0:
                        z0 = z
                    if z > z1:
                        z1 = z
                if len(ring) < 3:
                    continue
                put(HB, x0 - _TREE_FACADE, z0 - _TREE_FACADE, x1 + _TREE_FACADE, z1 + _TREE_FACADE, len(B))
                B.append(ring)

        for nm in ("asphalt", "busred", "gutter", "sidewalk", "plaza", "brick", "path", "grass", "grassU"):
            A = S_dict.get(nm)
            if A is None or len(A) < 9:
                continue
            road = nm in ("asphalt", "busred", "gutter")
            M = HR if road else HX
            L = R if road else X
            a_list = A.tolist()
            for i in range(0, len(a_list) - 8, 9):
                if a_list[i + 1] > 4.2 or a_list[i + 4] > 4.2 or a_list[i + 7] > 4.2:
                    continue
                ax, az = a_list[i] + ox, a_list[i + 2] + oz
                bx, bz = a_list[i + 3] + ox, a_list[i + 5] + oz
                cx, cz = a_list[i + 6] + ox, a_list[i + 8] + oz
                d = (bz - cz) * (ax - cx) + (cx - bx) * (az - cz)
                if abs(d) < 1e-6:
                    continue
                put(M, min(ax, bx, cx), min(az, bz, cz), max(ax, bx, cx), max(az, bz, cz), len(L))
                L.append((ax, az, bx, bz, cx, cz, d))

        RV = S_dict.get("roadVerts")
        if RV is not None:
            rv_list = RV.tolist()
            for r in roads_of(tile):
                if r["noTraffic"] or r["level"] > 0 or not (r["width"] > 1.0):
                    continue
                h = r["width"] * 0.5
                st = r["start"]
                for q in range(r["len"] - 1):
                    i = (st + q) * 3
                    ax, az = rv_list[i] + ox, rv_list[i + 2] + oz
                    bx, bz = rv_list[i + 3] + ox, rv_list[i + 5] + oz
                    put(HL, min(ax, bx) - h, min(az, bz) - h, max(ax, bx) + h, max(az, bz) + h, len(RL))
                    RL.append((ax, az, bx, bz, h))

        self.B = B
        self.R = R
        self.X = X
        self.HB = HB
        self.HR = HR
        self.HX = HX
        self.HL = HL
        self.RL = RL

    @staticmethod
    def _in_tri(q, x: float, z: float) -> bool:
        ax, az, bx, bz, cx, cz, d = q
        w0 = ((bz - cz) * (x - cx) + (cx - bx) * (z - cz)) / d
        w1 = ((cz - az) * (x - cx) + (ax - cx) * (z - cz)) / d
        return w0 >= 0.0 and w1 >= 0.0 and w0 + w1 <= 1.0

    def _in_row(self, x: float, z: float, l) -> bool:
        if not l:
            return False
        for s in l:
            ax, az, bx, bz, h = self.RL[s]
            dx = bx - ax
            dz = bz - az
            L2 = dx * dx + dz * dz or 1e-9
            t = max(0.0, min(1.0, ((x - ax) * dx + (z - az) * dz) / L2))
            if math.hypot(ax + dx * t - x, az + dz * t - z) < h:
                return True
        return False

    @staticmethod
    def _in_ring(P, x: float, z: float) -> bool:
        c = False
        n = len(P)
        j = n - 1
        for i in range(n):
            xi, zi = P[i]
            xj, zj = P[j]
            if (zi > z) != (zj > z) and x < ((xj - xi) * (z - zi)) / (zj - zi) + xi:
                c = not c
            j = i
        return c

    @staticmethod
    def _ring_dist(P, x: float, z: float) -> float:
        d = float("inf")
        n = len(P)
        j = n - 1
        for i in range(n):
            ax, az = P[j]
            bx, bz = P[i]
            dx = bx - ax
            dz = bz - az
            L2 = dx * dx + dz * dz or 1e-9
            t = max(0.0, min(1.0, ((x - ax) * dx + (z - az) * dz) / L2))
            dd = math.hypot(ax + dx * t - x, az + dz * t - z)
            if dd < d:
                d = dd
            j = i
        return d

    def why(self, x: float, z: float, k: int):
        if not PG_ON or k not in PG_ROAD_KINDS:
            return None
        key = math.floor(x / _C) * 100003 + math.floor(z / _C)
        lb = self.HB.get(key)
        tree_k = FURN.TREE
        if lb:
            for b in lb:
                P = self.B[b]
                if self._in_ring(P, x, z) or (k == tree_k and self._ring_dist(P, x, z) < _TREE_FACADE):
                    return "bldg"
        rr = _PG_R.get(k, 0.0)
        if rr:
            for u, w in ((rr, 0.0), (-rr, 0.0), (0.0, rr), (0.0, -rr)):
                xx, zz = x + u, z + w
                k2 = math.floor(xx / _C) * 100003 + math.floor(zz / _C)
                l2 = self.HR.get(k2)
                if l2 and any(self._in_tri(self.R[q], xx, zz) for q in l2):
                    lx = self.HX.get(k2)
                    if not (lx and any(self._in_tri(self.X[q], xx, zz) for q in lx)) and self._in_row(xx, zz, self.HL.get(k2)):
                        return "road"
        lr = self.HR.get(key)
        if lr and any(self._in_tri(self.R[q], x, z) for q in lr):
            lx = self.HX.get(key)
            if not (lx and any(self._in_tri(self.X[q], x, z) for q in lx)) and self._in_row(x, z, self.HL.get(key)):
                return "road"
        if CPD_ON and _CP_BOX[0] < x < _CP_BOX[2] and _CP_BOX[1] < z < _CP_BOX[3] and pg_drive_hit(x, z, k):
            return "drive"
        return None


def place_guard(tile, ox: float, oz: float):
    pg = tile.get("__pg")
    if pg is None:
        pg = _PlaceGuard(tile, ox, oz)
        tile["__pg"] = pg
    return pg
