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
* the record's body scale ``sxz`` (across) and ``sy`` (height), written every tick as the root prim's
  ``xformOp:scale = (sxz, sy, sxz)``; it overrides the layer's blueprint-default scale, so the drawn body is the
  size the core drew in its own box (peds.js's ``build`` and ``0.92 + (slot*29 % 10)/55``). No seed-based height is
  invented in the renderer;
* clip: walk while ``amp > 0.5``, idle otherwise, chosen from the walk style table (style from the walker's seed, build
  and speed as crowd.js picks it, `manifest.styles`) filtered to the walker's age class; walk clip minimises
  ``|log(speed / (clip.speed * gait))|``, idle clip by ``floor(seed*7.13*len)``. The export holds only 100STYLE
  ``s_*`` clips (see NOTICE.md), so the child gen2 clips ``walk_f``/``walk_m``/``idle_b`` map to
  ``s_neutral_walk``/``s_neutral_idle``;
* one clip clock per slot, exactly crowd.js's: first sight seeds ``clock = (phase*13.7 % 1) * clip.frames``; a clip
  change or a reused slot resets to ``0`` for a walk clip or ``(variant*97.1 % 1) * clip.frames`` for an idle; each
  state adds ``dt * clip.fps * rate * (pace if walk else 1)`` with ``dt`` from the state diff, ``rate =
  clamp(v / (clip.speed * gait), 0.5, 2.3)``, ``gait = body.hipsH / 1.05008 * sy``. The sampled phase is
  ``(clock % clip.frames) / clip.frames``; the record's ``phase`` only seeds the clock (the core's gait cycle is one
  per 1.43 m, the clips are not, so reading it as clip time would slide the feet);
* pose = ``pose_at(clip, phase)`` (the reference sampler copied from `tools/usd/walkers_to_usd.py` / the README);
  rotations nlerp shortest arc, translations lerp; hips translation scaled by ``body.hipsH / clip.hipsH``; every other
  joint keeps the layer's rest translation; the root joint becomes ``(0, -ground, 0)`` with the clip's interpolated
  per-body ground offset from ``clips.npz``; a ``valid == 0`` joint keeps its rest value;
* blend to the idle pose by ``w = clamp(amp, 0, 1)`` (``w == 1`` is exactly the walk sample, ``w == 0`` exactly idle).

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
from .pools import CullPolicy, _rotate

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
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)   # the record's (sxz, sy, sxz), overrides the layer scale
    clip_name: str | None = None
    clip_time: float | None = None                        # the clip clock in frames (crowd.js st.tA)
    gait: dict | None = None
    pos: tuple | None = None                              # this tick's root position (cull input)
    quat: tuple | None = None                             # this tick's root rotation, xyzw
    visible: bool = True                                  # the cull visibility last authored


class WalkerPool:
    """Draw the core's walkers: create/remove prims from the diff, drive the skeleton every state.

    walkers_dir: `out/usd/walkers` (relative paths resolve against the repository): `manifest.json`, `clips.npz` and
    the 49 `<body>.usda` layers. clips: an override for the npz path (defaults to `<walkers_dir>/clips.npz`).
    variant_table: the hello's ``walker_variants`` (list of {index, body, age, build, ...}); ``set_variants`` does the
    same when the hello arrives.

    A body with no exported layer is counted as skipped and never drawn (``missing_bodies``); a CARLA variant is always
    substituted (`manifest.substitutions`), never referenced as a layer.
    """

    def __init__(self, stage: Usd.Stage, writer, walkers_dir: str | Path = "out/usd/walkers",
                 clips: str | Path | None = None, *, variant_table: Sequence | None = None,
                 semantic_classes_path: str | Path | None = SEMANTIC_CLASSES_JSON,
                 root_path: str = "/Sim/Walkers", cull: CullPolicy | None = None, log=None):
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

        self.variant_table: list[dict] = []
        self.variant_pool: list[int] = []
        self._slots: dict[str, _Slot] = {}
        self._by_actor: dict[int, _Slot] = {}
        self._free: dict[str, list[str]] = {}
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

    def update(self, table, diff=None) -> dict:
        diff = diff if diff is not None else getattr(table, "diff", None)
        if diff is None:
            raise ValueError("WalkerPool.update needs the ActorDiff of a render.state")
        self.stats["updates"] += 1
        for rid in getattr(diff, "removes", ()) or ():
            self._remove(int(rid))
        for rec in getattr(diff, "adds", ()) or ():
            self._add(rec, table)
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
        if entry is None:
            self.missing_bodies.add(str(variant))
            self.stats["skipped"] += 1
            return
        body = str(entry.get("body") or "")
        layer = Path(str(entry.get("layer") or (body + ".usda"))).stem
        if layer not in self.rb27_layer_stems or not (self.walkers_dir / (layer + ".usda")).exists():
            self.missing_bodies.add(layer)
            self.stats["skipped"] += 1
            return
        if substituted:
            self.carla_substituted += 1
            self.stats["carla_substituted"] += 1
        path = self._acquire(layer, rid)
        slot = self._slots[path]
        slot.actor_id, slot.active, slot.entry = rid, True, entry
        latest = (getattr(table, "latest", {}) or {}).get(rid) or {}
        sxz, sy = self._record_scale(latest, float(entry.get("scale") or 1.0))
        slot.scale = (sxz, sy, sxz)
        self.writer.create_walker(path, layer)
        self.writer.set_walker_scales([path], [slot.scale])
        self._author_identity(path, rid)
        self._by_actor[rid] = slot
        self.stats["adds"] += 1

    def _remove(self, rid: int) -> None:
        slot = self._by_actor.pop(rid, None)
        if slot is None:
            return
        self.writer.remove(slot.path)
        slot.active, slot.actor_id, slot.gait = False, None, None
        slot.clip_name, slot.clip_time = None, None
        self._free.setdefault(slot.body, []).append(slot.path)
        self.stats["removes"] += 1

    def _acquire(self, body: str, rid: int) -> str:
        free = self._free.get(body)
        if free:
            path = free.pop()
            slot = self._slots[path]
            slot.clip_name, slot.clip_time = None, None      # a reused slot starts its clip clock afresh
            self.stats["reuses"] += 1
            return path
        path = self._unique_path(rid)
        self._slots[path] = _Slot(path=path, body=body)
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
    def _record_scale(rec: Mapping | None, default: float = 1.0) -> tuple[float, float, float]:
        """The record's body scale (sxz across, sy height) clamped to a sane range; `default` when absent.

        peds.js writes the instance matrix scale ``(build, 0.92 + (slot*29 % 10)/55, build)``; the core's recorder
        decomposes it into the 44-byte record's ``sxz`` and ``sy`` (core/tracks/recorder.mjs, docs/specs/
        actor-tracks.md). The renderer draws the Rocketbox body at that size so it agrees with the core's box; before
        the first record row the layer's prototype scale is the fallback.
        """
        rec = rec or {}

        def num(key):
            try:
                v = float(rec.get(key, default) if rec.get(key) is not None else default)
            except (TypeError, ValueError):
                return default
            return min(3.0, max(0.2, v)) if math.isfinite(v) else default

        return num("sxz"), num("sy")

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

        variant = _skin_fraction(rec.get("variant", 0.5))
        speed = max(0.0, val("v", rec.get("speed", 0.0)))
        amp = min(1.0, max(0.0, float(row["amp"]) / 255.0)) if row is not None \
            else min(1.0, max(0.0, val("amp", 1.0)))
        pace = float(row["pace"]) / 10000.0 if row is not None else val("pace", 1.0)
        if not math.isfinite(pace) or pace <= 0.0:
            pace = 1.0
        seed_phase = val("phase", 0.0) % 1.0
        prototype = float(entry.get("scale") or 1.0)      # the layer's own scale, until the record sends one
        sxz = min(3.0, max(0.2, val("sxz", prototype)))
        sy = min(3.0, max(0.2, val("sy", prototype)))
        slot.scale = (sxz, sy, sxz)
        walking = amp > WALK_AMP
        gait = float(entry.get("hipsH") or REF_HIPS) / REF_HIPS * sy
        walk_clip = self._clip_for(entry, variant, speed, True, gait)
        idle_clip = self._clip_for(entry, variant, speed, False, gait)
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
        if clip["kind"] == "walk" and clip["speed"] > 0.1:
            rate = float(min(2.3, max(0.5, speed / max(clip["speed"] * gait, 1e-6))))
        step = max(0.0, min(0.1, float(dt))) * clip["fps"] * rate * (pace if clip["kind"] == "walk" else 1.0)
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
                "walk_clip": walk_clip["name"], "idle_clip": idle_clip["name"]}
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
        self.writer.set_root_poses(paths, pos, quat)
        self.writer.set_walker_scales(paths, scales)
        self.writer.set_skel(paths, rot, trans)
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
            cam = np.asarray(camera.get("pos") or (0.0, 0.0, 0.0), dtype=np.float64).reshape(3)
            cam_quat = np.asarray(camera.get("quat") or (0.0, 0.0, 0.0, 1.0), dtype=np.float64).reshape(4)
            fov_y = float(camera.get("fov_y_deg") or 90.0)
            aspect = float(camera.get("aspect") or (16.0 / 9.0))
            near = float(camera.get("near", 0.1))
        except (TypeError, ValueError):
            return {"drawn": n, "culled": 0, "changed": 0}
        pos = self._pose_pos if self._pose_paths == [s.path for s in active] else None
        if pos is None:
            pos = np.asarray([s.pos or (0.0, 0.0, 0.0) for s in active], dtype=np.float64)
            quat = np.asarray([s.quat or (0.0, 0.0, 0.0, 1.0) for s in active], dtype=np.float64)
        else:
            quat = self._pose_quat
        tan_y = float(np.tan(np.deg2rad(fov_y) * 0.5))
        tan_x = tan_y * aspect
        axes = _rotate(cam_quat[None, :], np.eye(3, dtype=np.float64))
        right, up, back = axes[0], axes[1], axes[2]
        forward = -back
        height = np.asarray([(s.scale[1] if s.scale else 1.0) for s in active], dtype=np.float64)
        rel = pos + np.asarray([0.0, 0.9, 0.0]) * height[:, None] - cam
        radius = 1.0 * height + float(policy.margin_m)
        outside = np.zeros(n, dtype=bool)
        if policy.frustum:
            depth = (rel @ forward) + radius
            outside |= depth <= near
            outside |= np.abs(rel @ right) - radius > depth * tan_x
            outside |= np.abs(rel @ up) - radius > depth * tan_y
        if policy.distance_m > 0.0:
            outside |= np.linalg.norm(rel, axis=1) - radius > float(policy.distance_m)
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
