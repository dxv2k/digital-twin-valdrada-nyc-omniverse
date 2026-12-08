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


res = []
for inten in (1e4, 1e5, 3e5, 1e6, 3e6):
    setl(0.0)
    for i in range(12): grab("tmp", cam_pos, tgt, ev=1.3)
    a0 = grab("T_off", cam_pos, tgt, ev=1.3); n0, r0 = region(a0)
    setl(inten)
    for i in range(14): grab("tmp", cam_pos, tgt, ev=1.3)
    a1 = grab(f"T_{int(inten)}", cam_pos, tgt, ev=1.3); n1, r1 = region(a1)
    print(f"I={inten:g}: near {n0:.1f}->{n1:.1f} ring {r0:.1f}->{r1:.1f}  d_near {n1-n0:+.1f} d_ring {r1-r0:+.1f}")
setl(0.0)
