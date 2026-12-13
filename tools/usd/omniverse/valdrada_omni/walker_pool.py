"""Walker pools: the core's pedestrians drawn as live UsdSkel walkers (M1, host-testable half).

One prim per live walker, reused through a per-body freelist so a busy session's prim count stays at each Rocketbox
body's high-water mark instead of growing with every spawn. `WalkerPool` consumes B1's `ActorTable` and its per-state
`ActorDiff` (`actors.py`): an `actors.add` of type ``walker`` creates/binds a prim, an `actors.remove` hides it and
returns its path to the body's freelist, and every state's ATRK frame block writes the root pose and the 66-joint
skeleton pose through a `walker_writers.SkelWriter`.

Bodies. The core's crowd has 86 variants (`render.hello`'s ``walker_variants``: the 37 CARLA peds24 variants, then the
49 Rocketbox rb27 bodies, `docs/specs/actor-tracks.md`). Only the Rocketbox bodies are exported (`out/usd/walkers/`),
so a CARLA variant index is substituted with the rule `manifest.substitutions` records (gender/age class bucket, then
``variant % bucket.length``; empty bucket -> ``variant % 49`` over all bodies). An add record carries the crowd's
``variant`` as a skin fraction [0, 1); it indexes the crowd's weighted pool exactly as `client/src/sim/crowd.js` does
(``pool[min(len-1, floor(variant * len(pool)))]``; the weights are the rb27 manifest's own ``weight`` values, defaulting
to crowd.js's rule for the peds24 entries). The procedural blueprint (``walker.pedestrian.procedural``) is the only
blueprint when the core runs with no variant table (`--pedestrians procedural`); its record's ``variant`` is then a
skin fraction over the 49 Rocketbox bodies and is hashed with the actor id into ``body_order`` uniformly
(``int(hash(variant * 1e6, id) * 49)``), so every body is drawn and no draw takes the CARLA substitution path. A CARLA
body is never drawn; the pool records the substitutions it made.

Driving. The record gives ``phase`` [0,1), ``hz``, ``v``, ``amp``, ``pace``, ``sxz``, ``sy`` (44 bytes). The layer
contract (`out/usd/walkers/README.md`) is followed per tick:

* root translate = the record's ``x, y, z`` (feet on the pavement, tile frame x east, y up, z south); root orient =
  ``R_y(yaw - 90 deg)`` because the model faces +X and the sim faces +Z at yaw 0;
* body scale, written every tick as the root prim's uniform ``xformOp:scale = (K, K, K)``: Unreal's height rule
  (`ValdradaCrowd.cpp` DrawWalkerBodies, crowd.js ``_heightScale``), ``K = clamp(target * (0.96 + 0.08 * hash(seed, 3))
  / bodyHeight, 0.7, 1.1)`` with ``target`` 1.77 m (male), 1.65 m (female), 1.22 m (child) and ``seed`` the walker's skin
  fraction. The record's ``sxz``/``sy`` do not size a Rocketbox body (they size the capsule stand-in below);
* clip: walk while ``amp > 0.5``, idle otherwise, chosen from the walk style table (style from the walker's seed, build
  and speed as crowd.js picks it, `manifest.styles`) filtered to the walker's age class; walk clip minimises
  ``|log(speed / (clip.speed * gait))|``, idle clip by ``floor(seed*7.13*len)``. Above 2.6 m/s a body that has a run
  clip (``kind == "run"``: the body's own ``runClip`` or its age's) plays it; the export's `s_rushed_run` is every body's `runClip`. The export holds only 100STYLE ``s_*`` clips (see NOTICE.md), so the child gen2 clips
  ``walk_f``/``walk_m``/``idle_b`` map to ``s_neutral_walk``/``s_neutral_idle``;
* one clip clock per slot, exactly crowd.js's: first sight seeds ``clock = (phase*13.7 % 1) * clip.frames``; a clip
  change or a reused slot resets to ``0`` for a walk clip or ``(variant*97.1 % 1) * clip.frames`` for an idle; each
  state adds ``dt * clip.fps * rate * (pace if walk else 1)`` with ``dt`` from the state diff, ``rate =
  clamp(v / (clip.speed * gait), 0.5, 2.3)``, ``gait = body.hipsH / 1.05008 * K``. The sampled phase is
  ``(clock % clip.frames) / clip.frames``; the record's ``phase`` only seeds the clock (the core's gait cycle is one
  per 1.43 m, the clips are not, so reading it as clip time would slide the feet);
* pose = ``pose_at(clip, phase)`` (the reference sampler copied from `tools/usd/walkers_to_usd.py` / the README);
  rotations nlerp shortest arc, translations lerp; hips translation scaled by ``body.hipsH / clip.hipsH``; every other
  joint keeps the layer's rest translation; the root joint becomes ``(0, -ground, 0)`` with the clip's interpolated
  per-body ground offset from ``clips.npz``; a ``valid == 0`` joint keeps its rest value;
* blend to the idle pose by ``w = clamp(amp, 0, 1)`` (``w == 1`` is exactly the walk sample, ``w == 0`` exactly idle).

Capsules (parity row 69). A walker whose Rocketbox layer is missing (or whose variant resolves to no body) is drawn as
Unreal's stand-in instead of being skipped: an upright cylinder (Unreal's `BasicShapes/Cylinder`) 0.42 m x 1.72 m scaled by the record's ``sxz`` / ``sy``,
feet at the record's point, labelled and keyed exactly like a body (``pedestrian``, ``ped:api<id>``), written by
`rigid.RigidDrawer`; it has no skeleton.

Semantics: each root gets one ``SemanticsAPI:Semantics`` instance with ``semanticType "class"`` and ``semanticData`` =
the pedestrian class name from `tools/usd/omniverse/semantic_classes.json`, plus ``valdrada:key`` =
``ped:api<id>`` for API actors (< 1,000,000) or ``ped:<id>`` otherwise, mirroring `pools.VehiclePool`.

Standard library, numpy and pxr. No Kit.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np

from pxr import Sdf, Usd, UsdGeom

from .actors import API_IDS_BELOW
from .pools import CullPolicy, _frusta, _outside_all
from .rigid import RigidDrawer

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
WALKERS_DIR = REPO / "out" / "usd" / "walkers"
SEMANTIC_CLASSES_JSON = REPO / "tools" / "usd" / "omniverse" / "semantic_classes.json"
CROWD_MANIFEST = REPO / "client" / "public" / "models" / "peds24" / "manifest.json"
RB27_MANIFEST = REPO / "client" / "public" / "models" / "peds24" / "rb27" / "manifest.json"

JOINTS = 66
HIPS_JOINT = 1
ROOT_JOINT = 0
REF_HIPS = 1.05008                  # crowd.js S.refHips (README's gait constant)
WALK_AMP = 0.5                      # crowd.js `walking = amp > 0.5`
SEMANTIC_INSTANCE = "Semantics"
SEMANTIC_API = "SemanticsAPI:" + SEMANTIC_INSTANCE
WALKER_TYPES = ("walker",)

# Unreal's walker height rule (ValdradaCrowd.cpp DrawWalkerBodies, crowd.js TARGET_H / _heightScale): the body is drawn at
# `clamp(target * (0.96 + 0.08 * hash(seed, 3)) / bodyHeight, 0.7, 1.1)` uniformly, target by gender and age; the
# record's sxz/sy do NOT size a Rocketbox body (they only size the capsule stand-in).
TARGET_H = {"m": 1.77, "f": 1.65, "child": 1.22}
SCALE_MIN, SCALE_MAX = 0.7, 1.1
RUN_SPEED = 2.6                     # m/s: above it a walker that has a run clip plays it (Unreal: `R.V > 2.6f && C.Anim[2]`)
CAPSULE_BODY = "capsule"            # the pool key of a walker drawn as a capsule (no Rocketbox layer for it)
CAPSULE_DIAMETER = 0.42             # Unreal's stand-in: a 0.42 m x 1.72 m cylinder, scaled by the record's sxz / sy
CAPSULE_HEIGHT = 1.72
CAPSULE_COLOR = (0.78, 0.70, 0.62)   # the stand-in's flat skin tone (Unreal draws its cylinder in the default material)


def pose_at(clip, phase):
    """The published reference sampler (out/usd/walkers/README.md; tools/usd/walkers_to_usd.py `pose_at`).

    clip: {'q': [F, 66, 4], 't': [F, 66, 3], 'frames': F}; phase 0..1 loops. Returns
    (rotations [66,4] float32, translations [66,3] float32, i0, i1, a).
    """
    F = int(clip["frames"])
    s = (float(phase) % 1.0) * F
    i0 = int(s) % F
    i1 = (i0 + 1) % F
    a = s - int(s)
    q0, q1 = clip["q"][i0].astype(np.float64), clip["q"][i1].astype(np.float64)
    if np.dot(q0.ravel(), q1.ravel()) < 0:
        q1 = -q1
    q = q0 + (q1 - q0) * a
    q /= np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-12)
    t = clip["t"][i0] + (clip["t"][i1] - clip["t"][i0]) * a
    return q.astype(np.float32), t.astype(np.float32), i0, i1, a


def procedural_body_index(variant, actor_id: int, n: int) -> int:
    """The Rocketbox body index a procedural walker's skin fraction maps to, uniform over all `n` bodies.

    The core's ``--pedestrians procedural`` mode sends no variant table: the only walker blueprint is
    ``walker.pedestrian.procedural`` and the add record's ``variant`` is the walker's skin [0, 1). Hash it with the
    actor id into ``[0, n)`` so every body is drawn (the old ``int(variant * n)`` was then read as a CARLA blueprint
    index, sending 37 of every 49 draws through the substitution path and only reaching 12 bodies directly).
    """
    v = _skin_fraction(variant)
    return int(_js_hash(int(v * 1e6), int(actor_id)) * int(n)) % max(1, int(n))

def _skin_fraction(variant) -> float:
    """An add record's ``variant`` (the crowd's skin) as a float in [0, 1); strings/composites fall back to 0.5."""
    if isinstance(variant, (int, np.integer)) and not isinstance(variant, bool):
        return 0.5
    try:
        v = float(variant)
    except (TypeError, ValueError):
        return 0.5
    if not math.isfinite(v):
        return 0.5
    if v > 1.0:
        return 0.5
    return min(1.0 - 1e-12, max(0.0, v))

def _js_hash(a: int, b: int = 0) -> float:
    """crowd.js `hash`: Math.imul mixing, ((h >>> 0) % 100003) / 100003."""
    h = ((int(a) & 0xFFFFFFFF) ^ 0x9E3779B9) & 0xFFFFFFFF
    h = (h * 0x85EBCA6B) & 0xFFFFFFFF
    h ^= ((int(b) & 0xFFFFFFFF) * 0xC2B2AE35) & 0xFFFFFFFF
    h &= 0xFFFFFFFF
    h ^= h >> 15
    h = (h * 0x2C1B3C6D) & 0xFFFFFFFF
    h ^= h >> 12
    return (h % 100003) / 100003.0


@dataclass
class _Slot:
    """One pooled prim: a stable path, the Rocketbox body it is bound to, and the actor using it now."""

    path: str
    body: str
    actor_id: int | None = None
    active: bool = False
    entry: dict | None = None
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)   # the drawn body scale (uniform K; a capsule's (sxz, sy, sxz))
    clip_name: str | None = None
    clip_time: float | None = None                        # the clip clock in frames (crowd.js st.tA)
    gait: dict | None = None
    pos: tuple | None = None                              # this tick's root position (cull input)
    quat: tuple | None = None                             # this tick's root rotation, xyzw
    visible: bool = True                                  # the cull visibility last authored
    capsule: bool = False                                 # drawn as a capsule: no skeleton, written by the rigid drawer
    rec: dict | None = None                               # the add record this slot draws (a rebalance re-adds an evicted walker from it)


class WalkerPool:
    """Draw the core's walkers: create/remove prims from the diff, drive the skeleton every state.

    walkers_dir: `out/usd/walkers` (relative paths resolve against the repository): `manifest.json`, `clips.npz` and
    the 49 `<body>.usda` layers. clips: an override for the npz path (defaults to `<walkers_dir>/clips.npz`).
    variant_table: the hello's ``walker_variants`` (list of {index, body, age, build, ...}); ``set_variants`` does the
    same when the hello arrives.

    A body with no exported layer is drawn as a capsule (``missing_bodies`` records it; Unreal's stand-in, parity row 69),
    labelled and keyed like any walker; a CARLA variant is always substituted (`manifest.substitutions`), never
    referenced as a layer.
    """

    def __init__(self, stage: Usd.Stage, writer, walkers_dir: str | Path = "out/usd/walkers",
                 clips: str | Path | None = None, *, variant_table: Sequence | None = None,
                 semantic_classes_path: str | Path | None = SEMANTIC_CLASSES_JSON,
                 root_path: str = "/Sim/Walkers", cull: CullPolicy | None = None, log=None,
                 max_slots: int | None = None, max_dt: float = 0.1):
        self.stage = stage
        self.writer = writer
        self.walkers_dir = _resolve(walkers_dir or WALKERS_DIR)
        self.root_path = str(root_path).rstrip("/")
        self.log = log or (lambda msg: None)

        manifest_path = self.walkers_dir / "manifest.json"
        with open(manifest_path, encoding="utf-8") as f:
            self.manifest = json.load(f)
        self.by_body: dict[str, dict] = dict(self.manifest.get("byBody") or {})
        self.blueprints: dict[str, dict] = dict(self.manifest.get("blueprints") or {})
        self.substitutions: dict[str, dict] = dict(self.manifest.get("substitutions") or {})
        self.styles: list[dict] = list(self.manifest.get("styles") or [])
        self.body_order: list[str] = [name for name, _ in
                                      sorted(self.by_body.items(), key=lambda kv: int(kv[1].get("variantIndex", 0)))]
        self.rb27_layers = {str(self.by_body[b].get("layer") or (b + ".usda")) for b in self.body_order}
        self.rb27_layer_stems = {Path(layer).stem for layer in self.rb27_layers}
        # The peds24 bodies a CARLA variant would name if it were ever exported (peds_to_usd's SK_* layers): the check
        # asserts no referenced layer is one of these (and no layer outside the 49 rb27 ones).
        self.carla_body_stems = _carla_body_stems(CROWD_MANIFEST)
        self._style_bag: list[int] = []
        for st in self.styles:
            w = int(st.get("weight27", 0) or 0)
            self._style_bag.extend([int(st.get("index", 0))] * w)

        with open(_resolve(semantic_classes_path or SEMANTIC_CLASSES_JSON), encoding="utf-8") as f:
            rows = json.load(f)
        classes = {str(r["name"]): int(r["id"]) for r in rows}
        if "pedestrian" not in classes:
            raise ValueError("the semantic class table has no 'pedestrian' row")
        self.pedestrian_class = "pedestrian"
        self.semantic_classes = classes

        z = np.load(str(_resolve(clips or (self.walkers_dir / "clips.npz"))), allow_pickle=False)
        self.arrays = z
        self.rotations_all = z["rotations"]
        self.translations_all = z["translations"]
        self.valid_all = z["valid"]
        self.ground_all = z["ground"]
        self.body_names = [str(s) for s in z["body_names"]]
        self.hips_joint = int(z["hips_joint"])
        self.root_joint = int(z["root_joint"])
        self.fps = float(z["fps"])
        self.clips: dict[str, dict] = {}
        for i, name in enumerate(str(s) for s in z["clip_names"]):
            off, n = int(z["clip_offsets"][i]), int(z["clip_frames"][i])
            self.clips[name] = {
                "name": name, "q": self.rotations_all[off:off + n], "t": self.translations_all[off:off + n],
                "frames": n, "kind": str(z["clip_kind"][i]), "age": str(z["clip_age"][i]),
                "fps": float(z["clip_fps"][i]), "speed": float(z["clip_speed"][i]),
                "hipsH": float(z["clip_hipsH"][i]), "offset": off, "index": i,
            }
        self._body_index = {name: i for i, name in enumerate(self.body_names)}
        self._rest_cache: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self._run_clips: dict[str, dict] = {}              # age -> the first exported run clip
        for clip in self.clips.values():
            if clip["kind"] == "run":
                self._run_clips.setdefault(clip["age"], clip)

        self.variant_table: list[dict] = []
        self.variant_pool: list[int] = []
        self._slots: dict[str, _Slot] = {}
        self._by_actor: dict[int, _Slot] = {}
        self._free: dict[str, list[str]] = {}
        # --stream: a fixed pool. Every slot is its own referenced skinned mesh (~11 MiB of GPU each, never instanced), and the
        # ring's ~500 walkers change at every teleport, so an unbounded pool grew the GPU to the card's limit. At the cap a new
        # walker takes a free slot of ANY body (drawn with that slot's body, nothing re-bound) and, with none free, is not drawn; the adds of a
        # state are taken nearest the view first. None: unbounded (the static stage).
        self.max_slots = int(max_slots) if max_slots else None
        self.max_dt = float(max_dt)             # the longest clip step one state advances (--stream: a coalesced run's summed dt)
        self.skipped_full = 0
        # Walkers that found the fixed pool full, id -> add record: drawn later, nearest the view first, when a slot frees up or
        # when one is nearer than the farthest drawn walker (the table reports a walker as an add only once). API walkers
        # (id < API_IDS_BELOW) are never left out: they evict the farthest background walker.
        self._skipped: dict[int, dict] = {}
        self.evicted = 0
        self._order: list[str] = []
        self.missing_bodies: set[str] = set()
        self.carla_substituted = 0
        self.last_counts: dict = {}
        self.cull_policy = cull
        self.cull_stats: dict = {"drawn": 0, "culled": 0, "culls": 0, "changed": 0}
        self._pose_paths: list[str] = []
        self._pose_pos: np.ndarray | None = None
        self._pose_quat: np.ndarray | None = None
        self.stats = {"updates": 0, "adds": 0, "removes": 0, "creates": 0, "reuses": 0,
                      "skipped": 0, "carla_substituted": 0, "writes": 0}

        if not stage.GetPrimAtPath(self.root_path):
            UsdGeom.Xform.Define(stage, self.root_path)
        self.rigid = RigidDrawer(stage, log=self.log)
        self.stats["capsules"] = 0
        if variant_table is not None:
            self.set_variants(variant_table)

    # ---------------------------------------------------------------- variants
    def set_variants(self, walker_variants: Sequence) -> None:
        """Register the hello's ``walker_variants`` and rebuild the crowd's weighted pool (skin -> variant index)."""
        table: list[dict] = []
        for entry in walker_variants or ():
            table.append(dict(entry) if isinstance(entry, Mapping) else {"body": str(entry)})
        self.variant_table = table
        weights = _crowd_weights(CROWD_MANIFEST, RB27_MANIFEST)
        pool: list[int] = []
        for i, entry in enumerate(table):
            body = str(entry.get("body") or "")
            weight = weights.get(body)
            if weight is None:
                weight = _default_weight(entry)
            pool.extend([i] * max(0, int(weight)))
        self.variant_pool = pool

    def variant_index_for(self, variant) -> int | None:
        """The crowd/blueprint variant index of an explicit index/blueprint string, or a skin through the pool.

        A float skin needs the hello's variant table: without it (the procedural blueprint) it is not a blueprint
        index at all and returns None, so `body_for_variant` hashes it over the 49 Rocketbox bodies instead.
        """
        if variant is None:
            return None
        if isinstance(variant, str):
            tail = variant.rsplit(".", 1)[-1]
            return int(tail) if tail.isdigit() else None
        if isinstance(variant, (int, np.integer)) and not isinstance(variant, bool):
            return int(variant)
        v = float(variant)
        if v > 1.0:
            return int(v)
        if self.variant_pool:
            return self.variant_pool[min(len(self.variant_pool) - 1, int(v * len(self.variant_pool)))]
        return None                                    # a skin fraction, not a variant index (procedural)

    def body_for_variant(self, variant, actor_id: int = 0) -> tuple[dict | None, int | None, bool]:
        """-> (byBody entry, variant index, carla_substituted). Never returns a CARLA layer."""
        if not self.variant_pool and not isinstance(variant, str) \
                and not (isinstance(variant, (int, np.integer)) and not isinstance(variant, bool)) \
                and variant is not None and self.body_order:
            # Procedural blueprint: no variant table, the record's variant is the skin [0, 1); hash it with the
            # actor id to a body uniformly over all 49 (no CARLA draw takes the substitution path).
            bi = procedural_body_index(variant, actor_id, len(self.body_order))
            return self.by_body[self.body_order[bi]], bi, False
        idx = self.variant_index_for(variant)
        if idx is None:
            return None, None, False
        bp = f"walker.pedestrian.{idx:04d}"
        entry = self.blueprints.get(bp)
        if entry is not None:
            return entry, idx, False
        sub = self.substitutions.get(bp)
        if sub is not None:
            substitute = self.blueprints.get(str(sub.get("substituteBlueprint")))
            if substitute is not None:
                return substitute, idx, True
        if 0 <= idx < len(self.variant_table):
            name = str(self.variant_table[idx].get("body") or "")
            if name in self.by_body:
                return self.by_body[name], idx, False
        if self.body_order:
            return self.by_body[self.body_order[idx % len(self.body_order)]], idx, False
        return None, idx, False

    def body_entry(self, body: str) -> dict | None:
        return self.by_body.get(body)

    def layers_used(self) -> set[str]:
        return {s.body for s in self._slots.values()}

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
        """The walkers currently owning a prim (the label builder's snapshot)."""
        return list(self._by_actor)

    def pose_for(self, actor_id: int) -> dict | None:
        """The pose the pool last kept for a walker: path, body, this tick's position/rotation and scale."""
        slot = self._by_actor.get(int(actor_id))
        if slot is None:
            return None
        return {"path": slot.path, "body": slot.body, "pos": slot.pos, "quat": slot.quat,
                "scale": slot.scale, "gait": dict(slot.gait) if slot.gait is not None else None,
                "visible": bool(slot.visible)}

    def path_for(self, actor_id: int) -> str | None:
        slot = self._by_actor.get(int(actor_id))
        return slot.path if slot is not None else None

    def body_for(self, actor_id: int) -> str | None:
        slot = self._by_actor.get(int(actor_id))
        return slot.body if slot is not None else None

    def scale_for(self, actor_id: int) -> tuple[float, float, float] | None:
        """The last written root scale of one actor: the record's ``(sxz, sy, sxz)``."""
        slot = self._by_actor.get(int(actor_id))
        return slot.scale if slot is not None else None

    def gait_for(self, actor_id: int) -> dict | None:
        """The last applied gait of one actor: body, clip, phase, walking, amp, rate, scale, ground, blend weight."""
        slot = self._by_actor.get(int(actor_id))
        return dict(slot.gait) if slot is not None and slot.gait is not None else None

    def key_for(self, actor_id: int) -> str:
        rid = int(actor_id)
        return f"ped:api{rid}" if rid < API_IDS_BELOW else f"ped:{rid}"

    @staticmethod
    def live_count(table) -> int:
        rows = getattr(table, "walkers", None)
        return 0 if rows is None else len(rows)

    def body_counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for slot in self._slots.values():
            if slot.active:
                out[slot.body] = out.get(slot.body, 0) + 1
        return out

    def slot_body_counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for slot in self._slots.values():
            out[slot.body] = out.get(slot.body, 0) + 1
        return out

    def clip_arrays(self, name: str) -> dict | None:
        return self.clips.get(str(name))

    # ---------------------------------------------------------------- update
    def on_state(self, table) -> dict:
        """Client handler (`RendererClient(handlers=pool)`): apply the state the client already decoded."""
        return self.update(table, getattr(table, "diff", None))

    @staticmethod
    def _view_xz(table) -> tuple[float, float] | None:
        view = (getattr(table, "view", None) or {}).get("pos")
        if not view or len(view) < 3:
            return None
        return float(view[0]), float(view[2])

    @staticmethod
    def _dist2(rid: int, rec, table, view) -> float:
        """Squared horizontal distance of an actor to the view; inf when either is unknown."""
        if view is None:
            return float("inf")
        src = (getattr(table, "latest", {}) or {}).get(int(rid)) or rec or {}
        try:
            return (float(src["x"]) - view[0]) ** 2 + (float(src["z"]) - view[1]) ** 2
        except (KeyError, TypeError, ValueError):
            return float("inf")

    def _nearest_first(self, adds, table):
        """API walkers first, then nearest the view first."""
        view = self._view_xz(table)
        return sorted(adds, key=lambda rec: (int(rec.get("id", -1)) >= API_IDS_BELOW,
                                             self._dist2(int(rec.get("id", -1)), rec, table, view)))

    def _full(self) -> bool:
        """No slot a skinned walker can take: the cap is reached and no free slot of any (non-capsule) body is left."""
        return (bool(self.max_slots) and len(self._slots) >= self.max_slots
                and not any(f for b, f in self._free.items() if b != CAPSULE_BODY))

    def _skip(self, rid: int, rec: Mapping) -> None:
        if rid not in self._skipped:
            self.skipped_full += 1
        self._skipped[rid] = dict(rec)

    def _evict(self, rid: int) -> None:
        """Take a drawn background walker's slot away; it waits in the skipped set for the next free slot."""
        slot = self._by_actor.get(rid)
        rec = slot.rec if slot is not None and slot.rec is not None else {"id": rid, "type": "walker"}
        self._remove(rid)
        self._skipped[rid] = rec
        self.evicted += 1

    def _farthest_background(self, table) -> int | None:
        view = self._view_xz(table)
        far, far_d = None, -1.0
        for rid, slot in self._by_actor.items():
            if rid < API_IDS_BELOW or slot.capsule:       # a freed capsule slot cannot hold a skinned walker
                continue
            d = self._dist2(rid, slot.rec, table, view)
            if far is None or d > far_d:
                far, far_d = rid, d
        return far

    def _make_room_for_api(self, rid: int, table) -> bool:
        if rid >= API_IDS_BELOW:
            return False
        victim = self._farthest_background(table)
        if victim is None:
            return False
        self._evict(victim)
        return True

    SWAP_RATIO = 0.64            # a skipped walker takes a drawn one's slot when it is under 0.8 x its distance (no churn at the ring edge)
    MAX_SWAPS = 32               # per state

    def _rebalance(self, table) -> None:
        """Draw the walkers the fixed pool left out: free slots go to the nearest first; with none free the nearest skipped
        walker takes the farthest drawn background walker's slot while it is clearly nearer."""
        if not self.max_slots or not self._skipped:
            return
        view = self._view_xz(table)
        waiting = sorted(self._skipped, key=lambda r: (r >= API_IDS_BELOW, self._dist2(r, self._skipped[r], table, view)))
        drawn: list[tuple[float, int]] | None = None
        swaps = 0
        for rid in waiting:
            rec = self._skipped.get(rid)
            if rec is None:
                continue
            if rid < API_IDS_BELOW or not self._full():
                self._add(rec, table)
                continue
            if view is None or swaps >= self.MAX_SWAPS:
                break
            if drawn is None:
                drawn = sorted(((self._dist2(r, s.rec, table, view), r) for r, s in self._by_actor.items()
                                if r >= API_IDS_BELOW and not s.capsule), reverse=True)
            if not drawn:
                break
            far_d, far = drawn[0]
            if not self._dist2(rid, rec, table, view) < self.SWAP_RATIO * far_d:
                break                                       # the rest wait are farther still
            drawn.pop(0)
            self._evict(far)
            self._add(rec, table)
            swaps += 1

    def update(self, table, diff=None) -> dict:
        diff = diff if diff is not None else getattr(table, "diff", None)
        if diff is None:
            raise ValueError("WalkerPool.update needs the ActorDiff of a render.state")
        self.stats["updates"] += 1
        for rid in getattr(diff, "removes", ()) or ():
            self._remove(int(rid))
        adds = getattr(diff, "adds", ()) or ()
        if self.max_slots and len(adds) > 1:
            adds = self._nearest_first(adds, table)
        for rec in adds:
            self._add(rec, table)
        self._rebalance(table)
        block = getattr(diff, "block", None)
        if block is None:
            block = getattr(table, "block", None)
        self._write(table, block, float(getattr(diff, "dt", 0.0) or 0.0))
        self.writer.flush()
        self.last_counts = {
            "live": self.live_count(table), "active": self.active_count, "slots": self.slot_count,
            "walkers": len(getattr(block, "walkers", ())) if block is not None else 0,
        }
        return self.last_counts

    # ---------------------------------------------------------------- adds / removes
    def _add(self, rec: Mapping, table) -> None:
        if not isinstance(rec, Mapping) or "id" not in rec:
            self.stats["skipped"] += 1
            return
        if rec.get("type") not in WALKER_TYPES:
            return                                     # vehicles, parked, trains and controllers are other pools
        rid = int(rec["id"])
        if rid in self._by_actor:
            return
        variant = rec.get("variant")
        if variant is None:
            latest = getattr(table, "latest", {}).get(rid) or {}
            variant = latest.get("variant")
        entry, idx, substituted = self.body_for_variant(variant, rid)
        layer = None
        if entry is not None:
            body = str(entry.get("body") or "")
            layer = Path(str(entry.get("layer") or (body + ".usda"))).stem
            if not self._layer_available(layer):
                self.missing_bodies.add(layer)
                layer = None
        else:
            self.missing_bodies.add(str(variant))
        if layer is None:
            self._add_capsule(rec, rid, table)         # still drawn, labelled and keyed (parity row 69)
            return
        if substituted:
            self.carla_substituted += 1
            self.stats["carla_substituted"] += 1
        path = self._acquire(layer, rid)
        if path is None and self._make_room_for_api(rid, table):
            path = self._acquire(layer, rid)
        if path is None:                               # the fixed pool is full: not drawn until a slot frees (see _rebalance)
            self._skip(rid, rec)
            return
        slot = self._slots[path]
        if slot.body != layer:                         # a free slot of another body at the cap: its body, its size
            layer = slot.body
            entry = self.body_entry(slot.body) or entry
        slot.actor_id, slot.active, slot.entry, slot.rec = rid, True, entry, dict(rec)
        self._skipped.pop(rid, None)
        latest = (getattr(table, "latest", {}) or {}).get(rid) or {}
        k = self._body_scale(entry, self._skin_of(latest.get("variant", variant), rid))
        slot.scale = (k, k, k)
        self.writer.create_walker(path, layer)
        self.writer.set_walker_scales([path], [slot.scale])
        self._author_identity(path, rid)
        self._by_actor[rid] = slot
        self.stats["adds"] += 1

    def _layer_available(self, layer: str) -> bool:
        """True when the Rocketbox layer is one of the exported bodies and its file exists."""
        return layer in self.rb27_layer_stems and (self.walkers_dir / (layer + ".usda")).exists()

    def _add_capsule(self, rec: Mapping, rid: int, table) -> None:
        """Draw a walker whose body layer is missing as Unreal's cylinder stand-in: labelled class 23 and keyed."""
        path = self._acquire(CAPSULE_BODY, rid)
        if path is None and self._make_room_for_api(rid, table):
            path = self._acquire(CAPSULE_BODY, rid)
        if path is None:
            self._skip(rid, rec)
            return
        slot = self._slots[path]
        slot.actor_id, slot.active, slot.entry, slot.capsule, slot.rec = rid, True, None, True, dict(rec)
        self._skipped.pop(rid, None)
        slot.visible = True
        latest = (getattr(table, "latest", {}) or {}).get(rid) or {}
        sxz, sy = self._capsule_scale(None, latest)
        slot.scale = (sxz, sy, sxz)
        radius, height = 0.5 * CAPSULE_DIAMETER * sxz, CAPSULE_HEIGHT * sy
        if self.rigid.has(path):
            self.rigid.resize_cylinder(path, radius, height)
            self.rigid.forget_pose(path)
            self.rigid.show(path)
        else:
            self.rigid.define_cylinder(path, radius, height, CAPSULE_COLOR)
        self._author_identity(path, rid)
        self._by_actor[rid] = slot
        self.stats["adds"] += 1
        self.stats["capsules"] += 1

    def _remove(self, rid: int) -> None:
        self._skipped.pop(rid, None)
        slot = self._by_actor.pop(rid, None)
        if slot is None:
            return
        if slot.capsule:
            self.rigid.hide(slot.path)
        else:
            self.writer.remove(slot.path)
        slot.active, slot.actor_id, slot.gait = False, None, None
        slot.clip_name, slot.clip_time = None, None
        self._free.setdefault(slot.body, []).append(slot.path)
        self.stats["removes"] += 1

    def _acquire(self, body: str, rid: int) -> str | None:
        free = self._free.get(body)
        if free:
            path = free.pop()
            slot = self._slots[path]
            slot.clip_name, slot.clip_time = None, None      # a reused slot starts its clip clock afresh
            self.stats["reuses"] += 1
            return path
        if self.max_slots and len(self._slots) >= self.max_slots:
            if body != CAPSULE_BODY:                         # re-bind a free skinned slot of another body (not a capsule stand-in)
                other = max((b for b, f in self._free.items() if f and b != CAPSULE_BODY), key=lambda b: len(self._free[b]), default=None)
                if other is not None:                        # drawn with that slot's body: re-binding a reference recomposes a whole skinned
                    path = self._free[other].pop()           # character (~0.3 s of app.update each: 240 of them were a 75 s stall)
                    slot = self._slots[path]
                    slot.clip_name, slot.clip_time = None, None
                    self.stats["reuses"] += 1
                    self.stats["other_body"] = self.stats.get("other_body", 0) + 1
                    return path
            return None
        path = self._unique_path(rid)
        self._slots[path] = _Slot(path=path, body=body, capsule=(body == CAPSULE_BODY))
        self._order.append(path)
        self.stats["creates"] += 1
        return path

    def _unique_path(self, rid: int) -> str:
        base = f"{self.root_path}/W{rid}"
        path, n = base, 2
        while path in self._slots or self.stage.GetPrimAtPath(path):
            path = f"{base}_{n}"
            n += 1
        return path

    def _author_identity(self, path: str, rid: int) -> None:
        prim = self.stage.GetPrimAtPath(path)
        if not prim:
            return
        key = self.key_for(rid)
        prim.CreateAttribute("valdrada:key", Sdf.ValueTypeNames.String).Set(key)
        prim.CreateAttribute("semantic:%s:params:semanticType" % SEMANTIC_INSTANCE,
                             Sdf.ValueTypeNames.String).Set("class")
        prim.CreateAttribute("semantic:%s:params:semanticData" % SEMANTIC_INSTANCE,
                             Sdf.ValueTypeNames.String).Set(self.pedestrian_class)
        _ensure_api(prim, SEMANTIC_API)
        prim.CreateAttribute("semantic:ValdradaKey:params:semanticType", Sdf.ValueTypeNames.String).Set("valdrada_key")
        prim.CreateAttribute("semantic:ValdradaKey:params:semanticData", Sdf.ValueTypeNames.String).Set(key)
        _ensure_api(prim, "SemanticsAPI:ValdradaKey")

    # ---------------------------------------------------------------- gait
    @staticmethod
    def _skin_of(variant, actor_id: int) -> float:
        """The walker's crowd seed: its add record's skin fraction, else Unreal's `Hash(Id, 1)`."""
        return _js_hash(int(actor_id), 1) if variant is None else _skin_fraction(variant)

    @staticmethod
    def _body_scale(entry: Mapping, skin: float) -> float:
        """Unreal's uniform body scale (ValdradaCrowd.cpp DrawWalkerBodies, crowd.js `_heightScale`): ``K = Scale * Hs``,
        ``Hs = clamp(target * (0.96 + 0.08 * hash(seed, 3)) / (Height * Scale), 0.7, 1.1)`` with the target height of the
        walker's gender (the child's if it is a child). ``Scale`` is the variant's own scale (`variantScale`, 1 for every
        Rocketbox body; the manifest's `scale` is the exporter's blueprint default, not the variant's) and ``Height``
        the body's raw height (`bodyHeight`)."""
        key = "child" if entry.get("age") == "child" else ("f" if entry.get("gender") == "f" else "m")
        target = TARGET_H[key] * (0.96 + 0.08 * _js_hash(int(skin * 1e6), 3))
        vscale = float(entry.get("variantScale") or 1.0)
        height = float(entry.get("bodyHeight") or 0.0)
        if height <= 0.0:                                   # an entry without the raw height: the scaled one
            height = float(entry.get("height") or 1.75) / max(float(entry.get("scale") or 1.0), 1e-6)
        return float(vscale * min(SCALE_MAX, max(SCALE_MIN, target / (height * vscale))))

    @staticmethod
    def _capsule_scale(row, rec: Mapping | None) -> tuple[float, float]:
        """The stand-in's (sxz, sy): the record's body scale, 1 where it is not positive (Unreal: `Sxz > 0 ? Sxz : 1`)."""
        rec = rec or {}

        def num(name: str) -> float:
            try:
                v = float(row[name]) if row is not None else float(rec.get(name) or 0.0)
            except (TypeError, ValueError, KeyError):
                return 1.0
            return v if math.isfinite(v) and v > 0.0 else 1.0

        return num("sxz"), num("sy")

    def _run_clip(self, entry: Mapping) -> dict | None:
        """The body's run clip, or None (Unreal: `C.Anim[2]` is optional): its own `runClip`, else its age's."""
        named = self.clips.get(str(entry.get("runClip") or ""))
        if named is not None and named["kind"] == "run":
            return named
        age = "child" if entry.get("age") == "child" else "adult"
        return self._run_clips.get(age)

    def _style_index(self, entry: Mapping, seed: float, speed: float) -> int:
        hsd = _js_hash(int(seed * 1e6), 5)
        if entry.get("build") == "heavy" and hsd < 0.2:
            return len(self.styles) - 1
        if speed > 1.62 and hsd < 0.12:
            return 5
        if not self._style_bag:
            return 0
        return self._style_bag[min(len(self._style_bag) - 1, int(_js_hash(int(seed * 1e6), 9) * len(self._style_bag)))]

    def _clip_for(self, entry: Mapping, seed: float, speed: float, walking: bool, gait: float) -> dict:
        """crowd.js `_clipFor` over the exported gen2 clips (walk while amp > 0.5, else idle)."""
        age = "child" if entry.get("age") == "child" or float(entry.get("height", 2.0)) < 1.4 else "adult"
        kind = "walk" if walking else "idle"
        names: list[str] = []
        style = self.styles[self._style_index(entry, seed, speed)] if self.styles else None
        if style is not None and age == "adult":
            names = list(style.get("walk" if walking else "idle") or [])
        elif age == "child":
            # The export holds 100STYLE s_* clips only (adult-proportioned; NOTICE.md). The removed gen2 child
            # clips map to the neutral 100STYLE pair: walk_f/walk_m -> s_neutral_walk, idle_b -> s_neutral_idle.
            names = ["s_neutral_walk"] if walking else ["s_neutral_idle"]
        cands = [self.clips[n] for n in names if n in self.clips]
        if not cands:
            cands = [c for c in self.clips.values() if c["kind"] == kind and c["age"] == age]
        if not cands and age == "child":
            cands = [c for c in self.clips.values() if c["kind"] == kind and c["age"] == "adult"]
        if not cands:
            cands = [c for c in self.clips.values() if c["kind"] == kind]
        if not cands:
            name = entry.get("walkClip" if walking else "idleClip")
            if name in self.clips:
                return self.clips[name]
            return next(iter(self.clips.values()))
        if not walking:
            return cands[min(len(cands) - 1, int(seed * 7.13 * len(cands)) % len(cands))]
        best, best_d = cands[0], 1e9
        for clip in cands:
            d = abs(math.log(max(0.2, speed) / max(0.2, clip["speed"] * gait)))
            if d < best_d:
                best, best_d = clip, d
        return best

    def _rest_arrays(self, body: str) -> tuple[np.ndarray, np.ndarray]:
        """The layer's `/Walker/Anim` defaults: rest rotations and translations (read once per body)."""
        cached = self._rest_cache.get(body)
        if cached is not None:
            return cached
        layer = Sdf.Layer.FindOrOpen(str(self.walkers_dir / f"{body}.usda"))
        if layer is None:
            raise FileNotFoundError(f"walker layer {body}.usda not found")
        root = "/" + (layer.defaultPrim or "Walker")
        spec = layer.GetPrimAtPath(f"{root}/Anim")
        rot_spec = spec.attributes.get("rotations") if spec is not None else None
        trans_spec = spec.attributes.get("translations") if spec is not None else None
        if rot_spec is None or trans_spec is None or rot_spec.default is None or trans_spec.default is None:
            raise ValueError(f"{body}.usda has no /Walker/Anim rotations/translations defaults")
        rot = np.array(rot_spec.default, dtype=np.float32).reshape(JOINTS, 4)
        trans = np.array(trans_spec.default, dtype=np.float32).reshape(JOINTS, 3)
        self._rest_cache[body] = (rot, trans)
        return rot, trans

    def _clip_pose(self, slot: _Slot, clip: dict, phase: float) -> tuple[np.ndarray, np.ndarray]:
        """One full 66-joint pose of `clip` at `phase`: sampler + hips scaling + rest joints + root ground."""
        q, t, i0, i1, a = pose_at(clip, phase)
        rest_rot, rest_trans = self._rest_arrays(slot.body)
        entry = slot.entry or {}
        valid = self.valid_all[clip["offset"] + i0]
        rot = np.where(valid[:, None] > 0, q, rest_rot)
        trans = rest_trans.copy()
        hips = int(self.hips_joint)
        trans[hips] = (t[hips] * (float(entry.get("hipsH") or REF_HIPS) / max(clip["hipsH"], 1e-6))).astype(np.float32)
        bi = self._body_index.get(slot.body)
        if bi is not None:
            g0 = float(self.ground_all[bi, clip["offset"] + i0])
            g1 = float(self.ground_all[bi, clip["offset"] + i1])
            ground = g0 * (1.0 - a) + g1 * a
            trans[int(self.root_joint)] = np.array([0.0, -ground, 0.0], np.float32)
        return rot.astype(np.float32), trans.astype(np.float32)

    @staticmethod
    def _nlerp(q0: np.ndarray, q1: np.ndarray, w: float) -> np.ndarray:
        dot = np.sum(q0 * q1, axis=1, keepdims=True)
        q1 = np.where(dot < 0.0, -q1, q1)
        q = q0 + (q1 - q0) * w
        q /= np.maximum(np.linalg.norm(q, axis=1, keepdims=True), 1e-12)
        return q.astype(np.float32)

    def _walker_pose(self, slot: _Slot, row, fallback: Mapping | None,
                     dt: float = 0.0) -> tuple[np.ndarray, np.ndarray, dict]:
        entry = slot.entry or {}
        rec = fallback or {}

        def val(name, default=0.0):
            if row is not None and name in row.dtype.names:
                return float(row[name])
            value = rec.get(name, default)
            return float(default if value is None else value)

        variant = self._skin_of(rec.get("variant"), slot.actor_id if slot.actor_id is not None else 0)
        speed = max(0.0, val("v", rec.get("speed", 0.0)))
        amp = min(1.0, max(0.0, float(row["amp"]) / 255.0)) if row is not None \
            else min(1.0, max(0.0, val("amp", 1.0)))
        pace = float(row["pace"]) / 10000.0 if row is not None else val("pace", 1.0)
        if not math.isfinite(pace) or pace <= 0.0:
            pace = 1.0
        seed_phase = val("phase", 0.0) % 1.0
        k = self._body_scale(entry, variant)
        slot.scale = (k, k, k)
        sxz = sy = k
        walking = amp > WALK_AMP
        gait = float(entry.get("hipsH") or REF_HIPS) / REF_HIPS * k
        walk_clip = self._clip_for(entry, variant, speed, True, gait)
        idle_clip = self._clip_for(entry, variant, speed, False, gait)
        running = False
        if walking and speed > RUN_SPEED:                  # the run past 2.6 m/s where the body has one
            run_clip = self._run_clip(entry)
            if run_clip is not None:
                walk_clip, running = run_clip, True
        clip = walk_clip if walking else idle_clip
        # One clip clock per slot, crowd.js update(): first sight seeds from the record's phase; a clip change (and a
        # reused slot) restarts it, 0 for a walk clip and a seed into the idle. The record phase is NOT clip time:
        # the core's gait cycle is one per 1.43 m while the clips loop over their own stride.
        if slot.clip_time is None or slot.clip_name is None:
            slot.clip_time = (seed_phase * 13.7 % 1.0) * clip["frames"]
        elif slot.clip_name != clip["name"]:
            slot.clip_time = 0.0 if walking else (variant * 97.1 % 1.0) * clip["frames"]
        slot.clip_name = clip["name"]
        rate = 1.0
        if clip["kind"] in ("walk", "run") and clip["speed"] > 0.1:
            rate = float(min(2.3, max(0.5, speed / max(clip["speed"] * gait, 1e-6))))
        step = max(0.0, min(self.max_dt, float(dt))) * clip["fps"] * rate * (pace if clip["kind"] == "walk" else 1.0)
        slot.clip_time += step
        phase = (slot.clip_time % clip["frames"]) / float(clip["frames"])
        w = amp
        if w >= 1.0:
            rot, trans = self._clip_pose(slot, walk_clip, phase)
            chosen = walk_clip
        elif w <= 0.0:
            rot, trans = self._clip_pose(slot, idle_clip, phase)
            chosen = idle_clip
        else:
            walk_rot, walk_trans = self._clip_pose(slot, walk_clip, phase)
            idle_rot, idle_trans = self._clip_pose(slot, idle_clip, phase)
            rot = self._nlerp(idle_rot, walk_rot, w)
            trans = (idle_trans + (walk_trans - idle_trans) * w).astype(np.float32)
            chosen = walk_clip if walking else idle_clip
        info = {"body": slot.body, "variant": variant, "clip": chosen["name"], "kind": chosen["kind"],
                "phase": float(phase), "walking": bool(walking), "amp": float(amp), "pace": float(pace),
                "speed": float(speed), "rate": float(rate), "gait": float(gait), "sxz": float(sxz),
                "sy": float(sy), "scale": (float(sxz), float(sy), float(sxz)),
                "clip_time": float(slot.clip_time), "clip_frames": int(clip["frames"]),
                "clip_fps": float(clip["fps"]), "w": float(w), "hz": val("hz", 0.0),
                "walk_clip": walk_clip["name"], "idle_clip": idle_clip["name"], "running": bool(running)}
        slot.gait = info
        return rot, trans, info

    # ---------------------------------------------------------------- per-tick writes
    def _active_slots(self) -> list[_Slot]:
        slots = [s for s in self._slots.values() if s.active]
        slots.sort(key=lambda s: s.path)
        return slots

    def _write(self, table, block, dt: float = 0.0) -> None:
        active = self._active_slots()
        if not active:
            return
        n = len(active)
        pos = np.zeros((n, 3), np.float64)
        quat = np.zeros((n, 4), np.float64)
        quat[:, 3] = 1.0
        rot = np.zeros((n, JOINTS, 4), np.float32)
        trans = np.zeros((n, JOINTS, 3), np.float32)
        scales = np.zeros((n, 3), np.float32)
        ids = np.fromiter((int(s.actor_id) for s in active), dtype=np.int64, count=n)

        rows = getattr(block, "walkers", None) if block is not None else None
        hit = np.zeros(n, bool)
        src = np.zeros(n, np.int64)
        if rows is not None and len(rows):
            rid = np.asarray(rows["id"], dtype=np.int64)
            order = np.argsort(rid, kind="stable")
            sids = rid[order]
            k = np.searchsorted(sids, ids)
            kk = np.clip(k, 0, len(sids) - 1)
            hit = sids[kk] == ids
            src[hit] = order[kk][hit]

        for j, slot in enumerate(active):
            row = rows[src[j]] if hit[j] else None
            rec = (getattr(table, "latest", {}) or {}).get(int(slot.actor_id)) or {}
            if row is not None:
                pos[j] = (float(row["x"]), float(row["y"]), float(row["z"]))
            elif all(axis in rec for axis in ("x", "y", "z")):
                pos[j] = (float(rec["x"]), float(rec["y"]), float(rec["z"]))
            else:
                pos[j] = (0.0, 0.0, 0.0)
            yaw = float(row["yaw"]) if row is not None else float(rec.get("yaw", 0.0) or 0.0)
            h = yaw - 0.5 * math.pi                  # the model faces +X; the sim faces +Z at yaw 0
            quat[j] = (0.0, math.sin(0.5 * h), 0.0, math.cos(0.5 * h))
            if slot.capsule:                         # no skeleton: the stand-in is sized by the record's sxz / sy
                sxz, sy = self._capsule_scale(row, rec)
                if (sxz, sy, sxz) != slot.scale:
                    slot.scale = (sxz, sy, sxz)
                    self.rigid.resize_cylinder(slot.path, 0.5 * CAPSULE_DIAMETER * sxz, CAPSULE_HEIGHT * sy)
                continue
            r, t, _ = self._walker_pose(slot, row, rec, dt)
            rot[j] = r
            trans[j] = t
            scales[j] = slot.scale

        paths = [s.path for s in active]
        for j, slot in enumerate(active):
            slot.pos = (float(pos[j, 0]), float(pos[j, 1]), float(pos[j, 2]))
            slot.quat = (float(quat[j, 0]), float(quat[j, 1]), float(quat[j, 2]), float(quat[j, 3]))
        self._pose_paths = paths
        self._pose_pos = pos
        self._pose_quat = quat
        skel = [j for j, s in enumerate(active) if not s.capsule]
        if skel:
            skel_paths = [paths[j] for j in skel]
            self.writer.set_root_poses(skel_paths, pos[skel], quat[skel])
            self.writer.set_walker_scales(skel_paths, scales[skel])
            self.writer.set_skel(skel_paths, rot[skel], trans[skel])
        caps = [j for j, s in enumerate(active) if s.capsule]
        if caps:
            self.rigid.set_poses([paths[j] for j in caps], pos[caps], quat[caps])
        self.stats["writes"] = int(getattr(self.writer, "writes", 0))

    # ---------------------------------------------------------------- view cull
    def apply_cull(self, camera: Mapping | None = None) -> dict:
        """Hide the active walkers `self.cull_policy` says the capture camera cannot see (as `VehiclePool` does).

        A walker's bounding sphere is its root at the feet, centre 0.9 m up in its own frame, radius 1.0 m times the
        record's height scale (conservative for a 1.75 m body). Only visibility changes: every active walker keeps
        receiving its pose, so a walker re-entering the view draws the current pose. Returns `{drawn, culled, changed}`.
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
        pos = self._pose_pos if self._pose_paths == [s.path for s in active] else None
        if pos is None:
            pos = np.asarray([s.pos or (0.0, 0.0, 0.0) for s in active], dtype=np.float64)
            quat = np.asarray([s.quat or (0.0, 0.0, 0.0, 1.0) for s in active], dtype=np.float64)
        else:
            quat = self._pose_quat
        height = np.asarray([(s.scale[1] if s.scale else 1.0) for s in active], dtype=np.float64)
        centre = pos + np.asarray([0.0, 0.9, 0.0]) * height[:, None]
        radius = 1.0 * height + float(policy.margin_m)
        outside = _outside_all(frusta, centre, radius, frustum=policy.frustum, distance_m=policy.distance_m)
        visible = ~outside
        current = np.fromiter((s.visible for s in active), dtype=bool, count=n)
        flip = np.nonzero(visible != current)[0]
        hide: list[str] = []
        show: list[str] = []
        for i in flip.tolist():
            active[i].visible = bool(visible[i])
            (show if visible[i] else hide).append(active[i].path)
        if hide or show:
            with Sdf.ChangeBlock():
                if hide:
                    self.writer.set_visible_many(hide, False)
                if show:
                    self.writer.set_visible_many(show, True)
        drawn = int(visible.sum())
        self.cull_stats = {"drawn": drawn, "culled": n - drawn,
                           "culls": self.cull_stats.get("culls", 0) + 1, "changed": len(flip)}
        return {"drawn": drawn, "culled": n - drawn, "changed": len(flip)}


# ---------------------------------------------------------------- helpers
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


def _carla_body_stems(path: Path) -> set[str]:
    """The peds24 (CARLA) body/layer names a CARLA variant would name, for the "never referenced" assertion."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError:
        return set()
    out: set[str] = set()
    for variant in data.get("variants") or ():
        body = str(variant.get("body") or "")
        if body:
            out.add(Path(body).stem)
    return out


def _default_weight(variant: Mapping) -> int:
    """crowd.js's pool weight for a variant with no own `weight` (police 1, child 2, heavy 4, else 10)."""
    if variant.get("uniform") == "police":
        return 1
    if variant.get("age") == "child":
        return 2
    if variant.get("build") == "heavy":
        return 4
    return 10


def _crowd_weights(*paths: Path) -> dict[str, int]:
    """Per-body crowd pool weights from the client manifests (crowd.js `v.weight`, else its default rule)."""
    out: dict[str, int] = {}
    for path in paths:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except OSError:
            continue
        for variant in data.get("variants") or ():
            body = str(variant.get("body") or "")
            if not body:
                continue
            weight = variant.get("weight")
            out[body] = int(weight) if weight is not None else _default_weight(variant)
    return out


def _resolve(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else REPO / p
