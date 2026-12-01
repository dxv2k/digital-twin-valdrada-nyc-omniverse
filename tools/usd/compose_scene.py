"""Compose out/usd/scene.usda: city (tiles) + trees + street furniture + traffic, camera and lights.

    uv run --no-config --no-project --with usd-core python tools/usd/compose_scene.py
Trees and furniture layers are tile-local, so each is referenced under its tile prim and inherits the tile origin translate.
"""
import json, os, re
from pxr import Usd, UsdGeom, UsdLux, Gf

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'out', 'usd')
ROOT = os.path.abspath(ROOT)
OUT = os.path.join(ROOT, 'scene.usda')

def tile_prim(key):
    tx, tz = key.split('_')
    return f"/World/Tiles/T{tx}_{'n' + tz[1:] if tz.startswith('-') else tz}"

if os.path.exists(OUT):
    os.remove(OUT)
st = Usd.Stage.CreateNew(OUT)
UsdGeom.SetStageUpAxis(st, UsdGeom.Tokens.y); UsdGeom.SetStageMetersPerUnit(st, 1.0)
st.SetTimeCodesPerSecond(20); st.SetFramesPerSecond(20); st.SetStartTimeCode(0); st.SetEndTimeCode(1199)
w = st.DefinePrim('/World', 'Xform'); w.GetReferences().AddReference('./city/city.usda')
st.SetDefaultPrim(w)
s = st.DefinePrim('/Sim', 'Xform'); s.GetReferences().AddReference('./sim/sim.usda')

n = {'trees': 0, 'furn': 0}
for layer, root in (('trees', 'Trees'), ('furn', 'Furniture')):
    d = os.path.join(ROOT, layer)
    for f in sorted(os.listdir(d)):
        m = re.fullmatch(r'(\d+_-?\d+)\.usda', f)
        if not m:
            continue
        p = tile_prim(m.group(1))
        if not st.GetPrimAtPath(p) and not Usd.Stage.Open(os.path.join(ROOT, 'city', 'city.usda')).GetPrimAtPath(p):
            continue
        prim = st.OverridePrim(f'{p}/{root}'); prim.GetReferences().AddReference(f'./{layer}/{f}')
        n[layer] += 1

far = json.load(open(os.path.join(ROOT, 'far', 'far.json')))['tiles']
UsdGeom.Xform.Define(st, '/World/Far')
nf = 0
for key, t in sorted(far.items()):
    if not t.get('triangles'):
        continue
    nm = 'F' + key.replace('-', 'n')
    x = UsdGeom.Xform.Define(st, f'/World/Far/{nm}'); x.AddTranslateOp().Set(Gf.Vec3d(t['origin'][0], 0, t['origin'][1]))
    st.GetPrimAtPath(f'/World/Far/{nm}').GetReferences().AddReference('./far/' + t['file'])
    nf += 1
n['far'] = nf

cam = UsdGeom.Camera.Define(st, '/Cam')
cam.GetClippingRangeAttr().Set(Gf.Vec2f(0.5, 20000)); cam.GetFocalLengthAttr().Set(18)
cam.AddTransformOp().Set(Gf.Matrix4d().SetLookAt(Gf.Vec3d(960, 140, -2780), Gf.Vec3d(1100, 5, -2950), Gf.Vec3d(0, 1, 0)).GetInverse())
l = UsdLux.DistantLight.Define(st, '/Sun'); l.GetIntensityAttr().Set(3.0); l.GetExposureAttr().Set(8.3); l.GetAngleAttr().Set(1.2)
l.AddRotateXYZOp().Set(Gf.Vec3f(-50, 30, 0))
UsdLux.DomeLight.Define(st, '/Sky').GetIntensityAttr().Set(600)   # ignored by Kit RTX; omniverse/load_scene.py makes the real one
st.GetRootLayer().Save()
print('composed', OUT, n)
