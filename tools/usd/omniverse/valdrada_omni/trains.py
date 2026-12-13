"""Train cars: the frame block's 72-byte train records drawn as rigid cars (parity row 24, host-testable half).

What Unreal does (`ValdradaActors.cpp` `SetupTrains` / `OnState`) and this pool copies:

* a car is drawn from its record every state and kept only while the block carries it; there is no add record and no
  per-actor state. The car faces +x at yaw 0, turned about +y by the record's ``yaw`` (plus a half turn when ``flags``
  bit 0 says the car is the reversed one of a married pair, docs-vitepress/specs/actor-tracks.md);
* the kind index in the record (``kind``) indexes the hello's ``train_kinds`` (names only: ``r62a``, ``m7a``, ``m8``);
* a kind with a model draws the model, any other kind a box of 15.5 x 2.6 x 3.6 m (length x width x height) whose centre
  is 1.8 m above the car's origin, which is the car's centre at rail height;
* cars are rigid: no doors, no signs, no bogies (the record's ``ta_*``/``tb_*``/``roll``/``doors`` are not drawn);
* the drawn cars carry **no class and no instance id**: class 0 in the semantic plane, no label row, exactly as Unreal
  leaves them (its header names them "train cars boxes"). No semantics are authored here, and `/Sim/Trains` sits outside
  every labelled prim.

A model is a USD layer ``<trains_dir>/<kind>.usda`` (default ``out/usd/trains``) in the car's frame (+x front, +y up,
the origin the car's centre at rail height, as Unreal's ``Data/trains.json``). None is exported yet, so every kind
draws the box until one exists; the pool needs no change when it does.

Prims are pooled per kind (a car that leaves hides its prim for the next car of the kind), so the prim count stays at the
high-water mark of the live cars. Standard library, numpy and pxr; no Kit.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np

from pxr import Usd, UsdGeom

from .rigid import RigidDrawer

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
TRAINS_DIR = REPO / "out" / "usd" / "trains"

# UE's fallback box, in the car frame (x forward, y up, z across): `FVector(15.5, 2.6, 3.6)` about a centre 1.8 m up
BOX_DIMS = (15.5, 3.6, 2.6)
BOX_LIFT = 1.8
BOX_COLOR = (0.62, 0.64, 0.66)         # stainless-steel grey (UE draws the engine cube's default material)
FLAG_REVERSED = 1                      # `flags` bit 0: the reversed car of a married pair


@dataclass
class _Slot:
    path: str
    kind: int
    car: int | None = None


class TrainPool:
    """Draw the frame block's train cars on rigid prims; no labels, no semantics."""

    def __init__(self, stage: Usd.Stage, *, root_path: str = "/Sim/Trains", trains_dir: str | Path | None = None,
                 log=None):
        self.stage = stage
        self.root_path = str(root_path).rstrip("/")
        self.trains_dir = Path(trains_dir) if trains_dir else TRAINS_DIR
        self.log = log or (lambda msg: None)
        self.drawer = RigidDrawer(stage, log=self.log)
        self.kind_names: list[str] = []
        self.models: dict[int, Path | None] = {}          # kind index -> model layer (None: the box)
        self._slots: dict[str, _Slot] = {}
        self._by_car: dict[int, _Slot] = {}
        self._free: dict[int, list[str]] = {}
        self._order: list[str] = []
        self.stats = {"updates": 0, "cars": 0, "creates": 0, "reuses": 0, "boxes": 0, "models": 0}
        if not stage.GetPrimAtPath(self.root_path):
            UsdGeom.Xform.Define(stage, self.root_path)

    # ---------------------------------------------------------------- kinds
    def set_kinds(self, train_kinds: Sequence) -> None:
        """Register the hello's ``train_kinds``: the table the record's ``kind`` byte indexes."""
        names: list[str] = []
        for entry in train_kinds or ():
            name = entry.get("kind") or entry.get("name") if isinstance(entry, Mapping) else entry
            names.append(str(name) if name is not None else "")
        self.kind_names = names
        self.models = {}
        for i, name in enumerate(names):
            layer = self.trains_dir / f"{name}.usda" if name else None
            self.models[i] = layer if layer is not None and layer.exists() else None
        modelled = [n for i, n in enumerate(names) if self.models.get(i) is not None]
        self.log(f"trains     : {len(names)} kinds ({', '.join(names)}); modelled: {', '.join(modelled) or 'none (boxes)'}")

    def model_for(self, kind: int) -> Path | None:
        return self.models.get(int(kind))

    # ---------------------------------------------------------------- views
    @property
    def active_count(self) -> int:
        return len(self._by_car)

    @property
    def slot_count(self) -> int:
        return len(self._slots)

    def active_paths(self) -> list[str]:
        return sorted(s.path for s in self._by_car.values())

    def path_for(self, car_id: int) -> str | None:
        slot = self._by_car.get(int(car_id))
        return slot.path if slot is not None else None

    def kind_counts(self) -> dict[int, int]:
        out: dict[int, int] = {}
        for slot in self._by_car.values():
            out[slot.kind] = out.get(slot.kind, 0) + 1
        return out

    # ---------------------------------------------------------------- update
    def update(self, table, diff=None) -> dict:
        """Draw this state's cars: poses from the block's train rows, cars no longer in the block hidden and pooled."""
        self.stats["updates"] += 1
        block = getattr(diff, "block", None) if diff is not None else None
        if block is None:
            block = getattr(table, "block", None)
        rows = getattr(block, "trains", None) if block is not None else None
        seen: set[int] = set()
        paths: list[str] = []
        pos: list[tuple] = []
        quat: list[tuple] = []
        for row in (rows if rows is not None else ()):
            car = int(row["id"])
            kind = int(row["kind"])
            slot = self._by_car.get(car)
            if slot is not None and slot.kind != kind:
                self._release(car)
                slot = None
            if slot is None:
                slot = self._acquire(car, kind)
            seen.add(car)
            yaw = float(row["yaw"]) + (math.pi if int(row["flags"]) & FLAG_REVERSED else 0.0)
            half = 0.5 * yaw
            paths.append(slot.path)
            pos.append((float(row["x"]), float(row["y"]), float(row["z"])))
            quat.append((0.0, math.sin(half), 0.0, math.cos(half)))       # about +y: the tile frame's up
        for car in [c for c in self._by_car if c not in seen]:
            self._release(car)
        if paths:
            self.drawer.set_poses(paths, np.asarray(pos), np.asarray(quat))
        self.stats["cars"] += len(paths)
        return {"cars": len(paths), "slots": self.slot_count}

    # ---------------------------------------------------------------- pool
    def _acquire(self, car: int, kind: int) -> _Slot:
        free = self._free.get(kind)
        if free:
            path = free.pop()
            slot = self._slots[path]
            self.stats["reuses"] += 1
            self.drawer.forget_pose(path)
            self.drawer.show(path)
        else:
            path = self._unique_path(car)
            slot = _Slot(path=path, kind=kind)
            self._slots[path] = slot
            self._order.append(path)
            self.stats["creates"] += 1
            model = self.models.get(kind)
            if model is not None:
                self.drawer.define_model(path, str(model))
                self.stats["models"] += 1
            else:
                self.drawer.define_box(path, BOX_DIMS, BOX_LIFT, BOX_COLOR)
                self.stats["boxes"] += 1
        slot.car = car
        self._by_car[car] = slot
        return slot

    def _release(self, car: int) -> None:
        slot = self._by_car.pop(car, None)
        if slot is None:
            return
        slot.car = None
        self.drawer.hide(slot.path)
        self._free.setdefault(slot.kind, []).append(slot.path)

    def _unique_path(self, car: int) -> str:
        base = f"{self.root_path}/T{car}"
        path, n = base, 2
        while path in self._slots or self.stage.GetPrimAtPath(path):
            path = f"{base}_{n}"
            n += 1
        return path
