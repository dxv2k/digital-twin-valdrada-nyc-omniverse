import importlib
from pxr import UsdLux
n_ = math.radians(-119.1)
fwd = np.array([math.cos(n_), 0.0, -math.sin(n_)])
right = np.cross(fwd, [0,1,0]); right /= np.linalg.norm(right)
pitch = math.radians(-6)
dvec = np.array([fwd[0]*math.cos(pitch), math.sin(pitch), fwd[2]*math.cos(pitch)])
cam = np.array([1028.2021, 8.3711, -2940.0416]); tgt = cam + dvec * 50
class FakePool:
    def __init__(self):
        self.v = {}
        for i, (dd, off) in enumerate(((12.0, 2.2), (20.0, -2.2), (28.0, 1.0))):
            p = cam + fwd * dd + right * off; p[1] = 3.371
            a = math.atan2(fwd[0], fwd[2]); q = (0.0, math.sin(a/2), 0.0, math.cos(a/2))
            self.v[i+1] = {"pos": tuple(p), "quat": q, "visible": True}
    def active_actor_ids(self): return list(self.v)
    def pose_for(self, i): return self.v[i]
pool = FakePool()
night._lamp_pos = np.array([l["pos"] for l in night.lamps], np.float64).reshape(-1, 3)
def measure3(name, dk=None, lg=600.0, bg=2000.0, wg=0.5, iters=22, save=None):
    night_mod.LAMP_GAIN = lg; night_mod.BEAM_GAIN = bg; night_mod.WINDOW_GAIN = wg
    row = env_mod.PRESETS[name]
    set_env(name)
    if dk is not None:
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            UsdLux.DomeLight(stage.GetPrimAtPath("/Env")).GetIntensityAttr().Set(1500.0 * dk)
    EV = 0.0; base = env_mod._base_ev(row["expo"]); meds = []
    for i in range(iters):
        night.update_lights({"pos": tuple(cam)}, pool)
        a = grab("tmp", tuple(cam), tuple(tgt), ev=base + EV, fov_y=59.0)
        m = env_mod.meter_ev(a, ev=EV, key=row["key"], ev_min=row["ev_min"], ev_max=row["ev_max"]); EV = m["ev"]; meds.append(float(np.median(luma(a))))
    a = grab(save or "tmp", tuple(cam), tuple(tgt), ev=base + EV, fov_y=59.0)
    y = luma(a)
    return dict(med=float(np.median(meds[-3:])), mean=float(y.mean()), EV=EV, f180=float((y>=180).mean()), p99=float(np.percentile(y,99)), p05=float(np.percentile(y,5)), f40=float((y>=40).mean()))
def fmt(r): return f"med {r['med']:.1f} mean {r['mean']:.1f} EV {r['EV']:+.2f} f180 {r['f180']:.4f} p99 {r['p99']:.0f} p05 {r['p05']:.1f} f40 {r['f40']:.2f}"
