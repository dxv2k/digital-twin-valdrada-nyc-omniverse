"""Rigid plain-USD prims: boxes, cylinders and referenced models drawn at a pose (host-testable, no Kit).

The pools draw three things that are not rigged prototypes and need no per-frame joint or wheel writes: train cars
(`trains.py`), a vehicle kind that has no prototype (a box of the kind's size, `pools.py`) and a walker whose Rocketbox
body layer is missing (Unreal's cylinder stand-in, `walker_pool.py`). They all share this drawer: one Xform root per drawn thing with
``xformOp:translate`` + ``xformOp:orient`` (double, authored once), the shape as a child of the root so the pose ops
never carry a scale, and a cached last pose so an actor that holds still costs no writes.

Frames are the tiles' (metres, x east, y up, z south); quaternions are (x, y, z, w). The caller decides what the root's
origin means: a box vehicle's origin is its footprint centre on the ground (the prototype frame), a train car's the
car's centre at rail height, a cylinder walker's the feet.

Writes go to the stage's current edit target (the host's session layer). Visibility is the caller's: the vehicle pool
hides through its writer so the writer's cache stays truthful; the train and walker pools use `hide`/`show` here.

Standard library, numpy and pxr.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

from pxr import Gf, Sdf, Usd, UsdGeom, Vt


@dataclass
class _Rigid:
    path: str
    translate: UsdGeom.XformOp
    orient: UsdGeom.XformOp
    shape: str | None = None                 # the child shape's path (boxes and cylinders)
    size: tuple | None = None                # a cylinder's authored (radius, height)
    last_pos: tuple | None = None
    last_quat: tuple | None = None


class RigidDrawer:
    """Create and pose rigid prims. Every method runs on the thread that owns the stage."""

    def __init__(self, stage: Usd.Stage, log=None):
        self.stage = stage
        self.log = log or (lambda msg: None)
        self._rigid: dict[str, _Rigid] = {}
        self.writes = 0

    # ---------------------------------------------------------------- creation
    def define_box(self, path: str, dims: Sequence[float], lift: float = 0.0,
                   color: Sequence[float] | None = None) -> None:
        """A box of `dims` (x, y, z metres, in the root's frame) whose centre is `lift` above the root's origin."""
        root = self._root(path)
        shape = UsdGeom.Cube.Define(self.stage, f"{path}/Shape")
        shape.CreateSizeAttr(1.0)
        shape.CreateExtentAttr([(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)])
        xf = UsdGeom.Xformable(shape.GetPrim())
        xf.ClearXformOpOrder()
        xf.AddTranslateOp().Set(Gf.Vec3d(0.0, float(lift), 0.0))
        xf.AddScaleOp().Set(Gf.Vec3f(float(dims[0]), float(dims[1]), float(dims[2])))
        root.shape = f"{path}/Shape"
        if color is not None:
            self.set_color(path, color)

    def define_cylinder(self, path: str, radius: float, height: float,
                        color: Sequence[float] | None = None) -> None:
        """An upright cylinder `height` tall with its feet at the root's origin (Unreal's basic-shape stand-in).

        The shape is a unit cylinder (diameter 1, height 1) sized by its own translate + scale ops, the transform path
        Kit refreshes on an already drawn prim (as the box's), so a recycled slot can be resized after its first draw.
        """
        root = self._root(path)
        shape = UsdGeom.Cylinder.Define(self.stage, f"{path}/Shape")
        shape.CreateAxisAttr(UsdGeom.Tokens.y)
        shape.CreateRadiusAttr(0.5)
        shape.CreateHeightAttr(1.0)
        shape.CreateExtentAttr([(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)])
        xf = UsdGeom.Xformable(shape.GetPrim())
        xf.ClearXformOpOrder()
        xf.AddTranslateOp()
        xf.AddScaleOp()
        root.shape = f"{path}/Shape"
        self.resize_cylinder(path, radius, height)
        if color is not None:
            self.set_color(path, color)

    def resize_cylinder(self, path: str, radius: float, height: float) -> bool:
        """Size the cylinder (a recycled slot meets a different walker); False when it already matches."""
        root = self._rigid[path]
        r, h = max(float(radius), 1e-3), max(float(height), 1e-3)
        if (root.size == (r, h)):
            return False
        xf = UsdGeom.Xformable(self.stage.GetPrimAtPath(root.shape))
        translate = _op(xf, UsdGeom.XformOp.TypeTranslate)
        scale = _op(xf, UsdGeom.XformOp.TypeScale)
        translate.Set(Gf.Vec3d(0.0, 0.5 * h, 0.0))
        scale.Set(Gf.Vec3f(2.0 * r, h, 2.0 * r))
        root.size = (r, h)
        self.writes += 1
        return True

    def define_model(self, path: str, asset: str) -> None:
        """The root references `asset` (its default prim); the model's own frame is the root's frame."""
        prim = self.stage.GetPrimAtPath(path)
        self._root(path)
        prim = self.stage.GetPrimAtPath(path)
        if not prim.HasAuthoredReferences():
            prim.GetReferences().AddReference(asset)

    def _root(self, path: str) -> _Rigid:
        known = self._rigid.get(path)
        if known is not None:
            return known
        prim = UsdGeom.Xform.Define(self.stage, path)
        xf = UsdGeom.Xformable(prim.GetPrim())
        translate = _op(xf, UsdGeom.XformOp.TypeTranslate) or xf.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble)
        orient = _op(xf, UsdGeom.XformOp.TypeOrient) or xf.AddOrientOp(UsdGeom.XformOp.PrecisionDouble)
        rigid = _Rigid(path=path, translate=translate, orient=orient)
        self._rigid[path] = rigid
        return rigid

    def has(self, path: str) -> bool:
        return path in self._rigid

    # ---------------------------------------------------------------- state
    def set_color(self, path: str, rgb: Sequence[float]) -> None:
        """The shape's constant displayColor (what Kit draws on a prim with no material of its own)."""
        root = self._rigid[path]
        prim = self.stage.GetPrimAtPath(root.shape) if root.shape else None
        if not prim:
            return
        gprim = UsdGeom.Gprim(prim)
        value = Vt.Vec3fArray([Gf.Vec3f(float(rgb[0]), float(rgb[1]), float(rgb[2]))])
        gprim.CreateDisplayColorAttr().Set(value)
        self.writes += 1

    def set_poses(self, paths: Sequence[str], pos, quat) -> int:
        """Write the poses that changed since the last call (pos (n, 3) metres, quat (n, 4) xyzw); returns the count."""
        pos = np.asarray(pos, dtype=np.float64).reshape(-1, 3)
        quat = np.asarray(quat, dtype=np.float64).reshape(-1, 4)
        if not (len(paths) == len(pos) == len(quat)):
            raise ValueError(f"{len(paths)} paths but pos {len(pos)} and quat {len(quat)}")
        norm = np.linalg.norm(quat, axis=1)
        good = norm > 0.0
        quat = quat.copy()
        quat[good] /= norm[good, None]
        wrote = 0
        with Sdf.ChangeBlock():
            for i, path in enumerate(paths):
                r = self._rigid.get(path)
                if r is None:
                    raise KeyError(f"rigid prim {path!r} was never defined")
                p = (float(pos[i, 0]), float(pos[i, 1]), float(pos[i, 2]))
                q = (float(quat[i, 0]), float(quat[i, 1]), float(quat[i, 2]), float(quat[i, 3]))
                if p != r.last_pos:
                    r.translate.Set(Gf.Vec3d(*p))
                    r.last_pos = p
                    wrote += 1
                if q != r.last_quat:
                    r.orient.Set(Gf.Quatd(q[3], Gf.Vec3d(q[0], q[1], q[2])))
                    r.last_quat = q
                    wrote += 1
        self.writes += wrote
        return wrote

    def forget_pose(self, path: str) -> None:
        """A reused prim is written once whatever its new pose is."""
        r = self._rigid.get(path)
        if r is not None:
            r.last_pos = r.last_quat = None

    def hide(self, path: str) -> None:
        prim = self.stage.GetPrimAtPath(path)
        if prim:
            UsdGeom.Imageable(prim).MakeInvisible()

    def show(self, path: str) -> None:
        prim = self.stage.GetPrimAtPath(path)
        if prim:
            UsdGeom.Imageable(prim).MakeVisible()


def _op(xf: UsdGeom.Xformable, op_type):
    """The first authored xform op of `op_type` (USD 22.11, Kit 106.5, has no GetTranslateOp/GetOrientOp)."""
    for op in xf.GetOrderedXformOps():
        if op.GetOpType() == op_type:
            return op
    return None
