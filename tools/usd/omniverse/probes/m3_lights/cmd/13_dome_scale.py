from pxr import UsdLux
def measure2(tag, name, dk, lg=500.0, bg=1000.0, wg=0.5, iters=26, save=True):
    night_mod.LAMP_GAIN = lg; night_mod.BEAM_GAIN = bg; night_mod.WINDOW_GAIN = wg
    row = env_mod.PRESETS[name]
    set_env(name)
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        UsdLux.DomeLight(stage.GetPrimAtPath("/Env")).GetIntensityAttr().Set(1500.0 * dk)
    EV = 0.0; base = env_mod._base_ev(row["expo"]); meds = []
    for i in range(iters):
        night.update_lights({"pos": tuple(cam)}, pool)
        a = grab("tmp", tuple(cam), tuple(tgt), ev=base + EV, fov_y=59.0)
        m = env_mod.meter_ev(a, ev=EV, key=row["key"], ev_min=row["ev_min"], ev_max=row["ev_max"]); EV = m["ev"]; meds.append(float(np.median(luma(a))))
    a = grab(f"K_{tag}_{name}", tuple(cam), tuple(tgt), ev=base + EV, fov_y=59.0)
    print(f"{tag} {name} dome_k {dk}: med {np.median(meds[-3:]):.1f} EV {EV:+.2f} mean {luma(a).mean():.1f} key {255*row['key']:.1f}", flush=True)
set_env("day")
for dk in (1.0, 0.7, 0.5): measure2("g", "golden", dk)
for dk in (1.0, 0.6, 0.45, 0.35): measure2("d", "dusk", dk)
