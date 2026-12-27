"""True-scale delivery drones, landing pads, charging stations and station furniture as USD, built from code.

    uv run --with usd-core --with numpy python export/props_to_usd.py

Writes out/props/<model>.usda and out/props/models.json. Every file: default prim = the model (Xform), Y up, metres,
origin at the centre of the ground contact (pad_roof: centre of its top surface), forward +Z, left +X,
UsdPreviewSurface materials under <model>/Looks.
Drone rotors are children Rotor0..n (translate + rotateY, custom float spinDegPerS; no time samples).
Repeated parts (blades, charging bays) reference class prims of the same file; not as USD instances: Kit does not draw
those below a model that is referenced at run time.
"""
import argparse
import json
import math
import os
import random
import sys
from contextlib import contextmanager, nullcontext
from functools import lru_cache

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

import drone_to_usd
from drone_to_usd import (annulus, apply, blade, build_materials, build_model, cylinder, fix_orientation,
                          make_material, merge, mesh_prim, rot_x, rot_y, rounded_box, scl, sphere,
                          srgb_to_lin, trans, xf)

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "out", "props")

# name: (sRGB hex, roughness, metallic, extra arguments of make_material)
PALETTE = {
    "white": (0xe9ecef, 0.32, 0.0, {"coat": (0.6, 0.15)}),
    "pale": (0xc4cad1, 0.42, 0.0, {}),
    "grey": (0x8b929a, 0.55, 0.1, {}),
    "graphite": (0x33373d, 0.45, 0.2, {}),
    "black": (0x17191c, 0.6, 0.0, {}),
    "rubber": (0x222427, 0.9, 0.0, {}),
    "blue": (0x1e6eeb, 0.35, 0.0, {"coat": (0.6, 0.12)}),
    "orange": (0xeb7814, 0.38, 0.0, {"coat": (0.5, 0.15)}),
    "metal": (0xa9b0b8, 0.32, 1.0, {}),
    "steel": (0x9ba3ab, 0.45, 0.85, {}),
    "copper": (0xc98a52, 0.3, 1.0, {}),
    "glass": (0x0a1420, 0.05, 0.0, {"coat": (1.0, 0.02)}),
    "solar": (0x142a52, 0.12, 0.2, {"coat": (1.0, 0.05)}),
    "solar2": (0x1a3462, 0.14, 0.2, {"coat": (1.0, 0.05)}),
    "deck0": (0x383c41, 0.95, 0.0, {}),
    "deck1": (0x404449, 0.95, 0.0, {}),
    "deck2": (0x34383d, 0.95, 0.0, {}),
    "deck_base": (0x202225, 0.95, 0.0, {}),
    "kerb": (0x767b80, 0.8, 0.0, {}),
    "paint_white": (0xe4e6e2, 0.7, 0.0, {}),
    "paint_yellow": (0xf2bd12, 0.65, 0.0, {}),
    "paint_black": (0x141516, 0.8, 0.0, {}),
    "paint_orange": (0xeb7814, 0.65, 0.0, {}),
    "panel0": (0xd4d8dc, 0.5, 0.05, {}),
    "panel1": (0xc6ccd2, 0.5, 0.05, {}),
    "concrete": (0x9b9a94, 0.9, 0.0, {}),
    "wood": (0xa9784a, 0.7, 0.0, {}),
    "pallet": (0xb8935f, 0.85, 0.0, {}),
    "card0": (0xb08456, 0.85, 0.0, {}),
    "card1": (0xa4774a, 0.85, 0.0, {}),
    "card2": (0xbd9366, 0.85, 0.0, {}),
    "tape": (0x8a6238, 0.35, 0.0, {}),
    "label": (0xeeeeea, 0.7, 0.0, {}),
}
LIGHTS = {"red": 0xff2a1f, "green": 0x1fff5a, "lamp": 0xfff4e6, "cyan": 0x3fc8ff, "amber": 0xffa012}
# black diffuse: in Kit's RTX a grey translucent veil renders opaque white (see drone_to_usd "disc")
VEILS = {"disc": (0.95, 0.16), "disc_tip": (0.95, 0.34), "glazing": (0.04, 0.2)}


# ------------------------------------------------------------------ geometry not in drone_to_usd
def at(geo, *ms):
    """geo moved by the matrices (first one first); a mirroring matrix also reverses the faces."""
    P, F = geo
    m = xf(*ms)
    if np.linalg.det(m[:3, :3]) < 0:
        F = [tuple(reversed(f)) for f in F]
    return apply(m, P), F


def bx(sx, sy, sz, x=0.0, y=0.0, z=0.0, r=0.0, n=3):
    """Box centred at (x, y, z); rounded edges when r > 0."""
    # drone_to_usd.box pulls its corners in a little; sharp boxes here keep their exact size
    return at(rounded_box(sx, sy, sz, r, n) if r else frustum(sx, sz, sx, sz, -sy / 2, sy / 2), trans(x, y, z))


def slab(sx, y0, y1, sz, x=0.0, z=0.0):
    """Box standing from height y0 to y1."""
    return bx(sx, y1 - y0, sz, x, (y0 + y1) / 2, z)


def rod(p0, p1, r0, r1=None, seg=12):
    """Cylinder from p0 (radius r0) to p1 (radius r1)."""
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    d = p1 - p0
    length = np.linalg.norm(d)
    y = d / length
    x = np.cross(y, (0, 0, 1) if abs(y[2]) < 0.9 else (1, 0, 0))
    x /= np.linalg.norm(x)
    m = np.eye(4)
    m[0, :3], m[1, :3], m[2, :3], m[3, :3] = x, y, np.cross(x, y), (p0 + p1) / 2
    return at(cylinder(r0 if r1 is None else r1, r0, length, seg), m)


def pipe(points, r, seg=10):
    """Bent tube along a polyline that stays in one plane, with closed ends."""
    pts = np.asarray(points, float)
    tan = np.diff(pts, axis=0)
    tan /= np.linalg.norm(tan, axis=1, keepdims=True)
    normal = np.zeros(3)
    for a, b in zip(tan[:-1], tan[1:]):
        normal += np.cross(a, b)
    if np.linalg.norm(normal) < 1e-9:
        normal = np.cross(tan[0], (0, 1, 0) if abs(tan[0][1]) < 0.9 else (1, 0, 0))
    normal /= np.linalg.norm(normal)
    joint = np.vstack([tan[:1], tan[:-1] + tan[1:], tan[-1:]])
    joint /= np.linalg.norm(joint, axis=1, keepdims=True)
    a = np.linspace(0, 2 * math.pi, seg, endpoint=False)[:, None]
    P = np.vstack([p + r * (np.cos(a) * normal + np.sin(a) * np.cross(t, normal)) for p, t in zip(pts, joint)])
    F = []
    for j in range(len(pts) - 1):
        for i in range(seg):
            u, v = j * seg + i, j * seg + (i + 1) % seg
            F.append((u, v, v + seg, u + seg))
    F.append(tuple(range(seg - 1, -1, -1)))
    F.append(tuple(range(len(P) - seg, len(P))))
    return P, F


def prism(poly, y0, y1):
    """Convex polygon in (x, z) pulled up from y0 to y1."""
    n = len(poly)
    P = np.array([(x, y, z) for y in (y0, y1) for x, z in poly], float)
    F = [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)]
    F += [tuple(range(n)), tuple(range(2 * n - 1, n - 1, -1))]
    return fix_orientation(P, F)


def frustum(bx0, bz0, bx1, bz1, y0, y1):
    """Truncated pyramid: rectangle bx0 x bz0 at y0, bx1 x bz1 at y1."""
    P = np.array([(sx * w / 2, y, sz * d / 2) for w, d, y in ((bx0, bz0, y0), (bx1, bz1, y1))
                  for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1))], float)
    F = [(i, (i + 1) % 4, 4 + (i + 1) % 4, 4 + i) for i in range(4)] + [(0, 1, 2, 3), (7, 6, 5, 4)]
    return fix_orientation(P, F)


# ------------------------------------------------------------------ one model = one stage
class Model:
    def __init__(self, out_dir, name, doc):
        self.name, self.path = name, os.path.join(out_dir, name + ".usda")
        if os.path.exists(self.path):
            os.remove(self.path)
        self.st = Usd.Stage.CreateNew(self.path)
        UsdGeom.SetStageUpAxis(self.st, UsdGeom.Tokens.y)
        UsdGeom.SetStageMetersPerUnit(self.st, 1.0)
        self.root = f"/{name}"
        prim = UsdGeom.Xform.Define(self.st, self.root).GetPrim()
        prim.SetDocumentation(f"{doc} (export/props_to_usd.py)")
        self.st.SetDefaultPrim(prim)
        UsdGeom.Scope.Define(self.st, f"{self.root}/Looks")
        self.mats, self.pending = {}, {}

    def mat(self, name):
        if name not in self.mats:
            looks = f"{self.root}/Looks"
            if name in LIGHTS:
                lin = srgb_to_lin(LIGHTS[name])
                m = make_material(self.st, name, lin * 0.05, 0.3, emissive=lin * 5, looks=looks)
            elif name in VEILS:
                rough, opacity = VEILS[name]
                m = make_material(self.st, name, (0, 0, 0), rough, opacity=opacity, looks=looks)
            else:
                hexa, rough, metal, extra = PALETTE[name]
                m = make_material(self.st, name, srgb_to_lin(hexa), rough, metal, looks=looks, **extra)
            self.mats[name] = m
        return self.mats[name]

    def add(self, mat, *geos, smooth=False, parent=None):
        """Queue geometry; everything with the same parent, material and shading becomes one mesh."""
        self.pending.setdefault((parent or self.root, mat, smooth), []).extend(geos)

    def flush(self):
        for (parent, mat, smooth), geos in self.pending.items():
            P, F = merge(geos)
            mesh_prim(self.st, f"{parent}/{mat}{'_s' if smooth else ''}", P, F, self.mat(mat), smooth=smooth)
        self.pending = {}

    def proto(self, name):
        """Class prim (not drawn) that holds a shared part; returns its path."""
        path = f"{self.root}/_{name}"
        self.st.CreateClassPrim(path)
        return path

    def instance(self, path, proto, t=(0, 0, 0), yaw=0.0):
        x = UsdGeom.Xform.Define(self.st, path)
        x.GetPrim().GetReferences().AddInternalReference(proto)
        x.AddTranslateOp().Set(Gf.Vec3d(*[float(v) for v in t]))
        if yaw:
            x.AddRotateYOp().Set(float(yaw))

    def rotor(self, k, pos, spin, protos, yaw):
        """Rotor<k> under the default prim: two instanced blades; spin > 0 turns counter-clockwise seen from above."""
        path = f"{self.root}/Rotor{k}"
        x = UsdGeom.Xform.Define(self.st, path)
        x.AddTranslateOp().Set(Gf.Vec3d(*[float(v) for v in pos]))
        x.AddRotateYOp().Set(float(yaw))
        x.GetPrim().CreateAttribute("spinDegPerS", Sdf.ValueTypeNames.Float, custom=True).Set(float(spin))
        for b in range(2):
            self.instance(f"{path}/Blade{b}", protos[spin > 0], yaw=180.0 * b)

    def blade_protos(self, geo, mat="black"):
        """One blade for each turning direction, leading edge higher."""
        out = {}
        for ccw in (False, True):
            path = self.proto("BladeCCW" if ccw else "BladeCW")
            self.add(mat, at(geo, scl(1, 1, -1)) if ccw else geo, smooth=True, parent=path)
            out[ccw] = path
        return out

    def discs(self, pos, radius):
        """Still motion veil over a rotor; its rim is the swept radius, so the bounds do not depend on the blade angle."""
        x, y, z = pos
        for mat, r_in, dy in (("disc", radius * 0.3, 0.001), ("disc_tip", radius * 0.86, 0.0015)):
            self.add(mat, at(annulus(r_in, radius, 48), trans(x, y + dy, z)))

    def save(self):
        self.flush()
        self.st.GetRootLayer().Save()


# ------------------------------------------------------------------ parcels
def parcel(m, sx, sy, sz, x, y, z, mat="card0", tape="tape"):
    """Cardboard carton standing on height y: body, a tape strip over the top and ends, a white label."""
    m.add(mat, bx(sx, sy, sz, x, y + sy / 2, z, r=min(sx, sy, sz) * 0.035, n=2), smooth=True)
    w = min(0.06, sz * 0.24)
    m.add(tape, slab(sx * 0.995, y + sy - 0.001, y + sy + 0.003, w, x, z))
    for s in (-1, 1):
        m.add(tape, bx(0.004, sy * 0.3, w, x + s * (sx / 2 + 0.001), y + sy * 0.85, z))
    m.add("label", bx(sx * 0.34, sy * 0.3, 0.004, x - sx * 0.2, y + sy * 0.55, z + sz / 2 + 0.001))
    m.add("paint_black", *[bx(sx * f, sy * 0.025, 0.005, x - sx * (0.34 - f / 2), y + sy * h, z + sz / 2 + 0.0015)
                           for f, h in ((0.26, 0.62), (0.18, 0.56), (0.22, 0.47))])


# ------------------------------------------------------------------ small drone
SMALL_SPAN = 0.95
# motors and blade tip of drone_to_usd.build_model, in its own units
MX, MZ, MOTOR_Y, TIP = 0.245, 0.22, 0.018, 0.012 + 0.13


@contextmanager
def coarse():
    """Make build_model's primitives with about a third of the segments, for the parked (low triangle) drone."""
    keep = {n: getattr(drone_to_usd, n) for n in ("cylinder", "sphere", "rounded_box")}
    drone_to_usd.cylinder = lambda rt, rb, h, seg=20, caps=True: keep["cylinder"](rt, rb, h, max(6, seg // 3), caps)
    drone_to_usd.sphere = lambda r=1.0, nu=20, nv=10, hemisphere=False: keep["sphere"](
        r, max(8, nu // 2), max(4, nv // 2), hemisphere)
    drone_to_usd.rounded_box = lambda sx, sy, sz, r, n=4: keep["rounded_box"](sx, sy, sz, r, min(n, 2))
    try:
        yield
    finally:
        for name, f in keep.items():
            setattr(drone_to_usd, name, f)


@lru_cache(None)
def client_drone(low=False):
    """build_model's static meshes as (prim name, material name, points, faces, smooth)."""
    st = Usd.Stage.CreateInMemory()
    with coarse() if low else nullcontext():
        build_model(st, build_materials(st))
    out = []
    for p in st.Traverse():
        name = p.GetName()
        if not p.IsA(UsdGeom.Mesh) or p.GetParent().GetName().startswith("Prop") or name.startswith(("Disc", "Leg", "Foot")):
            continue
        mesh = UsdGeom.Mesh(p)
        idx = iter(mesh.GetFaceVertexIndicesAttr().Get())
        F = [tuple(next(idx) for _ in range(n)) for n in mesh.GetFaceVertexCountsAttr().Get()]
        mat = UsdShade.MaterialBindingAPI(p).GetDirectBinding().GetMaterialPath().name
        out.append((name, mat, np.array(mesh.GetPointsAttr().Get(), float), F, mesh.GetNormalsAttr().HasAuthoredValue()))
    return out


def drone_small(m, with_parcel, parked=False):
    """parked: the same shape in at most 4k triangles, blades at rest as plain geometry (no Rotor prims, no veils)."""
    seg = 6 if parked else 14
    ball = (8, 4) if parked else (12, 8)
    n_ring = 20 if parked else 48
    s = SMALL_SPAN / (2 * (MX + TIP))
    y0 = 0.30                                     # fuselage centre above the ground: the carried parcel clears it
    place = xf(scl(s), rot_y(math.pi), trans(0, y0, 0))   # client forward is -Z
    look = {"Fuselage": "pale", "Shell": "white", "Pack": "blue", "PackGrip": "white", "CamBody": "white",
            "NavRed": "red", "NavGreen": "green", "NavTail": "lamp", "NoseWindow": "glass", "LensGlass": "glass"}
    by_mat = {"carbon": "blue", "dark": "graphite", "metal": "blue", "glass": "glass"}
    for name, mat, P, F, smooth in client_drone(parked):
        m.add(look.get(name, by_mat.get(mat, "graphite")), at((P, F), place), smooth=smooth)

    # blue waist stripe round the shell and a white collar on each arm end
    a = np.linspace(0, 2 * math.pi, n_ring, endpoint=False)
    ring = np.vstack([np.c_[0.1105 * r * np.cos(a), np.full(n_ring, h), 0.1815 * r * np.sin(a) - 0.012]
                      for r, h in ((1.0, 0.022), (0.975, 0.033))])
    m.add("blue", at((ring, [(i, n_ring + i, n_ring + (i + 1) % n_ring, (i + 1) % n_ring) for i in range(n_ring)]),
                     place), smooth=True)
    for sx in (-1, 1):
        for sz in (-1, 1):
            p0, p1 = np.array((sx * 0.07, MOTOR_Y - 0.004, sz * 0.1)), np.array((sx * MX, MOTOR_Y - 0.004, sz * MZ))
            m.add("white", at(rod(p0 + (p1 - p0) * 0.62, p0 + (p1 - p0) * 0.72, 0.0135, seg=seg), place), smooth=True)
            # legs under the motors, a little splayed, down to rubber feet; a skid rail joins front and rear
            top = apply(place, np.array([(sx * MX, MOTOR_Y - 0.004, sz * MZ)]))[0]
            foot = np.array((top[0] * 1.1, 0.017, top[2] * 1.1))
            knee = foot + (top - foot) * 0.55
            m.add("graphite", rod(foot, knee, 0.009, 0.0095, seg), smooth=True)
            m.add("white", rod(knee, top, 0.0125, 0.0135, seg), smooth=True)
            m.add("rubber", at(sphere(0.017, *ball), trans(*foot)), smooth=True)
            if sz > 0:
                m.add("graphite", rod(foot, foot * (1, 1, -1), 0.009, seg=seg), smooth=True)

    # parcel clamp: a plate under the belly and two pairs of padded jaws, 0.30 apart inside
    belly = y0 - 0.04 * s
    m.add("graphite", slab(0.326, belly - 0.011, belly + 0.002, 0.17))
    for sx in (-1, 1):
        for sz in (-1, 1):
            m.add("graphite", slab(0.008, belly - 0.085, belly - 0.008, 0.026, sx * 0.158, sz * 0.062))
            m.add("blue", slab(0.006, belly - 0.085, belly - 0.055, 0.032, sx * 0.153, sz * 0.062))
    if with_parcel:
        parcel(m, 0.30, 0.18, 0.22, 0.0, belly - 0.011 - 0.183, 0.0)

    blade_geo = at(blade(nx=4 if parked else 10), scl(s))
    protos = None if parked else m.blade_protos(blade_geo)
    k = 0
    for sz in (1, -1):
        for sx in (1, -1):
            pos = (sx * MX * s, y0 + (MOTOR_Y + 0.052) * s, sz * MZ * s)
            yaw = 35.0 * sx * sz
            if parked:
                geo = blade_geo if sx * sz < 0 else at(blade_geo, scl(1, 1, -1))
                m.add("black", *[at(geo, rot_y(math.radians(yaw + 180 * b)), trans(*pos)) for b in range(2)], smooth=True)
            else:
                m.rotor(k, pos, 1560.0 * sx * sz, protos, yaw=yaw)
                m.discs(pos, TIP * s)
            k += 1
    return {"rotors": 0 if parked else k, "parcel": [0.30, 0.18, 0.22] if with_parcel else None}


# ------------------------------------------------------------------ cargo drone (coaxial X8)
ARM, ROTOR_R = 0.90, 0.50            # motor offset in x and z, blade tip radius: 2 * (0.9 + 0.5) = 2.8 m
ARM_Y = 1.10
POD_HALF = 0.80


def pod_point(z, th, off=0.0):
    """Point on the cargo pod skin at station z, angle th round the section (0 = left side, pi/2 = top)."""
    u = max(-1.0, min(1.0, z / POD_HALF))
    k = 3.2 if u > 0 else 2.4                                        # blunt nose, longer tail
    fill = max(0.0, 1 - abs(u) ** k) ** (1 / k)
    tail = max(0.0, -u) ** 2
    top = 1.05 - 0.10 * u ** 4 - 0.04 * tail
    bottom = 0.25 + 0.06 * u ** 4 + 0.22 * tail
    cy, hh = (top + bottom) / 2, (top - bottom) / 2 * (0.12 + 0.88 * fill)
    hw = 0.35 * (0.05 + 0.95 * fill)
    c, s = math.cos(th), math.sin(th)
    x = math.copysign(abs(c) ** 0.55, c) * (hw + off)
    y = cy + math.copysign(abs(s) ** 0.55, s) * (hh + off)
    return (x, y, z)


def pod_patch(z0, z1, th0, th1, off=0.0, nz=8, nt=6):
    """Piece of the pod skin, lifted by off; used for the shell itself and for paint, seams and windows."""
    zs = np.linspace(z0, z1, nz + 1)
    ts = np.linspace(th0, th1, nt + 1)
    P = np.array([pod_point(z, t, off) for z in zs for t in ts])
    F = [(j * (nt + 1) + i, j * (nt + 1) + i + 1, (j + 1) * (nt + 1) + i + 1, (j + 1) * (nt + 1) + i)
         for j in range(nz) for i in range(nt)]
    return P, F


def drone_cargo(m):
    tau, deg = 2 * math.pi, math.radians
    # shell, closed at nose and tail; stations are packed towards the ends where it curves most
    zs = POD_HALF * np.sin(np.linspace(-math.pi / 2, math.pi / 2, 37))
    n = 48
    P = np.array([pod_point(z, tau * i / n) for z in zs for i in range(n)])
    F = [(j * n + i, j * n + (i + 1) % n, (j + 1) * n + (i + 1) % n, (j + 1) * n + i)
         for j in range(len(zs) - 1) for i in range(n)]
    F += [tuple(range(n - 1, -1, -1)), tuple(range(len(P) - n, len(P)))]
    m.add("white", (P, F), smooth=True)

    for side in (0, 180):                       # both flanks (angles mirrored about the top)
        ang = lambda a: deg(a if side == 0 else 180 - a)
        band = lambda mat, z0, z1, a0, a1, off=0.004, nz=14: m.add(
            mat, pod_patch(z0, z1, *((ang(a0), ang(a1)) if side == 0 else (ang(a1), ang(a0))), off, nz, 4), smooth=True)
        band("orange", -0.70, 0.60, -14, 6, nz=20)            # main stripe
        band("graphite", -0.62, 0.52, -26, -18, nz=20)        # thin under-stripe
        band("glass", 0.40, 0.60, 14, 40)                      # side windows
        band("pale", -0.45, 0.20, -62, -32)                    # cargo door
        for z in (-0.452, 0.20):
            band("graphite", z, z + 0.008, -66, 22, 0.006, 1)
        band("graphite", -0.45, 0.20, -30, -28.5, 0.006)
        band("metal", -0.06, 0.04, -38, -34, 0.008, 2)         # latch
    for z in (-0.56, 0.32):                                    # panel joints right round the pod
        m.add("grey", pod_patch(z, z + 0.007, 0.0, tau, 0.003, 1, 48), smooth=True)
    m.add("orange", pod_patch(0.655, 0.70, 0.0, tau, 0.004, 2, 48), smooth=True)      # nose band
    m.add("glass", pod_patch(0.715, 0.785, deg(25), deg(155), 0.005, 6, 20), smooth=True)  # nose sensor window
    m.add("graphite", pod_patch(-0.79, -0.72, 0.0, tau, 0.004, 4, 48), smooth=True)   # tail cap
    m.add("red", bx(0.09, 0.022, 0.02, 0, 0.75, -0.799, r=0.008), smooth=True)
    # lidar puck and two camera eyes under the nose
    m.add("graphite", rod((0, 0.33, 0.55), (0, 0.22, 0.55), 0.075), smooth=True)
    m.add("glass", rod((0, 0.265, 0.55), (0, 0.232, 0.55), 0.078, seg=24), smooth=True)
    for x in (-0.11, 0.11):
        m.add("graphite", at(sphere(0.042, 16, 10), trans(x, 0.33, 0.66)), smooth=True)
        m.add("glass", at(sphere(0.022, 12, 8), trans(x, 0.318, 0.695)), smooth=True)

    # top deck with avionics hatch, two satellite antennas and cooling slots
    m.add("graphite", bx(0.50, 0.09, 0.86, 0, 1.075, 0.0, r=0.035), smooth=True)
    m.add("white", bx(0.34, 0.07, 0.50, 0, 1.14, 0.02, r=0.033), smooth=True)
    m.add("orange", bx(0.07, 0.008, 0.40, 0, 1.176, 0.02))
    for z in (-0.36, -0.32, -0.28):
        m.add("black", bx(0.28, 0.006, 0.018, 0, 1.121, z))
    for x in (-0.14, 0.14):
        m.add("graphite", rod((x, 1.11, 0.36), (x, 1.24, 0.36), 0.012), smooth=True)
        m.add("white", at(sphere(0.05, 16, 8, hemisphere=True), scl(1, 0.6, 1), trans(x, 1.235, 0.36)), smooth=True)

    rotors = []
    for sz in (1, -1):
        for sx in (1, -1):
            end = np.array((sx * ARM, ARM_Y, sz * ARM))
            root = np.array((sx * 0.20, ARM_Y - 0.03, sz * 0.33))
            step = end - root
            m.add("graphite", rod(root, end, 0.045, 0.036, 16), smooth=True)
            m.add("orange", rod(root + step * 0.62, root + step * 0.70, 0.045, seg=16), smooth=True)
            m.add("metal", rod(root + step * 0.06, root + step * 0.16, 0.058, seg=16), smooth=True)
            x, z = end[0], end[2]
            m.add("white", bx(0.17, 0.11, 0.17, x, ARM_Y, z, r=0.05), smooth=True)          # motor pod
            for up, spin in ((1, 1), (-1, -1)):                                            # coaxial pair
                y = lambda d: ARM_Y + up * d
                m.add("graphite", rod((x, y(0.045), z), (x, y(0.125), z), 0.072, seg=24), smooth=True)
                m.add("metal", rod((x, y(0.078), z), (x, y(0.092), z), 0.075, seg=24), smooth=True)
                m.add("orange", rod((x, y(0.125), z), (x, y(0.150), z), 0.050, 0.038, 20), smooth=True)
                m.add("black", rod((x, y(0.148), z), (x, y(0.180), z), 0.022), smooth=True)
                rotors.append(((x, y(0.162), z), 1320.0 * spin * sx * sz))
            lamp = "lamp" if sz < 0 else ("red" if sx > 0 else "green")
            m.add(lamp, at(sphere(0.026, 14, 8), trans(x + sx * 0.088, ARM_Y, z + sz * 0.04)), smooth=True)

    # skid gear: two bent tubes with upturned ends, four struts and two cross braces
    for sx in (-1, 1):
        x = sx * 0.54
        m.add("graphite", pipe([(x, 0.13, -0.80), (x, 0.06, -0.74), (x, 0.028, -0.64), (x, 0.028, 0.64),
                                (x, 0.06, 0.74), (x, 0.13, 0.80)], 0.028, 12), smooth=True)
        for z in (-0.42, 0.42):
            m.add("metal", rod((x, 0.035, z), (sx * 0.27, 0.42, z * 0.82), 0.026, 0.032), smooth=True)
            m.add("orange", bx(0.075, 0.075, 0.10, sx * 0.28, 0.41, z * 0.82, r=0.025), smooth=True)
            m.add("rubber", slab(0.07, 0.0, 0.035, 0.12, x, z), smooth=True)
    for z in (-0.33, 0.33):
        m.add("graphite", rod((-0.42, 0.19, z), (0.42, 0.19, z), 0.014), smooth=True)

    protos = m.blade_protos(at(blade(length=ROTOR_R - 0.012, root=0.085, tip=0.045, th=0.011, nx=14)))
    for k, (pos, spin) in enumerate(rotors):
        m.rotor(k, pos, spin, protos, yaw=(40.0 if k % 2 == 0 else 115.0) * (1 if pos[0] * pos[2] > 0 else -1))
        m.discs(pos, ROTOR_R)
    return {"rotors": len(rotors)}


# ------------------------------------------------------------------ landing pads
PAD_H, DECK_Y = 0.15, 0.140
MARK_Y = DECK_Y + 0.004


def pad(m, size, ring_orange):
    half, bevel = size / 2, 0.07
    band = 0.25 if size < 8 else 0.45
    rng = random.Random(int(size))
    m.add("kerb", frustum(size, size, size, size, 0.0, 0.07), frustum(size, size, size - 2 * bevel, size - 2 * bevel, 0.07, 0.134))
    top = half - bevel
    m.add("deck_base", slab(2 * top, 0.133, 0.135, 2 * top))
    n = 6 if size < 8 else 10
    step = 2 * top / n
    for i in range(n):
        for j in range(n):
            m.add(f"deck{rng.randrange(3)}",
                  slab(step - 0.012, 0.134, DECK_Y, step - 0.012, -top + step * (i + 0.5), -top + step * (j + 0.5)))
    # yellow and black slanted edge blocks between the corner squares, all four sides
    inner = top - band
    count = int(round(2 * inner / (band * 1.1))) | 1
    w = 2 * inner / count
    for i in range(count):
        a, b = -inner + i * w, -inner + (i + 1) * w
        skew = band * 0.6
        poly = [(a, inner), (b, inner), (min(b + skew, inner), top), (min(a + skew, inner) if i else a, top)]
        for q in range(4):
            turned = at(prism(poly, DECK_Y, MARK_Y), rot_y(q * math.pi / 2))
            m.add("paint_yellow" if i % 2 == 0 else "paint_black", turned)
    for sx in (-1, 1):
        for sz in (-1, 1):
            x, z = sx * (top - band / 2), sz * (top - band / 2)
            m.add("paint_black", slab(band, DECK_Y, MARK_Y, band, x, z))
            r = band * 0.3
            m.add("metal", rod((x, DECK_Y, z), (x, 0.147, z), r, seg=24), smooth=True)
            m.add("lamp" if sz > 0 else "green",
                  at(sphere(r * 0.66, 20, 6, hemisphere=True), scl(1, 0.006 / (r * 0.66), 1), trans(x, 0.144, z)),
                  smooth=True)
    k = size / 6.0
    m.add("paint_white", at(annulus(1.78 * k, 2.00 * k, 96), trans(0, MARK_Y, 0)))
    for x in (-0.48 * k, 0.48 * k):
        m.add("paint_white", slab(0.24 * k, DECK_Y, MARK_Y, 1.60 * k, x, 0))
    m.add("paint_white", slab(0.72 * k, DECK_Y, MARK_Y, 0.24 * k))
    # heading tick in front of the H
    m.add("paint_white", prism([(-0.16 * k, 2.10 * k), (0.16 * k, 2.10 * k), (0.0, 2.36 * k)], DECK_Y, MARK_Y))
    if ring_orange:
        m.add("paint_orange", at(annulus(2.20 * k, 2.42 * k, 128), trans(0, MARK_Y, 0)))
    # low cable cover from the two rear lights to a junction lid
    z = -(top - band - 0.09)
    reach = top - band / 2
    m.add("graphite", prism([(-reach + 0.2, z - 0.05), (reach - 0.2, z - 0.05), (reach - 0.2, z + 0.05),
                             (-reach + 0.2, z + 0.05)], DECK_Y, 0.147))
    for sx in (-1, 1):
        m.add("graphite", rod((sx * (reach - 0.22), 0.143, z), (sx * reach, 0.143, -reach), 0.004, seg=8), smooth=True)
    m.add("steel", slab(0.30, DECK_Y, 0.148, 0.18, 0, z))
    return {"surface_height": DECK_Y}


# ------------------------------------------------------------------ charging stations
TABLE_Y, CANOPY_H = 0.45, 2.8


def bay(m, path, table, post_h):
    """One charging table with its post on the -Z side (the spine side). Contact strip tops are at TABLE_Y."""
    h = table / 2
    k = table / 1.2                                          # 1 for the small bay
    wide = 1 + (k - 1) * 0.6
    top = TABLE_Y - 0.004
    add = lambda mat, *g, **kw: m.add(mat, *g, parent=path, **kw)
    add("concrete", bx(0.55 * k, 0.03, 0.55 * k, 0, 0.015, 0, r=0.012), smooth=True)
    add("graphite", bx(0.16 * wide, top - 0.09, 0.16 * wide, 0, (top - 0.09) / 2 + 0.02, 0, r=0.02), smooth=True)
    add("graphite", slab(table * 0.75, top - 0.085, top - 0.05, 0.09 * wide))
    add("graphite", slab(0.09 * wide, top - 0.085, top - 0.05, table * 0.75))
    add("white", bx(table, 0.052, table, 0, top - 0.026, 0, r=0.022), smooth=True)
    for sx, sz, lx, lz in ((0, 1, table * 0.9, 0.012), (0, -1, table * 0.9, 0.012),
                           (1, 0, 0.012, table * 0.9), (-1, 0, 0.012, table * 0.9)):
        add("blue", bx(lx, 0.022, lz, sx * (h - 0.006), top - 0.026, sz * (h - 0.006)))
    add("rubber", slab(table * 0.78, top - 0.002, top + 0.002, table * 0.78))
    for x in (-0.17 * k, 0.17 * k):                          # contact strips
        add("copper", slab(0.07 * k, top + 0.001, TABLE_Y, table * 0.6, x, 0))
    for sx in (-1, 1):                                       # corner marks for alignment
        for sz in (-1, 1):
            cx, cz, ln, w = sx * h * 0.87, sz * h * 0.87, 0.13 * k, 0.022 * k
            add("paint_white", slab(ln, top - 0.002, top + 0.003, w, cx - sx * ln / 2, cz),
                slab(w, top - 0.002, top + 0.003, ln - w, cx, cz - sz * (ln + w) / 2))
    # charger post outside the inner table edge, green status light on its head, cable to the spine
    pz = -(h + 0.055 * wide)
    add("concrete", bx(0.17 * wide, 0.03, 0.14 * wide, 0, 0.015, pz, r=0.01), smooth=True)
    add("graphite", bx(0.085 * wide, post_h - 0.05, 0.06 * wide, 0, (post_h - 0.05) / 2 + 0.02, pz, r=0.022 * wide),
        smooth=True)
    add("white", bx(0.12 * wide, 0.20 * wide, 0.09 * wide, 0, post_h - 0.08 * wide, pz, r=0.028), smooth=True)
    add("green", bx(0.10 * wide, 0.025 * wide, 0.096 * wide, 0, post_h - 0.03 * wide, pz, r=0.01), smooth=True)
    add("glass", bx(0.07 * wide, 0.05 * wide, 0.006, 0, post_h - 0.11 * wide, pz + 0.045 * wide))
    add("black", pipe([(0, TABLE_Y - 0.11, pz + 0.02), (0, TABLE_Y - 0.14, pz + 0.10 * wide),
                       (0, TABLE_Y - 0.11, -0.07 * wide)], 0.011 * wide, 8), smooth=True)


def cabinet(m, x, z0, sx, sy, sz):
    """Power cabinet on a plinth, two doors on both long faces with handles, vents and a status light."""
    m.add("concrete", slab(sx + 0.04, 0.0, 0.08, sz + 0.04, x, z0))
    m.add("pale", bx(sx, sy - 0.12, sz, x, 0.08 + (sy - 0.12) / 2, z0, r=0.025), smooth=True)
    m.add("graphite", bx(sx + 0.04, 0.045, sz + 0.04, x, sy - 0.022, z0, r=0.015), smooth=True)
    for side in (-1, 1):
        z = z0 + side * (sz / 2 + 0.001)
        m.add("graphite", bx(0.008, sy - 0.28, 0.004, x, sy / 2, z))
        for dx in (-sx / 4, sx / 4):
            m.add("graphite", *[bx(sx * 0.3, 0.012, 0.005, x + dx, 0.22 + 0.04 * i, z) for i in range(5)])
        for dx in (-0.045, 0.045):
            m.add("metal", bx(0.018, 0.13, 0.022, x + dx, sy * 0.6, z + side * 0.008))
        m.add("cyan", bx(sx * 0.2, 0.025, 0.006, x + sx * 0.25, sy - 0.14, z))
        m.add("blue", bx(sx * 0.98, 0.05, 0.006, x, sy - 0.24, z))


def solar_canopy(m, length, z0, depth, posts, post_r):
    """Narrow tilted solar roof over the spine at z0; the highest point is CANOPY_H."""
    tilt = math.radians(7)
    d = depth / 2
    yc = CANOPY_H - d * math.sin(tilt) - 0.025 * math.cos(tilt)
    lean = xf(rot_x(tilt), trans(0, yc, z0))
    count = max(1, round(length / 1.1))
    w = length / count
    for i in range(count):
        x = -length / 2 + w * (i + 0.5)
        m.add("steel", at(bx(w - 0.015, 0.035, depth - 0.012, x, -0.0015, 0), lean))
        cw, cd = (w - 0.09) / 4, (depth - 0.09) / 6
        m.add("solar" if i % 3 else "solar2", at((
            np.array([(x - w / 2 + 0.045 + cw * a + e, 0.019, -d + 0.045 + cd * b + f)
                      for a in range(4) for b in range(6)
                      for e, f in ((0.004, 0.004), (0.004, cd - 0.004), (cw - 0.004, cd - 0.004), (cw - 0.004, 0.004))]),
            [tuple(range(c * 4, c * 4 + 4)) for c in range(24)]), lean))
    for z in (-d * 0.72, d * 0.72):                                  # long rails
        m.add("graphite", at(bx(length - 0.02, 0.07, 0.06, 0, -0.054, z), lean))
    m.add("white", at(bx(length, 0.05, 0.012, 0, 0.0, d - 0.006), lean))   # eaves trim front and back
    m.add("white", at(bx(length, 0.05, 0.012, 0, 0.0, -d + 0.006), lean))
    m.add("graphite", slab(length - 0.1, yc - 0.17, yc - 0.09, 0.10, 0, z0))
    for x in posts:
        m.add("concrete", rod((x, 0.0, z0), (x, 0.12, z0), post_r * 2.2, post_r * 1.9, 20), smooth=True)
        m.add("steel", rod((x, 0.1, z0), (x, yc - 0.12, z0), post_r, post_r * 0.85, 16), smooth=True)
        m.add("graphite", at(bx(0.08, 0.09, depth * 0.82, x, -0.12, 0), lean))
        for s in (-1, 1):
            foot, head = (x, yc - 0.55, z0), apply(lean, np.array([(x, -0.14, s * d * 0.6)]))[0]
            m.add("steel", rod(foot, head, post_r * 0.35, seg=10), smooth=True)
        m.add("lamp", bx(0.3, 0.02, 0.07, x + (0.35 if x < 0 else -0.35), yc - 0.18, z0))


def charger(m, n, table, pitch, rows, post_h, length, spine_z, canopy_z, canopy, post_r, posts, cabinets, cab):
    """rows: z of each row of n bays, -Z row first. A bay's charger post faces the spine at spine_z."""
    path = m.proto("Bay")
    bay(m, path, table, post_h)
    xs = [(i - (n - 1) / 2) * pitch for i in range(n)]
    bays = []
    for r, z in enumerate(rows):                              # each row from -X to +X
        for i, x in enumerate(xs):
            m.instance(f"{m.root}/Bay{r * n + i:02d}", path, (x, 0, z), 0.0 if z > spine_z else 180.0)
            bays.append([round(x, 3), TABLE_Y, z])
    # cable spine: a ribbed floor duct with orange edge lines
    m.add("graphite", at(frustum(length - 0.3, 0.40, length - 0.3, 0.28, 0.0, 0.10), trans(0, 0, spine_z)))
    for z in (-0.11, 0.11):
        m.add("paint_orange", slab(length - 0.3, 0.099, 0.104, 0.025, 0, spine_z + z))
    m.add("steel", *[slab(0.025, 0.099, 0.108, 0.18, x, spine_z)
                     for x in np.arange(-length / 2 + 0.5, length / 2 - 0.4, 0.8)])
    for x in cabinets:
        cabinet(m, x, spine_z, *cab)
    solar_canopy(m, length, canopy_z, canopy, posts, post_r)
    return {"table_height": TABLE_Y, "table_size": table, "bays": bays}


def charger_small(m):
    """Two rows of 8 bays, the spine between them; 13 x 5 m."""
    half = 6.35
    posts = [-half, -half / 2, 0.0, half / 2, half]
    return charger(m, 8, 1.2, 1.6, (-1.9, 1.9), 1.0, 13.0, 0.0, 0.0, 1.6, 0.055, posts,
                   [(a + b) / 2 for a, b in zip(posts[:-1], posts[1:])], (0.75, 1.35, 0.45))


def charger_big(m):
    """One row of 7 bays with the spine, cabinets and a narrow canopy along the -Z side; 26.6 x 3.6 m."""
    # posts and cabinets stand in the 0.6 m gaps between the tables and at both ends, clear of rotors and tables
    return charger(m, 7, 3.2, 3.8, (0.2,), 1.25, 26.6, -1.59, -1.499, 0.6, 0.09,
                   [-13.1, -5.7, 5.7, 13.1], [-9.5, -1.9, 1.9, 9.5], (0.5, 1.55, 0.36))


def pad_roof(m):
    """Landing table for house roofs. Origin at the centre of the top surface; legs reach 3.2 m down, so that they
    end in the roof where it is lower than the landing height."""
    size, half, drop = 2.6, 1.3, 3.2
    mark = 0.004
    m.add("deck_base", slab(size - 0.02, -0.06, -0.012, size - 0.02))
    step = (size - 0.06) / 3
    for i in range(3):
        for j in range(3):
            m.add(f"deck{(i + 2 * j) % 3}", slab(step - 0.008, -0.012, 0.0, step - 0.008, step * (i - 1), step * (j - 1)))
    for s in (-1, 1):                                            # thin raised rim
        m.add("paint_yellow", slab(size, -0.012, 0.022, 0.03, 0, s * (half - 0.015)),
              slab(0.03, -0.012, 0.022, size - 0.06, s * (half - 0.015), 0))
        m.add("steel", slab(size, -0.07, -0.012, 0.025, 0, s * (half - 0.0125)),
              slab(0.025, -0.07, -0.012, size - 0.05, s * (half - 0.0125), 0))
    m.add("paint_white", at(annulus(0.90, 1.02, 80), trans(0, mark, 0)))
    for x in (-0.27, 0.27):
        m.add("paint_white", slab(0.13, 0.0, mark, 0.88, x, 0))
    m.add("paint_white", slab(0.41, 0.0, mark, 0.13))
    leg = half - 0.16
    for sx in (-1, 1):
        for sz in (-1, 1):
            x, z = sx * leg, sz * leg
            m.add("steel", slab(0.07, -drop + 0.012, -0.055, 0.07, x, z))
            m.add("graphite", slab(0.20, -drop, -drop + 0.012, 0.20, x, z))
            m.add("metal", *[rod((x + dx, -drop + 0.012, z + dz), (x + dx, -drop + 0.028, z + dz), 0.012, seg=8)
                             for dx in (-0.065, 0.065) for dz in (-0.065, 0.065)], smooth=True)
    for s in (-1, 1):                                            # top frame and cross bracing on all four sides
        m.add("graphite", slab(2 * leg, -0.11, -0.06, 0.05, 0, s * leg), slab(0.05, -0.11, -0.06, 2 * leg, s * leg, 0))
        for a, b in ((-leg, leg), (leg, -leg)):
            m.add("steel", rod((a, -drop + 0.15, s * leg), (b, -0.12, s * leg), 0.012, seg=8),
                  rod((s * leg, -drop + 0.15, a), (s * leg, -0.12, b), 0.012, seg=8), smooth=True)
    return {"surface_height": 0.0}


# ------------------------------------------------------------------ self-driving carts
def cart(m, length, width, deck, wheel_r):
    """Flat cart that carries a drone on its deck (top of the contact strips at `deck`), forward +Z."""
    hx, hz = width / 2, length / 2
    tyre = wheel_r * 0.75
    body_w = width - 2 * tyre - 0.03
    under = 2 * wheel_r                                          # the deck plate starts above the wheels
    m.add("white", bx(body_w, under - wheel_r * 0.55 + 0.01, length - 0.06, 0, (under + wheel_r * 0.55) / 2 + 0.005, 0,
                      r=wheel_r * 0.3), smooth=True)
    m.add("white", bx(width, deck - 0.004 - under, length, 0, (deck - 0.004 + under) / 2, 0,
                      r=(deck - 0.004 - under) * 0.32), smooth=True)
    m.add("rubber", slab(width - 0.10, deck - 0.006, deck - 0.002, length - 0.14))
    for x in (-0.17 * width, 0.17 * width):                      # charging contacts
        m.add("copper", slab(0.06 * width, deck - 0.003, deck, length * 0.6, x, 0))
    for sx in (-1, 1):
        for sz in (-1, 1):                                       # corner marks on the deck
            cx, cz = sx * (hx - 0.09), sz * (hz - 0.11)
            m.add("paint_orange", slab(0.12, deck - 0.003, deck - 0.001, 0.025, cx - sx * 0.06, cz),
                  slab(0.025, deck - 0.003, deck - 0.001, 0.095, cx, cz - sz * 0.06))
            x, z = sx * (hx - tyre / 2), sz * (hz - wheel_r - 0.03)
            wheel = lambda r, w, off=0.0: rod((x + sx * off - w / 2, wheel_r, z), (x + sx * off + w / 2, wheel_r, z), r, seg=28)
            m.add("rubber", wheel(wheel_r, tyre), smooth=True)
            m.add("metal", wheel(wheel_r * 0.58, 0.008, tyre / 2 - 0.004), smooth=True)
            m.add("blue", wheel(wheel_r * 0.24, 0.010, tyre / 2 - 0.005), smooth=True)
        m.add("blue", bx(0.006, wheel_r * 0.22, length - 4 * wheel_r - 0.16, sx * (body_w / 2 + 0.002), under * 0.8, 0))
    # nose: sensor window, headlights and a lidar puck under the chin; tail lamps
    face = hz - 0.03
    m.add("glass", bx(body_w * 0.62, wheel_r * 0.6, 0.012, 0, under * 0.74, face + 0.002, r=0.005), smooth=True)
    for sx in (-1, 1):
        m.add("lamp", bx(body_w * 0.11, wheel_r * 0.18, 0.012, sx * body_w * 0.39, under * 0.82, face + 0.003))
        m.add("red", bx(body_w * 0.14, wheel_r * 0.18, 0.012, sx * body_w * 0.34, under * 0.82, -face - 0.003))
    m.add("graphite", bx(body_w * 0.7, wheel_r * 0.28, 0.016, 0, under * 0.42, face, r=0.006), smooth=True)
    # amber beacon on the front edge, low enough to stay under the parked drone's rotors
    z, r = hz - 0.035, 0.022 + 0.01 * (width > 1)
    top = deck + 0.11 + 0.08 * (width > 1)
    m.add("graphite", rod((0, deck - 0.02, z), (0, top - 1.6 * r, z), r * 0.55), smooth=True)
    m.add("graphite", rod((0, top - 1.7 * r, z), (0, top - 1.3 * r, z), r * 1.15, seg=20), smooth=True)
    m.add("amber", rod((0, top - 1.3 * r, z), (0, top - 0.5 * r, z), r, seg=20),
          at(sphere(r, 20, 6, hemisphere=True), scl(1, 0.5, 1), trans(0, top - 0.5 * r, z)), smooth=True)
    return {"deck_height": deck}


# ------------------------------------------------------------------ parking rack for small drones
RACK_COLS, RACK_PITCH, RACK_SHELVES = 25, 1.04, (0.35, 1.35)


def rack(m):
    """Open two-sided shelf rack, 100 slots; drones park facing outward."""
    length, depth, height = RACK_COLS * RACK_PITCH, 2.4, 2.2
    half, hz = length / 2, depth / 2
    posts = [-half + 0.03 + (length - 0.06) * i / 5 for i in range(6)]
    for x in posts:
        for z in (-hz + 0.03, 0.0, hz - 0.03):
            m.add("graphite", slab(0.06, 0.0, 0.012, 0.06, x, z))
            m.add("steel", slab(0.045, 0.012, height - 0.02, 0.045, x, z))
        for y in (*[s - 0.045 for s in RACK_SHELVES], height - 0.04):
            m.add("steel", slab(0.04, y - 0.025, y + 0.015, depth - 0.06, x, 0))
        m.add("rubber", slab(0.05, height - 0.02, height, 0.05, x, -hz + 0.03),
              slab(0.05, height - 0.02, height, 0.05, x, hz - 0.03))
    for y in (*[s - 0.045 for s in RACK_SHELVES], height - 0.05):          # long beams front, middle, back
        for z in (-hz + 0.02, 0.0, hz - 0.02):
            m.add("graphite", slab(length - 0.02, y - 0.03, y + 0.02, 0.035, 0, z))
    for side in (-1, 1):                                                   # blue header on both long faces
        m.add("blue", slab(length, height - 0.14, height - 0.02, 0.012, 0, side * (hz - 0.008)))
        m.add("paint_white", slab(length - 0.4, height - 0.092, height - 0.072, 0.004, 0, side * (hz - 0.002)))
    for a, b in zip(posts[:-1], posts[1:]):                                # cross bracing in the middle plane
        for y0, y1 in ((0.05, 0.27), (0.38, 1.27), (1.38, height - 0.1)):
            m.add("steel", rod((a, y0, 0), (b, y1, 0), 0.007, seg=6), rod((a, y1, 0), (b, y0, 0), 0.007, seg=6),
                  smooth=True)
    for x in (-half + 0.004, half - 0.004):                                # end panels
        m.add("white", slab(0.008, 0.30, height - 0.16, depth - 0.10, x, 0))
        m.add("blue", slab(0.009, 1.55, 1.75, depth - 0.10, x, 0))
    slots = []
    for side in (-1, 1):                                                   # -Z side first, lower shelf, -X to +X
        for level, y in enumerate(RACK_SHELVES):
            for i in range(RACK_COLS):
                x, z = (i - (RACK_COLS - 1) / 2) * RACK_PITCH, side * 0.6
                m.add(f"panel{(i + level) % 2}", slab(RACK_PITCH - 0.05, y - 0.022, y - 0.004, 1.10, x, z))
                for dx in (-0.14, 0.14):                                   # charging contacts
                    m.add("copper", slab(0.05, y - 0.004, y, 0.70, x + dx, z))
                m.add("graphite", slab(RACK_PITCH - 0.05, y - 0.065, y - 0.004, 0.025, x, side * (hz - 0.035)))
                m.add("cyan" if (i * 7 + level * 3 + side) % 9 == 0 else "green",
                      slab(0.09, y - 0.045, y - 0.020, 0.012, x, side * (hz - 0.018)))
                m.add("label", slab(0.16, y - 0.048, y - 0.018, 0.006, x - 0.30, side * (hz - 0.020)))
                slots.append([round(x, 3), y, round(z, 3)])
    return {"slot_pitch": RACK_PITCH, "shelf_heights": list(RACK_SHELVES), "slots": slots,
            "slot_yaw_deg": [180] * 50 + [0] * 50}


# ------------------------------------------------------------------ shelter, cartons, fence
def shelter(m):
    rng = random.Random(3)
    floor, eave = 0.12, 2.74
    m.add("concrete", slab(6.0, 0.0, floor, 3.0))
    m.add("kerb", *[slab(1.47, floor, floor + 0.004, 2.9, -2.25 + 1.5 * i, 0) for i in range(4)])
    # roof slab with a dark fascia, overhanging the glass front
    m.add("white", slab(6.0, eave + 0.08, 2.985, 3.0))
    m.add("pale", *[slab(1.48, 2.984, 3.0, 2.94, -2.235 + 1.49 * i, 0) for i in range(4)])
    m.add("graphite", slab(5.94, eave, eave + 0.08, 2.94))
    m.add("cyan", slab(5.6, eave + 0.02, eave + 0.05, 0.012, 0, 1.474))
    for x in (-2.0, 0.0, 2.0):
        for z in (-0.3, 1.25):
            m.add("lamp", slab(0.22, eave - 0.012, eave + 0.01, 0.12, x, z))
    xl, zb, zf = 2.75, -1.28, 1.02
    for x in (-xl, xl):
        for z in (zb, zf):
            m.add("graphite", bx(0.11, eave - floor, 0.11, x, (eave + floor) / 2, z, r=0.02), smooth=True)
    # back wall: upright panels of two greys with open joints, on a dark backing
    m.add("graphite", slab(5.5, floor, eave, 0.03, 0, zb - 0.02))
    for i in range(8):
        w = 5.4 / 8
        m.add(f"panel{rng.randrange(2)}", slab(w - 0.018, floor + 0.03, eave - 0.03, 0.04, -2.7 + w * (i + 0.5), zb + 0.015))
    # side walls: panel below, glass above
    for sx in (-1, 1):
        x = sx * xl
        for i in range(3):
            d = (zf - zb - 0.1) / 3
            z = zb + 0.05 + d * (i + 0.5)
            m.add(f"panel{i % 2}", slab(0.05, floor + 0.03, 0.98, d - 0.015, x, z))
            m.add("glazing", slab(0.012, 1.03, eave - 0.06, d - 0.04, x, z))
            m.add("graphite", slab(0.05, 1.0, eave, 0.035, x, z - d / 2))
        m.add("graphite", slab(0.07, 0.98, 1.03, zf - zb, x, (zf + zb) / 2))
    # glass front with mullions and an open doorway at x 0.55 .. 1.95; blank sign band above
    for a, b, parts in ((-xl, 0.55, 3), (1.95, xl, 1)):
        w = (b - a) / parts
        for i in range(parts):
            m.add("glazing", slab(w - 0.05, floor + 0.14, 2.30, 0.012, a + w * (i + 0.5), zf))
            m.add("white", bx(0.022, 0.11, 0.008, a + w * (i + 0.5), 1.25, zf + 0.01))
        for i in range(parts + 1):
            m.add("graphite", slab(0.05, floor, 2.33, 0.07, a + w * i, zf))
        m.add("graphite", slab(b - a, floor, floor + 0.14, 0.06, (a + b) / 2, zf))
    m.add("metal", rod((0.62, 0.85, zf + 0.06), (0.62, 1.55, zf + 0.06), 0.016), smooth=True)
    m.add("graphite", slab(5.5, 2.30, 2.37, 0.09, 0, zf))
    m.add("blue", slab(5.42, 2.37, eave, 0.07, 0, zf))
    m.add("white", slab(5.0, 2.40, 2.43, 0.006, 0, zf + 0.037))
    # bench: wooden seat and back slats on two steel frames
    for i in range(4):
        m.add("wood", bx(1.9, 0.04, 0.095, -1.45, floor + 0.46, -1.02 + 0.11 * i, r=0.012), smooth=True)
    for i in range(3):
        m.add("wood", bx(1.9, 0.095, 0.035, -1.45, floor + 0.62 + 0.12 * i, -1.14, r=0.012), smooth=True)
    for x in (-2.25, -0.65):
        m.add("graphite", slab(0.05, floor, floor + 0.44, 0.06, x, -0.74), slab(0.05, floor, floor + 0.93, 0.05, x, -1.17),
              slab(0.05, floor + 0.39, floor + 0.44, 0.45, x, -0.90))
    # parcel shelf with cartons
    for x in (0.45, 1.50, 2.55):
        for z in (-1.22, -0.78):
            m.add("steel", slab(0.035, floor, 1.98, 0.035, x, z))
    for y in (0.30, 0.86, 1.42, 1.95):
        m.add("metal", slab(2.14, y - 0.03, y, 0.50, 1.50, -1.0))
    for y in (0.30, 0.86, 1.42):
        x = 0.50
        while True:
            sx, sy = rng.uniform(0.24, 0.46), rng.uniform(0.16, 0.40)
            if x + sx > 2.50:
                break
            parcel(m, sx, sy, rng.uniform(0.28, 0.42), x + sx / 2, y, -1.0, f"card{rng.randrange(3)}")
            x += sx + rng.uniform(0.04, 0.1)
    # small status screen on the back wall
    m.add("graphite", bx(0.55, 0.75, 0.07, -0.10, 1.55, zb + 0.07, r=0.02), smooth=True)
    m.add("glass", slab(0.47, 1.34, 1.86, 0.006, -0.10, zb + 0.108))
    m.add("green", slab(0.10, 1.25, 1.27, 0.008, -0.10, zb + 0.108))
    return {}


def cartons(m):
    rng = random.Random(11)
    # EUR pallet 1.2 x 0.8: bottom boards, nine blocks, three stringers, top boards
    for z in (-0.35, 0.0, 0.35):
        m.add("pallet", slab(1.2, 0.0, 0.022, 0.10, 0, z))
        for x in (-0.53, 0.0, 0.53):
            m.add("pallet", slab(0.14, 0.022, 0.10, 0.10, x, z))
    for x in (-0.53, 0.0, 0.53):
        m.add("pallet", slab(0.14, 0.10, 0.122, 0.8, x, 0))
    for i in range(7):
        m.add("pallet", slab(1.2, 0.122, 0.144, 0.095, 0, -0.3525 + 0.1175 * i))
    n = 0
    y = 0.144
    for x in (-0.393, 0.0, 0.393):                       # first layer: 6, all 0.30 high
        for z in (-0.197, 0.197):
            parcel(m, 0.385, 0.30, 0.385, x, y, z, f"card{rng.randrange(3)}")
            n += 1
    y = 0.447
    for x, z, sx, sz in ((-0.33, -0.19, 0.50, 0.38), (0.22, -0.18, 0.52, 0.40), (-0.30, 0.20, 0.46, 0.36),
                         (0.21, 0.20, 0.50, 0.37)):      # second layer: 4, all 0.26 high
        parcel(m, sx, 0.26, sz, x, y, z, f"card{rng.randrange(3)}", "blue" if n == 8 else "tape")
        n += 1
    for x, z, sx, sy, sz in ((-0.32, -0.12, 0.40, 0.22, 0.32), (0.18, 0.06, 0.46, 0.17, 0.34),
                             (-0.27, 0.22, 0.32, 0.12, 0.26)):
        parcel(m, sx, sy, sz, x, 0.71, z, f"card{rng.randrange(3)}")
        n += 1
    return {"parcels": n}


def fence(m):
    xs = np.linspace(-4.94, 4.94, 6)
    for x in xs:
        m.add("graphite", slab(0.12, 0.0, 0.012, 0.12, x, 0))
        m.add("steel", rod((x, 0.012, 0), (x, 1.07, 0), 0.028), smooth=True)
        m.add("metal", *[rod((x + dx, 0.012, dz), (x + dx, 0.024, dz), 0.008, seg=8) for dx in (-0.04, 0.04) for dz in (-0.04, 0.04)],
              smooth=True)
    m.add("metal", pipe([(-5.0, 1.075, 0), (5.0, 1.075, 0)], 0.025, 14), smooth=True)
    for a, b in zip(xs[:-1], xs[1:]):
        for y in (0.14, 0.93):
            m.add("steel", rod((a, y, 0), (b, y, 0), 0.016, seg=10), smooth=True)
        for i in range(1, 14):
            x = a + (b - a) * i / 14
            m.add("steel", rod((x, 0.14, 0), (x, 0.93, 0), 0.008, seg=8), smooth=True)
    return {}


# name: (what it is, builder, expected size x, y, z in metres; None = not fixed by the design)
MODELS = {
    "drone_small": ("Small delivery quadcopter", lambda m: drone_small(m, False), (SMALL_SPAN, None, None)),
    "drone_small_parcel": ("Small delivery quadcopter with a parcel", lambda m: drone_small(m, True), (SMALL_SPAN, None, None)),
    "drone_small_parked": ("Small delivery quadcopter at rest, low triangle count",
                           lambda m: drone_small(m, False, parked=True), (None, None, None)),
    "drone_cargo": ("Heavy cargo drone, coaxial X8", drone_cargo, (2.8, None, 2.8)),
    "rack_small": ("Shelf rack for 100 parked small drones", rack, (26.0, 2.2, 2.4)),
    "pad_small": ("Landing platform 6 m", lambda m: pad(m, 6.0, False), (6.0, PAD_H, 6.0)),
    "pad_big": ("Landing platform 12 m", lambda m: pad(m, 12.0, True), (12.0, PAD_H, 12.0)),
    "charger_small": ("Charging station, 16 bays", charger_small, (13.0, CANOPY_H, 5.0)),
    "charger_big": ("Charging station for cargo drones, one row of 7 bays", charger_big, (26.6, CANOPY_H, 3.6)),
    "shelter": ("Station building", shelter, (6.0, 3.0, 3.0)),
    "cartons": ("Pallet of parcels", cartons, (1.2, None, 0.8)),
    "cart_small": ("Self-driving cart for a small drone", lambda m: cart(m, 1.1, 0.9, 0.30, 0.09), (0.9, None, 1.1)),
    "cart_big": ("Self-driving cart for a cargo drone", lambda m: cart(m, 2.6, 2.0, 0.35, 0.15), (2.0, None, 2.6)),
    "pad_roof": ("Roof landing table 2.6 m", pad_roof, (2.6, 3.222, 2.6)),
    "fence_10m": ("Steel railing", fence, (10.0, 1.1, None)),
}


def measure(path):
    """(bounds min, bounds max, triangles) of the default prim, instances included."""
    st = Usd.Stage.Open(path)
    root = st.GetDefaultPrim()
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_], useExtentsHint=False)
    rng = cache.ComputeWorldBound(root).ComputeAlignedRange()
    tris = sum(n - 2 for p in Usd.PrimRange(root, Usd.TraverseInstanceProxies()) if p.IsA(UsdGeom.Mesh)
               for n in UsdGeom.Mesh(p).GetFaceVertexCountsAttr().Get())
    return np.array(rng.GetMin()), np.array(rng.GetMax()), tris


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=OUT)
    out = os.path.abspath(ap.parse_args().out)
    os.makedirs(out, exist_ok=True)
    info, bad = {}, []
    for name, (doc, build, expect) in MODELS.items():
        m = Model(out, name, doc)
        extra = build(m)
        m.save()
        lo, hi, tris = measure(m.path)
        size = hi - lo
        for axis, want in enumerate(expect):
            if want is not None and abs(size[axis] - want) > 0.002:
                bad.append(f"{name}: size {'xyz'[axis]} is {size[axis]:.4f}, expected {want}")
        if abs(lo[1] - (-3.2 if name == "pad_roof" else 0.0)) > 0.001:    # the roof table hangs below its top
            bad.append(f"{name}: lowest point is y = {lo[1]:.4f}")
        if tris > (4000 if name == "drone_small_parked" else 39999):
            bad.append(f"{name}: {tris} triangles")
        w, h, length = (round(float(v), 3) for v in size)
        info[name] = {"file": name + ".usda", "description": doc, "size": [w, h, length],
                      "lowest_y": round(float(lo[1]), 3) + 0.0,
                      "bounds": [[round(float(v), 3) + 0.0 for v in lo], [round(float(v), 3) + 0.0 for v in hi]],
                      "triangles": tris, **{k: v for k, v in extra.items() if v is not None}}
        print(f"{name:20s} {w:7.3f} x {h:5.3f} x {length:7.3f} m  lowest {lo[1]:+.4f}  {tris:6d} tris")
    with open(os.path.join(out, "models.json"), "w") as f:
        json.dump(info, f, indent=1)
    if bad:
        print("\n".join(bad), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
