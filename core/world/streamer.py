"""Headless streamer: manages 512 m tiles around camera/focus and provides spatial ground queries."""

from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from core.env.runtime import PUBLIC, tiles_dir_default
from core.world.sim_tile import sim_tile
from sim.city.colliders import COLLIDERS
from sim.shared.geo import TILE, TILE_EDGE, tile_ask
from sim.world.tiledata import buildings_of, parse_tile


NEAR_R = 1000.0
UNLOAD_R = NEAR_R + 320.0
TILES_DIR = os.path.abspath(os.environ["VALDRADA_TILES"]) if os.environ.get("VALDRADA_TILES") else str(tiles_dir_default())


class HeadlessStreamer:
    def __init__(
        self,
        tiles_dir: Optional[str] = None,
        near_r: float = NEAR_R,
        unload_r: float = UNLOAD_R,
        colliders: bool = True,
        obstacles_dir: Optional[str] = None,
    ):
        self.dir = str(tiles_dir or TILES_DIR)
        self.near_r = float(near_r)
        self.unload_r = float(unload_r)
        self.with_colliders = bool(colliders)

        with open(os.path.join(self.dir, "manifest.json"), "r", encoding="utf-8") as f:
            self.manifest = json.load(f)
        with open(os.path.join(self.dir, "bridges.json"), "r", encoding="utf-8") as f:
            self.bridges = json.load(f)

        self.bridge_roads: list[dict] = []
        for br in self.bridges:
            deck = br.get("deck")
            if not deck or len(deck) < 2 or br.get("foot"):
                continue
            W = min(38.0, float(br["width"]))
            self.bridge_roads.append({
                "pts": [list(p) for p in deck],
                "width": W,
                "lanes": max(2, round(W / 3.6)),
                "speed": 40,
                "oneway": 0,
                "rclass": 3,
                "name": br.get("name", ""),
                "level": 1,
            })

        self.tiles: dict[str, dict] = {}
        self.listeners: dict[str, list[Callable]] = {"add": [], "remove": []}
        self.terrains: dict[str, dict] = {}
        self.surfaces: dict[str, Callable] = {}
        self.surf_infos: dict[str, Callable] = {}
        self.road_ats: dict[str, Callable] = {}
        self._terr_int: dict[int, dict] = {}
        self._surf_int: dict[int, Callable] = {}
        self._info_int: dict[int, Callable] = {}
        self._road_int: dict[int, Callable] = {}
        self.ctx: dict = {}

        self.obstacles_dir = None
        if obstacles_dir and os.path.isdir(obstacles_dir):
            foot_files = sorted(f for f in os.listdir(obstacles_dir) if f.startswith("foot") and f.endswith(".json"))
            if foot_files:
                self.obstacles_dir = obstacles_dir
                F: dict = {}
                for ff in foot_files:
                    with open(os.path.join(obstacles_dir, ff), "r", encoding="utf-8") as f:
                        F.update(json.load(f))
                self.obs_foot = {
                    name: {
                        "token": {"obstaclePool": name},
                        "boxes": [{"x0": b[0], "x1": b[1], "z0": b[2], "z1": b[3], "y0": b[4], "y1": b[5]} for b in boxes],
                    }
                    for name, boxes in F.items()
                }
                self.ctx["instancer"] = {"pools": {}}
                self.obs_slots: dict[str, list] = {}

        self.hold: Optional[str] = None
        self.px: Optional[float] = None
        self.pz: Optional[float] = None
        self.stats = {"near": 0, "loaded": 0, "unloaded": 0, "loadMs": 0.0, "bytes": 0}
        if self.obstacles_dir:
            self.stats["obstacles"] = 0

    def on_tile(self, add: Callable, remove: Callable) -> None:
        self.listeners["add"].append(add)
        self.listeners["remove"].append(remove)
        for key, t in self.tiles.items():
            if t["state"] == "ready" and t["data"] is not None:
                add(key, t["data"])

    @staticmethod
    def _key(x: float, z: float) -> str:
        return f"{math.floor(x / TILE)}_{math.floor(z / TILE)}"

    def surface_at(self, x: float, z: float) -> Optional[float]:
        ix = math.floor(x / TILE)
        iz = math.floor(z / TILE)
        m = self._surf_int
        fn = m.get((ix + 32768) * 65536 + (iz + 32768))
        own = fn(x, z) if fn is not None else None
        if own is not None and own is not False:
            return own
        fx = x - ix * TILE
        fz = z - iz * TILE
        dx = -1 if fx < TILE_EDGE else (1 if fx > TILE - TILE_EDGE else 0)
        dz = -1 if fz < TILE_EDGE else (1 if fz > TILE - TILE_EDGE else 0)
        if not dx and not dz:
            return own
        offsets = ((dx, 0), (0, dz), (dx, dz)) if (dx and dz) else ((dx, dz),)
        for a, b in offsets:
            g = m.get((ix + a + 32768) * 65536 + (iz + b + 32768))
            if g is not None:
                t = g(x, z)
                if t is not None and t is not False:
                    return t
        return own

    def surface_info_at(self, x: float, z: float, tol: Optional[float] = None) -> Optional[dict]:
        ix = math.floor(x / TILE)
        iz = math.floor(z / TILE)
        m = self._info_int
        fn = m.get((ix + 32768) * 65536 + (iz + 32768))
        if tol is None:
            own = fn(x, z) if fn is not None else None
        else:
            own = fn(x, z, tol) if fn is not None else None
        if own is not None and own is not False:
            return own
        fx = x - ix * TILE
        fz = z - iz * TILE
        dx = -1 if fx < TILE_EDGE else (1 if fx > TILE - TILE_EDGE else 0)
        dz = -1 if fz < TILE_EDGE else (1 if fz > TILE - TILE_EDGE else 0)
        if not dx and not dz:
            return own
        offsets = ((dx, 0), (0, dz), (dx, dz)) if (dx and dz) else ((dx, dz),)
        for a, b in offsets:
            g = m.get((ix + a + 32768) * 65536 + (iz + b + 32768))
            if g is not None:
                t = g(x, z) if tol is None else g(x, z, tol)
                if t is not None and t is not False:
                    return t
        return own

    def road_at(self, x: float, z: float, tol: Optional[float] = None) -> bool:
        ix = math.floor(x / TILE)
        iz = math.floor(z / TILE)
        m = self._road_int
        fn = m.get((ix + 32768) * 65536 + (iz + 32768))
        if tol is None:
            own = fn(x, z) if fn is not None else None
        else:
            own = fn(x, z, tol) if fn is not None else None
        if own is not None and own is not False:
            return bool(own)
        fx = x - ix * TILE
        fz = z - iz * TILE
        dx = -1 if fx < TILE_EDGE else (1 if fx > TILE - TILE_EDGE else 0)
        dz = -1 if fz < TILE_EDGE else (1 if fz > TILE - TILE_EDGE else 0)
        if not dx and not dz:
            return bool(own)
        offsets = ((dx, 0), (0, dz), (dx, dz)) if (dx and dz) else ((dx, dz),)
        for a, b in offsets:
            g = m.get((ix + a + 32768) * 65536 + (iz + b + 32768))
            if g is not None:
                t = g(x, z) if tol is None else g(x, z, tol)
                if t is not None and t is not False:
                    return bool(t)
        return bool(own)

    def terrain_at(self, x: float, z: float) -> Optional[float]:
        t = self._terr_int.get((math.floor(x / TILE) + 32768) * 65536 + (math.floor(z / TILE) + 32768))
        if not t or t.get("grid") is None:
            return None
        grid = t["grid"]
        res = int(t["res"])
        ox = float(t["ox"])
        oz = float(t["oz"])
        n = res + 1
        fx = min(res - 0.001, max(0.0, ((x - ox) / TILE) * res))
        fz = min(res - 0.001, max(0.0, ((z - oz) / TILE) * res))
        i = math.floor(fx)
        j = math.floor(fz)
        u = fx - i
        v = fz - j
        y00 = float(grid[j * n + i])
        y10 = float(grid[j * n + i + 1])
        y01 = float(grid[(j + 1) * n + i])
        y11 = float(grid[(j + 1) * n + i + 1])
        return y00 + u * (y10 - y00) + v * (y11 - y10) if u >= v else y00 + v * (y01 - y00) + u * (y11 - y01)

    def wanted(self, px: float, pz: float) -> list[tuple[str, float]]:
        R = self.near_r
        t0x = math.floor((px - R) / TILE)
        t1x = math.floor((px + R) / TILE)
        t0z = math.floor((pz - R) / TILE)
        t1z = math.floor((pz + R) / TILE)
        out: list[tuple[str, float]] = []
        mtiles = self.manifest["tiles"]
        for tz in range(t0z, t1z + 1):
            for tx in range(t0x, t1x + 1):
                d = math.hypot(tx * TILE + TILE * 0.5 - px, tz * TILE + TILE * 0.5 - pz)
                if d > R + TILE * 0.7:
                    continue
                key = f"{tx}_{tz}"
                if key in mtiles:
                    out.append((key, d))
        out.sort(key=lambda item: (item[1], item[0]))
        return out

    def update(self, px: float, pz: float) -> list[str]:
        self.px = px
        self.pz = pz
        frz = self.hold == "freeze"
        keep = frz or self.hold == "grow"
        added: list[str] = []
        if not frz:
            for key, _ in self.wanted(px, pz):
                if key in self.tiles:
                    continue
                self._load(key)
                added.append(key)
        if not keep:
            for key in list(self.tiles.keys()):
                t = self.tiles[key]
                tx_s, tz_s = key.split("_")
                tx, tz = int(tx_s), int(tz_s)
                if math.hypot(tx * TILE + TILE * 0.5 - px, tz * TILE + TILE * 0.5 - pz) > self.unload_r + TILE * 0.7 and t["state"] == "ready":
                    self._unload(key)
        self.stats["near"] = len(self.tiles)
        return added

    def _load(self, key: str) -> None:
        t0 = time.perf_counter()
        rel_f = self.manifest["tiles"][key]["f"]
        path = os.path.join(self.dir, rel_f)
        with open(path, "rb") as f:
            raw = f.read()
        data = sim_tile(key, raw)
        if self.with_colliders:
            self._add_colliders(key, raw)
        if self.obstacles_dir:
            self._add_obstacles(key)
        self.tiles[key] = {"state": "ready", "data": data}
        self.terrains[key] = data["terrain"]
        self.surfaces[key] = data["surfaceY"]
        self.surf_infos[key] = data["surfaceInfo"]
        self.road_ats[key] = data["roadAt"]
        tx_s, tz_s = key.split("_")
        ik = (int(tx_s) + 32768) * 65536 + (int(tz_s) + 32768)
        self._terr_int[ik] = data["terrain"]
        self._surf_int[ik] = data["surfaceY"]
        self._info_int[ik] = data["surfaceInfo"]
        self._road_int[ik] = data["roadAt"]
        for fn in self.listeners["add"]:
            fn(key, data)
        self.stats["loaded"] += 1
        self.stats["bytes"] += len(raw)
        self.stats["loadMs"] += (time.perf_counter() - t0) * 1000.0

    def _add_colliders(self, key: str, raw: bytes) -> None:
        tile = parse_tile(raw)
        S_dict = tile["S"]
        if S_dict.get("bldg") is None or S_dict.get("bldgXZ") is None:
            return
        ox = float(tile["header"]["origin"][0])
        oz = float(tile["header"]["origin"][1])
        XZ = S_dict["bldgXZ"].tolist()
        for b in buildings_of(tile):
            if b["len"] < 3:
                continue
            pts_l: list[float] = []
            min_x = min_z = 1e9
            max_x = max_z = -1e9
            st = b["start"]
            for i in range(b["len"]):
                x = float(XZ[(st + i) * 2]) + ox
                z = float(XZ[(st + i) * 2 + 1]) + oz
                pts_l.append(x)
                pts_l.append(z)
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if z < min_z:
                    min_z = z
                if z > max_z:
                    max_z = z
            COLLIDERS.add_prism(key, {
                "pts": tuple(pts_l),
                "minX": min_x,
                "minZ": min_z,
                "maxX": max_x,
                "maxZ": max_z,
                "y0": b["baseY"] - 2.0,
                "y1": b["baseY"] + b["height"],
            })

    def _add_obstacles(self, key: str) -> None:
        f = os.path.join(self.obstacles_dir, f"t_{key}.json")
        if not os.path.exists(f):
            return
        with open(f, "r", encoding="utf-8") as fh:
            D = json.load(fh)
        slots = []
        pools = self.ctx["instancer"]["pools"]
        for name, lst in (D.get("pools") or {}).items():
            F = self.obs_foot.get(name)
            if not F:
                continue
            p = pools.get(name)
            if p is None:
                p = {"name": name, "top": 0, "alive": [], "mats": [], "geo": F["token"], "ver": 0}
                pools[name] = p
            for m in lst:
                s = p["top"]
                p["top"] += 1
                p["mats"].extend(m[:16])
                p["alive"].append(1)
                slots.append((p, s))
            p["ver"] += 1
            self.stats["obstacles"] += len(lst)
        self.obs_slots[key] = slots

    def _unload(self, key: str) -> None:
        if self.obstacles_dir and key in self.obs_slots:
            for p, s in self.obs_slots.pop(key):
                p["alive"][s] = 0
                p["ver"] += 1
        t = self.tiles.pop(key, None)
        if t:
            for fn in self.listeners["remove"]:
                fn(key, t["data"])
        COLLIDERS.remove_tile(key)
        self.terrains.pop(key, None)
        self.surfaces.pop(key, None)
        self.surf_infos.pop(key, None)
        self.road_ats.pop(key, None)
        tx_s, tz_s = key.split("_")
        ik = (int(tx_s) + 32768) * 65536 + (int(tz_s) + 32768)
        self._terr_int.pop(ik, None)
        self._surf_int.pop(ik, None)
        self._info_int.pop(ik, None)
        self._road_int.pop(ik, None)
        self.stats["unloaded"] += 1

    def idle(self) -> bool:
        return True

    def ready_under(self) -> bool:
        return self._key(self.px or 0.0, self.pz or 0.0) in self.tiles
