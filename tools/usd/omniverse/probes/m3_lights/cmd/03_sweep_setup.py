L = night.lamps[100]; px, py, pz = L["pos"]; GY = py - 9.07
cam_pos = (px - 14.0, GY + 6.0, pz + 14.0); tgt = (px, GY, pz)
W, H, FOV = 1280, 720, 60.0
def proj(p):
    pos = np.array(cam_pos); f = np.array(tgt) - pos; f /= np.linalg.norm(f)
    r = np.cross(f, [0,1,0]); r /= np.linalg.norm(r); u = np.cross(r, f)
    d = np.array(p) - pos; z = d @ f
    fx = (H/2) / math.tan(math.radians(FOV)/2)
    return W/2 + (d@r)/z*fx, H/2 - (d@u)/z*fx, z
u0, v0, z0 = proj((px, GY, pz)); print("ground proj", u0, v0, z0)
gi, gj = np.mgrid[0:H, 0:W]
def region(a):
    y = luma(a)
    near = ((gi-v0)**2 + (gj-u0)**2) < 40**2
    ring = (((gi-v0)**2 + (gj-u0)**2) > 200**2) & (gi > v0-5)
    return y[near].mean(), y[ring].mean()
def setl(inten, r=0.35, pos=None, **kw):
    p0 = night.slots[0]
    with Usd.EditContext(stage, night.overlay_layer):
        p0.GetAttribute("xformOp:translate").Set(Gf.Vec3d(*(pos or (px, py, pz))))
        p0.GetAttribute("inputs:radius").Set(r)
        p0.GetAttribute("inputs:intensity").Set(float(inten))
        for k, v in kw.items(): p0.GetAttribute(k).Set(v)
# kill session probe light, reset
with Usd.EditContext(stage, stage.GetSessionLayer()):
    stage.GetPrimAtPath("/Probe/L").GetAttribute("inputs:intensity").Set(0.0)
setl(0.0)
for i in range(6): grab("tmp", cam_pos, tgt, ev=1.3)
a = grab("S_off", cam_pos, tgt, ev=1.3); print("off: near %.2f ring %.2f" % region(a))
# settle test: switch on 1e4 and watch convergence
setl(1e4)
for i in range(1, 9):
    a = grab(f"S_on_{i}", cam_pos, tgt, ev=1.3); print(f"1e4 step {i}: near %.2f ring %.2f" % region(a))
for inten in (1e2, 1e3, 3e3, 1e4, 3e4, 1e5):
    setl(inten)
    for i in range(6): a = grab("tmp", cam_pos, tgt, ev=1.3)
    a = grab(f"S_{int(inten)}", cam_pos, tgt, ev=1.3); print(f"I={inten:g}: near %.2f ring %.2f" % region(a))
setl(0.0)
for i in range(8): a = grab("tmp", cam_pos, tgt, ev=1.3)
a = grab("S_off2", cam_pos, tgt, ev=1.3); print("off again: near %.2f ring %.2f" % region(a))
