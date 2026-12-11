#!/usr/bin/env python3
"""The Kit renderer of `check_actors_parity.py`: `kit_host.py` with the parity check's controlled inputs.

The check needs states the core's traffic cannot be told to make (a brake lamp that comes on and goes off on one drawn
car, a train in front of the camera, a vehicle kind with no prototype, a walker whose body layer is missing). This
launcher imports the production host unchanged, patches a handful of its objects through environment variables and a
control file, then runs `kit_host.main`; it adds no behaviour a production run has, and it is not used outside the check.

    VALDRADA_PARITY_CONTROL   JSON file the check rewrites between ticks (read on every state):
                                {"lamps": {"<actor id>": <ATRK lamp byte>, ...},   replace those vehicles' lamp bytes
                                                                                    (each state logs the pool's
                                                                                    flashed byte: "lampstate")
                                 "lamps_all": <ATRK lamp byte>,                     every vehicle's (the cost run)
                                 "trains": [{"id","x","y","z","yaw","kind","flags"}, ...],   the frame block's cars
                                 "flash": false,                                    steady blinkers (no 1.5 Hz phase)
                                 "siren": "red" | "blue",                           hold the siren in one phase
                                 "cabin_marker": [<actor id>, ...],                 a fresh prim whose cabin faces (the
                                                                                    detail faces behind the windshield)
                                                                                    are bound to a magenta marker
                                 "lampprims": true,                                 log the lamp-controlled vehicles'
                                                                                    Lamps/LampLens visibility and lens
                                                                                    values in USD and Fabric
                                 "rt_subframes": <n>,                               frames per capture step
                                 "rtx": {"<carb key>": <value>, ...},               RTX settings while present
                                 "rtx_off": "<regex>",                              every boolean /rtx key matching it
                                                                                    that is on, switched off
                                 "dump_rtx": "<regex>",                             log the matching /rtx settings once
                                 "aa": {"op": <n>},                                 /rtx/post/aa/op while present
                                                                                    (kit_host.hold_aa; the host's hold
                                                                                    follows)
                                 "glass": {"variant": "own"|"fixed",                every pooled vehicle's glass re-bound
                                           "inputs": {<input>: <value>}}}           in place; inputs on the override
    VALDRADA_PARITY_NO_PROTO  comma list of vehicle kinds taken out of the prototype library (manifest entry and layer; boxes)
    VALDRADA_PARITY_NO_LAYER  comma list of Rocketbox layer stems treated as missing (drawn as cylinders)
    VALDRADA_PARITY_NO_GLASS  comma list of vehicle kinds that keep the prototype's own glass (the A/B for the override)
    VALDRADA_PARITY_BATCH1    "1": one prim per (kind, paint) bucket at a time, so a slot's path names its actor

The remaining arguments are `kit_host.py`'s.
"""
from __future__ import annotations

import dataclasses
import json
import os
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

from valdrada_omni import kit_host as kh                      # noqa: E402
from valdrada_omni.actors import TRAIN_DTYPE                   # noqa: E402


def _log(msg: str) -> None:
    print(f"[parity] {msg}", flush=True)


def _env_set(name: str) -> set[str]:
    return {s.strip() for s in os.environ.get(name, "").split(",") if s.strip()}


CONTROL = Path(os.environ.get("VALDRADA_PARITY_CONTROL", "/tmp/paractors/control.json"))
_control_cache: dict = {"mtime": None, "data": {}}


def control() -> dict:
    """The control file's JSON, re-read when its mtime changes (the check rewrites it between ticks)."""
    try:
        mtime = CONTROL.stat().st_mtime_ns
    except OSError:
        return {}
    if mtime != _control_cache["mtime"]:
        try:
            _control_cache["data"] = json.loads(CONTROL.read_text())
            _control_cache["mtime"] = mtime
        except (OSError, ValueError):
            return _control_cache["data"]
    return _control_cache["data"]


# ---------------------------------------------------------------- state overrides (Host.on_state)
def _override_block(table) -> None:
    ctl = control()
    block = table.block
    if block is None:
        return
    new = block
    lamps = ctl.get("lamps") or {}
    lamps_all = ctl.get("lamps_all")
    if (lamps or lamps_all is not None) and len(block.vehicles):
        veh = np.array(block.vehicles, copy=True)
        if lamps_all is not None:
            veh["lamps"][:] = int(lamps_all)
        for rid, mask in lamps.items():
            veh["lamps"][veh["id"] == int(rid)] = int(mask)
        new = dataclasses.replace(new, vehicles=veh)
    trains = ctl.get("trains")
    if trains is None and len(block.trains) > _core_trains["max"]:
        _core_trains["max"] = len(block.trains)
        _log(f"core sent {len(block.trains)} train cars (kinds {sorted(set(int(k) for k in block.trains['kind']))})")
    if trains is not None:
        rows = np.zeros(len(trains), TRAIN_DTYPE)
        for i, t in enumerate(trains):
            for key in ("id", "x", "y", "z", "yaw", "kind", "flags"):
                rows[i][key] = t.get(key, 0)
        new = dataclasses.replace(new, trains=rows)
    if new is not block:
        table.block = new
        if table.diff is not None:
            table.diff.block = new


_core_trains = {"max": 0}
_orig_on_state = kh.Host.on_state
_aa_state: dict = {"key": None, "base": "unset"}
_glass_state: dict = {"key": None}


def _apply_aa(host, ctl: dict) -> None:
    """The control file's "aa": {"op": <n>} while present (`kit_host.hold_aa`: limitedOps on for op 3, Kit's profile, off
    otherwise); the host's start op when it goes. The host's per-capture hold is moved to the asked op, so it holds."""
    import carb.settings

    if _aa_state["base"] == "unset":
        _aa_state["base"] = host.aa_op
    want = ctl.get("aa")
    key = json.dumps(want, sort_keys=True)
    if key == _aa_state["key"]:
        return
    _aa_state["key"] = key
    cs = carb.settings.get_settings()
    op = int(want["op"]) if want else _aa_state["base"]
    kh.hold_aa(cs, op)
    host.aa_op = op
    _log(f"aa {want!r}: {kh.AA_KEY}={cs.get(kh.AA_KEY)} limitedOps={cs.get(kh.AA_LIMITED_KEY)}")


def _apply_glass(host, ctl: dict) -> None:
    """The control file's "glass": {"variant": "own" | "fixed", "inputs": {<UsdPreviewSurface input>: v}} on every
    pooled vehicle prim, re-bound in place: "own" binds each Glass mesh and its LampCovers subset to the prototype's own
    glass material, "fixed" back to the override and the cutout; "inputs" are set on the shared override material. Only
    binding targets and shader inputs change (no prim is removed or re-created: Kit did not redraw a subset removed and
    defined again at the same path). The glass exposure A/B on one view in one session."""
    from pxr import Gf, Sdf, Usd, UsdShade

    from valdrada_omni import pools as pools_mod

    want = ctl.get("glass")
    key = json.dumps(want, sort_keys=True)
    pool = host.pool
    if key == _glass_state["key"] or pool is None or want is None:
        return
    _glass_state["key"] = key
    stage = pool.stage
    variant = want.get("variant", "fixed")
    own_targets = _glass_state.setdefault("own", {})              # kind -> {glass mesh name: material name}
    n = 0
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        if pool._glass_material is None:
            pool._glass_material = pool._define_glass_material()
        if pool._cover_material is None:
            pool._cover_material = pool._define_cover_material()
        for path, slot in pool._slots.items():
            glass = stage.GetPrimAtPath(f"{path}/Glass")
            if slot.box or not glass:
                continue
            if slot.kind not in own_targets:
                proto = Usd.Stage.Open(str(pool.prototype_for(slot.kind)))
                pglass = proto.GetDefaultPrim().GetChild("Glass")
                own_targets[slot.kind] = {
                    m.GetName(): str(m.GetRelationship("material:binding").GetTargets()[0].name)
                    for m in pglass.GetChildren() if m.GetRelationship("material:binding").GetTargets()}
            for mesh in glass.GetChildren():
                if variant == "own":
                    name = own_targets[slot.kind].get(mesh.GetName())
                    mat = UsdShade.Material(stage.GetPrimAtPath(f"{path}/Materials/{name}")) if name else None
                    if not mat:
                        continue
                    body, cover = mat, mat
                else:
                    body, cover = pool._glass_material, pool._cover_material
                UsdShade.MaterialBindingAPI.Apply(mesh).Bind(body)
                subset = stage.GetPrimAtPath(mesh.GetPath().AppendChild("LampCovers"))
                if subset:
                    UsdShade.MaterialBindingAPI.Apply(subset).Bind(cover)
            n += 1
        shader = stage.GetPrimAtPath(f"{pools_mod.GLASS_MATERIAL}/PreviewSurface")
        defaults = {"diffuseColor": tuple(pools_mod.GLASS_BASE_COLOR), "roughness": pools_mod.GLASS_ROUGHNESS,
                    "ior": 1.5}
        asked = dict(want.get("inputs") or {})
        for name in _glass_state.setdefault("inputs", set()) | set(asked):
            value = asked.get(name, defaults.get(name))
            if value is None:
                continue
            if isinstance(value, (list, tuple)):
                kind_, value = Sdf.ValueTypeNames.Color3f, Gf.Vec3f(*[float(v) for v in value])
            else:
                kind_, value = Sdf.ValueTypeNames.Float, float(value)
            attr = shader.GetAttribute(f"inputs:{name}") or shader.CreateAttribute(f"inputs:{name}", kind_)
            attr.Set(value)
        _glass_state["inputs"] = set(asked)
    _log(f"glass {want!r}: re-bound {n} vehicle prims")


_lamp_state: dict = {"mode": None, "default": None}


def _apply_lamp_mode(host, ctl: dict) -> None:
    """The control file's "lamp_mode" ("merged" | "merged_flat" | "roles"; absent: the writer's default) on every
    vehicle; the pool's per-slot lamp cache is cleared so the next state writes every lamp in the new mode."""
    pool = host.pool
    writer = getattr(pool, "writer", None)
    usd = getattr(writer, "usd", writer)
    if usd is None or not hasattr(usd, "set_lamp_mode"):
        return
    if _lamp_state["default"] is None:
        _lamp_state["default"] = usd.lamp_mode
    want = ctl.get("lamp_mode") or _lamp_state["default"]
    if want == usd.lamp_mode:
        return
    from pxr import Usd

    with Usd.EditContext(pool.stage, pool.stage.GetSessionLayer()):
        usd.set_lamp_mode(want)
    for slot in pool._slots.values():
        slot.lamps = -1
    _log(f"lamp_mode {want}")


_lens_state: dict = {"default": None}


def _apply_lens_variant(host, ctl: dict) -> None:
    """The control file's "lens_variant" (writers.LENS_VARIANTS: baseline | unique_offset | attr_set; absent: the writer's
    own) on every vehicle; the pool's per-slot lamp cache is cleared so the next state writes every lens again."""
    pool = host.pool
    writer = getattr(pool, "writer", None)
    usd = getattr(writer, "usd", writer)
    if usd is None or not hasattr(usd, "set_lens_variant"):
        return
    if _lens_state["default"] is None:
        _lens_state["default"] = usd.lens_variant
    want = ctl.get("lens_variant") or _lens_state["default"]
    if want == usd.lens_variant:
        return
    from pxr import Usd

    with Usd.EditContext(pool.stage, pool.stage.GetSessionLayer()):
        usd.set_lens_variant(want)
    for slot in pool._slots.values():
        slot.lamps = -1
    _log(f"lens_variant {want}")


def _on_state(self, table):
    ctl = control()
    _apply_aa(self, ctl)
    _apply_glass(self, ctl)
    _apply_lamp_mode(self, ctl)
    _apply_lens_variant(self, ctl)
    _override_block(table)
    return _orig_on_state(self, table)


kh.Host.on_state = _on_state


# ---------------------------------------------------------------- capture step overrides (rt_subframes, RTX settings)
_rtx_saved: dict = {}            # carb key -> Kit's value before the control file first set it
_rtx_regex_keys: dict = {}       # rtx_off regex -> the boolean keys it matched (resolved once)
_rtx_dumped: set = set()


def _rtx_flat() -> dict:
    """Every /rtx and /rtx-transient carb setting as {key: value}."""
    import carb.settings

    cs = carb.settings.get_settings()
    out: dict = {}

    def walk(prefix, value):
        if isinstance(value, dict):
            for key, child in value.items():
                walk(f"{prefix}/{key}", child)
        else:
            out[prefix] = value

    for root in ("/rtx", "/rtx-transient"):
        try:
            walk(root, cs.get(root))
        except Exception as exc:                                       # noqa: BLE001 - diagnostics only
            _log(f"rtx settings {root}: unreadable ({exc!r})")
    return out


def _apply_rtx(ctl: dict) -> None:
    """Hold the control file's RTX settings while they are listed; put Kit's value back when they are not."""
    import re

    import carb.settings

    cs = carb.settings.get_settings()
    dump = ctl.get("dump_rtx")
    if dump and dump not in _rtx_dumped:
        _rtx_dumped.add(dump)
        for key, value in sorted(_rtx_flat().items()):
            if re.search(dump, key):
                _log(f"rtx setting {key}={value!r}")
    want = {str(k): v for k, v in (ctl.get("rtx") or {}).items()}
    regex = ctl.get("rtx_off")
    if regex:
        keys = _rtx_regex_keys.get(regex)
        if keys is None:
            keys = _rtx_regex_keys[regex] = sorted(k for k, v in _rtx_flat().items()
                                                   if v is True and re.search(regex, k))
            _log(f"rtx_off {regex!r}: {keys}")
        for key in keys:
            want.setdefault(key, False)
    for key in [k for k in _rtx_saved if k not in want]:
        value = _rtx_saved.pop(key)
        if value is None:
            cs.destroy_item(key)
        else:
            cs.set(key, value)
        _log(f"rtx restore {key}={value!r}")
    for key, value in want.items():
        if key not in _rtx_saved:
            _rtx_saved[key] = cs.get(key)
        if cs.get(key) != value:
            cs.set(key, value)
            _log(f"rtx set {key}={value!r} (Kit's {_rtx_saved[key]!r}, read back {cs.get(key)!r})")


_orig_step = kh.capture_mod.Capturer._step


def _step(self, rt_subframes=None, frames=None):
    ctl = control()
    _apply_rtx(ctl)
    if rt_subframes is None and ctl.get("rt_subframes"):
        rt_subframes = int(ctl["rt_subframes"])
    return _orig_step(self, rt_subframes, frames)


kh.capture_mod.Capturer._step = _step

# ---------------------------------------------------------------- pool patches
# pools.py, walker_pool.py and writers.py import pxr, which exists only once SimulationApp is running (kit_host imports
# them inside main for the same reason): the patches go in just before the host builds its pools, at `setup_look`.
def _install_pool_patches() -> None:
    from valdrada_omni import pools as pools_mod
    from valdrada_omni import walker_pool as walker_mod

    no_proto = _env_set("VALDRADA_PARITY_NO_PROTO")
    no_layer = _env_set("VALDRADA_PARITY_NO_LAYER")
    no_glass = _env_set("VALDRADA_PARITY_NO_GLASS")

    if no_proto:
        # A kind genuinely absent from the prototype library: a directory of links to every layer but the named kinds' and
        # a manifest without their entries, handed to the pool the way `prototype_dir` / `vehicles_manifest_path` are.
        import json
        import tempfile

        src = Path(pools_mod.VEHICLES_JSON).parent
        tmp = Path(tempfile.mkdtemp(prefix="valdrada-vehicles-"))
        for item in src.iterdir():
            if item.name in {f"{k}.usda" for k in no_proto} or item.name == "vehicles.json":
                continue
            (tmp / item.name).symlink_to(item)
        manifest = json.loads((src / "vehicles.json").read_text())
        for kind in no_proto:
            (manifest.get("kinds") or {}).pop(kind, None)
        (tmp / "vehicles.json").write_text(json.dumps(manifest))
        orig_init_proto = pools_mod.VehiclePool.__init__

        def init_proto(self, stage, writer, *args, **kwargs):
            kwargs.setdefault("vehicles_manifest_path", str(tmp / "vehicles.json"))
            orig_init_proto(self, stage, writer, *args, **kwargs)

        pools_mod.VehiclePool.__init__ = init_proto
        _log(f"kinds absent from the prototype library: {sorted(no_proto)} (manifest and layers in {tmp})")

    if no_layer:
        orig_layer = walker_mod.WalkerPool._layer_available

        def layer_available(self, layer):
            return False if layer in no_layer else orig_layer(self, layer)

        walker_mod.WalkerPool._layer_available = layer_available
        _log(f"walker layers treated as missing: {sorted(no_layer)}")

    if no_glass:
        orig_new_slot = pools_mod.VehiclePool._new_slot

        def new_slot(self, kind, paint, rid):
            saved = self.glass
            self.glass = saved and kind not in no_glass
            try:
                return orig_new_slot(self, kind, paint, rid)
            finally:
                self.glass = saved

        pools_mod.VehiclePool._new_slot = new_slot
        _log(f"kinds that keep their own glass: {sorted(no_glass)}")

    if os.environ.get("VALDRADA_PARITY_BATCH1") == "1":
        orig_init = pools_mod.VehiclePool.__init__

        def init(self, *args, **kwargs):
            kwargs.setdefault("batch", 1)
            orig_init(self, *args, **kwargs)

        pools_mod.VehiclePool.__init__ = init

    orig_acquire = pools_mod.VehiclePool._acquire
    marker: dict = {}

    def acquire(self, kind, paint, rid):
        """A vehicle named in the control file's "cabin_marker" gets a fresh prim whose cabin faces (`pools.cabin_faces`:
        the detail faces behind the windshield) are bound to a saturated magenta material before its first draw: the
        glass check counts the marker through the windshield, against the same kind without it."""
        if int(rid) not in {int(v) for v in control().get("cabin_marker") or ()}:
            return orig_acquire(self, kind, paint, rid)
        from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

        path = self._new_slot(kind, paint, rid)
        if "material" not in marker:
            mat = UsdShade.Material.Define(self.stage, "/Sim/Looks/ParityCabinMarker")
            shader = UsdShade.Shader.Define(self.stage, "/Sim/Looks/ParityCabinMarker/PreviewSurface")
            shader.CreateIdAttr("UsdPreviewSurface")
            shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(1.0, 0.0, 1.0))
            shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(1.0, 0.0, 1.0))
            shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.9)
            mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
            marker["material"] = mat
        proto = Usd.Stage.Open(str(self.prototype_for(kind)))
        faces = pools_mod.cabin_faces(proto.GetDefaultPrim())
        for name, idx in faces.items():
            mesh = self.stage.GetPrimAtPath(f"{path}/BodyDetail/{name}")
            if not mesh:
                continue
            api = UsdShade.MaterialBindingAPI.Apply(mesh)
            subset = api.CreateMaterialBindSubset("ParityCabinMarker", idx, UsdGeom.Tokens.face)
            UsdShade.MaterialBindingAPI.Apply(subset.GetPrim()).Bind(marker["material"])
        _log(f"actor {rid}: cabin marker on {sum(len(v) for v in faces.values())} detail faces "
             f"({ {k: len(v) for k, v in faces.items()} })")
        return path

    pools_mod.VehiclePool._acquire = acquire

    orig_flash = pools_mod.VehiclePool._flash_many
    siren_bits = pools_mod.LAMP_SIREN_RED | pools_mod.LAMP_SIREN_BLUE

    def flash(self, masks, t):
        """The control file's "siren" holds the siren in one phase (the check's red / blue lens calibration)."""
        out = orig_flash(self, masks, t)
        force = getattr(self, "_parity_siren", None)
        if force:
            on = (out & siren_bits) != 0
            out[on] = (out[on] & ~siren_bits) | (pools_mod.LAMP_SIREN_RED if force == "red" else pools_mod.LAMP_SIREN_BLUE)
        return out

    pools_mod.VehiclePool._flash_many = flash

    orig_walker_update = walker_mod.WalkerPool.update
    running_seen: dict[int, bool] = {}

    def walker_update(self, table, diff=None):
        """Log each API walker's run/walk state when it changes (the check reads the log: the run clip is not a pixel
        measurement)."""
        out = orig_walker_update(self, table, diff)
        for rid in self.active_actor_ids():
            gait = self.gait_for(rid) if rid < 1_000_000 else None
            if gait is not None and running_seen.get(rid) != bool(gait.get("running")):
                running_seen[rid] = bool(gait.get("running"))
                _log(f"walker {rid} running={running_seen[rid]} v={gait['speed']:.2f} clip={gait['clip']}")
        return out

    walker_mod.WalkerPool.update = walker_update

    def _log_lamp_prims(pool, ids, frame) -> None:
        """Per controlled vehicle: its prim path, the USD and Fabric visibility of Lamps and LampLens, and the
        LampLens displayColor values in USD and Fabric (the diagnosis of a lens that never changes)."""
        from pxr import UsdGeom

        writer = pool.writer
        ustage = getattr(writer, "_ustage", None)
        for rid in ids:
            path = pool.path_for(rid)
            if path is None:
                continue
            parts = [f"path={path}"]
            for name in ("Lamps", "LampLens", "Lamps/Tail"):
                prim = pool.stage.GetPrimAtPath(f"{path}/{name}")
                usd_vis = UsdGeom.Imageable(prim).ComputeVisibility() if prim else "absent"
                fab = "n/a"
                if ustage is not None:
                    try:
                        from usdrt import Sdf as USdf
                        fp = ustage.GetPrimAtPath(USdf.Path(f"{path}/{name}"))
                        if fp is None or not fp.IsValid():
                            fab = "absent"
                        else:
                            va = fp.GetAttribute("visibility")
                            fab = str(va.Get()) if va and va.IsValid() else "novis"
                            if name == "LampLens" and fp.HasAttribute("primvars:displayColor"):
                                v = fp.GetAttribute("primvars:displayColor").Get()
                                fab += f" fabvals={[tuple(round(float(c), 3) for c in x) for x in v][:3] if v is not None else None}"
                    except Exception as exc:                            # noqa: BLE001 - diagnostics only
                        fab = f"error {exc!r}"[:80]
                parts.append(f"{name}=usd:{usd_vis}/fab:{fab}")
            lens = pool.stage.GetPrimAtPath(f"{path}/LampLens")
            if lens:
                v = lens.GetAttribute("primvars:displayColor").Get()
                parts.append(f"usdvals={[tuple(round(float(c), 3) for c in x) for x in v][:3] if v is not None else None}")
            _log(f"lampprims frame={frame} id={rid} " + " ".join(parts))

    orig_update = pools_mod.VehiclePool.update

    def update(self, table, diff=None):
        ctl = control()
        flash = ctl.get("flash")
        if flash is not None:
            self.flash = bool(flash)
        self._parity_siren = ctl.get("siren")
        before = self.stats["lamp_writes"]
        uw = getattr(self.writer, "usd", self.writer)
        writes0 = getattr(uw, "writes", 0)
        out = orig_update(self, table, diff)
        d = diff if diff is not None else getattr(table, "diff", None)
        frame, t = getattr(d, "frame", 0), float(getattr(d, "timestamp", 0.0) or 0.0)
        ids = [int(r) for r in (ctl.get("lamps") or {})]
        if ids:
            # the pool's lamp byte after its flash clock, per controlled vehicle: what this state's frame must show
            _log(f"lampstate frame={frame} t={t:.4f} "
                 + " ".join(f"{rid}:{(self.pose_for(rid) or {}).get('lamps', -1)}" for rid in ids))
            if ctl.get("lampprims"):
                _log_lamp_prims(self, ids, frame)
        if ctl.get("lamps_all") is not None:
            # the lamp cost measurement: every vehicle of the frame block gets the same lamp byte
            block = getattr(table, "block", None)
            _log(f"lampcost block_vehicles={len(block.vehicles) if block is not None else 0} "
                 f"active={self.active_count} lamp_writes={self.stats['lamp_writes'] - before} "
                 f"lamps_ms={self.last_pose.get('lamps_ms', 0.0):.3f} "
                 f"set_ms={self.last_pose.get('lamps_set_ms', 0.0):.3f} "
                 f"notice_ms={self.last_pose.get('lamps_notice_ms', 0.0):.3f} "
                 f"usd_writes={getattr(uw, 'writes', 0) - writes0}")
        return out

    pools_mod.VehiclePool.update = update


_orig_setup_look = kh.scene_mod.setup_look
_patched = {"done": False}


def _setup_look(*args, **kwargs):
    if not _patched["done"]:
        _patched["done"] = True
        _install_pool_patches()
    return _orig_setup_look(*args, **kwargs)


kh.scene_mod.setup_look = _setup_look


if __name__ == "__main__":
    sys.exit(kh.main())
