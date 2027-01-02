"""Props: actors whose pose the API's client owns (`world.set_props`), such as drones and charging stations.

A state carries the whole set when it changed: `[id, model, x, y, z, qx, qy, qz, qw, spin]` in the tiles' frame. Every
prop is one Xform under /Sim/Props that references `<props dir>/<model>.usda`: Y up, metres, origin at the ground contact
centre, forward +Z, left +X, as the vehicles' prototypes. Children of the model's default prim whose names start with
`Rotor` turn about their own Y while `spin` is 1, by their attribute `spinDegPerS` times the time of the state, so a
picture depends on the state alone.

The poses go to Fabric the way `writers.FabricWriter` proved to be drawn: `_localMatrix` on the prop's prim, and the
world position and orientation on every rotor. A prim that is not in use, and one that Fabric does not know yet, is
parked far under the ground.

Standard library, numpy and pxr; Kit's modules are imported only where Fabric is written.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from pxr import Gf, Usd, UsdGeom

from .writers import _quat_axis, _quat_mul, _rot_rows

PARK = (0.0, -5000.0, 0.0)
UPRIGHT = (0.0, 0.0, 0.0, 1.0)


@dataclass
class _Rotor:
    name: str
    pos: np.ndarray               # the rest pose in the model: position, orientation (w, x, y, z), scale
    quat: np.ndarray
    scale: np.ndarray
    deg_per_s: float


@dataclass
class _Slot:
    path: str
    model: str
    pos: tuple = PARK
    quat: tuple = UPRIGHT         # x, y, z, w
    spin: bool = False
    body: object = None           # Fabric attributes, or the USD transform operations without Fabric
    rotors: list = field(default_factory=list)
    written: tuple | None = None


class PropPool:
    """Draws the props of an `actors.ActorTable`. The host calls it exactly as it calls the vehicles' writer."""

    def __init__(self, stage: Usd.Stage, props_dir: str | Path, *, fabric: bool = True, root_path: str = "/Sim/Props",
                 log=None) -> None:
        self.stage = stage
        self.props_dir = Path(props_dir)
        self.fabric = bool(fabric)
        self.root_path = root_path
        self.log = log or (lambda msg: None)
        self.missing: set[str] = set()                    # models without a file, each reported once
        self.attach_count = 0
        self._models: dict[str, list[_Rotor]] = {}
        self._slots: dict[str, list[_Slot]] = {}          # model -> every prim of it
        self._free: dict[str, list[_Slot]] = {}
        self._by_id: dict[int, _Slot] = {}
        self._rev = 0
        self._time = 0.0
        self._pending_attach = False
        self._renders = 0
        self._dirty_at = -1
        UsdGeom.Xform.Define(stage, root_path)

    @property
    def active_count(self) -> int:
        return len(self._by_id)

    def path_for(self, prop_id: int) -> str | None:
        slot = self._by_id.get(int(prop_id))
        return slot.path if slot else None

    # ---------------------------------------------------------------- the set
    def on_state(self, table) -> None:
        """Take over the state's set and time. Runs inside the host's edit context (the session layer)."""
        self._time = float(table.diff.timestamp)
        if table.props_rev != self._rev:
            self._rev = table.props_rev
            self._assign(table.props)
        if not self._pending_attach:
            self._write()

    def clear(self) -> None:
        """Take every prop away: the next state comes from another core, whose revisions start again."""
        self._assign([])
        self._rev = -1
        self._write()

    def _assign(self, rows: list) -> None:
        rows = [r for r in rows if self._known(r[1])]
        wanted = {int(r[0]): r[1] for r in rows}
        for pid, slot in list(self._by_id.items()):
            if wanted.get(pid) != slot.model:
                slot.pos, slot.quat, slot.spin = PARK, UPRIGHT, False
                self._free[slot.model].append(self._by_id.pop(pid))
        need: dict[str, int] = {}
        for pid, model in wanted.items():
            if pid not in self._by_id:
                need[model] = need.get(model, 0) + 1
        for model, n in need.items():
            short = n - len(self._free.setdefault(model, []))
            if short > 0:                                 # half as many again: a growing set must not attach at every state
                self._create(model, max(short, len(self._slots.get(model, ())) // 2))
        for r in rows:
            pid = int(r[0])
            slot = self._by_id.get(pid)
            if slot is None:
                slot = self._by_id[pid] = self._free[r[1]].pop(0)
            slot.pos, slot.quat, slot.spin = tuple(r[2:5]), tuple(r[5:9]), bool(r[9])

    def _known(self, model: str) -> bool:
        if model in self._models:
            return True
        path = self.props_dir / f"{model}.usda"
        if not path.is_file():
            if model not in self.missing:
                self.missing.add(model)
                self.log(f"props      : ERROR: no model {path}; its props are not drawn")
            return False
        self.missing.discard(model)
        self._models[model] = self._read_rotors(path)
        return True

    def _read_rotors(self, path: Path) -> list[_Rotor]:
        rotors = []
        model = Usd.Stage.Open(str(path))                 # the prims below live as long as this stage
        for prim in model.GetDefaultPrim().GetChildren():
            if not prim.GetName().startswith("Rotor"):
                continue
            rest = Gf.Transform(UsdGeom.Xformable(prim).GetLocalTransformation())
            q = rest.GetRotation().GetQuat()
            speed = prim.GetAttribute("spinDegPerS")
            if not speed:
                self.log(f"props      : ERROR: {path}: {prim.GetName()} has no spinDegPerS; it does not turn")
            rotors.append(_Rotor(prim.GetName(), np.array(rest.GetTranslation()), np.array([q.GetReal(), *q.GetImaginary()]),
                                 np.array(rest.GetScale()), float(speed.Get()) if speed else 0.0))
        return rotors

    def _create(self, model: str, n: int) -> None:
        slots = self._slots.setdefault(model, [])
        for _ in range(n):
            path = f"{self.root_path}/{model}_{len(slots)}"
            prim = UsdGeom.Xform.Define(self.stage, path).GetPrim()
            prim.GetReferences().AddReference(str(self.props_dir / f"{model}.usda"))
            xf = UsdGeom.Xformable(prim)
            xf.ClearXformOpOrder()
            op = xf.AddTransformOp(opSuffix="prop")
            op.Set(Gf.Matrix4d().SetTranslate(Gf.Vec3d(*PARK)))
            for rotor in self._models[model]:                # an instance below a rotor does not follow what Fabric does
                for part in self.stage.GetPrimAtPath(f"{path}/{rotor.name}").GetChildren():
                    if part.IsInstanceable():
                        part.SetInstanceable(False)
            slot = _Slot(path, model)
            if not self.fabric:
                slot.body = op
                for rotor in self._models[model]:
                    xf = UsdGeom.Xformable(self.stage.GetPrimAtPath(f"{path}/{rotor.name}"))
                    xf.ClearXformOpOrder()
                    slot.rotors.append(xf.AddTransformOp(opSuffix="turn"))
            slots.append(slot)
            self._free[model].append(slot)
        if self.fabric:
            self._pending_attach = True
            self._dirty_at = self._renders
        self.log(f"props      : {n} new prims of {model}, {len(slots)} in all")

    # ---------------------------------------------------------------- poses
    def _write(self) -> None:
        for model, slots in self._slots.items():
            rotors = self._models[model]
            for slot in slots:
                key = (slot.pos, slot.quat, self._time if slot.spin and rotors else None)
                if key == slot.written or slot.body is None:
                    continue
                x, y, z, w = slot.quat
                q = np.array((w, x, y, z), dtype=np.float64)
                q /= np.linalg.norm(q)
                m = _rot_rows(q)
                m[3, :3] = slot.pos
                turn = np.array([np.radians(r.deg_per_s * self._time % 360.0) if slot.spin else 0.0 for r in rotors])
                (self._write_fabric if self.fabric else self._write_usd)(slot, m, q, rotors, turn)
                slot.written = key

    def _write_fabric(self, slot: _Slot, m, q, rotors, turn) -> None:
        from usdrt import Gf as UGf

        slot.body.Set(UGf.Matrix4d(*m.reshape(-1).tolist()))
        for rotor, angle, (pos, orient) in zip(rotors, turn, slot.rotors):
            p = rotor.pos @ m[:3, :3] + m[3, :3]
            o = _quat_mul(_quat_mul(q, rotor.quat), _quat_axis(angle, 1))
            pos.Set(UGf.Vec3d(*p.tolist()))
            orient.Set(UGf.Quatf(*o.tolist()))

    def _write_usd(self, slot: _Slot, m, q, rotors, turn) -> None:
        slot.body.Set(Gf.Matrix4d(*m.reshape(-1).tolist()))
        for rotor, angle, op in zip(rotors, turn, slot.rotors):
            r = _rot_rows(_quat_mul(rotor.quat, _quat_axis(angle, 1)))
            r[:3, :3] *= rotor.scale[:, None]
            r[3, :3] = rotor.pos
            op.Set(Gf.Matrix4d(*r.reshape(-1).tolist()))

    # ---------------------------------------------------------------- Fabric, after the rules of writers.FabricWriter
    def attach_pending(self) -> bool:
        return self._pending_attach

    def needs_render(self) -> bool:
        """New prims must have been through one rendered frame before Fabric may attach."""
        return self._pending_attach and self._renders <= self._dirty_at

    def rendered(self) -> None:
        self._renders += 1

    def sync(self) -> None:
        """Attach the new prims to Fabric, then write every pose. Runs outside an edit context."""
        if self._pending_attach and not self.needs_render():
            self._attach()
            self._write()

    def _attach(self) -> None:
        import omni.usd
        from usdrt import Gf as UGf, Rt as URt, Sdf as USdf, Usd as UUsd

        t0 = time.perf_counter()
        stage = UUsd.Stage.Attach(omni.usd.get_context().get_stage_id())
        lost = 0
        for model, slots in self._slots.items():
            for slot in slots:
                slot.body, slot.rotors, slot.written = None, [], None
                prim = stage.GetPrimAtPath(USdf.Path(slot.path))
                if not prim or not prim.IsValid():
                    lost += 1
                    continue
                for rotor in self._models[model]:
                    child = stage.GetPrimAtPath(USdf.Path(f"{slot.path}/{rotor.name}"))
                    xf = URt.Xformable(child)
                    xf.CreateWorldPositionAttr(UGf.Vec3d(*PARK))
                    xf.CreateWorldOrientationAttr(UGf.Quatf(1.0, 0.0, 0.0, 0.0))
                    xf.CreateWorldScaleAttr(UGf.Vec3f(*rotor.scale.tolist()))
                    slot.rotors.append((child.GetAttribute("_worldPosition"), child.GetAttribute("_worldOrientation")))
                slot.body = URt.Xformable(prim).CreateLocalMatrixAttr()
        self._pending_attach = lost > 0
        self.attach_count += 1
        self.log(f"props      : attach #{self.attach_count} in {(time.perf_counter() - t0) * 1000.0:.0f} ms"
                 + (f"; {lost} prims not in Fabric yet" if lost else ""))
