set_env("night"); night.night = 1.0
y0, dep0, a0 = settle_grab("E0", 0.0, 0.0, 0.4, EVN, 40)
P0 = world(dep0)
ys_all = {}
for lg in (300.0, 600.0, 1000.0):
    y1, dep1, a1 = settle_grab(f"E{int(lg)}", lg, 0.0, 0.4, EVN, 30)
    P1 = world(dep1)
    for name, tier, ymax in (("road", (3.38, 3.47), 12.0), ("sidewalk", (3.48, 3.62), 40.0)):
        m = (dep1 < 100) & (P1[...,1] > tier[0]) & (P1[...,1] < tier[1]) & (y0 < ymax)
        ys, xs = np.nonzero(m)
        pts = P1[ys, xs][:, [0, 2]]
        dist = np.sqrt(((pts[:, None, :] - L[None, :, :]) ** 2).sum(-1)).min(1) if False else None
        # chunked distances
        dist = np.empty(len(pts))
        for k in range(0, len(pts), 20000):
            dist[k:k+20000] = np.sqrt(((pts[k:k+20000, None, :] - L[None, :, :]) ** 2).sum(-1)).min(1)
        for rn, rf in ((5, 14), (7, 14)):
            nm = dist < rn; fm = dist > rf
            on_n, off_n = y1[ys, xs][nm].mean(), y0[ys, xs][nm].mean()
            on_f, off_f = (y1[ys, xs][fm].mean(), y0[ys, xs][fm].mean()) if fm.any() else (float('nan'), float('nan'))
            print(f"lamp {lg:g} {name} near<{rn}m n={int(nm.sum())}: on {on_n:.1f} off {off_n:.1f} (x{on_n/max(off_n,1e-3):.2f}) | far>{rf}m n={int(fm.sum())}: on {on_f:.1f} off {off_f:.1f}", flush=True)
