"""Procedural quadcopter as OpenUSD, mirroring sim/game/drone.js, with a slow animated flight loop.

    cd /tmp && uv run --no-config --no-project --with usd-core --with numpy python /path/to/export/drone_to_usd.py

Writes out/usd/drone/drone.usda (text, no textures, UsdPreviewSurface only). Y-up, metres, forward is -Z (as in the client).
The model is the client's: a lacquered graphite shell over a 0.2 x 0.08 x 0.34 m rounded-box fuselage, a battery pack, four
carbon arms in an X, motor bells, two-blade propellers under translucent motion discs, landing legs, a gimbal camera pod
with a glass lens and red / green / white navigation lights. `--scale` (default 1.4, the client's SCALE) sizes the frame:
1.4 gives a 0.95 m drone.

Prim tree (defaultPrim /Drone):
    /Drone               Xform: the FLIGHT (translate + heading), animated on the stage timeline
      /Drone/Frame       Xform: bob, pitch, bank and the model scale
        .../Prop0..3     Xform per propeller, rotateY time-sampled (diagonal pairs counter-rotate), two blades each
        .../Disc0..3     the static motion discs (geometric: an annulus plus a tip ring, no alpha texture)
      /Drone/Looks       the materials

Animation (timeCodesPerSecond 20 like out/usd/scene.usda, frames 0..1200 = 60 s, loop-safe except for one frame): the drone
circles the junction W 120th St & Amsterdam Ave once per loop, banking into the turn, nose slightly down, rising and falling
a few metres twice per loop and bobbing a little. Propellers turn 36 degrees per frame (a whole number of turns per loop).

Stage frame (from export/compose_scene.py, city_to_usd.py): Y up, 1 unit = 1 m, tile 2_-6 origin (1024, -3072), junction
at world (1024.125, -2939.441) (centerWorldX/Z in out/usd/city/city.usda). Rooftops near it reach 79 m (median 26-48 m), so
the default flight altitude 110 m is 60 to 70 m over the tall roofs near the circle and 30 m over the tallest.
"""
import argparse
import math
import os
import sys

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "out", "usd", "drone", "drone.usda")

JUNCTION = (1024.125, -2939.441)  # world X, Z of W 120th St & Amsterdam Ave
FPS = 20.0                        # = out/usd/scene.usda timeCodesPerSecond
FRAMES = 1200                     # one loop = 60 s
PROP_DEG_PER_FRAME = 36.0         # 1200 * 36 = 120 whole turns


# ------------------------------------------------------------------ small linear algebra (row vectors, like USD)
def rot_x(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0, 0], [0, c, s, 0], [0, -s, c, 0], [0, 0, 0, 1.0]])


def rot_y(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, -s, 0], [0, 1, 0, 0], [s, 0, c, 0], [0, 0, 0, 1.0]])


def rot_z(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, s, 0, 0], [-s, c, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1.0]])


def trans(x, y, z):
    m = np.eye(4)
    m[3, :3] = (x, y, z)
    return m


def scl(x, y=None, z=None):
    y = x if y is None else y
    z = x if z is None else z
    return np.diag([x, y, z, 1.0])


def xf(*ms):
    """Compose so that the FIRST matrix is applied to the points first."""
    out = np.eye(4)
    for m in ms:
        out = out @ m
    return out


def apply(m, pts):
    return pts @ m[:3, :3] + m[3, :3]


def srgb_to_lin(h):
    c = np.array([(h >> 16) & 255, (h >> 8) & 255, h & 255], float) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


# ------------------------------------------------------------------ meshes: (points Nx3, faces list of index tuples)
def vertex_normals(P, F):
    N = np.zeros_like(P)
    for f in F:
        a, b, c = P[f[0]], P[f[1]], P[f[2]]
        n = np.cross(b - a, c - a)
        if len(f) == 4:
            n = n + np.cross(P[f[2]] - a, P[f[3]] - a)
        for i in f:
            N[i] += n
    L = np.linalg.norm(N, axis=1, keepdims=True)
    return N / np.where(L < 1e-12, 1, L)


def merge(parts):
    P, F, off = [], [], 0
    for p, f in parts:
        P.append(p)
        F.extend([tuple(i + off for i in face) for face in f])
        off += len(p)
    return np.vstack(P), F


def cylinder(r_top, r_bot, h, seg=20, caps=True):
    """Y axis, centred, like THREE.CylinderGeometry(rTop, rBottom, h)."""
    a = np.linspace(0, 2 * math.pi, seg, endpoint=False)
    top = np.c_[r_top * np.cos(a), np.full(seg, h / 2), r_top * np.sin(a)]
    bot = np.c_[r_bot * np.cos(a), np.full(seg, -h / 2), r_bot * np.sin(a)]
    P = np.vstack([top, bot])
    F = [(i, (i + 1) % seg, seg + (i + 1) % seg, seg + i) for i in range(seg)]
    parts = [(P, F)]
    if caps:
        for y, r, rev in ((h / 2, r_top, False), (-h / 2, r_bot, True)):
            ring = np.c_[r * np.cos(a), np.full(seg, y), r * np.sin(a)]
            pts = np.vstack([ring, [[0, y, 0]]])
            fs = [(seg, (i + 1) % seg, i) if rev else (seg, i, (i + 1) % seg) for i in range(seg)]
            parts.append((pts, fs))
    # orientation: outward normals (side quads wind counter-clockwise seen from outside)
    P, F = merge(parts)
    return fix_orientation(P, F)


def fix_orientation(P, F):
    """Flip faces whose normal points toward the mesh centroid (all our shapes are convex or nearly)."""
    c = P.mean(axis=0)
    out = []
    for f in F:
        n = np.cross(P[f[1]] - P[f[0]], P[f[2]] - P[f[0]])
        m = P[list(f)].mean(axis=0)
        out.append(tuple(reversed(f)) if np.dot(n, m - c) < 0 else f)
    return P, out


def sphere(r=1.0, nu=20, nv=10, hemisphere=False):
    v_max = math.pi / 2 if hemisphere else math.pi
    rows = []
    for j in range(nv + 1):
        t = v_max * j / nv
        for i in range(nu):
            p = 2 * math.pi * i / nu
            rows.append((r * math.sin(t) * math.cos(p), r * math.cos(t), r * math.sin(t) * math.sin(p)))
    P = np.array(rows)
    F = []
    for j in range(nv):
        for i in range(nu):
            a, b = j * nu + i, j * nu + (i + 1) % nu
            F.append((a, b, b + nu, a + nu))
    if hemisphere:  # close the base so the shell is a solid dome
        ring = P[nv * nu:(nv + 1) * nu]
        c = len(P)
        P = np.vstack([P, [[0, 0, 0]]])
        F += [(c, nv * nu + (i + 1) % nu, nv * nu + i) for i in range(nu)]
    return fix_orientation(P, F)


def rounded_box(sx, sy, sz, r, n=4):
    """Rounded box (size sx*sy*sz, corner radius r): a subdivided cube surface pulled onto the rounded hull."""
    half = np.array([sx, sy, sz]) / 2
    inner = np.maximum(half - r, 1e-6)
    t = np.linspace(-1, 1, n + 1)
    parts = []
    for axis in range(3):
        for sign in (-1, 1):
            u, v = np.meshgrid(t, t, indexing="ij")
            pts = np.zeros((u.size, 3))
            a1, a2 = [k for k in range(3) if k != axis]
            pts[:, axis] = sign * 1.0
            pts[:, a1] = u.ravel()
            pts[:, a2] = v.ravel()
            parts.append((pts, [(i * (n + 1) + j, (i + 1) * (n + 1) + j, (i + 1) * (n + 1) + j + 1, i * (n + 1) + j + 1)
                                for i in range(n) for j in range(n)]))
    P, F = merge(parts)
    q = P * half
    c = np.clip(q, -inner, inner)
    d = q - c
    L = np.linalg.norm(d, axis=1, keepdims=True)
    P = c + np.where(L > 1e-9, d / np.where(L < 1e-9, 1, L), 0) * r
    return fix_orientation(P, F)


def box(sx, sy, sz):
    return rounded_box(sx, sy, sz, min(sx, sy, sz) * 0.02, 1)


def blade(length=0.13, root=0.021, tip=0.011, th=0.0028, nx=10):
    """client bladeGeometry: tapered, twisted slab with a rounded tip, root at x = 0.012."""
    ring = []
    for i in range(nx + 1):
        t = i / nx
        x = 0.012 + length * t
        w = root + (tip - root) * t * t
        tw = 0.32 - 0.22 * t
        tr = math.sqrt(max(0.0, 1 - ((t - 0.92) / 0.08) ** 2)) if t > 0.92 else 1.0
        for zz0, yy0 in ((-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)):
            z, y = zz0 * w, yy0 * th
            ring.append((x, z * math.sin(tw) + y * math.cos(tw), (z * math.cos(tw) - y * math.sin(tw)) * tr))
    P = np.array(ring)
    F = []
    for i in range(nx):
        for k in range(4):
            a, b = i * 4 + k, i * 4 + (k + 1) % 4
            F.append((a, b, b + 4, a + 4))
    F += [(3, 2, 1, 0), (nx * 4, nx * 4 + 1, nx * 4 + 2, nx * 4 + 3)]
    return fix_orientation(P, F)


def annulus(r_in, r_out, seg=48, y=0.0):
    """Flat ring, visible from both sides (two sets of faces share the points)."""
    a = np.linspace(0, 2 * math.pi, seg, endpoint=False)
    P = np.vstack([np.c_[r_in * np.cos(a), np.full(seg, y), r_in * np.sin(a)],
                   np.c_[r_out * np.cos(a), np.full(seg, y), r_out * np.sin(a)]])
    F = [(i, (i + 1) % seg, seg + (i + 1) % seg, seg + i) for i in range(seg)]
    return P, F


# ------------------------------------------------------------------ USD helpers
def mesh_prim(st, path, P, F, mat, smooth=True, double_sided=False):
    m = UsdGeom.Mesh.Define(st, path)
    P = np.asarray(P, float)
    m.GetPointsAttr().Set(Vt.Vec3fArray.FromNumpy(P.astype(np.float32)))
    m.GetFaceVertexCountsAttr().Set(Vt.IntArray([len(f) for f in F]))
    m.GetFaceVertexIndicesAttr().Set(Vt.IntArray([int(i) for f in F for i in f]))
    m.GetExtentAttr().Set(Vt.Vec3fArray.FromNumpy(np.array([P.min(axis=0), P.max(axis=0)], np.float32)))
    m.GetSubdivisionSchemeAttr().Set(UsdGeom.Tokens.none)
    m.GetDoubleSidedAttr().Set(bool(double_sided))
    if smooth:
        m.GetNormalsAttr().Set(Vt.Vec3fArray.FromNumpy(vertex_normals(P, F).astype(np.float32)))
        m.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
    UsdShade.MaterialBindingAPI.Apply(m.GetPrim()).Bind(mat)
    return m


def make_material(st, name, rgb_lin, rough=0.5, metal=0.0, coat=None, emissive=None, opacity=None,
                  looks="/Drone/Looks"):
    path = f"{looks}/{name}"
    mat = UsdShade.Material.Define(st, path)
    sh = UsdShade.Shader.Define(st, path + "/Surface")
    sh.CreateIdAttr("UsdPreviewSurface")
    sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*[float(c) for c in rgb_lin]))
    sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(float(rough))
    sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(float(metal))
    if coat:
        sh.CreateInput("clearcoat", Sdf.ValueTypeNames.Float).Set(float(coat[0]))
        sh.CreateInput("clearcoatRoughness", Sdf.ValueTypeNames.Float).Set(float(coat[1]))
    if emissive is not None:
        sh.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*[float(c) for c in emissive]))
    if opacity is not None:
        sh.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(float(opacity))
        sh.CreateInput("ior", Sdf.ValueTypeNames.Float).Set(1.0)   # thin sheets: else Kit bends light as in a solid lens
    sh.CreateOutput("surface", Sdf.ValueTypeNames.Token)
    mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
    return mat


def build_materials(st, day=0.86):
    L = lambda h, k=day: srgb_to_lin(h) * k   # the client's albedo trim (hot city sun and sky)
    UsdGeom.Scope.Define(st, "/Drone/Looks")
    M = {
        "graphite": make_material(st, "graphite", L(0x2c3036), 0.4, 0.0, coat=(0.8, 0.16)),
        "body": make_material(st, "body", L(0x1b1d21), 0.6, 0.12),
        "pack": make_material(st, "pack", L(0x3d4148), 0.52, 0.05),
        "grip": make_material(st, "grip", L(0x9a9fa6), 0.45, 0.6),
        "carbon": make_material(st, "carbon", L(0x16181b), 0.34, 0.2, coat=(0.5, 0.22)),
        "metal": make_material(st, "metal", L(0xa4abb3), 0.3, 1.0),
        "dark": make_material(st, "dark", L(0x24262a), 0.42, 0.75),
        "prop": make_material(st, "prop", L(0x111215), 0.48, 0.0),
        "glass": make_material(st, "glass", srgb_to_lin(0x06080c), 0.04, 0.0, coat=(1.0, 0.02)),
        # black diffuse: in Kit's RTX a dark-grey translucent veil renders as an opaque white ring, pure black reads as a faint smear
        "disc": make_material(st, "disc", (0.0, 0.0, 0.0), 0.95, 0.0, opacity=0.16),
        "disc_tip": make_material(st, "disc_tip", (0.0, 0.0, 0.0), 0.95, 0.0, opacity=0.34),
        # emissive nav lights (client emissiveIntensity ~3: linear colour times a bright factor)
        "red": make_material(st, "red", srgb_to_lin(0x220404), 0.3, 0.0, emissive=srgb_to_lin(0xff2a1f) * 6),
        "green": make_material(st, "green", srgb_to_lin(0x032206), 0.3, 0.0, emissive=srgb_to_lin(0x1fff5a) * 6),
        "white": make_material(st, "white", srgb_to_lin(0x222222), 0.3, 0.0, emissive=srgb_to_lin(0xfff4e6) * 6),
    }
    return M


# ------------------------------------------------------------------ the model (in the client's units: metres before scale)
def build_model(st, M):
    F = "/Drone/Frame"
    UsdGeom.Xform.Define(st, F)

    def put(name, geo, mat, m=None, parent=F, **kw):
        P, Fc = geo
        if m is not None:
            P = apply(m, P)
        return mesh_prim(st, f"{parent}/{name}", P, Fc, M[mat], **kw)

    # fuselage (forward -Z), shell, nose sensor window, battery pack and grip
    put("Fuselage", rounded_box(0.2, 0.08, 0.34, 0.03, 4), "body")
    put("Shell", sphere(1, 40, 14, hemisphere=True), "graphite", xf(scl(0.108, 0.05, 0.178), trans(0, 0.022, -0.012)))
    put("NoseWindow", rounded_box(0.11, 0.028, 0.02, 0.008, 2), "glass", trans(0, 0.004, -0.168))
    put("Pack", rounded_box(0.118, 0.038, 0.15, 0.012, 2), "pack", trans(0, 0.066, 0.07))
    put("PackGrip", rounded_box(0.06, 0.012, 0.03, 0.005, 2), "grip", trans(0, 0.088, 0.13))

    MX, MZ, MY = 0.245, 0.22, 0.018
    blade_geo = blade()
    UsdGeom.Xform.Define(st, F + "/Arms")
    for sx, sz, k in ((-1, -1, 0), (1, -1, 1), (-1, 1, 2), (1, 1, 3)):
        mx, mz = sx * MX, sz * MZ
        ax, az = sx * 0.07, sz * 0.1
        ln = math.hypot(mx - ax, mz - az)
        yaw = math.atan2(mx - ax, mz - az)
        # arm: a tapered cylinder along its own Y, laid flat (X rotation 90 deg) then yawed, squashed 0.8 in its width
        arm = xf(scl(1, ln, 0.8), rot_x(math.pi / 2), rot_y(yaw), trans((mx + ax) / 2, MY - 0.004, (mz + az) / 2))
        put(f"Arms/Arm{k}", cylinder(0.011, 0.016, 1.0, 14), "carbon", arm)
        put(f"Arms/Motor{k}", cylinder(0.03, 0.031, 0.034, 28), "dark", trans(mx, MY + 0.012, mz), parent=F)
        put(f"Arms/Bell{k}", cylinder(0.024, 0.029, 0.014, 28), "metal", trans(mx, MY + 0.036, mz), parent=F)
        put(f"Arms/Hub{k}", cylinder(0.009, 0.011, 0.016, 16), "dark", trans(mx, MY + 0.051, mz), parent=F)
        # propeller: its own Xform at the hub, spun about Y with time samples; diagonal pairs counter-rotate
        pp = f"{F}/Prop{k}"
        px = UsdGeom.Xform.Define(st, pp)
        px.AddTranslateOp().Set(Gf.Vec3d(mx, MY + 0.052, mz))
        spin = px.AddRotateYOp()
        d = 1.0 if k in (0, 3) else -1.0
        total = PROP_DEG_PER_FRAME * FRAMES * d
        spin.Set(0.0, Usd.TimeCode(0))
        spin.Set(total, Usd.TimeCode(FRAMES))   # USD interpolates linearly between the two samples
        for bi, ang in enumerate((0.0, math.pi)):
            put(f"Blade{bi}", blade_geo, "prop", rot_y(ang), parent=pp)
        # motion disc over the blades: an annulus veil and a denser tip ring (alpha texture replaced by geometry)
        dc = trans(mx, MY + 0.053, mz)
        put(f"Disc{k}", annulus(0.045, 0.138, 48), "disc", dc, parent=F, smooth=False, double_sided=True)
        put(f"DiscTip{k}", annulus(0.112, 0.128, 48, 0.0003), "disc_tip", dc, parent=F, smooth=False, double_sided=True)
        # landing legs under the motors, splayed a little outward, with feet
        leg = xf(scl(1, 0.085, 1), rot_z(sx * 0.12), rot_x(-sz * 0.12), trans(mx * 1.04, MY - 0.045, mz * 1.04))
        put(f"Arms/Leg{k}", cylinder(0.0055, 0.0045, 1.0, 10), "carbon", leg, parent=F)
        put(f"Arms/Foot{k}", sphere(0.011, 12, 8), "dark", trans(mx * 1.08, MY - 0.088, mz * 1.08), parent=F)

    # navigation lights: red port, green starboard, white tail
    put("NavRed", sphere(0.0075, 12, 8), "red", trans(-MX, MY, -MZ - 0.03))
    put("NavGreen", sphere(0.0075, 12, 8), "green", trans(MX, MY, -MZ - 0.03))
    put("NavTail", sphere(0.0075, 12, 8), "white", trans(0, 0.04, 0.175))

    # gimbal under the nose: mount, yaw arm, yoke, camera body, lens and glass (held level)
    G = F + "/Gimbal"
    UsdGeom.Xform.Define(st, G)
    g0 = trans(0, -0.045, -0.115)
    put("Mount", cylinder(0.026, 0.026, 0.01, 24), "dark", g0, parent=G)
    put("YawArm", box(0.01, 0.03, 0.01), "dark", xf(trans(0, -0.018, 0), g0), parent=G)
    y0 = xf(trans(0, -0.042, 0), g0)
    put("YokeBar", box(0.074, 0.008, 0.012), "dark", xf(trans(0, 0.012, 0), y0), parent=G)
    put("YokeL", box(0.007, 0.03, 0.022), "dark", xf(trans(-0.034, 0, 0), y0), parent=G)
    put("YokeR", box(0.007, 0.03, 0.022), "dark", xf(trans(0.034, 0, 0), y0), parent=G)
    put("CamBody", rounded_box(0.056, 0.044, 0.05, 0.01, 3), "body", y0, parent=G)
    put("Lens", cylinder(0.017, 0.019, 0.016, 28), "metal", xf(rot_x(math.pi / 2), trans(0, 0, -0.03), y0), parent=G)
    gl = annulus(0.0, 0.0135, 28)  # glass disc facing forward (-Z)
    gP = apply(xf(rot_x(math.pi / 2), trans(0, 0, -0.0385), y0), np.c_[gl[0][:, 0], gl[0][:, 1], gl[0][:, 2]])
    put("LensGlass", (gP, gl[1]), "glass", None, parent=G, smooth=False, double_sided=True)


# ------------------------------------------------------------------ the flight
def animate_flight(st, center, radius, altitude, scale):
    root = UsdGeom.Xform.Get(st, "/Drone")
    frame = UsdGeom.Xform.Get(st, "/Drone/Frame")
    t_root = root.AddTranslateOp()
    r_root = root.AddRotateYOp()
    t_fr = frame.AddTranslateOp()
    rx_fr = frame.AddRotateXOp()
    rz_fr = frame.AddRotateZOp()
    s_fr = frame.AddScaleOp()
    s_fr.Set(Gf.Vec3f(scale, scale, scale))
    cx, cz = center
    two_pi = 2 * math.pi
    for f in range(FRAMES + 1):
        tc = Usd.TimeCode(f)
        u = f / FRAMES
        th = two_pi * u                     # heading angle (counter-clockwise from above, i.e. a left turn)
        # forward = R_y(th) * (0,0,-1) = (-sin th, 0, -cos th); the circle's centre is on the left
        x = cx + radius * math.cos(th)
        z = cz - radius * math.sin(th)
        y = altitude + 2.5 * math.sin(two_pi * 2 * u) + 1.0 * math.sin(two_pi * 5 * u + 0.7)
        t_root.Set(Gf.Vec3d(x, y, z), tc)
        r_root.Set(math.degrees(th), tc)    # unwrapped: ends at 360 deg, equal to the start
        # bank into the left turn (+Z roll lowers the left side), nose a little down, a gentle hover bob
        v = two_pi * radius / (FRAMES / FPS)
        bank = math.degrees(math.atan2(v * v, 9.81 * radius)) * 1.2 + 1.5 * math.sin(two_pi * 3 * u)
        pitch = -4.0 + 1.2 * math.sin(two_pi * 2 * u + 1.0)
        t_fr.Set(Gf.Vec3d(0, 0.18 * math.sin(two_pi * 20 * u), 0), tc)
        rx_fr.Set(pitch, tc)
        rz_fr.Set(bank, tc)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--scale", type=float, default=1.4, help="model scale (client SCALE 1.4 -> 0.95 m)")
    ap.add_argument("--radius", type=float, default=120.0, help="flight circle radius, m")
    ap.add_argument("--altitude", type=float, default=110.0, help="mean altitude above the ground, m")
    ap.add_argument("--center-x", type=float, default=JUNCTION[0])
    ap.add_argument("--center-z", type=float, default=JUNCTION[1])
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if os.path.exists(out):
        os.remove(out)
    st = Usd.Stage.CreateNew(out)
    UsdGeom.SetStageUpAxis(st, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(st, 1.0)
    st.SetTimeCodesPerSecond(FPS)
    st.SetFramesPerSecond(FPS)
    st.SetStartTimeCode(0)
    st.SetEndTimeCode(FRAMES)
    root = UsdGeom.Xform.Define(st, "/Drone")
    st.SetDefaultPrim(root.GetPrim())
    root.GetPrim().SetDocumentation("Procedural quadcopter (export/drone_to_usd.py), mirrors sim/game/drone.js")
    M = build_materials(st)
    build_model(st, M)
    animate_flight(st, (a.center_x, a.center_z), a.radius, a.altitude, a.scale)
    st.GetRootLayer().Save()
    print(f"wrote {out} ({os.path.getsize(out) / 1e6:.2f} MB)")


if __name__ == "__main__":
    sys.exit(main())
