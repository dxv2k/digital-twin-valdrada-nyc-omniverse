"""Pose writers for the vehicle pools: the abstract `PoseWriter` and the plain-USD `UsdWriter` (M1).

The pool (`pools.py`) owns the mapping from the core's ATRK records to prims and the semantics/paint policy; a writer
owns one thing only: writing a pose into an already-created prim as fast as the host allows. The split exists because
spike S3 (tools/usd/omniverse/spikes/s3_report.md) measured that plain USD writes are ~13x over M1's 10 ms budget in
Kit, and the only crash-free fast path is direct USDRT/Fabric attribute Sets (`FabricWriter`, section 9.6 of the report).
`UsdWriter` remains the plain-USD writer the host check uses; `FabricWriter` is the Kit path.

Frames and units, fixed by out/usd/vehicles/README.md and docs/specs/actor-tracks.md:

* Positions are metres in the tile frame: x east, y up, z south, footprint origin on the ground.
* Quaternions are (x, y, z, w) in the tile frame; the prototype model faces +z with its left at +x, so a record's
  quaternion applies with no fixed turn.
* Wheel spin and steer are radians; spin is the record's absolute, wrapped wheel angle; steer is + to the left.
* `set_lamps` takes the ATRK lamp byte (bit 0 head, 1 tail, 2 brake, 3 left blinker, 4 right blinker, 5 siren).

`UsdWriter` writes into `stage`'s current edit target (in Kit, the session layer; on the host, the in-memory root
layer), so the exported prototype layers are never modified. Wheel and lamp values live on prims composed from the
prototype reference; USD lets an opinion be authored for them in a stronger layer ("over" prims), which is what this
writer does.

Standard library, numpy and pxr (usd-core on the host, the same USD Python API inside Kit 106.5).
"""
from __future__ import annotations

import abc
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

# ATRK vehicle record's lamp byte (core/tracks/format.mjs, core/tracks/recorder.mjs L.*).
LAMP_HEAD = 1
LAMP_TAIL = 2
LAMP_BRAKE = 4
LAMP_BLINKL = 8
LAMP_BLINKR = 16
LAMP_SIREN = 32

# Wheel Xform names of out/usd/vehicles/<kind>.usda, front axle first (the README's naming).
WHEEL_ORDER = ("W_FL", "W_FR", "W_RL", "W_RR", "W_RL2", "W_RR2")
FRONT_WHEELS = 2                 # wheel_spin / wheel_steer entries that get the steer angle
LAMP_ROLES = ("Head", "Tail", "BlinkerFL", "BlinkerFR", "BlinkerRL", "BlinkerRR",
              "SirenRed", "SirenBlue", "Reverse", "Other")

# Internal phase bits the pool's clock adds on top of the ATRK lamp byte: the byte has one siren bit, so the pool
# selects the red or the blue shell (client/src/sim/fleet24.js alternates them at 2.3 Hz).
LAMP_SIREN_RED = 1 << 6
LAMP_SIREN_BLUE = 1 << 7

# Which lamp roles a lamp byte lights. Brake shares the tail shells (vehicles/README.md); reverse has no ATRK bit.
_LAMP_ON = {
    "Head": LAMP_HEAD,
    "Tail": LAMP_TAIL | LAMP_BRAKE,
    "BlinkerFL": LAMP_BLINKL,
    "BlinkerRL": LAMP_BLINKL,
    "BlinkerFR": LAMP_BLINKR,
    "BlinkerRR": LAMP_BLINKR,
    "SirenRed": LAMP_SIREN_RED,
    "SirenBlue": LAMP_SIREN_BLUE,
}

OFF_SCALE = 0.04                 # a lamp that is off: its own colour, 4 % emissive
# Emissive levels relative to the prototype's own lamp colour, from client/src/sim/fleet24.js: head 7.0, brake 6.0,
# tail 1.6, blinkers 6.0 (1.5 Hz), sirens 9.0 (2.3 Hz, alternating). The prototype's lamp colour is its shell colour
# and the material reads displayColor as emissive, so scaling the colour scales the emission.
_LAMP_LEVEL = {"Head": 7.0 / 6.0, "BlinkerFL": 1.0, "BlinkerFR": 1.0, "BlinkerRL": 1.0, "BlinkerRR": 1.0,
               "SirenRed": 9.0 / 6.0, "SirenBlue": 9.0 / 6.0}

def _lamp_scale(role: str, mask: int, off_scale: float) -> float:
    """The emissive scale for one lamp role under a lamp byte (brake overrides the tail's dim level)."""
    if role == "Tail":
        if mask & LAMP_BRAKE:
            return 1.0
        return (1.6 / 6.0) if mask & LAMP_TAIL else off_scale
    if role == "Head":
        return _LAMP_LEVEL["Head"] if mask & LAMP_HEAD else off_scale
    if role.startswith("Blinker"):
        return _LAMP_LEVEL[role] if mask & _LAMP_ON.get(role, 0) else off_scale
    if role.startswith("Siren"):
        return _LAMP_LEVEL[role] if mask & _LAMP_ON.get(role, 0) else off_scale
    if role == "Reverse":
        return off_scale
    return 1.0 if mask & _LAMP_ON.get(role, 0) else off_scale


_LAMP_VALUES: dict[tuple, Vt.Vec3fArray] = {}


def _lamp_value(colour: tuple[float, float, float], scale: float) -> Vt.Vec3fArray:
    """The constant displayColor array of a lens colour at a scale; few distinct values exist, so they are cached."""
    key = (colour, scale)
    value = _LAMP_VALUES.get(key)
    if value is None:
        value = _LAMP_VALUES[key] = Vt.Vec3fArray([Gf.Vec3f(colour[0] * scale, colour[1] * scale, colour[2] * scale)])
    return value


class PoseWriter(abc.ABC):
    """Write vehicle poses, paint and lamp state onto prims the pool created.

    Every method is called on the one thread that owns the stage (in Kit: the main thread, from `pump()`); no method
    is thread-safe. `create_vehicle` must be idempotent for an existing path: it re-activates the prim and rebinds the
    prototype if `proto_kind` differs from the one the prim was created with.
    """

    @abc.abstractmethod
    def create_vehicle(self, path: str, proto_kind: str) -> None:
        """Create (or re-activate and, if needed, rebind) a vehicle Xform at `path` referencing `<proto_kind>.usda`."""

    @abc.abstractmethod
    def remove(self, path: str) -> None:
        """Take the prim out of the drawn scene (the pool keeps the path for reuse)."""

    @abc.abstractmethod
    def set_vehicle_poses(self, paths_or_indices: Sequence, pos, quat, wheel_spin, wheel_steer) -> None:
        """Write one batch of body poses and wheel angles.

        paths_or_indices: prim paths, or ints indexing the writer's creation order.
        pos: (N, 3) float64 metres, tile frame. quat: (N, 4) float64 (x, y, z, w), tile frame.
        wheel_spin: (N, 4) radians, absolute wheel angle in WHEEL_ORDER (a third axle repeats index 2).
        wheel_steer: (N, 2) radians for the front pair, W_FL then W_FR (+ left); rear wheels never steer.
        """

    @abc.abstractmethod
    def set_displaycolor(self, path: str, rgb: Sequence[float]) -> None:
        """Set the Body mesh's constant `primvars:displayColor` (linear RGB) to `rgb`."""

    @abc.abstractmethod
    def set_lamps(self, path: str, mask: int) -> None:
        """Light the lamp roles the ATRK lamp byte selects, dim the rest."""

    @abc.abstractmethod
    def flush(self) -> None:
        """Close the writer's batch (a no-op for UTF-8 USD writes, a Fabric sync for FabricWriter)."""


@dataclass
class _Handles:
    """The attributes of one vehicle prim, resolved once and reused every tick."""

    path: str
    kind: str
    translate: UsdGeom.XformOp
    orient: UsdGeom.XformOp
    body: Usd.Attribute | None
    wheels: list[tuple[Usd.Attribute | None, Usd.Attribute | None]] = field(default_factory=list)
    lamps: dict[str, tuple[Usd.Attribute, tuple[float, float, float]]] = field(default_factory=dict)
    lamp_specs: dict[str, Sdf.AttributeSpec] = field(default_factory=dict)   # the edit layer's spec, after the 1st write
    lamp_scales: dict[str, float] = field(default_factory=dict)              # the scale last written per role
    lens: Usd.Attribute | None = None               # LampLens primvars:displayColor (one value per role), "merged"
    lens_spec: Sdf.AttributeSpec | None = None
    last_pos: tuple | None = None
    last_quat: tuple | None = None
    last_spin: tuple | None = None
    last_steer: tuple | None = None
    lamp_mask: int = -1


def _unit(v: np.ndarray) -> np.ndarray:
    """Row vectors scaled to length 1 (a zero row stays zero)."""
    length = np.linalg.norm(v, axis=1, keepdims=True)
    return v / np.where(length > 0.0, length, 1.0)


# Experiment switch for the lens-stuck-at-night investigation (README_M1.md "Lamp lens stuck after a reuse"): every vehicle of a
# kind shares one LampLens geometry and one cached displayColor array. "baseline" is the shipped behaviour; "unique_offset" moves
# one LampLens point of every vehicle by its own tiny amount (no two vehicles share identical geometry); "attr_set" writes
# every lens value through the attribute (`Usd.Attribute.Set`) from a fresh array of its own, never `spec.default = <shared>`.
LENS_VARIANTS = ("baseline", "unique_offset", "attr_set")
LENS_OFFSET_M = 2e-6                      # per vehicle serial: 2 micrometres, a few float32 steps at lens coordinates


@dataclass
class _Lens:
    """A prototype's lamp lenses merged into one mesh (an anonymous layer, shared by every vehicle of the kind): the
    roles in face order and their own colours; the mesh's displayColor is uniform and indexed (face -> role)."""

    layer: Sdf.Layer
    roles: list[str]
    colours: list[tuple[float, float, float]]
    face_role: np.ndarray                                                    # per face, its role's index
    indices: Vt.IntArray                                                     # the same as the primvar's indices
    values: dict[tuple, Vt.Vec3fArray] = field(default_factory=dict)        # (lamp byte, indexed) -> the values
    arrays: dict[tuple, np.ndarray] = field(default_factory=dict)           # the same as numpy (the source of `values`)
    points: np.ndarray | None = None                                         # the merged mesh's points (float32, N x 3)


class UsdWriter(PoseWriter):
    """Plain pxr USD: one ChangeBlock per pose batch, cached op/attribute handles per prim.

    The prototype's root prim has no xform ops, so every vehicle prim gets `xformOp:translate` (double3) and
    `xformOp:orient` (quatd) appended once; the wheels keep the prototype's authored `rotateY` (steer) then `rotateX`
    (spin) order and are written through over opinions. The interface's wheel angles are radians; `rotateX`/`rotateY`
    are DEGREES, so the writer converts (the prototypes' verification spins in degrees too). Writes whose value is unchanged since the last tick are
    skipped, which makes parked vehicles and standing wheels free after their first tick.

    `instanceable=True` is refused for the wheel path: an instanceable reference composes its subtree once, so a
    per-actor over on `/Wheels/W_FL` has no effect (S3's real-layer run is the spike that would decide this).
    """

    can_write_instanceable = False
    refresh_paint_on_reuse = True          # the over opinion carries the new colour on the next composition

    def __init__(self, stage: Usd.Stage, prototype_dir: str | Path, *, instanceable: bool = False,
                 lamp_off_scale: float = OFF_SCALE, lamp_mode: str = "merged", lens_variant: str = "baseline", log=None):
        if instanceable:
            raise ValueError("UsdWriter cannot write wheel Xforms inside an instanceable reference; "
                             "keep instanceable=False until spike S3 recommends the Fabric path")
        if lamp_mode not in ("merged", "merged_flat", "roles"):
            raise ValueError(f"lamp_mode {lamp_mode!r}: 'merged', 'merged_flat' or 'roles'")
        if lens_variant not in LENS_VARIANTS:
            raise ValueError(f"lens_variant {lens_variant!r}: one of {LENS_VARIANTS}")
        self.stage = stage
        self.prototype_dir = Path(prototype_dir)
        self.instanceable = False
        self.lamp_off_scale = float(lamp_off_scale)
        self.lamp_mode = lamp_mode
        self.lens_variant = lens_variant
        self._lens_serial: dict[str, int] = {}        # vehicle path -> its number (the unique_offset variant)
        self._lens_moved: set[str] = set()            # vehicles whose LampLens point carries an offset right now
        self.log = log or (lambda msg: None)
        self._handles: dict[str, _Handles] = {}
        self._kinds: dict[str, str] = {}
        self._lamp_defaults: dict[str, dict[str, tuple[float, float, float]]] = {}
        self._lens: dict[str, _Lens | None] = {}      # kind -> its merged lens (None: no lamp meshes)
        self._visible: dict[str, bool] = {}          # the visibility this writer last authored per prim
        self._order: list[str] = []
        self.writes = 0

    # ---------------------------------------------------------------- prims
    def prototype_asset(self, proto_kind: str) -> str:
        path = self.prototype_dir / f"{proto_kind}.usda"
        if not path.exists():
            raise FileNotFoundError(f"no vehicle prototype {kind_asset(proto_kind)} under {self.prototype_dir}")
        return str(path)

    def create_vehicle(self, path: str, proto_kind: str) -> None:
        asset = self.prototype_asset(proto_kind)
        prim = self.stage.GetPrimAtPath(path)
        rebound = self._kinds.get(path, proto_kind) != proto_kind
        if not prim:
            prim = UsdGeom.Xform.Define(self.stage, path).GetPrim()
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
        self._ensure_lens(path, proto_kind, rebound or path not in self._kinds)
        # Deactivation expires every cached attribute of the subtree, and a reused prim's lamp values are our own
        # authored off/paint state, not the prototype's defaults: rebuild the handles and read the defaults from the
        # prototype layer, once per kind.
        self._handles.pop(path, None)
        h = self._build_handles(path, proto_kind)
        if path not in self._order:
            self._order.append(path)
        self._handles[path] = h
        self._kinds[path] = proto_kind
        self._visible[path] = True

    # ---------------------------------------------------------------- the merged lamp lens
    def _lens_for(self, kind: str) -> _Lens | None:
        """The kind's lamp lenses merged into one mesh, built once per kind into an anonymous layer: the role meshes'
        points (prototype frame), faces and vertex normals in LAMP_ROLES order, and a uniform displayColor indexed by
        face (one value per role, the off level)."""
        if kind in self._lens:
            return self._lens[kind]
        proto = Usd.Stage.Open(self.prototype_asset(kind))
        lamps = proto.GetDefaultPrim().GetChild("Lamps")
        defaults = self._lamp_colours(kind)
        roles, colours, pts, nrm, counts, idx, face_role = [], [], [], [], [], [], []
        offset = 0
        for role in LAMP_ROLES:
            prim = lamps.GetChild(role) if lamps else None
            if not prim or not prim.IsA(UsdGeom.Mesh):
                continue
            mesh = UsdGeom.Mesh(prim)
            p = np.asarray(mesh.GetPointsAttr().Get() or [], dtype=np.float64).reshape(-1, 3)
            c = np.asarray(mesh.GetFaceVertexCountsAttr().Get() or [], dtype=np.int32)
            if not len(p) or not len(c):
                continue
            m = np.array(UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default()), dtype=np.float64)
            m_normal = np.linalg.inv(m[:3, :3]).T          # row vectors: points go by M, normals by the inverse transpose
            n = mesh.GetNormalsAttr().Get()
            n = (np.asarray(n, dtype=np.float64).reshape(-1, 3) if n is not None and len(n) == len(p)
                 and mesh.GetNormalsInterpolation() == UsdGeom.Tokens.vertex else None)
            value = prim.GetAttribute("primvars:displayColor").Get()
            colour = defaults.get(role) or (tuple(float(v) for v in value[0]) if value else (1.0, 1.0, 1.0))
            k = len(roles)
            roles.append(role)
            colours.append(colour)
            pts.append(p @ m[:3, :3] + m[3, :3])
            nrm.append(None if n is None else _unit(n @ m_normal))
            counts.append(c)
            idx.append(np.asarray(mesh.GetFaceVertexIndicesAttr().Get(), dtype=np.int32) + offset)
            face_role.append(np.full(len(c), k, dtype=np.int32))
            offset += len(p)
        if not roles:
            self._lens[kind] = None
            return None
        layer = Sdf.Layer.CreateAnonymous(f"valdrada_lens_{kind}.usda")
        stage = Usd.Stage.Open(layer)
        mesh = UsdGeom.Mesh.Define(stage, "/LampLens")
        points = Vt.Vec3fArray.FromNumpy(np.concatenate(pts).astype(np.float32))
        mesh.CreatePointsAttr(points)
        mesh.CreateExtentAttr(UsdGeom.Mesh.ComputeExtent(points))
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.concatenate(counts)))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(np.concatenate(idx)))
        if all(n is not None for n in nrm):
            mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(np.concatenate(nrm).astype(np.float32)))
            mesh.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
        mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
        mesh.CreateOrientationAttr(UsdGeom.Tokens.rightHanded)
        mesh.CreateDoubleSidedAttr(False)
        face_role = np.concatenate(face_role)
        lens = _Lens(layer=layer, roles=roles, colours=colours, face_role=face_role,
                     indices=Vt.IntArray.FromNumpy(face_role), points=np.concatenate(pts).astype(np.float32))
        pv = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("displayColor", Sdf.ValueTypeNames.Color3fArray,
                                                     UsdGeom.Tokens.uniform)
        pv.Set(self._lens_value(lens, 0, indexed=True))
        pv.SetIndices(lens.indices)
        self._lens[kind] = lens
        return lens

    def _lens_value(self, lens: _Lens, mask: int, indexed: bool | None = None) -> Vt.Vec3fArray:
        """The LampLens displayColor for a lamp byte: one value per role (indexed), or per face ("merged_flat")."""
        indexed = self.lamp_mode != "merged_flat" if indexed is None else indexed
        key = (mask, indexed)
        value = lens.values.get(key)
        if value is None:
            value = lens.values[key] = Vt.Vec3fArray.FromNumpy(self._lens_array(lens, mask, indexed))
        return value

    def _lens_array(self, lens: _Lens, mask: int, indexed: bool) -> np.ndarray:
        key = (mask, indexed)
        arr = lens.arrays.get(key)
        if arr is None:
            per_role = np.array([[c * _lamp_scale(role, mask, self.lamp_off_scale) for c in colour]
                                 for role, colour in zip(lens.roles, lens.colours)], dtype=np.float32)
            arr = lens.arrays[key] = per_role if indexed else per_role[lens.face_role]
        return arr

    def _ensure_lens(self, path: str, kind: str, fresh: bool) -> None:
        """The vehicle's own LampLens: a copy of the kind's merged lens spec (Sdf.CopySpec shares the arrays) bound to
        the vehicle's Lamp material, shown in the merged modes with the role meshes (Lamps) hidden, and the reverse in
        "roles" mode. Re-copied when the prim is new or changes kind."""
        lens = self._lens_for(kind)
        lens_path = f"{path}/LampLens"
        layer = self.stage.GetEditTarget().GetLayer()
        if fresh or not self.stage.GetPrimAtPath(lens_path):
            if layer.GetPrimAtPath(lens_path):
                self.stage.RemovePrim(lens_path)
            if lens is None:
                return
            Sdf.CopySpec(lens.layer, "/LampLens", layer, lens_path)
            prim = self.stage.GetPrimAtPath(lens_path)
            material = UsdShade.Material(self.stage.GetPrimAtPath(f"{path}/Materials/Lamp"))
            if material:
                UsdShade.MaterialBindingAPI.Apply(prim).Bind(material)
            else:
                self.log(f"writer: {path} has no Materials/Lamp; LampLens unbound")
            self._lens_moved.discard(path)
            self._apply_lens_points(path, lens)
        self._show_lens(path, lens)

    def _apply_lens_points(self, path: str, lens: _Lens | None) -> None:
        """The lens-variant geometry of a vehicle's LampLens: with "unique_offset" one point carries this vehicle's own tiny
        offset (no two vehicles share identical lens geometry); in any other variant a moved point goes back to the kind's."""
        prim = self.stage.GetPrimAtPath(f"{path}/LampLens")
        if not prim or lens is None or lens.points is None:
            return
        if self.lens_variant == "unique_offset":
            serial = self._lens_serial.setdefault(path, len(self._lens_serial) + 1)
            pts = lens.points.copy()
            pts[0, 0] += LENS_OFFSET_M * serial
            prim.GetAttribute("points").Set(Vt.Vec3fArray.FromNumpy(pts))
            self._lens_moved.add(path)
        elif path in self._lens_moved:
            prim.GetAttribute("points").Set(Vt.Vec3fArray.FromNumpy(lens.points.copy()))
            self._lens_moved.discard(path)

    def set_lens_variant(self, variant: str) -> None:
        """Switch every vehicle to a lens experiment variant (LENS_VARIANTS); the next set_lamps writes every lens again."""
        if variant not in LENS_VARIANTS:
            raise ValueError(f"lens_variant {variant!r}: one of {LENS_VARIANTS}")
        self.lens_variant = variant
        for path, h in self._handles.items():
            self._apply_lens_points(path, self._lens.get(h.kind))
            h.lamp_mask = -1
            h.lamp_scales.clear()
            h.lens_spec = None

    def _show_lens(self, path: str, lens: _Lens | None) -> None:
        """Visibility and indexing of a vehicle's lamp meshes for the current lamp_mode."""
        merged = self.lamp_mode != "roles" and lens is not None
        lamps = self.stage.GetPrimAtPath(f"{path}/Lamps")
        if lamps:
            UsdGeom.Imageable(lamps).GetVisibilityAttr().Set(UsdGeom.Tokens.invisible if merged
                                                              else UsdGeom.Tokens.inherited)
        prim = self.stage.GetPrimAtPath(f"{path}/LampLens")
        if prim and lens is not None:
            UsdGeom.Imageable(prim).GetVisibilityAttr().Set(UsdGeom.Tokens.inherited if merged
                                                             else UsdGeom.Tokens.invisible)
            indices = prim.GetAttribute("primvars:displayColor:indices")
            if self.lamp_mode == "merged_flat":
                indices.Block()
            else:
                indices.Set(lens.indices)

    def set_lamp_mode(self, mode: str) -> None:
        """Switch every vehicle between the merged lens ("merged": indexed per-role values, "merged_flat": per-face
        values) and the per-role lens meshes ("roles"); the next set_lamps writes every lamp again (the A/B control of
        check_actors_parity's lamp sections)."""
        if mode not in ("merged", "merged_flat", "roles"):
            raise ValueError(f"lamp_mode {mode!r}")
        self.lamp_mode = mode
        for path, h in self._handles.items():
            self._show_lens(path, self._lens.get(h.kind))
            h.lamp_mask = -1
            h.lamp_scales.clear()
            h.lens_spec = None

    def remove(self, path: str) -> None:
        """Hide with `visibility` (not deactivation): the prim stays composed, so Fabric keeps it and a reuse is a
        show + pose/paint write with no scene re-sync (S3: a new prim needs an attach, an existing one does not)."""
        prim = self.stage.GetPrimAtPath(path)
        if not prim:
            return
        if not prim.IsActive():
            prim.SetActive(True)
        UsdGeom.Imageable(prim).MakeInvisible()
        self._visible[path] = False

    def set_visible_many(self, paths: Iterable[str], visible: bool) -> int:
        """Show/hide a batch of existing prims (the pool's view cull); returns the number actually flipped.

        Visibility only, as `remove`, so Fabric keeps the prims and a re-shown prim draws without a re-attach. The
        cache mirrors what this writer authored: a prim whose value already matches is skipped.
        """
        want = bool(visible)
        changed = 0
        for path in paths:
            if self._visible.get(path) == want:
                continue
            prim = self.stage.GetPrimAtPath(path)
            if not prim:
                continue
            if not prim.IsActive():
                prim.SetActive(True)
            if want:
                UsdGeom.Imageable(prim).MakeVisible()
            else:
                UsdGeom.Imageable(prim).MakeInvisible()
            self._visible[path] = want
            changed += 1
        return changed

    # ---------------------------------------------------------------- handles
    def _build_handles(self, path: str, kind: str) -> _Handles:
        prim = self.stage.GetPrimAtPath(path)
        xf = UsdGeom.Xformable(prim)
        # USD 22.11 (Kit 106.5) has no GetTranslateOp/GetOrientOp (those arrived later); read the ordered ops instead.
        translate = _find_op(xf, UsdGeom.XformOp.TypeTranslate)
        if translate is None or not translate:             # an absent op comes back empty, not None
            translate = xf.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble)
        orient = _find_op(xf, UsdGeom.XformOp.TypeOrient)
        if orient is None or not orient:
            orient = xf.AddOrientOp(UsdGeom.XformOp.PrecisionDouble)
        body_prim = self.stage.GetPrimAtPath(f"{path}/Body")
        body = body_prim.GetAttribute("primvars:displayColor") if body_prim else None
        if body is None:
            self.log(f"writer: {path} has no /Body primvars:displayColor; per-actor paint is skipped")
        wheels: list[tuple[Usd.Attribute | None, Usd.Attribute | None]] = []
        for name in WHEEL_ORDER:
            wheel = self.stage.GetPrimAtPath(f"{path}/Wheels/{name}")
            if not wheel:
                wheels.append((None, None))
                continue
            spin = wheel.GetAttribute("xformOp:rotateX")
            steer = wheel.GetAttribute("xformOp:rotateY") if WHEEL_ORDER.index(name) < FRONT_WHEELS else None
            wheels.append((spin, steer))
        lamps: dict[str, tuple[Usd.Attribute, tuple[float, float, float]]] = {}
        defaults = self._lamp_colours(kind)
        lamp_root = self.stage.GetPrimAtPath(f"{path}/Lamps")
        for role in LAMP_ROLES:
            role_prim = lamp_root.GetChild(role) if lamp_root else None
            attr = role_prim.GetAttribute("primvars:displayColor") if role_prim else None
            if attr is None:
                continue
            colour = defaults.get(role)
            if colour is None:
                value = attr.Get()
                colour = tuple(float(c) for c in value[0]) if value else (1.0, 1.0, 1.0)
            lamps[role] = (attr, colour)
        if not lamps:
            self.log(f"writer: {path} has no lamp prims under /Lamps")
        lens_prim = self.stage.GetPrimAtPath(f"{path}/LampLens")
        lens = lens_prim.GetAttribute("primvars:displayColor") if lens_prim else None
        return _Handles(path=path, kind=kind, translate=translate, orient=orient, body=body,
                        wheels=wheels, lamps=lamps, lens=lens or None)

    def _lamp_colours(self, kind: str) -> dict[str, tuple[float, float, float]]:
        """The prototype layer's own lamp colours per role: the composed value may be a pooled prim's off state."""
        cached = self._lamp_defaults.get(kind)
        if cached is not None:
            return cached
        out: dict[str, tuple[float, float, float]] = {}
        asset = self.prototype_asset(kind)
        layer = Sdf.Layer.FindOrOpen(asset)
        if layer is not None:
            root = "/" + (layer.defaultPrim or "Vehicle")
            for role in LAMP_ROLES:
                spec = layer.GetPrimAtPath(f"{root}/Lamps/{role}")
                prop = spec.attributes.get("primvars:displayColor") if spec is not None else None
                value = prop.default if prop is not None else None
                if value:
                    out[role] = tuple(float(c) for c in value[0])
        self._lamp_defaults[kind] = out
        return out

    def handles(self, path: str) -> _Handles:
        return self._handles[path]

    # ---------------------------------------------------------------- poses
    def set_vehicle_poses(self, paths_or_indices: Sequence, pos, quat, wheel_spin, wheel_steer) -> None:
        keys = _resolve_keys(self._order, paths_or_indices)
        n = len(keys)
        if n == 0:
            return
        pos = np.asarray(pos, dtype=np.float64).reshape(-1, 3)
        quat = np.asarray(quat, dtype=np.float64).reshape(-1, 4)
        spin = np.asarray(wheel_spin, dtype=np.float64).reshape(-1, 4)
        steer = np.asarray(wheel_steer, dtype=np.float64).reshape(-1, 2)
        if not (len(pos) == len(quat) == len(spin) == len(steer) == n):
            raise ValueError(f"{n} paths but pos {len(pos)}, quat {len(quat)}, spin {len(spin)}, steer {len(steer)}")
        norm = np.linalg.norm(quat, axis=1)
        good = norm > 0.0
        quat = quat.copy()
        quat[good] /= norm[good, None]
        with Sdf.ChangeBlock():
            for i, key in enumerate(keys):
                h = self._handles.get(key)
                if h is None:
                    raise KeyError(f"vehicle prim {key!r} was never created")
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
                s = (float(spin[i, 0]), float(spin[i, 1]), float(spin[i, 2]), float(spin[i, 3]))
                st = (float(steer[i, 0]), float(steer[i, 1]))
                if s != h.last_spin or st != h.last_steer:
                    for j, (spin_attr, steer_attr) in enumerate(h.wheels):
                        if spin_attr is None:
                            continue
                        # the interface is radians; the prototype's xformOp rotateX/rotateY take DEGREES
                        angle = s[j] if j < 4 else s[2]
                        spin_attr.Set(float(np.degrees(angle)))
                        self.writes += 1
                        if steer_attr is not None:
                            steer_attr.Set(float(np.degrees(st[j] if j < 2 else 0.0)))
                            self.writes += 1
                    h.last_spin = s
                    h.last_steer = st

    def set_displaycolor(self, path: str, rgb: Sequence[float]) -> None:
        h = self._handles.get(path)
        if h is None or h.body is None:
            return
        h.body.Set([Gf.Vec3f(float(rgb[0]), float(rgb[1]), float(rgb[2]))])
        self.writes += 1

    def set_lamps(self, path: str, mask: int) -> None:
        """Light the lamp roles of the ATRK byte: one write per vehicle in the merged modes (the LampLens values for
        the byte, cached per (kind, byte)), one per role whose level changed in "roles" mode.

        The first write goes through the USD attribute and creates its spec in the edit layer; later writes set that
        spec's default, the cheaper Sdf path. The caller may wrap many vehicles' calls in one `Sdf.ChangeBlock` (the
        pool does), so Kit processes one change notice per tick.
        """
        h = self._handles.get(path)
        if h is None:
            return
        mask = int(mask) & 0xFF
        if mask == h.lamp_mask:
            return
        layer = self.stage.GetEditTarget().GetLayer()
        lens = self._lens.get(h.kind) if self.lamp_mode != "roles" else None
        if lens is not None and h.lens is not None:
            if self.lens_variant == "attr_set":           # through the attribute, from an array of its own (not the shared one)
                h.lens.Set(Vt.Vec3fArray.FromNumpy(self._lens_array(lens, mask, self.lamp_mode != "merged_flat").copy()))
                h.lens_spec = None
            else:
                value = self._lens_value(lens, mask)
                if h.lens_spec is None:
                    h.lens.Set(value)
                    h.lens_spec = layer.GetAttributeAtPath(h.lens.GetPath())
                else:
                    h.lens_spec.default = value
            self.writes += 1
            h.lamp_mask = mask
            return
        with Sdf.ChangeBlock():
            for role, (attr, colour) in h.lamps.items():
                scale = _lamp_scale(role, mask, self.lamp_off_scale)
                if h.lamp_scales.get(role) == scale:
                    continue
                value = _lamp_value(colour, scale)
                spec = h.lamp_specs.get(role)
                if spec is None:
                    attr.Set(value)
                    spec = layer.GetAttributeAtPath(attr.GetPath())
                    if spec is not None:
                        h.lamp_specs[role] = spec
                else:
                    spec.default = value
                h.lamp_scales[role] = scale
                self.writes += 1
        h.lamp_mask = mask

    def read_lamp(self, path: str, role: str) -> tuple | None:
        """The USD composed lens displayColor of one role as an RGB tuple, or None (the parity check's readback)."""
        h = self._handles.get(path)
        if h is None:
            return None
        lens = self._lens.get(h.kind) if self.lamp_mode != "roles" else None
        if lens is not None and h.lens is not None:
            if role not in lens.roles:
                return None
            value = h.lens.Get()
            k = lens.roles.index(role)
            if self.lamp_mode == "merged_flat":
                k = int(np.argmax(lens.face_role == k))
            return tuple(round(float(c), 4) for c in value[k]) if value is not None and len(value) > k else None
        entry = h.lamps.get(role)
        value = entry[0].Get() if entry is not None else None
        return tuple(round(float(c), 4) for c in value[0]) if value else None

    def flush(self) -> None:
        """Nothing to flush: every batch is its own `Sdf.ChangeBlock` and USD composes writes immediately."""


@dataclass
class _FabricHandles:
    """The Fabric attributes of one pooled vehicle, resolved once per attach and reused every tick."""

    path: str
    kind: str
    body: object                                    # usdrt `_localMatrix` attribute (OmniHydra)
    wheels: list = field(default_factory=list)      # [(name, pivot (3,), _worldPosition, _worldOrientation)]
    last: tuple | None = None                       # (pos tuple, quat wxyz tuple, spin tuple, steer tuple)

class FabricWriter(PoseWriter):
    """The S3 completion-run recipe (tools/usd/omniverse/spikes/s3_report.md section 9.6), no warp anywhere.

    The USD prim stays the identity/semantics/paint carrier (`UsdWriter` authors it), and every rendered transform is
    a direct USDRT/Fabric attribute Set:

    * body root: one `_localMatrix` Set per vehicle (`Rt.Xformable.CreateLocalMatrixAttr`), the local-to-parent matrix
      that participates in the hierarchy, so the referenced Body/Glass/Detail meshes follow it. A root's
      `_worldPosition`/`_worldOrientation` do not propagate to descendants (S3 pitfall 2).
    * wheel Xform children of the reference: `_worldPosition` + `_worldOrientation` (2 Sets per wheel). S3 measured
      that OmniHydra ignores both `_localMatrix` and USD `xformOp:rotateX` on an inline wheel, and only the world
      attributes move it (the 0.22 m probe moved 41.6 px). The world pose is composed here in numpy: the body pose
      times the wheel's prototype pivot, with the wheel's local `Ry(steer) * Rx(spin)`.

    `Usd.Stage.Attach(stage_id)` snapshots the prim tree: prims created after an attach are not in Fabric (S3 section
    9.6 pitfall 1), so `create_vehicle` marks the writer dirty and the next pose batch re-attaches before writing. That
    is also the repaint path: a recycled prim is reactivated by `UsdWriter.create_vehicle`, its new `displayColor` is
    authored before the attach, and the fresh Fabric composition is drawn with that paint on its first frame. Any
    warp/`XFormPrim` path is deliberately absent: S3 measured that it deadlocks a following `app.update()` and
    SIGSEGVs in long `rep.orchestrator.step` loops.

    The per-tick sequence stays `set_vehicle_poses` (+ paint/lamp USD writes) -> `rep.orchestrator.step(
    rt_subframes=2)` from the capture side; this class never calls `app.update()` except in the bounded attach retry.

    Lamps stay USD writes (`UsdWriter.set_lamps`, one merged-lens write per vehicle): a Fabric Set of a lens
    `primvars:displayColor` reaches Fabric in the same state and never the image (Lamps2, the parity check's readback;
    OmniHydra's fast scene delegate takes transforms from Fabric, primvars from USD).
    """

    can_write_instanceable = False
    refresh_paint_on_reuse = True                  # reactivation + re-attach recomposes the prim's paint

    def __init__(self, stage: Usd.Stage, prototype_dir: str | Path, *, stage_id: int | None = None,
                 lamp_off_scale: float = OFF_SCALE, log=None):
        self.stage = stage
        self.prototype_dir = Path(prototype_dir)
        self.usd = UsdWriter(stage, self.prototype_dir, instanceable=False, lamp_off_scale=lamp_off_scale,
                             log=log)
        self.stage_id = stage_id                  # None: omni.usd's current stage, read at the first attach
        self.log = log or (lambda msg: None)
        self._ustage = None
        self._pending_attach = True
        self._handles: dict[str, _FabricHandles] = {}
        self._order: list[str] = []
        self._kinds: dict[str, str] = {}
        self._active: set[str] = set()
        self._pivots: dict[str, list[tuple[str, np.ndarray]]] = {}
        self._batches: list = []                   # pose batches buffered while Fabric has no handles, replayed in order
        self._latest: dict[str, tuple] = {}        # newest pose per path, replayed for every active prim after an attach
        self._rehydrate: set[str] = set()          # re-shown prims to re-resolve without a full re-attach
        # --stream: hide a prim Fabric holds by parking it far under the ground (a Fabric Set) instead of a USD visibility edit
        # (~45 ms of the next app.update per prim: a teleport hides ~1,200 vehicles and shows ~700, 30-60 s in all).
        self.park_on_remove = False
        self.park_pos = (0.0, -5000.0, 0.0)
        self._parked: set[str] = set()
        self._park_pending: set[str] = set()
        self.reuse_ok = 0                          # re-shown prims resolved in the current Fabric snapshot
        self.reuse_fallbacks = 0                   # re-shown prims Fabric had dropped -> full re-attach
        self._renders = 0                          # capture/idle renders since the process started
        self._dirty_at = -1                        # the render count when the newest prim was created
        self._fabric_writes = 0
        self.attach_count = 0
        self.attach_ms = 0.0
        self.missing_prims = 0
        self.sync_ms = 0.0

    @property
    def writes(self) -> int:
        return self.usd.writes + self._fabric_writes

    # ---------------------------------------------------------------- prims (USD side, as UsdWriter)
    def prototype_asset(self, proto_kind: str) -> str:
        return self.usd.prototype_asset(proto_kind)

    def create_vehicle(self, path: str, proto_kind: str) -> None:
        known = path in self._kinds
        same_kind = self._kinds.get(path) == str(proto_kind)
        was_parked = path in self._parked
        self.usd.create_vehicle(path, proto_kind)
        self._kinds[path] = str(proto_kind)
        if path not in self._order:
            self._order.append(path)
        self._active.add(path)
        self._parked.discard(path)
        self._park_pending.discard(path)
        if was_parked and same_kind and path in self._handles:
            self._handles[path].last = None       # parked by a Fabric Set: the prim never left Fabric, the next pose write brings it back
            return
        self._handles.pop(path, None)
        if known:
            # A reused prim was in the last Fabric snapshot; re-resolve it there (S3: the snapshot does not grow,
            # but an existing prim's handles can be re-fetched). If Fabric dropped it, the next batch falls back.
            self._rehydrate.add(path)
        else:
            self._pending_attach = True           # a genuinely new path: only a re-attach can make it visible
            self._dirty_at = self._renders

    def remove(self, path: str) -> None:
        self._active.discard(path)                # not part of a pose batch while hidden
        h = self._handles.get(path) if self._ustage is not None else None
        if self.park_on_remove and h is not None:
            self._parked.add(path)                # the prim stays composed and visible; a Fabric Set moves it away (flush)
            self._park_pending.add(path)
            return
        self.usd.remove(path)                     # visibility only: the prim stays composed in Fabric
        # the Fabric handle is kept: a re-shown prim uses it without an attach (or rehydrates if an attach cleared it)

    def set_displaycolor(self, path: str, rgb: Sequence[float]) -> None:
        # Authored on the USD Body before the next attach, i.e. before the prim's next Fabric composition: S3 measured
        # that paint arriving before the first draw is right, and a re-tint after a draw does not refresh.
        self.usd.set_displaycolor(path, rgb)

    def set_lamps(self, path: str, mask: int) -> None:
        self.usd.set_lamps(path, mask)

    def set_visible_many(self, paths: Iterable[str], visible: bool) -> int:
        """The pool's view cull. Visibility only, so Fabric keeps the prim and a re-shown prim draws without a re-attach.

        With `park_on_remove` (--stream) a prim Fabric holds is hidden by moving it far under the ground and shown by
        writing its pose again (a USD visibility change costs ~45 ms of the next app.update per prim, a Fabric Set ~0).
        The prim stays in `self._active` (its pose keeps being written), exactly as a hidden-but-pooled prim does
        after `remove`; the cull is a rendering decision, not an actor lifecycle change.
        """
        if not self.park_on_remove:
            return self.usd.set_visible_many(paths, visible)
        changed, usd_paths = 0, []
        for p in paths:
            h = self._handles.get(p) if self._ustage is not None else None
            if visible:
                if p in self._parked:
                    self._parked.discard(p)
                    self._park_pending.discard(p)
                    if h is not None:
                        h.last = None
                    changed += 1
                else:
                    usd_paths.append(p)
            elif p in self._parked:
                continue
            elif h is not None:
                self._parked.add(p)
                self._park_pending.add(p)
                changed += 1
            else:
                usd_paths.append(p)
        if usd_paths:
            changed += self.usd.set_visible_many(usd_paths, visible)
        self.flush()
        return changed

    # ---------------------------------------------------------------- Fabric attach and handles
    def sync(self) -> None:
        """Render one frame, then attach (or re-attach after prim creation) and apply the buffered pose batch.

        S3's completion run builds the prims first and attaches after they have been through a render: an attach
        before Fabric's scene delegate has composed new prims is what crashed this client's first M1 attempt (an
        attach in the same call that created 490 references). The calling host does this *after* closing its USD edit
        context, so the update never runs inside an edit target.
        """
        t0 = time.perf_counter()
        # S3: Fabric only sees prims that existed at an attach. Wait for a render of the new prims (the state's own
        # capture renders them once, at the prototype's identity) and attach on the next state. The extra
        # `app.update()` an eager attach needs costs a whole rendered frame (~535 ms measured on this machine).
        if self._pending_attach and self._renders > self._dirty_at:
            self._attach()
            if self._batches:
                batches, self._batches = self._batches, []
                for batch in batches:             # in order: a later batch (a re-shown prim) wins over an older one
                    self._write_batch(*batch)
            self._replay_latest()
            if self._parked:                      # a fresh attach resets Fabric's attributes: every parked prim goes back to its parking pose
                self._park_pending.update(p for p in self._parked if p in self._handles)
        self.flush()
        self.sync_ms = (time.perf_counter() - t0) * 1000.0

    def _replay_latest(self) -> None:
        """Write the newest pose of every active prim after an attach (fresh attributes start at their USD pose)."""
        keys = [p for p in self._order if p in self._active and p in self._latest and p not in self._parked]
        if not keys:
            return
        rows = [self._latest[p] for p in keys]
        pos = np.array([r[0] for r in rows], dtype=np.float64).reshape(-1, 3)
        quat = np.array([r[1] for r in rows], dtype=np.float64).reshape(-1, 4)
        spin = np.array([r[2] for r in rows], dtype=np.float64).reshape(-1, 4)
        steer = np.array([r[3] for r in rows], dtype=np.float64).reshape(-1, 2)
        self._write_batch(keys, pos, quat, spin, steer)

    def attach_pending(self) -> bool:
        """A genuinely new prim is waiting for the re-attach `sync()` performs."""
        return bool(self._pending_attach)

    def needs_render(self) -> bool:
        """True when the pending attach needs the new prims to go through one render first (S3's rule)."""
        return bool(self._pending_attach) and self._renders <= self._dirty_at

    def rendered(self) -> None:
        """The host calls this after every rendered frame (a capture's step or an idle update)."""
        self._renders += 1

    def _rehydrate_handles(self) -> None:
        from usdrt import Rt as URt, Sdf as USdf
        missing = 0
        for path in list(self._rehydrate):
            self._rehydrate.discard(path)
            h = self._build_handles(path, USdf, URt)
            if h is None:
                missing += 1
                continue
            self._handles[path] = h
            self.reuse_ok += 1
        if missing:
            self.reuse_fallbacks += missing
            self._pending_attach = True               # Fabric lost the reactivated prim: full re-attach next sync

    def _attach(self) -> None:
        import omni.usd
        from usdrt import Rt as URt, Sdf as USdf, Usd as UUsd

        t0 = time.perf_counter()
        stage_id = self.stage_id
        if stage_id is None:
            stage_id = omni.usd.get_context().get_stage_id()
        self.log(f"fabric     : attach #{self.attach_count + 1} start ({len(self._active)} active, "
                 f"{len(self._order)} known)")
        self._ustage = UUsd.Stage.Attach(stage_id)
        self._pending_attach = False
        self._handles.clear()
        self._rehydrate.clear()
        missing: list[str] = []
        for path in self._order:
            if path not in self._active and path not in self._parked:
                continue
            h = self._build_handles(path, USdf, URt)
            if h is None:
                missing.append(path)
            else:
                self._handles[path] = h
            if len(self._handles) and len(self._handles) % 100 == 0:
                self.log(f"fabric     : attach #{self.attach_count + 1} resolved {len(self._handles)} prims")
        self._pending_attach = bool(missing)
        self.missing_prims = len(missing)
        self.attach_count += 1
        self.attach_ms = (time.perf_counter() - t0) * 1000.0
        if missing:
            self.log(f"fabric     : {len(missing)} of {len(self._active)} active prims not in Fabric after attach "
                     f"({self.attach_ms:.0f} ms); retrying next tick")
        else:
            self.log(f"fabric     : attach #{self.attach_count} done: {len(self._handles)} prims "
                     f"({self.attach_ms:.0f} ms)")

    def _build_handles(self, path: str, USdf, URt) -> _FabricHandles | None:
        from usdrt import Gf as UGf
        prim = self._ustage.GetPrimAtPath(USdf.Path(path))
        if prim is None or not prim.IsValid():
            return None
        kind = self._kinds[path]
        body = URt.Xformable(prim).CreateLocalMatrixAttr()
        wheels = []
        for name, pivot in self._kind_pivots(kind):
            wprim = self._ustage.GetPrimAtPath(USdf.Path(f"{path}/Wheels/{name}"))
            if wprim is None or not wprim.IsValid():
                continue
            xf = URt.Xformable(wprim)
            # a fresh attach makes fresh Fabric attributes; Create returns the existing one if it is already there
            xf.CreateWorldPositionAttr(UGf.Vec3d(0.0, 0.0, 0.0))
            xf.CreateWorldOrientationAttr(UGf.Quatf(1.0, 0.0, 0.0, 0.0))
            pos_attr = wprim.GetAttribute("_worldPosition")
            orient_attr = wprim.GetAttribute("_worldOrientation")
            wheels.append((name, pivot, pos_attr, orient_attr))
        return _FabricHandles(path=path, kind=kind, body=body, wheels=wheels)

    def _kind_pivots(self, kind: str) -> list[tuple[str, np.ndarray]]:
        """The prototype's wheel pivots (body frame, ATRK +Z forward), read once per kind from the prototype layer."""
        cached = self._pivots.get(kind)
        if cached is not None:
            return cached
        out: list[tuple[str, np.ndarray]] = []
        layer = Sdf.Layer.FindOrOpen(self.prototype_asset(kind))
        if layer is not None:
            root = "/" + (layer.defaultPrim or "Vehicle")
            for name in WHEEL_ORDER:
                spec = layer.GetPrimAtPath(f"{root}/Wheels/{name}")
                prop = spec.attributes.get("xformOp:translate") if spec is not None else None
                value = prop.default if prop is not None else None
                pivot = np.array([float(c) for c in value], dtype=np.float64) if value else np.zeros(3)
                out.append((name, pivot))
        if not out:
            self.log(f"fabric     : {kind} has no wheel pivots in its prototype layer")
        self._pivots[kind] = out
        return out

    # ---------------------------------------------------------------- per-tick pose writes
    def set_vehicle_poses(self, paths_or_indices: Sequence, pos, quat, wheel_spin, wheel_steer) -> None:
        keys = _resolve_keys(self._order, paths_or_indices)
        n = len(keys)
        if n == 0:
            return
        pos = np.asarray(pos, dtype=np.float64).reshape(-1, 3)
        quat = np.asarray(quat, dtype=np.float64).reshape(-1, 4)
        spin = np.asarray(wheel_spin, dtype=np.float64).reshape(-1, 4)
        steer = np.asarray(wheel_steer, dtype=np.float64).reshape(-1, 2)
        if not (len(pos) == len(quat) == len(spin) == len(steer) == n):
            raise ValueError(f"{n} paths but pos {len(pos)}, quat {len(quat)}, spin {len(spin)}, steer {len(steer)}")
        for j, key in enumerate(keys):
            # A re-attach creates fresh Fabric attributes: sync() must replay the newest pose of EVERY active prim,
            # not only this tick's changed batch, or a prim skipped as unchanged reverts to its USD pose.
            self._latest[key] = (pos[j].copy(), quat[j].copy(), spin[j].copy(), steer[j].copy())
        if self._ustage is not None and self._rehydrate and not self._pending_attach:
            self._rehydrate_handles()
        if self._ustage is None or self._pending_attach:
            self._batches.append((keys, pos, quat, spin, steer))   # replayed by sync() after the attach
            return
        self._write_batch(keys, pos, quat, spin, steer)

    def _write_batch(self, keys, pos, quat, spin, steer, park: bool = False) -> None:
        norm = np.linalg.norm(quat, axis=1)
        good = norm > 0.0
        quat = quat.copy()
        quat[good] /= norm[good, None]
        body_q = quat[:, [3, 0, 1, 2]]
        groups: dict[str, list[int]] = {}
        for i, key in enumerate(keys):
            h = self._handles.get(key)
            if h is None or (not park and key in self._parked):     # a parked prim keeps its parking pose
                continue
            groups.setdefault(h.kind, []).append(i)       # a kind without wheel prims still gets its body matrix
        for kind, idxs in groups.items():
            idx = np.asarray(idxs, dtype=np.int64)
            self._write_kind_group(kind, idx, keys, body_q, pos, spin, steer)

    def _write_kind_group(self, kind: str, idx: np.ndarray, keys: list[str], body_q: np.ndarray,
                          pos: np.ndarray, spin: np.ndarray, steer: np.ndarray) -> None:
        from usdrt import Gf as UGf
        handles = [self._handles[keys[i]] for i in idx]
        w_count = len(handles[0].wheels)
        q_body = body_q[idx]                                              # (M, 4) wxyz
        bpos = pos[idx]                                                   # (M, 3)
        rot = _rot_rows(q_body)                                           # (M, 4, 4) row-vector rotation
        body_mats = rot.copy()
        body_mats[:, 3, :3] = bpos                                        # translation is the last row
        body_flat = body_mats.reshape(len(idx), 16).tolist()
        if w_count:
            pivots = np.stack([w[1] for w in handles[0].wheels], axis=0)  # (W, 3)
            # wheel local angles: WHEEL_ORDER front pair steered; a third axle repeats the rear spin, never steers
            s_idx = np.array([j if j < 4 else 2 for j in range(w_count)], dtype=np.int64)
            local_spin = spin[idx][:, s_idx]                              # (M, W)
            local_steer = np.zeros_like(local_spin)
            local_steer[:, :min(2, w_count)] = steer[idx][:, :min(2, w_count)]
            q_local = _quat_mul(_quat_axis(local_steer, 1), _quat_axis(local_spin, 0))   # (M, W, 4) wxyz
            q_wheel = _quat_mul(q_body[:, None, :], q_local)              # (M, W, 4)
            w_pos = bpos[:, None, :] + np.einsum("wj,mjk->mwk", pivots, rot[:, :3, :3])
            wpos_list = w_pos.tolist()
            qw_list = q_wheel.tolist()
            spin_list = local_spin.tolist()
            steer_list = local_steer.tolist()
        else:
            wpos_list = qw_list = None
            spin_list = np.zeros((len(idx), 0)).tolist()
            steer_list = spin_list
        for m, h in enumerate(handles):
            new = (tuple(bpos[m]), tuple(q_body[m]), tuple(spin_list[m]), tuple(steer_list[m]))
            if h.last == new:
                continue
            h.body.Set(UGf.Matrix4d(*body_flat[m]))
            self._fabric_writes += 1
            for w, (name, pivot, pos_attr, orient_attr) in enumerate(h.wheels):
                p = wpos_list[m][w] if wpos_list is not None else None
                q = qw_list[m][w] if qw_list is not None else None
                if p is None:
                    continue
                pos_attr.Set(UGf.Vec3d(p[0], p[1], p[2]))
                orient_attr.Set(UGf.Quatf(q[0], q[1], q[2], q[3]))
                self._fabric_writes += 2
            h.last = new

    def flush(self) -> None:
        """Fabric needs the attach outside the pool's USD edit context, so the Kit host calls `sync()`; this writes the parking poses."""
        if self._park_pending and self._ustage is not None and not self._pending_attach:
            keys = sorted(self._park_pending)
            self._park_pending.clear()
            self._write_park(keys)

    def _write_park(self, keys: list[str]) -> None:
        n = len(keys)
        pos = np.tile(np.asarray(self.park_pos, dtype=np.float64), (n, 1))
        quat = np.tile(np.asarray((0.0, 0.0, 0.0, 1.0)), (n, 1))
        self._write_batch(keys, pos, quat, np.zeros((n, 4)), np.zeros((n, 2)), park=True)

    # ---------------------------------------------------------------- diagnostics for the Kit host
    def read_body_matrix(self, path: str):
        """The body's Fabric `_localMatrix` (row-vector 4x4, row 3 = translation), or None."""
        h = self._handles.get(path)
        if h is None:
            return None
        try:
            m = h.body.Get()
            return [[float(m[r][c]) for c in range(4)] for r in range(4)]
        except Exception:                                          # noqa: BLE001 - a dead handle reads as None
            return None

    def read_wheel_pose(self, path: str, name: str = "W_FL"):
        """The wheel's Fabric `_worldPosition` / `_worldOrientation` (what the renderer consumes), or None."""
        h = self._handles.get(path)
        if h is None:
            return None
        for wname, _pivot, pos_attr, orient_attr in h.wheels:
            if wname != name:
                continue
            try:
                p = pos_attr.Get()
                q = orient_attr.Get()
                return {"pos": (float(p[0]), float(p[1]), float(p[2])),
                        "quat": (float(q.GetReal()), float(q.GetImaginary()[0]), float(q.GetImaginary()[1]),
                                 float(q.GetImaginary()[2]))}
            except Exception:                                          # noqa: BLE001 - a dead handle reads as None
                return None
        return None


# ---------------------------------------------------------------- helpers
def kind_asset(kind: str) -> str:
    """The prototype file name the pool and the writer both use for a fleet kind."""
    return f"{kind}.usda"


def _resolve_keys(order: list[str], paths_or_indices: Iterable) -> list[str]:
    """Prim paths, or ints indexing creation order (what the pool's slot indices mean)."""
    keys = list(paths_or_indices)
    if not keys:
        return []
    if isinstance(keys[0], (int, np.integer)):
        return [order[int(i)] for i in keys]
    return [str(k) for k in keys]


# ---------------------------------------------------------------- numpy pose math (row-vector Gf convention)
def _rot_rows(q):
    """(..., 4) wxyz -> (..., 4, 4) row-vector rotation matrices (the transpose of the column-vector convention)."""
    q = np.asarray(q, dtype=np.float64)
    w, x, y, z = q[..., 0], q[..., 1], q[..., 2], q[..., 3]
    m = np.zeros(q.shape[:-1] + (4, 4), dtype=np.float64)
    m[..., 0, 0] = 1 - 2 * (y * y + z * z)
    m[..., 0, 1] = 2 * (x * y + w * z)
    m[..., 0, 2] = 2 * (x * z - w * y)
    m[..., 1, 0] = 2 * (x * y - w * z)
    m[..., 1, 1] = 1 - 2 * (x * x + z * z)
    m[..., 1, 2] = 2 * (y * z + w * x)
    m[..., 2, 0] = 2 * (x * z + w * y)
    m[..., 2, 1] = 2 * (y * z - w * x)
    m[..., 2, 2] = 1 - 2 * (x * x + y * y)
    m[..., 3, 3] = 1.0
    return m

def _quat_axis(angle, axis):
    """(..., ) radians -> (..., 4) wxyz rotation about axis 0=x, 1=y, 2=z."""
    a = np.asarray(angle, dtype=np.float64)
    v = np.zeros(a.shape + (4,), dtype=np.float64)
    v[..., 0] = np.cos(a * 0.5)
    v[..., 1 + axis] = np.sin(a * 0.5)
    return v

def _quat_mul(a, b):
    """(..., 4) wxyz quaternion product, broadcasting `a` against `b`."""
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    aw, ax, ay, az = a[..., 0], a[..., 1], a[..., 2], a[..., 3]
    bw, bx, by, bz = b[..., 0], b[..., 1], b[..., 2], b[..., 3]
    return np.stack([
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    ], axis=-1)


def _find_op(xf: UsdGeom.Xformable, op_type):
    """The first authored xform op of `op_type` (USD 22.11 has no GetTranslateOp/GetOrientOp)."""
    for op in xf.GetOrderedXformOps():
        if op.GetOpType() == op_type:
            return op
    return None
