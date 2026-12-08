fwdv = dvec
H, W = 720, 1280
jj, ii = np.meshgrid(np.arange(W), np.arange(H))
xx = (jj - W/2) / 640.0; yv = -(ii - H/2) / 640.0
f = fwdv/np.linalg.norm(fwdv); r = np.cross(f,[0,1,0]); r/=np.linalg.norm(r); u = np.cross(r,f)
def world(dep): return cam[None,None,:] + dep[...,None] * (f[None,None,:] + xx[...,None]*r[None,None,:] + yv[...,None]*u[None,None,:])
def settle_grab(name, lg, bg, wg, ev, steps=30):
    night_mod.LAMP_GAIN = lg; night_mod.BEAM_GAIN = bg; night_mod.WINDOW_GAIN = wg
    for i in range(steps):
        night.update_lights({"pos": tuple(cam)}, pool)
        a = grab("tmp", tuple(cam), tuple(tgt), ev=ev, fov_y=59.0)
    a = grab(name, tuple(cam), tuple(tgt), ev=ev, fov_y=59.0)
    dep = np.asarray(cap.annotators["depth"].get_data()).astype(np.float64)
    return luma(a), dep, a
set_env("night")
night.night = 1.0
EVN = env_mod._base_ev(env_mod.PRESETS["night"]["expo"]) + 0.0
y0, dep, a0 = settle_grab("D0", 0.0, 0.0, 0.4, EVN, 40)
P = world(dep)
gy = P[...,1]
hist = np.histogram(gy[(dep<80)&np.isfinite(dep)&(gy<4.5)&(gy>3.0)], bins=np.arange(3.0, 4.5, 0.05))
print("ground height hist", [(round(float(b),2), int(c)) for b,c in zip(hist[1][:-1], hist[0]) if c > 2000])
lamps = night.last_lamp_pick[:64]
L = night._lamp_pos[lamps][:, [0, 2]]
res = {}
for lg in (300.0, 600.0, 1000.0, 1500.0):
    y1, dep1, a1 = settle_grab(f"D{int(lg)}", lg, 0.0, 0.4, EVN, 30)
    P1 = world(dep1)
    # road = asphalt: ground height tier of the road and dark in the lamps-off frame (excludes paint)
    for tier in ((3.30, 3.42),):
        m = (dep1 < 100) & (P1[...,1] > tier[0]) & (P1[...,1] < tier[1]) & (y0 < 12)
        ys, xs = np.nonzero(m)
        pts = P1[ys, xs][:, [0, 2]]
        dist = np.sqrt(((pts[:, None, :] - L[None, :, :]) ** 2).sum(-1)).min(1)
        for rn, rf in ((5, 14), (7, 14)):
            nm = dist < rn; fm = dist > rf
            on_n, off_n = y1[ys, xs][nm].mean(), y0[ys, xs][nm].mean()
            on_f, off_f = y1[ys, xs][fm].mean() if fm.any() else float('nan'), y0[ys, xs][fm].mean() if fm.any() else float('nan')
            print(f"lamp {lg:g} tier {tier} near<{rn}m n={int(nm.sum())}: on {on_n:.1f} off {off_n:.1f} (x{on_n/max(off_n,1e-3):.2f}) | far>{rf}m n={int(fm.sum())}: on {on_f:.1f} off {off_f:.1f}", flush=True)
