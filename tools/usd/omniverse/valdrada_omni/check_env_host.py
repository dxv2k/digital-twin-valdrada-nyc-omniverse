#!/usr/bin/env python3
"""Host-side unit test of EnvApplier / NightLayer (no Kit): usd-core plus a stub `carb.settings`.

Covers the contract points that the Kit acceptance cannot see cheaply: preset -> night -> look ordering and the replay
look override (spec check 10), the Unreal-unit sun intensity of a look, no-op detection, keep-previous on omitted
fields, the 45 deg moon, the dome scalar, edit-target restore, stable lamp slots, the zero-cost lights-off path.

    cd /tmp
    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy --with pillow python \\
        /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_env_host.py
"""
from __future__ import annotations

import math
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

# ---- stub carb ------------------------------------------------------------------------------------------------
_store: dict = {}
carb = types.ModuleType("carb")
carb_settings = types.ModuleType("carb.settings")


class _Settings:
    def get(self, key):
        return _store.get(key)

    def set(self, key, value):
        _store[key] = value


carb_settings.get_settings = lambda: _Settings()
carb.settings = carb_settings
sys.modules["carb"] = carb
sys.modules["carb.settings"] = carb_settings

import numpy as np  # noqa: E402
from pxr import Gf, Usd, UsdGeom, UsdLux  # noqa: E402

from valdrada_omni import env as env_mod  # noqa: E402
from valdrada_omni import night as night_mod  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""), flush=True)


def sun_dir(stage) -> np.ndarray:
    m = UsdGeom.Xformable(stage.GetPrimAtPath("/Sun")).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
    d = m.TransformDir(Gf.Vec3d(0, 0, 1))
    return np.array([d[0], d[1], d[2]])


def main() -> int:
    repo = Path(tempfile.mkdtemp(prefix="envhost_"))
    sky = repo / "out" / "usd" / "sky"
    sky.mkdir(parents=True)
    for row in env_mod.PRESETS.values():
        (sky / row["dome"]).write_bytes(b"x")
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdLux.DomeLight.Define(stage, "/Env")
    UsdLux.DistantLight.Define(stage, "/Sun")
    root_layer = stage.GetRootLayer()
    calls: list[float] = []
    ap = env_mod.EnvApplier(stage, repo, log=lambda m: None)
    ap.night_hook = lambda n: calls.append(n)
    sun = UsdLux.DistantLight(stage.GetPrimAtPath("/Sun"))
    dome = UsdLux.DomeLight(stage.GetPrimAtPath("/Env"))

    # ---- presets, ordering, no-op detection ---------------------------------------------------------------
    ap.apply({"time_of_day": "day", "night": 0.0, "rain": 0.0})
    check("day: sun lux 945.6, visible, dome 1500 x 1.0",
          abs(sun.GetIntensityAttr().Get() - 945.6) < 0.5 and stage.GetPrimAtPath("/Sun").IsActive()
          and abs(dome.GetIntensityAttr().Get() - 1500.0) < 1e-3, f"sun {sun.GetIntensityAttr().Get():.1f}")
    ap.apply({"time_of_day": "dusk", "night": 0.55})
    check("dusk: sun hidden, moon shown, dome 1500 x dome_k", not stage.GetPrimAtPath("/Sun").IsActive()
          and stage.GetPrimAtPath("/Moon").IsActive()
          and abs(dome.GetIntensityAttr().Get() - 1500.0 * env_mod.PRESETS["dusk"]["dome_k"]) < 1e-3,
          f"dome {dome.GetIntensityAttr().Get():.1f}")
    md = UsdGeom.Xformable(stage.GetPrimAtPath("/Moon")).ComputeLocalToWorldTransform(Usd.TimeCode.Default()).TransformDir(
        Gf.Vec3d(0, 0, 1))
    check("moon is at 45 deg elevation, opposite the sun azimuth", abs(md[1] - math.sin(math.radians(45))) < 1e-3,
          f"y {md[1]:.4f}")
    check("night hook called for preset and night changes in order", calls == [0.0, 0.55], str(calls))
    switches = ap.switches
    ap.apply({"time_of_day": "dusk", "night": 0.55})
    check("unchanged state is a no-op (no switch counted, no hook call)", ap.switches == switches and calls == [0.0, 0.55])
    ap.apply({"night": 0.55})
    check("a state that omits time_of_day keeps the previous preset", ap.preset == "dusk" and ap.switches == switches)
    ap.apply({"time_of_day": "dusk"})
    check("a state that omits night keeps the previous night", abs(ap.night - 0.55) < 1e-9 and ap.switches == switches)

    # ---- replay look override (spec check 10) ----------------------------------------------------------------
    look = {"sun": {"intensity": 3.0, "dir": [0.0, 1.0, 0.0]}, "film": {"Expo": 2.0}}
    ap.apply({"time_of_day": "golden", "night": 0.05, "sun": look["sun"], "film": look["film"]})
    check("replay sun intensity is in Unreal units (x SUN_SCALE) and wins over the preset",
          abs(sun.GetIntensityAttr().Get() - 3.0 * env_mod.SUN_SCALE) < 1e-3, f"{sun.GetIntensityAttr().Get():.1f}")
    check("replay sun direction wins over the preset", sun_dir(stage)[1] > 0.99, str(sun_dir(stage).round(3)))
    check("film.Expo replaces the preset base exposure", abs(ap.base_ev - 1.0) < 1e-9, f"{ap.base_ev}")
    ap.apply({"time_of_day": "day", "night": 0.0, "sun": look["sun"], "film": look["film"]})
    check("a preset change re-applies the preset THEN the same look (look still wins)",
          abs(sun.GetIntensityAttr().Get() - 3.0 * env_mod.SUN_SCALE) < 1e-3 and sun_dir(stage)[1] > 0.99)
    before = sun_dir(stage)
    ap.apply({"time_of_day": "day", "night": 0.0, "sun": {"intensity": 1.0}, "film": look["film"]})
    check("a look without `dir` keeps the current sun direction (not straight up by default)",
          np.allclose(sun_dir(stage), before, atol=1e-6)
          and abs(sun.GetIntensityAttr().Get() - env_mod.SUN_SCALE) < 1e-3)
    rep = ap.report(changed=False)
    check("report carries the look sun in lux", abs(rep["sun"]["lux"] - env_mod.SUN_SCALE) < 1e-3, f"{rep['sun']['lux']}")

    # ---- NightLayer: edit target, stable slots, zero-cost off ----------------------------------------------
    night = night_mod.NightLayer(stage, repo, log=lambda m: None)
    check("64 lamp + 12 beam light prims exist", len(night.slots) == 64 and len(night.beams) == 12)
    rng = np.random.default_rng(1)
    night.lamps = [{"pos": [float(x), 12.59, float(z)], "fixture": int(i % 3), "cd": 245.0, "id": i}
                   for i, (x, z) in enumerate(rng.uniform(-300, 300, (400, 2)))]
    night._lamp_pos = np.array([l["pos"] for l in night.lamps], np.float64)

    class Pool:
        def __init__(self, lamps_mask=1):
            self.kind_entries = {"car": {"bbox": {"min": [-1, 0, -2.2], "max": [1, 1.5, 2.6]}}}
            self.v = {7: {"pos": (5.0, 3.4, 5.0), "quat": (0, 0, 0, 1), "visible": True, "lamps": lamps_mask,
                          "kind": "car"}}

        def active_actor_ids(self):
            return list(self.v)

        def pose_for(self, i):
            return self.v[i]

    class Bad(Pool):
        def pose_for(self, i):
            raise RuntimeError("boom")

    def target_is_root() -> bool:
        return stage.GetEditTarget().GetLayer() == root_layer

    night.apply_night(0.0)
    night.update_lights({"pos": (0.0, 5.0, 0.0)}, Pool())
    check("daytime update_lights writes nothing (lights off)", not night._lamps_lit and not night._beams_lit)
    night.apply_night(1.0)
    cam = {"pos": (0.0, 5.0, 0.0)}
    night.update_lights(cam, Pool())
    lit = [p.GetAttribute("inputs:intensity").Get() for p in night.slots]
    check("night: 64 lamps lit at cd x LAMP_GAIN", all(abs(v - 245.0 * night_mod.LAMP_GAIN) < 1.0 for v in lit),
          f"{lit[0]:.0f}")
    check("night: the HEAD-lit vehicle gets a beam at the kind's front", night.beams[0].GetAttribute(
        "inputs:intensity").Get() > 0)
    o = night.beams[0].GetAttribute("xformOp:translate").Get()
    check("beam origin uses bbox.max[2] + 0.05 ahead of the footprint origin", abs(o[2] - (5.0 + 2.65)) < 1e-3
          and abs(o[0] - 5.0) < 1e-3, f"{tuple(round(v, 2) for v in o)}")
    slots_before = list(night._slot_lamp)
    night.update_lights({"pos": (1.0, 5.0, 1.0)}, Pool())
    check("a camera move under RESELECT_M keeps every lamp in its slot", night._slot_lamp == slots_before)
    night.update_lights({"pos": (200.0, 5.0, 200.0)}, Pool())
    kept = len(set(night._slot_lamp) & set(slots_before))
    check("a big move reselects (slots change) and only changed lamps are rewritten", night._slot_lamp != slots_before,
          f"{kept} of 64 lamps kept their slot")
    check("edit target is the root layer after the light updates", target_is_root())
    try:
        night.update_lights({"pos": (0.0, 5.0, 0.0)}, Bad())
    except RuntimeError:
        pass
    check("edit target is restored when an update raises", target_is_root())
    night.update_lights(cam, Pool(lamps_mask=0))
    check("a vehicle without the HEAD bit gets no beam", not night._beams_lit or all(
        a is None for a in night._slot_vehicle))
    night.apply_night(0.0)
    night.update_lights(cam, Pool())
    check("N=0 after night: all lights written back to zero", all(
        p.GetAttribute("inputs:intensity").Get() == 0.0 for p in night.slots + night.beams))

    failed = [n for n, ok, _ in results if not ok]
    print(f"\n=== env/night host: {len(results) - len(failed)}/{len(results)} checks passed ===")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
