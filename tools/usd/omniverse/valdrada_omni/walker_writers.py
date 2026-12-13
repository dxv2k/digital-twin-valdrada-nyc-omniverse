"""Skeleton writers for the walker pool: the abstract `SkelWriter` and the plain-USD `UsdSkelWriter` (M1).

The pool (`walker_pool.py`) owns the mapping from the core's ATRK walker records and crowd variants to Rocketbox bodies
and computes the per-joint pose every tick; a writer owns one thing only: writing a root transform and a 66-joint pose
into prims the pool created, as fast as the host allows. The split is the same seam as `writers.PoseWriter` for the
vehicles, and it exists for the same reason: spike S3 measured that plain USD attribute writes are far over M1's
per-tick budget in Kit, so `FabricSkelWriter` is the placeholder for the Kit path (spike S4, live UsdSkel deformation).

Frames and units, fixed by `out/usd/walkers/README.md` and `docs-vitepress/specs/actor-tracks.md`:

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
import time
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
    def set_visible_many(self, paths: Iterable[str], visible: bool) -> int:
        """Show/hide walker prims for the pool's view cull; returns how many visibility opinions changed."""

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
        translate = _find_op(xf, UsdGeom.XformOp.TypeTranslate)
        if translate is None or not translate:
            translate = xf.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble)
        orient = _find_op(xf, UsdGeom.XformOp.TypeOrient)
        if orient is None or not orient:
            orient = xf.AddOrientOp(UsdGeom.XformOp.PrecisionDouble)
        scale = _find_op(xf, UsdGeom.XformOp.TypeScale)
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

    deactivate_on_remove = True      # --stream sets False: re-activating ~500 skinned prims after a teleport cost one 30-44 s app.update

    def remove(self, path: str) -> None:
        """Hide (and, unless `deactivate_on_remove` is off, deactivate): the prim stays composed so its over opinions survive for reuse."""
        prim = self.stage.GetPrimAtPath(path)
        if not prim:
            return
        UsdGeom.Imageable(prim).MakeInvisible()
        if self.deactivate_on_remove:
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

    def set_visible_many(self, paths: Iterable[str], visible: bool) -> int:
        """Show/hide for the pool's view cull (visibility only; the prim stays composed and keeps its pose)."""
        changed = 0
        with Sdf.ChangeBlock():
            for p in paths:
                prim = self.stage.GetPrimAtPath(p)
                if not prim:
                    continue
                img = UsdGeom.Imageable(prim)
                hidden = img.ComputeVisibility() == UsdGeom.Tokens.invisible
                if hidden == (not visible):
                    continue
                if visible:
                    img.MakeVisible()
                else:
                    img.MakeInvisible()
                changed += 1
        return changed

    def flush(self) -> None:
        """Nothing to flush: every batch is its own `Sdf.ChangeBlock` and USD composes writes immediately."""


@dataclass
class _FabricSkelHandles:
    """The Fabric attributes of one walker: the root local matrix and the two joint arrays (spike S4)."""

    path: str
    body: str
    root: object | None                          # usdrt `_localMatrix` (OmniHydra)
    rotations: object | None                     # usdrt `UsdSkel.Animation` rotations attribute
    translations: object | None
    last_matrix: tuple | None = None
    last_rot: np.ndarray | None = None
    last_trans: np.ndarray | None = None


@dataclass
class _Record:
    """The latest values the pool sent for one walker (the Fabric writer combines them at flush)."""

    pos: tuple = (0.0, 0.0, 0.0)
    quat: tuple = (0.0, 0.0, 0.0, 1.0)
    scale: tuple = (1.0, 1.0, 1.0)
    rot: np.ndarray | None = None
    trans: np.ndarray | None = None


class FabricSkelWriter(SkelWriter):
    """Spike S4's Kit path: direct USDRT/Fabric Sets for the root matrix and the 66-joint arrays.

    The prim tree, identity (`valdrada:key`), `SemanticsAPI` and the session-layer authoring stay exactly
    `UsdSkelWriter`'s; this writer only changes how the *live* numbers reach the renderer:

    * root: one `Rt.Xformable.CreateLocalMatrixAttr()` Set per walker (S3's stable path; the scale is folded into the
      matrix, because a Fabric `_localMatrix` replaces the USD `translate/orient/scale` composition for that prim).
    * joints: `usdrt.UsdSkel.Animation.CreateRotationsAttr()/CreateTranslationsAttr()` Sets with
      `usdrt.Gf.QuatfArray/Vec3fArray` (no USD composition, no warp, no `Sdf.ChangeBlock`).

    Attach is S3's build-then-attach: `Usd.Stage.Attach(stage_id)` only sees prims that existed when it ran, and a
    newly created reference needs one rendered frame first, so `create_walker` marks the writer dirty and `sync()`
    attaches on the next state (the host calls it after closing the USD edit context). Prims created before an attach
    are drawn at the layer's default pose for their first frame, the same first-draw rule as the vehicles.

    If Fabric does not carry a walker's `SkelAnimation` (or a root), that walker falls back to `UsdSkelWriter` writes
    for the unsupported part; the counters (`anim_usd`, `missing_prims`) say how many. `flush()` closes one tick's
    batch (the pool calls it inside its edit context); Fabric writes do not need the edit context, and `sync()` must
    run outside it.
    """

    can_write_instanceable = False
    refresh_paint_on_reuse = True

    def __init__(self, stage: Usd.Stage, walkers_dir: str | Path, *, stage_id: int | None = None, log=None):
        self.stage = stage
        self.walkers_dir = Path(walkers_dir)
        self.usd = UsdSkelWriter(stage, self.walkers_dir, log=log)
        self.stage_id = stage_id
        self.log = log or (lambda msg: None)
        self._ustage = None
        self._pending_attach = True
        self._dirty_at = -1
        self._renders = 0
        self._attach_failures = 0
        self._handles: dict[str, _FabricSkelHandles] = {}
        self._order: list[str] = []
        self._bodies: dict[str, str] = {}
        self._active: set[str] = set()
        self._records: dict[str, _Record] = {}
        self._touched: set[str] = set()
        self._rehydrate: set[str] = set()
        self.stats = {"fabric_root": 0, "fabric_skel": 0, "usd_root": 0, "usd_skel": 0, "skipped": 0}
        self.attach_count = 0
        self.attach_ms = 0.0
        self.sync_ms = 0.0
        self.missing_prims = 0
        self.anim_usd = 0
        self.reuse_ok = 0
        self.reuse_fallbacks = 0
        self._fabric_writes = 0
        # --stream: hide a walker Fabric holds by parking its root far under the ground (a Fabric Set) instead of a USD visibility
        # edit (~40 ms of the next app.update per walker) and keep its Fabric handles across a slot's reuse.
        self.park_on_remove = False
        self._parked: set[str] = set()
        self._park_pending: set[str] = set()

    @property
    def writes(self) -> int:
        return self.usd.writes + self._fabric_writes

    # ---------------------------------------------------------------- prims
    def asset_for(self, body: str) -> str:
        return self.usd.asset_for(body)

    def create_walker(self, path: str, body: str) -> None:
        known = path in self._bodies
        layer_name = Path(self.usd.asset_for(body)).stem
        same_body = self._bodies.get(path) == layer_name
        was_parked = path in self._parked
        self.usd.create_walker(path, body)
        self._bodies[path] = layer_name
        if path not in self._order:
            self._order.append(path)
        self._active.add(path)
        self._records.setdefault(path, _Record())
        if was_parked and same_body and path in self._handles:
            self._unpark(path)                   # parked by a Fabric Set: the prim never left Fabric, no rehydrate, no USD write
            return
        self._parked.discard(path)
        self._park_pending.discard(path)
        self._handles.pop(path, None)
        if known:
            self._rehydrate.add(path)            # the Fabric snapshot may still hold a reactivated prim
        else:
            self._pending_attach = True
            self._dirty_at = self._renders

    def remove(self, path: str) -> None:
        self._active.discard(path)
        self._touched.discard(path)
        h = self._handles.get(path) if self._ustage is not None else None
        if self.park_on_remove and h is not None and h.root is not None:
            self._parked.add(path)               # the prim stays composed and visible; a Fabric Set moves it away (flush)
            self._park_pending.add(path)
            return
        self.usd.remove(path)

    def set_visible_many(self, paths: Iterable[str], visible: bool) -> int:
        """The pool's view cull. With `park_on_remove` a walker Fabric holds is hidden by moving its root far under the ground
        and shown by writing its record again (a USD visibility edit costs ~40 ms of the next app.update per walker)."""
        if not self.park_on_remove:
            return self.usd.set_visible_many(paths, visible)
        changed, usd_paths = 0, []
        for p in paths:
            h = self._handles.get(p) if self._ustage is not None else None
            if visible:
                if p in self._parked:
                    self._unpark(p)
                    rec = self._records.get(p)
                    if h is not None and rec is not None:
                        wrote = self._write_root(h, rec)
                        if h.rotations is not None:
                            wrote += self._write_skel(h, rec)
                        self._fabric_writes += wrote
                    changed += 1
                else:
                    usd_paths.append(p)
            elif p in self._parked:
                continue
            elif h is not None and h.root is not None:
                self._parked.add(p)
                self._park_pending.add(p)
                changed += 1
            else:
                usd_paths.append(p)
        if usd_paths:
            changed += self.usd.set_visible_many(usd_paths, visible)
        self._flush_park()
        return changed

    def handles(self, path: str) -> _FabricSkelHandles | None:
        return self._handles.get(path)

    def read_root_matrix(self, path: str):
        """The root `_localMatrix` read back from Fabric (row-vector 4x4), or None."""
        h = self._handles.get(path)
        if h is None or h.root is None:
            return None
        try:
            m = h.root.Get()
            return [[float(m[r][c]) for c in range(4)] for r in range(4)]
        except Exception:  # noqa: BLE001
            return None

    # ---------------------------------------------------------------- batching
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
        for i, key in enumerate(keys):
            if key not in self._records:
                self._records[key] = _Record()
            rec = self._records[key]
            rec.pos = (float(pos[i, 0]), float(pos[i, 1]), float(pos[i, 2]))
            rec.quat = (float(quat[i, 0]), float(quat[i, 1]), float(quat[i, 2]), float(quat[i, 3]))
            self._touched.add(key)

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
        no_fabric = []
        for i, key in enumerate(keys):
            rec = self._records.setdefault(key, _Record())
            rec.scale = (float(arr[i, 0]), float(arr[i, 1]), float(arr[i, 2]))
            self._touched.add(key)
            if key not in self._handles:
                no_fabric.append(i)
        if no_fabric:
            # The first frames (and a Fabric-less fallback) come from USD: author the real record scale there once.
            self.usd.set_walker_scales([keys[i] for i in no_fabric], arr[no_fabric])

    def set_skel(self, paths_or_indices: Sequence, rotations, translations) -> None:
        keys = _resolve_keys(self._order, paths_or_indices)
        n = len(keys)
        if n == 0:
            return
        rot = np.ascontiguousarray(rotations, dtype=np.float32).reshape(n, JOINTS, 4)
        trans = np.ascontiguousarray(translations, dtype=np.float32).reshape(n, JOINTS, 3)
        for i, key in enumerate(keys):
            rec = self._records.setdefault(key, _Record())
            rec.rot = rot[i]
            rec.trans = trans[i]
            self._touched.add(key)

    def flush(self) -> None:
        """Write this tick's touched walkers: direct Fabric Sets where attached, plain USD where not."""
        self._flush_park()
        if not self._touched:
            return
        touched = sorted(self._touched)
        self._touched.clear()
        if self._ustage is None:
            # No attach yet: author this tick through plain USD so the first drawn frame is the real pose (and the
            # attach then snapshots it); sync() replays the latest record into Fabric after the attach.
            roots = [p for p in touched if p in self._records]
            skel = [p for p in roots if self._records[p].rot is not None]
            if roots:
                self._usd_batch(roots, skel)
            return
        usd_root, usd_skel = [], []
        for path in touched:
            if path in self._parked:                 # keeps its parking pose; the record is current for when it is shown
                continue
            rec = self._records.get(path)
            if rec is None:
                continue
            h = self._handles.get(path)
            if h is None:
                usd_root.append(path)
                if rec.rot is not None:
                    usd_skel.append(path)
                continue
            wrote = self._write_root(h, rec)
            if h.rotations is None:
                if rec.rot is not None:
                    usd_skel.append(path)
            else:
                wrote += self._write_skel(h, rec)
            if wrote:
                self._fabric_writes += wrote
        if usd_root:
            self._usd_batch(usd_root, usd_skel)
        self._rehydrate.discard("")                  # keep the set small across ticks

    def _usd_batch(self, root_paths: list[str], skel_paths: list[str]) -> None:
        recs = [self._records[p] for p in root_paths]
        pos = np.asarray([r.pos for r in recs], dtype=np.float64)
        quat = np.asarray([r.quat for r in recs], dtype=np.float64)
        self.usd.set_root_poses(root_paths, pos, quat)
        self.stats["usd_root"] += len(root_paths)
        if skel_paths:
            rot = np.stack([self._records[p].rot for p in skel_paths], axis=0)
            trans = np.stack([self._records[p].trans for p in skel_paths], axis=0)
            self.usd.set_skel(skel_paths, rot, trans)
            self.stats["usd_skel"] += len(skel_paths)

    def _write_root(self, h: _FabricSkelHandles, rec: _Record) -> int:
        if h.root is None:
            return 0
        from usdrt import Gf as UGf
        m = _root_matrix(rec.pos, rec.quat, rec.scale)
        key = tuple(m.reshape(-1).tolist())
        if key == h.last_matrix:
            return 0
        h.root.Set(UGf.Matrix4d(*key))
        h.last_matrix = key
        self.stats["fabric_root"] += 1
        return 1

    def _write_skel(self, h: _FabricSkelHandles, rec: _Record) -> int:
        if rec.rot is None or rec.trans is None:
            return 0
        from usdrt import Vt as UVt
        wrote = 0
        if h.last_rot is None or not np.array_equal(rec.rot, h.last_rot):
            h.rotations.Set(UVt.QuatfArray(np.ascontiguousarray(rec.rot, dtype=np.float32)))
            h.last_rot = rec.rot.copy()
            wrote += 1
        if h.last_trans is None or not np.array_equal(rec.trans, h.last_trans):
            h.translations.Set(UVt.Vec3fArray(np.ascontiguousarray(rec.trans, dtype=np.float32)))
            h.last_trans = rec.trans.copy()
            wrote += 1
        if wrote:
            self.stats["fabric_skel"] += 1
        return wrote

    # ---------------------------------------------------------------- Fabric attach
    def sync(self) -> None:
        """After the host's USD edit context: rehydrate/attach and replay the current record for every walker."""
        t0 = time.perf_counter()
        if self._ustage is not None and self._rehydrate and not self._pending_attach:
            self._rehydrate_handles()
        if (self._ustage is None or self._pending_attach) and self._renders > self._dirty_at:
            self._attach()
            self._replay_current()
            self._park_pending.update(p for p in self._parked if p in self._handles)   # a fresh attach resets the Fabric values
        self._flush_park()
        self.sync_ms = (time.perf_counter() - t0) * 1000.0

    # ---------------------------------------------------------------- parking (--stream)
    PARK_MATRIX = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, -5000.0, 0.0, 1.0)

    def _flush_park(self) -> None:
        """Move the parked walkers' roots far under the ground: one Fabric Set each, no USD edit."""
        if not self._park_pending or self._ustage is None:
            return
        from usdrt import Gf as UGf
        for path in sorted(self._park_pending):
            h = self._handles.get(path)
            if h is None or h.root is None:
                self.usd.remove(path)                      # Fabric has no handle for it: the USD visibility fallback
                self._parked.discard(path)
                continue
            if h.last_matrix != self.PARK_MATRIX:
                h.root.Set(UGf.Matrix4d(*self.PARK_MATRIX))
                h.last_matrix = self.PARK_MATRIX
                self._fabric_writes += 1
        self._park_pending.clear()

    def _unpark(self, path: str) -> None:
        self._parked.discard(path)
        self._park_pending.discard(path)
        h = self._handles.get(path)
        if h is not None:
            h.last_matrix = None

    def attach_pending(self) -> bool:
        """A new walker prim (or a Fabric fallback) is waiting for the attach `sync()` performs."""
        return self._ustage is None or bool(self._pending_attach)

    def needs_render(self) -> bool:
        """True when the pending attach needs the new prims to go through one render first (S3's rule)."""
        return self.attach_pending() and self._renders <= self._dirty_at

    def rendered(self) -> None:
        self._renders += 1

    def _rehydrate_handles(self) -> None:
        missing = 0
        for path in list(self._rehydrate):
            self._rehydrate.discard(path)
            h = self._build_handles(path)
            if h is None:
                missing += 1
                continue
            self._handles[path] = h
            self.reuse_ok += 1
        if missing:
            self.reuse_fallbacks += missing
            self._pending_attach = True
            self._dirty_at = self._renders

    def _attach(self) -> None:
        import omni.usd
        from usdrt import Usd as UUsd

        t0 = time.perf_counter()
        stage_id = self.stage_id
        if stage_id is None:
            stage_id = omni.usd.get_context().get_stage_id()
        self.log(f"walkfabric  : attach #{self.attach_count + 1} start ({len(self._active)} active)")
        self._ustage = UUsd.Stage.Attach(stage_id)
        self._handles.clear()
        self._rehydrate.clear()
        missing = []
        anim_usd = 0
        for path in self._order:
            if path not in self._active and path not in self._parked:
                continue
            h = self._build_handles(path)
            if h is None:
                missing.append(path)
                continue
            if h.rotations is None:
                anim_usd += 1
            self._handles[path] = h
        self._pending_attach = bool(missing)
        self._missing = missing
        self.missing_prims = len(missing)
        self.anim_usd = anim_usd
        self.attach_count += 1
        self.attach_ms = (time.perf_counter() - t0) * 1000.0
        self.log(f"walkfabric  : attach #{self.attach_count} done: {len(self._handles)} prims "
                 f"({self.attach_ms:.0f} ms); no root {len(missing)}, joint arrays via USD {anim_usd}")
        if missing:
            self._attach_failures += 1

    def _build_handles(self, path: str) -> _FabricSkelHandles | None:
        from usdrt import Rt as URt, Sdf as USdf
        prim = self._ustage.GetPrimAtPath(USdf.Path(path))
        if prim is None or not prim.IsValid():
            return None
        root = URt.Xformable(prim).CreateLocalMatrixAttr()
        rotations = translations = None
        anim = self._ustage.GetPrimAtPath(USdf.Path(f"{path}/Anim"))
        if anim is not None and anim.IsValid():
            try:
                animation = UsdSkelAnimation(anim)
                rotations = animation.CreateRotationsAttr()
                translations = animation.CreateTranslationsAttr()
            except Exception as exc:  # noqa: BLE001
                self.log(f"walkfabric  : {path}/Anim has no usdrt UsdSkel.Animation ({exc!r})")
        return _FabricSkelHandles(path=path, body=self._bodies.get(path, ""), root=root,
                                  rotations=rotations, translations=translations)

    def _replay_current(self) -> None:
        """After an attach, publish the latest record for every active walker (the buffered first tick)."""
        usd_root, usd_skel = [], []
        for path in self._order:
            if path not in self._active:
                continue
            rec = self._records.get(path)
            if rec is None:
                continue
            h = self._handles.get(path)
            if h is None:
                usd_root.append(path)
                if rec.rot is not None:
                    usd_skel.append(path)
                continue
            if self._write_root(h, rec):
                self._fabric_writes += 1
            if h.rotations is None:
                if rec.rot is not None:
                    usd_skel.append(path)
            else:
                self._fabric_writes += self._write_skel(h, rec)
        if usd_root:
            self._usd_batch(usd_root, usd_skel)


# ---------------------------------------------------------------- helpers
def UsdSkelAnimation(prim):
    """`usdrt.UsdSkel.Animation` on a Fabric prim (imported lazily: usd-core on the host has no usdrt)."""
    from usdrt import UsdSkel as _UUsdSkel
    return _UUsdSkel.Animation(prim)

def _root_matrix(pos, quat, scale) -> np.ndarray:
    """The walker root's row-vector local matrix: p' = p * S * R(q) * T (USD's [translate, orient, scale] order)."""
    x, y, z, w = (float(v) for v in quat)
    xx, yy, zz = x * x, y * y, z * z
    wx, wy, wz = w * x, w * y, w * z
    xy, xz, yz = x * y, x * z, y * z
    m = np.eye(4, dtype=np.float64)
    m[0, 0] = 1.0 - 2.0 * (yy + zz)
    m[1, 0] = 2.0 * (xy - wz)
    m[2, 0] = 2.0 * (xz + wy)
    m[0, 1] = 2.0 * (xy + wz)
    m[1, 1] = 1.0 - 2.0 * (xx + zz)
    m[2, 1] = 2.0 * (yz - wx)
    m[0, 2] = 2.0 * (xz - wy)
    m[1, 2] = 2.0 * (yz + wx)
    m[2, 2] = 1.0 - 2.0 * (xx + yy)
    sx, sy, sz = (float(v) for v in scale)
    m[0, :3] *= sx
    m[1, :3] *= sy
    m[2, :3] *= sz
    m[3, :3] = (float(pos[0]), float(pos[1]), float(pos[2]))
    return m

def _find_op(xf: UsdGeom.Xformable, op_type):
    """The first authored xform op of `op_type` (USD 22.11, Kit 106.5, has no GetTranslateOp/GetOrientOp)."""
    for op in xf.GetOrderedXformOps():
        if op.GetOpType() == op_type:
            return op
    return None

def _resolve_keys(order: list[str], paths_or_indices: Iterable) -> list[str]:
    """Prim paths, or ints indexing creation order (what the pool's slot indices mean)."""
    keys = list(paths_or_indices)
    if not keys:
        return []
    if isinstance(keys[0], (int, np.integer)):
        return [order[int(i)] for i in keys]
    return [str(k) for k in keys]
