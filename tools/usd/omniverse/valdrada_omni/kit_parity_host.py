#!/usr/bin/env python3
"""The Kit renderer of `check_actors_parity.py`: `kit_host.py` with the parity check's controlled inputs.

The check needs states the core's traffic cannot be told to make (a brake lamp that comes on and goes off on one drawn
car, a train in front of the camera, a vehicle kind with no prototype, a walker whose body layer is missing). This
launcher imports the production host unchanged, patches a handful of its objects through environment variables and a
control file, then runs `kit_host.main`; it adds no behaviour a production run has, and it is not used outside the check.

    VALDRADA_PARITY_CONTROL   JSON file the check rewrites between ticks (read on every state):
                                {"lamps": {"<actor id>": <ATRK lamp byte>, ...},   replace those vehicles' lamp bytes
                                 "lamps_all": <ATRK lamp byte>,                     every vehicle's (the cost run)
                                 "trains": [{"id","x","y","z","yaw","kind","flags"}, ...],   the frame block's cars
                                 "flash": false,                                    steady blinkers (no 1.5 Hz phase)
                                 "no_cabin": [<actor id>, ...]}                     a fresh prim with its cabin hidden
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


def _on_state(self, table):
    _override_block(table)
    return _orig_on_state(self, table)


kh.Host.on_state = _on_state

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

    def acquire(self, kind, paint, rid):
        """A vehicle named in the control file's "no_cabin" gets a fresh prim whose cabin meshes (BodyDetail meshes bound
        to an interior material) are hidden before its first draw: the glass check's A/B."""
        if int(rid) not in {int(v) for v in control().get("no_cabin") or ()}:
            return orig_acquire(self, kind, paint, rid)
        from pxr import UsdGeom, UsdShade

        path = self._new_slot(kind, paint, rid)
        detail = self.stage.GetPrimAtPath(f"{path}/BodyDetail")
        hidden = []
        for mesh in (detail.GetChildren() if detail else ()):
            material, _rel = UsdShade.MaterialBindingAPI(mesh).ComputeBoundMaterial()
            if material and "interior" in material.GetPath().name.lower():
                UsdGeom.Imageable(mesh).MakeInvisible()
                hidden.append(mesh.GetName())
        _log(f"actor {rid}: cabin meshes hidden before the first draw: {hidden}")
        return path

    pools_mod.VehiclePool._acquire = acquire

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

    orig_update = pools_mod.VehiclePool.update

    def update(self, table, diff=None):
        ctl = control()
        flash = ctl.get("flash")
        if flash is not None:
            self.flash = bool(flash)
        before = self.stats["lamp_writes"]
        out = orig_update(self, table, diff)
        if ctl.get("lamps_all") is not None:
            # the lamp cost measurement: every vehicle of the frame block gets the same lamp byte
            block = getattr(table, "block", None)
            _log(f"lampcost block_vehicles={len(block.vehicles) if block is not None else 0} "
                 f"active={self.active_count} lamp_writes={self.stats['lamp_writes'] - before} "
                 f"lamps_ms={self.last_pose.get('lamps_ms', 0.0):.3f}")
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
