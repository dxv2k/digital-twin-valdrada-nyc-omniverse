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

import json
import math
import sys
import tempfile
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

# ---- stub carb ------------------------------------------------------------------------------------------------
_store: dict = {}
_sets: list = []        # every carb set, in order (a no-op look must not rewrite a setting)
carb = types.ModuleType("carb")
carb_settings = types.ModuleType("carb.settings")


class _Settings:
    def get(self, key):
        return _store.get(key)

    def set(self, key, value):
        _store[key] = value
        _sets.append(key)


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


# what tools/core/replay.mjs takeLook() sends with --fog --atmo (docs-vitepress/specs/render-protocol.md: the take's own light)
TAKE_LOOK = {
    "sun": {"dir": [0.4, 0.5, -0.77], "intensity": 2.4, "color": [0.95, 0.97, 1.0]},
    "film": {"Expo": 1.2414, "Sat": 1.07, "Con": 0.16, "Blk": 0.015, "Wht": 0.985, "Hi": 0.1, "Warm": 0.05, "TintG": 0.01,
             "Vig": 0.32, "Grain": 0.035},
    "aerial": {"scale": 1.0, "start_km": 6.0},
    "atmosphere": {"rayleigh": 2.0, "mie": 1.5, "mie_absorption": 1.0, "mie_g": 0.8, "multi_scattering": 1.0,
                   "ground_albedo": [0.3, 0.3, 0.3]},
    "fog": {"density": 0.0025, "falloff": 0.12, "max_opacity": 0.45, "cutoff_m": 12000, "inscatter": [0.3, 0.35, 0.45],
            "volumetric": True, "vol_distance_m": 350},
    "skylight_realtime": False,
}


def fresh_applier(repo: Path, logs: list):
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdLux.DomeLight.Define(stage, "/Env")
    UsdLux.DistantLight.Define(stage, "/Sun")
    _store.clear()
    _sets.clear()
    return env_mod.EnvApplier(stage, repo, log=logs.append)


def replay_look_cases(repo: Path) -> None:
    """Parity rows 10/43/46/67: a replayed take's fog, aerial, atmosphere, film grade and skylight_realtime reach RTX
    settings or carry an explicit reason; nothing is logged once and dropped."""
    ap = fresh_applier(repo, [])
    sigma0, start0 = env_mod.aerial_sigma(None, None)
    check("without a look the aerial perspective of Unreal's defaults (scale 0.25, start 0.1 km) is on",
          _store.get("/rtx/fog/enabled") is True and abs(_store["/rtx/fog/fogDistanceDensity"] - sigma0 / 1e-3) < 1e-9
          and abs(_store["/rtx/fog/fogStartDist"] - 100.0) < 1e-9 and _store["/rtx/fog/fogColor"] == [0.0, 0.0, 0.0],
          f"dd {_store.get('/rtx/fog/fogDistanceDensity'):.5f} (extinction {sigma0:.3e} per m), start {start0:.0f} m")
    ap.apply({"time_of_day": "golden", "night": 0.05, **TAKE_LOOK})
    st = ap.look_status
    keys = ([f"film.{k}" for k in TAKE_LOOK["film"]] + [f"fog.{k}" for k in TAKE_LOOK["fog"]]
            + [f"aerial.{k}" for k in TAKE_LOOK["aerial"]] + [f"atmosphere.{k}" for k in TAKE_LOOK["atmosphere"]]
            + ["skylight_realtime"])
    missing = [k for k in keys if k not in st]
    check("every key of a replay env (film, fog, aerial, atmosphere, skylight_realtime) has a recorded outcome",
          not missing and all(st[k]["state"] in ("applied", "approximated", "equivalent", "unsupported") for k in keys),
          f"{len(keys)} keys, missing {missing}")
    unsupported = sorted(k for k in keys if st[k]["state"] == "unsupported")
    check("every unsupported key states a reason", all(len(st[k]["detail"]) >= 25 for k in unsupported),
          f"unsupported: {', '.join(unsupported)}")
    expect_unsupported = {"fog.inscatter", "fog.volumetric", "fog.vol_distance_m", "atmosphere.mie_g",
                          "atmosphere.multi_scattering", "atmosphere.ground_albedo"}
    check("exactly the keys with no RTX counterpart are unsupported (skylight_realtime=false is equivalent)",
          set(unsupported) == expect_unsupported and st["skylight_realtime"]["state"] == "equivalent", f"{unsupported}")
    # fog: density 0.0025 -> sigma 2.5e-4 per m at the street, opacity cap 0.45 reached at 2391 m, held to FOG_END_MAX_M
    plan = ap.fog_state
    check("fog: UE exponential height fog becomes RTX distance fog (dd = sigma / 1e-3, end held at the cap)",
          _store["/rtx/fog/enabled"] is True and abs(plan["sigma_fog"] - 2.5e-4) < 1e-9
          and abs(_store["/rtx/fog/fogDistanceDensity"] - plan["sigma_per_m"] / 1e-3) < 1e-9
          and _store["/rtx/fog/fogStartDist"] == 0.0 and _store["/rtx/fog/fogEndDist"] == env_mod.FOG_END_MAX_M,
          f"dd {plan['dd']:.4f}, end {plan['end_m']:.0f} m, opacity {plan['alpha_100m']:.3f} @100 m / {plan['alpha_600m']:.3f} "
          f"@600 m / {plan['alpha_sky']:.3f} sky")
    check("fog: the replay's aerial (scale 1, start 6 km) is beyond the static block, reported as such",
          not plan["aerial_in_scene"] and "beyond" in st["aerial.start_km"]["detail"], st["aerial.start_km"]["detail"][:90])
    capped = env_mod.fog_plan({"density": 0.01, "max_opacity": 0.45}, None, None)
    cut = env_mod.fog_plan({"density": 0.01, "max_opacity": 0.45, "cutoff_m": 300.0}, None, None)
    check("fog: end is where Unreal's max opacity is reached, or the cutoff when nearer",
          abs(capped["end_m"] - (-math.log(0.55) / 1e-3)) < 1.0 and abs(cut["end_m"] - 300.0) < 1e-9
          and abs(env_mod.fog_alpha(capped, 1.0e9) - 0.45) < 1e-3,
          f"end {capped['end_m']:.0f} m (cap), {cut['end_m']:.0f} m (cutoff); opacity at the end "
          f"{env_mod.fog_alpha(capped, 1e9):.3f}")
    over = env_mod.fog_plan({"density": 0.05}, None, None)
    check("fog: a density beyond RTX's 1e-3 per metre is clamped and says so", over["dd"] == 1.0 and over["clamped"])
    d_street = ap.fog_state["dd"]
    ap.set_camera_height(300.0)
    d_high = ap.fog_state["dd"]
    ap.set_camera_height(8.0)
    d_back = ap.fog_state["dd"]
    want = 2.0 ** (-0.12 * 0.1 * 300.0)
    check("fog: density thins with camera height as 2^(-falloff x 0.1 x h) and recovers",
          abs(d_high / d_street - want) < 1e-6 and abs(d_back / d_street - 2.0 ** (-0.012 * 8.0)) < 1e-6,
          f"dd {d_street:.4f} (0 m) -> {d_high:.4f} (300 m, x{d_high / d_street:.3f}, want {want:.3f}) -> {d_back:.4f} (8 m)")
    s1, _ = env_mod.aerial_sigma({"scale": 1.0, "start_km": 0.1}, None)
    s10, _ = env_mod.aerial_sigma({"scale": 1.0, "start_km": 0.1}, {"rayleigh": 10.0, "mie": 1.0, "mie_absorption": 1.0})
    ray_luma = float(env_mod.LUMA709 @ np.array(env_mod.UE_RAYLEIGH_KM))
    check("aerial: atmosphere.rayleigh scales the luma extinction (Unreal defaults 1.0)",
          abs((s10 - s1) * 1000.0 - 9.0 * ray_luma) < 1e-9, f"{s1:.3e} -> {s10:.3e} per m")
    ap_a = fresh_applier(repo, [])
    ap_a.apply({"time_of_day": "day", "aerial": {"scale": 20.0, "start_km": 0.05}})
    pa = ap_a.fog_state
    s20, _ = env_mod.aerial_sigma({"scale": 20.0, "start_km": 0.05}, None)
    check("aerial: a take's aerial scale/start reach the fog (start in metres, extinction x scale)",
          _store["/rtx/fog/fogStartDist"] == 50.0 and abs(pa["sigma_per_m"] - s20) < 1e-12 and abs(s20 / sigma0 - 80.0) < 1e-6,
          f"dd {pa['dd']:.4f}, opacity {pa['alpha_600m']:.3f} @600 m")
    ap_f = fresh_applier(repo, [])
    t0 = time.perf_counter()
    ap_f.apply({"time_of_day": "day", "film": TAKE_LOOK["film"]})
    fit_ms = (time.perf_counter() - t0) * 1000.0
    g = ap_f.grade
    u = np.linspace(0.03, 0.97, 28)
    x = env_mod.srgb_to_lin(u)
    tgt = env_mod.web_grade(u, TAKE_LOOK["film"])
    err = max(float(np.abs(env_mod.lin_to_srgb(env_mod.colorcorr_curve(
        x, (g["contrast"][c], g["gamma"][c], g["gain"][c], g["offset"][c]))) - tgt[c]).max()) for c in range(3))
    check("film: Sat, Con, Blk, Wht, Hi, Warm, TintG become colorcorr (post-tonemap) settings fitted to the page's grade",
          _store["/rtx/post/colorcorr/enabled"] is True and _store["/rtx/post/colorcorr/mode"] == 1
          and _store["/rtx/post/colorcorr/saturation"] == [1.07] * 3 and abs(err - g["max_err"]) < 1e-6 and err < 0.05
          and all(env_mod.COLORCORR_LO[0] <= v <= env_mod.COLORCORR_HI[0] for v in g["contrast"]),
          f"max display error {err:.4f}, rms {g['rms_err']:.4f}, fit+apply {fit_ms:.0f} ms")
    flags = ("enableScanlines", "enableScrollBug", "enableGhostFlickering", "enableWaveDistortion", "enableVerticalLines",
             "enableRandomSplotches", "enableVignettingFlickering")
    check("film: Vig and Grain become the tvNoise vignette and grain, nothing else of tvNoise",
          _store["/rtx/post/tvNoise/enabled"] is True and _store["/rtx/post/tvNoise/enableVignetting"] is True
          and abs(_store["/rtx/post/tvNoise/vignettingStrength"] - env_mod.vignette_strength(0.32)) < 1e-9
          and _store["/rtx/post/tvNoise/enableFilmGrain"] is True
          and abs(_store["/rtx/post/tvNoise/grainAmount"] - env_mod.grain_amount(0.035)) < 1e-9
          and not any(_store.get(f"/rtx/post/tvNoise/{k}") for k in flags),
          f"vignette strength {_store['/rtx/post/tvNoise/vignettingStrength']:.4f}, grain "
          f"{_store['/rtx/post/tvNoise/grainAmount']:.4f}")
    ap_e = fresh_applier(repo, [])
    ap_e.apply({"time_of_day": "day", "film": {"Expo": 2.0}})
    check("film: Expo alone does not touch the colour correction or tvNoise (identity grade)",
          _store.get("/rtx/post/colorcorr/enabled") is False and _store.get("/rtx/post/tvNoise/enabled") is False
          and abs(ap_e.base_ev - 1.0) < 1e-9)
    ap_u = fresh_applier(repo, [])
    ap_u.apply({"time_of_day": "day", "film": {"Expo": 1.0, "Bogus": 3.0}})
    check("film: an unknown film key is reported unsupported with its name",
          ap_u.look_status["film.Bogus"]["state"] == "unsupported" and "Bogus" in ap_u.look_status["film.Bogus"]["detail"])
    ramp = np.linspace(0, 1, 16).reshape(4, 4, 1) * np.ones((1, 1, 3))
    check("film: the page grade with all defaults is the identity up to its 0.005-0.01 cool shadow lift",
          float(np.abs(env_mod.web_grade_image(ramp, {}) - ramp).max()) <= 0.0101)
    ap_s = fresh_applier(repo, [])
    ap_s.apply({"time_of_day": "day", "skylight_realtime": True})
    blk = ap_s.look_block()
    check("skylight_realtime=true is reported unsupported with its reason (the capture timing block lists it)",
          ap_s.look_status["skylight_realtime"]["state"] == "unsupported"
          and any(s.startswith("skylight_realtime:") for s in blk["env_look_unsupported"]), str(blk["env_look_unsupported"]))
    ap_m = fresh_applier(repo, [])
    ap_m.apply({"time_of_day": "day", **TAKE_LOOK})
    n_sets = len(_sets)
    ap_m.apply({"time_of_day": "day", **TAKE_LOOK})
    check("the same replay look again writes no RTX setting", len(_sets) == n_sets, f"{len(_sets) - n_sets} writes")
    ap_m.apply({"time_of_day": "day", "film": {"Sat": 1.3}})
    check("a later look that names only film.Sat keeps the other grade keys and the fog (Unreal keeps a key until reset)",
          _store["/rtx/post/colorcorr/saturation"] == [1.3] * 3 and not ap_m.grade["identity"]
          and ap_m._film["Con"] == 0.16 and ap_m.fog_state["enabled"])
    ap_m.apply({"time_of_day": "dusk", "night": 0.55})
    check("a preset change re-plans the fog stack under the kept look",
          ap_m.fog_state["sigma_fog"] > 0 and _store["/rtx/fog/enabled"] is True)
    ctl = env_mod.ExposureController(ap_m, log=lambda m: None)
    req = types.SimpleNamespace(sensors=(1,), width=64, height=48, mode="raster",
                                camera={"pos": (0.0, 123.0, 0.0), "quat": (0, 0, 0, 1)},
                                exposure={"mode": "manual", "compensation": 0.0})
    block = ctl.prepare(req)
    check("capture timing block: env_look_applied/unsupported, fog opacity, and the camera height reached the fog",
          "film.Sat" in block["env_look_applied"] and any(s.startswith("fog.inscatter:") for s in block["env_look_unsupported"])
          and "env_fog_opacity_600m" in block and abs(ap_m.cam_h - 123.0) < 1e-9,
          f"{len(block['env_look_applied'])} applied, {len(block['env_look_unsupported'])} unsupported, fog opacity @600 m "
          f"{block['env_fog_opacity_600m']}")
    rep = ap_m.report(changed=False)
    json.dumps(rep)
    check("the env report carries look_status, fog plan and grade (JSON-serialisable)",
          {"look_status", "fog", "grade"} <= set(rep) and rep["fog"]["enabled"])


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

    replay_look_cases(repo)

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
