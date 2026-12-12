#!/usr/bin/env python3
"""Night emission prototype for the Omniverse client (M3, host-side, no Kit).

Three things a night preset needs that the exported stage cannot express today:

  1. LIT WINDOWS. Every facade material is a UsdPreviewSurface over a generated
     atlas (usd_tex.facade_material): albedo, normal, roughness/metallic and NO
     emissive input. This module bakes a fourth map, an emissive window atlas
     (`fac_<family>_<bay>_<floor>_em.jpg`, 512 px, RGB, sRGB), encodes the
     browser's per-window night occupancy and warm/cool room colours
     (client/src/world/materials.js:2020-2100, N11), and wires it into
     `inputs:emissiveColor` through a UsdUVTexture whose `scale` is the whole
     day/night switch: (0,0,0,0) by day, (N,N,N,1) at night, ONE attribute per
     material.

  2. STREET LAMPS. The furniture layer carries `/Furniture/LampCobra`
     PointInstancers (average 114 lamps per tile, 2728 in the 24-tile block).
     The browser evaluates the nearest CL_N=64 lamps in every lit material
     (world/cityLamps.js); here each lamp becomes a real SphereLight at its
     luminaire, with the browser's fixture split (62 % 3000 K, 26 % 4000 K,
     12 % sodium; world/night11.js FIXTURES) and the fixture's candela as its
     intensity, so a live pool only has to write `inputs:intensity`.

  3. VEHICLE LAMPS. `/Vehicle/Lamps/<Role>` is already emissive through a
     displayColor primvar (vehicles/README.md), so a headlamp is a primvar
     write. S3 section 9.4 measured that a primvar re-tint after first draw
     does not refresh; a light prim's attributes are the untested-but-standard
     live path. This module documents (does not build) the nearest-K beam pool.

Usage (host python, from /tmp; --no-config is mandatory):

    uv run --no-config --no-project --with usd-core --with numpy --with pillow \
        python tools/usd/night_windows.py build --tile 2_-6 \
        --src out/usd/city/2_-6.usda --furn out/usd/furn/2_-6.usda \
        --out /tmp/m3_night/2_-6

    ... verify --out /tmp/m3_night/2_-6

`build` writes, under --out:
    tex/                      the emissive atlases (one per facade/storefront set)
    night.usda                the overlay: emissive node per facade material
    lights.usda               one SphereLight per street lamp of the tile
    stage.usda                tile + night.usda + lights.usda as sublayers

Nothing under out/usd is touched.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade, Vt

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:                       # verify/session do not need the texture stack
    import usd_tex  # noqa: E402
except Exception:          # pragma: no cover - host runs without pillow
    usd_tex = None

# --------------------------------------------------------------------- tuning
MASK_PX = 512                  # emissive atlas resolution (window colour is low-frequency)
MASK_QUALITY = 85

# client/src/world/materials.js:2036-2046 (N11): night lit fractions of panes.
# Apartments fill after dark 0.20 -> 0.44; offices empty but keep floor lighting
# 0.42 -> 0.56. Baked at the NIGHT values; the day/night switch is the scale.
RESI_LIT_NIGHT = 0.44
OFFICE_LIT_NIGHT = 0.56

# client/src/world/materials.js:2064-2079: 88 % warm rooms, 12 % cool.
WARM_A = (1.0, 0.72, 0.27)
WARM_B = (1.0, 0.89, 0.61)
COOL_A = (0.87, 0.91, 1.0)
COOL_B = (0.62, 0.71, 1.0)

# client/src/world/night11.js FIXTURES: (key, sRGB hex, candela, range m)
FIXTURES = (
    ("led3000", 0xFFDCB6, 245.0, 56.0),
    ("led4000", 0xFFEDDC, 275.0, 60.0),
    ("hps2000", 0xFFB972, 185.0, 46.0),
)
# fixtureOf() for a cobrahead: h2(x, z, 5.13) -> 62 % 3000 K, 26 % 4000 K, 12 % sodium
def fixture_index(x: float, z: float) -> int:
    v = math.sin(x * 12.9898 + z * 78.233 + 5.13 * 37.719) * 43758.5453
    r = v - math.floor(v)
    return 0 if r < 0.62 else 1 if r < 0.88 else 2

# world/sky.js PRESETS: ENV.night per preset (the single night scalar).
PRESET_NIGHT = {"day": 0.0, "golden": 0.05, "dusk": 0.55, "night": 1.0}
# cityLamps.js LAMPS_ON / carlights.js: lamps and headlamp beams switch on at 0.06
LAMPS_ON = 0.06
# client/src/world/cityLamps.js CL_N — the browser's per-frame lamp budget.
CL_N = 64
# The vehicle beam pool (carlights.js HL26: 12 SpotLights held while within the
# nearest 24 cars and 180 m, 3600 cd at night) is design-only here — see
# tools/usd/omniverse/m3_night_design.md section 5.


def srgb(c):
    c = min(1.0, max(0.0, float(c)))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_lin(h):
    return tuple(srgb(((h >> s) & 0xFF) / 255.0) for s in (16, 8, 0))


# ---------------------------------------------------------------- window masks
def _h(*vals):
    return usd_tex._h(*vals)


def _mix(a, b, t):
    return tuple(float(a[i]) * (1.0 - t) + float(b[i]) * t for i in range(3))


def facade_mask(family, bayw, floorh, px=MASK_PX):
    """Emissive atlas for one facade set: lit windows only, everything else black.

    Same cell geometry, jitter, hash keys and dressing draws as
    usd_tex._facade_maps, so the glow lands inside the albedo's openings.
    """
    spec = usd_tex.FACADE[family]
    lay = usd_tex.facade_layout(bayw, floorh)
    K, Lx, Hm = lay["K"], lay["K"] * bayw, lay["height_m"]
    W = H = px
    xm = (np.arange(W) + 0.5) / W * Lx
    ym = (np.arange(H) + 0.5) / H * Hm
    bseed = usd_tex._seed("fac", family, bayw, floorh)
    vseed = usd_tex._seed("facv", family, bayw, floorh, 0)
    resi = family not in usd_tex.OFFICE_FAMILIES
    lit_f = RESI_LIT_NIGHT if resi else OFFICE_LIT_NIGHT
    shade_thresh = 0.42 if resi else 0.60
    out = np.zeros((H, W, 3), dtype=np.float64)
    n_lit = 0
    for r in range(usd_tex.ZONE_ROWS):
        r0, r1 = np.searchsorted(ym, [r * floorh, (r + 1) * floorh])
        if r1 <= r0:
            continue
        py = ym[r0:r1] - r * floorh
        for b in range(K):
            c0, c1 = np.searchsorted(xm, [b * bayw, (b + 1) * bayw])
            if c1 <= c0:
                continue
            pu = xm[c0:c1]
            kb, kv = (bseed, b, r), (vseed, b, r)
            krb, krv = (bseed, b // 2, r), (vseed, b // 2, r)
            ox0, ox1 = spec["x0"] * bayw, spec["x1"] * bayw
            oy0 = spec["y0"] * floorh + (_h(*kb, 1) - 0.5) * 0.04
            oy1 = spec["y1"] * floorh + (_h(*kb, 2) - 0.5) * 0.04
            # the room's occupancy draw: per room, per floor (materials.js:2036)
            if _h(*krv, 8) < 1.0 - lit_f:
                continue
            id2 = _h(*krv, 7)
            if id2 < 0.88:
                col = _mix(WARM_A, WARM_B, _h(*kv, 41))
            else:
                col = _mix(COOL_A, COOL_B, _h(*kv, 42))
            bright = 0.55 + 0.45 * _h(*kv, 40)
            # a drawn roller shade / closed venetians pass a fifth of the light
            dress = 0.72 * _h(*krv, 9) + 0.28 * _h(*kv, 10)
            if dress < shade_thresh:
                bright *= 0.42
            Wp, Hp = ox1 - ox0, oy1 - oy0
            i0 = np.searchsorted(ym, r * floorh + oy0)
            i1 = np.searchsorted(ym, r * floorh + oy1)
            j0 = np.searchsorted(xm, b * bayw + ox0)
            j1 = np.searchsorted(xm, b * bayw + ox1)
            if i1 <= i0 or j1 <= j0:
                continue
            sub_pu = pu[j0 - c0:j1 - c0] - (b * bayw + ox0)
            sub_pv = (ym[i0:i1] - r * floorh) - oy0
            PU, PV = np.meshgrid(sub_pu, sub_pv)
            # frame/sash: 4.5 cm stile round the opening, meeting rail at 53 %
            edge = (PU > 0.045) & (PU < Wp - 0.045) & (PV > 0.045) & (PV < Hp - 0.045)
            rail = np.abs(PV - 0.53 * Hp) > 0.03
            gain = np.where(edge & rail, 0.72 + 0.55 * (PV / max(Hp, 1e-6)), 0.0)
            out[i0:i1, j0:j1] = np.asarray(col)[None, None, :] * (gain * bright)[..., None]
            n_lit += 1
    # the plain strip (blind faces) is never emissive: bay 0's left margin
    pc = max(2, int(round(usd_tex.PLAIN_FX * bayw / Lx * W)))
    out[:, :pc] = 0.0
    return np.clip(out, 0.0, 1.0), dict(windows=K * usd_tex.ZONE_ROWS, lit=n_lit)


def store_mask(family, bayw, storeh, px=MASK_PX):
    """Emissive atlas for one storefront set: lit shop interiors, light-box fascias."""
    fam = "stone" if family == "glass" else family
    K = usd_tex.STORE_K
    Lx, Hm = K * bayw, storeh
    W, H = px, max(8, int(round(px * storeh / Lx)))
    xm = (np.arange(W) + 0.5) / W * Lx
    ym = (np.arange(H) + 0.5) / H * Hm
    PX, V = xm[None, :], (ym / Hm)[:, None]
    bseed = usd_tex._seed("sf", family, bayw, storeh)
    vseed = usd_tex._seed("sfv", family, bayw, storeh, 0)
    parts = ((3, 3), (2, 2, 2), (2, 1, 3))[int(_h(bseed, 1) * 3) % 3]
    pier = 0.22
    out = np.zeros((H, W, 3), dtype=np.float64)
    b0 = 0
    for s, nbays in enumerate(parts):
        xa, xb = b0 * bayw, (b0 + nbays) * bayw
        c0, c1 = np.searchsorted(xm, [xa, xb])
        if c1 <= c0:
            b0 += nbays
            continue
        XS = PX[:, c0:c1]
        SUB = out[:, c0:c1]
        inner = (XS > xa + pier) & (XS < xb - pier)
        innerV = np.broadcast_to(inner, (H, c1 - c0))
        # the client's lit-shop draw: 82 % of bays (materials.js:1821)
        lb = _h(bseed, s, 3) < 0.25                        # an internally lit fascia
        if lb:
            plate = innerV & (V > 0.82) & (V < 0.975)
            SUB[plate] = np.array([1.0, 0.97, 0.92])
        for bb in range(b0, b0 + nbays):
            xc0, xc1 = bb * bayw, (bb + 1) * bayw
            inb = innerV & (XS >= xc0) & (XS < xc1)
            if _h(vseed, bb, 8) > 0.82:                    # a dark (closed) bay
                continue
            roomc = _mix((0.80, 0.79, 0.72), (0.62, 0.68, 0.80), _h(vseed, bb, 20))
            if _h(bseed, bb, 11) < 0.22:                   # a roll-down grille is dark
                continue
            door_bay = b0 + int(_h(bseed, s, 7) * nbays) % nbays
            glaz = inb & (V > 0.14) & (V < 0.78)
            if bb == door_bay:
                dcx = 0.5 * (max(xc0, xa + pier) + min(xc1, xb - pier))
                glaz = glaz | (inb & (np.abs(XS - dcx) < 0.5) & (V < 0.70))
            gain = np.broadcast_to(
                0.55 + 0.45 * _h(vseed, bb, 21) * (1.0 - 0.25 * (V / 0.78)), glaz.shape)
            SUB[glaz] = np.asarray(roomc)[None, :] * gain[glaz][:, None]
        b0 += nbays
    return np.clip(out, 0.0, 1.0), dict(shops=len(parts))


# --------------------------------------------------------------------- naming
_W = re.compile(r"^W_([a-z]+)_(\d+)_(\d+)_(?:v(\d)|(bronze|bluegreen|silver|gold))(?:_.*)?$")
_S = re.compile(r"^S_([a-z]+)_(\d+)_(\d+)_v(\d)_")


def set_of(name):
    """Material name -> ('fac'|'sf', family, bayw, floorh/storeh), or None."""
    m = _W.match(name)
    if m:
        fam, wb, fb = m.group(1), int(m.group(2)) / 10.0, int(m.group(3)) / 10.0
        return ("fac", fam, wb, fb)
    m = _S.match(name)
    if m:
        fam, wb, sb = m.group(1), int(m.group(2)) / 10.0, int(m.group(3)) / 10.0
        return ("sf", fam, wb, sb)
    return None


def mask_name(key):
    kind, fam, a, b = key
    pre = "fac" if kind == "fac" else "sft"
    return f"{pre}_{fam}_{int(round(a * 10))}_{int(round(b * 10))}_em.jpg"


def save_mask(path, arr):
    """Same storage convention as usd_tex._write_map: row 0 = v 0 goes to the
    image BOTTOM (UsdUVTexture's st origin is the lower left), so flipud."""
    from PIL import Image
    a = np.flipud(usd_tex._linear_to_srgb_arr(np.clip(arr, 0.0, 1.0)))
    tmp = "%s.%d.tmp" % (path, os.getpid())      # atomic: parallel exporters may write the same mask
    Image.fromarray((a * 255.0 + 0.5).astype(np.uint8), "RGB").save(
        tmp, "JPEG", quality=MASK_QUALITY, subsampling=0)
    os.replace(tmp, path)


def ensure_masks(out_dir, keys, log=print):
    if usd_tex is None or not hasattr(usd_tex, "facade_layout"):  # pragma: no cover
        raise SystemExit("mask generation needs tools/usd/usd_tex.py (usd-core, numpy, pillow)")
    tex = os.path.join(out_dir, "tex")
    os.makedirs(tex, exist_ok=True)
    made = 0
    for key in sorted(keys):
        p = os.path.join(tex, mask_name(key))
        if os.path.exists(p):
            continue
        kind, fam, a, b = key
        arr, _ = (facade_mask if kind == "fac" else store_mask)(fam, a, b)
        save_mask(p, arr)
        made += 1
    total = sum(os.path.getsize(os.path.join(tex, f)) for f in os.listdir(tex))
    log(f"masks      : {made} written, {len(os.listdir(tex))} files, {total / 1e6:.2f} MB in {tex}")
    return tex


# ------------------------------------------------------------- overlay author
def material_sets(stage, root="/Tile/Looks"):
    """[(material prim path, name, key)] for every material with an emissive set."""
    out = []
    looks = stage.GetPrimAtPath(root)
    if not looks:
        return out
    for prim in looks.GetChildren():
        name = prim.GetName()
        key = set_of(name)
        if key is None:
            continue
        if not prim.GetChild("PreviewSurface"):
            continue
        out.append((str(prim.GetPath()), name, key))
    return out


def author_emissive_over(stage, mat_path, tex_rel, scale):
    """Author `<mat>/Emissive` (UsdUVTexture) and its emissiveColor connection.

    The stage's edit target must be the overlay layer: UsdShade writes every
    opinion there, so the tile layer (and out/usd) is never touched.
    """
    emiss = f"{mat_path}/Emissive"
    node = UsdShade.Shader.Define(stage, emiss)
    node.CreateIdAttr("UsdUVTexture")
    node.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(tex_rel))
    node.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("sRGB")
    node.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(*scale))
    node.CreateInput("bias", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(0.0, 0.0, 0.0, 0.0))
    node.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
    node.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("clamp")
    reader = UsdShade.Shader(stage.GetPrimAtPath(f"{mat_path}/St"))
    node.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(
        reader.ConnectableAPI(), "result")
    node.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)
    ps = UsdShade.Shader(stage.GetPrimAtPath(f"{mat_path}/PreviewSurface"))
    ps.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(
        node.ConnectableAPI(), "rgb")


def build_overlay(tile_src, out_dir, scale=(0.0, 0.0, 0.0, 0.0), log=print):
    """Write night.usda for one tile: one emissive node per facade material.

    The overlay is authored through a wrapper stage that sublayers the tile and
    the overlay, with the overlay as the edit target, so every opinion lands in
    night.usda and the tile layer stays byte-identical.
    """
    tile_src = os.path.abspath(tile_src)
    stage = Usd.Stage.Open(tile_src)
    mats = material_sets(stage)
    keys = {k for (_, _, k) in mats}
    ensure_masks(out_dir, keys, log=log)
    out = os.path.join(out_dir, "night.usda")
    layer = Sdf.Layer.CreateNew(out)
    wrapper = write_wrapper(out_dir, tile_src, out, log=log)
    comp = Usd.Stage.Open(wrapper)
    with Usd.EditContext(comp, layer):
        root = Sdf.CreatePrimInLayer(layer, "/Tile")
        root.specifier = Sdf.SpecifierOver
        looks = Sdf.CreatePrimInLayer(layer, "/Tile/Looks")
        looks.specifier = Sdf.SpecifierOver
        for path, name, key in mats:
            mat = Sdf.CreatePrimInLayer(layer, path)
            mat.specifier = Sdf.SpecifierOver
            tex, _ = os.path.splitext(mask_name(key))
            author_emissive_over(comp, path, f"./tex/{tex}.jpg", scale)
    layer.Save()
    log(f"overlay    : {out} ({os.path.getsize(out) / 1024:.1f} KB, {len(mats)} materials, "
        f"{len(keys)} atlas sets)")
    return out, mats


def write_wrapper(out_dir, tile_src, overlay, lights=None, log=print):
    """A stage that sublayers the tile (strongest), then the overlay and the lights."""
    tile_rel = os.path.relpath(os.path.abspath(tile_src), os.path.abspath(out_dir))
    sub = [f"./{tile_rel}", f"./{os.path.basename(overlay)}"]
    if lights:
        sub.append(f"./{os.path.basename(lights)}")
    path = os.path.join(out_dir, "stage.usda")
    layer = Sdf.Layer.CreateNew(path)
    layer.subLayerPaths = sub
    layer.defaultPrim = "Tile"
    layer.Save()
    log(f"stage      : {path}  subLayers={sub}")
    return path


# --------------------------------------------------------------- block master
def build_block(tiles_dir, out_dir, log=print):
    """A master that REFERENCES every tile layer of a block under one /World/Tiles.

    Used to measure the whole-block material count and a block-wide preset
    switch; the production stage does the same through city/city.usda.
    """
    tiles = sorted(f[:-5] for f in os.listdir(tiles_dir) if f.endswith(".usda"))
    os.makedirs(out_dir, exist_ok=True)
    master = os.path.join(out_dir, "block.usda")
    layer = Sdf.Layer.CreateNew(master)
    layer.defaultPrim = "World"
    st = Usd.Stage.Open(layer.identifier)
    UsdGeom.SetStageUpAxis(st, UsdGeom.Tokens.y)
    UsdGeom.Xform.Define(st, "/World")
    UsdGeom.Xform.Define(st, "/World/Tiles")
    n = 0
    for t in tiles:
        src = os.path.abspath(os.path.join(tiles_dir, t + ".usda"))
        tst = Usd.Stage.Open(src)
        cd = tst.GetRootLayer().customLayerData
        ox, oz = float(cd.get("originX", 0.0)), float(cd.get("originZ", 0.0))
        tx, tz = t.split("_")
        name = f"T{tx}_n{tz[1:]}" if tz.startswith("-") else f"T{tx}_p{tz}"
        xf = UsdGeom.Xform.Define(st, f"/World/Tiles/{name}")
        xf.AddTranslateOp().Set(Gf.Vec3d(ox, 0.0, oz))
        xf.GetPrim().GetReferences().AddReference(
            os.path.relpath(src, os.path.abspath(out_dir)))
        n += 1
    st.Save()
    log(f"block      : {master} ({n} tiles)")
    return master


def build_block_overlay(master, out_dir, scale=(0.0, 0.0, 0.0, 0.0), log=print):
    stage = Usd.Stage.Open(master)
    mats = []
    for prim in stage.Traverse():
        if prim.GetName() == "Looks":
            mats.extend(material_sets(stage, str(prim.GetPath())))
    keys = {k for (_, _, k) in mats}
    ensure_masks(out_dir, keys, log=log)
    out = os.path.join(out_dir, "block_night.usda")
    layer = Sdf.Layer.CreateNew(out)
    wrapl = os.path.join(out_dir, "block_stage.usda")
    wl = Sdf.Layer.CreateNew(wrapl)
    wl.subLayerPaths = [f"./{os.path.basename(master)}", f"./{os.path.basename(out)}"]
    wl.Save()
    comp = Usd.Stage.Open(wrapl)
    with Usd.EditContext(comp, layer):
        for path, name, key in mats:
            mat = Sdf.CreatePrimInLayer(layer, path)
            mat.specifier = Sdf.SpecifierOver
            tex, _ = os.path.splitext(mask_name(key))
            author_emissive_over(comp, path, f"./tex/{tex}.jpg", scale)
    layer.Save()
    log(f"overlay    : {out} ({os.path.getsize(out) / 1024:.1f} KB, {len(mats)} materials, "
        f"{len(keys)} atlas sets)")
    return out, len(mats)


# ------------------------------------------------------------------- lamps
def lamp_head_offset(model_path="out/usd/furn/models/lampCobra.usda"):
    """The luminaire's centre in model space: bbox centre of the `lamp` mesh."""
    if os.path.isfile(model_path):
        st = Usd.Stage.Open(model_path)
        for prim in st.Traverse():
            if prim.GetName() == "lamp" and prim.IsA(UsdGeom.Mesh):
                pts = prim.GetAttribute("points").Get()
                if pts:
                    a = np.array([[p[0], p[1], p[2]] for p in pts])
                    return tuple((a.min(axis=0) + a.max(axis=0)) * 0.5)
    return (0.0, 9.07, 2.40)


def _instance_xforms(inst):
    """World-space (translate, yaw) per instance of a PointInstancer, in its own frame.

    The furniture instancers carry positions, quath orientations, scales and ids;
    every lamp quaternion is a pure yaw about Y (furniture_to_usd rotates the model
    about Y), so a 2-D yaw is exact.
    """
    pos = inst.GetAttribute("positions").Get()
    ori = inst.GetAttribute("orientations").Get()
    ids = inst.GetAttribute("ids").Get() or Vt.Int64Array()
    out = []
    for i, p in enumerate(pos):
        q = ori[i] if ori and i < len(ori) else Gf.Quath(1, 0, 0, 0)
        # yaw from the quaternion (x, y, z, w)
        yaw = math.atan2(2.0 * (float(q.GetReal()) * float(q.GetImaginary()[1])
                               + float(q.GetImaginary()[0]) * float(q.GetImaginary()[2])),
                         1.0 - 2.0 * (float(q.GetImaginary()[1]) ** 2
                                      + float(q.GetImaginary()[0]) ** 2))
        ident = int(ids[i]) if i < len(ids) else i + 1
        out.append((Gf.Vec3d(p), yaw, ident))
    return out


def build_lights(furn_path, out_layer, night=1.0, tile="", log=print,
                 cap=None, camera=None, lamp_model=None):
    """One SphereLight per street lamp of a tile, intensity = fixture candela x night.

    `cap` / `camera` keep only the `cap` nearest lamps to a tile-local camera point:
    the live pool's rule (cityLamps.js CL_N = 64 covers a 171-222 m radius).
    `lamp_model` is the lampCobra prototype layer the luminaire offset is read from (default out/usd/furn/models).
    """
    st = Usd.Stage.Open(os.path.abspath(furn_path))
    layer = Sdf.Layer.CreateNew(out_layer)
    out = Usd.Stage.Open(layer.identifier)
    UsdGeom.SetStageUpAxis(out, UsdGeom.Tokens.y)
    UsdGeom.Xform.Define(out, "/Lights")
    off = Gf.Vec3d(*(lamp_head_offset(lamp_model) if lamp_model else lamp_head_offset()))
    heads = []
    for inst in st.Traverse():
        if not inst.IsA(UsdGeom.PointInstancer):
            continue
        nm = inst.GetName()
        if not nm.startswith("Lamp"):
            continue
        for (p, yaw, ident) in _instance_xforms(inst):
            # the instancer's frame: the furn layer is tile-local (origin supplied
            # by the stage), y is the ground offset, +z the model's forward
            cy, sy = math.cos(yaw), math.sin(yaw)
            local = Gf.Vec3d(off[0] * cy + off[2] * sy, off[1], -off[0] * sy + off[2] * cy)
            heads.append((p + local, ident, nm, fixture_index(p[0], p[2])))
    if cap:
        c = Gf.Vec3d(*camera) if camera else Gf.Vec3d(256.0, 10.0, 256.0)
        heads.sort(key=lambda h: (h[0] - c).GetLength())
        heads = heads[:int(cap)]
    total = 0
    per_fixture = {}
    for (head, ident, nm, fi) in heads:
        key, hexv, cd, rng = FIXTURES[fi]
        per_fixture[key] = per_fixture.get(key, 0) + 1
        tag = tile.replace("-", "n") if tile else ""
        name = f"L_{tag}_{nm}_{ident:04d}" if tag else f"L_{nm}_{ident:04d}"
        light = UsdLux.SphereLight.Define(out, f"/Lights/{name}")
        light.CreateIntensityAttr(cd * night)
        light.CreateRadiusAttr(0.35)
        light.CreateColorAttr(Gf.Vec3f(*hex_lin(hexv)))
        light.CreateTreatAsPointAttr(False)
        xf = UsdGeom.Xformable(light)
        xf.AddTranslateOp().Set(head)
        lp = light.GetPrim()
        lp.CreateAttribute("valdrada:nightIntensity", Sdf.ValueTypeNames.Float).Set(cd)
        lp.CreateAttribute("valdrada:fixture", Sdf.ValueTypeNames.String).Set(key)
        lp.CreateAttribute("valdrada:range", Sdf.ValueTypeNames.Float).Set(rng)
        total += 1
    out.Save()
    log(f"lights     : {out_layer} ({os.path.getsize(out_layer) / 1024:.1f} KB, {total} lights "
        f"{per_fixture})")
    return total


def cmd_session(a):
    stage = Usd.Stage.Open(a.stage)
    t0 = time.perf_counter()
    if a.overlay:
        stage.GetSessionLayer().subLayerPaths.append(os.path.abspath(a.overlay))
        t_auth = (time.perf_counter() - t0) * 1000.0
        print(f"session    : appended {a.overlay} to the session sublayers in {t_auth:.1f} ms")
    else:
        if not a.tex:
            raise SystemExit("--tex DIR is required when authoring (not --overlay)")
        tex = os.path.abspath(a.tex)
        mats = []
        for prim in stage.Traverse():
            if prim.GetName() == "Looks":
                mats.extend(material_sets(stage, str(prim.GetPath())))
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            for path, name, key in mats:
                author_emissive_over(stage, path,
                                     os.path.join(tex, mask_name(key)), (0.0, 0.0, 0.0, 0.0))
        t_auth = (time.perf_counter() - t0) * 1000.0
        print(f"session    : authored {len(mats)} emissive materials into the session layer "
              f"in {t_auth:.1f} ms")
    attrs = emissive_attrs(stage)
    print(f"session    : {len(attrs)} emissive materials composed")
    if a.dry_run:
        return 0 if attrs else 1
    n = set_night(stage, a.night, attrs=attrs)
    return 0 if n else 1


# --------------------------------------------------------------- verification
def _attr_map(stage):
    vals = {}
    for prim in stage.Traverse():
        if prim.IsInstanceProxy():
            continue
        for a in prim.GetAttributes():
            try:
                v = a.Get()
            except Exception:
                v = "<error>"
            vals[str(a.GetPath())] = repr(v)
        for r in prim.GetRelationships():
            vals[str(r.GetPath())] = repr([str(t) for t in r.GetTargets()])
    return vals


def _kind_of(path):
    if "/Emissive." in path or "/Emissive/" in path:
        return "emissive-node"
    if path.endswith("inputs:emissiveColor"):
        return "emissive-connection"
    if path.startswith("/Lights"):
        return "light"
    return "other"


def verify(out_dir, tile_src, log=print):
    """Compose tile alone vs tile+overlay and prove only emissive inputs changed."""
    tile_src = os.path.abspath(tile_src)
    base = Usd.Stage.Open(tile_src)
    wrapper = os.path.join(out_dir, "stage.usda")
    comp = Usd.Stage.Open(wrapper)
    a, b = _attr_map(base), _attr_map(comp)
    added = sorted(set(b) - set(a))
    removed = sorted(set(a) - set(b))
    changed = sorted(k for k in (set(a) & set(b)) if a[k] != b[k])
    kinds = {}
    for k in added:
        kinds[_kind_of(k)] = kinds.get(_kind_of(k), 0) + 1
    other_added = [k for k in added if _kind_of(k) == "other"]
    other_changed = [k for k in changed if _kind_of(k) == "other"]
    log(f"compose    : {len(a)} attribute values -> {len(b)}")
    log(f"added      : {kinds.get('emissive-node', 0)} emissive-node, "
        f"{kinds.get('emissive-connection', 0)} emissiveColor connections, "
        f"{kinds.get('light', 0)} light, {len(other_added)} other")
    log(f"changed    : {len(changed) - len(other_changed)} emissive, "
        f"{len(other_changed)} other; removed {len(removed)}")
    for label, lst in (("unexpected added", other_added), ("unexpected changed", other_changed),
                       ("removed", removed)):
        if lst:
            log(f"{label} (first 6 of {len(lst)}): {lst[:6]}")
    # the emissive connection must resolve and its texture must exist
    n_conn = n_missing = 0
    for prim in comp.Traverse():
        if prim.GetName() != "PreviewSurface":
            continue
        em = prim.GetAttribute("inputs:emissiveColor")
        if em and em.HasAuthoredConnections():
            n_conn += 1
            node = comp.GetPrimAtPath(em.GetConnections()[0].GetPrimPath())
            f = node.GetAttribute("inputs:file").Get()
            p = os.path.normpath(os.path.join(os.path.dirname(wrapper), f.path))
            if not os.path.isfile(p):
                n_missing += 1
    log(f"emissive   : {n_conn} materials connected, {n_missing} missing mask files")
    # a preset switch must touch exactly one attribute per material (toggle away
    # from whatever the overlay was built with, so the check is meaningful for any preset)
    before = _attr_map(comp)
    attrs = emissive_attrs(comp)
    cur = float(attrs[0].Get()[0]) if attrs else 0.0
    n = set_night(comp, 0.0 if cur else 1.0, attrs=attrs, log=log)
    after = _attr_map(comp)
    touched = sorted(k for k in after if before.get(k) != after.get(k))
    bad = [k for k in touched if not k.endswith("inputs:scale")]
    log(f"switch     : {n} scale writes, {len(touched)} values changed, "
        f"{len(bad)} outside inputs:scale")
    return dict(added=len(added), changed=len(changed), removed=len(removed),
                unexpected=len(other_added) + len(other_changed) + len(removed),
                connected=n_conn, missing=n_missing, switch_writes=n,
                switch_changed=len(touched), switch_bad=len(bad))


def emissive_attrs(stage):
    """Every Emissive node's scale attribute; cache this once per stage open."""
    return [a for a in (p.GetAttribute("inputs:scale") for p in stage.Traverse()
                        if p.GetName() == "Emissive") if a]


def set_night(stage, n, attrs=None, log=print):
    """ONE attribute write per material: scale every emissive texture by n."""
    t0 = time.perf_counter()
    if attrs is None:
        attrs = emissive_attrs(stage)
    count = 0
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        for attr in attrs:
            attr.Set(Gf.Vec4f(n, n, n, 1.0))
            count += 1
    dt = (time.perf_counter() - t0) * 1000.0
    log(f"night      : scale {n:g} on {count} materials in {dt:.1f} ms "
        f"(session layer, one attribute each)")
    return count


# ----------------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="masks + night overlay + lamp lights + wrapper stage")
    b.add_argument("--tile", default="2_-6")
    b.add_argument("--src", required=True, help="tile layer (.usda) to overlay")
    b.add_argument("--furn", default=None, help="furniture layer for the lamp lights")
    b.add_argument("--out", required=True)
    b.add_argument("--night", type=float, default=None,
                   help="night scalar (default: the --preset's value)")
    b.add_argument("--preset", default="night", choices=sorted(PRESET_NIGHT))
    b.add_argument("--no-lamps", action="store_true")
    b.add_argument("--cap", type=int, default=None,
                   help=f"keep only the N nearest lamps (the live pool uses {CL_N})")
    b.add_argument("--camera", default=None, help="x,y,z tile-local, used with --cap")

    v = sub.add_parser("verify", help="compose and diff tile vs tile+overlay")
    v.add_argument("--out", required=True)
    v.add_argument("--src", required=True)

    bl = sub.add_parser("block", help="master + block-wide overlay over a directory of tiles")
    bl.add_argument("--tiles", required=True)
    bl.add_argument("--out", required=True)

    mk = sub.add_parser("masks", help="generate the emissive atlases for tile layers")
    mk.add_argument("--out", required=True)
    mk.add_argument("layers", nargs="+")

    s = sub.add_parser("session", help="author the night wiring into a live stage's session layer")
    s.add_argument("--stage", required=True)
    s.add_argument("--night", type=float, default=1.0)
    s.add_argument("--tex", default=None, help="mask folder for absolute asset paths")
    s.add_argument("--overlay", default=None,
                   help="append this overlay layer to the session sublayers instead of authoring")
    s.add_argument("--dry-run", action="store_true", help="do not write the night scale")

    a = ap.parse_args(argv)
    if a.cmd == "build":
        os.makedirs(a.out, exist_ok=True)
        n = PRESET_NIGHT[a.preset] if a.night is None else a.night
        overlay, mats = build_overlay(a.src, a.out, scale=(n, n, n, 1.0))
        lights = None
        if a.furn and not a.no_lamps:
            lights = os.path.join(a.out, "lights.usda")
            cam = [float(v) for v in a.camera.split(",")] if a.camera else None
            build_lights(a.furn, lights, night=n if n >= LAMPS_ON else 0.0,
                         tile=a.tile, cap=a.cap, camera=cam)
        stage = write_wrapper(a.out, a.src, overlay, lights)
        rep = {"materials": len(mats), "sets": len({k for (_, _, k) in mats})}
        json.dump(rep, open(os.path.join(a.out, "night_report.json"), "w"), indent=2)
        print(json.dumps(rep, indent=2))
        return 0
    if a.cmd == "verify":
        verify(a.out, a.src)
        return 0
    if a.cmd == "block":
        master = build_block(a.tiles, a.out)
        overlay, n = build_block_overlay(master, a.out)
        st = Usd.Stage.Open(os.path.join(a.out, "block_stage.usda"))
        t0 = time.perf_counter()
        attrs = emissive_attrs(st)
        first = (time.perf_counter() - t0) * 1000.0
        t0 = time.perf_counter()
        set_night(st, 1.0, attrs=attrs, log=print)
        print(json.dumps({"materials": n, "collect_ms": round(first, 1),
                          "switch_ms": round((time.perf_counter() - t0) * 1000, 1)}))
        return 0
    if a.cmd == "masks":
        keys = set()
        for src in a.layers:
            keys |= {k for (_, _, k) in material_sets(Usd.Stage.Open(src))}
        ensure_masks(a.out, keys, log=print)
        print(json.dumps({"sets": len(keys)}))
        return 0
    if a.cmd == "session":
        return cmd_session(a)
    return 2


if __name__ == "__main__":
    sys.exit(main())
