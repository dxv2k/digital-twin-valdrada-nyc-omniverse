set_env("day")
for i in range(8): grab("tmp", tuple(cam), tuple(tgt), ev=0.0, fov_y=59.0)
for lg, bg, wg, dk in [(300,1000,0.4,0.55),(500,1500,0.4,0.65),(600,1500,0.4,0.65),(500,1500,0.35,0.65),(600,1500,0.35,0.7)]:
    set_env("golden")
    rg = measure3("golden", None, lg, bg, wg)
    rn = measure3("night", None, lg, bg, wg)
    rd = measure3("dusk", dk, lg, bg, wg)
    print(f"lamp {lg} beam {bg} wg {wg} dk {dk}: golden med {rg['med']:.1f} mean {rg['mean']:.1f} | dusk med {rd['med']:.1f} mean {rd['mean']:.1f} EV {rd['EV']:+.2f} | night med {rn['med']:.1f} mean {rn['mean']:.1f} f180 {rn['f180']:.4f} p99 {rn['p99']:.0f} | mean gap d-n {rd['mean']-rn['mean']:+.1f} g-d {rg['mean']-rd['mean']:+.1f}", flush=True)
