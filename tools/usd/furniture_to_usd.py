#!/usr/bin/env python3
"""Valdrada street furniture (tile `furn` records) -> USD prototypes + per-tile PointInstancers.

    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy --with pillow \
        python tools/usd/furniture_to_usd.py

Writes
  out/usd/furn/models/<kind>.usda   one prototype layer per furniture kind
                                    (/Model/<Variant> meshes; origin at the base on the
                                    ground, +Y up, +Z the client's model front)
  out/usd/furn/textures/*.png       sign / kiosk / poster faces (<= 1024 px)
  out/usd/furn/<tx>_<tz>.usda       one layer per tile: defaultPrim /Furniture, tile-LOCAL
                                    metres, one PointInstancer per kind, prototypes
                                    referenced from models/ by relative asset path

Geometry and placement are ports of the client's furniture kit:

  client/src/shared/geo.js:38        FURN kind enum (1 tree .. 32 parking meter)
  client/src/city/furnitureKit.js    procedural meshes + KIND_MAP; SG13 signal build
  client/src/city/props.js:233-236   CARLA GLBs the client swaps in for litter/dumpster/cone
  client/src/world/assemble.js:3440  per-kind instance scales, colour variants, culling
  client/tools/pipeline/compile.mjs   the 20-byte `furn` record layout

Coordinates: the compiler stores `furn` x/z ALREADY tile-local (compile.mjs subtracts the
tile origin) and y ABSOLUTE (metres above the world datum) — y is the client's furniture
base (terrain + curb), so it is copied unchanged here.

Rotation: the client's `rot` is the three.js yaw applied by instancer.claim(); three.js
rotateY(t) maps local +Z to (sin t, cos t) and so does USD xformOp:rotateY, so the record
is copied straight into the instance orientation. VERIFIED against a real record: see
`--check` output (a lamp on tile 2_-6 whose local +Z points exactly at the road centreline).

Not produced here: trees (kind 1, TreesUsd) and rooftop furniture (kinds 22-25 and 40-77,
BuildingLook).
"""
import argparse
import json
import math
import os
import struct
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TILES = os.path.join(REPO, "client", "public", "tiles")
GLB_ROOT = os.path.join(REPO, "client", "public", "models")
CARLA = os.path.join(GLB_ROOT, "carla", "Carla", "Static")
OUT = os.path.join(REPO, "out", "usd", "furn")
TEX_DIR = os.path.join(OUT, "textures")
MODEL_DIR = os.path.join(OUT, "models")

MAGIC = 0x43544C31
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

# client/src/shared/geo.js:38 -- kinds this writer owns. 1 (tree) and 22-25/40-77
# (rooftop clutter) are drawn by the tree and roof layers.
KIND_NAMES = {
    2: "LampCobra", 3: "LampCrook", 4: "Hydrant", 5: "SignalMast", 6: "SignalPed",
    7: "StreetSign", 8: "Litter", 9: "Mailbox", 10: "BusShelter", 11: "SubwayEntrance",
    12: "LinkNYC", 13: "Newsstand", 14: "Scaffold", 15: "Bench", 16: "Awning",
    17: "BikeRack", 18: "Phone", 19: "Planter", 20: "Stoop", 21: "FireEscape",
    26: "Standpipe", 27: "Cone", 28: "Flag", 29: "Marquee", 30: "ChurchTower",
    31: "CrossingBeacon", 32: "ParkingMeter", 33: "ViaductPier", 34: "SignPole",
    35: "Bollard", 36: "Newsbox", 37: "Cone2", 38: "Dumpster", 39: "Foodcart",
    72: "CurbRamp",
}

# client/src/world/assemble.js:490-494
AWNING_COLORS = [0x8A2F2A, 0x27502F, 0x1F3F66, 0x6B6154, 0x7A2F55, 0x3A3F45]
HYDRANT_COLORS = [0x1A1D20, 0x2E5C34, 0xB0B4B8, 0x8A2222]
STOOP_TINTS = [0xFFFFFF, 0xF3E7DC, 0xEBDBCC]
NEWSBOX_COLORS = [0xB02020, 0x2050A8, 0xC8A000, 0x20702A, 0xE05A10]

# client/src/city/furnitureKit.js:27 (arm authored at 4.6 m, Z-scaled to the reach)
SG13_ARM = dict(ref=4.60, tipZ=4.631, headY=5.88, poleY=5.30, poleZ=0.42)


# --------------------------------------------------------------------------- colour
def _srgb(c):
    c = min(1.0, max(0.0, c))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def L(hexv, mul=1.0):
    """sRGB hex (int or '#rrggbb') -> linear RGB (three.js Color(hex) with colour management on)."""
    if isinstance(hexv, str):
        hexv = int(hexv.lstrip("#"), 16)
    return tuple(min(1.0, _srgb(((hexv >> s) & 255) / 255.0) * mul) for s in (16, 8, 0))


# --------------------------------------------------------------------------- geometry
def _v(x, y, z):
    return np.array((float(x), float(y), float(z)), dtype=np.float64)


def _rx(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0, 0], [0, c, -s, 0], [0, s, c, 0], [0, 0, 0, 1]], dtype=np.float64)


def _ry(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s, 0], [0, 1, 0, 0], [-s, 0, c, 0], [0, 0, 0, 1]], dtype=np.float64)


def _tr(x, y, z):
    M = np.eye(4)
    M[:3, 3] = (x, y, z)
    return M


def _apply(M, p):
    q = M @ np.array((p[0], p[1], p[2], 1.0))
    return q[:3]


class Geo:
    """Triangle soup grouped by material key; per-face (faceVarying) normals and UVs."""

    def __init__(self):
        self.groups = {}
        self.mats = {}
        self.tris = 0

    def material(self, key, hexv, rough=0.72, mul=1.0, emis=0.0, opacity=None, metallic=0.0):
        rgb = L(hexv, mul)
        self.mats[key] = dict(rgb=rgb, rough=rough,
                              emis=tuple(c * emis for c in rgb) if emis else None,
                              opacity=opacity, metallic=metallic)

    def _g(self, key):
        if key not in self.mats:
            raise KeyError(f"material {key!r} not declared")
        return self.groups.setdefault(key, {"p": [], "n": [], "i": [], "uv": []})

    def tri(self, key, a, b, c, uvs=None):
        g = self._g(key)
        n = np.cross(b - a, c - a)
        ln = float(np.linalg.norm(n))
        n = n / ln if ln > 1e-12 else np.array((0.0, 1.0, 0.0))
        base = len(g["p"])
        for p in (a, b, c):
            g["p"].append((float(p[0]), float(p[1]), float(p[2])))
            g["n"].append((float(n[0]), float(n[1]), float(n[2])))
        g["i"].extend((base, base + 1, base + 2))
        g["uv"].extend(uvs if uvs else ((0.0, 0.0),) * 3)
        self.tris += 1

    def quad(self, key, a, b, c, d, uvs=None):
        if uvs is None:
            self.tri(key, a, b, c)
            self.tri(key, a, c, d)
        else:
            self.tri(key, a, b, c, (uvs[0], uvs[1], uvs[2]))
            self.tri(key, a, c, d, (uvs[0], uvs[2], uvs[3]))

    # ---- primitives (three.js helper semantics, client/src/city/furnitureKit.js:37-101)
    def box(self, key, w, h, d, x=0.0, y=0.0, z=0.0, ry=0.0):
        M = _tr(x, y, z) @ _ry(ry) @ _tr(0, h * 0.5, 0)
        self.box_m(key, w, h, d, M)

    def box_m(self, key, w, h, d, M):
        hx, hy, hz = w * 0.5, h * 0.5, d * 0.5
        X0, X1, Y0, Y1, Z0, Z1 = -1, 1, -1, 1, -1, 1

        def f(a, b, c, d):
            self.quad(key, *[_apply(M, _v(p[0] * hx, p[1] * hy, p[2] * hz)) for p in (a, b, c, d)])
        f((X0, Y0, Z1), (X1, Y0, Z1), (X1, Y1, Z1), (X0, Y1, Z1))   # +Z
        f((X1, Y0, Z0), (X0, Y0, Z0), (X0, Y1, Z0), (X1, Y1, Z0))   # -Z
        f((X1, Y0, Z1), (X1, Y0, Z0), (X1, Y1, Z0), (X1, Y1, Z1))   # +X
        f((X0, Y0, Z0), (X0, Y0, Z1), (X0, Y1, Z1), (X0, Y1, Z0))   # -X
        f((X0, Y1, Z0), (X0, Y1, Z1), (X1, Y1, Z1), (X1, Y1, Z0))   # +Y
        f((X0, Y0, Z0), (X1, Y0, Z0), (X1, Y0, Z1), (X0, Y0, Z1))   # -Y

    def cyl(self, key, rT, rB, h, x=0.0, y=0.0, z=0.0, seg=8, caps=True, open_=False):
        M = _tr(x, y + h * 0.5, z)
        self.cyl_m(key, rT, rB, h, M, seg, caps, open_)

    def cyl_m(self, key, rT, rB, h, M, seg=8, caps=True, open_=False):
        ring = []
        for i in range(seg + 1):
            a = 2.0 * math.pi * i / seg
            ring.append((math.cos(a), math.sin(a)))
        bot = [_apply(M, _v(c * rB, -h * 0.5, s * rB)) for c, s in ring]
        top = [_apply(M, _v(c * rT, h * 0.5, s * rT)) for c, s in ring]
        for i in range(seg):
            self.quad(key, bot[i], top[i], top[i + 1], bot[i + 1])
        if caps:
            cb = _apply(M, _v(0, -h * 0.5, 0))
            ct = _apply(M, _v(0, h * 0.5, 0))
            for i in range(seg):
                self.tri(key, ct, top[i + 1], top[i])
                self.tri(key, cb, bot[i], bot[i + 1])

    def sphere(self, key, r, x=0.0, y=0.0, z=0.0, seg=8, rings=5, sy=1.0, sz=1.0):
        M = _tr(x, y, z)
        rings = max(3, rings)
        pts = []
        for j in range(rings + 1):
            ph = math.pi * j / rings
            pts.append([_apply(M, _v(r * math.sin(ph) * math.cos(2 * math.pi * i / seg) * 1.0,
                                     r * math.cos(ph) * sy,
                                     r * math.sin(ph) * math.sin(2 * math.pi * i / seg) * sz))
                        for i in range(seg)])
        for j in range(rings):
            for i in range(seg):
                a, b = pts[j][i], pts[j][(i + 1) % seg]
                c, d = pts[j + 1][(i + 1) % seg], pts[j + 1][i]
                if j == 0:
                    self.tri(key, pts[0][0], c, d)
                elif j == rings - 1:
                    self.tri(key, a, b, pts[rings][0])
                else:
                    self.quad(key, a, b, c, d)

    def tube(self, key, p1, p2, r1, r2, seg=6, caps=False):
        p1, p2 = _v(*p1), _v(*p2)
        d = p2 - p1
        ln = float(np.linalg.norm(d))
        if ln < 1e-6:
            return
        d /= ln
        up = np.array((0.0, 1.0, 0.0)) if abs(d[1]) < 0.999 else np.array((1.0, 0.0, 0.0))
        u = np.cross(up, d)
        u /= max(float(np.linalg.norm(u)), 1e-9)
        w = np.cross(d, u)
        ring = []
        for i in range(seg + 1):
            a = 2.0 * math.pi * i / seg
            ring.append((math.cos(a), math.sin(a)))
        a0 = [p1 + (u * c + w * s) * r1 for c, s in ring]
        a1 = [p2 + (u * c + w * s) * r2 for c, s in ring]
        for i in range(seg):
            self.quad(key, a0[i], a0[i + 1], a1[i + 1], a1[i])
        if caps:
            for i in range(seg):
                self.tri(key, p1, a0[i + 1], a0[i])
                self.tri(key, p2, a1[i], a1[i + 1])

    def torus_arc_yz(self, key, cy, cz, R, tr, a0, a1, nseg=14, radial=5):
        """Torus arc in the YZ plane centred (0, cy, cz): three.js TorusGeometry(...,ry=pi/2).

        Point at parameter a is (0, cy + R sin a, cz - R cos a), matching
        furnitureKit.js:519 (crook.rotateY(pi/2).translate(0, 7.05, 0.85)).
        """
        cen = np.array((0.0, cy, cz))
        xax = np.array((1.0, 0.0, 0.0))
        rings = []
        for k in range(nseg + 1):
            a = a0 + (a1 - a0) * k / nseg
            p = cen + np.array((0.0, R * math.sin(a), -R * math.cos(a)))
            rad = (p - cen) / R
            ring = [p + xax * (tr * math.cos(2 * math.pi * i / radial)) +
                    rad * (tr * math.sin(2 * math.pi * i / radial)) for i in range(radial + 1)]
            rings.append(ring)
        for k in range(nseg):
            for i in range(radial):
                self.quad(key, rings[k][i], rings[k][i + 1], rings[k + 1][i + 1], rings[k + 1][i])
        for ring, sgn in ((rings[0], 1), (rings[-1], -1)):
            c = sum(ring[:-1]) / radial
            for i in range(radial):
                if sgn > 0:
                    self.tri(key, c, ring[i], ring[i + 1])
                else:
                    self.tri(key, c, ring[i + 1], ring[i])

    def plate(self, key, w, h, x, y, z, ry=0.0, normal="+Z", uv=True):
        """One-sided quad with unit UVs; ry rotates about Y (after centring)."""
        M = _tr(x, y, z) @ _ry(ry)
        hw, hh = w * 0.5, h * 0.5
        if normal == "+Z":
            pts = ((hw, hh, 0), (-hw, hh, 0), (-hw, -hh, 0), (hw, -hh, 0))
            uv = ((1, 1), (0, 1), (0, 0), (1, 0))
        elif normal == "-Z":
            pts = ((-hw, hh, 0), (hw, hh, 0), (hw, -hh, 0), (-hw, -hh, 0))
            uv = ((1, 1), (0, 1), (0, 0), (1, 0))
        elif normal == "+X":
            pts = ((0, hh, -hw), (0, hh, hw), (0, -hh, hw), (0, -hh, -hw))
            uv = ((1, 1), (0, 1), (0, 0), (1, 0))
        else:  # -X
            pts = ((0, hh, hw), (0, hh, -hw), (0, -hh, -hw), (0, -hh, hw))
            uv = ((1, 1), (0, 1), (0, 0), (1, 0))
        self.quad(key, *[_apply(M, _v(*p)) for p in pts], uvs=uv if uv else None)

    def bbox(self):
        lo = np.array((1e9, 1e9, 1e9))
        hi = np.array((-1e9, -1e9, -1e9))
        for g in self.groups.values():
            if not g["p"]:
                continue
            a = np.array(g["p"])
            lo = np.minimum(lo, a.min(axis=0))
            hi = np.maximum(hi, a.max(axis=0))
        return lo, hi


# --------------------------------------------------------------------------- textures
def _font(size):
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return ImageFont.load_default()


def _sign_park():
    im = Image.new("RGB", (256, 384), (238, 240, 238))
    d = ImageDraw.Draw(im)
    d.rectangle([6, 6, 249, 377], outline=(40, 44, 48), width=4)
    d.text((128, 40), "NO", font=_font(52), fill=(190, 30, 30), anchor="mm")
    d.text((128, 88), "PARKING", font=_font(34), fill=(190, 30, 30), anchor="mm")
    d.ellipse([78, 120, 178, 220], outline=(190, 30, 30), width=7)
    d.line([92, 206, 164, 134], fill=(190, 30, 30), width=7)
    d.text((128, 244), "8AM - 7PM", font=_font(26), fill=(30, 34, 38), anchor="mm")
    d.text((128, 280), "MON - FRI", font=_font(26), fill=(30, 34, 38), anchor="mm")
    d.rectangle([44, 306, 212, 344], outline=(30, 34, 38), width=3)
    d.text((128, 325), "MON  THURS", font=_font(20), fill=(30, 34, 38), anchor="mm")
    return im


def _sign_oneway():
    im = Image.new("RGB", (384, 128), (240, 241, 238))
    d = ImageDraw.Draw(im)
    d.rectangle([5, 5, 378, 122], outline=(20, 22, 24), width=4)
    d.polygon([(56, 64), (150, 26), (150, 48), (330, 48), (330, 80), (150, 80), (150, 102)],
              fill=(20, 22, 24))
    d.text((190, 64), "ONE WAY", font=_font(30), fill=(240, 241, 238), anchor="mm")
    return im


def _subway():
    im = Image.new("RGB", (512, 256), (16, 18, 21))
    d = ImageDraw.Draw(im)
    d.text((256, 96), "SUBWAY", font=_font(86), fill=(233, 237, 240), anchor="mm")
    d.rectangle([88, 158, 424, 168], fill=(233, 237, 240))
    d.text((256, 206), "Uptown & The Bronx", font=_font(30), fill=(233, 237, 240), anchor="mm")
    return im


def _kiosk_ad():
    im = Image.new("RGB", (256, 512), (206, 74, 40))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 255, 512], fill=(196, 62, 36))
    d.rectangle([0, 300, 255, 512], fill=(238, 128, 46))
    d.ellipse([46, 96, 210, 260], fill=(246, 232, 206))
    d.text((128, 380), "NEW", font=_font(58), fill=(250, 244, 232), anchor="mm")
    d.text((128, 442), "YORK", font=_font(58), fill=(250, 244, 232), anchor="mm")
    return im


def _kiosk_info():
    im = Image.new("RGB", (256, 512), (18, 26, 32))
    d = ImageDraw.Draw(im)
    d.text((128, 60), "LINK", font=_font(46), fill=(212, 232, 244), anchor="mm")
    for i in range(7):
        y = 130 + i * 46
        d.line([26, y, 230, y], fill=(58, 88, 104), width=3)
        d.ellipse([26, y - 8, 42, y + 8], fill=(86, 156, 190))
    d.rectangle([0, 448, 255, 512], fill=(36, 96, 140))
    d.text((128, 480), "FREE Wi-Fi", font=_font(30), fill=(226, 238, 246), anchor="mm")
    return im


def _shelter_ad():
    im = Image.new("RGB", (512, 768), (232, 228, 218))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 511, 768], fill=(230, 226, 214))
    d.rectangle([0, 0, 511, 300], fill=(34, 58, 96))
    d.ellipse([150, 60, 362, 272], fill=(214, 168, 92))
    d.text((256, 420), "THE CITY", font=_font(58), fill=(32, 38, 46), anchor="mm")
    d.text((256, 492), "AFTER DARK", font=_font(58), fill=(32, 38, 46), anchor="mm")
    d.rectangle([60, 560, 452, 566], fill=(32, 38, 46))
    d.text((256, 640), "opens friday", font=_font(38), fill=(120, 60, 52), anchor="mm")
    return im


def _news_board():
    im = Image.new("RGB", (512, 128), (228, 230, 228))
    d = ImageDraw.Draw(im)
    for i in range(4):
        x = 8 + i * 126
        d.rectangle([x, 10, x + 112, 118], fill=(46 + i * 26, 66 + i * 10, 92 - i * 8))
        d.text((x + 56, 28), "DAILY", font=_font(22), fill=(240, 240, 236), anchor="mm")
        d.text((x + 56, 60), "NEWS", font=_font(26), fill=(240, 240, 236), anchor="mm")
        d.text((x + 56, 96), str(i + 1), font=_font(20), fill=(240, 240, 236), anchor="mm")
    return im


TEXTURES = {
    "sign_park.png": _sign_park,
    "sign_oneway.png": _sign_oneway,
    "subway_entry.png": _subway,
    "kiosk_ad.png": _kiosk_ad,
    "kiosk_info.png": _kiosk_info,
    "shelter_ad.png": _shelter_ad,
    "news_board.png": _news_board,
}


def write_textures(log=print):
    os.makedirs(TEX_DIR, exist_ok=True)
    total = 0
    for name, fn in TEXTURES.items():
        im = fn()
        if max(im.size) > 1024:
            s = 1024.0 / max(im.size)
            im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
        path = os.path.join(TEX_DIR, name)
        im.save(path, optimize=True)
        total += os.path.getsize(path)
    log(f"textures: {len(TEXTURES)} png -> {TEX_DIR} ({total} bytes)")


# --------------------------------------------------------------------------- USD
def make_material(stage, path, spec, tex_prefix="../textures"):
    mat = UsdShade.Material.Define(stage, path)
    ps = UsdShade.Shader.Define(stage, path + "/PreviewSurface")
    ps.CreateIdAttr("UsdPreviewSurface")
    ps.CreateInput("useSpecularWorkflow", Sdf.ValueTypeNames.Int).Set(0)
    ps.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(float(spec.get("metallic", 0.0)))
    ps.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(
        float(spec["opacity"]) if spec.get("opacity") is not None else 1.0)
    tex = spec.get("tex")
    if tex:
        reader = UsdShade.Shader.Define(stage, path + "/St")
        reader.CreateIdAttr("UsdPrimvarReader_float2")
        reader.CreateInput("varname", Sdf.ValueTypeNames.String).Set("st")
        reader.CreateInput("fallback", Sdf.ValueTypeNames.Float2).Set(Gf.Vec2f(0.0, 0.0))
        node = UsdShade.Shader.Define(stage, path + "/Albedo")
        node.CreateIdAttr("UsdUVTexture")
        node.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(
            Sdf.AssetPath(tex_prefix.rstrip("/") + "/" + tex))
        node.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("sRGB")
        node.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
        node.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("repeat")
        node.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(
            reader.ConnectableAPI(), "result")
        out = node.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)
        ps.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(out)
    else:
        ps.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*spec["rgb"]))
    ps.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(float(spec.get("rough", 0.72)))
    if spec.get("emis"):
        ps.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*spec["emis"]))
    else:
        ps.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0, 0, 0))
    mat.CreateSurfaceOutput().ConnectToSource(ps.ConnectableAPI(), "surface")
    return mat


def _pname(s):
    out = "".join(c if c.isalnum() or c == "_" else "_" for c in s)
    if not out or out[0].isdigit():
        out = "M_" + out
    return out


def write_meshes(stage, root, geo, tex_prefix):
    """One Mesh per material group under `root`, materials under root/Looks."""
    looks = UsdGeom.Scope.Define(stage, root + "/Looks")
    del looks
    for key in sorted(geo.groups):
        g = geo.groups[key]
        if not g["i"]:
            continue
        spec = dict(geo.mats[key])
        spec["tex"] = TEXTURES_FOR_MAT.get(key)
        mat = make_material(stage, f"{root}/Looks/{_pname(key)}", spec, tex_prefix)
        mesh = UsdGeom.Mesh.Define(stage, f"{root}/{_pname(key)}")
        mesh.CreatePointsAttr(Vt.Vec3fArray([Gf.Vec3f(*p) for p in g["p"]]))
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray([3] * (len(g["i"]) // 3)))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray(g["i"]))
        mesh.CreateNormalsAttr(Vt.Vec3fArray([Gf.Vec3f(*n) for n in g["n"]]))
        mesh.SetNormalsInterpolation(UsdGeom.Tokens.faceVarying)
        if spec["tex"]:
            pv = UsdGeom.PrimvarsAPI(mesh.GetPrim()).CreatePrimvar(
                "st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.faceVarying)
            pv.Set(Vt.Vec2fArray([Gf.Vec2f(float(u), float(v)) for u, v in g["uv"]]))
        pts = np.array(g["p"])
        mesh.CreateExtentAttr(Vt.Vec3fArray([
            Gf.Vec3f(*[float(v) for v in pts.min(axis=0)]),
            Gf.Vec3f(*[float(v) for v in pts.max(axis=0)])]))
        mesh.CreateSubdivisionSchemeAttr().Set(UsdGeom.Tokens.none)
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)


# set of material keys that carry a texture face (filled by the builders via tex_material)
TEXTURES_FOR_MAT = {}


def write_model(path, variants, log=None):
    """One prototype layer: /Model/<Variant> with meshes + Looks, defaultPrim Model."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    stage = Usd.Stage.CreateNew(path)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    root = UsdGeom.Xform.Define(stage, "/Model")
    stage.SetDefaultPrim(root.GetPrim())
    root.GetPrim().SetMetadata("kind", "component")
    infos = []
    for name, fn in variants:
        geo = Geo()
        fn(geo)
        vroot = UsdGeom.Xform.Define(stage, f"/Model/{name}")
        vroot.GetPrim().SetMetadata("kind", "subcomponent")
        write_meshes(stage, f"/Model/{name}", geo, "../textures")
        lo, hi = geo.bbox()
        infos.append(dict(name=name, tris=geo.tris, lo=lo, hi=hi))
    stage.Save()
    return infos


# --------------------------------------------------------------------------- glTF
COMP = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16,
        5125: np.uint32, 5126: np.float32}
NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def read_glb(path):
    raw = open(path, "rb").read()
    magic, _ver, _ln = struct.unpack_from("<III", raw, 0)
    if magic != 0x46546C67:
        raise SystemExit(f"{path}: not a GLB")
    doc, bins, off = None, [], 12
    while off < len(raw):
        clen, ctype = struct.unpack_from("<II", raw, off)
        off += 8
        chunk = raw[off:off + clen]
        if ctype == 0x4E4F534A:
            doc = json.loads(chunk.decode("utf-8"))
        elif ctype == 0x004E4942:
            bins.append(chunk)
        off += clen
    if doc is None:
        raise SystemExit(f"{path}: no JSON chunk")
    return doc, bins


def _gl_view(doc, bins, bvi):
    bv = doc["bufferViews"][bvi]
    if (bv.get("extensions") or {}).get("EXT_meshopt_compression"):
        raise SystemExit("meshopt-compressed GLB not supported here (furniture GLBs are plain)")
    src = bins[bv.get("buffer", 0)]
    o = bv.get("byteOffset", 0)
    return src[o:o + bv["byteLength"]], bv


def gl_accessor(doc, bins, ai, cache):
    if ai in cache:
        return cache[ai]
    a = doc["accessors"][ai]
    dt, nc = COMP[a["componentType"]], NC[a["type"]]
    raw, bv = _gl_view(doc, bins, a["bufferView"])
    elem = nc * np.dtype(dt).itemsize
    stride = bv.get("byteStride") or elem
    off = a.get("byteOffset", 0)
    if stride == elem:
        arr = np.frombuffer(raw, dtype=dt, count=a["count"] * nc, offset=off).reshape(a["count"], nc)
    else:
        arr = np.ndarray((a["count"], nc), dtype=dt, buffer=raw, offset=off,
                         strides=(stride, np.dtype(dt).itemsize))
    arr = np.array(arr)
    if a.get("normalized"):
        arr = arr.astype(np.float32) / {5121: 255.0, 5123: 65535.0}.get(a["componentType"], 1.0)
    cache[ai] = arr
    return arr


def gl_node_matrix(n):
    if "matrix" in n:
        return np.array(n["matrix"], dtype=np.float64).reshape(4, 4).T
    t = np.array(n.get("translation", [0, 0, 0]), dtype=np.float64)
    s = np.array(n.get("scale", [1, 1, 1]), dtype=np.float64)
    q = n.get("rotation", [0, 0, 0, 1])
    x, y, z, w = (float(v) for v in q)
    R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    M = np.eye(4)
    M[:3, :3] = R * s
    M[:3, 3] = t
    return M


def gl_worlds(doc):
    parents = {c: i for i, n in enumerate(doc.get("nodes", [])) for c in n.get("children", [])}
    worlds = {}

    def walk(i, M):
        W = M @ gl_node_matrix(doc["nodes"][i])
        worlds[i] = W
        for c in doc["nodes"][i].get("children", []):
            walk(c, W)

    scenes = doc.get("scenes")
    roots = scenes[doc.get("scene", 0)]["nodes"] if scenes else \
        [i for i in range(len(doc.get("nodes", []))) if i not in parents]
    for r in roots:
        walk(r, np.eye(4))
    return worlds


def glb_primitives(glb_path):
    """GLB (plain buffers, as the CARLA props are) -> [(points, normals, indices)]."""
    doc, bins = read_glb(glb_path)
    worlds = gl_worlds(doc)
    cache = {}
    out = []
    for ni, n in enumerate(doc.get("nodes", [])):
        if n.get("mesh") is None:
            continue
        W = worlds[ni]
        R = W[:3, :3]
        Ninv = np.linalg.inv(R).T
        for pr in doc["meshes"][n["mesh"]].get("primitives", []):
            if pr.get("mode", 4) != 4:
                continue
            pos = gl_accessor(doc, bins, pr["attributes"]["POSITION"], cache).astype(np.float64)
            idx = (gl_accessor(doc, bins, pr["indices"], cache).ravel().astype(np.int64)
                   if "indices" in pr else np.arange(len(pos), dtype=np.int64))
            nrm = None
            if "NORMAL" in pr["attributes"]:
                nrm = gl_accessor(doc, bins, pr["attributes"]["NORMAL"], cache).astype(np.float64)
                nrm = nrm @ Ninv.T
                ln = np.linalg.norm(nrm, axis=1, keepdims=True)
                nrm = nrm / np.maximum(ln, 1e-9)
            P = (np.c_[pos, np.ones(len(pos))] @ W.T)[:, :3]
            out.append((P, nrm, idx))
    return out


def glb_geo(glb_path, target_h):
    """World-space GLB primitives, scaled to target_h and grounded/centred like bakeGeo."""
    prims = glb_primitives(glb_path)
    P = np.concatenate([p for p, _n, _i in prims], axis=0)
    lo, hi = P.min(axis=0), P.max(axis=0)
    sc = float(target_h) / max(float(hi[1] - lo[1]), 1e-3)
    cx, cz = (lo[0] + hi[0]) * 0.5, (lo[2] + hi[2]) * 0.5
    sh = np.array((cx, lo[1], cz))
    return [(p - sh) * sc for p, _n, _i in prims], \
           [n for _p, n, _i in prims], [i for _p, _n, i in prims]


def build_glb_model(path, glb_rel, target_h, tint_hex, rough=0.78):
    stage = Usd.Stage.CreateNew(path)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    root = UsdGeom.Xform.Define(stage, "/Model")
    stage.SetDefaultPrim(root.GetPrim())
    root.GetPrim().SetMetadata("kind", "component")
    UsdGeom.Xform.Define(stage, "/Model/V0")
    pts, nrms, idxs = glb_geo(os.path.join(GLB_ROOT, glb_rel), target_h)
    spec = dict(rgb=L(tint_hex), rough=rough, metallic=0.0, opacity=None, emis=None)
    mat = make_material(stage, "/Model/V0/Looks/Tint", spec)
    tris = 0
    LO = np.array([1e9, 1e9, 1e9]); HI = np.array([-1e9, -1e9, -1e9])
    for k, (P, N, I) in enumerate(zip(pts, nrms, idxs)):
        LO = np.minimum(LO, P.min(axis=0)); HI = np.maximum(HI, P.max(axis=0))
        mesh = UsdGeom.Mesh.Define(stage, f"/Model/V0/M{k}")
        mesh.CreatePointsAttr(Vt.Vec3fArray([Gf.Vec3f(*[float(v) for v in p]) for p in P]))
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray([3] * (len(I) // 3)))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray([int(i) for i in I]))
        if N is not None:
            mesh.CreateNormalsAttr(Vt.Vec3fArray([Gf.Vec3f(*[float(v) for v in n]) for n in N]))
            mesh.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
        lo, hi = P.min(axis=0), P.max(axis=0)
        mesh.CreateExtentAttr(Vt.Vec3fArray([Gf.Vec3f(*[float(v) for v in lo]),
                                            Gf.Vec3f(*[float(v) for v in hi])]))
        mesh.CreateSubdivisionSchemeAttr().Set(UsdGeom.Tokens.none)
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)
        tris += len(I) // 3
    stage.Save()
    return tris, LO, HI


# --------------------------------------------------------------------------- prototypes
def build_lamp_cobra(g):
    """client/src/city/furnitureKit.js:478-502 -- 9.1 m NYC cobra head, 2.42 m arm."""
    g.material("pole", "#5c6368", 0.5, metallic=0.35)
    g.material("pole_dark", "#464b50", 0.58, metallic=0.3)
    g.material("head", "#666d73", 0.45, metallic=0.4)
    g.material("rim", "#3d4247", 0.7)
    g.material("lamp", "#ffd9a0", 0.3, emis=0.8)
    SH, REACH, RISE = 8.32, 1.98, 0.95
    ax = lambda t: (0.0, SH + RISE * math.sin(t * math.pi * 0.5),
                    REACH * (1.0 - math.cos(t * math.pi * 0.5)))
    g.box("pole_dark", 0.34, 0.05, 0.34, 0, 0, 0)
    g.cyl("pole_dark", 0.125, 0.155, 0.42, 0, 0.04, 0, 8)
    g.cyl("pole", 0.078, 0.122, SH - 0.46, 0, 0.46, 0, 8)
    for i in range(5):
        g.tube("pole", ax(i / 5), ax((i + 1) / 5),
               0.062 - 0.004 * i, 0.062 - 0.004 * (i + 1), 8)
    _x, hy, hz = ax(1.0)
    g.box("head", 0.30, 0.16, 0.30, 0, hy - 0.11, hz - 0.02)
    g.box("head", 0.34, 0.135, 0.86, 0, hy - 0.14, hz + 0.42)
    g.box("rim", 0.30, 0.055, 0.74, 0, hy - 0.185, hz + 0.42)
    g.box("lamp", 0.26, 0.045, 0.62, 0, hy - 0.20, hz + 0.42)


def build_lamp_crook(g):
    """client/src/city/furnitureKit.js:504-529 -- Bishop's Crook, 8.0 m, black."""
    g.material("iron", "#1d1f1e", 0.55, metallic=0.35)
    g.material("iron_dark", "#121413", 0.6, metallic=0.3)
    g.material("glass", "#e8e2cf", 0.15, opacity=0.55)
    g.material("bulb", "#ffe2b0", 0.3, emis=0.9)
    g.cyl("iron_dark", 0.235, 0.266, 0.16, 0, 0, 0, 8)
    g.cyl("iron", 0.175, 0.225, 0.52, 0, 0.16, 0, 8)
    g.cyl("iron_dark", 0.115, 0.155, 0.34, 0, 0.68, 0, 8)
    g.cyl("iron", 0.062, 0.108, 5.96, 0, 1.02, 0, 8)
    g.cyl("iron_dark", 0.082, 0.082, 0.10, 0, 6.98, 0, 8)
    g.torus_arc_yz("iron", 7.05, 0.85, 0.85, 0.040, 0.0, math.pi * 1.08, 14, 5)
    g.torus_arc_yz("iron", 7.22, 0.36, 0.17, 0.026, 0.0, math.pi * 2.0, 9, 4)
    g.cyl("iron_dark", 0.038, 0.055, 0.14, 0, 6.86, 1.70, 6)
    g.cyl("glass", 0.135, 0.05, 0.40, 0, 6.42, 1.70, 8)
    g.cyl("iron_dark", 0.15, 0.115, 0.11, 0, 6.78, 1.70, 8)
    g.sphere("bulb", 0.11, 0, 6.58, 1.70, 8, 4)


def build_hydrant(g, tint):
    """client/src/city/furnitureKit.js:531-559 -- dry-barrel hydrant, 0.86 m bonnet."""
    g.material("body", tint, 0.62)
    g.material("silver", tint, 0.5, mul=1.75)
    g.cyl("body", 0.145, 0.165, 0.09, 0, 0, 0, 10)
    g.cyl("body", 0.105, 0.125, 0.09, 0, 0.09, 0, 10)
    g.cyl("body", 0.098, 0.104, 0.44, 0, 0.18, 0, 10)
    g.cyl("body", 0.122, 0.100, 0.10, 0, 0.62, 0, 10)
    g.cyl("silver", 0.115, 0.128, 0.055, 0, 0.72, 0, 10)
    g.sphere("silver", 0.107, 0, 0.775, 0, 10, 4, sy=0.62)
    g.cyl("silver", 0.033, 0.042, 0.055, 0, 0.84, 0, 5)
    g.tube("body", (0, 0.44, 0.085), (0, 0.44, 0.185), 0.072, 0.066, 8, caps=True)
    g.tube("silver", (0, 0.44, 0.185), (0, 0.44, 0.215), 0.079, 0.079, 8, caps=True)
    for sx in (-1, 1):
        g.tube("body", (sx * 0.085, 0.50, 0), (sx * 0.175, 0.50, 0), 0.05, 0.046, 7, caps=True)
        g.tube("silver", (sx * 0.175, 0.50, 0), (sx * 0.20, 0.50, 0), 0.057, 0.057, 7, caps=True)


def _sig_materials(g):
    g.material("green", "#20362a", 0.58, metallic=0.25)
    g.material("green_dark", "#14231b", 0.62, metallic=0.2)
    g.material("green_light", "#2b3f31", 0.62, metallic=0.2)
    g.material("yellow", "#dfa32e", 0.45)
    g.material("yellow_dark", "#b3801e", 0.5)
    g.material("black", "#0a0c0b", 0.8)
    g.material("grey", "#9da3a6", 0.6)
    g.material("white", "#e8e8e4", 0.55)
    g.material("lens_red", "#c22314", 0.16)
    g.material("lens_amber", "#b87a12", 0.16)
    g.material("lens_green", "#1c8a44", 0.16)


def build_signal_pole(g):
    """client/src/city/furnitureKit.js:850-877 (SG13) -- 6.15 m §38.9 octagonal shaft."""
    _sig_materials(g)
    g.box("green_dark", 0.46, 0.06, 0.46)
    g.cyl("green", 0.16, 0.205, 0.51, 0, 0.04, 0, 8)
    g.box("green_dark", 0.20, 0.32, 0.03, 0, 0.13, -0.17)
    g.cyl("green_light", 0.108, 0.120, 2.13, 0, 0.55, 0, 8)
    g.cyl("green", 0.084, 0.108, 3.47, 0, 2.68, 0, 8)
    g.cyl("green_dark", 0.094, 0.094, 0.055, 0, 6.15, 0, 8)
    g.tube("green", (-0.25, 5.99, 0.02), (0.25, 5.99, 0.02), 0.028, 0.028, 8)
    g.tube("green", (0, 5.362, 0.085), (0, 5.362, 0.42), 0.030, 0.030, 8)
    g.cyl("green_dark", 0.052, 0.064, 0.055, 0, 5.33, 0.42, 8)
    g.box("grey", 0.14, 0.362, 0.064, 0.15, 0.90, 0.11)
    g.box("white", 0.075, 0.075, 0.006, 0.15, 1.14, 0.145)
    g.tube("black", (0.15, 1.067, 0.142), (0.15, 1.067, 0.158), 0.026, 0.026, 8)


def build_signal_arm(g):
    """client/src/city/furnitureKit.js:828-846 -- curved arm at SG13_ARM.ref 4.6 m."""
    _sig_materials(g)
    R0, SPRING, RISE, TIPT = SG13_ARM["ref"], 5.60, 0.46, 0.985
    armY = lambda t: SPRING + RISE * math.sin(t * math.pi * 0.5)
    armZ = lambda t: 0.10 + R0 * t
    g.box("green_dark", 0.10, 0.17, 0.15, 0, SPRING - 0.10, 0.05)
    for i in range(6):
        t0, t1 = i / 6.0, (i + 1) / 6.0
        g.tube("green", (0, armY(t0), armZ(t0)), (0, armY(t1), armZ(t1)),
               0.0455 - 0.0022 * i, 0.0455 - 0.0022 * (i + 1), 8)
    for sx in (-0.20, 0.20):
        g.tube("green_dark", (sx, 5.99, 0.03), (0, armY(0.62) - 0.035, armZ(0.62)),
               0.014, 0.014, 5)
    TZ = armZ(TIPT)
    g.tube("green", (0, armY(TIPT) - 0.02, TZ), (0, SG13_ARM["headY"] + 0.025, TZ),
           0.032, 0.032, 8)
    g.cyl("green_dark", 0.062, 0.080, 0.072, 0, SG13_ARM["headY"] - 0.005, TZ, 8)


def build_signal_head(g):
    """client/src/city/furnitureKit.js:786-816 -- SE-002 12 in head, origin = top face."""
    _sig_materials(g)
    W, HH, DD = 0.343, 1.029, 0.178
    SEC = HH / 3.0
    g.cyl("green_dark", 0.036, 0.036, 0.085, 0, 0, 0, 6)
    g.box("yellow_dark", W + 0.022, 0.040, DD + 0.022, 0, -0.040, 0)
    g.box("yellow", W, HH, DD, 0, -HH, 0)
    g.box("yellow_dark", W + 0.030, 0.034, DD + 0.026, 0, -HH - 0.034, 0)
    g.box("yellow_dark", 0.030, HH - 0.06, 0.038, -W / 2 - 0.013, -HH + 0.03, 0.022)
    g.box("yellow_dark", 0.030, HH - 0.06, 0.038, W / 2 + 0.013, -HH + 0.03, 0.022)
    g.box("yellow_dark", W + 0.008, 0.016, DD + 0.008, 0, -SEC - 0.008, 0)
    g.box("yellow_dark", W + 0.008, 0.016, DD + 0.008, 0, -2 * SEC - 0.008, 0)
    lens_keys = ("lens_red", "lens_amber", "lens_green")
    for i in range(3):
        ly = -SEC * (i + 0.5)
        g.box("black", 0.318, 0.318, 0.014, 0, ly - 0.159, DD / 2 + 0.005)
        g.tube("yellow", (0, ly, DD / 2 + 0.010), (0, ly, DD / 2 + 0.245),
               0.160, 0.175, 12)
        g.sphere(lens_keys[i], 0.152, 0, ly, DD / 2 + 0.012, 12, 4, sz=0.5)


def build_signal_ped(g):
    """client/src/city/furnitureKit.js:880-902 -- 16x18 in countdown on its own post."""
    _sig_materials(g)
    PY = 2.286
    g.box("green_dark", 0.30, 0.05, 0.30)
    g.cyl("green", 0.10, 0.13, 0.32, 0, 0.04, 0, 8)
    g.cyl("green_light", 0.086, 0.100, 2.13, 0, 0.36, 0, 8)
    g.cyl("green", 0.064, 0.086, 0.74, 0, 2.49, 0, 8)
    g.cyl("green_dark", 0.072, 0.072, 0.045, 0, 3.23, 0, 8)
    g.box("yellow", 0.47, 0.476, 0.229, 0, PY, 0.02)
    g.box("yellow_dark", 0.535, 0.044, 0.410, 0, PY + 0.476, 0.100)
    g.box("black", 0.415, 0.415, 0.016, 0, PY + 0.030, 0.02 + 0.229 / 2 + 0.006)
    g.box("grey", 0.14, 0.362, 0.064, 0, 0.90, 0.11)
    g.box("white", 0.075, 0.075, 0.006, 0, 1.14, 0.145)
    for sx in (-1, 1):
        g.box("yellow_dark", 0.022, 0.32, 0.172, sx * 0.244, PY + 0.156, 0.02 + 0.229 / 2 + 0.086)
    g.tube("black", (0, 1.067, 0.142), (0, 1.067, 0.158), 0.026, 0.026, 8)


def build_street_sign(g):
    """client/src/city/furnitureKit.js:905-908 -- two crossed green blades, 3.4 m post."""
    g.material("post", "#4c5358", 0.55, metallic=0.3)
    g.material("blade", "#1a7a3c", 0.6)
    g.material("edge", "#e8e8e8", 0.6)
    g.cyl("post", 0.05, 0.07, 3.4, 0, 0, 0, 6)
    g.box("blade", 2.1, 0.26, 0.03, 0.6, 3.05, 0)
    g.box("blade", 0.03, 0.26, 1.7, 0, 3.32, 0.45)
    g.box("edge", 2.1, 0.035, 0.032, 0.6, 3.29, 0)
    g.box("edge", 0.032, 0.035, 1.7, 0, 3.56, 0.45)


def build_mailbox(g):
    """client/src/city/furnitureKit.js:936-939 -- USPS relay box."""
    g.material("blue", "#2a4a8a", 0.55, metallic=0.2)
    g.material("leg", "#222831", 0.7)
    g.box("leg", 0.5, 0.18, 0.5)
    g.box("blue", 0.62, 0.9, 0.62, 0, 0.18, 0)
    g.cyl("blue", 0.32, 0.32, 0.28, 0, 1.08, 0, 10)


def build_bus_shelter(g):
    """client/src/city/furnitureKit.js:941-989 -- 4.267 x 1.524 m, 2.718 m high."""
    g.material("al", "#454b50", 0.5, metallic=0.4)
    g.material("al_dark", "#31363a", 0.55, metallic=0.3)
    g.material("glass", "#63737f", 0.08, opacity=0.28)
    g.material("bench", "#5b6167", 0.55, metallic=0.3)
    g.material("poster", "#ffffff", 0.5)
    TEXTURES_FOR_MAT["shelter_poster"] = "shelter_ad.png"
    g.material("shelter_poster", "#ffffff", 0.5)
    H, LZ, LX = 2.718, 2.134, 0.762
    for z in (-LZ + 0.12, LZ - 0.12):
        for x in (LX - 0.14, -LX + 0.14):
            g.cyl("al", 0.055, 0.055, H - 0.12, x, 0, z, 8)
    g.box("al", 0.10, 0.11, 2 * LZ, LX - 0.05, H - 0.11, 0)
    g.box("al", 0.10, 0.11, 2 * LZ, -LX + 0.05, H - 0.11, 0)
    g.box("al", 2 * LX - 0.1, 0.11, 0.10, 0, H - 0.11, LZ - 0.05)
    g.box("al", 2 * LX - 0.1, 0.11, 0.10, 0, H - 0.11, -LZ + 0.05)
    for i in range(6):
        g.box("al_dark", 2 * LX - 0.12, 0.06, 0.055, 0, H - 0.08, -1.78 + i * 0.71)
    g.box("al_dark", 0.30, 0.045, 2 * LZ - 0.2, -0.42, H - 0.05, 0)
    x = -LX + 0.09
    z0, z1 = -LZ + 0.17, LZ - 0.17
    g.box("al", 0.05, 0.055, z1 - z0, x, 2.24, (z0 + z1) / 2)
    g.box("al", 0.05, 0.055, z1 - z0, x, 0.38, (z0 + z1) / 2)
    for i in range(5):
        g.box("glass", 0.04, 1.86, 0.05, x, 0.38, z0 + (z1 - z0) * i / 4)
    g.box("al", 2 * LX - 0.30, 0.055, 0.05, 0, 2.24, LZ - 0.10)
    g.box("al", 2 * LX - 0.30, 0.055, 0.05, 0, 0.38, LZ - 0.10)
    g.box("glass", 0.05, 1.86, 0.04, 0, 0.38, LZ - 0.10)
    g.box("bench", 0.30, 0.06, 2.7, -0.42, 0.60, -0.3)
    g.box("al_dark", 0.28, 0.60, 0.06, -0.42, 0, -1.5)
    g.box("al_dark", 0.28, 0.60, 0.06, -0.42, 0, 0.9)
    g.box("al_dark", 1.30, 1.95, 0.10, 0, 0.34, -LZ + 0.06)
    g.plate("shelter_poster", 1.219, 1.753, 0, 1.31, -LZ + 0.112, normal="+Z")
    g.plate("shelter_poster", 1.219, 1.753, 0, 1.31, -LZ + 0.008, normal="-Z")


def build_subway(g):
    """client/src/city/furnitureKit.js:991-1106 -- stair, cast-iron guard, globes, signs."""
    g.material("iron", "#0f2c1c", 0.55, metallic=0.4)
    g.material("iron_dark", "#081a10", 0.62, metallic=0.3)
    g.material("granite", "#6a6862", 0.7)
    g.material("void", "#0b0d10", 0.9)
    g.material("tread", "#8a8d8a", 0.8)
    g.material("sign", "#101215", 0.6)
    g.material("signbar", "#26292d", 0.6)
    g.material("globe", "#dfe6e0", 0.2, opacity=0.7)
    TEXTURES_FOR_MAT["subway_sign"] = "subway_entry.png"
    g.material("subway_sign", "#ffffff", 0.6)
    LZ, LX = 2.75, 1.20
    RH, RB = 1.067, 0.16
    g.box("granite", 0.20, 0.16, 2 * LZ + 0.4, LX + 0.10, 0, 0)
    g.box("granite", 0.20, 0.16, 2 * LZ + 0.4, -LX - 0.10, 0, 0)
    g.box("granite", 2 * LX, 0.16, 0.20, 0, 0, -LZ - 0.10)
    g.box("void", 2 * LX, 0.02, 2 * LZ, 0, 0.004, 0)
    for i in range(14):
        z0 = LZ - 0.13 - i * 0.279
        g.box("tread", 2 * LX - 0.05, 0.02, 0.185, 0, 0.035, z0)
        g.box("void", 2 * LX - 0.05, 0.075, 0.03, 0, 0.05, z0 - 0.093)

    def run(x1, z1, x2, z2):
        L = math.hypot(x2 - x1, z2 - z1)
        ux, uz = (x2 - x1) / L, (z2 - z1) / L
        g.tube("iron", (x1, RH, z1), (x2, RH, z2), 0.029, 0.029, 8)
        g.tube("iron_dark", (x1, RB, z1), (x2, RB, z2), 0.018, 0.018, 5)
        nP = max(2, int(round(L / 1.5)))
        for i in range(nP + 1):
            g.cyl("iron", 0.036, 0.036, RH, x1 + ux * (L * i / nP), 0.10,
                  z1 + uz * (L * i / nP), 6)
        nK = int(L / 0.34)
        for i in range(1, nK):
            t = L * i / nK
            g.box("iron", 0.040, RH - RB - 0.02, 0.040, x1 + ux * t, RB, z1 + uz * t)

    run(LX + 0.02, LZ, LX + 0.02, -LZ)
    run(-LX - 0.02, LZ, -LX - 0.02, -LZ)
    run(LX + 0.02, -LZ - 0.02, -LX - 0.02, -LZ - 0.02)
    for x in (LX + 0.02, -LX - 0.02):
        g.cyl("iron_dark", 0.088, 0.125, 0.32, x, 0, LZ, 8)
        g.cyl("iron", 0.052, 0.052, 2.18, x, 0.32, LZ, 8)
        g.cyl("iron", 0.072, 0.060, 0.09, x, 2.50, LZ, 8)
        g.cyl("iron_dark", 0.02, 0.042, 0.09, x, 2.80, LZ, 6)
        g.sphere("globe", 0.133, x, 2.66, LZ, 10, 4)
    g.box("sign", 1.22, 0.61, 0.05, 0, 1.52, LZ)
    g.plate("subway_sign", 1.16, 0.56, 0, 1.52, LZ + 0.027, normal="+Z")
    g.plate("subway_sign", 1.16, 0.56, 0, 1.52, LZ - 0.027, normal="-Z")
    g.box("signbar", 1.22, 0.041, 0.062, 0, 2.09, LZ)
    for sx in (1, -1):
        g.box("sign", 0.05, 0.46, 0.92, sx * (LX + 0.09), 1.28, LZ - 0.85)
        g.plate("subway_sign", 0.90, 0.44, sx * (LX + 0.09) + sx * 0.027, 1.28,
                LZ - 0.85, ry=sx * math.pi / 2, normal="+Z")


def build_linknyc(g):
    """client/src/city/furnitureKit.js:1108-1138 -- 2.896 m kiosk, 35x11 in faces."""
    g.material("body", "#31363a", 0.45, metallic=0.4)
    g.material("dark", "#15181a", 0.5)
    g.material("al", "#8d949a", 0.4, metallic=0.6)
    TEXTURES_FOR_MAT["kiosk_ad"] = "kiosk_ad.png"
    TEXTURES_FOR_MAT["kiosk_info"] = "kiosk_info.png"
    g.material("kiosk_ad", "#ffffff", 0.3, emis=0.12)
    g.material("kiosk_info", "#ffffff", 0.3, emis=0.10)
    g.box("dark", 0.35, 0.09, 0.95, 0, 0, 0)
    g.box("body", 0.279, 2.72, 0.889, 0, 0.09, 0)
    g.box("dark", 0.292, 0.22, 0.90, 0, 2.50, 0)
    g.box("al", 0.31, 0.086, 0.92, 0, 2.72, 0)
    g.box("dark", 0.29, 1.42, 0.762, 0, 0.98, 0)
    g.box("dark", 0.20, 0.30, 0.03, 0, 0.82, 0.445)
    g.box("al", 0.15, 0.05, 0.02, 0, 0.72, 0.45)
    g.plate("kiosk_ad", 0.686, 1.22, 0.152, 1.02, 0, ry=math.pi / 2, normal="+Z")
    g.plate("kiosk_info", 0.686, 1.22, -0.152, 1.02, 0, ry=-math.pi / 2, normal="+Z")


def build_newsstand(g):
    """client/src/city/furnitureKit.js:1140-1152 -- 3.0 x 2.4 x 2.0 m booth."""
    g.material("body", "#2f6e46", 0.65)
    g.material("roof", "#245238", 0.7)
    g.material("news_board", "#ffffff", 0.5, emis=0.05)
    TEXTURES_FOR_MAT["news_board"] = "news_board.png"
    g.box("body", 3.0, 2.4, 2.0, 0, 0, 0)
    g.box("roof", 3.4, 0.15, 2.4, 0, 2.4, 0)
    g.plate("news_board", 2.4, 0.5, 0, 1.75, 1.003, normal="+Z")
    g.plate("news_board", 2.4, 0.5, 0, 1.75, -1.003, normal="-Z")


def build_scaffold(g):
    """client/src/city/furnitureKit.js:1156-1198 -- 10 m base, 2.50 m clear, 1.07 m parapet."""
    g.material("pipe", "#3a4045", 0.5, metallic=0.5)
    g.material("pipe_dark", "#2f353a", 0.55, metallic=0.4)
    g.material("plate", "#5f656a", 0.5, metallic=0.5)
    g.material("wood", "#6d5c43", 0.85)
    g.material("deck", "#5e5445", 0.85)
    g.material("metal", "#6e747a", 0.55, metallic=0.5)
    g.material("green", "#123319", 0.7)
    g.material("green_dark", "#0a2010", 0.7)
    g.material("panel", "#eef0f1", 0.7)
    g.material("navy", "#0f2b54", 0.7)
    g.material("led", "#b9bcc0", 0.4, metallic=0.5)
    g.material("led_lit", "#fff2cf", 0.3, emis=0.9)
    CLR, DECK, PAR = 2.50, 2.70, 1.07
    ZC, ZB = 1.50, -1.62
    N, SPAN = 9, 10.0
    BAY = SPAN / (N - 1)
    for i in range(N):
        px = -SPAN / 2 + i * BAY
        for z in (ZC, ZB):
            g.cyl("pipe", 0.043, 0.043, CLR - 0.10, px, 0.10, z, 6)
            g.box("plate", 0.21, 0.024, 0.21, px, 0.076, z)
            g.box("wood", 0.23, 0.076, 0.23, px, 0, z)
        g.tube("pipe", (px, CLR - 0.07, ZB), (px, CLR - 0.07, ZC), 0.04, 0.04, 6)
        if i in (0, 1, 5, N - 2):
            bx = px + BAY
            g.tube("pipe_dark", (px, 0.16, ZC + 0.055), (bx, CLR - 0.16, ZC + 0.055),
                   0.024, 0.024, 6)
            g.tube("pipe_dark", (bx, 0.16, ZC + 0.055), (px, CLR - 0.16, ZC + 0.055),
                   0.024, 0.024, 6)
    g.tube("pipe", (-5, CLR - 0.16, ZC), (5, CLR - 0.16, ZC), 0.032, 0.032, 6)
    g.tube("pipe", (-5, CLR - 0.16, ZB), (5, CLR - 0.16, ZB), 0.032, 0.032, 6)
    g.tube("pipe_dark", (-5, 1.30, ZC), (5, 1.30, ZC), 0.026, 0.026, 6)
    for i in range(9):
        g.box("wood", 0.075, 0.12, 3.20, -5 + 0.4 + i * 1.15, CLR - 0.12, -0.06)
    g.box("metal", SPAN, 0.03, 3.30, 0, CLR, 0)
    g.box("deck", SPAN, 0.055, 3.30, 0, CLR + 0.03, 0)
    g.box("metal", SPAN, 0.115, 3.30, 0, CLR + 0.085, 0)
    g.box("green", SPAN, PAR - 0.06, 0.05, 0, CLR - 0.02, ZC + 0.16)
    for i in range(N):
        g.box("green_dark", 0.055, 0.30, 0.055, -SPAN / 2 + i * BAY, DECK + PAR - 0.29,
              ZC + 0.16)
    g.tube("green_dark", (-5, DECK + PAR, ZC + 0.16), (5, DECK + PAR, ZC + 0.16),
           0.03, 0.03, 6)
    g.box("green", SPAN, PAR - 0.06, 0.05, 0, CLR - 0.02, ZB - 0.16)
    g.box("green", 0.05, PAR - 0.06, 3.28, -SPAN / 2 + 0.02, CLR - 0.02, 0)
    g.box("green", 0.05, PAR - 0.06, 3.28, SPAN / 2 - 0.02, CLR - 0.02, 0)
    g.box("panel", 1.83, 0.914, 0.02, -2.6, DECK + 0.04, ZC + 0.195)
    g.box("navy", 1.83, 0.16, 0.024, -2.6, DECK + 0.70, ZC + 0.197)
    g.box("navy", 1.10, 0.07, 0.024, -2.95, DECK + 0.42, ZC + 0.197)
    for i in range(4):
        g.box("led", 0.54, 0.055, 0.15, -3.75 + i * 2.5, CLR - 0.085, 0.10)
        g.box("led_lit", 0.48, 0.02, 0.11, -3.75 + i * 2.5, CLR - 0.105, 0.10)


def build_bench(g):
    """client/src/city/furnitureKit.js:1200-1205 -- world's fair bench."""
    g.material("wood", "#6e5a3e", 0.85)
    g.material("iron", "#3d4045", 0.6, metallic=0.4)
    g.box("wood", 1.8, 0.07, 0.55, 0, 0.45, 0)
    g.box("wood", 1.8, 0.5, 0.07, 0, 0.5, -0.28)
    g.box("iron", 0.08, 0.45, 0.5, -0.8, 0, 0)
    g.box("iron", 0.08, 0.45, 0.5, 0.8, 0, 0)


def build_awning(g, color):
    """client/src/city/furnitureKit.js:1207-1218 -- 3.4 m canopy, 1.1 m projection."""
    g.material("canvas", color, 0.85)
    g.material("arm", "#3a3d40", 0.6, metallic=0.3)
    g.box_m("canvas", 3.4, 0.07, 1.1, _rx(-0.42) @ _tr(0, 0, 0.55))
    g.box_m("canvas", 3.4, 0.26, 0.045, _rx(-0.1) @ _tr(0, -0.5, 0.98))
    for x in (-1.6, 1.6):
        g.cyl_m("arm", 0.02, 0.02, 1.2, _tr(x, -0.22, 0.5) @ _rx(math.pi / 2 - 0.42), 5)


def build_bike_rack(g):
    """client/src/city/furnitureKit.js:1180-1196 -- DOT hoop, 0.86 m, 0.75 m wide."""
    g.material("steel", "#5c6469", 0.45, metallic=0.6)
    g.material("flange", "#4a5157", 0.5, metallic=0.4)
    T, RB, LEG = 0.026, 0.35, 0.51
    ring = []
    nseg = 20
    for k in range(nseg + 1):
        a = math.pi * k / nseg
        ring.append(np.array((RB * math.cos(a), LEG + RB * math.sin(a), 0.0)))
    for k in range(nseg):
        p0, p1 = ring[k], ring[k + 1]
        d = p1 - p0
        d /= max(float(np.linalg.norm(d)), 1e-9)
        n = np.array((0.0, 0.0, 1.0))
        side = np.cross(d, n)
        for i in range(7):
            a = 2 * math.pi * i / 7
            off = side * (T * math.cos(a)) + n * (T * math.sin(a))
            off2 = side * (T * math.cos(2 * math.pi * (i + 1) / 7)) + n * (T * math.sin(2 * math.pi * (i + 1) / 7))
            g.quad("steel", p0 + off, p1 + off, p1 + off2, p0 + off2)
    g.cyl("steel", T, T, LEG + T, RB, 0, 0, 7)
    g.cyl("steel", T, T, LEG + T, -RB, 0, 0, 7)
    g.cyl("flange", 0.052, 0.060, 0.014, RB, 0, 0, 6)
    g.cyl("flange", 0.052, 0.060, 0.014, -RB, 0, 0, 6)


def build_stoop(g, tint):
    """client/src/city/furnitureKit.js:1220-1373 -- 10 x 0.170 m Harlem stoop."""
    stone = tuple(min(1.0, c) for c in L("#763e18"))
    stone_l = tuple(min(1.0, c) for c in L("#8c5426"))
    stone_d = tuple(min(1.0, c) for c in L("#4b2711"))
    stone_w = tuple(min(1.0, c) for c in L("#563d26"))
    tint_lin = L(tint)
    g.mats["stone"] = dict(rgb=tuple(a * b for a, b in zip(stone, tint_lin)), rough=0.78,
                           emis=None, opacity=None, metallic=0.0)
    g.mats["stone_l"] = dict(rgb=tuple(a * b for a, b in zip(stone_l, tint_lin)), rough=0.78,
                             emis=None, opacity=None, metallic=0.0)
    g.mats["stone_d"] = dict(rgb=tuple(a * b for a, b in zip(stone_d, tint_lin)), rough=0.8,
                             emis=None, opacity=None, metallic=0.0)
    g.mats["stone_w"] = dict(rgb=tuple(a * b for a, b in zip(stone_w, tint_lin)), rough=0.8,
                             emis=None, opacity=None, metallic=0.0)
    g.material("iron", "#0d0f11", 0.55, metallic=0.3)
    RISE, GOING, NSTEP = 0.170, 0.280, 10
    TOP = RISE * NSTEP
    W, CK = 1.62, 0.30
    CX = W / 2 + CK / 2
    LZ0, LZ1 = -0.42, 0.80
    BOT = LZ1 + GOING * (NSTEP - 1)
    g.box("stone_d", W + 0.02, TOP, LZ1 - LZ0, 0, 0, (LZ0 + LZ1) / 2)
    for k in range(1, NSTEP):
        g.box("stone_d", W + 0.02, TOP - k * RISE, GOING, 0, 0, LZ1 + GOING * (k - 0.5))
    for k in range(NSTEP):
        y = TOP - k * RISE
        z0 = LZ0 if k == 0 else LZ1 + GOING * (k - 1)
        z1 = (LZ1 if k == 0 else LZ1 + GOING * k) + 0.035
        g.box("stone_l", W + 0.02, 0.018, z1 - z0, 0, y, (z0 + z1) / 2)
    th = math.atan2(TOP - RISE, BOT - LZ1)
    sl = math.hypot(BOT - LZ1, TOP - RISE)
    mz, my = (LZ1 + BOT) / 2, (TOP + RISE) / 2
    nz, ny = math.sin(th), math.cos(th)
    CH, CP = 0.40, 0.10
    RKL = sl + 0.24
    for s in (-1, 1):
        for hh, off, key, ln in ((CH, CH / 2, "stone", RKL), (CP, CH + CP / 2, "stone_l", RKL - 0.04),
                                 (0.07, CH - 0.035, "stone_d", RKL - 0.10)):
            w = CK if key != "stone_d" else 0.03
            xoff = s * (CX if key != "stone_d" else CX + CK / 2 + 0.006)
            g.box_m(key, w, hh, ln, _tr(xoff, my + ny * off, mz + nz * off) @ _rx(th))
    for s in (-1, 1):
        nzc = BOT + 0.10
        g.box("stone_w", 0.48, 0.10, 0.50, s * CX, 0, nzc)
        g.box("stone_w", 0.44, 0.26, 0.46, s * CX, 0.10, nzc)
        g.box("stone", 0.44, 0.58, 0.46, s * CX, 0.36, nzc)
        g.box("stone_l", 0.52, 0.09, 0.54, s * CX, 0.94, nzc)
        g.box("stone", CK, 0.44, LZ1 - LZ0, s * CX, TOP, (LZ0 + LZ1) / 2)
        g.box("stone_l", CK + 0.08, 0.09, LZ1 - LZ0 + 0.04, s * CX, TOP + 0.44, (LZ0 + LZ1) / 2)
        g.box("stone", 0.42, 0.62, 0.60, s * CX, TOP, LZ1 - 0.12)
        g.box("stone_l", 0.50, 0.09, 0.68, s * CX, TOP + 0.62, LZ1 - 0.12)
    RH = 0.40
    cop = lambda t: (LZ1 + (BOT - LZ1) * t + nz * (CH + CP),
                     TOP + (RISE - TOP) * t + ny * (CH + CP))
    for s in (-1, 1):
        a, b = cop(0.02), cop(0.99)
        g.tube("iron", (s * CX, a[1] + RH, a[0]), (s * CX, b[1] + RH, b[0]), 0.024, 0.024, 6)
        g.tube("iron", (s * CX, a[1] + 0.06, a[0]), (s * CX, b[1] + 0.06, b[0]), 0.014, 0.014, 6)
        for i in range(1, 12):
            c = cop(i / 12.0)
            g.cyl("iron", 0.017, 0.017, RH, s * CX, c[1], c[0], 3)
        for t, nh in ((0.015, 0.56), (0.985, 0.50)):
            c = cop(t)
            g.box("iron", 0.062, nh, 0.062, s * CX, c[1] - 0.02, c[0])
            g.box("iron", 0.095, 0.045, 0.095, s * CX, c[1] - 0.02 + nh, c[0])
        ly = TOP + 0.53 + RH
        g.tube("iron", (s * CX, ly, LZ1 - 0.02), (s * CX, ly, LZ0 + 0.12), 0.024, 0.024, 6)
        g.tube("iron", (s * CX, TOP + 0.59, LZ1 - 0.02), (s * CX, TOP + 0.59, LZ0 + 0.12),
               0.014, 0.014, 6)
        for i in range(6):
            g.cyl("iron", 0.017, 0.017, RH, s * CX, TOP + 0.53, LZ1 - 0.14 - i * 0.185, 3)
    AZ, AH = BOT - 0.30, 1.02
    for s in (-1, 1):
        x0, x1 = s * (CX + 0.28), s * (CX + 1.43)
        g.tube("iron", (x0, AH, AZ), (x1, AH, AZ), 0.022, 0.022, 6)
        g.tube("iron", (x0, 0.17, AZ), (x1, 0.17, AZ), 0.016, 0.016, 6)
        g.cyl("iron", 0.030, 0.030, AH + 0.09, x1, 0, AZ, 6)
        for i in range(4):
            g.cyl("iron", 0.015, 0.015, AH - 0.02, x0 + (x1 - x0) * (0.17 + i * 0.22), 0.02,
                  AZ, 3)


def build_fire_escape(g, floors):
    """client/src/city/furnitureKit.js:1374-1432 -- fixed 3/4/5-floor escapes (never Y-scaled)."""
    g.material("deck", "#2d3236", 0.6, metallic=0.4)
    g.material("picket", "#272b2f", 0.65, metallic=0.3)
    g.material("dark", "#22262a", 0.7, metallic=0.3)
    fh, y0 = 3.0, 3.6
    W, D = 2.6, 0.95
    for f in range(floors):
        y = y0 + f * fh
        g.box("deck", W, 0.06, D, 0, y, D / 2)
        g.box("dark", W, 0.025, 0.05, 0, y + 0.001, D - 0.08)
        for rx, rz, rw, rd in ((0, D - 0.025, W, 0.05), (-W / 2 + 0.025, D / 2, 0.05, D),
                               (W / 2 - 0.025, D / 2, 0.05, D)):
            g.box("deck", rw, 0.045, rd, rx, y + 0.92, rz)
            g.box("deck", rw, 0.04, rd, rx, y + 0.5, rz)
        px = -W / 2 + 0.18
        while px < W / 2 - 0.1:
            g.box("picket", 0.028, 0.92, 0.028, px, y, D - 0.04)
            px += 0.34
        g.box("picket", 0.028, 0.92, 0.028, -W / 2 + 0.04, y, D * 0.35)
        g.box("picket", 0.028, 0.92, 0.028, W / 2 - 0.04, y, D * 0.35)
        if f < floors - 1:
            steps = 7
            for sIdx in range(steps):
                tt = (sIdx + 0.5) / steps
                g.box("dark", 0.44, 0.035, 0.14, W / 2 - 0.55, y + tt * fh,
                      D - 0.18 - tt * 0.55)
            for sx in (W / 2 - 0.33, W / 2 - 0.77):
                g.box_m("deck", 0.05, math.hypot(fh, 0.6) + 0.2, 0.05,
                        _tr(sx, y + 0.05, D - 0.2) @ _rx(-0.19))
        g.box("dark", 0.06, 0.5, 0.5, -W / 2 + 0.15, y - 0.45, 0.22)
        g.box("dark", 0.06, 0.5, 0.5, W / 2 - 0.15, y - 0.45, 0.22)
    g.box("deck", 0.05, 2.6, 0.05, -0.5, y0 - 2.6, D - 0.3)
    g.box("deck", 0.05, 2.6, 0.05, -0.15, y0 - 2.6, D - 0.3)
    for k in range(6):
        g.box("dark", 0.38, 0.03, 0.04, -0.325, y0 - 2.35 + k * 0.42, D - 0.3)


def build_standpipe(g):
    """client/src/city/furnitureKit.js:1618."""
    g.material("iron", "#7a2020", 0.6, metallic=0.3)
    g.material("cap", "#8a6c1f", 0.55, metallic=0.5)
    g.cyl("iron", 0.07, 0.07, 0.8, -0.14, 0, 0, 6)
    g.cyl("iron", 0.07, 0.07, 0.8, 0.14, 0, 0, 6)
    g.box("cap", 0.5, 0.1, 0.18, 0, 0.75, 0)


def build_sign_pole(g, one_way):
    """client/src/city/furnitureKit.js:1990-2036 -- 3.1 m post + MUTCD blades."""
    g.material("post", "#4c5358", 0.55, metallic=0.35)
    g.material("plate_back", "#9aa1a6", 0.55, metallic=0.4)
    TEXTURES_FOR_MAT["sign_park"] = "sign_park.png"
    TEXTURES_FOR_MAT["sign_oneway"] = "sign_oneway.png"
    g.material("sign_park", "#ffffff", 0.5)
    g.material("sign_oneway", "#ffffff", 0.5)
    g.cyl("post", 0.026, 0.032, 3.1, 0, 0, 0, 6)
    if one_way:
        g.plate("sign_oneway", 0.75, 0.25, 0, 2.80, 0.0405, normal="+Z")
        g.plate("sign_oneway", 0.75, 0.25, 0, 2.80, 0.0155, normal="-Z")
        g.box("plate_back", 0.764, 0.264, 0.020, 0, 2.80 - 0.132, 0.028)
        y = 2.06
    else:
        y = 2.40
    g.plate("sign_park", 0.30, 0.46, 0, y, 0.0405, normal="+Z")
    g.plate("sign_park", 0.30, 0.46, 0, y, 0.0155, normal="-Z")
    g.box("plate_back", 0.314, 0.474, 0.020, 0, y - 0.237, 0.028)


def build_bollard(g):
    """client/src/city/furnitureKit.js:2037-2038."""
    g.material("iron", "#23262a", 0.55, metallic=0.4)
    g.cyl("iron", 0.085, 0.095, 0.85, 0, 0, 0, 8)
    g.sphere("iron", 0.09, 0, 0.87, 0, 8, 4)


def build_newsbox(g, color):
    """client/src/city/furnitureKit.js:2180 -- per-instance colour newspaper box."""
    g.material("body", color, 0.55, metallic=0.25)
    g.material("panel", "#d8dce0", 0.45)
    g.material("base", "#2a2d30", 0.7)
    g.box("body", 0.46, 0.9, 0.4, 0, 0.12, 0)
    g.box("panel", 0.4, 0.3, 0.02, 0, 0.62, 0.2)
    g.box("base", 0.44, 0.12, 0.38, 0, 0, 0)


def build_foodcart(g):
    """client/src/city/furnitureKit.js:2186-2193."""
    g.material("steel", "#b8bcc0", 0.45, metallic=0.55)
    g.material("steel_dark", "#9a9ea2", 0.5, metallic=0.5)
    g.material("box", "#7a7e82", 0.55, metallic=0.4)
    g.material("pole", "#6a6e72", 0.5, metallic=0.5)
    g.material("umbrella", "#c8b400", 0.8)
    g.material("wheel", "#3a3d40", 0.8)
    g.box("steel", 2.0, 1.15, 1.1, 0, 0.35, 0)
    g.box("steel_dark", 2.1, 0.08, 1.2, 0, 1.5, 0)
    g.box("box", 0.5, 0.35, 1.05, 0.85, 1.5, 0)
    g.cyl("pole", 0.03, 0.03, 1.6, -0.4, 1.5, 0, 6)
    g.cyl("umbrella", 0.02, 1.35, 0.55, -0.4, 3.0, 0, 8)
    g.cyl("wheel", 0.18, 0.18, 0.36, -0.75, 0, 0.42, 8)
    g.cyl("wheel", 0.18, 0.18, 0.36, -0.75, 0, -0.42, 8)


def build_viaduct_pier(g):
    """client/src/city/furnitureKit.js:1970 -- 6.8 m pier, assemble.js scales Y by p0/7."""
    g.material("concrete", "#4c5358", 0.75)
    g.material("cap", "#3c4348", 0.75)
    g.box("concrete", 0.5, 6.8, 0.5, -2.6, 0, 0)
    g.box("concrete", 0.5, 6.8, 0.5, 2.6, 0, 0)
    g.box("cap", 6.4, 0.7, 0.7, 0, 6.4, 0)


# --------------------------------------------------------------------------- registry
# file stem -> (kind ids, variants)
MODELS = {
    "lampCobra": dict(kinds=[2], variants=[("V0", build_lamp_cobra)]),
    "lampCrook": dict(kinds=[3], variants=[("V0", build_lamp_crook)]),
    "hydrant": dict(kinds=[4], variants=[(f"V{i}", (lambda gg, c=c: build_hydrant(gg, c)))
                                        for i, c in enumerate(HYDRANT_COLORS)]),
    "signalMast": dict(kinds=[5], variants=[("Pole", build_signal_pole),
                                            ("Arm", build_signal_arm),
                                            ("Head", build_signal_head)]),
    "signalPed": dict(kinds=[6], variants=[("V0", build_signal_ped)]),
    "streetSign": dict(kinds=[7], variants=[("V0", build_street_sign)]),
    "mailbox": dict(kinds=[9], variants=[("V0", build_mailbox)]),
    "busShelter": dict(kinds=[10], variants=[("V0", build_bus_shelter)]),
    "subway": dict(kinds=[11], variants=[("V0", build_subway)]),
    "linknyc": dict(kinds=[12], variants=[("V0", build_linknyc)]),
    "newsstand": dict(kinds=[13], variants=[("V0", build_newsstand)]),
    "scaffold": dict(kinds=[14], variants=[("V0", build_scaffold)]),
    "bench": dict(kinds=[15], variants=[("V0", build_bench)]),
    "awning": dict(kinds=[16], variants=[(f"A{i}", (lambda gg, c=c: build_awning(gg, c)))
                                         for i, c in enumerate(AWNING_COLORS)]),
    "bikeRack": dict(kinds=[17], variants=[("V0", build_bike_rack)]),
    "stoop": dict(kinds=[20], variants=[(f"S{i}", (lambda gg, c=c: build_stoop(gg, c)))
                                        for i, c in enumerate(STOOP_TINTS)]),
    "fireEscape": dict(kinds=[21], variants=[("F3", lambda gg: build_fire_escape(gg, 3)),
                                            ("F4", lambda gg: build_fire_escape(gg, 4)),
                                            ("F5", lambda gg: build_fire_escape(gg, 5))]),
    "standpipe": dict(kinds=[26], variants=[("V0", build_standpipe)]),
    "viaductPier": dict(kinds=[33], variants=[("V0", build_viaduct_pier)]),
    "signPole": dict(kinds=[34], variants=[("Park", lambda gg: build_sign_pole(gg, False)),
                                          ("OneWay", lambda gg: build_sign_pole(gg, True))]),
    "bollard": dict(kinds=[35], variants=[("V0", build_bollard)]),
    "newsbox": dict(kinds=[36], variants=[(f"N{i}", (lambda gg, c=c: build_newsbox(gg, c)))
                                          for i, c in enumerate(NEWSBOX_COLORS)]),
    "foodcart": dict(kinds=[39], variants=[("V0", build_foodcart)]),
}

# client/src/city/props.js:233-236 (upgradeProps) + assemble.js:3007: the three pools
# whose geometry is replaced by a CARLA GLB, and the height bakeGeo scales it to.
GLB_MODELS = {
    "litter": dict(kinds=[8], glb="carla/Carla/Static/Dynamic/Trash/SM_TrashCan01.glb",
                   h=1.15, tint=0x3A4A3C),
    "dumpster": dict(kinds=[38], glb="carla/Carla/Static/Dynamic/Trash/SM_Dumpster.glb",
                     h=1.45, tint=0x2F5233),
    "cone2": dict(kinds=[37], glb="carla/Carla/Static/Dynamic/Construction/SM_ConstructionCone.glb",
                  h=0.72, tint=0xC2481F),
}


# --------------------------------------------------------------------------- tiles
FURN_DTYPE = np.dtype([("k", "u1"), ("p0", "u1"), ("p1", "u1"), ("p2", "u1"),
                       ("x", "<f4"), ("y", "<f4"), ("z", "<f4"), ("rot", "<f4")])
ROAD_DTYPE = np.dtype([("start", "<u4"), ("len", "<u2"), ("rclass", "u1"), ("oneway", "i1"),
                       ("width", "<f4"), ("lanes", "u1"), ("park", "u1"), ("level", "u1"),
                       ("speed", "u1"), ("nameIdx", "<u2"), ("mouthA", "u1"),
                       ("mouthB", "u1"), ("segId", "<u4")])
SEC_DTYPES = {"Float32Array": "<f4", "Uint8Array": "u1", "Uint32Array": "<u4",
              "Int16Array": "<i2", "Uint16Array": "<u2"}


def parse_tile(path):
    raw = open(path, "rb").read()
    magic, hlen = struct.unpack_from("<II", raw, 0)
    if magic != MAGIC:
        raise SystemExit(f"{path}: bad tile magic 0x{magic:08x}")
    hdr = json.loads(raw[8:8 + hlen].decode("utf-8"))
    base = 8 + hlen + ((4 - ((8 + hlen) % 4)) % 4)
    secs = {}
    for s in hdr["sections"]:
        secs[s["name"]] = np.frombuffer(raw, dtype=SEC_DTYPES[s["type"]], count=s["length"],
                                        offset=base + s["offset"])
    return hdr, secs


def road_segments(hdr, secs):
    """World-space (x1, z1, x2, z2, halfwidth) for every road ribbon segment."""
    if "roads" not in secs or "roadVerts" not in secs:
        return []
    ox, oz = hdr["origin"]
    V = secs["roadVerts"].reshape(-1, 3)
    segs = []
    for r in secs["roads"].view(ROAD_DTYPE):
        pts = V[int(r["start"]):int(r["start"]) + int(r["len"])]
        hw = float(r["width"]) * 0.5
        for a, b in zip(pts, pts[1:]):
            segs.append((float(a[0]) + ox, float(a[2]) + oz,
                         float(b[0]) + ox, float(b[2]) + oz, hw))
    return segs


def on_road(x, z, segs):
    for x1, z1, x2, z2, hw in segs:
        dx, dz = x2 - x1, z2 - z1
        L2 = dx * dx + dz * dz
        if L2 < 1e-9:
            continue
        t = ((x - x1) * dx + (z - z1) * dz) / L2
        if t < 0.0:
            t = 0.0
        elif t > 1.0:
            t = 1.0
        px, pz = x1 + dx * t, z1 + dz * t
        if (x - px) ** 2 + (z - pz) ** 2 <= hw * hw:
            return True
    return False


def sg_arm_aim(x, z, rot0, reach, segs):
    """client/src/world/assemble.js:2218-2246 -- arm ~45 deg off the corner bisector."""
    nx, nz = math.cos(rot0), math.sin(rot0)
    best = None
    for base in (math.atan2(nx, nz) + math.pi / 4, math.atan2(nx, nz) - math.pi / 4):
        for s in range(7):
            for sg in ((1,) if s == 0 else (1, -1)):
                r = base + sg * s * (math.pi / 18)
                ax, az = math.sin(r), math.cos(r)
                tx, tz = x + ax * reach, z + az * reach
                if not on_road(tx, tz, segs):
                    continue
                hx, hz = -az, ax
                if hx * nx + hz * nz > 0:
                    hx, hz = -hx, -hz
                score = sum(1 for d in (7, 14, 22) if on_road(tx + hx * d, tz + hz * d, segs))
                if best is None or score > best[2]:
                    best = (r, math.atan2(hx, hz), score)
                if score == 3:
                    return best[0], best[1]
    if best:
        return best[0], best[1]
    return math.atan2(nx, nz), math.atan2(-nz, nx)


def sg_ped_aim(x, z, rot0, segs):
    """client/src/world/assemble.js:2250-2267 -- face across the roadway."""
    nx, nz = math.cos(rot0), math.sin(rot0)
    best = None
    for base in (math.atan2(nx, nz) + math.pi / 4, math.atan2(nx, nz) - math.pi / 4):
        for s in range(5):
            for sg in ((1,) if s == 0 else (1, -1)):
                r = base + sg * s * (math.pi / 24)
                dx, dz = math.sin(r), math.cos(r)
                score = sum(1 for d in (4, 8, 13) if on_road(x + dx * d, z + dz * d, segs))
                if score == 3:
                    return r
                if best is None or score > best[1]:
                    best = (r, score)
    return best[0] if best else math.atan2(nx, nz)


def ground_offset(secs, hdr, x, z):
    """Terrain height under a tile-local point (for the y datum witness)."""
    if "terrain" not in secs:
        return None
    n = int(hdr.get("res", 128)) + 1
    g = secs["terrain"]
    if g.size != n * n:
        return None
    i = int(round(x / 512.0 * (n - 1)))
    j = int(round(z / 512.0 * (n - 1)))
    if not (0 <= i < n and 0 <= j < n):
        return None
    return float(g[j * n + i])


class Placement:
    """Per-kind instance accumulators; one PointInstancer per kind in the layer."""

    def __init__(self, variants):
        self.variants = variants          # kind name -> [variant names] (ordered)
        self.data = {}
        self.skipped = {}

    def add(self, kind, variant, x, y, z, yaw, sx=1.0, sy=1.0, sz=1.0):
        vs = self.variants[kind]
        d = self.data.setdefault(kind, dict(pos=[], rot=[], scale=[], idx=[]))
        d["pos"].append((x, y, z))
        d["rot"].append(yaw)
        d["scale"].append((sx, sy, sz))
        d["idx"].append(vs.index(variant))

    def count(self, kind):
        d = self.data.get(kind)
        return len(d["pos"]) if d else 0


def place(recs, segs, pl, ox, oz):
    for r in recs:
        k = int(r["k"])
        x, y, z, rot = float(r["x"]), float(r["y"]), float(r["z"]), float(r["rot"])
        p0, p1 = int(r["p0"]), int(r["p1"])
        if k == 2:
            pl.add("LampCobra", "V0", x, y, z, rot)
        elif k == 3:
            pl.add("LampCrook", "V0", x, y, z, rot)
        elif k == 4:
            wx, wz = x + ox, z + oz
            idx = (int(wz) % 4) if int(wx) % 4 == 0 else 0
            pl.add("Hydrant", f"V{idx % 4}", x, y, z, rot)
        elif k == 5:
            reach = max(3.6, min(7.4, 1.8 + 0.30 * (p0 or 12)))
            aim, head = sg_arm_aim(x + ox, z + oz, rot, reach, segs)
            s = reach / SG13_ARM["ref"]
            pl.add("SignalMast", "Pole", x, y, z, aim)
            pl.add("SignalMast", "Arm", x, y, z, aim, 1.0, 1.0, s)
            ax, az = math.sin(aim), math.cos(aim)
            pl.add("SignalMast", "Head", x + ax * SG13_ARM["tipZ"] * s,
                   y + SG13_ARM["headY"], z + az * SG13_ARM["tipZ"] * s, head)
            pl.add("SignalMast", "Head", x + ax * SG13_ARM["poleZ"],
                   y + SG13_ARM["poleY"], z + az * SG13_ARM["poleZ"], head)
        elif k == 6:
            pl.add("SignalPed", "V0", x, y, z, sg_ped_aim(x + ox, z + oz, rot, segs))
        elif k == 7:
            pl.add("StreetSign", "V0", x, y, z, rot)
        elif k == 8:
            pl.add("Litter", "V0", x, y, z, rot)
        elif k == 9:
            pl.add("Mailbox", "V0", x, y, z, rot)
        elif k == 10:
            pl.add("BusShelter", "V0", x, y, z, rot)
        elif k == 11:
            pl.add("SubwayEntrance", "V0", x, y, z, rot)
        elif k == 12:
            pl.add("LinkNYC", "V0", x, y, z, rot)
        elif k == 13:
            pl.add("Newsstand", "V0", x, y, z, rot)
        elif k == 14:
            pl.add("Scaffold", "V0", x, y, z, rot, max(0.4, p0 / 10.0))
        elif k == 15:
            pl.add("Bench", "V0", x, y, z, rot)
        elif k == 16:
            pl.add("Awning", f"A{p0 % 6}", x, y, z, rot, max(0.5, (p1 / 10.0) / 3.6))
        elif k == 17:
            pl.add("BikeRack", "V0", x, y, z, rot)
        elif k == 20:
            wx, wz = x + ox, z + oz
            idx = abs(int(wx * 7.3 + wz * 3.1)) % len(STOOP_TINTS)
            pl.add("Stoop", f"S{idx}", x, y, z, rot)
        elif k == 21:
            if p0 <= 3 or (p0 * p1) / 20.0 < 11:
                continue
            floors = max(2, min(6, p0 - 1))
            pl.add("FireEscape", "F3" if floors <= 3 else ("F4" if floors == 4 else "F5"),
                   x, y, z, rot)
        elif k == 26:
            pl.add("Standpipe", "V0", x, y, z, rot)
        elif k == 33:
            pl.add("ViaductPier", "V0", x, y, z, rot, 1.0, max(0.5, p0 / 7.0), 1.0)
        elif k == 34:
            pl.add("SignPole", "OneWay" if (p1 & 1) else "Park", x, y, z, rot)
        elif k == 36:
            pl.add("Newsbox", f"N{p0 % 5}", x, y, z, rot)
        elif k == 37:
            pl.add("Cone2", "V0", x, y, z, rot)
        elif k == 38:
            pl.add("Dumpster", "V0", x, y, z, rot)
        elif k == 39:
            pl.add("Foodcart", "V0", x, y, z, rot)
        elif k in (1, 22, 23, 24, 25) or k >= 40:
            continue                       # trees (TreesUsd) / rooftops (BuildingLook)
        else:
            pl.skipped[k] = pl.skipped.get(k, 0) + 1


def write_tile(path, pl, infos, log=None):
    stage = Usd.Stage.CreateNew(path)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    root = UsdGeom.Xform.Define(stage, "/Furniture")
    stage.SetDefaultPrim(root.GetPrim())
    UsdGeom.Xform.Define(stage, "/Furniture/Prototypes")
    stems = {}
    used = {}                                  # kind -> the variants this tile uses, in variant order
    for kind, d in pl.data.items():
        stem = STEM_OF[kind]
        stems[kind] = stem
        # only the prototypes some instance uses: Hydra drops a prototype with no instance, and then warns "ProtoIndex N out
        # of bounds" / "Empty InstanceIndices" for every instancer whose list ends in one
        used[kind] = sorted(set(d["idx"]))
        for i in used[kind]:
            v = pl.variants[kind][i]
            xf = UsdGeom.Xform.Define(stage, f"/Furniture/Prototypes/{kind}_{v}")
            xf.GetPrim().GetReferences().AddReference(f"models/{stem}.usda", f"/Model/{v}")
    total_inst = 0
    for kind, d in sorted(pl.data.items()):
        n = len(d["pos"])
        if not n:
            continue
        pi = UsdGeom.PointInstancer.Define(stage, f"/Furniture/{kind}")
        pi.CreatePositionsAttr(Vt.Vec3fArray([Gf.Vec3f(*p) for p in d["pos"]]))
        quats = [Gf.Quath(math.cos(a * 0.5), Gf.Vec3h(0.0, math.sin(a * 0.5), 0.0))
                 for a in d["rot"]]
        pi.CreateOrientationsAttr(Vt.QuathArray(quats))
        pi.CreateScalesAttr(Vt.Vec3fArray([Gf.Vec3f(*s) for s in d["scale"]]))
        remap = {old_i: new_i for new_i, old_i in enumerate(used[kind])}
        pi.CreateProtoIndicesAttr(Vt.IntArray([remap[i] for i in d["idx"]]))
        pi.CreatePrototypesRel().SetTargets(
            [Sdf.Path(f"/Furniture/Prototypes/{kind}_{pl.variants[kind][i]}") for i in used[kind]])
        pi.CreateIdsAttr(Vt.Int64Array(list(range(1, n + 1))))
        # extent: union of every instance's transformed prototype bbox
        lo = np.array([1e9, 1e9, 1e9])
        hi = np.array([-1e9, -1e9, -1e9])
        for (px, py, pz), yaw, (sx, sy, sz), pi_idx in zip(d["pos"], d["rot"], d["scale"], d["idx"]):
            v = pl.variants[kind][pi_idx]
            blo, bhi = infos[stems[kind]][v]
            c, s_ = math.cos(yaw), math.sin(yaw)
            for cx in (blo[0], bhi[0]):
                for cy in (blo[1], bhi[1]):
                    for cz in (blo[2], bhi[2]):
                        lx, ly, lz = cx * sx, cy * sy, cz * sz
                        wx = px + lx * c + lz * s_
                        wz = pz - lx * s_ + lz * c
                        wy = py + ly
                        lo = np.minimum(lo, (wx, wy, wz))
                        hi = np.maximum(hi, (wx, wy, wz))
        pi.CreateExtentAttr(Vt.Vec3fArray([Gf.Vec3f(*[float(v) for v in lo]),
                                           Gf.Vec3f(*[float(v) for v in hi])]))
        pi.GetPrim().CreateAttribute("kindId", Sdf.ValueTypeNames.Int).Set(KIND_ID[kind])
        total_inst += n
    stage.Save()
    return total_inst, sum(1 for _ in stage.TraverseAll())


# kind -> model stem (prototype layer)
STEM_OF = {}
for _stem, _d in MODELS.items():
    for _k in _d["kinds"]:
        STEM_OF[KIND_NAMES[_k]] = _stem
for _stem, _d in GLB_MODELS.items():
    for _k in _d["kinds"]:
        STEM_OF[KIND_NAMES[_k]] = _stem
KIND_ID = {KIND_NAMES[k]: k for k in KIND_NAMES}


# --------------------------------------------------------------------------- main
def read_infos(model_dir):
    """Prototype bboxes (model stem -> variant -> (lo, hi)) read back from the layers in <model_dir>."""
    infos = {}
    for stem, d in MODELS.items():
        stage = Usd.Stage.Open(os.path.join(model_dir, f"{stem}.usda"))
        infos[stem] = {}
        for v, _fn in d["variants"]:
            bb = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
            r = bb.ComputeWorldBound(stage.GetPrimAtPath(f"/Model/{v}")).ComputeAlignedRange()
            infos[stem][v] = (np.array(r.GetMin()), np.array(r.GetMax()))
    for stem, d in GLB_MODELS.items():
        stage = Usd.Stage.Open(os.path.join(model_dir, f"{stem}.usda"))
        bb = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
        r = bb.ComputeWorldBound(stage.GetPrimAtPath("/Model/V0")).ComputeAlignedRange()
        infos[stem] = {"V0": (np.array(r.GetMin()), np.array(r.GetMax()))}
    return infos


def kind_variants():
    """Furniture kind name -> its prototype variant names."""
    variants = {}
    for kind, stem in STEM_OF.items():
        d = MODELS.get(stem) or GLB_MODELS.get(stem)
        variants[kind] = [v for v, _fn in d["variants"]] if "variants" in d else ["V0"]
    return variants


def tile_keys(tx0, tx1, tz0, tz1):
    out = []
    for tx in range(tx0, tx1 + 1):
        for tz in range(tz0, tz1 + 1):
            p = os.path.join(TILES, f"t_{tx}_{tz}.bin")
            if os.path.exists(p):
                out.append((tx, tz))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tiles", default=str(TILES))
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--tx", default="0..4")
    ap.add_argument("--tz", default="-8..-4")
    ap.add_argument("--models-only", action="store_true")
    ap.add_argument("--tiles-only", action="store_true")
    args = ap.parse_args(argv)

    global TEX_DIR, MODEL_DIR
    TEX_DIR = os.path.join(args.out, "textures")
    MODEL_DIR = os.path.join(args.out, "models")
    os.makedirs(MODEL_DIR, exist_ok=True)

    tx0, tx1 = (int(v) for v in args.tx.split(".."))
    tz0, tz1 = (int(v) for v in args.tz.split(".."))
    keys = tile_keys(tx0, tx1, tz0, tz1)

    if not args.tiles_only:
        write_textures()
        infos = {}
        print("\n== prototypes ==")
        for stem, d in MODELS.items():
            path = os.path.join(MODEL_DIR, f"{stem}.usda")
            vi = write_model(path, d["variants"])
            infos[stem] = {}
            tot = 0
            for v in vi:
                infos[stem][v["name"]] = (v["lo"], v["hi"])
                tot = max(tot, v["tris"])
            print(f"  {stem:<14} {len(vi):2d} variants  max {tot:5d} tris  "
                  f"{os.path.getsize(path):7d} B  ['{vi[0]['name']}'..]")
        for stem, d in GLB_MODELS.items():
            path = os.path.join(MODEL_DIR, f"{stem}.usda")
            tris, lo, hi = build_glb_model(path, d["glb"], d["h"], d["tint"])
            infos[stem] = {"V0": (lo, hi)}
            print(f"  {stem:<14}  1 variant   max {tris:5d} tris  "
                  f"{os.path.getsize(path):7d} B  (glb {os.path.basename(d['glb'])})")
        if args.models_only:
            return 0
    else:
        # tile-only run: read the bboxes back from the prototype layers
        infos = read_infos(MODEL_DIR)

    variants = kind_variants()

    # road segments of the whole 24-tile set plus a one-tile margin: the client aims
    # a mast arm against the STREAMED world, so a corner on the edge of our set must
    # still see the road that continues into the neighbouring tile
    tiles = {}
    segs_all = []
    for tx, tz in keys:
        hdr, secs = parse_tile(os.path.join(args.tiles, f"t_{tx}_{tz}.bin"))
        tiles[(tx, tz)] = (hdr, secs)
    for tx in range(tx0 - 1, tx1 + 2):
        for tz in range(tz0 - 1, tz1 + 2):
            path = os.path.join(args.tiles, f"t_{tx}_{tz}.bin")
            if not os.path.exists(path):
                continue
            hdr, secs = parse_tile(path)
            segs_all += road_segments(hdr, secs)

    print("\n== tiles ==")
    os.makedirs(args.out, exist_ok=True)
    total = 0
    report = []
    for (tx, tz) in keys:
        hdr, secs = tiles[(tx, tz)]
        recs = secs["furn"].view(FURN_DTYPE) if "furn" in secs else np.zeros(0, FURN_DTYPE)
        pl = Placement(variants)
        place(recs, segs_all, pl, float(hdr["origin"][0]), float(hdr["origin"][1]))
        path = os.path.join(args.out, f"{tx}_{tz}.usda")
        n, prims = write_tile(path, pl, infos)
        total += n
        kinds = " ".join(f"{k}:{pl.count(k)}" for k in sorted(pl.data) if pl.count(k))
        print(f"  {tx:>2}_{tz:<3} {n:5d} instances {prims:4d} prims "
              f"{os.path.getsize(path):7d} B  {kinds}")
        report.append((tx, tz, n, prims, len(recs), pl))
    print(f"\ntotal {total} instances over {len(keys)} tiles")

    # ---------------------------------------------------------------- witness
    print("\n== y datum witness (record y - terrain height) ==")
    hdr, secs = tiles[(2, -6)]
    offs = []
    for r in secs["furn"].view(FURN_DTYPE):
        if int(r["k"]) != 2:
            continue
        t = ground_offset(secs, hdr, float(r["x"]), float(r["z"]))
        if t is not None:
            offs.append(float(r["y"]) - t)
    if offs:
        print(f"  tile 2_-6 lampCobra: n={len(offs)} record-y minus terrain median "
              f"{np.median(offs):.3f} m (min {min(offs):.2f}, max {max(offs):.2f})")

    print("\n== rotation witness ==")
    hdr, secs = tiles[(2, -6)]
    segs = road_segments(hdr, secs)
    ox, oz = hdr["origin"]
    for r in secs["furn"].view(FURN_DTYPE):
        if int(r["k"]) != 2:
            continue
        x, z, rot = float(r["x"]), float(r["z"]), float(r["rot"])
        # direction to the nearest road centreline
        best = (1e9, 0.0, 0.0)
        for x1, z1, x2, z2, hw in segs:
            dx, dz = x2 - x1, z2 - z1
            L2 = dx * dx + dz * dz
            if L2 < 1e-9:
                continue
            t = max(0.0, min(1.0, ((x + ox - x1) * dx + (z + oz - z1) * dz) / L2))
            px, pz = x1 + dx * t, z1 + dz * t
            d = math.hypot(x + ox - px, z + oz - pz)
            if d < best[0]:
                best = (d, px - (x + ox), pz - (z + oz))
        d, tx_, tz_ = best
        ln = max(math.hypot(tx_, tz_), 1e-9)
        dot = (math.sin(rot) * tx_ + math.cos(rot) * tz_) / ln
        print(f"  lampCobra at local ({x:.2f}, {z:.2f}) rot={rot:.4f} -> model +Z "
              f"({math.sin(rot):.3f}, {math.cos(rot):.3f}); road centreline is "
              f"{d:.2f} m away at ({tx_ / ln:.3f}, {tz_ / ln:.3f}); dot = {dot:.3f}")
        break
    return 0


if __name__ == "__main__":
    sys.exit(main())
