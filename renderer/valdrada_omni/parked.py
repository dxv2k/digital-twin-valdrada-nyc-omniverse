"""Parked cars as static point instancers: one instancer per 512 m tile, one drawn model per kind and paint.

Midtown has 7,600 parked cars within 1,500 m. As prims of their own (`pools.VehiclePool`) they are 520 million triangles
and minutes of work; as instances they are about a hundred models. The fast scene delegate does not draw what is written
into an existing instancer (docs/reports/s3_report.md), so an instancer is never edited: when the cars of a tile change,
a new one replaces it. The core parks and removes the cars of a tile together, so a tile is taken away when its last car
has left the state; cars that only passed the edge of the core's radius stay.

There is no label per car: `kit_host.py` uses this with --no-labels only.

Standard library, numpy and pxr. No Kit.
"""
from __future__ import annotations

import math
import time

import numpy as np

from pxr import Gf, Sdf, UsdGeom, Vt

from .stream import TILE

ROOT = "/Sim/Parked"
MODELS = "/Sim/ParkedModels"          # far under the ground: only the instances are to be seen


class ParkedPool:
    def __init__(self, stage, pool, *, log=None) -> None:
        """pool: the VehiclePool, whose models, paint and glass are used."""
        self.stage, self.pool = stage, pool
        self.log = log or (lambda msg: None)
        self.usd = getattr(pool.writer, "usd", None) or pool.writer      # the models are plain USD, never in Fabric
        self.cars: dict[tuple[int, int], dict[int, dict]] = {}            # tile -> id -> add record
        self._tile_of: dict[int, tuple[int, int]] = {}
        self._left: dict[tuple[int, int], set[int]] = {}                  # cars drawn although the state dropped them
        self._models: dict[tuple, str] = {}
        self._drawn: dict[tuple[int, int], str] = {}
        self._made = 0
        UsdGeom.Xform.Define(stage, ROOT)
        UsdGeom.Xform.Define(stage, MODELS).AddTranslateOp().Set(Gf.Vec3d(0.0, -5000.0, 0.0))

    @property
    def count(self) -> int:
        return len(self._tile_of)

    def on_state(self, diff) -> None:
        """Take over a state's adds and removes. Runs inside the host's edit context (the session layer)."""
        changed, gone = set(), set()
        for rid in diff.removes:
            tile = self._tile_of.get(rid)
            if tile is not None:
                self._left[tile].add(rid)
                gone.add(tile)
        for rec in diff.adds:
            if rec.get("type") != "parked":
                continue
            rid = int(rec["id"])
            tile = math.floor(rec["x"] / TILE), math.floor(rec["z"] / TILE)
            if rid in self._tile_of:
                self._left[tile].discard(rid)
                continue
            self._tile_of[rid] = tile
            self.cars.setdefault(tile, {})[rid] = rec
            self._left.setdefault(tile, set())
            changed.add(tile)
        changed |= {tile for tile in gone if len(self._left[tile]) == len(self.cars[tile])}
        if not changed:
            return
        t0 = time.perf_counter()
        for tile in sorted(changed):
            if tile in self._drawn:
                self.stage.RemovePrim(self._drawn.pop(tile))
            if len(self._left[tile]) == len(self.cars[tile]):
                for rid in self.cars.pop(tile):
                    del self._tile_of[rid]
                del self._left[tile]
            else:
                self._drawn[tile] = self._instancer(tile)
        self.log(f"parked     : {len(changed)} tiles written in {(time.perf_counter() - t0) * 1000.0:.0f} ms; "
                 f"{self.count} cars of {len(self._models)} models in {len(self._drawn)} tiles")

    def clear(self) -> None:
        """Take every car away: the next state comes from another core, whose ids start again."""
        for path in self._drawn.values():
            self.stage.RemovePrim(path)
        for known in (self.cars, self._tile_of, self._left, self._drawn):
            known.clear()

    def _instancer(self, tile: tuple[int, int]) -> str:
        cars = list(self.cars[tile].values())
        models = [self._model(str(c["kind"]), tuple(c["col"])) for c in cars]
        used = sorted(set(models))
        index = {path: i for i, path in enumerate(used)}
        q = np.array([c["q"] for c in cars], dtype=np.float64)                   # x, y, z, w
        q /= np.linalg.norm(q, axis=1, keepdims=True)
        self._made += 1
        path = f"{ROOT}/T{self._made}"
        pi = UsdGeom.PointInstancer.Define(self.stage, path)
        pi.CreatePrototypesRel().SetTargets([Sdf.Path(p) for p in used])
        pi.CreateProtoIndicesAttr(Vt.IntArray([index[m] for m in models]))
        pi.CreatePositionsAttr(Vt.Vec3fArray.FromNumpy(np.array([[c["x"], c["y"], c["z"]] for c in cars], dtype=np.float32)))
        pi.CreateOrientationsAttr(Vt.QuathArray([Gf.Quath(w, x, y, z) for x, y, z, w in q.tolist()]))
        return path

    def _model(self, kind: str, paint: tuple) -> str:
        """The prim every parked car of this kind and paint is an instance of."""
        path = self._models.get((kind, paint))
        if path is None:
            path = self._models[(kind, paint)] = f"{MODELS}/{kind}_{len(self._models)}"
            self.pool.define_static(path, kind, paint, self.usd)
        return path
