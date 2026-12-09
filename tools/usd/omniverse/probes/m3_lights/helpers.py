from valdrada_omni import capture as capture_mod
import numpy as np, math
from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux
from spatialtwin.png import write_png
EXP0 = 0.02
def set_ev(ev):
    cs.set("/rtx/post/tonemap/exposureTime", EXP0 * 2 ** ev)
def cam_look(pos, target, fov_y=60.0, w=1280, h=720):
    pos = Gf.Vec3d(*pos); tgt = Gf.Vec3d(*target)
    fwd = (tgt - pos).GetNormalized(); up = Gf.Vec3d(0, 1, 0)
    right = Gf.Cross(fwd, up).GetNormalized(); upv = Gf.Cross(right, fwd).GetNormalized()
    m = Gf.Matrix4d(1.0)
    m.SetRow3(0, right); m.SetRow3(1, upv); m.SetRow3(2, -fwd); m.SetRow3(3, pos)
    cap._ensure_product(w, h)
    aspect = w / h
    tan_x = math.tan(math.radians(fov_y) * 0.5) * aspect
    focal = (capture_mod.H_APERTURE * 0.5) / tan_x
    c = cap.camera
    c.GetFocalLengthAttr().Set(float(focal)); c.GetHorizontalApertureAttr().Set(float(capture_mod.H_APERTURE))
    c.GetVerticalApertureAttr().Set(float(capture_mod.H_APERTURE / aspect))
    c.GetClippingRangeAttr().Set(Gf.Vec2f(0.1, 3000.0))
    cap.xform_attr.Set(m)
def grab(name, pos, target, ev=0.0, fov_y=60.0, w=1280, h=720, steps=1):
    set_ev(ev); cam_look(pos, target, fov_y, w, h)
    for _ in range(steps): cap._step()
    d = np.asarray(cap.annotators["rgb"].get_data())
    if d.shape[:2] != (h, w): cap._step(); d = np.asarray(cap.annotators["rgb"].get_data())
    rgb = np.ascontiguousarray(d[..., :3]).astype(np.uint8)
    np.save(f"/probe/out/{name}.npy", rgb)
    write_png(f"/probe/out/{name}.png", w, h, rgb.tobytes(), channels=3)
    return rgb
def luma(a): 
    a = a[..., :3].astype(np.float32); return 0.2126*a[...,0]+0.7152*a[...,1]+0.0722*a[...,2]
def set_env(name, nv=None):
    e = {"time_of_day": name}
    if nv is not None: e["night"] = nv
    applier.apply(e, source="probe")
