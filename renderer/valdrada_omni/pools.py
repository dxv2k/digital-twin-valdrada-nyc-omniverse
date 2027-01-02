"""Vehicle pools: the core's vehicles drawn on USD prims (M1, host-testable half).

One prim per live vehicle, reused through a per-kind freelist so a busy session's prim count stays at each kind's
high-water mark instead of growing with every spawn. `VehiclePool` consumes B1's `ActorTable` and its per-state
`ActorDiff` (``actors.py``): an `actors.add` of type ``vehicle`` or ``parked`` creates/binds a prim, an
`actors.remove` hides it and returns its path to the kind's freelist, and every state's ATRK frame block writes body
poses, wheel spin/steer and lamps through a `writers.PoseWriter`.

The frames are the tiles' own (docs/specs/actor-tracks.md, out/usd/vehicles/README.md): metres, x east, y up, z south;
the prototypes are already in the ATRK vehicle frame (+Y up, +Z forward, +X left, footprint origin, wheels on y=0), so a
record's translation and quaternion apply as they are. Positions come from the frame block for moving vehicles and from
the add record for parked ones.

Per-actor paint: the add record's linear ``col`` becomes the Body mesh's constant ``primvars:displayColor`` (the
prototype's Paint material reads it); ``metal``, ``grime`` and ``rough`` cannot be expressed with one constant primvar,
so they are kept as ``valdrada:metal`` / ``valdrada:grime`` / ``valdrada:rough`` custom floats on the vehicle root for a
later per-slot material (spike S6). Livery kinds (``col == white``) lose their baked livery texture, as the prototype
README documents: the Body is painted white rather than re-bound to the unbound livery material.

Semantics: the prototypes carry no labels, so each vehicle root gets the Omniverse SemanticsAPI instance ``Semantics``
with ``semanticType = "class"`` and ``semanticData`` = the core's class-table name for the kind (`renderer/
semantic_classes.json`; ``car`` 19, ``bus`` 20, ``truck`` 21). The instance key ``veh:<kind>:api<id>`` (API actors) or
``veh:<kind>:<id>`` (the core's own ids) is written as ``valdrada:key`` and the core's id in any case.

Wheel spin is the record's own absolute, wrapped wheel angle (radians), so it is written as-is, not accumulated;
steer (radians, + left) goes to the prototype's front pair only (`W_FL`, `W_FR`), each wheel's authored op order being
translate, rotateY (steer), rotateX (spin). Articulated buses keep their merged Body: the record's ``bend`` is not drawn
(the prototype manifest carries the turntable pivot for a later split).

Boxes and glass (parity rows 16, 68). A kind the hello lists but no prototype layer exists for is drawn as a box of the
hello's ``size`` ([width, height, length], Unreal's default 1.9 x 1.5 x 4.6 without one) with the footprint origin and +Z
forward, labelled like any vehicle of the kind: it is never skipped. Every prototype's ``Glass/*`` meshes are re-bound
to one opaque, dark, glossy material (Unreal's ``M_client_glass``: base colour 0.012/0.015/0.018, roughness 0.04),
because the models' translucent glass showed cabins through the roofs. The glass faces that lie over a lamp lens (the
lamp covers: police, nypd, charger, taxi, mini, mercedes, box truck, ...) are cut out through a ``LampCovers`` material
subset, or the opaque override would hide the lamps (rows 20/21); the lens behind is then seen directly.

Trains (parity row 24). The frame block's train cars are drawn by ``trains.TrainPool`` (``self.trains``) from the same
update; they have no class and no label row, as in Unreal. ``set_train_kinds`` registers the hello's ``train_kinds``.

Standard library, numpy and pxr. No Kit.
"""
from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

import numpy as np

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from .actors import API_IDS_BELOW
from .rigid import RigidDrawer
from .trains import TrainPool
from .writers import (FRONT_WHEELS, LAMP_BLINKL, LAMP_BLINKR, LAMP_SIREN, LAMP_SIREN_BLUE, LAMP_SIREN_RED,
                      PoseWriter, kind_asset)

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
VEHICLES_JSON = REPO / "out" / "usd" / "vehicles" / "vehicles.json"
SEMANTIC_CLASSES_JSON = REPO / "renderer" / "semantic_classes.json"

# The core's class-table name for each fleet kind: sim/perception/segRender.js `classifyVehicle` (mirrored by
# the Unreal client's ValdradaActors.cpp VehicleClass), applied to the fleet's own kind names. It is a kind-name rule, not a
# fleet interpretation: only the literal `bus`/`minibus` kinds are `bus`; a kind whose name contains one of the truck
# words is `truck`; everything else (the MTA and school buses, USPS, DSNY, ice cream, the police kinds) is `car`. The
# class therefore does not depend on the renderer.
_BUS_KINDS = {"bus", "minibus"}
_TRUCK_RE = re.compile(r"sprinter|ambulance|vwvan|van|truck|firetruck|carlacola|cybertruck", re.IGNORECASE)

def classify_vehicle(kind: str) -> str:
    """segRender.js classifyVehicle: the core's class name for a fleet kind name."""
    name = str(kind)
    if name in _BUS_KINDS:
        return "bus"
    if _TRUCK_RE.search(name):
        return "truck"
    return "car"

FLEET_KINDS = ("taxi", "taxi2", "lincoln", "suv", "charger", "impala", "mercedes", "mini", "van", "boxtruck",
               "police", "ambulance", "minibus", "firetruck", "model3", "auditt", "mustang", "mtaxd60", "mtalfsa",
               "mtalfsal", "mtaxd40", "mtalfs", "taxinv200", "nypd", "uspsllv", "uspsngdv", "dsny", "schoolbus",
               "stepvan", "cargovan", "boxtruck26", "foodtruck", "icecream")
KIND_CLASS = {kind: classify_vehicle(kind) for kind in FLEET_KINDS}

VEHICLE_TYPES = ("vehicle", "parked")
SEMANTIC_INSTANCE = "Semantics"
SEMANTIC_API = "SemanticsAPI:" + SEMANTIC_INSTANCE

# A pose is written only when it moved beyond these: 1 mm, 0.01 deg of body rotation and 0.01 deg of wheel angle.
# Vehicles held at a stop (queued traffic, parked cars) then cost no writer calls at all after their first write, and
# the tiny float noise of a stationary row cannot turn into a per-tick Fabric Set.
POSE_EPS_M = 1.0e-3
POSE_EPS_RAD = math.radians(0.01)

# A kind with no prototype layer is a box of the hello's size; Unreal's default size is its fallback when a kind has none
# (`double Sz[3] = { 1.9, 1.5, 4.6 }`, ValdradaActors.cpp SetupKinds). Colour: the add record's paint, else this grey.
BOX_DEFAULT_SIZE = (1.9, 1.5, 4.6)
BOX_COLOR = (0.55, 0.55, 0.57)

# M_client_glass (the Unreal client's make_materials.py `glass`): opaque, near black, glossy.
GLASS_MATERIAL = "/Sim/Looks/ClientGlass"
GLASS_BASE_COLOR = (0.012, 0.015, 0.018)
GLASS_ROUGHNESS = 0.04
# A glass face whose centroid lies within this distance of a lamp lens point is a lamp cover (measured on the fleet: the
# covers sit 0.3-4 cm in front of the lenses; windows are decimetres away from any lens).
LAMP_COVER_M = 0.08
# ...unless the covered faces of one connected glass piece add up to more than this: that piece is a window over a lens
# mesh that is not a lamp. Measured on the fleet (out/usd/vehicles): the largest real cover piece is 0.66 m2 (the
# firetruck's light bar); boxtruck's Lamps/Head carries a 2.77 m2 sheet just behind the windshield, which made 2.83 m2
# of its windshield a cutout (the cab seen through it, the +6 % lit-surface mask and -0.25 EV of check_m3's view).
LAMP_COVER_WINDOW_M2 = 1.0
LAMP_COVER_MATERIAL = "/Sim/Looks/LampCoverCutout"


@dataclass
class _Slot:
    """One pooled prim: a stable path, the kind it is bound to, and the actor using it now."""

    path: str
    kind: str
    actor_id: int | None = None
    active: bool = False
    lamps: int = -1
    cls: str = "car"
    paint: tuple | None = None      # the linear Body colour last authored on this slot (repaint detection)
    pos: tuple | None = None        # the pose of the current tick, tile frame (cull input)
    quat: tuple | None = None       # the rotation of the current tick, (x, y, z, w)
    wheels: tuple | None = None     # (spin 4, steer 2) of the current tick, for the show write
    visible: bool = True            # the visibility the pool last authored (cull state)
    written_pos: tuple | None = None    # the pose the writer last received (None: never written)
    written_quat: tuple | None = None
    written_wheels: tuple | None = None
    box: bool = False               # drawn as a box of the kind's size (no prototype layer for the kind)


@dataclass
class CullPolicy:
    """Which of the pool's vehicles the capture camera is allowed not to draw, conservatively.

    The pool hides a vehicle only when it cannot contribute a pixel to the capture:

    * `frustum=True`: the vehicle's bounding sphere lies entirely outside the camera's view frustum, expanded by the
      sphere's radius (so a vehicle that straddles an edge is drawn). This is exact: a prim outside the frustum has no
      projection inside the image.
    * `distance_m > 0`: the *whole* bounding sphere is farther than `distance_m` from the camera, measured from the
      camera to the sphere's centre minus its radius. Hiding by distance is only honest when the camera cannot resolve
      the vehicle; at the check's 1280x720 / fov_y 90 camera a car's 1.5 m height is 360*1.5/d ≈ 2 px at 270 m, so
      the check keeps `distance_m=0` (the core's own region is 300 m) and uses the frustum rule alone.
    * `margin_m`: extra metres added to every frustum half-space, on top of the sphere radius (0 is conservative
      already; a positive value is for testing a looser rule).

    The pool applies the policy before each capture (the request carries the capture's camera) and restores a prim's
    visibility when the camera or the vehicles move it back into view. The pool's own state is unaffected: hidden
    prims keep receiving their pose writes, so a prim that becomes visible again draws the current pose.
    """

    frustum: bool = True
    distance_m: float = 0.0
    margin_m: float = 0.0


class VehiclePool:
    """Draw the core's vehicles: create/remove prims from the diff, write poses/paint/lamps every state.

    vehicles_manifest_path: `out/usd/vehicles/vehicles.json` (relative paths resolve against the repository), or the
    path to another conversion's manifest; the prototype layers are `<kind>.usda` beside it.
    kind_names: the hello's ``vehicle_kinds`` (index -> ATRK kind index), as the list of dicts the core sends or as a
    list of kind names. Until it is set, the kind of a new actor is taken from its add record (vehicles and parked
    vehicles always carry one).

    Paint buckets: a slot belongs to its kind AND its linear paint colour, and a freed slot is only reused by an actor
    of the same bucket. A prim therefore never changes colour, so its body paint is authored once at creation, before
    the prim is first composed, and a recycled slot shows ITS paint without any repaint or re-attach (S3: a re-tint of
    an already drawn prim does not refresh in RTX). `batch` pre-creates that many prims per bucket (hidden), so a new
    bucket's prims share one Fabric attach instead of one per actor.

    instanceable: default False; a writer that can still write wheel/paint state inside an instanceable reference would
    opt in (none can today: S3's real-prototype run is pending). Passing True with such a writer is refused.
    """

    def __init__(self, stage: Usd.Stage, writer: PoseWriter,
                 vehicles_manifest_path: str | Path = "out/usd/vehicles/vehicles.json",
                 kind_names: Sequence | None = None, *,
                 prototype_dir: str | Path | None = None,
                 semantic_classes_path: str | Path = SEMANTIC_CLASSES_JSON,
                 root_path: str = "/Sim/Vehicles", instanceable: bool = False, flash: bool = True, batch: int = 4,
                 cull: CullPolicy | None = None, trains: bool = True, trains_dir: str | Path | None = None,
                 glass: bool = True, log=None):
        self.stage = stage
        self.writer = writer
        self.root_path = str(root_path).rstrip("/")
        self.types = VEHICLE_TYPES            # the host leaves parked cars to parked.ParkedPool with --no-labels
        self.flash = bool(flash)
        self.batch = max(1, int(batch))
        self.cull_policy = cull
        self.cull_stats = {"drawn": 0, "culled": 0, "culls": 0, "hidden_total": 0}
        self.log = log or (lambda msg: None)
        if instanceable and not getattr(writer, "can_write_instanceable", False):
            raise ValueError("instanceable=True needs a writer that can write wheel/paint state inside an instanceable "
                             "reference; none can: S3 measured the wheel and Body prims of an instanceable reference "
                             "read-only (instance proxies)")
        self.instanceable = bool(instanceable)
        if self.instanceable:
            setattr(writer, "instanceable", True)      # the writer owns how it creates the prim; the pool owns the policy

        manifest_path = _resolve(vehicles_manifest_path or VEHICLES_JSON)
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
        self.manifest_path = manifest_path
        self.kind_entries: dict[str, dict] = manifest.get("kinds") or {}
        self.kind_order: list[str] = list(manifest.get("order") or [])
        self.prototype_dir = Path(prototype_dir) if prototype_dir else manifest_path.parent
        with open(_resolve(semantic_classes_path or SEMANTIC_CLASSES_JSON), encoding="utf-8") as f:
            classes = json.load(f)
        self.semantic_classes = {str(row["name"]): int(row["id"]) for row in classes}
        unknown = sorted(set(KIND_CLASS.values()) - set(self.semantic_classes))
        if unknown:
            raise ValueError(f"KIND_CLASS names not in the semantic class table: {unknown}")

        self.kind_table: list[str] = []
        self.kind_proto: dict[str, Path | None] = {}
        self.kind_bounds: dict[str, tuple[np.ndarray, float]] = {}   # (local sphere centre, radius) for the cull
        self._slots: dict[str, _Slot] = {}
        self._by_actor: dict[int, _Slot] = {}
        self._free: dict[tuple, list[str]] = {}      # (kind, paint) -> hidden prims ready to be shown
        self._order: list[str] = []
        self.missing_kinds: set[str] = set()
        self.last_counts: dict = {}
        self.stats = {"updates": 0, "adds": 0, "removes": 0, "creates": 0, "reuses": 0,
                      "lamp_writes": 0, "skipped": 0, "repaints": 0, "stale_paint": 0,
                      "pose_rows": 0, "pose_changed": 0, "pose_skipped": 0, "pose_ms": 0.0, "boxes": 0,
                      "glass_binds": 0}
        self.last_pose: dict = {}          # the newest tick's write breakdown (the host's telemetry)
        self.paint_events: list[dict] = []      # recycled slots whose colour changed (polled by the Kit host)
        self._pose_paths = None                     # the cached active list of the last pose write (cull alignment)
        self._pose_pos = None                       # (n, 3) this tick's positions, tile frame, active-list order
        self._pose_quat = None                      # (n, 4) this tick's rotations, xyzw
        self._active_cache: list[_Slot] = []        # active slots sorted by path; rebuilt only on add/remove
        self._active_dirty = True
        self._base_pos = np.zeros((0, 3), np.float64)     # add-record poses aligned with the cache (parked rows)
        self._base_quat = np.zeros((0, 4), np.float64)
        self._written_pos = np.zeros((0, 3), np.float64)  # what the writer last received (NaN = never)
        self._written_quat = np.zeros((0, 4), np.float64)
        self._written_wheels = np.zeros((0, 6), np.float64)
        self._pose_wheels = np.zeros((0, 6), np.float64)  # this tick's (spin 4, steer 2)
        self._ids = np.zeros(0, np.int64)                 # actor ids aligned with the cache (-1 for none)
        self._path_index: dict[str, int] = {}
        self._is_box = np.zeros(0, dtype=bool)             # box-drawn slots aligned with the cache
        self.kind_sizes: dict[str, tuple[float, float, float]] = {}   # the hello's kind sizes (w, h, l)
        self.rigid = RigidDrawer(stage, log=self.log)
        self.glass = bool(glass)
        self._glass_material: UsdShade.Material | None = None
        self._cover_faces: dict[str, dict] = {}            # kind -> {glass mesh name: lamp-cover face indices}
        self._cover_material: UsdShade.Material | None = None
        self.trains = TrainPool(stage, trains_dir=trains_dir, log=self.log) if trains else None

        if not stage.GetPrimAtPath(self.root_path):
            UsdGeom.Xform.Define(stage, self.root_path)
        if kind_names is not None:
            self.set_kinds(kind_names)
        else:
            self._check_prototypes(self.kind_order)

    # ---------------------------------------------------------------- kinds
    def set_kinds(self, kind_names: Sequence) -> None:
        """Register the hello's ``vehicle_kinds``: the index -> name table the frame block's `kind` field indexes."""
        names: list[str] = []
        for entry in kind_names or ():
            if isinstance(entry, Mapping):
                name = entry.get("kind") or entry.get("name")
                size = entry.get("size")
                if name and isinstance(size, (list, tuple)) and len(size) >= 3:
                    self.kind_sizes[str(name)] = (float(size[0]), float(size[1]), float(size[2]))
            else:
                name = str(entry)
            names.append(str(name) if name is not None else "")
        self.kind_table = names
        self._check_prototypes(names)

    def set_train_kinds(self, train_kinds: Sequence) -> None:
        """Register the hello's ``train_kinds`` (the train pool's kind index -> model/box table)."""
        if self.trains is not None:
            self.trains.set_kinds(train_kinds)

    def _check_prototypes(self, names: Iterable[str]) -> None:
        for name in names:
            if not name or name in self.kind_proto:
                continue
            entry = self.kind_entries.get(name) or {}
            layer = entry.get("layer") or kind_asset(name)
            path = self.prototype_dir / layer
            self.kind_proto[name] = path if path.exists() else None
            if not path.exists():
                self.log(f"pool: no prototype layer for kind {name!r} ({path})")

    def prototype_for(self, kind: str | None) -> Path | None:
        if kind is None:
            return None
        if kind not in self.kind_proto:
            self._check_prototypes([kind])
        return self.kind_proto.get(kind)

    def kind_name(self, index: int) -> str | None:
        i = int(index)
        return self.kind_table[i] if 0 <= i < len(self.kind_table) else None

    def class_for_kind(self, kind: str | None) -> str:
        return KIND_CLASS.get(str(kind), classify_vehicle(str(kind)))

    # ---------------------------------------------------------------- public views
    @property
    def active_count(self) -> int:
        return len(self._by_actor)

    @property
    def slot_count(self) -> int:
        return len(self._slots)

    def active_paths(self) -> list[str]:
        return [s.path for s in self._active_slots()]

    def active_actor_ids(self) -> list[int]:
        """The actors currently owning a prim: the label builder walks these to snapshot keys, classes and poses."""
        return list(self._by_actor)

    def pose_for(self, actor_id: int) -> dict | None:
        """The pose the pool last kept for an actor (the cull/writer input), or None for an actor without a slot."""
        slot = self._by_actor.get(int(actor_id))
        if slot is None:
            return None
        return {"path": slot.path, "kind": slot.kind, "pos": slot.pos, "quat": slot.quat,
                "wheels": slot.wheels, "visible": bool(slot.visible), "lamps": int(slot.lamps)}

    def is_visible(self, actor_id: int) -> bool | None:
        """The prim's visibility the cull last authored (None when the actor has no slot)."""
        slot = self._by_actor.get(int(actor_id))
        return None if slot is None else bool(slot.visible)

    def path_for(self, actor_id: int) -> str | None:
        slot = self._by_actor.get(int(actor_id))
        return slot.path if slot is not None else None

    def kind_for(self, actor_id: int) -> str | None:
        slot = self._by_actor.get(int(actor_id))
        return slot.kind if slot is not None else None

    def class_for(self, actor_id: int) -> str | None:
        slot = self._by_actor.get(int(actor_id))
        return slot.cls if slot is not None else None

    def key_for(self, actor_id: int, kind: str) -> str:
        rid = int(actor_id)
        return f"veh:{kind}:api{rid}" if rid < API_IDS_BELOW else f"veh:{kind}:{rid}"

    def kind_counts(self) -> dict[str, int]:
        """Active actors per prototype kind (the live demand each kind's freelist must cover)."""
        out: dict[str, int] = {}
        for slot in self._slots.values():
            if slot.active:
                out[slot.kind] = out.get(slot.kind, 0) + 1
        return out

    def slot_kind_counts(self) -> dict[str, int]:
        """Allocated prims per prototype kind (each kind's high-water mark)."""
        out: dict[str, int] = {}
        for slot in self._slots.values():
            out[slot.kind] = out.get(slot.kind, 0) + 1
        return out

    def bucket_counts(self) -> dict[tuple, int]:
        """Active actors per (kind, paint) bucket: the demand each bucket's prims must cover."""
        out: dict[tuple, int] = {}
        for slot in self._slots.values():
            if slot.active:
                key = (slot.kind, slot.paint)
                out[key] = out.get(key, 0) + 1
        return out

    def bucket_slot_counts(self) -> dict[tuple, int]:
        """Allocated prims per (kind, paint) bucket."""
        out: dict[tuple, int] = {}
        for slot in self._slots.values():
            key = (slot.kind, slot.paint)
            out[key] = out.get(key, 0) + 1
        return out

    @staticmethod
    def live_count(table) -> int:
        """The live vehicles the table draws: the frame block's vehicles plus the parked ones."""
        counts = getattr(table, "counts", {}) or {}
        return int(counts.get("vehicles", 0)) + int(counts.get("parked", 0))

    # ---------------------------------------------------------------- update
    def on_state(self, table) -> dict:
        """Client handler (`RendererClient(handlers=pool)`): apply the state the client already decoded."""
        return self.update(table, getattr(table, "diff", None))

    def update(self, table, diff=None) -> dict:
        """Apply one state: adds/removes, then the frame block's poses, wheels, lamps and paint."""
        diff = diff if diff is not None else getattr(table, "diff", None)
        if diff is None:
            raise ValueError("VehiclePool.update needs the ActorDiff of a render.state")
        self.stats["updates"] += 1
        for rid in getattr(diff, "removes", ()) or ():
            self._remove(int(rid))
        for rec in getattr(diff, "adds", ()) or ():
            self._add(rec, table)
        block = getattr(diff, "block", None)
        if block is None:
            block = getattr(table, "block", None)
        self._write_poses(table, block, diff)
        if self.trains is not None:
            self.trains.update(table, diff)
        self.writer.flush()
        self.last_counts = {
            "live": self.live_count(table), "active": self.active_count, "slots": self.slot_count,
            "vehicles": len(getattr(block, "vehicles", ())) if block is not None else 0,
            "parked": int((getattr(table, "counts", {}) or {}).get("parked", 0)),
        }
        return self.last_counts

    def take_paint_events(self) -> list[dict]:
        """The repaint events since the last call: one per recycled slot that was given a different colour."""
        events, self.paint_events = self.paint_events, []
        return events

    # ---------------------------------------------------------------- adds / removes
    def _add(self, rec: Mapping, table) -> None:
        if not isinstance(rec, Mapping) or "id" not in rec:
            self.stats["skipped"] += 1
            return
        if rec.get("type") not in self.types:
            return                                     # walkers and train cars are other pools
        rid = int(rec["id"])
        if rid in self._by_actor:
            return
        kind = rec.get("kind")
        if not kind:
            latest = getattr(table, "latest", {}).get(rid) or {}
            kind = latest.get("kind")
        if not kind:
            kind = self._kind_from_block(table, rid)
        if not kind:
            self.stats["skipped"] += 1
            return
        if self.prototype_for(str(kind)) is None:
            self.missing_kinds.add(str(kind))          # no prototype layer: drawn as a box of the kind's size
        col = rec.get("col")
        paint = tuple(round(float(c), 4) for c in col[:3]) if col is not None else None
        reused = bool(self._free.get((str(kind), paint)))
        path = self._acquire(str(kind), paint, rid)
        slot = self._slots[path]
        slot.actor_id, slot.active, slot.lamps = rid, True, -1
        slot.cls = self.class_for_kind(kind)
        slot.visible = True
        slot.pos = (float(rec["x"]), float(rec["y"]), float(rec["z"])) if all(a in rec for a in ("x", "y", "z")) else None
        q = rec.get("q")
        slot.quat = (float(q[0]), float(q[1]), float(q[2]), float(q[3])) if q is not None and len(q) == 4 else None
        # A rebound/reused prim must be written once, whatever its new pose is: create_vehicle resets the writer's
        # per-prim cache (and Fabric re-composes the prim after a re-attach).
        slot.written_pos = slot.written_quat = slot.written_wheels = None
        if slot.box:
            self.rigid.forget_pose(path)
            self.writer.set_visible_many([path], True)      # through the writer: its visibility cache stays truthful
        else:
            self.writer.create_vehicle(path, str(kind))
        if self.stats["adds"] % 100 == 99:
            self.log(f"pool       : {self.stats['adds'] + 1} adds bound ({self.slot_count} slots, "
                     f"kind {kind} at {path})")
        if col is not None:
            if slot.paint is not None and paint is not None and slot.paint != paint:
                # cannot happen with paint buckets; kept as the invariant the stale-paint counter asserts
                self.stats["repaints"] += 1
                self.paint_events.append({"path": path, "actor": rid, "old": slot.paint, "new": paint})
                if not getattr(self.writer, "refresh_paint_on_reuse", False):
                    self.stats["stale_paint"] += 1
            if slot.box:
                self.rigid.set_color(path, col)
            else:
                self.writer.set_displaycolor(path, col)
                self._bind_paint_material(path, str(kind), paint)
        self._author_identity(path, rid, str(kind), slot.cls, rec)
        self._by_actor[rid] = slot
        self._active_dirty = True
        self.stats["adds"] += 1

    def _remove(self, rid: int) -> None:
        slot = self._by_actor.pop(rid, None)
        if slot is None:
            return
        self.writer.remove(slot.path)
        slot.active, slot.actor_id, slot.lamps = False, None, -1
        self._free.setdefault((slot.kind, slot.paint), []).append(slot.path)
        self._active_dirty = True
        self.stats["removes"] += 1

    def _acquire(self, kind: str, paint: tuple | None, rid: int) -> str:
        key = (kind, paint)
        free = self._free.get(key)
        if free:
            self.stats["reuses"] += 1
            return free.pop()
        path = self._new_slot(kind, paint, rid)
        for _ in range(self.batch - 1):           # share one Fabric attach across a bucket's prims
            self._free.setdefault(key, []).append(self._new_slot(kind, paint, rid))
        return path

    def _new_slot(self, kind: str, paint: tuple | None, rid: int) -> str:
        """Create one prim of a (kind, paint) bucket, painted now (before its first composition) and hidden."""
        path = self._unique_path(rid)
        box = self.prototype_for(kind) is None
        self._slots[path] = _Slot(path=path, kind=kind, paint=paint, box=box)
        self._order.append(path)
        self.stats["creates"] += 1
        if box:
            w, h, l = self.kind_sizes.get(kind, BOX_DEFAULT_SIZE)
            self.rigid.define_box(path, (w, h, l), 0.5 * h, paint if paint is not None else BOX_COLOR)
            self.stats["boxes"] += 1
        else:
            self.writer.create_vehicle(path, kind)
            if self.glass:
                self._bind_glass(path, kind)
        # The class is a property of the kind, so the label is authored before the prim's first composition (the same
        # rule as the paint: S3 measured that an attribute change after a prim's first draw does not refresh in RTX,
        # and a semantic label authored only on a pooled prim's first use is the label path most exposed to it).
        self._author_semantics(path, self.class_for_kind(kind))
        if paint is not None and not box:
            self.writer.set_displaycolor(path, list(paint))
            self._bind_paint_material(path, kind, paint)
        self.writer.remove(path)                  # hidden until an actor takes it
        return path

    def define_static(self, path: str, kind: str, paint: tuple, writer) -> None:
        """A vehicle that never moves, outside the pool: the model, its paint and glass, lamps off (parked.ParkedPool)."""
        if self.prototype_for(kind) is None:
            w, h, l = self.kind_sizes.get(kind, BOX_DEFAULT_SIZE)
            self.rigid.define_box(path, (w, h, l), 0.5 * h, paint)
            return
        writer.create_vehicle(path, kind)
        if self.glass:
            self._bind_glass(path, kind)
        writer.set_displaycolor(path, list(paint))
        self._bind_paint_material(path, kind, paint)
        writer.set_lamps(path, 0)

    def _bind_glass(self, path: str, kind: str) -> None:
        """Re-bind the prototype's Glass meshes to the opaque dark glossy material (Unreal's M_client_glass), except their
        lamp-cover faces, which a ``LampCovers`` subset binds to a cutout (fully transparent) material."""
        glass = self.stage.GetPrimAtPath(f"{path}/Glass")
        if not glass:
            return
        if self._glass_material is None:
            self._glass_material = self._define_glass_material()
        covers = self.lamp_cover_faces(kind)
        for mesh in glass.GetChildren():
            api = UsdShade.MaterialBindingAPI.Apply(mesh)
            api.Bind(self._glass_material)
            faces = covers.get(mesh.GetName())
            if faces is not None and len(faces):
                if self._cover_material is None:
                    self._cover_material = self._define_cover_material()
                subset = api.CreateMaterialBindSubset("LampCovers", faces, UsdGeom.Tokens.face)
                UsdShade.MaterialBindingAPI.Apply(subset.GetPrim()).Bind(self._cover_material)
                api.SetMaterialBindSubsetsFamilyType(UsdGeom.Tokens.nonOverlapping)
            self.stats["glass_binds"] += 1

    def lamp_cover_faces(self, kind: str) -> dict:
        """`lamp_cover_faces` of the kind's prototype layer, computed once per kind."""
        cached = self._cover_faces.get(kind)
        if cached is None:
            asset = self.prototype_for(kind)
            proto = Usd.Stage.Open(str(asset)) if asset is not None else None
            cached = lamp_cover_faces(proto.GetDefaultPrim()) if proto is not None else {}
            self._cover_faces[kind] = cached
        return cached

    def _define_glass_material(self) -> UsdShade.Material:
        """One shared UsdPreviewSurface: opaque, near-black, glossy (make_materials.py `glass`: 0.012/0.015/0.018, 0.04)."""
        material = UsdShade.Material.Define(self.stage, GLASS_MATERIAL)
        shader = UsdShade.Shader.Define(self.stage, f"{GLASS_MATERIAL}/PreviewSurface")
        shader.CreateIdAttr("UsdPreviewSurface")
        shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*GLASS_BASE_COLOR))
        shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(GLASS_ROUGHNESS)
        shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
        shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(1.0)
        shader.CreateInput("useSpecularWorkflow", Sdf.ValueTypeNames.Int).Set(0)
        shader.CreateOutput("surface", Sdf.ValueTypeNames.Token)
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
        return material

    def _define_cover_material(self) -> UsdShade.Material:
        """One shared cutout UsdPreviewSurface (opacity 0 under an opacity threshold): the lamp covers draw nothing, so
        the lens behind is seen directly. A translucent cover (the prototype's own 0.3 glass) puts the lens behind RTX's
        temporally accumulated translucency: a lamp change then takes several frames to settle (measured)."""
        material = UsdShade.Material.Define(self.stage, LAMP_COVER_MATERIAL)
        shader = UsdShade.Shader.Define(self.stage, f"{LAMP_COVER_MATERIAL}/PreviewSurface")
        shader.CreateIdAttr("UsdPreviewSurface")
        shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(0.0)
        shader.CreateInput("opacityThreshold", Sdf.ValueTypeNames.Float).Set(0.5)
        shader.CreateOutput("surface", Sdf.ValueTypeNames.Token)
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
        return material

    def _unique_path(self, rid: int) -> str:
        base = f"{self.root_path}/V{rid}"
        path, n = base, 2
        while path in self._slots or self.stage.GetPrimAtPath(path):
            path = f"{base}_{n}"
            n += 1
        return path

    def _kind_from_block(self, table, rid: int) -> str | None:
        block = getattr(table, "block", None)
        rows = getattr(block, "vehicles", None) if block is not None else None
        if rows is None or not len(rows):
            return None
        hit = np.nonzero(rows["id"] == rid)[0]
        return self.kind_name(int(rows["kind"][hit[0]])) if len(hit) else None

    def _author_semantics(self, path: str, cls: str) -> None:
        prim = self.stage.GetPrimAtPath(path)
        if not prim:
            return
        prim.CreateAttribute("semantic:%s:params:semanticType" % SEMANTIC_INSTANCE,
                             Sdf.ValueTypeNames.String).Set("class")
        prim.CreateAttribute("semantic:%s:params:semanticData" % SEMANTIC_INSTANCE,
                             Sdf.ValueTypeNames.String).Set(cls)
        _ensure_api(prim, SEMANTIC_API)

    def _author_identity(self, path: str, rid: int, kind: str, cls: str, rec: Mapping) -> None:
        """The root's semantics instance, the instance key and the paint fields the material cannot take yet."""
        prim = self.stage.GetPrimAtPath(path)
        if not prim:
            return
        key = self.key_for(rid, kind)
        prim.CreateAttribute("valdrada:key", Sdf.ValueTypeNames.String).Set(key)
        self._author_semantics(path, cls)
        # The one-annotator label source: a second semantic type carries the stable key, so
        # semantic_segmentation with ["class","valdrada_key"] gives every actor root its own id and its
        # wheels/sub-parts inherit that id. It costs no extra annotator and no extra render pass.
        prim.CreateAttribute("semantic:ValdradaKey:params:semanticType", Sdf.ValueTypeNames.String).Set("valdrada_key")
        prim.CreateAttribute("semantic:ValdradaKey:params:semanticData", Sdf.ValueTypeNames.String).Set(key)
        _ensure_api(prim, "SemanticsAPI:ValdradaKey")
        for name in ("metal", "grime", "rough"):
            if name in rec:
                prim.CreateAttribute(f"valdrada:{name}", Sdf.ValueTypeNames.Float).Set(float(rec[name]))
            elif prim.GetAttribute(f"valdrada:{name}"):
                prim.RemoveProperty(f"valdrada:{name}")      # a reused slot must not keep the old actor's paint

    def _bind_paint_material(self, path: str, kind: str, paint: tuple | None) -> None:
        """Bind the Body to the kind's livery material (when the paint is white) or to its plain Paint material.

        Livery kinds carry a baked wrap the constant `displayColor` cannot express; the prototype's manifest names the
        unbound livery material (`paint.liveryMaterial`) that the conversion kept for exactly this. The taxi kinds keep
        their yellow record `col` and the plain Paint. Binding the plain material on every add also clears a previous
        actor's livery binding when the slot is reused.
        """
        entry = self.kind_entries.get(kind) or {}
        paint_entry = entry.get("paint") or {}
        target = paint_entry.get("material") or "/Vehicle/Materials/Paint"
        livery = paint_entry.get("liveryMaterial")
        if livery and paint is not None and max(abs(c - 1.0) for c in paint) < 1e-3:
            target = livery
        body = self.stage.GetPrimAtPath(f"{path}/Body")
        if not body:
            return
        rel = target[len("/Vehicle"):] if target.startswith("/Vehicle") else target
        material = self.stage.GetPrimAtPath(f"{path}{rel}")
        if not material:
            return
        UsdShade.MaterialBindingAPI(body).Bind(UsdShade.Material(material))

    # ---------------------------------------------------------------- per-tick writes
    def _active_slots(self) -> list[_Slot]:
        """The active slots, sorted by path, with the numpy arrays aligned to that order.

        The list and its arrays are rebuilt only on an add/remove (ambient churn is a few actors a tick; steady
        ticks then have no per-slot Python loop at all). `self._pose_paths` holds the same list object, so the cull
        can test `is` rather than rebuilding and comparing 600 path strings.
        """
        if not self._active_dirty and self._active_cache is not None:
            return self._active_cache
        slots = [s for s in self._slots.values() if s.active]
        slots.sort(key=lambda s: s.path)
        n = len(slots)
        base_pos = np.zeros((n, 3), np.float64)
        base_quat = np.zeros((n, 4), np.float64)
        base_quat[:, 3] = 1.0
        written_pos = np.full((n, 3), np.nan)
        written_quat = np.full((n, 4), np.nan)
        written_wheels = np.full((n, 6), np.nan)
        wheels = np.zeros((n, 6), np.float64)
        ids = np.full(n, -1, dtype=np.int64)
        for i, s in enumerate(slots):
            if s.actor_id is not None:
                ids[i] = int(s.actor_id)
            if s.pos is not None:
                base_pos[i] = s.pos
            if s.quat is not None:
                base_quat[i] = s.quat
            if s.written_pos is not None:
                written_pos[i] = s.written_pos
            if s.written_quat is not None:
                written_quat[i] = s.written_quat
            if s.written_wheels is not None:
                written_wheels[i] = s.written_wheels
            if s.wheels is not None:
                wheels[i] = s.wheels
        self._is_box = np.fromiter((s.box for s in slots), dtype=bool, count=n)
        self._active_cache = slots
        self._base_pos, self._base_quat = base_pos, base_quat
        self._written_pos, self._written_quat, self._written_wheels = written_pos, written_quat, written_wheels
        self._pose_wheels = wheels
        self._ids = ids
        self._path_index = {s.path: i for i, s in enumerate(slots)}
        self._active_dirty = False
        return slots

    def _write_poses(self, table, block, diff) -> None:
        t_start = time.perf_counter()
        active = self._active_slots()
        if not active:
            return
        n = len(active)
        pos = self._base_pos.copy()                        # parked/add-record poses; block rows override below
        quat = self._base_quat.copy()
        spin = np.zeros((n, 4), np.float64)
        steer = np.zeros((n, 2), np.float64)
        masks = np.zeros(n, np.int64)

        rows = getattr(block, "vehicles", None) if block is not None else None
        if rows is not None and len(rows):
            # one vectorised gather by id: sort the block's ids once, then map every pooled actor into the frame block
            rid = np.asarray(rows["id"], dtype=np.int64)
            order = np.argsort(rid, kind="stable")
            sids = rid[order]
            k = np.searchsorted(sids, self._ids)
            kk = np.clip(k, 0, len(sids) - 1)
            hit = sids[kk] == self._ids
            src = order[kk][hit]
            pos[hit] = np.stack([rows["x"], rows["y"], rows["z"]], axis=-1)[src]
            quat[hit] = np.stack([rows["qx"], rows["qy"], rows["qz"], rows["qw"]], axis=-1)[src]
            spin[hit] = np.repeat(np.asarray(rows["spin"][src], np.float64)[:, None], 4, axis=1)
            steer[hit] = np.repeat(np.asarray(rows["steer"][src], np.float64)[:, None], FRONT_WHEELS, axis=1)
            masks[hit] = np.asarray(rows["lamps"][src], np.int64)
        box = self._is_box
        if box.any():                                    # a box has no wheels: nothing to compare or write
            spin[box] = 0.0
            steer[box] = 0.0

        self._pose_paths = active                        # the cull's alignment key: the cached list, by identity
        self._pose_pos, self._pose_quat = pos, quat
        self._pose_wheels = np.concatenate([spin, steer], axis=1)
        # Keep every active slot's own pose current, visible or hidden: apply_cull may re-show a prim before this
        # tick's write, and _write_shown/labels must not use the pose from the frame it was hidden in.
        for j, slot in enumerate(active):
            slot.pos = tuple(float(v) for v in pos[j])
            slot.quat = tuple(float(v) for v in quat[j])
            slot.wheels = tuple(float(v) for v in self._pose_wheels[j])
        t_gather = time.perf_counter()

        # A vehicle the cull has hidden cannot contribute a pixel, so only the visible ones are written; the hidden
        # ones still get their pose kept in the arrays above, and `apply_cull` writes it back the moment one is
        # shown again. Within the visible set, a pose identical to the one the writer already holds (within
        # POSE_EPS_M / POSE_EPS_RAD) is not written again: queued and parked vehicles cost nothing per tick. The
        # threshold is far below a pixel at any range the camera resolves (1 mm at 100 m is 0.04 px).
        visible_mask = np.fromiter((bool(s.visible) for s in active), dtype=bool, count=n)
        never = ~(np.isfinite(self._written_pos).all(axis=1) & np.isfinite(self._written_quat).all(axis=1)
                  & np.isfinite(self._written_wheels).all(axis=1))
        moved = np.max(np.abs(pos - self._written_pos), axis=1) > POSE_EPS_M
        turned = (2.0 * np.arccos(np.clip(np.abs(np.einsum("ij,ij->i", quat, self._written_quat)), -1.0, 1.0))
                  > POSE_EPS_RAD)
        wheels_moved = ((np.max(np.abs(spin - self._written_wheels[:, :4]), axis=1) > POSE_EPS_RAD)
                        | (np.max(np.abs(steer - self._written_wheels[:, 4:]), axis=1) > POSE_EPS_RAD))
        changed = (never | moved | turned | wheels_moved) & visible_mask
        idx = np.nonzero(changed)[0]
        t_filter = time.perf_counter()
        if len(idx):
            on_box = self._is_box[idx]
            veh = idx[~on_box]
            if len(veh):
                self.writer.set_vehicle_poses([active[j].path for j in veh], pos[veh], quat[veh], spin[veh],
                                              steer[veh])
            boxes = idx[on_box]
            if len(boxes):
                self.rigid.set_poses([active[j].path for j in boxes], pos[boxes], quat[boxes])
            self._written_pos[idx] = pos[idx]
            self._written_quat[idx] = quat[idx]
            self._written_wheels[idx] = np.concatenate([spin[idx], steer[idx]], axis=1)
            for j in idx.tolist():                         # keep the per-slot copies (cache rebuild, pose_for)
                slot = active[j]
                slot.written_pos = tuple(float(v) for v in pos[j])
                slot.written_quat = tuple(float(v) for v in quat[j])
                slot.written_wheels = tuple(float(v) for v in self._pose_wheels[j])
                slot.pos = slot.written_pos
                slot.quat = slot.written_quat
                slot.wheels = slot.written_wheels
        t_write = time.perf_counter()
        t_slots = t_write                                 # no per-slot pose loop: the arrays are the cull's input

        t = float(getattr(diff, "timestamp", 0.0) or 0.0)
        flashed = self._flash_many(masks & 0xFF, t)
        held = np.fromiter((s.lamps for s in active), dtype=np.int64, count=n)
        todo = np.nonzero((flashed != held) & ~self._is_box)[0]      # a box has no lamp prims
        with Sdf.ChangeBlock():                             # one change notice for every lamp written this tick
            for j in todo.tolist():
                slot = active[j]
                mask = int(flashed[j])
                self.writer.set_lamps(slot.path, mask)
                slot.lamps = mask
            self.stats["lamp_writes"] += len(todo)
            t_set = time.perf_counter()                     # the writes; closing the block delivers the change notice
        t_end = time.perf_counter()

        rows_visible = int(visible_mask.sum())
        self.stats["pose_rows"] += rows_visible
        self.stats["pose_changed"] += int(len(idx))
        self.stats["pose_skipped"] += rows_visible - int(len(idx))
        self.stats["pose_ms"] = (t_write - t_filter) * 1000.0
        self.last_pose = {"active": n, "visible": rows_visible, "changed": int(len(idx)),
                          "skipped": rows_visible - int(len(idx)),
                          "gather_ms": (t_gather - t_start) * 1000.0,
                          "filter_ms": (t_filter - t_gather) * 1000.0,
                          "write_ms": (t_write - t_filter) * 1000.0,
                          "slots_ms": (t_slots - t_write) * 1000.0,
                          "lamps_ms": (t_end - t_slots) * 1000.0,
                          "lamps_set_ms": (t_set - t_slots) * 1000.0,
                          "lamps_notice_ms": (t_end - t_set) * 1000.0,
                          "total_ms": (t_end - t_start) * 1000.0}

    def _write_shown(self, paths: Sequence[str]) -> None:
        """Write the pose of prims the cull just re-showed, from the slots' own kept poses.

        The array path (`_pose_pos` and friends) is only valid for the active set it was built from: a capture can
        arrive before its tick's state (the core's state is sent asynchronously), and `apply_cull` then runs on a
        rebuilt active list while `_pose_pos` still belongs to the older one. The slot's `pos`/`quat`/`wheels` are
        kept current for every slot that was written (and for parked slots at add), so this path is always coherent.
        """
        active = self._active_slots()
        rows = [(self._path_index[p], active[self._path_index[p]]) for p in paths if p in self._path_index]
        rows = [(i, s) for i, s in rows if s.pos is not None and s.quat is not None]
        if not rows:
            return
        pos = np.array([s.pos for _i, s in rows], dtype=np.float64).reshape(-1, 3)
        quat = np.array([s.quat for _i, s in rows], dtype=np.float64).reshape(-1, 4)
        wheels = np.array([s.wheels or (0.0,) * 6 for _i, s in rows], dtype=np.float64).reshape(-1, 6)
        on_box = [s.box for _i, s in rows]
        veh = [k for k, b in enumerate(on_box) if not b]
        if veh:
            self.writer.set_vehicle_poses([rows[k][1].path for k in veh], pos[veh], quat[veh], wheels[veh][:, :4],
                                          wheels[veh][:, 4:])
        boxes = [k for k, b in enumerate(on_box) if b]
        if boxes:
            self.rigid.set_poses([rows[k][1].path for k in boxes], pos[boxes], quat[boxes])
        for k, (i, slot) in enumerate(rows):
            wp = tuple(float(v) for v in pos[k])
            wq = tuple(float(v) for v in quat[k])
            ww = tuple(float(v) for v in wheels[k])
            slot.written_pos = slot.pos = wp
            slot.written_quat = slot.quat = wq
            slot.written_wheels = slot.wheels = ww
            if len(self._written_pos) == len(active):
                self._written_pos[i] = wp
                self._written_quat[i] = wq
                self._written_wheels[i] = ww

    def _flash(self, mask: int, t: float) -> int:
        """Blinkers flash at 1.5 Hz and sirens alternate red/blue at 2.3 Hz on the simulation clock.

        The clock is the pool's, as sim/sim/fleet24.js does (`step(0.5, fract(t*1.5))`, `fract(t*2.3)`) and
        Unreal's M_client_lamp does (blink = step(0.5, frac(T*1.5)); red siren = step(0.5, frac(T*2.3)), blue the
        rest), so the pooled lamp state stays a pure function of the state's timestamp. The ATRK byte has one siren
        bit; the pool turns it into the internal red/blue phase bits the writer reads.
        """
        return int(self._flash_many(np.array([mask], dtype=np.int64), t)[0])

    def _flash_many(self, masks: np.ndarray, t: float) -> np.ndarray:
        """`_flash` for an array of lamp bytes at one state time (the pool's per-tick lamp phase)."""
        out = np.asarray(masks, dtype=np.int64).copy()
        if self.flash and (t * 1.5) % 1.0 < 0.5:
            out &= ~(LAMP_BLINKL | LAMP_BLINKR)
        siren = (out & LAMP_SIREN) != 0
        if siren.any():
            out[siren] = (out[siren] & ~LAMP_SIREN) | (LAMP_SIREN_RED if (t * 2.3) % 1.0 >= 0.5 else LAMP_SIREN_BLUE)
        return out


    # ---------------------------------------------------------------- view cull
    def bounds_for_kind(self, kind: str) -> tuple[np.ndarray, float]:
        """The kind's bounding sphere in the prototype frame (ATRK: footprint origin, +Z forward)."""
        cached = self.kind_bounds.get(kind)
        if cached is not None:
            return cached
        entry = self.kind_entries.get(kind) or {}
        bbox = entry.get("bbox") or {}
        mn, mx = bbox.get("min"), bbox.get("max")
        if self.prototype_for(kind) is None:        # a box kind: the hello's size, whatever the manifest says
            w, h, l = self.kind_sizes.get(kind, BOX_DEFAULT_SIZE)
            centre, radius = np.array([0.0, h * 0.5, 0.0]), 0.5 * float(np.sqrt(w * w + h * h + l * l))
        elif mn is not None and mx is not None:
            mn = np.asarray(mn, dtype=np.float64)
            mx = np.asarray(mx, dtype=np.float64)
            centre, radius = (mn + mx) * 0.5, float(np.linalg.norm(mx - mn) * 0.5)
        else:
            dims = entry.get("dims") or {}
            w, h, l = (float(dims.get(k, d)) for k, d in (("width_x", 2.0), ("height_y", 1.6), ("length_z", 5.0)))
            centre, radius = np.array([0.0, h * 0.5, 0.0]), 0.5 * float(np.sqrt(w * w + h * h + l * l))
        self.kind_bounds[kind] = (centre, radius)
        return centre, radius

    def drawn_triangles(self) -> int:
        """The manifest's triangle count of the vehicles currently drawn (visible and active)."""
        total = 0
        for slot in self._slots.values():
            if slot.active and slot.visible:
                total += int((self.kind_entries.get(slot.kind) or {}).get("triangles") or 0)
        return total

    def apply_cull(self, camera: Mapping | None = None) -> dict:
        """Hide the active prims `self.cull_policy` says the capture camera cannot see (see `CullPolicy`).

        Called on the stage's thread before every capture; the camera block is the capture request's own
        (`pos`, `quat` xyzw, `fov_y_deg`, `aspect`, `near`, in the protocol's camera frame). Only visibility changes:
        the pool, its poses and its prims are untouched, and a prim re-entering the view is shown with the pose it
        already has. Returns `{drawn, culled, changed}` for the host's telemetry. Vectorised over the active set (one
        numpy pass, ~1 ms at 500 vehicles), because this runs inside every capture's tick.
        """
        active = self._active_slots()
        n = len(active)
        policy = self.cull_policy
        if policy is None or not camera or not n or (not policy.frustum and policy.distance_m <= 0.0):
            return {"drawn": n, "culled": 0, "changed": 0}
        try:
            frusta = _frusta(camera)
        except (TypeError, ValueError):
            return {"drawn": n, "culled": 0, "changed": 0}

        # the pose arrays the state already built (same sorted active set), else the slots' own kept poses
        pos = self._pose_pos if self._pose_paths is active else None
        if pos is not None:
            quat = self._pose_quat
            placeable = np.ones(n, dtype=bool)
        else:
            pos = np.zeros((n, 3), dtype=np.float64)
            quat = np.zeros((n, 4), dtype=np.float64)
            quat[:, 3] = 1.0
            placeable = np.ones(n, dtype=bool)
            for i, slot in enumerate(active):
                if slot.pos is None or slot.quat is None:
                    placeable[i] = False          # fail open: draw what the pool cannot place
                else:
                    pos[i] = slot.pos
                    quat[i] = slot.quat
        centre_local = np.empty((n, 3), dtype=np.float64)
        radius = np.empty(n, dtype=np.float64)
        for i, slot in enumerate(active):
            c, r = self.bounds_for_kind(slot.kind)
            centre_local[i] = c
            radius[i] = r
        centre = pos + _rotate(quat, centre_local)
        r = radius + float(policy.margin_m)
        outside = _outside_all(frusta, centre, r, frustum=policy.frustum, distance_m=policy.distance_m)
        visible = placeable & ~outside
        current = np.fromiter((s.visible for s in active), dtype=bool, count=n)
        flip = np.nonzero(visible != current)[0]
        hide: list[str] = []
        show: list[str] = []
        for i in flip.tolist():
            active[i].visible = bool(visible[i])
            (show if visible[i] else hide).append(active[i].path)
        changed = len(flip)
        if changed:
            with Sdf.ChangeBlock():
                if hide:
                    self.writer.set_visible_many(hide, False)
                if show:
                    self.writer.set_visible_many(show, True)
                    self._write_shown(show)          # the pose was skipped while hidden; draw the current one
        drawn = int(visible.sum())
        culled = n - drawn
        self.cull_stats = {"drawn": drawn, "culled": culled, "culls": self.cull_stats.get("culls", 0) + 1,
                           "hidden_total": culled, "changed": changed}
        return {"drawn": drawn, "culled": culled, "changed": changed}

def _ensure_api(prim: Usd.Prim, api: str) -> bool:
    """Prepend one apiSchemas entry on the prim's spec in the stage's edit-target layer (usd-core has no Semantics)."""
    layer = prim.GetStage().GetEditTarget().GetLayer()
    spec = layer.GetPrimAtPath(prim.GetPath()) or Sdf.CreatePrimInLayer(layer, prim.GetPath())
    if spec is None:
        return False
    op = spec.GetInfo("apiSchemas") if spec.HasInfo("apiSchemas") else Sdf.TokenListOp()
    names = [str(x) for x in list(op.prependedItems) + list(op.explicitItems) + list(op.appendedItems)]
    if api in names:
        return False
    op.prependedItems = [str(x) for x in op.prependedItems] + [api]
    spec.SetInfo("apiSchemas", op)
    return True


def lamp_cover_faces(root: Usd.Prim) -> dict:
    """{glass mesh name: Vt.IntArray of its faces lying over a lamp lens} of a vehicle prototype (its root prim): a
    face whose centroid is within LAMP_COVER_M of a lens point (vertex or face centroid) of any ``Lamps/*`` mesh, in a
    connected glass piece whose covered faces total at most LAMP_COVER_WINDOW_M2 (a larger one is a window)."""
    out: dict = {}
    lamps = root.GetChild("Lamps") if root else None
    glass = root.GetChild("Glass") if root else None
    lens = [_face_points(m) for m in (lamps.GetChildren() if lamps else ()) if m.IsA(UsdGeom.Mesh)]
    if not lens or not glass:
        return out
    lens_pts = np.unique(np.round(np.concatenate([np.concatenate([p, c]) for p, c in lens]), 2), axis=0)  # 1 cm grid
    if not len(lens_pts):
        return out
    lo, hi = lens_pts.min(axis=0) - LAMP_COVER_M, lens_pts.max(axis=0) + LAMP_COVER_M
    l2 = (lens_pts ** 2).sum(axis=1)
    for mesh in glass.GetChildren():
        if not mesh.IsA(UsdGeom.Mesh):
            continue
        centroids, _nrm, area = _face_frames(mesh)
        near = np.zeros(len(centroids), dtype=bool)
        todo = np.nonzero(((centroids >= lo) & (centroids <= hi)).all(axis=1))[0]
        for start in range(0, len(todo), 1024):
            rows = todo[start:start + 1024]
            c = centroids[rows]
            d2 = ((c ** 2).sum(axis=1)[:, None] + l2[None, :] - 2.0 * (c @ lens_pts.T)).min(axis=1)
            near[rows] = d2 <= LAMP_COVER_M ** 2
        if not near.any():
            continue
        piece = _face_pieces(mesh)
        covered = np.bincount(piece[near], weights=area[near], minlength=int(piece.max()) + 1)
        near &= covered[piece] <= LAMP_COVER_WINDOW_M2
        if near.any():
            out[mesh.GetName()] = Vt.IntArray([int(i) for i in np.nonzero(near)[0]])
    return out


def _face_pieces(prim: Usd.Prim) -> np.ndarray:
    """Per face of a mesh, the label of its connected piece (faces sharing a vertex position, welded at 1 mm)."""
    mesh = UsdGeom.Mesh(prim)
    pts = np.asarray(mesh.GetPointsAttr().Get() or [], dtype=np.float64).reshape(-1, 3)
    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get() or [], dtype=np.int64)
    idx = np.asarray(mesh.GetFaceVertexIndicesAttr().Get() or [], dtype=np.int64)
    if not len(counts):
        return np.zeros(0, dtype=np.int64)
    weld = np.unique(np.round(pts, 3), axis=0, return_inverse=True)[1].ravel()[idx]
    parent = list(range(int(weld.max()) + 1))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    starts = np.concatenate([[0], np.cumsum(counts)[:-1]])
    for s, n in zip(starts.tolist(), counts.tolist()):
        r0 = find(int(weld[s]))
        for v in weld[s + 1:s + n].tolist():
            r = find(v)
            if r != r0:
                parent[r] = r0
    roots = np.array([find(int(weld[s])) for s in starts.tolist()], dtype=np.int64)
    return np.unique(roots, return_inverse=True)[1].ravel()


WINDSHIELD_MIN_FORWARD = 0.3   # a windshield face's outward normal leans forward (+z) and up at least this much
CABIN_BEHIND_M = 0.03          # a cabin face lies at least this far behind the windshield's plane


def windshield_faces(root: Usd.Prim) -> dict:
    """{glass mesh name: Vt.IntArray} of a vehicle prototype's windshield: the glass faces (lamp covers excluded) of the
    front half whose outward normal (away from the glass's centre) points forward (+z) and up. Parity row 68's check
    measures the cabin through these faces."""
    out: dict = {}
    glass = root.GetChild("Glass") if root else None
    if not glass:
        return out
    covers = lamp_cover_faces(root)
    meshes = [m for m in glass.GetChildren() if m.IsA(UsdGeom.Mesh)]
    geo = {m.GetName(): _face_frames(m) for m in meshes}
    allc = np.concatenate([g[0] for g in geo.values()]) if geo else np.zeros((0, 3))
    if not len(allc):
        return out
    centre = allc.mean(axis=0)
    for name, (cen, nrm, _area) in geo.items():
        nrm = np.where(((cen - centre) * nrm).sum(axis=1)[:, None] < 0.0, -nrm, nrm)     # outward
        pick = ((cen[:, 2] > centre[2]) & (nrm[:, 2] > WINDSHIELD_MIN_FORWARD)
                & (nrm[:, 1] > WINDSHIELD_MIN_FORWARD))
        pick[np.asarray(covers.get(name, []), dtype=np.int64)] = False
        if pick.any():
            out[name] = Vt.IntArray([int(i) for i in np.nonzero(pick)[0]])
    return out


def cabin_faces(root: Usd.Prim) -> dict:
    """{detail mesh name: Vt.IntArray} of the ``BodyDetail`` faces behind the windshield's plane (by CABIN_BEHIND_M) and
    behind its front edge: everything the windshield shows when it is see-through (seats, dashboard, steering wheel), and
    nothing that lies on or in front of it (wipers, hood, grille and bumper, which a steep plane would otherwise reach)."""
    out: dict = {}
    shield = windshield_faces(root)
    detail = root.GetChild("BodyDetail") if root else None
    if not shield or not detail:
        return out
    cs, ns, ws = [], [], []
    for name, faces in shield.items():
        cen, nrm, area = _face_frames(root.GetChild("Glass").GetChild(name))
        idx = np.asarray(faces, dtype=np.int64)
        cs.append(cen[idx])
        ns.append(nrm[idx] * np.sign(nrm[idx, 2:3] + 1e-9))      # forward-facing
        ws.append(area[idx])
    cen, nrm, w = np.concatenate(cs), np.concatenate(ns), np.concatenate(ws)
    c = (cen * w[:, None]).sum(axis=0) / max(w.sum(), 1e-12)
    n = (nrm * w[:, None]).sum(axis=0)
    n /= max(np.linalg.norm(n), 1e-12)
    for mesh in detail.GetChildren():
        if not mesh.IsA(UsdGeom.Mesh):
            continue
        dcen, _n, _a = _face_frames(mesh)
        behind = (((dcen - c) @ n) < -CABIN_BEHIND_M) & (dcen[:, 2] < cen[:, 2].max())
        if behind.any():
            out[mesh.GetName()] = Vt.IntArray([int(i) for i in np.nonzero(behind)[0]])
    return out


def _face_frames(prim: Usd.Prim) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per-face centroids, unit normals (from each face's first three vertices, winding as authored) and areas of a
    mesh, in its stage's world frame (the prototype frame)."""
    pts, centroids = _face_points(prim)
    mesh = UsdGeom.Mesh(prim)
    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get() or [], dtype=np.int64)
    idx = np.asarray(mesh.GetFaceVertexIndicesAttr().Get() or [], dtype=np.int64)
    if not len(counts):
        return centroids, np.zeros((0, 3)), np.zeros(0)
    starts = np.concatenate([[0], np.cumsum(counts)[:-1]])
    a, b, c = pts[idx[starts]], pts[idx[starts + 1]], pts[idx[starts + 2]]
    cross = np.cross(b - a, c - a)
    norm = np.linalg.norm(cross, axis=1)
    return centroids, cross / np.maximum(norm, 1e-12)[:, None], 0.5 * norm


def _face_points(prim: Usd.Prim) -> tuple[np.ndarray, np.ndarray]:
    """A mesh's points and per-face centroids (polygons of any size), in its stage's world frame (the prototype frame)."""
    mesh = UsdGeom.Mesh(prim)
    pts = np.asarray(mesh.GetPointsAttr().Get() or [], dtype=np.float64).reshape(-1, 3)
    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get() or [], dtype=np.int64)
    idx = np.asarray(mesh.GetFaceVertexIndicesAttr().Get() or [], dtype=np.int64)
    m = np.array(UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default()), dtype=np.float64)
    pts = pts @ m[:3, :3] + m[3, :3]
    if not len(counts) or not len(pts):
        return pts, np.zeros((0, 3))
    starts = np.concatenate([[0], np.cumsum(counts)[:-1]])
    centroids = np.add.reduceat(pts[idx], starts, axis=0) / counts[:, None]
    return pts, centroids


def _rotate(q: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Rotate (..., 3) vectors by (..., 4) **xyzw** quaternions (the pose and protocol order; no normalisation)."""
    q = np.asarray(q, dtype=np.float64)
    v = np.asarray(v, dtype=np.float64)
    w = q[..., 3:4]                       # xyzw: w is the LAST component (the writer's row math uses wxyz)
    qv = q[..., 0:3]
    t = 2.0 * np.cross(qv, v)
    return v + w * t + np.cross(qv, t)

def _frusta(camera) -> list[tuple]:
    """(position, right, up, forward, tan_x, tan_y, near) of each capture camera block (one mapping or a sequence).

    The block is the capture request's own: `pos`, `quat` xyzw, `fov_y_deg`, `aspect`, `near`, in the protocol's camera
    frame (the camera looks down its local -Z). A sequence is the cameras the cull must keep drawn together.
    """
    cameras = camera if isinstance(camera, (list, tuple)) else (camera,)
    out = []
    for block in cameras:
        cam = np.asarray(block.get("pos") or (0.0, 0.0, 0.0), dtype=np.float64).reshape(3)
        quat = np.asarray(block.get("quat") or (0.0, 0.0, 0.0, 1.0), dtype=np.float64).reshape(4)
        tan_y = float(np.tan(np.deg2rad(float(block.get("fov_y_deg") or 90.0)) * 0.5))
        tan_x = tan_y * float(block.get("aspect") or (16.0 / 9.0))
        axes = _rotate(quat[None, :], np.eye(3, dtype=np.float64))     # camera-local x, y, z in world
        out.append((cam, axes[0], axes[1], -axes[2], tan_x, tan_y, float(block.get("near", 0.1))))
    return out


def _outside_all(frusta: Sequence[tuple], centre: np.ndarray, radius: np.ndarray, *, frustum: bool,
                 distance_m: float) -> np.ndarray:
    """Spheres (centre (n, 3), radius (n,)) that no camera of `frusta` can see: outside every frustum (when the
    frustum rule is on), or farther than `distance_m` from every camera (when it is set). One camera is the usual case;
    several keep the union drawn, so a tick of capture groups at different poses does not toggle prims between them."""
    n = len(centre)
    out_frustum = np.ones(n, dtype=bool) if frustum else np.zeros(n, dtype=bool)
    out_distance = np.ones(n, dtype=bool) if distance_m > 0.0 else np.zeros(n, dtype=bool)
    for cam, right, up, forward, tan_x, tan_y, near in frusta:
        rel = centre - cam
        if frustum:
            depth = rel @ forward + radius                  # the near end of the expanded sphere
            out_frustum &= ((depth <= near) | (np.abs(rel @ right) - radius > depth * tan_x)
                            | (np.abs(rel @ up) - radius > depth * tan_y))
        if distance_m > 0.0:
            out_distance &= np.linalg.norm(rel, axis=1) - radius > float(distance_m)
    return out_frustum | out_distance


class CullHistory:
    """The cameras one capture's cull must keep drawn: its own plus those of the previous frame.

    A tick with several capture groups at different poses used to hide and show hundreds of prims between its captures
    (a USD visibility change is a Hydra resync, ~50 ms per prim: 5-20 s per capture). Culling against the union of the
    cameras of this and the previous frame keeps the set stable from the second tick on. The current camera is always
    in the list (never dropped by the caps); only the older ones are: at most `per_frame` distinct cameras are
    remembered per frame and at most `max_cameras` returned (the current one plus the newest others), so a very large
    camera fleet shrinks the union towards the current camera. Only frames {frame, frame-1} are kept: a frame number
    that goes backwards (a restarted core) clears the history, and an unknown frame (None) gets no history at all.
    """

    def __init__(self, max_cameras: int = 8, per_frame: int = 8):
        self.max_cameras = max(1, int(max_cameras))
        self.per_frame = max(1, int(per_frame))
        self._frames: dict[int, dict] = {}

    @staticmethod
    def key(camera) -> tuple:
        return (tuple(camera.get("pos") or ()), tuple(camera.get("quat") or ()), camera.get("fov_y_deg"),
                camera.get("aspect"), camera.get("near"))

    def cameras(self, camera, frame):
        """`camera` alone (a mapping) when there is nothing else to keep drawn, else a list ending with `camera`."""
        if not camera or frame is None:
            return camera
        frame = int(frame)
        if self._frames and frame < max(self._frames):
            self._frames.clear()
        for old in [f for f in self._frames if f < frame - 1]:
            del self._frames[old]
        key = self.key(camera)
        row = self._frames.setdefault(frame, {})
        if key in row or len(row) < self.per_frame:
            row[key] = camera
        others: dict = {}
        for f in sorted(self._frames):
            for k, c in self._frames[f].items():
                if k != key:
                    others.pop(k, None)
                    others[k] = c
        if not others:
            return camera
        keep = self.max_cameras - 1
        return (list(others.values())[-keep:] if keep else []) + [camera]


def _resolve(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else REPO / p
