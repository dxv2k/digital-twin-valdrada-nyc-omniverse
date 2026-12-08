import json
L = night.lamps[100]; px, py, pz = L["pos"]
GY = py - 9.07
print("lamp", L, "ground y est", GY)
set_env("night", 1.0)
night.apply_night(1.0)
for p in night.slots + night.beams: p.GetAttribute("inputs:intensity").Set(0.0)
cam_pos = (px - 14.0, GY + 6.0, pz + 14.0)
tgt = (px, GY, pz)
def stats(tag, a):
    y = luma(a); h, w = y.shape
    print(f"{tag}: mean {y.mean():.2f} median {np.median(y):.1f} p99 {np.percentile(y,99):.1f} max {y.max():.1f} bottom-half mean {y[h//2:].mean():.2f}")
A = grab("A_base", cam_pos, tgt, ev=1.3, steps=3); stats("A base", A)
A2 = grab("A_base2", cam_pos, tgt, ev=1.3, steps=1); stats("A base2", A2)
# B: session layer test light
with Usd.EditContext(stage, stage.GetSessionLayer()):
    l = UsdLux.SphereLight.Define(stage, "/Probe/L")
    l.CreateRadiusAttr(1.0); l.CreateIntensityAttr(1e7); l.CreateExposureAttr(0.0)
    UsdGeom.Xformable(l).AddTranslateOp().Set(Gf.Vec3d(px, GY + 3.0, pz))
B = grab("B_session1e7", cam_pos, tgt, ev=1.3, steps=2); stats("B session 1e7 r1 3m", B)
with Usd.EditContext(stage, stage.GetSessionLayer()):
    stage.GetPrimAtPath("/Probe/L").GetAttribute("inputs:intensity").Set(1e5)
B2 = grab("B2_session1e5", cam_pos, tgt, ev=1.3, steps=2); stats("B2 session 1e5", B2)
with Usd.EditContext(stage, stage.GetSessionLayer()):
    stage.GetPrimAtPath("/Probe/L").GetAttribute("inputs:intensity").Set(0.0)
B3 = grab("B3_session0", cam_pos, tgt, ev=1.3, steps=2); stats("B3 session 0 again", B3)
# C: overlay Lamp_00 written 0 -> 1e7 (hypothesis a)
p0 = night.slots[0]
with Usd.EditContext(stage, night.overlay_layer):
    p0.GetAttribute("xformOp:translate").Set(Gf.Vec3d(px, GY + 3.0, pz))
    p0.GetAttribute("inputs:radius").Set(1.0)
    p0.GetAttribute("inputs:intensity").Set(1e7)
print("Lamp_00 attrs", p0.GetAttribute("inputs:intensity").Get(), p0.GetAttribute("xformOp:translate").Get(), p0.GetAttribute("inputs:radius").Get(), "treatAsPoint", p0.GetAttribute("treatAsPoint").Get())
C = grab("C_overlay1e7", cam_pos, tgt, ev=1.3, steps=2); stats("C overlay Lamp_00 1e7 (authored 0)", C)
