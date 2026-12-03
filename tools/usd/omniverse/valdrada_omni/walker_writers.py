"""Skeleton writers for the walker pool: the abstract `SkelWriter` and the plain-USD `UsdSkelWriter` (M1).

The pool (`walker_pool.py`) owns the mapping from the core's ATRK walker records and crowd variants to Rocketbox bodies
and computes the per-joint pose every tick; a writer owns one thing only: writing a root transform and a 66-joint pose
into prims the pool created, as fast as the host allows. The split is the same seam as `writers.PoseWriter` for the
vehicles, and it exists for the same reason: spike S3 measured that plain USD attribute writes are far over M1's
per-tick budget in Kit, so `FabricSkelWriter` is the placeholder for the Kit path (spike S4, live UsdSkel deformation).

Frames and units, fixed by `out/usd/walkers/README.md` and `docs/specs/actor-tracks.md`:

* Root poses are metres in the tile frame: x east, y up, z south, the walker's feet on the ground at the record's y.
* Root orientations are (x, y, z, w) quaternions in the tile frame. The layer's model faces **+X** and the sim faces
  **+Z** at yaw 0, so the pool sends `R_y(yaw - 90 deg)` and a writer applies it as the root's local rotation.
* Skeleton poses are 66 local joint rotations (quatf, xyzw) and translations (float3, metres), in the skeleton's own
  space, exactly the arrays `/Walker/Anim` carries (joint order: root `crl_root`, hips `crl_hips__C`, then gen2).
* The root scale: the layer's own `xformOp:scale` is the blueprint-default prototype scale; the pool's
  `set_walker_scales` writes the record's live `(sxz, sy, sxz)` as a local override of the same composed attribute
  (it replaces the layer value; it is not multiplied).

`UsdSkelWriter` writes into `stage`'s current edit target (in Kit, the session layer; on the host, the in-memory root
layer), so the exported walker layers are never modified. The reference composes `/Walker` as an untyped prim (so its
`SkelRoot` type and children compose); `translate`/`orient`/`scale` ops are authored on that prim, and the shared
`<body>.usda`'s `/Walker/Anim` attributes get per-walker over opinions, one prim subtree per walker.

Standard library, numpy and pxr (usd-core on the host, the same USD Python API inside Kit 106.5). No Kit.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

from pxr import Gf, Sdf, Usd, UsdGeom, UsdSkel, Vt

JOINTS = 66
QUAT_TOL = 1e-6


class SkelWriter(abc.ABC):
    """Write root transforms and 66-joint skeleton poses onto walker prims the pool created.

    Every method is called on the one thread that owns the stage (in Kit: the main thread, from `pump()`); no method
    is thread-safe. `create_walker` must be idempotent for an existing path: it re-activates the prim and rebinds the
    referenced layer if `body` differs from the one the prim was created with.
    """

    @abc.abstractmethod
    def create_walker(self, path: str, body: str) -> None:
        """Create (or re-activate and, if needed, rebind) a SkelRoot Xform at `path` referencing `<body>.usda`."""

    @abc.abstractmethod
    def remove(self, path: str) -> None:
        """Take the prim out of the drawn scene (the pool keeps the path for reuse)."""

    @abc.abstractmethod
    def set_root_poses(self, paths_or_indices: Sequence, pos, quat) -> None:
        """Write one batch of root poses.

        paths_or_indices: prim paths, or ints indexing the writer's creation order.
        pos: (N, 3) float64 metres, tile frame. quat: (N, 4) float64 (x, y, z, w), tile frame, `R_y(yaw - 90 deg)`.
        """

    @abc.abstractmethod
    def set_walker_scales(self, paths_or_indices: Sequence, scales) -> None:
        """Write the root scale: (N,) uniform or (N, 3) per axis, the record's (sxz, sy, sxz), over the layer's."""

    @abc.abstractmethod
    def set_skel(self, paths_or_indices: Sequence, rotations, translations) -> None:
        """Write one batch of skeleton poses.

        rotations: (N, 66, 4) float32 quaternions xyzw (local joint space). translations: (N, 66, 3) float32 metres.
        The arrays are the whole `/Walker/Anim` state; `scales` keeps the layer's all-ones default.
        """

    @abc.abstractmethod
    def flush(self) -> None:
        """Close the writer's batch (a no-op for USD writes, a Fabric/Hydra sync for FabricSkelWriter)."""


@dataclass
class _Handles:
    """The attributes of one walker prim, resolved once and reused every tick."""

    path: str
    body: str
    translate: UsdGeom.XformOp
    orient: UsdGeom.XformOp
    scale: UsdGeom.XformOp
    rotations: Usd.Attribute | None
    translations: Usd.Attribute | None
    last_pos: tuple | None = None
    last_quat: tuple | None = None
    last_scale: tuple | None = None
    last_rot: np.ndarray | None = None
    last_trans: np.ndarray | None = None


class UsdSkelWriter(SkelWriter):
    """Plain pxr USD: one ChangeBlock per batch, cached op/attribute handles per prim, Vt arrays from numpy.

    The referencing prim is created untyped and gets the layer's `SkelRoot` type by composition; `xformOp:translate`
    (double3), `xformOp:orient` (quatd) and the layer's own `xformOp:scale` are ordered `[translate, orient, scale]`
    (T*R*S). The layer's `/Walker/Anim` rotations/translations are overridden per walker; `scales` is never touched.
    Writes whose value is unchanged since the last tick are skipped, which makes standing walkers free after their
    first tick and avoids rewriting identical idle poses.

    No USD time samples are authored: the live client has no timeline, every value is at the default time code, the
    same contract the layers were built for (`out/usd/walkers/README.md`).
    """

    def __init__(self, stage: Usd.Stage, walkers_dir: str | Path, *, log=None):
        self.stage = stage
        self.walkers_dir = Path(walkers_dir)
        self.log = log or (lambda msg: None)
        self._handles: dict[str, _Handles] = {}
        self._bodies: dict[str, str] = {}
        self._order: list[str] = []
        self.layers_used: set[str] = set()
        self.writes = 0

    # ---------------------------------------------------------------- prims
    def asset_for(self, body: str) -> str:
        name = body if body.endswith(".usda") else f"{body}.usda"
        path = self.walkers_dir / name
        if not path.exists():
            raise FileNotFoundError(f"no walker layer {name} under {self.walkers_dir}")
        return str(path)

    def create_walker(self, path: str, body: str) -> None:
        asset = self.asset_for(body)
        layer_name = Path(asset).stem
        prim = self.stage.GetPrimAtPath(path)
        rebound = self._bodies.get(path, layer_name) != layer_name
        if not prim:
            prim = self.stage.DefinePrim(path)          # untyped: the reference's SkelRoot type composes through
            prim.GetReferences().AddReference(asset)
        else:
            if rebound:
                prim.GetReferences().ClearReferences()
                prim.GetReferences().AddReference(asset)
            elif not prim.HasAuthoredReferences():
                prim.GetReferences().AddReference(asset)
            if not prim.IsActive():
                prim.SetActive(True)
            UsdGeom.Imageable(prim).MakeVisible()
        xf = UsdGeom.Xformable(prim)
        translate = xf.GetTranslateOp()
        if translate is None or not translate:
            translate = xf.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble)
        orient = xf.GetOrientOp()
        if orient is None or not orient:
            orient = xf.AddOrientOp(UsdGeom.XformOp.PrecisionDouble)
        scale = xf.GetScaleOp()
        if scale is None or not scale:
            scale = xf.AddScaleOp(UsdGeom.XformOp.PrecisionFloat)
        xf.SetXformOpOrder([translate, orient, scale])   # T*R*S; the reference's own scale op is kept and overridden
        # Deactivation expires every cached attribute of the subtree, and a reused prim's Anim values are our own over
        # opinions: rebuild the handles after every (re-)activation.
        self._handles.pop(path, None)
        h = self._build_handles(path, layer_name, translate, orient, scale)
        if path not in self._order:
            self._order.append(path)
        self._handles[path] = h
        self._bodies[path] = layer_name
        self.layers_used.add(layer_name)

    def remove(self, path: str) -> None:
        """Hide and deactivate: the prim stays composed so its over opinions survive for reuse."""
        prim = self.stage.GetPrimAtPath(path)
        if not prim:
            return
        UsdGeom.Imageable(prim).MakeInvisible()
        prim.SetActive(False)
        self._handles.pop(path, None)

    # ---------------------------------------------------------------- handles
    def _build_handles(self, path: str, body: str, translate, orient, scale) -> _Handles:
        anim = self.stage.GetPrimAtPath(f"{path}/Anim")
        rotations = anim.GetAttribute("rotations") if anim else None
        translations = anim.GetAttribute("translations") if anim else None
        if rotations is None or translations is None:
            self.log(f"walker writer: {path} has no /Anim rotations or translations; the skeleton is not driven")
        return _Handles(path=path, body=body, translate=translate, orient=orient, scale=scale,
                        rotations=rotations, translations=translations)

    def handles(self, path: str) -> _Handles:
        return self._handles[path]

    # ---------------------------------------------------------------- root poses
    def set_root_poses(self, paths_or_indices: Sequence, pos, quat) -> None:
        keys = _resolve_keys(self._order, paths_or_indices)
        n = len(keys)
        if n == 0:
            return
        pos = np.asarray(pos, dtype=np.float64).reshape(-1, 3)
        quat = np.asarray(quat, dtype=np.float64).reshape(-1, 4)
        if not (len(pos) == len(quat) == n):
            raise ValueError(f"{n} paths but pos {len(pos)} and quat {len(quat)}")
        norm = np.linalg.norm(quat, axis=1)
        good = norm > 0.0
        quat = quat.copy()
        quat[good] /= norm[good, None]
        with Sdf.ChangeBlock():
            for i, key in enumerate(keys):
                h = self._handles.get(key)
                if h is None:
                    raise KeyError(f"walker prim {key!r} was never created")
                p = (float(pos[i, 0]), float(pos[i, 1]), float(pos[i, 2]))
                q = (float(quat[i, 0]), float(quat[i, 1]), float(quat[i, 2]), float(quat[i, 3]))
                if p != h.last_pos:
                    h.translate.Set(Gf.Vec3d(*p))
                    h.last_pos = p
                    self.writes += 1
                if q != h.last_quat:
                    h.orient.Set(Gf.Quatd(q[3], Gf.Vec3d(q[0], q[1], q[2])))
                    h.last_quat = q
                    self.writes += 1

    def set_walker_scales(self, paths_or_indices: Sequence, scales) -> None:
        keys = _resolve_keys(self._order, paths_or_indices)
        n = len(keys)
        if n == 0:
            return
        arr = np.asarray(scales, dtype=np.float64)
        if arr.ndim == 1:
            arr = np.repeat(arr.reshape(-1, 1), 3, axis=1)
        arr = arr.reshape(-1, 3)
        if len(arr) != n:
            raise ValueError(f"{n} paths but {len(arr)} scales")
        with Sdf.ChangeBlock():
            for i, key in enumerate(keys):
                h = self._handles.get(key)
                if h is None:
                    raise KeyError(f"walker prim {key!r} was never created")
                s = (float(arr[i, 0]), float(arr[i, 1]), float(arr[i, 2]))
                if s != h.last_scale:
                    h.scale.Set(Gf.Vec3f(*s))
                    h.last_scale = s
                    self.writes += 1

    # ---------------------------------------------------------------- skeleton
    def set_skel(self, paths_or_indices: Sequence, rotations, translations) -> None:
        keys = _resolve_keys(self._order, paths_or_indices)
        n = len(keys)
        if n == 0:
            return
        rot = np.ascontiguousarray(rotations, dtype=np.float32).reshape(n, JOINTS, 4)
        trans = np.ascontiguousarray(translations, dtype=np.float32).reshape(n, JOINTS, 3)
        with Sdf.ChangeBlock():
            for i, key in enumerate(keys):
                h = self._handles.get(key)
                if h is None:
                    raise KeyError(f"walker prim {key!r} was never created")
                if h.rotations is None or h.translations is None:
                    continue
                r = rot[i]
                t = trans[i]
                rot_same = h.last_rot is not None and np.array_equal(r, h.last_rot)
                trans_same = h.last_trans is not None and np.array_equal(t, h.last_trans)
                if not rot_same:
                    h.rotations.Set(Vt.QuatfArray.FromNumpy(r))
                    h.last_rot = r.copy()
                    self.writes += 1
                if not trans_same:
                    h.translations.Set(Vt.Vec3fArray.FromNumpy(t))
                    h.last_trans = t.copy()
                    self.writes += 1

    def flush(self) -> None:
        """Nothing to flush: every batch is its own `Sdf.ChangeBlock` and USD composes writes immediately."""


class FabricSkelWriter(SkelWriter):
    """To be filled by spike S4 (Kit): the live UsdSkel path the Kit host uses instead of plain USD writes.

    The seam is identical to `UsdSkelWriter`: the pool still owns the identity prim (`/Sim/Walkers/W<id>` reference to
    `<body>.usda`, its `valdrada:key` and SemanticsAPI), the root transform and the 66-joint arrays. What S4 must settle
    before this class is filled:

    * Whether one `SkelAnimation` prim per walker (the current host layout, over opinions on the referenced `/Anim`) is
      the right Kit shape, or whether the 49 `<body>.usda` layers should be `instanceable` SkelRoots with a per-instance
      Anim override; the latter would break per-walker over opinions if USD 22.11 composes the referenced subtree once.
    * The cost of `Sdf.ChangeBlock` + `Vt.QuatfArray/FromNumpy` writes at 150 to 530 walkers per tick on Kit's USD
      22.11, and whether `UsdSkel.Cache`/`SkelQuery.ComputeSkinningTransforms` keeps up once Hydra deforms the meshes
      every frame (the proposal's section 8.1 spike S4, "live walker skinning").
    * Whether a Fabric/Usdrt batched path can carry the joint arrays at all (UsdSkel is evaluated in Hydra from the USD
      `SkelAnimation`, not from a Fabric xform handle), or whether the fallback is phase-binned pre-skinned prototypes
      (proposal section 3.3 option 3).
    * Whether the skinning matrices need `UsdSkel.BindingAPI` on each mesh in the referencing prim or are inherited
      unchanged from the referenced layer (on host `usd-core` the reference composes them and `UsdSkel.Cache` resolves
      the bindings; Kit's 22.11 was not measured).

    Until S4 reports, walkers are drawn in the host check only: M1 does not wire them into Kit, and the Kit wiring is
    another step after S4.
    """

    def __init__(self, *args, **kwargs):                 # noqa: D107 - signature is S4's to decide
        raise NotImplementedError(
            "FabricSkelWriter is a stub: spike S4 (live walker skinning in Kit) has not reported; "
            "see docs/specs/omniverse-renderer-proposal.md section 8.1")

    def create_walker(self, path, body):
        raise NotImplementedError("FabricSkelWriter is a stub (spike S4 pending)")

    def remove(self, path):
        raise NotImplementedError("FabricSkelWriter is a stub (spike S4 pending)")

    def set_root_poses(self, paths_or_indices, pos, quat):
        raise NotImplementedError("FabricSkelWriter is a stub (spike S4 pending)")

    def set_walker_scales(self, paths_or_indices, scales):
        raise NotImplementedError("FabricSkelWriter is a stub (spike S4 pending)")

    def set_skel(self, paths_or_indices, rotations, translations):
        raise NotImplementedError("FabricSkelWriter is a stub (spike S4 pending)")

    def flush(self):
        raise NotImplementedError("FabricSkelWriter is a stub (spike S4 pending)")


# ---------------------------------------------------------------- helpers
def _resolve_keys(order: list[str], paths_or_indices: Iterable) -> list[str]:
    """Prim paths, or ints indexing creation order (what the pool's slot indices mean)."""
    keys = list(paths_or_indices)
    if not keys:
        return []
    if isinstance(keys[0], (int, np.integer)):
        return [order[int(i)] for i in keys]
    return [str(k) for k in keys]
